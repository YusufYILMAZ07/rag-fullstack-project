"""Uygulama ayağa kalkma ve ``/health`` sözleşmesi testleri.

Not: Ollama/Chroma kurulu olmasa bile uç 200 döner ve durumu raporlar; bu test
yalnızca şemanın ve bileşen listesinin doğruluğunu garanti eder.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

EXPECTED_COMPONENTS = {"sqlite", "chromadb", "ollama", "llm", "embedding", "ocr", "disk"}


def test_root_endpoint(settings) -> None:
    from app.main import create_app

    with TestClient(create_app()) as client:
        response = client.get("/")

    assert response.status_code == 200
    payload = response.json()
    assert payload["offline"] is True
    assert payload["health"] == "/health"


def test_health_reports_all_components(settings) -> None:
    from app.main import create_app

    with TestClient(create_app()) as client:
        response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] in {"ok", "degraded", "down"}
    assert payload["offline_only"] is True
    assert payload["models"]["embedding"] == settings.embedding_model
    assert payload["models"]["llm"] == settings.llm_model

    names = {component["name"] for component in payload["components"]}
    assert names >= EXPECTED_COMPONENTS
    allowed_states = {"ok", "degraded", "down", "disabled"}
    assert all(component["state"] in allowed_states for component in payload["components"])

    llm_extra = next(
        component["extra"] for component in payload["components"] if component["name"] == "llm"
    )
    assert llm_extra["engine"] in {"cloud", "offline"}
    assert llm_extra["fallback_used"] is False


def test_llm_component_reports_last_actual_route(settings) -> None:
    """`/health`, yapılandırma yerine son çağrının motor/modelini yansıtmalı."""
    from typing import cast

    from app.services.health_service import _llm_component
    from app.services.llm_router import LlmRouter, RouteInfo

    settings.update_llm_settings(
        llm_mode="auto",
        cloud_provider="gemini",
        cloud_api_key="test-key",
        cloud_model="",
        cloud_base_url="",
    )

    class _RouteStub:
        def __init__(self, route: RouteInfo) -> None:
            self._route = route

        def route_info(self) -> RouteInfo:
            return self._route

    route = RouteInfo(
        "offline",
        "ollama",
        settings.llm_model,
        fallback_used=True,
        fallback_reason="429 kota aşıldı",
    )
    component = _llm_component(
        settings,
        [settings.llm_model],
        cast(LlmRouter, _RouteStub(route)),
    )

    assert component.extra["engine"] == "offline"
    assert component.extra["provider"] == "ollama"
    assert component.extra["model"] == settings.llm_model
    assert component.extra["fallback_used"] is True
    assert component.extra["fallback_reason"] == "429 kota aşıldı"
    assert "Yerel yedek" in component.detail


def test_liveness(settings) -> None:
    from app.main import create_app

    with TestClient(create_app()) as client:
        response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_init_db_adds_note_foreign_key_indexes(settings) -> None:
    """Var olan tablolara ``create_all`` indeks eklemez; açılış bunu tamamlar."""
    import sqlite3

    from app.main import create_app

    index_names = {"ix_flashcards_note_id", "ix_quiz_questions_note_id"}

    # İlk açılış şemayı kurar; indeksleri silip ikinci açılışta geri gelmesini
    # doğrularız (gerçek kullanıcı veritabanı yükseltmesinin karşılığı).
    with TestClient(create_app()):
        pass
    with sqlite3.connect(settings.db_path) as connection:
        for name in index_names:
            connection.execute(f"DROP INDEX IF EXISTS {name}")
        connection.commit()

    with TestClient(create_app()):
        pass
    with sqlite3.connect(settings.db_path) as connection:
        present = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }

    assert index_names <= present
