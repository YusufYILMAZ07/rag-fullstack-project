"""Feynman aktif öğrenme (``/api/.../feynman``) uçlarının testleri.

LLM ve getirim sahtedir; SQLite, atıf üretimi ve JSON doğrulaması gerçektir.
Bozuk JSON'da servis içi 1 retry ile 503 davranışı ayrıca doğrulanır.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import NotFoundError, UpstreamError
from app.deps import get_feynman_service
from app.rag.retriever import RetrievedChunk
from app.services.feynman_service import FeynmanService

TOPIC = "Zincir kuralı"
EXPLANATION = (
    "Zincir kuralı bileşke fonksiyonun türevini alır. Dış fonksiyonun türevini iç "
    "fonksiyonun türeviyle toplarız, bu yüzden sıra önemli değildir."
)

GOOD_JSON = (
    '{"score": 78,'
    ' "missing_points": ["İç fonksiyonun türevi çarpılır", "  ", "iç fonksiyonun türevi çarpılır"],'
    ' "misconceptions": [{"misconception": "Türevler toplanır",'
    ' "correction": "Dış ve iç türev çarpılır.", "severity": "high"}],'
    ' "feedback": "Çarpım kısmını karıştırdın [analiz.pdf, s. 4].",'
    ' "follow_up_question": "Neden toplama değil çarpma kullanılır?"}'
)


class StubRetriever:
    """``HybridRetriever`` yerine sabit parçalar döndüren sahte getirici."""

    def __init__(self, chunks: list[RetrievedChunk] | None = None) -> None:
        self.chunks = chunks if chunks is not None else [_chunk()]
        self.queries: list[str] = []

    async def retrieve(
        self,
        query: str,
        *,
        course_id: str,
        document_ids: list[str] | None = None,
        top_k: int | None = None,
    ) -> list[RetrievedChunk]:
        self.queries.append(query)
        return list(self.chunks)


def _chunk(page: int = 4) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"chunk-{page}",
        text="Zincir kuralında dış türev ile iç türev çarpılır.",
        metadata={"doc_id": "doc-1", "file_name": "analiz.pdf", "page_number": page},
        fused_score=0.91,
    )


class FakeLlm:
    """Geçerli JSON döndüren sahte LLM (rota kaydı yapmaz)."""

    def __init__(self, reply: str = GOOD_JSON) -> None:
        self.reply = reply
        self.calls = 0
        self.messages: list[list[dict[str, str]]] = []

    @property
    def model(self) -> str:
        return "test-model"

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        format: str | None = None,
    ) -> str:
        self.calls += 1
        self.messages.append(messages)
        return self.reply


def _course(api: SimpleNamespace, name: str = "Analiz") -> str:
    response = api.client.post("/api/courses", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture()
def feynman_api(make_api, settings):
    retriever = StubRetriever()
    llm = FakeLlm()
    service = FeynmanService(settings, retriever, llm)  # type: ignore[arg-type]
    api = make_api({get_feynman_service: lambda: service})
    api.retriever = retriever
    api.llm = llm
    return api


def _evaluate(api: SimpleNamespace, course_id: str, **overrides: Any):
    payload = {"topic": TOPIC, "explanation": EXPLANATION, **overrides}
    return api.client.post(f"/api/courses/{course_id}/feynman/evaluate", json=payload)


def test_evaluate_returns_score_misconceptions_and_citations(feynman_api) -> None:
    api = feynman_api
    course_id = _course(api)

    response = _evaluate(api, course_id)

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["course_id"] == course_id
    assert payload["topic"] == TOPIC
    assert payload["score"] == 78
    assert payload["mastery"] == "proficient"
    assert payload["mastery_label"] == "İyi"
    assert payload["passed"] is True
    assert payload["misconception_count"] == 1
    assert payload["feedback"].startswith("Çarpım")
    # Boş/tekrarlı maddeler temizlenir, sıra korunur.
    assert payload["missing_points"] == ["İç fonksiyonun türevi çarpılır"]
    assert payload["follow_up_question"] == "Neden toplama değil çarpma kullanılır?"

    misconception = payload["misconceptions"][0]
    assert misconception["misconception"] == "Türevler toplanır"
    assert misconception["correction"] == "Dış ve iç türev çarpılır."
    assert misconception["severity"] == "high"
    assert misconception["severity_label"] == "Yüksek"

    # Atıflar modelden değil, getirilen parçadan üretilir (deterministik).
    assert [item["label"] for item in payload["citations"]] == ["[analiz.pdf, s. 4]"]
    assert payload["retrieved_chunks"] == 1
    assert payload["model"] == "test-model"
    assert payload["engine"] == ""

    assert api.llm.calls == 1
    assert api.retriever.queries[0].startswith(TOPIC)
    system_prompt = api.llm.messages[0][0]["content"]
    assert "JSON" in system_prompt
    assert "analiz.pdf" in api.llm.messages[0][1]["content"]


def test_history_and_delete_flow(feynman_api) -> None:
    api = feynman_api
    course_id = _course(api)
    first = _evaluate(api, course_id).json()
    second = _evaluate(api, course_id, topic="Türev tanımı").json()

    history = api.client.get(f"/api/courses/{course_id}/feynman/history")
    assert history.status_code == 200, history.text
    rows = history.json()
    assert [row["id"] for row in rows] == [second["id"], first["id"]]
    assert rows[0]["explanation"] == EXPLANATION
    assert rows[0]["mastery_label"] == "İyi"

    limited = api.client.get(f"/api/courses/{course_id}/feynman/history", params={"limit": 1})
    assert limited.status_code == 200, limited.text
    assert [row["id"] for row in limited.json()] == [second["id"]]
    zero_limit = api.client.get(f"/api/courses/{course_id}/feynman/history", params={"limit": 0})
    assert zero_limit.status_code == 422

    deleted = api.client.delete(f"/api/feynman/{first['id']}")
    assert deleted.status_code == 204, deleted.text
    remaining = api.client.get(f"/api/courses/{course_id}/feynman/history").json()
    assert [row["id"] for row in remaining] == [second["id"]]

    assert api.client.delete(f"/api/feynman/{first['id']}").status_code == 404
    assert api.client.delete("/api/feynman/yok").status_code == 404

    empty = _course(api, name="Boş Ders")
    assert api.client.get(f"/api/courses/{empty}/feynman/history").json() == []


def test_evaluate_without_indexed_content_returns_404(feynman_api) -> None:
    api = feynman_api
    api.retriever.chunks = []
    course_id = _course(api)

    response = _evaluate(api, course_id)

    assert response.status_code == 404, response.text
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["details"]["course_id"] == course_id
    assert api.llm.calls == 0


def test_evaluate_error_cases(feynman_api) -> None:
    api = feynman_api
    course_id = _course(api)

    assert _evaluate(api, "yok").status_code == 404

    short = _evaluate(api, course_id, explanation="kısa")
    assert short.status_code == 422
    assert short.json()["error"]["code"] == "validation_error"

    assert _evaluate(api, course_id, topic="").status_code == 422
    assert _evaluate(api, course_id, top_k=0).status_code == 422
    assert _evaluate(api, course_id, top_k=21).status_code == 422
    assert api.client.get("/api/courses/yok/feynman/history").status_code == 404


class FlakyLlm(FakeLlm):
    """İlk çağrıda bozuk JSON, ikinci çağrıda geçerli JSON döndürür."""

    def __init__(self) -> None:
        super().__init__(reply=GOOD_JSON)

    async def chat(self, messages, *, temperature=None, format=None) -> str:
        self.calls += 1
        self.messages.append(messages)
        if self.calls == 1:
            return "Üzgünüm, değerlendirme üretemedim."
        return self.reply


class BrokenLlm(FakeLlm):
    """Her çağrıda geçersiz JSON döndürür (şema dışı puan)."""

    def __init__(self) -> None:
        super().__init__(reply='{"score": 140, "feedback": "olmadı"}')

    async def chat(self, messages, *, temperature=None, format=None) -> str:
        self.calls += 1
        self.messages.append(messages)
        return self.reply


async def test_feynman_service_retries_broken_json_once(settings) -> None:
    llm = FlakyLlm()
    retriever = StubRetriever()
    service = FeynmanService(settings, retriever, llm)  # type: ignore[arg-type]

    result = await service.evaluate(
        topic=TOPIC, explanation=EXPLANATION, course_id="course-1", course_name="Analiz"
    )

    assert llm.calls == 2
    assert result.score == 78
    assert result.mastery.value == "proficient"
    assert result.model == "test-model"
    assert [citation.label for citation in result.citations] == ["[analiz.pdf, s. 4]"]
    assert result.retrieved_chunks == 1
    assert len(result.misconceptions) == 1
    assert result.misconceptions[0].severity == "high"


async def test_feynman_service_raises_upstream_error_after_two_attempts(settings) -> None:
    llm = BrokenLlm()
    service = FeynmanService(settings, StubRetriever(), llm)  # type: ignore[arg-type]

    with pytest.raises(UpstreamError) as excinfo:
        await service.evaluate(topic=TOPIC, explanation=EXPLANATION, course_id="course-1")

    assert "Feynman" in excinfo.value.message
    assert llm.calls == 2


async def test_feynman_service_requires_indexed_content(settings) -> None:
    llm = FakeLlm()
    service = FeynmanService(settings, StubRetriever([]), llm)  # type: ignore[arg-type]

    with pytest.raises(NotFoundError) as excinfo:
        await service.evaluate(topic=TOPIC, explanation=EXPLANATION, course_id="course-1")

    assert "indekslenmiş" in excinfo.value.message
    assert llm.calls == 0
