"""Çalışma zamanı LLM ayar şemaları (``/api/settings/llm``).

API anahtarı **hiçbir zaman** tam olarak dönmez; yalnızca ``cloud_api_key_masked``
alanındaki maskeli biçim gösterilir. Güncellemede ``cloud_api_key`` boş
gönderilirse mevcut anahtar korunur (istemci sırrı geri göndermek zorunda kalmaz).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, computed_field, field_validator

from ..core.config import CLOUD_PROVIDERS
from .common import ApiModel

LlmMode = Literal["smart", "auto", "cloud", "offline"]


class LlmSettingsRead(ApiModel):
    """Arayüzün gösterdiği sırsız ayar özeti."""

    llm_mode: LlmMode
    cloud_provider: str
    cloud_model: str
    cloud_model_override: str = ""
    cloud_base_url: str = ""
    cloud_configured: bool = False
    cloud_key_set: bool = False
    cloud_api_key_masked: str = ""
    cloud_timeout_seconds: float = 60.0
    offline_model: str = ""
    available_providers: list[str] = Field(default_factory=list)
    default_models: dict[str, str] = Field(default_factory=dict)
    env_locked: list[str] = Field(
        default_factory=list,
        description="Ortam değişkeniyle sabitlenmiş alanlar (arayüz değiştiremez).",
    )
    settings_file: str = ""


class LlmSettingsUpdate(ApiModel):
    """Kısmi güncelleme; verilmeyen alanlar değişmez."""

    llm_mode: LlmMode | None = None
    cloud_provider: str | None = None
    cloud_api_key: str | None = Field(
        default=None,
        max_length=512,
        description="Boş gönderilirse mevcut anahtar korunur.",
    )
    cloud_model: str | None = Field(default=None, max_length=200)
    cloud_base_url: str | None = Field(default=None, max_length=300)

    @field_validator("cloud_provider")
    @classmethod
    def _check_provider(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if normalized not in CLOUD_PROVIDERS:
            raise ValueError(
                f"Desteklenmeyen sağlayıcı: {value}. "
                f"Seçenekler: {', '.join(sorted(CLOUD_PROVIDERS))}"
            )
        return normalized

    @field_validator("cloud_base_url")
    @classmethod
    def _check_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if text and not text.startswith(("http://", "https://")):
            raise ValueError("cloud_base_url http:// veya https:// ile başlamalıdır")
        return text


class LlmTestResult(ApiModel):
    """``POST /settings/llm/test`` yanıtı (anahtar sızdırmaz)."""

    ok: bool
    provider: str = ""
    model: str = ""
    mode: LlmMode = "auto"
    detail: str = ""
    models: list[str] = Field(default_factory=list)


class LlmRouteRead(ApiModel):
    """Son çağrıda fiilen kullanılan arka uç (yoksa tercih edilen)."""

    engine: str
    provider: str
    model: str
    fallback_used: bool = False
    fallback_reason: str = ""
    #: ``smart`` modda yönlendirme gerekçesi (ör. "smart: kısa istek → yerel").
    policy: str = ""


class RouteTelemetryRead(ApiModel):
    """``GET /settings/telemetry`` — Edge–Cloud dağılımı (sır içermez)."""

    local_calls: int = 0
    cloud_calls: int = 0
    fallback_calls: int = 0
    total_calls: int = 0
    local_ratio_pct: float = 0.0
    cloud_ratio_pct: float = 0.0
    avg_local_ms: int = 0
    avg_cloud_ms: int = 0
    last_engine: str = ""
    last_policy: str = ""
    mode: LlmMode = "auto"
    cloud_enabled: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def privacy_label(self) -> str:
        """Arayüzde gösterilecek tek satırlık gizlilik özeti."""
        if self.total_calls == 0:
            return "Henüz LLM çağrısı yapılmadı."
        return (
            f"Çağrıların %{self.local_ratio_pct:g} kadarı cihazda (yerel) kaldı; "
            f"{self.fallback_calls} yedek geçiş yapıldı."
        )
