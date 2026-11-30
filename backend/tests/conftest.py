"""Test yapılandırması.

Tüm testler geçici bir ``APP_DATA_DIR`` kullanır; gerçek ``data/`` klasörüne
(SQLite/Chroma) dokunulmaz. OCR testlerde kapalıdır (hızlı ve deterministik).

``make_api`` fabrikası, router testlerinde servisleri (Ollama/Chroma/PDF hattı
yerine) sahte nesnelerle değiştirmeyi sağlar; ``parse_sse`` SSE gövdesini
``(event, data)`` çiftlerine ayırır.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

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


@pytest.fixture(autouse=True)
def reset_ollama_model_cache() -> Iterator[None]:
    """Ollama model listesi TTL önbelleğinin testler arasında sızmasını önler."""
    from app.services.ollama import clear_model_cache

    clear_model_cache()
    yield
    clear_model_cache()


class FakeVectorStore:
    """ChromaDB yerine sayaç tutan sahte vektör deposu (API testleri)."""

    def __init__(self) -> None:
        self.deleted: list[str] = []
        self.course_chunks = 0
        self.records: list[Any] = []

    async def delete_course(self, course_id: str) -> int:
        self.deleted.append(course_id)
        return self.course_chunks

    async def delete_document(self, document_id: str) -> int:
        self.deleted.append(document_id)
        return 0

    async def fetch_all(self, *, where: dict[str, Any] | None = None) -> list[Any]:
        """Ders içeriği (not olmadan çalışma seti üretimi) için sahte parçalar."""
        return list(self.records)


class FakeBm25Store:
    """BM25 önbelleği yerine geçersiz kılma kaydı tutar."""

    def __init__(self) -> None:
        self.invalidated: list[str] = []

    async def invalidate(self, course_id: str) -> None:
        self.invalidated.append(course_id)


@contextlib.contextmanager
def _api_client(settings, monkeypatch: pytest.MonkeyPatch, overrides=None):
    """Sahte indeksleme servisleriyle bir TestClient açar.

    Arka plan indeksleme (``run_ingest``) PDF/embedding hattını atlayacak şekilde
    değiştirilir: belge ``ready`` olur ve SSE kanalına ``done`` olayı yayınlanır.
    ``overrides`` ile ek ``Depends`` sağlayıcıları (not/sohbet/çalışma servisleri)
    değiştirilebilir.
    """
    from fastapi.testclient import TestClient

    from app.core.enums import DocumentStatus
    from app.db.models import Document
    from app.db.session import get_session_factory
    from app.deps import get_ingest_service, get_progress_hub, get_vector_store, reset_services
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
        # İçeriğinde ``FAIL-INGEST`` geçen PDF'ler başarısız indekslemeyi taklit eder
        # (başarısız belge yeniden yükleme regresyon testleri için).
        failed = b"FAIL-INGEST" in data
        async with get_session_factory()() as session:
            document = await session.get(Document, document_id)
            assert document is not None
            if failed:
                document.status = DocumentStatus.FAILED.value
                document.error_message = "Test indeksleme hatası."
            else:
                document.status = DocumentStatus.READY.value
                document.chunk_count = 4
            await session.commit()
        if failed:
            await progress.publish(
                document_id,
                {"stage": "error", "message": "Test indeksleme hatası.", "progress": 0.0},
            )
            return
        await progress.publish(
            document_id, {"stage": "done", "message": "tamam", "progress": 1.0}
        )

    monkeypatch.setattr(documents_router, "run_ingest", fake_ingest)

    app = create_app()
    app.dependency_overrides[get_ingest_service] = lambda: ingest
    app.dependency_overrides[get_progress_hub] = lambda: hub
    app.dependency_overrides[get_vector_store] = lambda: vector_store
    for dependency, provider in (overrides or {}).items():
        app.dependency_overrides[dependency] = provider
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


@pytest.fixture()
def api(settings, monkeypatch: pytest.MonkeyPatch):
    """Sahte indeksleme servisleriyle uygulamayı ayağa kaldırır."""
    with _api_client(settings, monkeypatch) as namespace:
        yield namespace


@pytest.fixture()
def make_api(settings, monkeypatch: pytest.MonkeyPatch):
    """``make_api({get_note_service: lambda: fake})`` ile özelleştirilmiş istemci."""
    stack = contextlib.ExitStack()

    def factory(overrides=None):
        return stack.enter_context(_api_client(settings, monkeypatch, overrides))

    yield factory
    stack.close()


@pytest.fixture()
def parse_sse():
    """SSE gövdesini ``(event, data)`` çiftlerine ayıran yardımcı."""

    def _parse(text: str) -> list[tuple[str, dict[str, Any]]]:
        events: list[tuple[str, dict[str, Any]]] = []
        event: str | None = None
        for line in text.splitlines():
            if line.startswith(":"):
                continue
            if line.startswith("event: "):
                event = line[len("event: ") :]
            elif line.startswith("data: ") and event is not None:
                events.append((event, json.loads(line[len("data: ") :])))
                event = None
        return events

    return _parse

