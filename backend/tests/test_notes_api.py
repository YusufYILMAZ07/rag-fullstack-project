"""Ders notu (``/api/notes``) uçlarının sözleşme testleri.

Map-Reduce servisi ve Ollama sahtedir; yalnızca HTTP sözleşmesi, SSE olayları,
SQLite kalıcılığı ve md/pdf dışa aktarma doğrulanır.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.errors import UpstreamError
from app.core.utils import utcnow
from app.db.models import Course, Note
from app.deps import get_note_service
from app.schemas.note import NoteGenerateRequest
from app.services.note_service import GeneratedNote

MARKDOWN = (
    "# Lineer Cebir — Ders Notu\n\n"
    "## Vektör Uzayları\n\n"
    "- Vektör uzayı, toplama ve skaler çarpma altında kapalı kümelerdir.\n"
    "- Lineer bağımsızlık, sıfır vektörünün tek çözüm olduğu durumdur.\n\n"
    "## Kaynaklar\n\n"
    "- **analiz.pdf** — s. 1\n"
)

#: Gerçek zamanlı akış testlerinde parça sınırı (senkron `chat` yanıtıyla aynı metin).
STREAM_CHUNK_CHARS = 80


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
        page_start=None,
        page_end=None,
        on_progress=None,
        on_token=None,
    ) -> GeneratedNote:
        self.calls.append(
            {
                "course_id": course_id,
                "course_name": course_name,
                "note_format": note_format,
                "focus": focus,
                "document_ids": document_ids,
                "title": title,
                "page_start": page_start,
                "page_end": page_end,
                "streamed": on_token is not None,
            }
        )
        if self.error is not None:
            raise self.error
        chunks = [
            self.markdown[start : start + STREAM_CHUNK_CHARS]
            for start in range(0, len(self.markdown), STREAM_CHUNK_CHARS)
        ] or [""]
        # İlk parça "reducing" aşamasından ÖNCE gönderilir: token'lar gerçekten
        # üretim sırasında mı yoksa iş bittikten sonra mı akıyor, ayırt edilebilsin.
        if on_progress is not None:
            for update in (
                {"stage": "planned", "message": "1 bölüm planlandı", "progress": 0.05},
                {
                    "stage": "condense",
                    "index": 1,
                    "total": 2,
                    "message": "Uzun bölüm 1/2 sıkıştırılıyor (parti 1/2)",
                    "progress": 0.08,
                },
                {
                    "stage": "map",
                    "index": 1,
                    "total": 2,
                    "message": "Bölüm 1/2 özetleniyor",
                    "progress": 0.5,
                },
            ):
                await on_progress(update)
        if on_token is not None:
            await on_token(chunks[0])
        if on_progress is not None:
            for update in (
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
        if on_token is not None:
            for chunk in chunks[1:]:
                await on_token(chunk)
        return GeneratedNote(
            markdown=self.markdown,
            title=title or f"{course_name} — Ders Notu",
            unit_count=2,
            duration_ms=1234,
            model="qwen2.5:3b",
            warnings=["Belge çok uzun: bölümler birleştirildi."],
            document_ids=["doc-1"],
        )


class _FakeTaskSession:
    """``async_sessionmaker`` yerine geçen, commit/kapanışı kaydeden sahte oturum."""

    def __init__(self) -> None:
        self.added: list[Any] = []
        self.committed = False
        self.closed = False

    async def __aenter__(self) -> _FakeTaskSession:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        self.closed = True
        return False

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        self.committed = True

    async def refresh(self, obj: Any) -> None:
        obj.id = "task-session-note"
        obj.created_at = obj.updated_at = utcnow()


class _CourseSession:
    """Yalnızca ders sorgusu için kullanılan sahte istek oturumu."""

    async def get(self, _model: object, ident: str) -> Course:
        return Course(id=ident, name="Lineer Cebir")


class _DisconnectableRequest:
    """``with_heartbeat`` kopma denetimini testten yönetmeyi sağlar."""

    def __init__(self) -> None:
        self.disconnected = False

    async def is_disconnected(self) -> bool:
        return self.disconnected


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
    api, service = notes_api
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

    # Servis gerçek zamanlı geri çağrıyla çalıştırıldı (sonradan parçalama yok).
    assert service.calls[0]["streamed"] is True

    stages = [data["stage"] for name, data in events if name == "stage"]
    assert "mapping" in stages
    assert "reducing" in stages
    assert "".join(
        data["text"] for name, data in events if name == "token"
    ) == MARKDOWN

    # İlk token, "reducing" aşamasından önce iletilir: akış gerçekten canlı.
    first_token = next(i for i, (name, _) in enumerate(events) if name == "token")
    first_reducing = next(
        i
        for i, (name, data) in enumerate(events)
        if name == "stage" and data["stage"] == "reducing"
    )
    assert first_token < first_reducing

    done = events[-1][1]
    assert done["saved"] is True
    assert done["format"] == "cornell"
    assert done["focus"] == "formulas"
    assert done["note"]["title"] == "Lineer Cebir — Ders Notu"
    assert api.client.get(f"/api/notes/{done['note']['id']}").status_code == 200


def test_note_stream_announces_route_and_condense_stage(notes_api, parse_sse) -> None:
    """İlk olay motor bilgisini taşır; ``condense`` aşaması düşürülmez.

    Regresyon: ``_STAGE_EVENTS`` içinde ``condense`` yoktu, bu olaylar sessizce
    atılıyor ve istemci uzun süre "%5" ekranında kalıyordu. Ayrıca motor rozeti
    için gerekli alanlar yalnızca ``done`` olayında geliyordu.
    """
    api, _ = notes_api
    course_id = _course(api)

    response = api.client.post(
        "/api/notes/stream",
        json={"course_id": course_id},
        headers={"accept": "text/event-stream"},
    )

    assert response.status_code == 200, response.text
    events = parse_sse(response.text)

    first_name, first = events[0]
    assert first_name == "stage"
    assert first["stage"] == "mapping"
    assert first["engine"] == "offline"
    assert first["provider"] == "ollama"
    assert first["model"] == api.settings.llm_model
    assert first["fallback_used"] is False
    assert first["fallback_reason"] == ""

    stages = [
        (data["stage"], data["message"]) for name, data in events if name == "stage"
    ]
    assert ("mapping", "Uzun bölüm 1/2 sıkıştırılıyor (parti 1/2)") in stages
    assert events[-1][0] == "done"


def test_note_stream_stage_events_refresh_route_on_fallback(make_api, parse_sse) -> None:
    """Buluttan yerele düşüldüğünde ara ``stage`` olayları güncel rotayı taşır."""
    from app.deps import get_llm
    from app.services.llm_router import RouteInfo

    class FallbackRouter:
        def route_info(self) -> RouteInfo:
            return RouteInfo(
                engine="offline",
                provider="ollama",
                model="qwen2.5:3b",
                fallback_used=True,
                fallback_reason="Bulut kotası doldu.",
            )

    service = FakeNoteService()
    api = make_api(
        {get_note_service: lambda: service, get_llm: lambda: FallbackRouter()}
    )
    course_id = _course(api)

    response = api.client.post("/api/notes/stream", json={"course_id": course_id})

    assert response.status_code == 200, response.text
    stages = [data for name, data in parse_sse(response.text) if name == "stage"]
    assert len(stages) >= 4  # ilk olay + planned + condense + map (+ reduce/final)
    for data in stages:
        assert data["engine"] == "offline"
        assert data["model"] == "qwen2.5:3b"
        assert data["fallback_used"] is True
        assert data["fallback_reason"] == "Bulut kotası doldu."


def test_note_stream_saves_with_isolated_task_session(
    notes_api, monkeypatch, parse_sse
) -> None:
    """Kayıt, istek oturumu yerine ayrı bir görev oturumunda commit edilir."""
    from app.routers import notes as notes_router

    api, _ = notes_api
    course_id = _course(api)
    sessions: list[_FakeTaskSession] = []

    def factory() -> _FakeTaskSession:
        session = _FakeTaskSession()
        sessions.append(session)
        return session

    monkeypatch.setattr(notes_router, "get_session_factory", lambda: factory)

    response = api.client.post("/api/notes/stream", json={"course_id": course_id})
    assert response.status_code == 200, response.text
    done = parse_sse(response.text)[-1][1]

    assert done["saved"] is True
    assert done["note"]["id"] == "task-session-note"
    assert len(sessions) == 1
    session = sessions[0]
    assert session.committed is True
    assert session.closed is True
    assert len(session.added) == 1 and isinstance(session.added[0], Note)
    assert session.added[0].course_id == course_id
    # Kayıt istek oturumuna yazılmadı: gerçek veritabanında kayıt yok.
    assert api.client.get("/api/notes/task-session-note").status_code == 404


async def test_note_stream_client_disconnect_cancels_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """İstemci kopunca kayıt iptal edilir ve görev oturumu yarım işlemle kapanır."""
    from app.routers import notes as notes_router

    class TokenThenReturnService:
        async def generate(
            self,
            *,
            course_id: str,
            course_name: str,
            note_format,
            focus,
            document_ids=None,
            title=None,
            page_start=None,
            page_end=None,
            on_progress=None,
            on_token=None,
        ) -> GeneratedNote:
            assert on_token is not None
            await on_token("ilk parça")
            return GeneratedNote(
                markdown="# Taslak\n",
                title="Taslak",
                unit_count=1,
                duration_ms=1,
                model="qwen2.5:3b",
            )

    class BlockingSession(_FakeTaskSession):
        """``commit`` aşamasında bekleyen oturum (kopma tam bu anda yakalanır)."""

        def __init__(self) -> None:
            super().__init__()
            self.commit_started = asyncio.Event()
            self.blocker = asyncio.Event()

        async def commit(self) -> None:
            self.commit_started.set()
            await self.blocker.wait()
            self.committed = True

    sessions: list[BlockingSession] = []

    def factory() -> BlockingSession:
        session = BlockingSession()
        sessions.append(session)
        return session

    monkeypatch.setattr(notes_router, "get_session_factory", lambda: factory)

    request = _DisconnectableRequest()
    response = await notes_router.stream_note(
        payload=NoteGenerateRequest(course_id="course-1"),
        request=request,  # type: ignore[arg-type]
        session=_CourseSession(),  # type: ignore[arg-type]
        notes=TokenThenReturnService(),  # type: ignore[arg-type]
    )
    iterator = response.body_iterator

    first = await asyncio.wait_for(anext(iterator), timeout=1)
    assert "event: stage" in first
    token_frame = await asyncio.wait_for(anext(iterator), timeout=1)
    assert "event: token" in token_frame and "ilk parça" in token_frame

    for _ in range(100):
        if sessions:
            break
        await asyncio.sleep(0.01)
    assert len(sessions) == 1
    session = sessions[0]
    await asyncio.wait_for(session.commit_started.wait(), timeout=1)

    # İstemci bağlantıyı kopardı: üst jeneratör kapanınca görev iptal edilmeli.
    request.disconnected = True
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(iterator), timeout=1)

    assert session.closed is True
    assert session.committed is False
    assert len(session.added) == 1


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
