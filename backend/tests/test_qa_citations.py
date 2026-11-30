"""Atıf normalizasyonu, grounded tespiti ve SSE akış tamponu testleri (LLM çağrısı yok)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from app.rag.prompts import NO_ANSWER_TEXT
from app.rag.qa import (
    QaService,
    is_grounded,
    normalize_citation_markers,
    split_stream_tail,
)
from app.rag.retriever import RetrievedChunk


def _chunk(chunk_id: str, file_name: str, page: int, doc_id: str = "d1") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        text=f"{file_name} sayfa {page} metni",
        metadata={"file_name": file_name, "page_number": page, "doc_id": doc_id},
        fused_score=0.5,
    )


CHUNKS = [_chunk("c1", "Ders.pdf", 3), _chunk("c2", "Ek.pdf", 7)]


def test_numeric_marker_becomes_file_and_page() -> None:
    text = normalize_citation_markers("Türev anlık hızdır [1].", CHUNKS)
    assert text == "Türev anlık hızdır [Ders.pdf, s. 3]."


def test_page_written_by_model_is_ignored() -> None:
    # Model yanlış sayfa yazsa bile bağlamdaki gerçek sayfa kullanılır.
    text = normalize_citation_markers("Alan hesabı [2, s. 99].", CHUNKS)
    assert text == "Alan hesabı [Ek.pdf, s. 7]."


def test_multiple_markers_are_merged() -> None:
    text = normalize_citation_markers("İki kaynak [1, 2] bunu söyler.", CHUNKS)
    assert text == "İki kaynak [Ders.pdf, s. 3; Ek.pdf, s. 7] bunu söyler."


def test_matrix_like_brackets_are_left_untouched() -> None:
    text = "Matris [1, 0; 0, 1] birim matristir."
    assert normalize_citation_markers(text, CHUNKS) == text


def test_canonical_marker_is_untouched() -> None:
    text = "Sonuç [Ders.pdf, s. 3]."
    assert normalize_citation_markers(text, CHUNKS) == text


def test_kaynak_prefixed_marker_is_normalized() -> None:
    text = normalize_citation_markers("Türev anlık hızdır [Kaynak 1].", CHUNKS)
    assert text == "Türev anlık hızdır [Ders.pdf, s. 3]."


def test_range_marker_expands_to_all_pages() -> None:
    text = normalize_citation_markers("İki kaynak [1-2] bunu söyler.", CHUNKS)
    assert "[Ders.pdf, s. 3; Ek.pdf, s. 7]" in text


def test_out_of_range_number_is_left_untouched() -> None:
    text = "Bilinmeyen kaynak [3]."
    assert normalize_citation_markers(text, CHUNKS) == text


def test_huge_numeric_range_is_not_treated_as_citation() -> None:
    text = "İndis aralığı [1-50] olarak verilir."
    assert normalize_citation_markers(text, CHUNKS) == text


def test_grounded_detects_refusal_with_case_and_punctuation_differences() -> None:
    assert is_grounded("Türev anlık hızdır [Ders.pdf, s. 3].")
    assert not is_grounded(NO_ANSWER_TEXT)
    assert not is_grounded(NO_ANSWER_TEXT.upper())
    assert not is_grounded("bu bilgi yukledigin materyallerde bulunamadi")
    assert not is_grounded(NO_ANSWER_TEXT.rstrip(".") + "!!!")


def test_build_citations_dedupes_same_document_and_page() -> None:
    chunks = [
        _chunk("c1", "Ders.pdf", 3),
        _chunk("c2", "Ders.pdf", 3),
        _chunk("c3", "Ders.pdf", 4),
    ]

    citations = QaService.build_citations(chunks)

    assert [(item.doc_id, item.page_number) for item in citations] == [("d1", 3), ("d1", 4)]
    assert citations[0].chunk_id == "c1"


def test_build_citations_keeps_same_name_from_different_documents() -> None:
    chunks = [
        _chunk("c1", "Ders.pdf", 5, doc_id="d1"),
        _chunk("c2", "Ders.pdf", 5, doc_id="d2"),
    ]

    citations = QaService.build_citations(chunks)

    assert {item.doc_id for item in citations} == {"d1", "d2"}


def test_split_stream_tail_waits_for_closing_bracket() -> None:
    ready, tail = split_stream_tail("Türev [")
    assert ready == "Türev "
    assert tail == "["

    ready, tail = split_stream_tail("[1")
    assert ready == ""
    assert tail == "[1"

    ready, tail = split_stream_tail("Türev [1] anlık hızdır.")
    assert ready == "Türev [1] anlık hızdır."
    assert tail == ""


def test_split_stream_tail_releases_oversized_tail() -> None:
    buffer = "[" + "x" * 80
    ready, tail = split_stream_tail(buffer)
    assert ready == buffer
    assert tail == ""


class _StubRetriever:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._chunks = chunks

    async def retrieve(
        self,
        question: str,
        *,
        course_id: str,
        document_ids: list[str] | None = None,
        top_k: int | None = None,
    ) -> list[RetrievedChunk]:
        return list(self._chunks)


class _StubLlm:
    model = "stub-model"

    def __init__(self, deltas: list[str]) -> None:
        self._deltas = deltas

    async def stream_chat(
        self, messages: list[dict[str, str]], *, temperature: float = 0.0
    ) -> AsyncIterator[str]:
        for delta in self._deltas:
            yield delta


async def test_stream_answer_normalizes_marker_split_across_tokens(settings) -> None:
    service = QaService(
        settings,
        _StubRetriever(CHUNKS),  # type: ignore[arg-type]
        _StubLlm(["Türev [", "1", "] anlık hızdır."]),  # type: ignore[arg-type]
    )

    events = [
        event
        async for event in service.stream_answer(question="Türev nedir?", course_id="course-1")
    ]

    assert [event["event"] for event in events][:2] == ["meta", "citations"]
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["grounded"] is True
    tokens = "".join(event["data"]["text"] for event in events if event["event"] == "token")
    assert tokens == "Türev [Ders.pdf, s. 3] anlık hızdır."


async def test_stream_done_reports_ungrounded_refusal(settings) -> None:
    service = QaService(
        settings,
        _StubRetriever(CHUNKS),  # type: ignore[arg-type]
        _StubLlm([NO_ANSWER_TEXT.upper()]),  # type: ignore[arg-type]
    )

    events = [
        event
        async for event in service.stream_answer(question="Kuantum nedir?", course_id="course-1")
    ]

    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["grounded"] is False
