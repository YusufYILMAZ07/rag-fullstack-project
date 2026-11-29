"""Ollama REST yardımcıları: model listesi, model adı eşleştirme, hazırlık kontrolü."""

from __future__ import annotations

import httpx

from ..core.config import Settings
from ..core.errors import UpstreamError


async def list_models(
    settings: Settings, client: httpx.AsyncClient, *, request_timeout: float = 3.0
) -> list[str]:
    """Ollama'da kurulu modellerin adlarını döndürür."""
    try:
        response = await client.get(
            f"{settings.ollama_url}/api/tags", timeout=request_timeout
        )
    except httpx.TransportError as exc:
        raise UpstreamError(
            "Ollama servisine ulaşılamadı. Terminalde `ollama serve` çalışıyor mu?",
            details={"ollama_url": settings.ollama_url},
        ) from exc
    if response.status_code != 200:
        raise UpstreamError(
            f"Ollama /api/tags beklenmeyen durum kodu döndürdü: {response.status_code}"
        )
    payload = response.json()
    models = payload.get("models") or []
    return [str(item.get("name", "")) for item in models if item.get("name")]


def model_matches(installed: str, wanted: str) -> bool:
    """``qwen2.5`` ↔ ``qwen2.5:latest`` gibi etiket farklarını tolere eder."""
    if not installed or not wanted:
        return False
    if installed == wanted:
        return True
    installed_name, _, installed_tag = installed.partition(":")
    wanted_name, _, wanted_tag = wanted.partition(":")
    if installed_name != wanted_name:
        return False
    return (installed_tag or "latest") == (wanted_tag or "latest")


def resolve_model(installed: list[str], wanted: str) -> str | None:
    """Kurulu modeller arasından istenen modeli bulur."""
    for name in installed:
        if model_matches(name, wanted):
            return name
    return None


async def ensure_model(
    settings: Settings, client: httpx.AsyncClient, model: str, *, role: str = "model"
) -> None:
    """Model kurulu değilse anlaşılır bir hata üretir."""
    installed = await list_models(settings, client)
    if resolve_model(installed, model) is None:
        raise UpstreamError(
            f"Gerekli {role} kurulu değil: {model}",
            details={
                "model": model,
                "installed": installed,
                "hint": f"Terminalde `ollama pull {model}` komutunu çalıştırın.",
            },
        )
