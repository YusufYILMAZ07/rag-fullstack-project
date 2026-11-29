"""Paylaşılan ``httpx.AsyncClient`` (Ollama çağrıları için bağlantı yeniden kullanımı)."""

from __future__ import annotations

import httpx

from .config import get_settings

_client: httpx.AsyncClient | None = None


def get_http_client() -> httpx.AsyncClient:
    """Süreç içinde tek, yaşam döngüsü yönetilen HTTP istemcisi."""
    global _client
    if _client is None or _client.is_closed:
        settings = get_settings()
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.llm_request_timeout, connect=10.0),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            headers={"User-Agent": f"{settings.app_name}/{settings.app_version}"},
            trust_env=False,  # %100 offline: sistem proxy'lerini kullanma
        )
    return _client


async def close_http_client() -> None:
    """Uygulama kapanırken çağrılır."""
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None
