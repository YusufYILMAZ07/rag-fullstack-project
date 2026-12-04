"""Çıkmış soru eşleştirici testleri (LLM yok, ağ yok).

Kapsam: soru bölütleme (regex), hibrit getirim taklidiyle eşleştirme, sıcak
sayfa ağırlıkları, kapsanmayan sorular ve ``POST /api/courses/{id}/exam-analyze``
sözleşmesi (metin + PDF yolu).
"""

from __future__ import annotations

from typing import Any

import pytest

from app.rag.retriever import RetrievedChunk
from app.services.exam_service import MAX_QUESTIONS, ExamService, split_questions

SAMPLE_EXAM = """
Sınav Soruları
1. Türevin tanımını limit ile açıklayınız.
2. Zincir kuralını bir örnekle gösteriniz.
3) Belirli integralin alan yorumunu yazınız.
"""


def _chunk(
    *,
    doc_id: str = "doc-1",
    file_name: str = "analiz.pdf",
    page: int = 3,
    score: float = 0.03,
    text: str = "Türev, bir fonksiyonun anlık değişim hızıdır.",
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"{doc_id}-{page}-{score}",
        text=text,
        metadata={"doc_id": doc_id, "file_name": file_name, "page_number": page},
        fused_score=score,
    )


class StubRetriever:
    """Sorguya göre önceden tanımlı parçaları döndüren sahte getirici."""

    def __init__(self, mapping: dict[str, list[RetrievedChunk]] | None = None) -> None:
        self._mapping = mapping or {}
        self.queries: list[dict[str, Any]] = []
        self.error: Exception | None = None

    async def retrieve(
        self,
        query: str,
        *,
        course_id: str,
        document_ids=None,
        top_k=None,
        vector_k=None,
        bm25_k=None,
    ) -> list[RetrievedChunk]:
        self.queries.append({"query": query, "course_id": course_id, "top_k": top_k})
        if self.error is not None:
            raise self.error
        for prefix, chunks in self._mapping.items():
            if prefix in query:
                return chunks
        return []


def _service(settings, retriever: StubRetriever) -> ExamService:
    return ExamService(settings, retriever)  # type: ignore[arg-type]


# --------------------------------------------------------------- soru bölütleme


def test_split_questions_handles_numbered_markers() -> None:
    questions, warnings = split_questions(SAMPLE_EXAM)

    assert len(questions) == 3
    assert questions[0].startswith("Türevin tanımını")
    assert questions[2].startswith("Belirli integralin")
    assert warnings == []


def test_split_questions_strips_leading_numbering() -> None:
    questions, _ = split_questions("1. Limit nedir?\n2. Süreklilik nedir?\n")

    assert questions == ["Limit nedir?", "Süreklilik nedir?"]


def test_split_questions_falls_back_to_paragraphs() -> None:
    text = (
        "Türev konusunu kısaca açıklayınız ve günlük hayattan örnek veriniz.\n\n"
        "İntegral ile alan arasındaki ilişkiyi kendi cümlelerinizle yazınız.\n"
    )

    questions, warnings = split_questions(text)

    assert len(questions) == 2
    assert warnings == []


def test_split_questions_warns_when_single_question_detected() -> None:
    questions, warnings = split_questions("Türev nedir? Kısaca açıklayınız.")

    assert len(questions) == 1
    assert warnings and "numaralandırılmadığı" in warnings[0]


def test_split_questions_caps_question_count() -> None:
    text = "\n".join(f"{index}. Soru metni {index} burada yer alıyor." for index in range(1, 51))

    questions, warnings = split_questions(text, limit=MAX_QUESTIONS)

    assert len(questions) == MAX_QUESTIONS
    assert any("ilk 40 soru" in warning for warning in warnings)


# ------------------------------------------------------------------ eşleştirme


async def test_analyze_builds_matches_hotspots_and_uncovered(settings) -> None:
    retriever = StubRetriever(
        {
            "Türevin": [_chunk(page=3, score=0.032), _chunk(page=4, score=0.015)],
            "Zincir": [_chunk(page=3, score=0.028)],
            # "integral" sorusu materyalde zayıf: yalnızca düşük skorlu sayfa.
            "integralin": [_chunk(page=9, score=0.004)],
        }
    )

    analysis = await _service(settings, retriever).analyze(
        course_id="course-1", questions_text=SAMPLE_EXAM
    )

    assert analysis.question_count == 3
    assert [match.coverage for match in analysis.question_matches] == [
        "strong",
        "strong",
        "weak",
    ]
    assert analysis.question_matches[0].matches[0].label == "analiz.pdf, s. 3"
    assert analysis.question_matches[0].matches[0].can_preview is True
    assert analysis.question_matches[0].matches[0].snippet.startswith("Türev")

    # Sıcak sayfa: 3. sayfa iki soruda geçiyor → en yüksek ağırlık.
    assert analysis.hotspots[0].page_number == 3
    assert analysis.hotspots[0].hits == 2
    assert analysis.hotspots[0].weight_pct == pytest.approx(50.0)
    assert analysis.hotspots[0].question_indices == [1, 2]

    # Kapsanmayan soru: yalnızca zayıf skorlu 3. soru.
    assert [item.index for item in analysis.uncovered_questions] == [3]
    assert analysis.uncovered_questions[0].best_label == "analiz.pdf, s. 9"
    assert analysis.covered_count == 2
    assert analysis.coverage_pct == pytest.approx(66.7)
    assert retriever.queries[0]["top_k"] == 3


