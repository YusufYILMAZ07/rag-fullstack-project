"""Ders (course) şemaları."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from .common import ApiModel


class CourseCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200, examples=["Lineer Cebir"])
    description: str = Field(default="", max_length=2000)


class CourseUpdate(ApiModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class CourseRead(ApiModel):
    id: str
    name: str
    description: str = ""
    created_at: datetime
    updated_at: datetime
    document_count: int = 0
    note_count: int = 0
    chunk_count: int = 0


class CourseDeleteResult(ApiModel):
    """Ders silme sonucu (vektörler, PDF'ler ve SQLite kayıtları temizlenir)."""

    course_id: str
    removed_documents: int = 0
    removed_chunks: int = 0
