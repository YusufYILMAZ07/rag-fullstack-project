"""FastAPI uygulaması — kontrollü yaşam döngüsü (lifespan) ve tembel model yükleme.

Eski prototipteki "import anında ağır model yükleme" hatası burada yoktur:
uygulama açılışında yalnızca günlükleme, klasörler ve SQLite şeması hazırlanır.
Ollama modelleri ilk istekte (veya ``APP_LLM_PRELOAD_ON_START=true`` ise arka
planda) yüklenir.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .core.config import get_settings
from .core.errors import register_exception_handlers
from .core.http import close_http_client
from .core.logging import configure_logging
from .db.session import dispose_db, init_db
from .routers import chat as chat_router
from .routers import courses as courses_router
from .routers import documents as documents_router
from .routers import health as health_router
from .routers import notes as notes_router
from .routers import study as study_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level, force=True)
    settings.ensure_dirs()
    await init_db()
    logger.info(
        "%s v%s hazır — offline mod, LLM=%s (num_ctx=%s), embedding=%s (%sd)",
        settings.app_name,
        settings.app_version,
        settings.llm_model,
        settings.llm_num_ctx,
        settings.embedding_model,
        settings.embedding_dim,
    )

    warmup: asyncio.Task[None] | None = None
    if settings.llm_preload_on_start:
        from .deps import get_llm

        warmup = asyncio.create_task(get_llm().preload(), name="llm-preload")

    try:
        yield
    finally:
        if warmup is not None and not warmup.done():
            warmup.cancel()
        from .deps import shutdown_services

        await shutdown_services()
        await close_http_client()
        await dispose_db()
        logger.info("Kapanış tamamlandı")


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Yerel PDF ders materyallerinden kaynak atıflı ders notu üreten, "
            "soru-cevap yapan ve %100 offline çalışan RAG backend'i."
        ),
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_origin_regex=settings.cors_origin_regex or None,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(application)
    application.include_router(health_router.router)
    application.include_router(courses_router.router, prefix=settings.api_prefix)
    application.include_router(documents_router.router, prefix=settings.api_prefix)
    application.include_router(notes_router.router, prefix=settings.api_prefix)
    application.include_router(chat_router.router, prefix=settings.api_prefix)
    application.include_router(study_router.router, prefix=settings.api_prefix)

    @application.get("/", tags=["meta"], summary="Uygulama bilgisi")
    async def root() -> dict[str, object]:
        return {
            "app": settings.app_name,
            "version": settings.app_version,
            "offline": True,
            "docs": "/docs",
            "health": "/health",
            "api": settings.api_prefix,
            "stage": "Adım 2/4 — API katmanı (ders, belge, not, sohbet, çalışma)",
        }

    return application


app = create_app()
