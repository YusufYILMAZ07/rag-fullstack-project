"""Parçalama testleri (sayfa farkındalığı, kimlikler, boyut sınırı)."""

from __future__ import annotations

import pytest

pytest.importorskip("langchain_text_splitters")

from app.rag.chunking import build_chunks


def _pages() -> list[tuple[int, str]]:
    paragraph = (
        "Doğrusal cebirde bir vektör uzayı, skalerlerle çarpma ve toplama işlemlerine "
        "göre kapalı olan kümeleri ifade eder. Boyut kavramı bu yapının temelidir. "
    )
    return [(1, paragraph * 12), (2, paragraph * 12), (3, "Kısa")]


def test_chunks_preserve_page_metadata(settings) -> None:
    chunks = build_chunks(
        course_id="course-1",
        doc_id="doc-1",
        file_name="Lineer Cebir.pdf",
        file_hash="hash",
        pages=_pages(),
        settings=settings,
    )

    assert chunks
    assert {chunk.metadata["page_number"] for chunk in chunks} == {1, 2}
    assert all(chunk.id.startswith("doc-1:p") for chunk in chunks)
    assert all(chunk.metadata["file_name"] == "Lineer Cebir.pdf" for chunk in chunks)
    # "Kısa" sayfası indeksleme eşiğinin altında olduğu için atlanır.
    assert all(chunk.metadata["page_number"] != 3 for chunk in chunks)


def test_chunk_size_is_bounded(settings) -> None:
    chunks = build_chunks(
        course_id="course-1",
        doc_id="doc-2",
        file_name="Ders.pdf",
        file_hash="hash",
        pages=_pages(),
        settings=settings,
    )
    limit = settings.chunk_size + 50  # keep_separator kaynaklı küçük taşmalar tolere edilir
    assert all(len(chunk.text) <= limit for chunk in chunks)


def test_chunk_ids_are_unique(settings) -> None:
    chunks = build_chunks(
        course_id="course-1",
        doc_id="doc-3",
        file_name="Ders.pdf",
        file_hash="hash",
        pages=_pages(),
        settings=settings,
    )
    assert len({chunk.id for chunk in chunks}) == len(chunks)