async def test_analyze_marks_empty_matches_as_uncovered(settings) -> None:
    retriever = StubRetriever()

    analysis = await _service(settings, retriever).analyze(
        course_id="course-1",
        questions_text="1. Bilinmeyen konu nedir?\n2. Başka bir konu nedir?",
    )

    assert analysis.question_count == 2
    assert all(match.coverage == "weak" for match in analysis.question_matches)
    assert analysis.hotspots == []
    assert len(analysis.uncovered_questions) == 2
    assert analysis.coverage_pct == 0.0


async def test_analyze_survives_retriever_error_per_question(settings) -> None:
    retriever = StubRetriever()
    retriever.error = RuntimeError("vektör deposu kapalı")

    analysis = await _service(settings, retriever).analyze(
        course_id="course-1", questions_text=SAMPLE_EXAM
    )

    assert analysis.question_count == 3
    assert analysis.warnings and all("eşleştirilemedi" in w for w in analysis.warnings)
    assert len(analysis.uncovered_questions) == 3


async def test_analyze_rejects_empty_exam_text(settings) -> None:
    from app.core.errors import ValidationAppError

    with pytest.raises(ValidationAppError):
        await _service(settings, StubRetriever()).analyze(
            course_id="course-1", questions_text="   "
        )


# --------------------------------------------------------------------- API


def _course(api, name: str = "Analiz") -> str:
    response = api.client.post("/api/courses", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _exam_api(make_api, settings, retriever: StubRetriever):
    from app.deps import get_exam_service

    service = ExamService(settings, retriever)  # type: ignore[arg-type]
    api = make_api({get_exam_service: lambda: service})
    api.retriever = retriever
    return api


def test_exam_analyze_accepts_pasted_questions(make_api, settings) -> None:
    retriever = StubRetriever({"Türevin": [_chunk(page=3, score=0.031)]})
    api = _exam_api(make_api, settings, retriever)
    course_id = _course(api)

    response = api.client.post(
        f"/api/courses/{course_id}/exam-analyze",
        data={"questions_text": SAMPLE_EXAM},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["course_id"] == course_id
    assert payload["source"] == "text"
    assert payload["question_count"] == 3
    assert payload["question_matches"][0]["matches"][0]["label"] == "analiz.pdf, s. 3"
    assert payload["hotspots"][0]["page_number"] == 3
    assert payload["hotspots"][0]["weight_pct"] == pytest.approx(100.0)
    assert payload["coverage_pct"] == pytest.approx(33.3)
    assert retriever.queries[0]["course_id"] == course_id


def test_exam_analyze_requires_a_body(make_api, settings) -> None:
    api = _exam_api(make_api, settings, StubRetriever())
    course_id = _course(api)

    response = api.client.post(f"/api/courses/{course_id}/exam-analyze", data={})

    assert response.status_code == 422
    assert "yapıştırın" in response.text


def test_exam_analyze_404_for_unknown_course(make_api, settings) -> None:
    api = _exam_api(make_api, settings, StubRetriever())

    response = api.client.post(
        "/api/courses/yok/exam-analyze", data={"questions_text": SAMPLE_EXAM}
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_exam_analyze_extracts_text_from_pdf(make_api, settings, monkeypatch) -> None:
    """PDF yolu: metin ``pdf_service.extract_pdf`` ile çıkarılır (LLM yok)."""
    from app.routers import exam as exam_router
    from app.services.pdf_service import PageText, PdfExtraction

    extracted: dict[str, str] = {}

    def fake_extract(path, _settings, **_kwargs):
        extracted["suffix"] = path.suffix
        return PdfExtraction(
            page_count=1,
            pages=[PageText(number=1, text=SAMPLE_EXAM)],
            warnings=["1 tablo yapılandırılmış biçimde çıkarıldı."],
        )

    monkeypatch.setattr(exam_router.pdf_service, "extract_pdf", fake_extract)
    retriever = StubRetriever({"Zincir": [_chunk(page=7, score=0.03)]})
    api = _exam_api(make_api, settings, retriever)
    course_id = _course(api)

    response = api.client.post(
        f"/api/courses/{course_id}/exam-analyze",
        files={"file": ("vize-2024.pdf", b"%PDF-1.4 sahte", "application/pdf")},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["source"] == "pdf"
    assert payload["file_name"] == "vize-2024.pdf"
    assert payload["question_count"] == 3
    assert extracted["suffix"] == ".pdf"
    assert "1 tablo" in payload["warnings"][0]


def test_exam_analyze_pdf_without_text_is_rejected(make_api, settings, monkeypatch) -> None:
    from app.routers import exam as exam_router
    from app.services.pdf_service import PdfExtraction

    monkeypatch.setattr(
        exam_router.pdf_service,
        "extract_pdf",
        lambda path, _settings, **_kwargs: PdfExtraction(page_count=1, pages=[]),
    )
    api = _exam_api(make_api, settings, StubRetriever())
    course_id = _course(api)

    response = api.client.post(
        f"/api/courses/{course_id}/exam-analyze",
        files={"file": ("bos.pdf", b"%PDF-1.4", "application/pdf")},
    )

    assert response.status_code == 422
    assert "metin çıkarılamadı" in response.text
