"""``GET /health`` raporu — %100 offline bileşenlerin durumu.

Kontrol edilenler: SQLite, ChromaDB, Ollama servisi, seçili LLM (``qwen2.5:3b``),
``bge-m3`` embedding modeli, OCR modülü ve disk alanı. Hiçbir kontrol modeli
belleğe yüklemez; yalnızca hafif sorgular kullanılır.
"""

from __future__ import annotations

import shutil
import time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import Settings, get_settings
from ..core.enums import ComponentState
from ..core.errors import UpstreamError
from ..core.http import get_http_client
from ..core.utils import utcnow
from ..db.models import Course, Document
from ..rag.embeddings import OllamaEmbedder
from ..rag.vector_store import VectorStore
from ..schemas.health import ComponentHealth, HealthReport, ModelHealth
from ..services import ocr_service
from ..services.llm_router import LlmRouter
from ..services.ollama import list_models, resolve_model


async def _timed(coro: Any) -> tuple[Any, float]:
    started = time.perf_counter()
    result = await coro
    return result, round((time.perf_counter() - started) * 1000, 2)


async def _check_sqlite(session: AsyncSession) -> ComponentHealth:
    try:
        result, latency = await _timed(_sqlite_counts(session))
    except Exception as exc:  # pragma: no cover - disk/izin hatası
        return ComponentHealth(
            name="sqlite", state=ComponentState.DOWN, detail=f"SQLite hatası: {exc}"
        )
    courses, documents = result
    return ComponentHealth(
        name="sqlite",
        state=ComponentState.OK,
        detail=f"{courses} ders, {documents} belge",
        latency_ms=latency,
        extra={"courses": courses, "documents": documents},
    )


async def _sqlite_counts(session: AsyncSession) -> tuple[int, int]:
    courses = int(
        (await session.execute(select(func.count()).select_from(Course))).scalar_one()
    )
    documents = int(
        (await session.execute(select(func.count()).select_from(Document))).scalar_one()
    )
    return courses, documents


async def _check_chroma(vector_store: VectorStore) -> ComponentHealth:
    started = time.perf_counter()
    ok, detail = await vector_store.health()
    latency = round((time.perf_counter() - started) * 1000, 2)
    return ComponentHealth(
        name="chromadb",
        state=ComponentState.OK if ok else ComponentState.DOWN,
        detail=detail,
        latency_ms=latency,
    )


async def build_health_report(
    session: AsyncSession,
    *,
    settings: Settings | None = None,
    vector_store: VectorStore | None = None,
    llm: LlmRouter | None = None,
    embedder: OllamaEmbedder | None = None,
) -> HealthReport:
    """Tüm bileşenleri sırayla yoklar ve tek bir rapor döndürür."""
    if settings is None:
        settings = get_settings()
    if vector_store is None or llm is None or embedder is None:
        from .. import deps

        vector_store = vector_store or deps.get_vector_store()
        llm = llm or deps.get_llm()
        embedder = embedder or deps.get_embedder()

    components: list[ComponentHealth] = [await _check_sqlite(session)]
    components.append(await _check_chroma(vector_store))

    installed: list[str] = []
    try:
        installed, latency = await _timed(list_models(settings, get_http_client()))
        components.append(
            ComponentHealth(
                name="ollama",
                state=ComponentState.OK,
                detail=f"Ollama çalışıyor ({len(installed)} model)",
                latency_ms=latency,
                extra={"installed": installed},
            )
        )
    except UpstreamError as exc:
        components.append(
            ComponentHealth(
                name="ollama",
                state=ComponentState.DOWN,
                detail=exc.message,
                extra={"hint": "Terminalde `ollama serve` çalıştırın."},
            )
        )

    components.append(_llm_component(settings, installed, llm))
    components.append(
        _model_component(
            name="embedding",
            model=settings.embedding_model,
            installed=installed,
            extra={"dim": settings.embedding_dim},
        )
    )

    if not settings.ocr_enabled:
        components.append(
            ComponentHealth(
                name="ocr",
                state=ComponentState.DISABLED,
                detail="OCR kapalı (APP_OCR_ENABLED=false)",
            )
        )
    elif ocr_service.module_available():
        components.append(
            ComponentHealth(
                name="ocr",
                state=ComponentState.OK,
                detail="rapidocr-onnxruntime kurulu (tembel yüklenir)",
            )
        )
    else:
        components.append(
            ComponentHealth(
                name="ocr",
                state=ComponentState.DEGRADED,
                detail="OCR modülü kurulu değil; taranmış PDF'ler indekslenemeyebilir.",
                extra={"hint": "pip install rapidocr-onnxruntime"},
            )
        )

    components.append(_disk_component(settings))

    states = {component.state for component in components}
    if ComponentState.DOWN in states:
        status = "down"
    elif ComponentState.DEGRADED in states:
        status = "degraded"
    else:
        status = "ok"

    return HealthReport(
        status=status,
        app=settings.app_name,
        version=settings.app_version,
        offline_only=settings.offline_only,
        checked_at=utcnow(),
        models=ModelHealth(
            llm=settings.cloud_model_name
            if settings.llm_mode != "offline" and settings.cloud_enabled
            else settings.llm_model,
            embedding=settings.embedding_model,
            embedding_dim=settings.embedding_dim,
            num_ctx=settings.llm_num_ctx,
        ),
        components=components,
        settings=settings.summary(),
        telemetry=llm.telemetry_snapshot(),
    )


