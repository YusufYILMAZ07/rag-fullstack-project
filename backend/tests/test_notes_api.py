"""Ders notu (``/api/notes``) uçlarının sözleşme testleri.

Map-Reduce servisi ve Ollama sahtedir; yalnızca HTTP sözleşmesi, SSE olayları,
SQLite kalıcılığı ve md/pdf dışa aktarma doğrulanır.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import UpstreamError
from app.deps import get_note_service
from app.services.note_service import GeneratedNote

MARKDOWN = (
    "# Lineer Cebir — Ders Notu\n\n"
    "## Vektör Uzayları\n\n"
    "- Vektör uzayı, toplama ve skaler çarpma altında kapalı kümelerdir.\n"
    "- Lineer bağımsızlık, sıfır vektörünün tek çözüm olduğu durumdur.\n\n"
    "## Kaynaklar\n\n"
    "- **analiz.pdf** — s. 1\n"
)


class FakeNoteService:
    """``NoteService.generate`` yerine sabit Markdown üretir."""

    def __init__(self, markdown: str = MARKDOWN) -> None:
        self.markdown = markdown
        self.calls: list[dict[str, Any]] = []
        self.error: Exception | None = None

    async def generate(
        self,
        *,
        course_id: str,
        course_name: str,
        note_format,
        focus,
        document_ids=None,
        title=None,
        on_progress=None,
    ) -> GeneratedNote:
        self.calls.append(
            {
                "course_id": course_id,
                "course_name": course_name,
                "note_format": note_format,
                "focus": focus,
                "document_ids": document_ids,
                "title": title,
            }
        )
        if self.error is not None:
            raise self.error
        if on_progress is not None:
            for update in (
                {"stage": "planned", "message": "1 bölüm planlandı", "progress": 0.05},
                {
                    "stage": "map",
                    "index": 1,
                    "total": 2,
                    "message": "Bölüm 1/2 özetleniyor",
                    "progress": 0.5,
                },
                {
                    "stage": "reduce",
                    "index": 1,
                    "total": 1,
                    "message": "Ara özet birleştiriliyor",
                    "progress": 0.75,
                },
                {"stage": "final", "message": "Nihai not yazılıyor", "progress": 0.92},
            ):
                await on_progress(update)
        return GeneratedNote(
            markdown=self.markdown,
            title=title or f"{course_name} — Ders Notu",
            unit_count=2,
            duration_ms=1234,
            model="qwen2.5:3b",
            warnings=["Belge çok uzun: bölümler birleştirildi."],
            document_ids=["doc-1"],
        )


def _course(api: SimpleNamespace, name: str = "Lineer Cebir") -> str:
    response = api.client.post("/api/courses", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _create_note(api: SimpleNamespace, course_id: str, **overrides) -> dict:
    payload = {"course_id": course_id, "format": "detailed", "focus": "concepts"}
    payload.update(overrides)
    response = api.client.post("/api/notes", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def notes_api(make_api):
    service = FakeNoteService()
    return make_api({get_note_service: lambda: service}), service


def test_note_generation_persists_and_deletes(notes_api) -> None:
    api, service = notes_api
    course_id = _course(api)

    note = _create_note(
        api, course_id, format="quick_summary", focus="exam", title="Sınav Özeti"
    )

    assert note["title"] == "Sınav Özeti"
    assert note["course_id"] == course_id
    assert note["format"] == "quick_summary"
    assert note["focus"] == "exam"
    assert note["markdown"] == MARKDOWN.strip()
    assert note["char_count"] == len(MARKDOWN)
    assert note["model"] == "qwen2.5:3b"
    assert note["map_unit_count"] == 2
    assert note["source_document_ids"] == ["doc-1"]
    assert note["warnings"] == ["Belge çok uzun: bölümler birleştirildi."]

    assert service.calls[0]["course_name"] == "Lineer Cebir"
    assert service.calls[0]["note_format"] == "quick_summary"
    assert service.calls[0]["focus"] == "exam"
    assert service.calls[0]["title"] == "Sınav Özeti"

    listing = api.client.get(f"/api/notes?course_id={course_id}")
    assert listing.status_code == 200, listing.text
    assert [item["id"] for item in listing.json()] == [note["id"]]
    assert listing.json()[0]["excerpt"].startswith("# Lineer Cebir")

    single = api.client.get(f"/api/notes/{note['id']}")
    assert single.status_code == 200
    assert single.json()["markdown"] == MARKDOWN.strip()

    deleted = api.client.delete(f"/api/notes/{note['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["detail"]
    assert api.client.get(f"/api/notes/{note['id']}").status_code == 404


def test_note_generation_without_save_does_not_persist(notes_api) -> None:
    api, _ = notes_api
    course_id = _course(api)

    note = _create_note(api, course_id, save=False)

    assert note["id"]
    assert note["markdown"] == MARKDOWN.strip()
    assert api.client.get(f"/api/notes/{note['id']}").status_code == 404
    assert api.client.get(f"/api/notes?course_id={course_id}").json() == []


def test_note_stream_emits_stages_tokens_and_done(notes_api, parse_sse) -> None:
    api, _ = notes_api
    course_id = _course(api)

    response = api.client.post(
        "/api/notes/stream",
        json={"course_id": course_id, "format": "cornell", "focus": "formulas"},
        headers={"accept": "text/event-stream"},
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert "stage" in names
    assert "token" in names
    assert names[-1] == "done"

    stages = [data["stage"] for name, data in events if name == "stage"]
    assert "mapping" in stages
    assert "reducing" in stages
    assert "".join(
        data["text"] for name, data in events if name == "token"
    ) == MARKDOWN

    done = events[-1][1]
    assert done["saved"] is True
    assert done["format"] == "cornell"
    assert done["focus"] == "formulas"
    assert done["note"]["title"] == "Lineer Cebir — Ders Notu"
    assert api.client.get(f"/api/notes/{done['note']['id']}").status_code == 200


def test_note_stream_reports_service_error(make_api, parse_sse) -> None:
    service = FakeNoteService()
    service.error = UpstreamError("Yerel model yanıt vermedi.")
    api = make_api({get_note_service: lambda: service})
    course_id = _course(api)

    response = api.client.post(
        "/api/notes/stream", json={"course_id": course_id}
    )

    assert response.status_code == 200, response.text
    events = parse_sse(response.text)
    assert events[-1][0] == "error"
    assert "Yerel model" in events[-1][1]["message"]


def test_note_generation_error_returns_503(make_api) -> None:
    service = FakeNoteService()
    service.error = UpstreamError("Yerel model yanıt vermedi.")
    api = make_api({get_note_service: lambda: service})
    course_id = _course(api)

    response = api.client.post("/api/notes", json={"course_id": course_id})

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "upstream_unavailable"


def test_export_note_as_markdown(notes_api) -> None:
    api, _ = notes_api
    course_id = _course(api)
    note = _create_note(api, course_id, title="Sınav Özeti", format="quick_summary")

    response = api.client.get(f"/api/notes/{note['id']}/export?format=md")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/markdown")
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert "filename*=UTF-8''" in disposition
    assert ".md" in disposition
    assert response.text.startswith("# Sınav Özeti")
    assert "Format: quick_summary" in response.text


def test_export_note_as_pdf(notes_api) -> None:
    api, _ = notes_api
    course_id = _course(api)
    note = _create_note(api, course_id, title="Sınav Özeti")

    response = api.client.get(f"/api/notes/{note['id']}/export?format=pdf")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert ".pdf" in response.headers["content-disposition"]


def test_notes_error_cases(notes_api) -> None:
    api, _ = notes_api
    course_id = _course(api)

    assert api.client.get("/api/notes/yok").status_code == 404
    assert api.client.delete("/api/notes/yok").status_code == 404
    assert api.client.get("/api/notes/yok/export?format=md").status_code == 404
    assert api.client.get("/api/notes?course_id=yok").status_code == 404
    assert api.client.post("/api/notes", json={"course_id": "yok"}).status_code == 404
    assert (
        api.client.post(
            "/api/notes", json={"course_id": course_id, "format": "gecersiz"}
        ).status_code
        == 422
    )
    assert api.client.post("/api/notes", json={}).status_code == 422

    note = _create_note(api, course_id)
    assert (
        api.client.get(f"/api/notes/{note['id']}/export?format=docx").status_code == 422
    )
    assert (
        api.client.post("/api/notes/stream", json={"course_id": "yok"}).status_code
        == 404
    )
