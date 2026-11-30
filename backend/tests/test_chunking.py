"""Parçalama testleri (sayfa farkındalığı, kimlikler, boyut, başlık, kısaltma)."""

from __future__ import annotations

import pytest

pytest.importorskip("langchain_text_splitters")

from app.rag.chunking import (
    _heading_title,
    _page_tail,
    _protect_abbreviations,
    _restore_abbreviations,
    build_chunks,
)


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


def test_abbreviation_and_list_dots_are_protected() -> None:
    text = "Türev, integral vb. konular işlenir.\n1. Madde birinci sıradadır."
    protected = _protect_abbreviations(text)

    assert "vb\u0001" in protected
    assert "1\u0001 " in protected
    assert _restore_abbreviations(protected) == text


def test_heading_detection_recognizes_common_forms() -> None:
    assert _heading_title("# Türev Kuralları") == "Türev Kuralları"
    assert _heading_title("2.1 Limit Tanımı") == "2.1 Limit Tanımı"
    assert _heading_title("BÖLÜM 3 İntegral") == "BÖLÜM 3 İntegral"
    assert _heading_title("KISA TÜREV NOTU") == "KISA TÜREV NOTU"
    assert _heading_title("Bu normal bir cümledir.") is None


def test_page_tail_keeps_unfinished_sentence_only() -> None:
    assert _page_tail("Cümle tamamlandı.") == ""
    tail = _page_tail("Önceki cümle bitti. Sayfa ortasında kalan ifade")
    assert tail == "Sayfa ortasında kalan ifade"
    assert len(_page_tail("x" * 400 + " devam eden uzun bir cümle")) <= 201


def test_chunks_carry_section_heading_metadata(settings) -> None:
    paragraph = (
        "Türev, bir fonksiyonun değişim oranını verir ve limit kavramına dayanır. "
    )
    chunks = build_chunks(
        course_id="course-1",
        doc_id="doc-4",
        file_name="Ders.pdf",
        file_hash="hash",
        pages=[(1, f"BÖLÜM 1 TÜREV\n{paragraph * 20}")],
        settings=settings,
    )

    assert chunks
    assert all(chunk.metadata["section_heading"] == "BÖLÜM 1 TÜREV" for chunk in chunks)


def test_cross_page_sentence_gets_context_prefix(settings) -> None:
    first = "İlk sayfa metni burada başlıyor. " * 6 + "Sayfa ortasında kalan ifade"
    second = "İkinci sayfada cümle tamamlanıyor ve nokta konuyor. " * 4
    chunks = build_chunks(
        course_id="course-1",
        doc_id="doc-5",
        file_name="Ders.pdf",
        file_hash="hash",
        pages=[(1, first), (2, second)],
        settings=settings,
    )

    continued = [
        chunk for chunk in chunks if chunk.metadata["continued_from_previous_page"]
    ]
    assert continued
    assert continued[0].page_number == 2
    assert continued[0].text.startswith("[önceki sayfadan devam]")
    assert continued[0].metadata["page_context"] == "Sayfa ortasında kalan ifade"
