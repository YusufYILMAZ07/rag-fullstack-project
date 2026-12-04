"""``OllamaLlm.stream_chat`` NDJSON ayrıştırma ve hata eşleme testleri (ağ yok)."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from app.core.errors import UpstreamError
from app.services.llm_service import OllamaLlm


def _ndjson(*items: dict[str, object]) -> str:
    return "".join(f"{json.dumps(item)}\n" for item in items)


def _handler(body: str, *, status: int = 200) -> Callable[[httpx.Request], httpx.Response]:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(status, text=body)

    return handle


async def _tokens(settings, handler) -> list[str]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        llm = OllamaLlm(settings, client)
        return [
            token
            async for token in llm.stream_chat(
                [{"role": "user", "content": "Merhaba"}], temperature=0.2
            )
        ]


async def test_stream_chat_yields_content_deltas_in_order(settings) -> None:
    body = _ndjson(
        {"message": {"content": "Türev "}, "done": False},
        {"message": {"content": "anlık "}, "done": False},
        {"message": {"content": "hızdır."}, "done": False},
        {"message": {"content": ""}, "done": True},
    )

    assert await _tokens(settings, _handler(body)) == ["Türev ", "anlık ", "hızdır."]


async def test_stream_chat_skips_malformed_and_empty_lines(settings) -> None:
    body = (
        "bu bir NDJSON satırı değil\n"
        "\n"
        + _ndjson(
            {"message": {"content": "tam"}, "done": False},
            {"done": True},
        )
    )

    assert await _tokens(settings, _handler(body)) == ["tam"]


async def test_stream_chat_maps_error_payload_to_upstream_error(settings) -> None:
    body = _ndjson({"error": "model yüklenemedi"})

    with pytest.raises(UpstreamError) as excinfo:
        await _tokens(settings, _handler(body))

    assert "model yüklenemedi" in excinfo.value.message
    assert excinfo.value.code == "upstream_unavailable"


async def test_stream_chat_maps_missing_model_404_with_pull_hint(settings) -> None:
    with pytest.raises(UpstreamError) as excinfo:
        await _tokens(
            settings,
            _handler('{"error": "model not found"}', status=404),
        )

    assert "qwen2.5:3b" in excinfo.value.message
    assert "ollama pull" in excinfo.value.details["hint"]


# ------------------------------------------------ senkron istek hata eşlemesi


def _chat_transport(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_chat_timeout_reports_actionable_message(settings) -> None:
    """Zaman aşımı "Ollama ulaşılamadı" değil, çözüm öneren mesaj olmalı."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("model yanıtı gecikti", request=request)

    async with _chat_transport(handler) as client:
        with pytest.raises(UpstreamError) as excinfo:
            await OllamaLlm(settings, client).chat([{"role": "user", "content": "Merhaba"}])

    message = excinfo.value.message
    assert "zaman aşımı" in message
    assert "sayfa aralığı" in message
    assert "Bulut LLM" in message
    assert "ulaşılamadı" not in message
    assert excinfo.value.details["timeout_seconds"] == settings.llm_request_timeout


async def test_chat_connection_error_still_reports_ollama_down(settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("bağlantı reddedildi", request=request)

    async with _chat_transport(handler) as client:
        with pytest.raises(UpstreamError) as excinfo:
            await OllamaLlm(settings, client).chat([{"role": "user", "content": "Merhaba"}])

    assert "ulaşılamadı" in excinfo.value.message
    assert "ollama serve" in excinfo.value.details["hint"]
