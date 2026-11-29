"""Ders notu şemaları."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from ..core.enums import NoteFocus, NoteFormat
from .common import ApiModel


class NoteGenerateRequest(ApiModel):
    course_id: str = Field(min_length=1)
    document_ids: list[str] | None = Field(
        default=None,
        description="Boş bırakılırsa dersin tüm indeksli PDF'leri kullanılır.",
    )
    format: NoteFormat = NoteFormat.DETAILED
    focus: NoteFocus = NoteFocus.CONCEPTS
    title: str | None = Field(default=None, max_length=200)
    save: bool = Field(default=True, description="False ise yalnızca üretir, kaydetmez.")


class NoteRead(ApiModel):
    id: str
    course_id: str
    title: str
    format: NoteFormat
    focus: NoteFocus
    markdown: str
    char_count: int = 0
    model: str = ""
    map_unit_count: int = 0
    duration_ms: int = 0
    source_document_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class NoteSummary(ApiModel):
    id: str
    course_id: str
    title: str
    format: NoteFormat
    focus: NoteFocus
    char_count: int = 0
    model: str = ""
    excerpt: str = ""
    created_at: datetime


class NoteExportRequest(ApiModel):
    export_format: Literal["md", "pdf"] = "md"
    include_sources: bool = True
