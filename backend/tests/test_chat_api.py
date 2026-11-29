"""Sohbet (``/api/chat``) uçlarının sözleşme testleri.

RAG servisi (getirim + LLM) sahtedir; kaynak atıfları, SSE olayları ve sohbet
geçmişinin SQLite'a yazılması doğrulanır.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import UpstreamError
from app.deps import get_qa_service
from app.rag.qa import QaAnswer
from app.schemas.chat import Citation

CITATION = Citation(
    doc_id="doc-1",
    file_name="analiz.pdf",
    page_number=4,
    chunk_id="chunk-1",
    snippet="Türev, fonksiyonun anlık değişim oranıdır.",
    score=0.91,
)

STREAM_ANSWER = "Türev, fonksiyonun ... [analiz.pdf, s. 4]"


class FakeQaService:
    """``QaService`` yerine sabit, atıflı yanıt üretir."""

    def __init__(self) -> None:
        self.answer_calls: list[dict[str, Any]] = []
        self.stream_calls: list[dict[str, Any]] = []
        self.error: Exception | None = None
        self.error_event: str | None = None

    async def answer(
        self,
        *,
        question: str,
        course_id: str,
        document_ids=None,
        top_k=None,
        history=(),
    ) -> QaAnswer:
        self.answer_calls.append(
            {
                "question": question,
                "course_id": course_id,
                "document_ids": document_ids,
                "top_k": top_k,
                "history": list(history),
            }
        )
        if self.error is not None:
            raise self.error
        return QaAnswer(
            answer=f"{question} [analiz.pdf, s. 4]",
            citations=[CITATION],
            used_chunks=[object()],
            model="qwen2.5:3b",
            latency_ms=42,
            grounded=True,
        )

    async def stream_answer(
        self,
        *,
        question: str,
        course_id: str,
        document_ids=None,
        top_k=None,
        history=(),
    ):
        self.stream_calls.append(
            {
                "question": question,
                "course_id": course_id,
                "document_ids": document_ids,
                "top_k": top_k,
                "history": list(history),
            }
        )
        if self.error is not None:
            raise self.error
        if self.error_event is not None:
            yield {"event": "error", "data": {"message": self.error_event}}
            return
        payload = CITATION.model_dump(mode="json")
        yield {"event": "meta", "data": {"model": "qwen2.5:3b", "retrieved_chunks": 1}}
        yield {"event": "citations", "data": {"citations": [payload]}}
        yield {"event": "token", "data": {"text": "Türev, "}}
        yield {"event": "token", "data": {"text": "fonksiyonun ... [analiz.pdf, s. 4]"}}
        yield {
            "event": "done",
            "data": {
                "latency_ms": 42,
                "model": "qwen2.5:3b",
                "citations": [payload],
                "grounded": True,
            },
        }


def _course(api: SimpleNamespace, name: str = "Analiz") -> str:
    response = api.client.post("/api/courses", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture()
def chat_api(make_api):
    service = FakeQaService()
    return make_api({get_qa_service: lambda: service}), service


def _ask(api: SimpleNamespace, course_id: str, question="Türev nedir?", **extra):
    payload = {"course_id": course_id, "question": question}
    payload.update(extra)
    return api.client.post("/api/chat/ask", json=payload)


def _history(api: SimpleNamespace, course_id: str, **params):
    return api.client.get(f"/api/courses/{course_id}/chat/history", params=params)


def test_ask_returns_citations_and_saves_history(chat_api) -> None:
    api, service = chat_api
    course_id = _course(api)

    response = _ask(api, course_id)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["answer"] == "Türev nedir? [analiz.pdf, s. 4]"
    assert payload["grounded"] is True
    assert payload["model"] == "qwen2.5:3b"
    assert payload["retrieved_chunks"] == 1
    assert payload["latency_ms"] == 42
    assert payload["session_id"]
    assert payload["citations"][0]["label"] == "[analiz.pdf, s. 4]"
    assert payload["citations"][0]["doc_id"] == "doc-1"

    assert service.answer_calls[0]["course_id"] == course_id
    assert service.answer_calls[0]["question"] == "Türev nedir?"

    history = _history(api, course_id)
    assert history.status_code == 200, history.text
    messages = history.json()
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "Türev nedir?"
    assert messages[1]["content"] == payload["answer"]
    assert messages[1]["citations"][0]["file_name"] == "analiz.pdf"
    assert messages[1]["session_id"] == payload["session_id"]

    filtered = _history(api, course_id, session_id=payload["session_id"])
    assert len(filtered.json()) == 2


def test_ask_reuses_session_and_passes_history(chat_api) -> None:
    api, service = chat_api
    course_id = _course(api)
    first = _ask(api, course_id).json()

    second = _ask(api, course_id, question="İntegral nedir?", session_id=first["session_id"])

    assert second.status_code == 200, second.text
    assert second.json()["session_id"] == first["session_id"]
    assert len(service.answer_calls[1]["history"]) == 2
    assert service.answer_calls[1]["history"][0] == ("user", "Türev nedir?")
    assert len(_history(api, course_id).json()) == 4


def test_ask_stream_emits_sse_events_and_saves_history(chat_api, parse_sse) -> None:
    api, _ = chat_api
    course_id = _course(api)

    response = api.client.post(
        "/api/chat/ask/stream",
        json={"course_id": course_id, "question": "Türev nedir?"},
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names == ["meta", "citations", "token", "token", "done"]

    meta = events[0][1]
    assert meta["model"] == "qwen2.5:3b"
    assert meta["session_id"]
    assert events[1][1]["citations"][0]["label"] == "[analiz.pdf, s. 4]"
    assert "".join(data["text"] for name, data in events if name == "token") == STREAM_ANSWER
    done = events[-1][1]
    assert done["session_id"] == meta["session_id"]
    assert done["grounded"] is True

    messages = _history(api, course_id).json()
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert messages[1]["content"] == STREAM_ANSWER
    assert messages[1]["latency_ms"] == 42


def test_ask_with_stream_flag_returns_sse(chat_api, parse_sse) -> None:
    api, _ = chat_api
    course_id = _course(api)

    response = _ask(api, course_id, stream=True)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert [name for name, _ in parse_sse(response.text)][-1] == "done"


def test_clear_chat_history(chat_api) -> None:
    api, _ = chat_api
    course_id = _course(api)
    _ask(api, course_id)
    _ask(api, course_id)

    response = api.client.delete(f"/api/courses/{course_id}/chat/history")

    assert response.status_code == 200, response.text
    assert "4 mesaj" in response.json()["detail"]
    assert _history(api, course_id).json() == []


def test_chat_stream_error_event_is_forwarded(make_api, parse_sse) -> None:
    service = FakeQaService()
    service.error_event = "Getirim sırasında hata oluştu."
    api = make_api({get_qa_service: lambda: service})
    course_id = _course(api)

    response = api.client.post(
        "/api/chat/ask/stream",
        json={"course_id": course_id, "question": "Türev nedir?"},
    )

    assert response.status_code == 200, response.text
    events = parse_sse(response.text)
    assert events[-1][0] == "error"
    assert "Getirim" in events[-1][1]["message"]
    assert _history(api, course_id).json() == []


def test_ask_service_error_returns_503(make_api) -> None:
    service = FakeQaService()
    service.error = UpstreamError("Yerel LLM servisine ulaşılamadı.")
    api = make_api({get_qa_service: lambda: service})
    course_id = _course(api)

    response = _ask(api, course_id)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "upstream_unavailable"
    assert response.json()["error"]["message"] == "Yerel LLM servisine ulaşılamadı."


def test_chat_error_cases(chat_api) -> None:
    api, _ = chat_api
    course_id = _course(api)

    assert api.client.post(
        "/api/chat/ask", json={"course_id": "yok", "question": "Türev nedir?"}
    ).status_code == 404
    assert api.client.post(
        "/api/chat/ask", json={"course_id": course_id, "question": "a"}
    ).status_code == 422
    assert api.client.post("/api/chat/ask", json={"course_id": course_id}).status_code == 422
    assert api.client.post(
        "/api/chat/ask/stream", json={"course_id": "yok", "question": "Türev nedir?"}
    ).status_code == 404
    assert api.client.get("/api/courses/yok/chat/history").status_code == 404
    assert api.client.delete("/api/courses/yok/chat/history").status_code == 404
