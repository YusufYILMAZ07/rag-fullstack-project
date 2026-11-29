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
from .llm_service import OllamaLlm

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]

_SOURCES_HEADING_RE = re.compile(r"(?im)^#{1,6}\s*Kaynaklar\s*$")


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


def _record_sort_key(record: VectorRecord) -> tuple[str, int, int]:
    metadata = record.metadata or {}
    return (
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

    def __init__(self, settings: Settings, vector_store: VectorStore, llm: OllamaLlm) -> None:
        self._settings = settings
        self._vector_store = vector_store
        self._llm = llm

    async def generate(
        self,
        *,
        course_id: str,
        course_name: str,
        note_format: NoteFormat,
        focus: NoteFocus,
        document_ids: Sequence[str] | None = None,
        title: str | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> GeneratedNote:
        started = time.perf_counter()
        settings = self._settings

        records = await self._load_records(course_id, document_ids)
        if not records:
            raise NotFoundError(
                "Bu ders için indekslenmiş içerik bulunamadı. Önce bir PDF yükleyin."
            )

        ordered = sorted(records, key=_record_sort_key)
        warnings: list[str] = []
        units = self._build_units(ordered)
        if len(units) > settings.note_max_map_units:
            original = len(units)
            units = self._merge_to_limit(units, settings.note_max_map_units)
            warnings.append(
                f"Belge çok uzun: {original} bölüm, {len(units)} bölüme indirildi."
            )

        resolved_title = (title or "").strip() or f"{course_name} — Ders Notu"
        total_chars = sum(len(record.text) for record in records)

        await self._progress(
            on_progress,
            stage="planned",
            message=f"{len(units)} bölüm planlandı ({total_chars} karakter)",
            progress=0.05,
        )

        if len(units) == 1 and total_chars <= settings.note_single_pass_chars:
            source = units[0].render()
            await self._progress(
                on_progress, stage="final", message="Not yazılıyor", progress=0.6
            )
            markdown = await self._llm.chat(
                build_final_note_messages(
                    source=source,
                    note_format=note_format,
                    focus=focus,
                    course_name=course_name,
                    title=resolved_title,
                ),
                temperature=0.2,
            )
        else:
            summaries = await self._map_units(
                units, note_format=note_format, focus=focus, on_progress=on_progress
            )
            condensed = await self._reduce_all(summaries, on_progress=on_progress)
            await self._progress(
                on_progress, stage="final", message="Nihai not yazılıyor", progress=0.92
            )
            markdown = await self._llm.chat(
                build_final_note_messages(
                    source=condensed,
                    note_format=note_format,
                    focus=focus,
                    course_name=course_name,
                    title=resolved_title,
                ),
                temperature=0.2,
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

        return GeneratedNote(
            markdown=final_markdown,
            title=resolved_title,
            unit_count=len(units),
            duration_ms=int((time.perf_counter() - started) * 1000),
            model=self._llm.model,
            source_pages=sources,
            warnings=warnings,
            document_ids=document_ids_used,
        )

    # ----------------------------------------------------------------- internal
    async def _load_records(
        self, course_id: str, document_ids: Sequence[str] | None
    ) -> list[VectorRecord]:
        where: dict[str, Any] = {"course_id": course_id}
        if document_ids:
            where["doc_id"] = {"$in": [str(item) for item in document_ids]}
        return await self._vector_store.fetch_all(where=where)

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
    ) -> list[str]:
        summaries: list[str] = []
        total = len(units)
        for position, unit in enumerate(units, start=1):
            await self._progress(
                on_progress,
                stage="map",
                index=position,
                total=total,
                message=f"Bölüm {position}/{total} özetleniyor ({unit.label})",
                progress=0.05 + 0.55 * (position / max(1, total)),
            )
            summary = await self._llm.chat(
                build_map_messages(
                    text=unit.render(),
                    label=unit.label,
                    note_format=note_format,
                    focus=focus,
                ),
                temperature=0.1,
            )
            cleaned = summary.strip()
            if not cleaned or cleaned.upper().startswith("İÇERİK YOK"):
                continue
            summaries.append(f"## {unit.label}\n{cleaned}")

        if not summaries:
            raise UpstreamError(
                "Model hiçbir bölümden özet üretemedi; yerel modeli ve ayarlarını kontrol edin."
            )
        return summaries

    async def _reduce_all(
        self, summaries: Sequence[str], *, on_progress: ProgressCallback | None
    ) -> str:
        budget = self._settings.note_reduce_input_chars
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
                    message=f"Ara özet {position}/{len(batches)} birleştiriliyor",
                    progress=0.6 + 0.3 * (position / len(batches)),
                )
                merged.append(
                    await self._llm.chat(
                        build_reduce_messages(
                            notes="\n\n".join(batch),
                            label=f"Birleşik bölüm {steps + 1}.{position}",
                        ),
                        temperature=0.15,
                    )
                )
            current = merged
            steps += 1
        return "\n\n".join(current).strip()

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
