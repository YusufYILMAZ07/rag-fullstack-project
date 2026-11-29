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


def test_liveness(settings) -> None:
    from app.main import create_app

    with TestClient(create_app()) as client:
        response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
