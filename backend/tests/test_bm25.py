"""BM25 indeksi testleri (Türkçe tokenizasyon, sıralama, serileştirme, eşzamanlılık)."""

from __future__ import annotations

import asyncio
from typing import Any

from app.rag.bm25 import BM25Index, Bm25Store, stem, tokenize
from app.rag.vector_store import VectorRecord


def test_tokenize_handles_turkish_case_and_stopwords() -> None:
    tokens = tokenize("İntegral ve TÜREV İlişkisi")
    assert "integral" in tokens
    assert "türev" in tokens
    assert "ilişkisi" in tokens
    assert "ve" not in tokens


def test_search_ranks_matching_chunks_first() -> None:
    index = BM25Index.from_texts(
        {
            "a": "Türev alma kuralları ve zincir kuralı",
            "b": "Osmanlı tarihinde Tanzimat dönemi",
            "c": "İntegral ve türev arasındaki ilişki",
        }
    )
    hits = index.search("türev", limit=2)

    assert next(hit.chunk_id for hit in hits) in {"a", "c"}
    assert all(hit.chunk_id != "b" for hit in hits)


def test_empty_query_returns_nothing() -> None:
    index = BM25Index.from_texts({"a": "metin"})
    assert index.search("   ") == []


def test_dump_load_roundtrip_preserves_ranking() -> None:
    index = BM25Index.from_texts(
        {"a": "determinant hesaplama", "b": "olasılık dağılımı", "c": "determinant özellikleri"}
    )
    restored = BM25Index.load(index.dump())

    assert len(restored) == 3
    assert [hit.chunk_id for hit in restored.search("determinant", limit=2)] == [
        hit.chunk_id for hit in index.search("determinant", limit=2)
    ]


def test_unknown_terms_are_ignored() -> None:
    index = BM25Index.from_texts({"a": "metin"})
    assert index.search("kuantum") == []


def test_tokenize_handles_turkish_capital_i_and_dotted_capitals() -> None:
    # Tümü büyük Türkçe sözcüklerde İ→i kuralı korunur; kısa ASCII kısaltmalar
    # (API) İngilizce gibi küçültülür.
    tokens = tokenize("TÜREV İÇERİK IŞIK API")
    assert "türev" in tokens
    assert "içerik" in tokens
    assert "ışık" in tokens
    assert "api" in tokens


def test_suffix_stripper_produces_shared_root() -> None:
    assert stem("türevinin") == "türev"
    assert stem("denklemlerin") == "denklem"
    # Kök zaten kısaysa aşırı kırpma yapılmaz.
    assert stem("bilgi") == ""


def test_tokenize_indexes_root_tokens_for_suffixes() -> None:
    tokens = tokenize("Türevinin tanımı")
    assert "türevinin" in tokens
    assert "türev" in tokens


def test_filtered_search_only_scores_allowed_documents() -> None:
    index = BM25Index.from_texts(
        {"a": "türev kuralları", "b": "türev örnekleri", "c": "integral"},
        doc_ids={"a": "d1", "b": "d2"},
    )

    hits = index.search("türev", limit=5, allowed_doc_ids={"d2"})
    assert [hit.chunk_id for hit in hits] == ["b"]
    assert index.search("türev", allowed_doc_ids={"bilinmeyen"}) == []


def test_doc_ids_survive_serialization_roundtrip() -> None:
    index = BM25Index.from_texts(
        {"a": "türev kuralları", "b": "integral"}, doc_ids={"a": "d1", "b": "d2"}
    )
    restored = BM25Index.load(index.dump())

    assert restored.doc_id_for("a") == "d1"
    assert [hit.chunk_id for hit in restored.search("türev")] == ["a"]


class _CountingVectorStore:
    """``fetch_all`` çağrılarını ve eşzamanlılık seviyesini izleyen sahte depo."""

    def __init__(self, records: list[VectorRecord]) -> None:
        self._records = records
        self.calls = 0
        self.active = 0
        self.max_active = 0

    async def fetch_all(self, *, where: dict[str, Any] | None = None) -> list[VectorRecord]:
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.02)
            return list(self._records)
        finally:
            self.active -= 1


def _records() -> list[VectorRecord]:
    return [
        VectorRecord(id="c1", text="türev kuralları", metadata={"doc_id": "d1"}),
        VectorRecord(id="c2", text="integral tanımı", metadata={"doc_id": "d2"}),
    ]


async def test_bm25_store_rebuilds_once_for_concurrent_gets(settings) -> None:
    vector_store = _CountingVectorStore(_records())
    store = Bm25Store(settings, vector_store)  # type: ignore[arg-type]

    first, second = await asyncio.gather(
        store.get("course-concurrent"), store.get("course-concurrent")
    )

    assert first is second
    assert vector_store.calls == 1
    assert vector_store.max_active == 1


async def test_bm25_store_does_not_serialize_different_courses(settings) -> None:
    vector_store = _CountingVectorStore(_records())
    store = Bm25Store(settings, vector_store)  # type: ignore[arg-type]

    await asyncio.gather(store.get("course-parallel-a"), store.get("course-parallel-b"))

    assert vector_store.calls == 2
    assert vector_store.max_active == 2


async def test_bm25_store_loads_persisted_index(settings) -> None:
    vector_store = _CountingVectorStore(_records())
    store = Bm25Store(settings, vector_store)  # type: ignore[arg-type]
    await store.rebuild("course-persisted")

    fresh = Bm25Store(settings, vector_store)  # type: ignore[arg-type]
    index = await fresh.get("course-persisted")

    assert len(index) == 2
    assert vector_store.calls == 1  # diskten okundu, yeniden kurulmadı
