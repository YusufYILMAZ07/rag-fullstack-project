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
from ..services.llm_service import OllamaLlm
from .prompts import NO_ANSWER_TEXT, build_qa_messages, format_context
from .retriever import HybridRetriever, RetrievedChunk

logger = logging.getLogger(__name__)

_NO_CONTENT_ANSWER = (
    f"{NO_ANSWER_TEXT} Bu derste indekslenmiş içerik bulunamadı; "
    "önce bir PDF yükleyip indekslemenin tamamlanması gerekiyor."
)

#: Modelin ``[1]``, ``[1, 3]`` veya ``[1, s. 3]`` biçimindeki kaynak işaretleri.
_CITATION_MARKER_RE = re.compile(
    r"\[\s*(\d{1,2}(?:\s*[,;]\s*\d{1,2})*)\s*(?:,\s*s\.?\s*\d{1,4})?\s*\]"
)

#: Akışta yarım kalan ``[1`` gibi işaretleri tutmak için üst sınır (karakter).
_STREAM_TAIL_LIMIT = 24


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
    Aralık dışı numaralar olduğu gibi bırakılır.
    """

    def _replace(match: re.Match[str]) -> str:
        labels: list[str] = []
        for raw in re.split(r"\s*[,;]\s*", match.group(1)):
            label = _canonical_label(chunks, int(raw))
            if label is None:
                # Sayısal olmayan/aralık dışı içerik (ör. matris) olduğu gibi kalır.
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


class QaService:
    """Getirim + üretim hattı (Adım 2'de ``/ask`` ve SSE uçları bunu kullanır)."""

    def __init__(
        self, settings: Settings, retriever: HybridRetriever, llm: OllamaLlm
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
        """Parçalardan (dosya, sayfa) bazında tekilleştirilmiş atıf listesi üretir."""
        seen: dict[tuple[str, int], Citation] = {}
        for chunk in chunks:
            key = (chunk.file_name, chunk.page_number)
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
        return QaAnswer(
            answer=normalize_citation_markers(answer.strip(), selected),
            citations=self.build_citations(selected),
            used_chunks=selected,
            model=self._llm.model,
            latency_ms=_elapsed_ms(started),
            grounded=NO_ANSWER_TEXT not in answer,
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
            "data": {"model": self._llm.model, "retrieved_chunks": len(selected)},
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
            async for delta in self._llm.stream_chat(
                self._messages(question, selected, history),
                temperature=self._settings.llm_temperature,
            ):
                if not delta:
                    continue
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
                "citations": [citation.model_dump(mode="json") for citation in citations],
            },
        }
