"""Test yapılandırması.

Tüm testler geçici bir ``APP_DATA_DIR`` kullanır; gerçek ``data/`` klasörüne
(SQLite/Chroma) dokunulmaz. OCR testlerde kapalıdır (hızlı ve deterministik).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def isolated_data_dir(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    data_dir = tmp_path_factory.mktemp("app-data")
    os.environ["APP_DATA_DIR"] = str(data_dir)
    os.environ["APP_LOG_LEVEL"] = "WARNING"
    os.environ["APP_OCR_ENABLED"] = "false"

    from app.core.config import get_settings

    get_settings.cache_clear()
    yield data_dir
    get_settings.cache_clear()


@pytest.fixture()
def settings(isolated_data_dir: Path):
    from app.core.config import get_settings

    get_settings.cache_clear()
    return get_settings()


class FakeVectorStore:
    """ChromaDB yerine sayaç tutan sahte vektör deposu (API testleri)."""

    def __init__(self) -> None:
        self.deleted: list[str] = []
        self.course_chunks = 0

    async def delete_course(self, course_id: str) -> int:
        self.deleted.append(course_id)
        return self.course_chunks

    async def delete_document(self, document_id: str) -> int:
        self.deleted.append(document_id)
        return 0


class FakeBm25Store:
    """BM25 önbelleği yerine geçersiz kılma kaydı tutar."""

    def __init__(self) -> None:
        self.invalidated: list[str] = []

    async def invalidate(self, course_id: str) -> None:
        self.invalidated.append(course_id)


@pytest.fixture()
def api(settings, monkeypatch: pytest.MonkeyPatch):
    """Sahte servislerle uygulamayı ayağa kaldırır.

    Arka plan indeksleme (``run_ingest``) PDF/embedding hattını atlayacak şekilde
    değiştirilir: belge ``ready`` olur ve SSE kanalına ``done`` olayı yayınlanır.
    """
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app.core.enums import DocumentStatus
    from app.db.models import Document
    from app.db.session import get_session_factory
    from app.deps import get_ingest_service, get_progress_hub, reset_services
    from app.main import create_app
    from app.routers import documents as documents_router
    from app.services.ingest_service import IngestService
    from app.services.progress_hub import ProgressHub

    reset_services()
    vector_store = FakeVectorStore()
    bm25 = FakeBm25Store()
    ingest = IngestService(settings, vector_store, bm25, object())  # type: ignore[arg-type]
    hub = ProgressHub()

    async def fake_ingest(
        document_id: str,
        course_id: str,
        file_name: str,
        data: bytes,
        progress: ProgressHub,
    ) -> None:
        async with get_session_factory()() as session:
            document = await session.get(Document, document_id)
            assert document is not None
            document.status = DocumentStatus.READY.value
            document.chunk_count = 4
            await session.commit()
        await progress.publish(
            document_id, {"stage": "done", "message": "tamam", "progress": 1.0}
        )

    monkeypatch.setattr(documents_router, "run_ingest", fake_ingest)

    app = create_app()
    app.dependency_overrides[get_ingest_service] = lambda: ingest
    app.dependency_overrides[get_progress_hub] = lambda: hub
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            settings=settings,
            ingest=ingest,
            vector_store=vector_store,
            bm25=bm25,
            hub=hub,
        )
    reset_services()
