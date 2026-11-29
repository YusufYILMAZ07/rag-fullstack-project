"""Hibrit getirim: yoğun vektör araması + BM25, Reciprocal Rank Fusion (RRF).

RRF, iki farklı skor ölçeğini (kosinüs benzerliği ve BM25) normalize etmeye gerek
kalmadan birleştirir: ``skor = Σ 1 / (k + sıra)``. Böylece hem anlamsal hem
sözcüksel eşleşmeler adil biçimde sıralanır.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ..core.config import Settings
from .bm25 import Bm25Store
from .embeddings import OllamaEmbedder
from .vector_store import VectorStore

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class RetrievedChunk:
    """Getirim sonucu tek parça (kaynak atıfı için gerekli alanlarla)."""

    chunk_id: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)
    fused_score: float = 0.0
    vector_score: float | None = None
    bm25_score: float | None = None
    vector_rank: int | None = None
    bm25_rank: int | None = None

    @property
    def file_name(self) -> str:
        return str(self.metadata.get("file_name") or "belge.pdf")

    @property
    def page_number(self) -> int:
        return int(self.metadata.get("page_number") or 0)

    @property
    def doc_id(self) -> str:
        return str(self.metadata.get("doc_id") or "")

    def as_context(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "file_name": self.file_name,
            "page_number": self.page_number,
            "text": self.text,
        }


def reciprocal_rank_fusion(
    ranked_lists: Sequence[Sequence[str]], *, k: int = 60
) -> dict[str, float]:
    """Sıralı kimlik listelerini RRF skorlarına dönüştürür (saf fonksiyon)."""
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for position, chunk_id in enumerate(ranked, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + position)
    return scores


class HybridRetriever:
    """Vektör + BM25 getirimini birleştiren servis.

    BM25 indeksi ``Bm25Store`` tarafından ``course_id`` bazında bellekte
    önbelleklenir; belge eklenmesi/silinmesi yalnızca ilgili dersin anahtarını
    geçersiz kılar (``invalidate_course``). Böylece başka bir dersin indeksi
    yeniden kurulmaz ve 8 GB cihazda bellek/CPU tasarrufu sağlanır.
    """

    def __init__(
        self,
        settings: Settings,
        embedder: OllamaEmbedder,
        vector_store: VectorStore,
        bm25_store: Bm25Store,
    ) -> None:
        self._settings = settings
        self._embedder = embedder
        self._vector_store = vector_store
        self._bm25_store = bm25_store

    async def invalidate_course(self, course_id: str) -> None:
        """Yalnızca verilen dersin BM25 bellek/disk önbelleğini temizler."""
        await self._bm25_store.invalidate(course_id)

    async def retrieve(
        self,
        query: str,
        *,
        course_id: str,
        document_ids: Sequence[str] | None = None,
        top_k: int | None = None,
        vector_k: int | None = None,
        bm25_k: int | None = None,
    ) -> list[RetrievedChunk]:
        """Sorgu için en iyi parçaları döndürür (kurs ve isteğe bağlı belge filtresiyle)."""
        question = (query or "").strip()
        if not question:
            return []

        settings = self._settings
        limit = top_k or settings.retrieval_top_k
        vector_limit = vector_k or settings.retrieval_vector_k
        lexical_limit = bm25_k or settings.retrieval_bm25_k
        doc_filter = {str(doc_id) for doc_id in document_ids} if document_ids else None

        where: dict[str, Any] = {"course_id": course_id}
        if doc_filter:
            where["doc_id"] = {"$in": sorted(doc_filter)}

        embedding = await self._embedder.embed_query(question)
        vector_hits = await self._vector_store.search(
            embedding, where=where, limit=vector_limit
        )

        entries: dict[str, RetrievedChunk] = {}
        for hit in vector_hits:
            entries[hit.id] = RetrievedChunk(
                chunk_id=hit.id,
                text=hit.text,
                metadata=dict(hit.metadata or {}),
                vector_score=hit.score,
                vector_rank=hit.rank,
            )

        bm25_hits = []
        try:
            index = await self._bm25_store.get(course_id)
            # Belge filtresi varsa daha fazla aday çekip sonra eleriz.
            bm25_limit = lexical_limit * (4 if doc_filter else 1)
            # BM25 skorlaması CPU yoğundur; olay döngüsünü bloklamamak için thread'e taşınır.
            bm25_hits = await asyncio.to_thread(index.search, question, bm25_limit)
        except Exception as exc:  # pragma: no cover - BM25 opsiyonel güçlendirme
            logger.warning(
                "BM25 araması başarısız, yalnızca vektör sonuçları kullanılacak: %s", exc
            )

        missing = [hit.chunk_id for hit in bm25_hits if hit.chunk_id not in entries]
        if missing:
            fetched = await self._vector_store.get_by_ids(missing)
            for chunk_id, record in fetched.items():
                entries[chunk_id] = RetrievedChunk(
                    chunk_id=chunk_id, text=record.text, metadata=dict(record.metadata or {})
                )

        kept_lexical: list[str] = []
        for hit in bm25_hits:
            entry = entries.get(hit.chunk_id)
            if entry is None:
                continue
            if doc_filter and entry.doc_id not in doc_filter:
                continue
            entry.bm25_score = hit.score
            entry.bm25_rank = hit.rank
            kept_lexical.append(hit.chunk_id)
            if len(kept_lexical) >= lexical_limit:
                break

        scores = reciprocal_rank_fusion(
            [
                [chunk.chunk_id for chunk in entries.values() if chunk.vector_rank],
                kept_lexical,
            ],
            k=self._settings.rrf_k,
        )
        for chunk_id, score in scores.items():
            if chunk_id in entries:
                entries[chunk_id].fused_score = score

        ranked = sorted(entries.values(), key=lambda item: item.fused_score, reverse=True)
        return [chunk for chunk in ranked if chunk.fused_score > 0][:limit]
