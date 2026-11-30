"""Hibrit getirim testleri (RRF matematiği, paralellik, belge filtresi, hata toleransı)."""

from __future__ import annotations

import asyncio
from typing import Any

from app.rag.bm25 import Bm25Hit
from app.rag.retriever import HybridRetriever, reciprocal_rank_fusion
from app.rag.vector_store import VectorHit, VectorRecord


def test_rrf_rewards_items_in_both_lists() -> None:
    scores = reciprocal_rank_fusion([["a", "b", "c"], ["b", "a"]], k=60)

    assert scores["a"] > scores["c"]
    assert scores["b"] > scores["c"]
    assert scores["a"] == scores["b"]  # simetrik sıralar


def test_rrf_empty_input() -> None:
    assert reciprocal_rank_fusion([], k=60) == {}


def test_rrf_absent_item_gets_no_score() -> None:
    scores = reciprocal_rank_fusion([["a"], ["b"]], k=60)
    assert set(scores) == {"a", "b"}


class _StubEmbedder:
    async def embed_query(self, query: str) -> list[float]:
        return [0.1, 0.2]


class _StubVectorStore:
    def __init__(
        self, hits: list[VectorHit] | None = None, records: list[VectorRecord] | None = None
    ) -> None:
        self._hits = hits or []
        self._records = {record.id: record for record in records or []}
        self.searches: list[tuple[dict[str, Any], int]] = []
        self.id_calls: list[list[str]] = []

    async def search(
        self, embedding: list[float], *, where: dict[str, Any], limit: int
    ) -> list[VectorHit]:
        self.searches.append((where, limit))
        return list(self._hits)

    async def get_by_ids(self, chunk_ids: list[str]) -> dict[str, VectorRecord]:
        self.id_calls.append(list(chunk_ids))
        return {cid: self._records[cid] for cid in chunk_ids if cid in self._records}


class _StubBm25Store:
    def __init__(self, hits: list[Bm25Hit] | None = None, *, error: Exception | None = None):
        self._hits = hits or []
        self._error = error
        self.calls: list[dict[str, Any]] = []

    async def get(self, course_id: str) -> _StubBm25Store:
        if self._error is not None:
            raise self._error
        return self

    def search(
        self, query: str, limit: int, *, allowed_doc_ids: set[str] | None = None
    ) -> list[Bm25Hit]:
        self.calls.append({"query": query, "limit": limit, "allowed": allowed_doc_ids})
        return list(self._hits)


def _retriever(settings, vector_store, bm25_store) -> HybridRetriever:
    return HybridRetriever(
        settings,
        _StubEmbedder(),  # type: ignore[arg-type]
        vector_store,  # type: ignore[arg-type]
        bm25_store,  # type: ignore[arg-type]
    )

async def test_retrieve_fuses_vector_and_lexical_hits(settings) -> None:
    vector_store = _StubVectorStore(
        hits=[
            VectorHit(
                id="v1",
                text="vektör metni",
                metadata={"doc_id": "d1", "file_name": "A.pdf", "page_number": 1},
                score=0.9,
                rank=1,
            )
        ],
        records=[
            VectorRecord(
                id="b1",
                text="bm25 metni",
                metadata={"doc_id": "d1", "file_name": "A.pdf", "page_number": 2},
            )
        ],
    )
    bm25_store = _StubBm25Store(hits=[Bm25Hit(chunk_id="b1", score=4.2, rank=1)])

    chunks = await _retriever(settings, vector_store, bm25_store).retrieve(
        "türev", course_id="course-1"
    )

    by_id = {chunk.chunk_id: chunk for chunk in chunks}
    assert set(by_id) == {"v1", "b1"}
    assert by_id["b1"].bm25_score == 4.2
    assert by_id["b1"].page_number == 2
    assert vector_store.id_calls == [["b1"]]


async def test_retrieve_runs_vector_and_lexical_searches_concurrently(settings) -> None:
    vector_started = asyncio.Event()
    lexical_started = asyncio.Event()

    class _Vector:
        async def search(self, embedding, *, where, limit):
            vector_started.set()
            # Sıralı çalıştırmada bu bekleme zaman aşımına uğrar ve test kırılır.
            await asyncio.wait_for(lexical_started.wait(), timeout=0.5)
            return []

        async def get_by_ids(self, chunk_ids):
            return {}

    class _Lexical:
        async def get(self, course_id):
            lexical_started.set()
            return self

        def search(self, query, limit, *, allowed_doc_ids=None):
            return []

    retriever = HybridRetriever(
        settings,
        _StubEmbedder(),  # type: ignore[arg-type]
        _Vector(),  # type: ignore[arg-type]
        _Lexical(),  # type: ignore[arg-type]
    )

    assert await retriever.retrieve("türev", course_id="course-1") == []
    assert vector_started.is_set()



async def test_document_filter_is_forwarded_to_both_searches(settings) -> None:
    vector_store = _StubVectorStore(
        hits=[
            VectorHit(
                id="v1",
                text="a",
                metadata={"doc_id": "d1", "file_name": "A.pdf", "page_number": 1},
                score=0.8,
                rank=1,
            )
        ]
    )
    bm25_store = _StubBm25Store(hits=[Bm25Hit(chunk_id="v1", score=2.0, rank=1)])

    await _retriever(settings, vector_store, bm25_store).retrieve(
        "türev", course_id="course-1", document_ids=["d1"]
    )

    assert vector_store.searches == [
        ({"course_id": "course-1", "doc_id": {"$in": ["d1"]}}, settings.retrieval_vector_k)
    ]
    assert bm25_store.calls == [
        {"query": "türev", "limit": settings.retrieval_bm25_k, "allowed": {"d1"}}
    ]


async def test_lexical_hits_outside_filter_are_dropped(settings) -> None:
    vector_store = _StubVectorStore(
        records=[
            VectorRecord(id="b1", text="izinli", metadata={"doc_id": "d1"}),
            VectorRecord(id="b2", text="filtre dışı", metadata={"doc_id": "d2"}),
        ]
    )
    bm25_store = _StubBm25Store(
        hits=[
            Bm25Hit(chunk_id="b1", score=3.0, rank=1),
            Bm25Hit(chunk_id="b2", score=2.0, rank=2),
        ]
    )

    chunks = await _retriever(settings, vector_store, bm25_store).retrieve(
        "türev", course_id="course-1", document_ids=["d1"]
    )

    assert [chunk.chunk_id for chunk in chunks] == ["b1"]


async def test_bm25_failure_falls_back_to_vector_results(settings) -> None:
    vector_store = _StubVectorStore(
        hits=[
            VectorHit(
                id="v1",
                text="a",
                metadata={"doc_id": "d1", "file_name": "A.pdf", "page_number": 1},
                score=0.8,
                rank=1,
            )
        ]
    )
    bm25_store = _StubBm25Store(error=RuntimeError("indeks bozuk"))

    chunks = await _retriever(settings, vector_store, bm25_store).retrieve(
        "türev", course_id="course-1"
    )

    assert [chunk.chunk_id for chunk in chunks] == ["v1"]
    assert chunks[0].bm25_score is None
