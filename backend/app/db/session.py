"""Async SQLite motoru, oturum fabrikası ve şema oluşturma.

SQLite için PRAGMA ayarları her bağlantıda uygulanır:
``journal_mode=WAL`` (eşzamanlı okuma), ``foreign_keys=ON`` (CASCADE),
``busy_timeout=5000`` (kilit bekleme), ``synchronous=NORMAL`` (hız/güvenlik dengesi).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from ..core.config import get_settings
from .base import Base

logger = logging.getLogger(__name__)

#: Mevcut veritabanlarında ``create_all`` yeni indeks eklemez; not bağlantıları
#: (not → kart/soru) sık sorgulandığı için indeksler ayrıca idempotent kurulur.
_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS ix_flashcards_note_id ON flashcards (note_id)",
    "CREATE INDEX IF NOT EXISTS ix_quiz_questions_note_id ON quiz_questions (note_id)",
)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _apply_pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


def get_engine() -> AsyncEngine:
    """Tekil async motor (ilk kullanımda oluşturulur)."""
    global _engine
    if _engine is None:
        settings = get_settings()
        settings.ensure_dirs()
        _engine = create_async_engine(
            settings.sqlite_url,
            echo=False,
            pool_pre_ping=True,
        )
        event.listen(_engine.sync_engine, "connect", _apply_pragmas)
        logger.debug("SQLite motoru hazır: %s", settings.db_path)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(), expire_on_commit=False, autoflush=False
        )
    return _session_factory


async def init_db() -> None:
    """Tabloları oluşturur (idempotent)."""
    from . import models  # noqa: F401  — tablo tanımlarının yüklenmesi için

    engine = get_engine()
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        for statement in _INDEX_STATEMENTS:
            await connection.execute(text(statement))
    logger.info("SQLite şeması hazır (%d tablo)", len(Base.metadata.tables))


async def dispose_db() -> None:
    """Motoru kapatır ve tekil örnekleri sıfırlar (kapanış / testler)."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI bağımlılığı: istek başına oturum, hata durumunda rollback."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
