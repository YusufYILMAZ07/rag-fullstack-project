"""Map-Reduce ders notu üretimi — uzun PDF'lerde bağlam sınırı yok.

Neden Map-Reduce?
-----------------
Eski prototip tüm PDF'i 12.000 karaktere kırpıyordu; uzun belgelerin büyük kısmı
görülmüyordu. Burada içerik ~3.200 karakterlik **bölümlere** ayrılır, her bölüm
sayfa referansları korunarak özetlenir (map) ve özetler hiyerarşik olarak tek bir
tutarlı Markdown notuna indirgenir (reduce).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.config import Settings
from ..core.enums import NoteFocus, NoteFormat
from ..core.errors import NotFoundError, UpstreamError
from ..core.utils import strip_code_fences
from ..rag.prompts import (
    build_final_note_messages,
    build_map_messages,
    build_reduce_messages,
)
from ..rag.vector_store import VectorRecord, VectorStore
from .llm_router import LlmRouter, current_route

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]
#: Nihai not üretilirken her LLM parçasını istemciye ileten geri çağrı.
TokenCallback = Callable[[str], Awaitable[None]]

_SOURCES_HEADING_RE = re.compile(r"(?im)^#{1,6}\s*Kaynaklar\s*$")

#: Türkçe büyük/küçük harf katlaması (``İÇERİK`` → ``icerik``).
_FOLD_TRANSLATION = str.maketrans(
    {
        "İ": "i",
        "I": "i",
        "ı": "i",
        "Â": "a",
        "â": "a",
        "Î": "i",
        "î": "i",
        "Û": "u",
        "û": "u",
        "ç": "c",
        "Ç": "c",
        "ğ": "g",
        "Ğ": "g",
        "ö": "o",
        "Ö": "o",
        "ş": "s",
        "Ş": "s",
        "ü": "u",
        "Ü": "u",
    }
)
_EMPTY_SUMMARY_RE = re.compile(r"^[^a-z0-9]*icerik\s+yok\b")

#: Map çağrılarında tek bölüm özeti için token tavanı (``num_predict``).
#: Yerel ``qwen2.5:3b`` uzun istemlerde tekrar döngüsüne girip dakikalarca
#: takılabiliyor; sabit tavan bu riski kesin olarak keser.
_MAP_NUM_PREDICT = 650
#: Condense (ön sıkıştırma) ve reduce (birleştirme) çağrılarının token tavanı.
_REDUCE_NUM_PREDICT = 900
#: Nihai ders notunun token tavanı — yerel modelde tekrar döngüsünü engeller.
_LOCAL_FINAL_NUM_PREDICT = 2048
#: Bulut modelleri geniş çıktı üretebildiği için daha yüksek tavan kullanılır.
_CLOUD_FINAL_NUM_PREDICT = 4096


def _fold(text: str) -> str:
    """Türkçe karakterleri ASCII'ye indirip küçük harfe çevirir."""
    return str(text or "").translate(_FOLD_TRANSLATION).casefold()


def _is_empty_summary(text: str) -> bool:
    """Modelin ``İÇERİK YOK`` / ``Icerik yok.`` gibi boş özet işaretlerini yakalar."""
    return bool(_EMPTY_SUMMARY_RE.match(_fold(text).strip()))


@dataclass(slots=True)
class NoteUnit:
    """Map aşamasında tek seferde özetlenecek metin birimi."""

    index: int
    label: str = ""
    texts: list[str] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    char_count: int = 0

    def render(self) -> str:
        return "\n\n".join(self.texts).strip()


