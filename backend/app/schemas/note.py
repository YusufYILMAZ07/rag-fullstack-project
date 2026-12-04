"""Ders notu şemaları."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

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
    #: Opsiyonel sayfa aralığı. Dev kitaplarda (400+ sayfa) tüm belgeyi işlemek
    #: yerine yalnızca istenen bölüm özetlenir; ikisi de boşsa tüm sayfalar alınır.
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _check_page_range(self) -> NoteGenerateRequest:
        if (
            self.page_start is not None
            and self.page_end is not None
            and self.page_end < self.page_start
        ):
            raise ValueError("page_end, page_start değerinden küçük olamaz")
        return self

    @property
    def page_span_label(self) -> str:
        """Kullanıcıya gösterilecek aralık etiketi (boşsa ``boş``)."""
        if self.page_start is None and self.page_end is None:
            return ""
        if self.page_end is None:
            return f"s. {self.page_start}+"
        if self.page_start is None:
            return f"s. 1-{self.page_end}"
        return f"s. {self.page_start}-{self.page_end}"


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
