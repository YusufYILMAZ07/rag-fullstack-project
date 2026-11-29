"""Sağlık uçları (Adım 1'de tek router)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.session import get_session
from ..schemas.health import HealthReport
from ..services.health_service import build_health_report

router = APIRouter(prefix="/health", tags=["health"])


@router.get("", response_model=HealthReport, summary="Offline sağlık raporu")
async def health_report(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> HealthReport:
    """Ollama, seçili LLM, bge-m3, ChromaDB, SQLite, OCR ve disk durumunu raporlar."""
    return await build_health_report(session)


@router.get("/live", summary="Süreç ayakta mı?")
async def liveness() -> dict[str, str]:
    return {"status": "ok"}
