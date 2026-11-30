"""Çalışma seti (``/api/study``, ``/api/flashcards``) uçlarının testleri.

Flashcard/quiz üretimi sahtedir; SM-2 tekrar takvimi gerçek ``srs`` modülüyle
çalışır. Bozuk LLM JSON'unda servis içi 1 retry ayrıca doğrulanır.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import UpstreamError
from app.deps import get_note_service, get_study_service
from app.services.note_service import GeneratedNote
from app.services.study_service import (
    StudyCard,
    StudyQuestion,
    StudyService,
    StudySet,
)

LONG_TEXT = (
    "Türev, bir fonksiyonun anlık değişim oranını verir. Limit tanımıyla ifade edilir.\n\n"
    "İntegral, türevin ters işlemidir ve alan hesabında kullanılır. Belirli integral, "
    "bir aralıktaki toplam değişimi verir.\n\n"
    "Zincir kuralı, bileşke fonksiyonların türevini hesaplamayı sağlar; dış fonksiyonun "
    "türevi iç fonksiyonun türeviyle çarpılır. Bu kural türev problemlerinin temelidir."
)


class FakeNoteGenerator:
    """Not üretimini sabit uzun metinle taklit eder (çalışma seti kaynağı)."""

    async def generate(self, **kwargs) -> GeneratedNote:
        title = kwargs.get("title") or f"{kwargs.get('course_name', 'Ders')} — Ders Notu"
        return GeneratedNote(
            markdown=f"# {title}\n\n{LONG_TEXT}",
            title=title,
            unit_count=1,
            duration_ms=10,
            model="qwen2.5:3b",
            document_ids=["doc-1"],
        )


class FakeStudyService:
    """``StudyService.generate`` yerine deterministik kart/soru döndürür."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.error: Exception | None = None

    async def generate(
        self,
        *,
        source_text: str,
        course_name: str,
        card_count: int = 10,
        question_count: int = 5,
        on_progress=None,
    ) -> StudySet:
        self.calls.append(
            {
                "source_text": source_text,
                "course_name": course_name,
                "card_count": card_count,
                "question_count": question_count,
            }
        )
        if self.error is not None:
            raise self.error
        cards = [
            StudyCard(
                front=f"Kart {index + 1}: Türev nedir?",
                back=f"Anlık değişim oranı ({index + 1}).",
                source="analiz.pdf, s. 2",
            )
            for index in range(min(card_count, 2))
        ]
        questions = [
            StudyQuestion(
                question=f"Soru {index + 1}: Türevin tanımı hangisidir?",
                options=["Limit", "Toplam", "Çarpım", "Bölüm"],
                answer_index=0,
                explanation="Türev limit ile tanımlanır.",
                source="analiz.pdf, s. 3",
            )
            for index in range(min(question_count, 1))
        ]
        return StudySet(cards=cards, questions=questions, model="qwen2.5:3b")


