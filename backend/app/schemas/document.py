"""PDF belgesi şemaları."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from ..core.enums import DocumentStatus
from .common import ApiModel


class DocumentRead(ApiModel):
    id: str
    course_id: str
    file_name: str
    file_hash: str
    status: DocumentStatus
    page_count: int = 0
    char_count: int = 0
    chunk_count: int = 0
    ocr_page_count: int = 0
    table_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    error_message: str | None = None
    indexed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class IndexReport(ApiModel):
    """İndeksleme sonucu (Adım 2'de yükleme uçlarının yanıtı)."""

    document_id: str
    course_id: str
    file_name: str
    file_hash: str
    page_count: int
    char_count: int
    chunk_count: int
    ocr_page_count: int = 0
    table_count: int = 0
    removed_repeated_lines: int = 0
    duration_ms: int = 0
    warnings: list[str] = Field(default_factory=list)
