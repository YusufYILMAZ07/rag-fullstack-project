"""Kaynak atıflı soru-cevap (RAG) servisi.

Akış
----
1. Hibrit getirim (vektör + BM25) → ilgili parçalar
2. Bağlam bütçesine göre seçim (``chat_max_context_chars``)
3. Sıkı sistem istemiyle yerel LLM yanıtı (bağlam dışına çıkmaz)
4. Her yanıtla birlikte tekilleştirilmiş kaynak listesi (`[Ders.pdf, s. 12]`)
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.config import Settings
from ..core.utils import compact_ws, truncate
from ..schemas.chat import Citation
from ..services.llm_router import LlmRouter, current_route
from .prompts import NO_ANSWER_TEXT, build_qa_messages, format_context
from .retriever import HybridRetriever, RetrievedChunk

logger = logging.getLogger(__name__)

_NO_CONTENT_ANSWER = (
    f"{NO_ANSWER_TEXT} Bu derste indekslenmiş içerik bulunamadı; "
    "önce bir PDF yükleyip indekslemenin tamamlanması gerekiyor."
)

#: Modelin ``[1]``, ``[Kaynak 1]``, ``[1-3]``, ``[1, 3]`` veya ``[1, s. 3]`` işaretleri.
_CITATION_NUMBER = r"\d{1,2}(?:\s*[-–]\s*\d{1,2})?"
_CITATION_MARKER_RE = re.compile(
    rf"\[\s*(?:Kaynak\s*)?({_CITATION_NUMBER}(?:\s*[,;]\s*{_CITATION_NUMBER})*)"
    r"\s*(?:,\s*s\.?\s*\d{1,4})?\s*\]",
    re.IGNORECASE,
)
_RANGE_RE = re.compile(r"^(\d{1,2})\s*[-–]\s*(\d{1,2})$")
#: ``[1-50]`` gibi geniş aralıklar atıf değil; matris/indis olarak bırakılır.
_MAX_RANGE_SPAN = 10

#: Akışta yarım kalan ``[Dosya.pdf, s. 12`` gibi işaretleri tutmak için üst sınır.
_STREAM_TAIL_LIMIT = 64

#: Reddetme cümlesini büyük/küçük harf ve noktalama duyarsız karşılaştırmak için.
_MATCH_TRANSLATION = str.maketrans(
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
_NON_WORD_RE = re.compile(r"[^\w]+", re.UNICODE)


def _match_key(text: str) -> str:
    folded = str(text or "").translate(_MATCH_TRANSLATION).casefold()
    return " ".join(_NON_WORD_RE.sub(" ", folded).split())


_NO_ANSWER_KEY = _match_key(NO_ANSWER_TEXT)


def is_grounded(answer: str) -> bool:
    """Yanıt reddetme cümlesini içermiyorsa ``True`` döner.

    Karşılaştırma büyük/küçük harf, Türkçe karakter ve noktalama duyarsızdır;
    model cümleyi biraz farklı yazsa bile ``grounded`` yanlış hesaplanmaz.
    """
    return _NO_ANSWER_KEY not in _match_key(answer)


def _parse_marker_numbers(raw: str) -> list[int] | None:
    """``1``, ``1,3`` veya ``1-3`` metnini tekilleştirilmiş sayı listesine çevirir."""
    numbers: list[int] = []
    for part in re.split(r"\s*[,;]\s*", raw.strip()):
        part = part.strip()
        if not part:
            continue
        range_match = _RANGE_RE.match(part)
        if range_match:
            start, end = int(range_match.group(1)), int(range_match.group(2))
            if start > end:
                start, end = end, start
            if end - start > _MAX_RANGE_SPAN:
                return None
            numbers.extend(range(start, end + 1))
        elif part.isdigit():
            numbers.append(int(part))
        else:
            return None
    return numbers or None


def _canonical_label(chunks: Sequence[RetrievedChunk], index: int) -> str | None:
    """1 tabanlı bağlam numarasını ``Dosya.pdf, s. N`` etiketine çevirir."""
    if not 1 <= index <= len(chunks):
        return None
    chunk = chunks[index - 1]
    if chunk.page_number:
        return f"{chunk.file_name}, s. {chunk.page_number}"
    return chunk.file_name


def normalize_citation_markers(text: str, chunks: Sequence[RetrievedChunk]) -> str:
    """Modelin sayısal atıflarını deterministik ``[Dosya.pdf, s. N]`` biçimine çevirir.

    Küçük yerel modeller bağlam numarasıyla atıf yapmaya eğilimlidir; sayfa numarası
    her zaman bağlamdan (getirilen parçadan) alınır, modelin yazdığı sayfaya güvenilmez.
    ``[Kaynak 1]`` ve ``[1-3]`` biçimleri de normalize edilir; aralık dışı numaralar
    ve matris gibi sayısal olmayan içerikler olduğu gibi bırakılır.
    """

    def _replace(match: re.Match[str]) -> str:
        numbers = _parse_marker_numbers(match.group(1))
        if not numbers:
            return match.group(0)
        labels: list[str] = []
        for number in numbers:
            label = _canonical_label(chunks, number)
            if label is None:
                # Aralık dışı numara: metni olduğu gibi koru (uydurma atıf üretme).
                return match.group(0)
            if label not in labels:
                labels.append(label)
        return f"[{'; '.join(labels)}]"

    return _CITATION_MARKER_RE.sub(_replace, text)


def split_stream_tail(buffer: str) -> tuple[str, str]:
    """Akış tamponunu (yayınlanabilir, yarım kalan) olarak ikiye ayırır.

    Bir atıf işareti iki token arasında bölünebildiği için son ``[`` ile başlayan
    ve henüz ``]`` ile kapanmayan kısım bir sonraki parçaya kadar tutulur.
    """
    start = buffer.rfind("[")
    if start == -1 or "]" in buffer[start:]:
        return buffer, ""
    if len(buffer) - start > _STREAM_TAIL_LIMIT:
        return buffer, ""
    return buffer[:start], buffer[start:]


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


@dataclass(slots=True)
class QaAnswer:
    answer: str
    citations: list[Citation] = field(default_factory=list)
    used_chunks: list[RetrievedChunk] = field(default_factory=list)
    model: str = ""
    latency_ms: int = 0
    grounded: bool = True
    #: Yanıtı üreten arka uç: ``cloud`` veya ``offline``.
    engine: str = ""
    provider: str = ""
    fallback_used: bool = False
    fallback_reason: str = ""


class QaService:
    """Getirim + üretim hattı (Adım 2'de ``/ask`` ve SSE uçları bunu kullanır)."""

    def __init__(
        self, settings: Settings, retriever: HybridRetriever, llm: LlmRouter
    ) -> None:
        self._settings = settings
        self._retriever = retriever
        self._llm = llm

    async def retrieve(
        self,
        question: str,
        *,
        course_id: str,
        document_ids: Sequence[str] | None = None,
        top_k: int | None = None,
    ) -> list[RetrievedChunk]:
        return await self._retriever.retrieve(
            question,
            course_id=course_id,
            document_ids=document_ids,
            top_k=top_k,
        )

    def select_context(self, chunks: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        """Bağlam penceresine sığan parçaları seçer (en az bir parça garanti)."""
        budget = self._settings.chat_max_context_chars
        selected: list[RetrievedChunk] = []
        used = 0
        for chunk in chunks:
            cost = len(chunk.text) + 64
            if selected and used + cost > budget:
                continue
            selected.append(chunk)
            used += cost
        return selected

    @staticmethod
    def build_citations(
        chunks: Sequence[RetrievedChunk], max_items: int = 8
    ) -> list[Citation]:
        """Parçalardan (belge, sayfa) bazında tekilleştirilmiş atıf listesi üretir.

        Anahtar ``(doc_id, page_number)``: aynı adlı iki farklı PDF'in aynı
        sayfası tek atıfa düşmez; ``doc_id`` yoksa dosya adına düşülür.
        """
        seen: dict[tuple[str, int], Citation] = {}
        for chunk in chunks:
            key = (chunk.doc_id or chunk.file_name, chunk.page_number)
            if key in seen:
                continue
            seen[key] = Citation(
                doc_id=chunk.doc_id,
                file_name=chunk.file_name,
                page_number=chunk.page_number,
                chunk_id=chunk.chunk_id,
                snippet=truncate(compact_ws(chunk.text), 240),
                score=round(chunk.fused_score, 6),
            )
            if len(seen) >= max_items:
                break
        return list(seen.values())

    def _messages(
        self,
        question: str,
        chunks: Sequence[RetrievedChunk],
        history: Sequence[tuple[str, str]],
    ) -> list[dict[str, str]]:
        context = format_context([chunk.as_context() for chunk in chunks])
        return build_qa_messages(question, context, history)

    async def answer(
        self,
        *,
        question: str,
        course_id: str,
        document_ids: Sequence[str] | None = None,
        top_k: int | None = None,
        history: Sequence[tuple[str, str]] = (),
    ) -> QaAnswer:
        started = time.perf_counter()
        chunks = await self.retrieve(
            question, course_id=course_id, document_ids=document_ids, top_k=top_k
        )
        selected = self.select_context(chunks)
        if not selected:
            return QaAnswer(
                answer=_NO_CONTENT_ANSWER, latency_ms=_elapsed_ms(started), grounded=False
            )

        answer = await self._llm.chat(
            self._messages(question, selected, history),
            temperature=self._settings.llm_temperature,
        )
        route = current_route()
        return QaAnswer(
            answer=normalize_citation_markers(answer.strip(), selected),
            citations=self.build_citations(selected),
            used_chunks=selected,
            model=route.model if route is not None else self._llm.model,
            latency_ms=_elapsed_ms(started),
            grounded=is_grounded(answer),
            engine=route.engine if route is not None else "",
            provider=route.provider if route is not None else "",
            fallback_used=route.fallback_used if route is not None else False,
            fallback_reason=route.fallback_reason if route is not None else "",
        )

    async def stream_answer(
        self,
        *,
        question: str,
        course_id: str,
        document_ids: Sequence[str] | None = None,
        top_k: int | None = None,
        history: Sequence[tuple[str, str]] = (),
    ) -> AsyncIterator[dict[str, Any]]:
        """SSE için olay akışı: ``meta`` → ``citations`` → ``token``* → ``done``."""
        started = time.perf_counter()
        chunks = await self.retrieve(
            question, course_id=course_id, document_ids=document_ids, top_k=top_k
        )
        selected = self.select_context(chunks)
        citations = self.build_citations(selected)

        yield {
            "event": "meta",
            "data": {
                "model": self._llm.model,
                "retrieved_chunks": len(selected),
                "llm_mode": self._settings.llm_mode,
                "cloud": self._settings.cloud_enabled,
            },
        }
        yield {
            "event": "citations",
            "data": {
                "citations": [citation.model_dump(mode="json") for citation in citations]
            },
        }

        if not selected:
            yield {"event": "token", "data": {"text": _NO_CONTENT_ANSWER}}
            yield {
                "event": "done",
                "data": {"latency_ms": _elapsed_ms(started), "grounded": False},
            }
            return

        try:
            pending = ""
            collected: list[str] = []
            async for delta in self._llm.stream_chat(
                self._messages(question, selected, history),
                temperature=self._settings.llm_temperature,
            ):
                if not delta:
                    continue
                collected.append(delta)
                ready, pending = split_stream_tail(pending + delta)
                if ready:
                    yield {
                        "event": "token",
                        "data": {"text": normalize_citation_markers(ready, selected)},
                    }
            if pending:
                yield {
                    "event": "token",
                    "data": {"text": normalize_citation_markers(pending, selected)},
                }
        except Exception as exc:  # SSE üzerinden istemciye bildirilir
            logger.warning("Akış sırasında hata: %s", exc)
            yield {"event": "error", "data": {"message": str(exc)}}
            return

        yield {
            "event": "done",
            "data": {
                "latency_ms": _elapsed_ms(started),
                "model": self._llm.model,
                "grounded": is_grounded("".join(collected)),
                "citations": [citation.model_dump(mode="json") for citation in citations],
                **self._route_payload(),
            },
        }

    def _route_payload(self) -> dict[str, Any]:
        """Son çağrının arka ucunu SSE ``done`` olayına ekler."""
        route = current_route()
        if route is None:
            return {"engine": "", "provider": "", "fallback_used": False, "fallback_reason": ""}
        return route.to_dict()
