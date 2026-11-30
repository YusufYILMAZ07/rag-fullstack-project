"""Ollama REST yardımcıları: model listesi, model adı eşleştirme, hazırlık kontrolü.

``/api/tags`` her istekte çağrılırsa not üretimi/indeksleme gibi çok adımlı
işlerde gereksiz ağ gecikmesi oluşur. Bu modül kısa süreli (varsayılan 20 sn)
bellek içi bir TTL önbelleği tutar:

* ``list_models`` başarılı yanıtları ``ollama_url`` bazında önbelleğe alır.
* ``ensure_model`` doğrulanmış modelleri ayrıca işaretler; TTL içinde tekrar
  doğrulama yapmaz.
* ``clear_model_cache()`` testlerde, model indirdikten sonra veya elle
  yenilemek istendiğinde çağrılabilir. ``MODEL_CACHE_TTL_SECONDS = 0`` önbelleği
  tamamen kapatır (testlerde kapatılabilir olması bu yüzdendir).

Önbellek yalnızca **başarılı** çağrıları saklar; bağlantı/JSON hataları bir
sonraki denemede yeniden sorulur.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from ..core.config import Settings
from ..core.errors import UpstreamError

#: Model listesi önbelleğinin yaşam süresi (saniye). ``0`` önbelleği kapatır.
MODEL_CACHE_TTL_SECONDS = 20.0

#: ``ollama_url`` → (zaman damgası, model adları)
_model_cache: dict[str, tuple[float, list[str]]] = {}
#: ``(ollama_url, model)`` → doğrulama zaman damgası
_ensure_cache: dict[tuple[str, str], float] = {}


def clear_model_cache() -> None:
    """Model listesi ve ``ensure_model`` önbelleklerini temizler."""
    _model_cache.clear()
    _ensure_cache.clear()


def _cache_enabled() -> bool:
    return MODEL_CACHE_TTL_SECONDS > 0


def _cached_models(url: str) -> list[str] | None:
    if not _cache_enabled():
        return None
    cached = _model_cache.get(url)
    if cached is None:
        return None
    stamp, models = cached
    if time.monotonic() - stamp >= MODEL_CACHE_TTL_SECONDS:
        _model_cache.pop(url, None)
        return None
    return list(models)


async def list_models(
    settings: Settings, client: httpx.AsyncClient, *, request_timeout: float = 3.0
) -> list[str]:
    """Ollama'da kurulu modellerin adlarını döndürür (kısa TTL önbellekli)."""
    cached = _cached_models(settings.ollama_url)
    if cached is not None:
        return cached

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

    try:
        payload: Any = response.json()
    except (ValueError, TypeError) as exc:
        raise UpstreamError(
            "Ollama /api/tags geçerli JSON döndürmedi.",
            details={"ollama_url": settings.ollama_url, "body": response.text[:200]},
        ) from exc
    if not isinstance(payload, dict):
        raise UpstreamError(
            "Ollama /api/tags beklenen JSON nesnesini döndürmedi.",
            details={"type": type(payload).__name__},
        )

    raw_models = payload.get("models") or []
    if not isinstance(raw_models, list):
        raise UpstreamError(
            "Ollama /api/tags yanıtındaki 'models' alanı liste değil.",
            details={"type": type(raw_models).__name__},
        )

    models = [
        str(item.get("name", ""))
        for item in raw_models
        if isinstance(item, dict) and item.get("name")
    ]
    if _cache_enabled():
        _model_cache[settings.ollama_url] = (time.monotonic(), list(models))
    return models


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
    """Model kurulu değilse anlaşılır bir hata üretir.

    Doğrulanmış modeller TTL boyunca yeniden sorgulanmaz. Model eksikse
    önbellek temizlenir: kullanıcı ``ollama pull`` çalıştırdıktan sonraki ilk
    deneme güncel listeyi görür.
    """
    key = (settings.ollama_url, model)
    if _cache_enabled():
        stamp = _ensure_cache.get(key)
        if stamp is not None and time.monotonic() - stamp < MODEL_CACHE_TTL_SECONDS:
            return

    installed = await list_models(settings, client)
    if resolve_model(installed, model) is None:
        clear_model_cache()
        raise UpstreamError(
            f"Gerekli {role} kurulu değil: {model}",
            details={
                "model": model,
                "installed": installed,
                "hint": f"Terminalde `ollama pull {model}` komutunu çalıştırın.",
            },
        )
    if _cache_enabled():
        _ensure_cache[key] = time.monotonic()
