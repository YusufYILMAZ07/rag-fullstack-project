"""``app/services/ollama.py`` sağlamlık ve TTL önbellek testleri (ağ yok)."""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from app.core.errors import UpstreamError
from app.services import ollama
from app.services.ollama import ensure_model, list_models, model_matches, resolve_model


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    ollama.clear_model_cache()


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _handler_with_models(models: list[str]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [{"name": name} for name in models]})

    return handler


def test_model_matches_tolerates_implicit_latest_tag() -> None:
    assert model_matches("qwen2.5:3b", "qwen2.5:3b") is True
    assert model_matches("qwen2.5:latest", "qwen2.5") is True
    assert model_matches("qwen2.5:7b", "qwen2.5") is False
    assert model_matches("", "qwen2.5") is False
    assert resolve_model(["bge-m3:latest", "qwen2.5:3b"], "qwen2.5") is None
    assert resolve_model(["qwen2.5:3b"], "qwen2.5:3b") == "qwen2.5:3b"


async def test_list_models_reports_broken_json(settings) -> None:
    async with _client(lambda _request: httpx.Response(200, text="<html>bozuk</html>")) as client:
        with pytest.raises(UpstreamError) as excinfo:
            await list_models(settings, client)

    assert "JSON" in excinfo.value.message
    assert excinfo.value.code == "upstream_unavailable"


@pytest.mark.parametrize("payload", [[1, 2, 3], {"models": "bozuk"}, {"models": [None, 5]}])
async def test_list_models_rejects_unexpected_payload(settings, payload) -> None:
    async with _client(lambda _request: httpx.Response(200, json=payload)) as client:
        if payload == {"models": [None, 5]}:
            # Geçersiz öğeler sessizce atlanır; boş liste geçerli bir yanıttır.
            assert await list_models(settings, client) == []
            return
        with pytest.raises(UpstreamError):
            await list_models(settings, client)


async def test_list_models_caches_within_ttl(settings) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _handler_with_models(["qwen2.5:3b"])(request)

    async with _client(handler) as client:
        assert await list_models(settings, client) == ["qwen2.5:3b"]
        assert await list_models(settings, client) == ["qwen2.5:3b"]
        assert calls == 1

        ollama.clear_model_cache()
        await list_models(settings, client)
        assert calls == 2


async def test_list_models_cache_can_be_disabled(settings, monkeypatch) -> None:
    monkeypatch.setattr(ollama, "MODEL_CACHE_TTL_SECONDS", 0.0)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _handler_with_models(["qwen2.5:3b"])(request)

    async with _client(handler) as client:
        await list_models(settings, client)
        await list_models(settings, client)

    assert calls == 2


async def test_list_models_cache_expires(settings, monkeypatch) -> None:
    monkeypatch.setattr(ollama, "MODEL_CACHE_TTL_SECONDS", 5.0)
    clock = {"now": 100.0}
    monkeypatch.setattr(ollama.time, "monotonic", lambda: clock["now"])
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _handler_with_models(["qwen2.5:3b"])(request)

    async with _client(handler) as client:
        await list_models(settings, client)
        clock["now"] += 4.9
        await list_models(settings, client)
        assert calls == 1

        clock["now"] += 0.2
        await list_models(settings, client)

    assert calls == 2


async def test_ensure_model_skips_repeated_lookups(settings) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _handler_with_models(["qwen2.5:latest"])(request)

    async with _client(handler) as client:
        await ensure_model(settings, client, "qwen2.5", role="LLM")
        await ensure_model(settings, client, "qwen2.5", role="LLM")

    assert calls == 1


async def test_ensure_model_clears_cache_after_missing_model(settings) -> None:
    installed: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return _handler_with_models(installed)(request)

    async with _client(handler) as client:
        with pytest.raises(UpstreamError) as excinfo:
            await ensure_model(settings, client, "qwen2.5:3b", role="LLM")
        assert "qwen2.5:3b" in excinfo.value.message
        expected_hint = "Terminalde `ollama pull qwen2.5:3b` komutunu çalıştırın."
        assert excinfo.value.details["hint"] == expected_hint

        # Kullanıcı modeli indirdi: önbellek temizlendiği için ilk deneme başarılı.
        installed.append("qwen2.5:3b")
        await ensure_model(settings, client, "qwen2.5:3b", role="LLM")
