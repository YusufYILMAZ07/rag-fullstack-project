"""SQLite için zaman dilimi bilinçli ``datetime`` sütun tipi.

SQLite ``DATETIME`` değerleri saat dilimi bilgisi olmadan döndürür; bu tip
yazarken UTC'ye çevirir, okurken ``tzinfo=UTC`` ekler. Böylece API'de
``2026-01-01T09:00:00Z`` gibi tutarlı ISO-8601 değerleri üretilir.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator):
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: object) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: object) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