def _course(api: SimpleNamespace, name: str = "Analiz") -> str:
    response = api.client.post("/api/courses", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _note(api: SimpleNamespace, course_id: str) -> dict:
    response = api.client.post("/api/notes", json={"course_id": course_id})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def study_api(make_api):
    notes = FakeNoteGenerator()
    service = FakeStudyService()
    api = make_api(
        {
            get_note_service: lambda: notes,
            get_study_service: lambda: service,
        }
    )
    return api, service


def _generate(api: SimpleNamespace, payload: dict):
    return api.client.post("/api/study/generate", json=payload)


def test_generate_from_note_persists_cards_and_quiz(study_api) -> None:
    api, service = study_api
    course_id = _course(api)
    note = _note(api, course_id)

    response = _generate(
        api,
        {"course_id": course_id, "note_id": note["id"], "card_count": 2, "question_count": 1},
    )

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["course_id"] == course_id
    assert payload["note_id"] == note["id"]
    assert payload["model"] == "qwen2.5:3b"
    assert len(payload["flashcards"]) == 2
    assert len(payload["quiz"]) == 1

    card = payload["flashcards"][0]
    assert card["front"].startswith("Kart 1")
    assert card["source_ref"] == "analiz.pdf, s. 2"
    assert card["ease_factor"] == 2.5
    assert card["repetitions"] == 0

    question = payload["quiz"][0]
    assert len(question["options"]) == 4
    assert question["correct_index"] == 0
    assert question["explanation"]

    assert service.calls[0]["course_name"] == "Analiz"
    assert service.calls[0]["card_count"] == 2
    assert service.calls[0]["question_count"] == 1
    assert service.calls[0]["source_text"].startswith("# Analiz")

    listed = api.client.get(f"/api/courses/{course_id}/flashcards")
    assert listed.status_code == 200, listed.text
    assert {item["id"] for item in listed.json()} == {
        card["id"] for card in payload["flashcards"]
    }


def test_generate_from_course_vectors(study_api) -> None:
    api, service = study_api
    course_id = _course(api)
    api.vector_store.records = [SimpleNamespace(text=LONG_TEXT, metadata={})]

    response = _generate(api, {"course_id": course_id, "card_count": 1, "question_count": 0})

    assert response.status_code == 201, response.text
    assert len(response.json()["flashcards"]) == 1
    assert response.json()["note_id"] is None
    assert service.calls[0]["source_text"] == LONG_TEXT


def test_generate_requires_indexed_content(study_api) -> None:
    api, _ = study_api
    course_id = _course(api)

    response = _generate(api, {"course_id": course_id})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"]["min_chars"] == 200


def test_due_cards_and_sm2_review_flow(study_api) -> None:
    api, _ = study_api
    course_id = _course(api)
    api.vector_store.records = [SimpleNamespace(text=LONG_TEXT, metadata={})]
    cards = _generate(
        api, {"course_id": course_id, "card_count": 2, "question_count": 0}
    ).json()["flashcards"]

    due = api.client.get("/api/study/due", params={"course_id": course_id})
    assert due.status_code == 200, due.text
    assert {item["id"] for item in due.json()} == {card["id"] for card in cards}

    first = due.json()[0]
    reviewed = api.client.post(
        f"/api/flashcards/{first['id']}/review", json={"quality": 5}
    )
    assert reviewed.status_code == 200, reviewed.text
    result = reviewed.json()
    assert result["id"] == first["id"]
    assert result["interval_days"] == 1
    assert result["repetitions"] == 1
    assert result["ease_factor"] > 2.5
    assert datetime.fromisoformat(result["due_at"]) > datetime.now(UTC)

    remaining = api.client.get("/api/study/due", params={"course_id": course_id}).json()
    assert {item["id"] for item in remaining} == {
        card["id"] for card in cards if card["id"] != first["id"]
    }

    second = api.client.post(
        f"/api/flashcards/{first['id']}/review", json={"quality": 5}
    )
    assert second.status_code == 200
    assert second.json()["interval_days"] == 6
    assert second.json()["repetitions"] == 2

    failed = api.client.post(
        f"/api/flashcards/{first['id']}/review", json={"quality": 1}
    )
    assert failed.status_code == 200
    assert failed.json()["repetitions"] == 0
    assert failed.json()["interval_days"] == 1
    due_at = datetime.fromisoformat(failed.json()["due_at"])
    assert due_at - datetime.now(UTC) <= timedelta(days=1, minutes=1)


def test_quiz_endpoint_returns_persisted_questions(study_api) -> None:
    api, _ = study_api
    course_id = _course(api)
    api.vector_store.records = [SimpleNamespace(text=LONG_TEXT, metadata={})]
    generated = _generate(
        api, {"course_id": course_id, "card_count": 1, "question_count": 1}
    )
    assert generated.status_code == 201, generated.text
    expected = generated.json()["quiz"]
    assert len(expected) == 1

    response = api.client.get(f"/api/courses/{course_id}/quiz")

    assert response.status_code == 200, response.text
    questions = response.json()
    assert {item["id"] for item in questions} == {item["id"] for item in expected}
    first = questions[0]
    assert len(first["options"]) == 4
    assert first["correct_index"] == 0
    assert first["explanation"] == "Türev limit ile tanımlanır."
    assert first["source_ref"] == "analiz.pdf, s. 3"
    assert first["course_id"] == course_id

    limited = api.client.get(f"/api/courses/{course_id}/quiz", params={"limit": 1})
    assert limited.status_code == 200, limited.text
    assert len(limited.json()) == 1

    skipped = api.client.get(
        f"/api/courses/{course_id}/quiz", params={"limit": 1, "offset": 1}
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json() == []

    assert (
        api.client.get(
            f"/api/courses/{course_id}/quiz", params={"limit": 201}
        ).status_code
        == 422
    )
    assert (
        api.client.get(
            f"/api/courses/{course_id}/quiz", params={"offset": -1}
        ).status_code
        == 422
    )

    empty_course = _course(api, name="Boş Ders")
    empty = api.client.get(f"/api/courses/{empty_course}/quiz")
    assert empty.status_code == 200
    assert empty.json() == []

    assert api.client.get("/api/courses/yok/quiz").status_code == 404
    assert (
        api.client.get(f"/api/courses/{course_id}/quiz", params={"limit": 0}).status_code
        == 422
    )


def test_study_error_cases(study_api) -> None:
    api, _ = study_api
    course_id = _course(api)

    assert _generate(api, {"course_id": "yok"}).status_code == 404
    assert (
        _generate(api, {"course_id": course_id, "note_id": "yok"}).status_code == 404
    )

    other_course = _course(api, name="Fizik")
    other_note = _note(api, other_course)
    assert (
        _generate(
            api, {"course_id": course_id, "note_id": other_note["id"]}
        ).status_code
        == 404
    )

    assert api.client.get("/api/study/due", params={"course_id": "yok"}).status_code == 404
    assert api.client.get("/api/courses/yok/flashcards").status_code == 404
    assert (
        api.client.post("/api/flashcards/yok/review", json={"quality": 4}).status_code
        == 404
    )
    assert _generate(api, {"course_id": course_id, "card_count": 0}).status_code == 422
    assert _generate(api, {"course_id": course_id, "card_count": 51}).status_code == 422


def test_study_generation_upstream_error_returns_503(make_api) -> None:
    notes = FakeNoteGenerator()
    service = FakeStudyService()
    service.error = UpstreamError("Model geçerli flashcard üretemedi.")
    api = make_api({get_note_service: lambda: notes, get_study_service: lambda: service})
    course_id = _course(api)
    note = _note(api, course_id)

    response = _generate(api, {"course_id": course_id, "note_id": note["id"]})

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "upstream_unavailable"


def test_review_quality_out_of_range_returns_422(study_api) -> None:
    api, _ = study_api
    course_id = _course(api)
    api.vector_store.records = [SimpleNamespace(text=LONG_TEXT, metadata={})]
    card = _generate(api, {"course_id": course_id, "card_count": 1, "question_count": 0})
    card_id = card.json()["flashcards"][0]["id"]

    assert (
        api.client.post(f"/api/flashcards/{card_id}/review", json={"quality": 9}).status_code
        == 422
    )


class FlakyLlm:
    """İlk çağrıda bozuk JSON, ikinci çağrıda geçerli JSON döndürür."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def model(self) -> str:
        return "qwen2.5:3b"

    async def chat(self, messages, *, temperature=None, format=None) -> str:
        self.calls += 1
        if self.calls == 1:
            return "Üzgünüm, JSON üretemedim."
        return (
            '{"cards": [{"front": "Türev nedir?", "back": "Anlık değişim oranı.", '
            '"source": "s. 2"}], "questions": []}'
        )


async def test_study_service_retries_broken_json_once(settings) -> None:
    llm = FlakyLlm()
    service = StudyService(settings, llm)  # type: ignore[arg-type]

    result = await service.generate(
        source_text=LONG_TEXT, course_name="Analiz", card_count=1, question_count=0
    )

    assert llm.calls == 2
    assert [card.front for card in result.cards] == ["Türev nedir?"]


class EmptyLlm:
    """Her çağrıda geçerli ama boş JSON döndürür (kart/soru yok)."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def model(self) -> str:
        return "qwen2.5:3b"

    async def chat(self, messages, *, temperature=None, format=None) -> str:
        self.calls += 1
        return '{"cards": [], "questions": []}'


async def test_study_service_raises_when_only_quiz_requested_but_empty(settings) -> None:
    """``card_count=0, question_count>0`` iken boş yanıt sessizce yutulmamalı."""
    llm = EmptyLlm()
    service = StudyService(settings, llm)  # type: ignore[arg-type]

    with pytest.raises(UpstreamError) as excinfo:
        await service.generate(
            source_text=LONG_TEXT, course_name="Analiz", card_count=0, question_count=1
        )

    assert "quiz" in excinfo.value.message.lower()
    assert llm.calls == 2  # boş JSON için bir kez yeniden denendi