def _llm_component(
    settings: Settings, installed: list[str], llm: LlmRouter
) -> ComponentHealth:
    """LLM bileşeni: son çağrının motorunu (yoksa tercihi) raporlar."""
    route = llm.route_info()
    if settings.llm_mode == "cloud" and not settings.cloud_enabled:
        return ComponentHealth(
            name="llm",
            state=ComponentState.DEGRADED,
            detail="Bulut modu seçili ancak yapılandırma eksik (mod/anahtar).",
            extra={
                "engine": "cloud",
                "provider": settings.cloud_provider,
                "model": settings.cloud_model_name,
                "fallback_used": False,
                "fallback_reason": "",
                "hint": "Ayarlar panelinden sağlayıcı + API anahtarı girin "
                "veya modu 'offline' yapın.",
            },
        )
    if settings.llm_mode != "offline" and settings.cloud_enabled:
        if settings.llm_mode == "smart":
            detail = (
                f"Akıllı yönlendirme: kısa istekler yerel ({settings.llm_model}), "
                f"uzun sentez bulutta ({settings.cloud_provider}/{settings.cloud_model_name})"
            )
        elif route.fallback_used:
            detail = f"Yerel yedek: {route.model} (bulut: {settings.cloud_provider})"
        else:
            detail = f"Bulut: {route.provider}/{route.model}"
        return ComponentHealth(
            name="llm",
            state=ComponentState.OK,
            detail=detail,
            extra={
                "engine": route.engine,
                "provider": route.provider,
                "model": route.model,
                "fallback_used": route.fallback_used,
                "fallback_reason": route.fallback_reason,
                "policy": route.policy,
                "offline_model": settings.llm_model,
            },
        )
    return _model_component(
        name="llm",
        model=settings.llm_model,
        installed=installed,
        extra={
            "num_ctx": settings.llm_num_ctx,
            "engine": "offline",
            "provider": "ollama",
            "model": settings.llm_model,
            "fallback_used": False,
            "fallback_reason": "",
        },
    )


def _model_component(
    *,
    name: str,
    model: str,
    installed: list[str],
    extra: dict[str, Any] | None = None,
) -> ComponentHealth:
    details = dict(extra or {})
    if not installed:
        return ComponentHealth(
            name=name,
            state=ComponentState.DEGRADED,
            detail=f"{model} doğrulanamadı (Ollama yanıt vermedi).",
            extra=details,
        )
    if resolve_model(installed, model) is None:
        details["hint"] = f"Terminalde `ollama pull {model}` çalıştırın."
        return ComponentHealth(
            name=name,
            state=ComponentState.DEGRADED,
            detail=f"{model} kurulu değil.",
            extra=details,
        )
    return ComponentHealth(
        name=name, state=ComponentState.OK, detail=f"{model} hazır", extra=details
    )


def _disk_component(settings: Settings) -> ComponentHealth:
    path = settings.data_dir if settings.data_dir.exists() else settings.data_dir.parent
    try:
        usage = shutil.disk_usage(path)
    except OSError as exc:  # pragma: no cover - izin hatası
        return ComponentHealth(
            name="disk", state=ComponentState.DEGRADED, detail=f"Disk okunamadı: {exc}"
        )
    free_gb = usage.free / (1024**3)
    total_gb = usage.total / (1024**3)
    return ComponentHealth(
        name="disk",
        state=ComponentState.OK if free_gb >= 2 else ComponentState.DEGRADED,
        detail=f"{free_gb:.1f} GB boş / {total_gb:.1f} GB",
        extra={"free_gb": round(free_gb, 2), "total_gb": round(total_gb, 2)},
    )
