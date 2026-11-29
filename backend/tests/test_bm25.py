"""BM25 indeksi testleri (Türkçe tokenizasyon, sıralama, serileştirme)."""

from __future__ import annotations

from app.rag.bm25 import BM25Index, tokenize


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
