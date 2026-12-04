"""Çalışma zamanı LLM ayarlarının kalıcılığı (``data/llm_settings.json``).

Amaç
----
Kullanıcı arayüzden bulut sağlayıcı/anahtar seçtiğinde sunucuyu yeniden
başlatmak zorunda kalmasın. Ayarlar ``data/`` altında (git dışında) tutulur,
dosya izni ``0600`` olur ve API anahtarı **hiçbir günlüğe/yanıta** yazılmaz;
yalnızca maskeli biçimi döner.

Öncelik sırası
--------------
1. Ortam değişkenleri / ``.env`` (dolu değer) → her zaman kazanır, böylece
   "anahtarı env ile sabitledim" beklentisi bozulmaz. **Boş** tanımlar
   (``APP_CLOUD_API_KEY=``) yok sayılır; arayüzden kaydedilen değeri ezmez.
2. ``llm_settings.json`` (arayüzden yapılan son değişiklikler).
3. ``config.py`` varsayılanları.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..core.config import (
    BACKEND_DIR,
    CLOUD_DEFAULT_MODELS,
    CLOUD_PROVIDERS,
    PROJECT_DIR,
    Settings,
)

logger = logging.getLogger(__name__)

#: Dosyada saklanan alanlar (sır içeren tek alan ``cloud_api_key``).
PERSISTED_KEYS: tuple[str, ...] = (
    "llm_mode",
    "cloud_provider",
    "cloud_api_key",
    "cloud_model",
    "cloud_base_url",
)

_LLM_MODES = ("smart", "auto", "cloud", "offline")
_FORMAT_VERSION = 1


def mask_api_key(key: str) -> str:
    """API anahtarının yalnızca tanınabilir uçlarını gösterir."""
    value = (key or "").strip()
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}…{value[-4:]}"


def _dotenv_values() -> dict[str, str]:
    """``.env`` dosyalarındaki **dolu** ``APP_`` alanları (küçük harf → değer).

    Boş tanımlar (``APP_CLOUD_API_KEY=``) kasıtlı olarak atlanır: kullanıcı
    arayüzden anahtar kaydettiğinde bu boş satır yüzünden ayar dosyası
    ezilmemeli. Dolu değerler ise eskisi gibi her zaman kazanır.
    """
    values: dict[str, str] = {}
    for path in (PROJECT_DIR / ".env", BACKEND_DIR / ".env"):
        try:
            if not path.exists():
                continue
            lines = path.read_text("utf-8").splitlines()
        except OSError:  # pragma: no cover - izin hatası
            continue
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            name, _, value = stripped.partition("=")
            name = name.strip()
            if not name.upper().startswith("APP_"):
                continue
            cleaned = value.strip().strip("'\"")
            if cleaned:  # boş tanım override sayılmaz
                values[name[4:].lower()] = cleaned
    return values


def env_overrides(settings: Settings) -> set[str]:
    """Ortam/``.env`` üzerinden açıkça verilmiş LLM alanlarını bulur.

    Değer karşılaştırması yerine **varlık** denetlenir: arayüzden yapılan bir
    değişiklik, ortam değişkeniyle sabitlenmiş alanı "env'den geliyor" gibi
    yanlış işaretlemez; tersine, ortamda tanımlı bir alan sessizce ezilmez.
    Boş değerler (``APP_CLOUD_API_KEY=``) tanımsız sayılır; ``.env`` dosyasında
    kalan boş satır, arayüzden kaydedilen anahtarın yüklenmesini engellemez.
    ``settings`` parametresi yalnızca arayüz uyumu için korunur; karar vermek
    için kullanılmaz (örneğin arayüzden yapılan değişiklikler onu değiştirir).
    """
    provided = {
        key[len("app_") :].lower()
        for key, value in os.environ.items()
        if key.lower().startswith("app_") and value.strip()
    }
    provided |= set(_dotenv_values())
    return {key for key in PERSISTED_KEYS if key in provided}


def _validated(data: Mapping[str, Any]) -> dict[str, Any]:
    """Dosyadan gelen değerleri güvenli biçimde normalize eder."""
    result: dict[str, Any] = {}

    mode = data.get("llm_mode")
    if isinstance(mode, str):
        normalized = mode.strip().lower()
        if normalized in _LLM_MODES:
            result["llm_mode"] = normalized
        else:
            logger.warning("Geçersiz llm_mode yok sayıldı: %r", mode)

    provider = data.get("cloud_provider")
    if isinstance(provider, str):
        normalized = provider.strip().lower()
        if normalized in CLOUD_PROVIDERS:
            result["cloud_provider"] = normalized
        else:
            logger.warning("Bilinmeyen bulut sağlayıcısı yok sayıldı: %r", provider)

    for key in ("cloud_api_key", "cloud_model", "cloud_base_url"):
        value = data.get(key)
        if isinstance(value, str):
            result[key] = value.strip()

    base = result.get("cloud_base_url")
    if base and not base.startswith(("http://", "https://")):
        logger.warning("Geçersiz cloud_base_url yok sayıldı: %r", base)
        result.pop("cloud_base_url")
    return result


def apply_llm_settings(
    settings: Settings,
    data: Mapping[str, Any],
    *,
    respect_env: bool = True,
) -> dict[str, Any]:
    """Doğrulanmış ayarları çalışan ``Settings`` örneğine uygular.

    ``respect_env=True`` iken ortam değişkeniyle sabitlenmiş alanlar atlanır
    (başlangıç yüklemesi). Arayüzden gelen güncellemeler ``respect_env=False``
    ile açıkça üstün gelir.
    """
    cleaned = _validated(data)
    if not cleaned:
        return {}
    blocked = env_overrides(settings) if respect_env else set()
    applied: dict[str, Any] = {}
    for key, value in cleaned.items():
        if key in blocked:
            logger.info("LLM ayarı ortam değişkeninden geldiği için korunuyor: %s", key)
            continue
        applied[key] = value
    if applied:
        settings.update_llm_settings(**applied)
    return applied


def load_llm_settings(settings: Settings) -> dict[str, Any]:
    """Kayıtlı ayarları okur ve uygular; hata durumunda boş sözlük döner."""
    path = settings.llm_settings_path
    try:
        if not path.exists():
            return {}
        raw = path.read_text("utf-8")
    except OSError as exc:  # pragma: no cover - izin/disk hatası
        logger.warning("LLM ayar dosyası okunamadı (%s): %s", path, exc)
        return {}

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("LLM ayar dosyası bozuk JSON (%s): %s", path, exc)
        return {}
    if not isinstance(payload, dict):
        logger.warning("LLM ayar dosyası beklenen biçimde değil: %s", path)
        return {}

    data = {key: payload.get(key) for key in PERSISTED_KEYS if key in payload}
    applied = apply_llm_settings(settings, data)
    if applied:
        logger.info("Kayıtlı LLM ayarları yüklendi: %s", ", ".join(sorted(applied)))
    return applied


def _current_snapshot(settings: Settings) -> dict[str, Any]:
    return {
        "version": _FORMAT_VERSION,
        "llm_mode": settings.llm_mode,
        "cloud_provider": settings.cloud_provider,
        "cloud_api_key": settings.cloud_api_key,
        "cloud_model": settings.cloud_model,
        "cloud_base_url": settings.cloud_base_url,
    }


def save_llm_settings(settings: Settings, data: Mapping[str, Any] | None = None) -> Path:
    """Ayarları atomik olarak diske yazar (``0600`` izinle) ve yolu döndürür."""
    snapshot = _current_snapshot(settings)
    if data:
        snapshot.update({key: data[key] for key in PERSISTED_KEYS if key in data})

    path = settings.llm_settings_path
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=".llm_settings-", suffix=".json"
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(snapshot, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.chmod(temp_path, 0o600)
        temp_path.replace(path)
    except OSError as exc:  # pragma: no cover - izin/disk hatası
        logger.warning("LLM ayarları kaydedilemedi (%s): %s", path, exc)
        temp_path.unlink(missing_ok=True)
        raise
    return path


def reset_llm_settings(settings: Settings) -> dict[str, Any]:
    """Kayıtlı dosyayı siler ve ortam/``.env`` değerlerine geri döner."""
    path = settings.llm_settings_path
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:  # pragma: no cover - izin hatası
        logger.warning("LLM ayar dosyası silinemedi (%s): %s", path, exc)
        raise

    defaults = Settings()
    restored = {key: getattr(defaults, key) for key in PERSISTED_KEYS}
    settings.update_llm_settings(**restored)
    logger.info(
        "LLM ayarları sıfırlandı (mod=%s, bulut=%s)", settings.llm_mode, settings.cloud_enabled
    )
    return _validated(restored)


def public_llm_settings(settings: Settings) -> dict[str, Any]:
    """API yanıtı için sırsız ayar özeti."""
    key = settings.cloud_api_key.strip()
    return {
        "llm_mode": settings.llm_mode,
        "cloud_provider": settings.cloud_provider,
        "cloud_model": settings.cloud_model_name,
        "cloud_model_override": settings.cloud_model,
        "cloud_base_url": settings.cloud_url,
        "cloud_configured": settings.cloud_enabled,
        "cloud_key_set": bool(key),
        "cloud_api_key_masked": mask_api_key(key),
        "cloud_timeout_seconds": settings.cloud_timeout_seconds,
        "offline_model": settings.llm_model,
        "available_providers": sorted(CLOUD_PROVIDERS),
        "default_models": dict(CLOUD_DEFAULT_MODELS),
        "env_locked": sorted(env_overrides(settings)),
        "settings_file": str(settings.llm_settings_path),
    }
