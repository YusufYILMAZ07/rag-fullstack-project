"""Çalışma zamanı LLM ayarları — bulut sağlayıcı/anahtar/model yönetimi.

Uçlar
-----
* ``GET    /api/settings/llm``      → mevcut ayarlar (anahtar **maskeli**)
* ``PUT    /api/settings/llm``      → kısmi güncelleme (anında etkili + kalıcı)
* ``DELETE /api/settings/llm``      → kayıtlı ayarları sil, ``.env``'e dön
* ``POST   /api/settings/llm/test`` → bulut anahtarını/ucunu doğrula
* ``GET    /api/settings/llm/route``→ son çağrının arka ucu (bulut/offline)
* ``GET    /api/settings/telemetry``→ yerel/bulut çağrı oranı, yedek, gecikme

Güncelleme anında geçerlidir: ``Settings`` tek örneği (``get_settings``) üzerinde
çalıştığı için ``LlmRouter`` bir sonraki istekte yeni sağlayıcıyı kullanır; servis
örneklerinin yeniden kurulması gerekmez. Anahtar hiçbir günlüğe yazılmaz.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends

from ..core.config import get_settings
from ..core.errors import UpstreamError
from ..deps import get_llm
from ..schemas.common import Message
from ..schemas.settings import (
    LlmRouteRead,
    LlmSettingsRead,
    LlmSettingsUpdate,
    LlmTestResult,
    RouteTelemetryRead,
)
from ..services.llm_router import LlmRouter
from ..services.llm_settings import (
    PERSISTED_KEYS,
    apply_llm_settings,
    public_llm_settings,
    reset_llm_settings,
    save_llm_settings,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/settings", tags=["settings"])


def _snapshot() -> LlmSettingsRead:
    return LlmSettingsRead.model_validate(public_llm_settings(get_settings()))


@router.get("/llm", response_model=LlmSettingsRead, summary="Hibrit LLM ayarları")
async def read_llm_settings() -> LlmSettingsRead:
    """Etkin modu, bulut sağlayıcısını ve maskeli anahtarı döndürür."""
    return _snapshot()


@router.put("/llm", response_model=LlmSettingsRead, summary="LLM ayarlarını güncelle")
async def update_llm_settings_endpoint(
    payload: LlmSettingsUpdate,
    llm: Annotated[LlmRouter, Depends(get_llm)],
) -> LlmSettingsRead:
    """Modu/sağlayıcıyı/anahtarı günceller, ``data/llm_settings.json``'a yazar.

    * ``cloud_api_key`` boş gönderilirse mevcut anahtar korunur.
    * Sağlayıcı değişip ``cloud_model`` verilmezse sağlayıcının varsayılan modeli
      kullanılır.
    * ``APP_CLOUD_API_KEY`` gibi ortam değişkenleriyle sabitlenmiş alanlar
      güncellemede **ezilir** (arayüz kararı son sözü söyler) ve ``env_locked``
      alanında raporlanır.
    """
    settings = get_settings()
    changes = payload.model_dump(exclude_unset=True)

    if changes.get("cloud_api_key") is not None and not changes["cloud_api_key"].strip():
        # Boş anahtar = "mevcut anahtarı koru" (istemci sırrı geri göndermez).
        changes.pop("cloud_api_key", None)
    if "cloud_provider" in changes and "cloud_model" not in changes:
        changes["cloud_model"] = ""
    if "cloud_provider" in changes and "cloud_base_url" not in changes:
        changes["cloud_base_url"] = ""

    applied = apply_llm_settings(settings, changes, respect_env=False)
    if applied:
        try:
            save_llm_settings(settings)
        except OSError as exc:
            raise UpstreamError(
                "LLM ayarları diske yazılamadı.",
                details={"path": str(settings.llm_settings_path), "reason": str(exc)},
            ) from exc
    llm.reset_last_route()
    logger.info(
        "LLM ayarları güncellendi: alanlar=%s, mod=%s, sağlayıcı=%s, anahtar=%s",
        ",".join(sorted(applied)) or "yok",
        settings.llm_mode,
        settings.cloud_provider,
        "tanımlı" if settings.cloud_api_key.strip() else "yok",
    )
    return _snapshot()


@router.delete("/llm", response_model=Message, summary="LLM ayarlarını sıfırla")
async def delete_llm_settings(
    llm: Annotated[LlmRouter, Depends(get_llm)],
) -> Message:
    """Kayıtlı ayarları siler; değerler yeniden ortam/``.env`` kaynağından okunur."""
    reset_llm_settings(get_settings())
    llm.reset_last_route()
    return Message(detail="LLM ayarları ortam değişkenlerine sıfırlandı.")


@router.get("/llm/route", response_model=LlmRouteRead, summary="Son LLM rotası")
async def read_llm_route(
    llm: Annotated[LlmRouter, Depends(get_llm)],
) -> LlmRouteRead:
    """Son çağrının bulut/offline rotasını ve yedek kullanım nedenini döndürür."""
    return LlmRouteRead.model_validate(llm.route_info().to_dict())


@router.get(
    "/telemetry",
    response_model=RouteTelemetryRead,
    summary="Edge–Cloud yönlendirme telemetrisi",
)
async def read_route_telemetry(
    llm: Annotated[LlmRouter, Depends(get_llm)],
) -> RouteTelemetryRead:
    """Yerel/bulut çağrı sayaçlarını, oranları ve ortalama gecikmeleri döndürür.

    ``local_ratio_pct`` yükseldikçe işlerin daha çoğu cihazda kalmış demektir;
    arayüz bunu "gizlilik & yönlendirme" özeti olarak gösterir. Sayaçlar süreç
    ömrü boyunca birikir ve anahtar/istemci adresi gibi sırlar içermez.
    """
    return RouteTelemetryRead.model_validate(llm.telemetry_snapshot())


@router.post("/llm/test", response_model=LlmTestResult, summary="Bulut bağlantısını doğrula")
async def test_cloud_llm(
    llm: Annotated[LlmRouter, Depends(get_llm)],
) -> LlmTestResult:
    """Bulut sağlayıcısının model listesini çekerek anahtar/ucu doğrular.

    Anahtar veya ağ yoksa ``ok=false`` ve açıklayıcı bir mesaj döner; bu uç
    sohbet kotası harcamaz (yalnızca ``/models`` sorgusu yapılır).
    """
    settings = get_settings()
    result = LlmTestResult(
        ok=False,
        provider=settings.cloud_provider,
        model=settings.cloud_model_name,
        mode=settings.llm_mode,
    )
    if not settings.cloud_enabled:
        result.detail = (
            "Bulut LLM yapılandırılmadı: mod 'offline' veya API anahtarı boş. "
            "Anahtar girin ya da 'offline' modda yerel modeli kullanın."
        )
        return result

    try:
        models = await llm.cloud.list_models()
    except Exception as exc:  # ağ/kimlik hatası kullanıcıya raporlanır
        result.detail = str(exc) or exc.__class__.__name__
        logger.info("Bulut LLM doğrulaması başarısız (%s)", settings.cloud_provider)
        return result
    return LlmTestResult(
        ok=True,
        provider=settings.cloud_provider,
        model=settings.cloud_model_name,
        mode=settings.llm_mode,
        detail=f"{settings.cloud_provider} erişilebilir ({len(models)} model)",
        models=models[:50],
    )


#: Ayar dosyasında saklanan alanlar (dokümantasyon/teşhis amaçlı dışa açılır).
PERSISTED_FIELDS = PERSISTED_KEYS