@dataclass(slots=True)
class GeneratedNote:
    markdown: str
    title: str
    unit_count: int
    duration_ms: int
    model: str
    source_pages: dict[str, list[int]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    document_ids: list[str] = field(default_factory=list)
    #: Notu üreten arka uç (``cloud`` / ``offline``) ve olası yedek nedeni.
    engine: str = ""
    provider: str = ""
    fallback_used: bool = False
    fallback_reason: str = ""


def _pack(items: Sequence[str], budget: int) -> list[list[str]]:
    """Metinleri kabaca ``budget`` karakterlik gruplara ayırır."""
    batches: list[list[str]] = []
    current: list[str] = []
    size = 0
    for item in items:
        if current and size + len(item) > budget:
            batches.append(current)
            current, size = [], 0
        current.append(item)
        size += len(item)
    if current:
        batches.append(current)
    return batches


def _clip_text(text: str, budget: int) -> str:
    """Metni ``budget`` karakteri aşmayacak biçimde başından/sonundan kırpar."""
    if len(text) <= budget:
        return text
    if budget <= 5:
        return text[:budget]
    marker = " … "
    room = budget - len(marker)
    head = (room * 2) // 3
    tail = room - head
    return text[:head].rstrip() + marker + text[-tail:].lstrip()


def _record_sort_key(record: VectorRecord) -> tuple[str, str, int, int]:
    """Kitaplar arası sıralamayı deterministik yapar: önce belge, sonra sayfa."""
    metadata = record.metadata or {}
    return (
        str(metadata.get("doc_id") or ""),
        str(metadata.get("file_name") or "").casefold(),
        int(metadata.get("page_number") or 0),
        int(metadata.get("chunk_index") or 0),
    )


def _collect_sources(records: Sequence[VectorRecord]) -> dict[str, list[int]]:
    sources: dict[str, list[int]] = {}
    for record in records:
        metadata = record.metadata or {}
        file_name = str(metadata.get("file_name") or "belge.pdf")
        page = int(metadata.get("page_number") or 0)
        bucket = sources.setdefault(file_name, [])
        if page and page not in bucket:
            bucket.append(page)
    return {name: sorted(pages) for name, pages in sources.items()}


class NoteService:
    """Ders notu üretim hattı (DB kaydı router'da yapılır)."""

    def __init__(self, settings: Settings, vector_store: VectorStore, llm: LlmRouter) -> None:
        self._settings = settings
        self._vector_store = vector_store
        self._llm = llm

    @property
    def _single_pass_budget(self) -> int:
        """Tek geçişte işlenecek karakter bütçesi.

        Bulut modeli geniş bağlam sunduğu için uzun PDF'ler map-reduce yerine tek
        çağrıda özetlenebilir; bu, not üretimini belirgin biçimde hızlandırır.
        Yerel modelde bellek güvenliği için daha küçük bütçe korunur.
        """
        settings = self._settings
        if settings.llm_mode != "offline" and settings.cloud_enabled:
            return max(settings.note_single_pass_chars, settings.cloud_note_single_pass_chars)
        return settings.note_single_pass_chars

    @property
    def _offline_engine(self) -> bool:
        """Aktif motor yerel mi (bulut kapalı veya ``offline`` modu)?"""
        settings = self._settings
        return settings.llm_mode == "offline" or not settings.cloud_enabled

    @property
    def _map_unit_limit(self) -> int:
        """Map aşamasına girecek en fazla bölüm sayısı.

        Çevrimdışı üretimde (8 GB cihaz + yerel model) 420 sayfalık bir kitap
        150+ ardışık LLM çağrısına dönüşüp zaman aşımına takılıyordu. Bu yüzden
        yerel motorda daha küçük güvenlik valfi (``offline_note_max_map_units``)
        uygulanır; bulutta geniş bütçe (``note_max_map_units``) korunur.
        """
        settings = self._settings
        if self._offline_engine:
            return min(settings.note_max_map_units, settings.offline_note_max_map_units)
        return settings.note_max_map_units

    async def generate(
        self,
        *,
        course_id: str,
        course_name: str,
        note_format: NoteFormat,
        focus: NoteFocus,
        document_ids: Sequence[str] | None = None,
        title: str | None = None,
        page_start: int | None = None,
        page_end: int | None = None,
        on_progress: ProgressCallback | None = None,
        on_token: TokenCallback | None = None,
    ) -> GeneratedNote:
        started = time.perf_counter()
        settings = self._settings

        records = await self._load_records(course_id, document_ids)
        if not records:
            raise NotFoundError(
                "Bu ders için indekslenmiş içerik bulunamadı. Önce bir PDF yükleyin."
            )
        records = self._filter_pages(records, page_start=page_start, page_end=page_end)
        if not records:
            raise NotFoundError(
                "Seçilen sayfa aralığında indekslenmiş metin bulunamadı. "
                "Aralığı genişletin veya farklı bir PDF seçin.",
                details={"page_start": page_start, "page_end": page_end},
            )

        ordered = sorted(records, key=_record_sort_key)
        warnings: list[str] = []
        units = self._build_units(ordered)
        limit = self._map_unit_limit
        if len(units) > limit:
            original = len(units)
            units = self._merge_to_limit(units, limit)
            if limit < settings.note_max_map_units:
                # Güvenlik valfi yalnızca çağrı sayısını sınırlamaz; birleşen
                # bölümlerin metni ``note_map_input_chars`` bütçesine deterministik
                # olarak sığdırılır. Böylece ``_condense_units`` ek LLM çağrısı
                # yapmaz ve toplam çağrı sayısı ≤ limit kalır.
                units = [self._fit_unit(unit, settings.note_map_input_chars) for unit in units]
                warnings.append(
                    f"Belge çok uzun ({original} bölüm): çevrimdışı modda en fazla "
                    f"{limit} bölüm özetlenir. Daha ayrıntılı not için sayfa aralığı "
                    "seçin veya bulut motorunu etkinleştirin."
                )
            else:
                warnings.append(
                    f"Belge çok uzun: {original} bölüm, {len(units)} bölüme indirildi."
                )

        resolved_title = (title or "").strip() or f"{course_name} — Ders Notu"
        total_chars = sum(len(record.text) for record in records)

        if not units:
            raise UpstreamError(
                "Ders notu için kullanılabilir metin bulunamadı; PDF içeriği boş görünüyor."
            )

        await self._progress(
            on_progress,
            stage="planned",
            message=(
                f"{len(units)} bölüm planlandı ({total_chars} karakter"
                f"{self._page_range_label(page_start, page_end)})"
            ),
            progress=0.05,
        )

        # Tek geçiş bütçesine sığan her PDF (yerelde ≤ 9.000, bulutta ≤ 55.000
        # karakter) Map-Reduce'a hiç girmez: sıralı tüm parçaların metni
        # birleştirilip tek çağrıda akış olarak yazılır. Eskiden koşul
        # ``len(units) == 1`` olduğu için bütçeye sığan çok bölümlü belgeler
        # gereksiz yere map/reduce hattına düşüyordu.
        if total_chars <= self._single_pass_budget:
            source = "\n\n".join(unit.render() for unit in units)
            await self._progress(
                on_progress,
                stage="final",
                message=f"Not tek geçişte yazılıyor ({len(units)} bölüm, {total_chars} karakter)",
                progress=0.6,
            )
            markdown = await self._final_note(
                build_final_note_messages(
                    source=source,
                    note_format=note_format,
                    focus=focus,
                    course_name=course_name,
                    title=resolved_title,
                ),
                on_token=on_token,
            )
        else:
            units = await self._condense_units(
                units, on_progress=on_progress, warnings=warnings
            )
            summaries, map_warnings = await self._map_units(
                units, note_format=note_format, focus=focus, on_progress=on_progress
            )
            warnings.extend(map_warnings)
            condensed, reduce_warnings = await self._reduce_all(
                summaries, on_progress=on_progress
            )
            warnings.extend(reduce_warnings)
            await self._progress(
                on_progress, stage="final", message="Nihai not yazılıyor", progress=0.92
            )
            markdown = await self._final_note(
                build_final_note_messages(
                    source=condensed,
                    note_format=note_format,
                    focus=focus,
                    course_name=course_name,
                    title=resolved_title,
                ),
                on_token=on_token,
            )

        sources = _collect_sources(ordered)
        final_markdown = self._finalize(markdown, title=resolved_title, sources=sources)
        document_ids_used = sorted(
            {
                str(record.metadata.get("doc_id"))
                for record in ordered
                if record.metadata.get("doc_id")
            }
        )

        route = current_route()
        return GeneratedNote(
            markdown=final_markdown,
            title=resolved_title,
            unit_count=len(units),
            duration_ms=int((time.perf_counter() - started) * 1000),
            model=route.model if route is not None else self._llm.model,
            source_pages=sources,
            warnings=warnings,
            document_ids=document_ids_used,
            engine=route.engine if route is not None else "",
            provider=route.provider if route is not None else "",
            fallback_used=route.fallback_used if route is not None else False,
            fallback_reason=route.fallback_reason if route is not None else "",
        )

    # ----------------------------------------------------------------- internal
    async def _load_records(
        self, course_id: str, document_ids: Sequence[str] | None
    ) -> list[VectorRecord]:
        where: dict[str, Any] = {"course_id": course_id}
        if document_ids:
            where["doc_id"] = {"$in": [str(item) for item in document_ids]}
        return await self._vector_store.fetch_all(where=where)

    @staticmethod
    def _filter_pages(
        records: Sequence[VectorRecord],
        *,
        page_start: int | None,
        page_end: int | None,
    ) -> list[VectorRecord]:
        """Kayıtları sayfa numarasına göre süzer (uçlar dahil).

        Sayfa bilgisi olmayan parçalar aralık verildiğinde atlanır: kullanıcı
        "yalnızca bu bölüm" dediğinde eksik sayfalı parçalar notu kirletmemeli.
        """
        if page_start is None and page_end is None:
            return list(records)
        low = page_start if page_start is not None else 1
        kept: list[VectorRecord] = []
        for record in records:
            page = int((record.metadata or {}).get("page_number") or 0)
            if page < low:
                continue
            if page_end is not None and page > page_end:
                continue
            kept.append(record)
        return kept

    @staticmethod
    def _page_range_label(page_start: int | None, page_end: int | None) -> str:
        """İlerleme mesajına eklenecek aralık etiketi (boşsa ``""``)."""
        if page_start is None and page_end is None:
            return ""
        if page_end is None:
            return f", s. {page_start}+"
        if page_start is None:
            return f", s. 1-{page_end}"
        return f", s. {page_start}-{page_end}"

    def _build_units(self, records: Sequence[VectorRecord]) -> list[NoteUnit]:
        budget = self._settings.note_map_input_chars
        units: list[NoteUnit] = []
        current = NoteUnit(index=1)

        for record in records:
            text = (record.text or "").strip()
            if not text:
                continue
            metadata = record.metadata or {}
            file_name = str(metadata.get("file_name") or "belge.pdf")
            page = int(metadata.get("page_number") or 0)

            if current.texts and current.char_count + len(text) > budget:
                units.append(current)
                current = NoteUnit(index=len(units) + 1)

            current.texts.append(text)
            current.char_count += len(text)
            if page and page not in current.pages:
                current.pages.append(page)
            if file_name not in current.files:
                current.files.append(file_name)

        if current.texts:
            units.append(current)

        for unit in units:
            unit.label = self._label(unit)
        return units

    def _label(self, unit: NoteUnit) -> str:
        pages = sorted(unit.pages)
        if pages:
            span = f"s. {pages[0]}" if len(pages) == 1 else f"s. {pages[0]}-{pages[-1]}"
        else:
            span = "sayfa bilgisi yok"
        if unit.files:
            names = ", ".join(unit.files[:2])
            if len(unit.files) > 2:
                names += " vd."
            return f"{names} ({span})"
        return f"Bölüm {unit.index} ({span})"

    def _merge_to_limit(self, units: Sequence[NoteUnit], limit: int) -> list[NoteUnit]:
        merged = list(units)
        while len(merged) > limit:
            next_round: list[NoteUnit] = []
            for start in range(0, len(merged), 2):
                pair = merged[start : start + 2]
                if len(pair) == 1:
                    next_round.append(pair[0])
                else:
                    next_round.append(self._combine(pair[0], pair[1], len(next_round) + 1))
            merged = next_round
        for position, unit in enumerate(merged, start=1):
            unit.index = position
            unit.label = self._label(unit)
        return merged

    def _combine(self, first: NoteUnit, second: NoteUnit, index: int) -> NoteUnit:
        pages = sorted({*first.pages, *second.pages})
        files: list[str] = []
        for name in [*first.files, *second.files]:
            if name not in files:
                files.append(name)
        return NoteUnit(
            index=index,
            texts=[*first.texts, *second.texts],
            pages=pages,
            files=files,
            char_count=first.char_count + second.char_count,
        )

    async def _map_units(
        self,
        units: Sequence[NoteUnit],
        *,
        note_format: NoteFormat,
        focus: NoteFocus,
        on_progress: ProgressCallback | None,
    ) -> tuple[list[str], list[str]]:
        """Her birimi özetler; kalıcı olarak başarısız birim atlanır (not üretimi sürer)."""
        summaries: list[str] = []
        warnings: list[str] = []
        total = len(units)
        for position, unit in enumerate(units, start=1):
            # Bölüm başında (5%'ten hemen sonra) net ilerleme + bölüm etiketi:
            # istemci ilk saniyeden itibaren hangi bölümün işlendiğini görür.
            await self._progress(
                on_progress,
                stage="map",
                index=position,
                total=total,
                message=f"Bölüm {position}/{total} özetleniyor ({unit.label})",
                progress=0.05 + 0.55 * (position / max(1, total)),
            )
            try:
                summary = await self._chat_with_retry(
                    build_map_messages(
                        text=unit.render(),
                        label=unit.label,
                        note_format=note_format,
                        focus=focus,
                    ),
                    temperature=0.1,
                    what=f"Bölüm {position} özeti ({unit.label})",
                    num_predict=_MAP_NUM_PREDICT,
                )
            except UpstreamError as exc:
                logger.warning("Bölüm özetlenemedi, atlanıyor (%s): %s", unit.label, exc)
                warnings.append(f"{unit.label} bölümü özetlenemedi, atlandı.")
                continue
            cleaned = summary.strip()
            if not cleaned or _is_empty_summary(cleaned):
                continue
            summaries.append(f"## {unit.label}\n{cleaned}")

        if not summaries:
            raise UpstreamError(
                "Model hiçbir bölümden özet üretemedi; yerel modeli ve ayarlarını kontrol edin."
            )
        return summaries, warnings

    async def _condense_units(
        self,
        units: Sequence[NoteUnit],
        *,
        on_progress: ProgressCallback | None,
        warnings: list[str],
    ) -> list[NoteUnit]:
        """Birleştirme sonrası bütçeyi aşan birimleri ön-reduce katmanıyla küçültür.

        ``_merge_to_limit`` birim sayısını sınırlarken metin uzunluğunu ikiye
        katlar; ön-reduce olmadan map istemi ``note_map_input_chars`` sınırını
        aşabilir. Model başarısız olursa deterministik kırpma devreye girer, yani
        bütçe her koşulda korunur.
        """
        budget = self._settings.note_map_input_chars
        condensed: list[NoteUnit] = []
        total = len(units)
        for position, unit in enumerate(units, start=1):
            if len(unit.render()) <= budget:
                condensed.append(unit)
                continue

            batches = _pack(unit.texts, budget)
            summaries: list[str] = []
            for batch_index, batch in enumerate(batches, start=1):
                # Sıkıştırma ilerlemesi bölüm ve parti bazında ilerler; istemci
                # "condense" olaylarını artık düşürmeden gösterir.
                await self._progress(
                    on_progress,
                    stage="condense",
                    index=batch_index,
                    total=len(batches),
                    message=(
                        f"Uzun bölüm {position}/{total} sıkıştırılıyor "
                        f"({unit.label}, parti {batch_index}/{len(batches)})"
                    ),
                    progress=0.05
                    + 0.1
                    * (
                        (position - 1 + batch_index / max(1, len(batches)))
                        / max(1, total)
                    ),
                )
                try:
                    summaries.append(
                        await self._chat_with_retry(
                            build_reduce_messages(
                                notes="\n\n".join(batch),
                                label=f"{unit.label} (ön özet {batch_index}/{len(batches)})",
                            ),
                            temperature=0.15,
                            what=f"Bölüm {position} ön özeti ({batch_index})",
                            num_predict=_REDUCE_NUM_PREDICT,
                        )
                    )
                except UpstreamError:
                    # Not üretimini durdurmak yerine ham metinle devam et.
                    warnings.append(f"{unit.label}: ön özet üretilemedi, ham metin kullanıldı.")
                    summaries.append("\n\n".join(batch))

            replacement = NoteUnit(
                index=unit.index,
                texts=summaries,
                pages=list(unit.pages),
                files=list(unit.files),
            )
            condensed.append(self._fit_unit(replacement, budget))
        return condensed

    @staticmethod
    def _fit_unit(unit: NoteUnit, budget: int) -> NoteUnit:
        """Birimin render uzunluğunu kesin olarak ``budget`` altına indirir."""
        rendered = unit.render()
        if len(rendered) > budget:
            unit.texts = [_clip_text(rendered, budget)]
        unit.char_count = len(unit.render())
        return unit

    async def _chat_with_retry(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float,
        what: str,
        num_predict: int | None = None,
    ) -> str:
        """LLM çağrısını bir kez yeniden dener; kalıcı hatada ``UpstreamError``.

        ``num_predict`` token tavanı yerel modelin tekrar döngüsüne girmesini
        engeller (``None`` verilirse sağlayıcı varsayılanı kullanılır).
        """
        last_error: Exception | None = None
        for attempt in range(1, 3):
            try:
                return await self._llm.chat(
                    messages, temperature=temperature, num_predict=num_predict
                )
            except Exception as exc:
                last_error = exc
                logger.warning("%s başarısız (deneme %d/2): %s", what, attempt, exc)
        raise UpstreamError(f"{what} tamamlanamadı: {last_error}")

    @property
    def _final_num_predict(self) -> int:
        """Nihai notun token tavanı (bulut tercih ediliyorsa daha yüksek)."""
        prefer_cloud = bool(getattr(self._llm, "prefer_cloud", False))
        return _CLOUD_FINAL_NUM_PREDICT if prefer_cloud else _LOCAL_FINAL_NUM_PREDICT

    async def _final_note(
        self, messages: list[dict[str, str]], *, on_token: TokenCallback | None
    ) -> str:
        """Nihai notu üretir; ``on_token`` verilmişse parçaları gerçek zamanlı iletir."""
        if on_token is None:
            return await self._chat_with_retry(
                messages,
                temperature=0.2,
                what="Nihai ders notu",
                num_predict=self._final_num_predict,
            )
        return await self._stream_final_note(messages, on_token=on_token)

    async def _stream_final_note(
        self, messages: list[dict[str, str]], *, on_token: TokenCallback
    ) -> str:
        """Son çağrıyı ``stream=true`` ile yapar ve her parçayı anında yayınlar.

        İlk parça gönderildikten sonra yeniden deneme yapılmaz: aksi hâlde aynı
        metin istemciye iki kez akar. Parça gitmeden oluşan hatalar bir kez
        yeniden denenir (``_chat_with_retry`` ile aynı politika).
        """
        num_predict = self._final_num_predict
        last_error: Exception | None = None
        for attempt in range(1, 3):
            chunks: list[str] = []
            try:
                async for delta in self._llm.stream_chat(
                    messages, temperature=0.2, num_predict=num_predict
                ):
                    if not delta:
                        continue
                    chunks.append(delta)
                    await on_token(delta)
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Nihai not akışı başarısız (deneme %d/2): %s", attempt, exc
                )
                if chunks:
                    raise UpstreamError(
                        "Nihai ders notu akışı yarıda kesildi; eksik not kaydedilmedi."
                    ) from exc
                continue

            text = "".join(chunks).strip()
            if text:
                return text
            last_error = UpstreamError("Model boş bir ders notu üretti.")
            logger.warning("Nihai not akışı boş yanıt döndürdü (deneme %d/2)", attempt)

        raise UpstreamError(f"Nihai ders notu tamamlanamadı: {last_error}")

    async def _reduce_all(
        self, summaries: Sequence[str], *, on_progress: ProgressCallback | None
    ) -> tuple[str, list[str]]:
        """Ara özetleri ``note_reduce_input_chars`` bütçesine indirger."""
        budget = self._settings.note_reduce_input_chars
        warnings: list[str] = []
        current = list(summaries)
        steps = 0
        while len(current) > 1 and sum(len(item) for item in current) > budget and steps < 6:
            batches = _pack(current, budget)
            if len(batches) >= len(current):  # ilerleme yok → tek metne indir
                break
            merged: list[str] = []
            for position, batch in enumerate(batches, start=1):
                await self._progress(
                    on_progress,
                    stage="reduce",
                    index=position,
                    total=len(batches),
                    message=(
                        f"Ara özet {position}/{len(batches)} birleştiriliyor "
                        f"(adım {steps + 1})"
                    ),
                    # Adımlar arasında da tek yönlü artan ilerleme: 0.60 → 0.90.
                    progress=min(
                        0.9,
                        0.6
                        + 0.3
                        * ((steps + position / max(1, len(batches))) / 6),
                    ),
                )
                try:
                    merged.append(
                        await self._chat_with_retry(
                            build_reduce_messages(
                                notes="\n\n".join(batch),
                                label=f"Birleşik bölüm {steps + 1}.{position}",
                            ),
                            temperature=0.15,
                            what=f"Ara özet {steps + 1}.{position}",
                            num_predict=_REDUCE_NUM_PREDICT,
                        )
                    )
                except UpstreamError:
                    # Ham özetleri korumak, içeriği tamamen kaybetmekten iyidir.
                    warnings.append(
                        f"Ara özet {steps + 1}.{position} üretilemedi; ham özetler korundu."
                    )
                    merged.append("\n\n".join(batch))
            current = merged
            steps += 1
        return "\n\n".join(current).strip(), warnings

    def _finalize(
        self, markdown: str, *, title: str, sources: dict[str, list[int]]
    ) -> str:
        text = strip_code_fences(markdown).strip()
        if not text:
            raise UpstreamError("Model boş bir ders notu üretti.")

        # LLM kendi kaynak bölümünü eklediyse kaldır; deterministik listeyi biz ekleriz.
        match = _SOURCES_HEADING_RE.search(text)
        if match:
            text = text[: match.start()].rstrip()

        heading_match = re.match(r"(?m)^#\s+(.+)$", text)
        if heading_match:
            text = f"# {title}\n" + text[heading_match.end() :].lstrip()
        else:
            text = f"# {title}\n\n{text}"

        if sources:
            lines = ["## Kaynaklar", ""]
            for file_name, pages in sources.items():
                page_list = ", ".join(f"s. {page}" for page in pages[:60])
                lines.append(f"- **{file_name}** — {page_list}")
            text = text.rstrip() + "\n\n" + "\n".join(lines) + "\n"
        return text

    @staticmethod
    async def _progress(callback: ProgressCallback | None, **payload: Any) -> None:
        if callback is None:
            return
        try:
            await callback(payload)
        except Exception:  # pragma: no cover - istemci koptu
            logger.debug("İlerleme geri çağrısı başarısız", exc_info=True)
