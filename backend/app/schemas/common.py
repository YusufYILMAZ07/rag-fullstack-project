"""API şemaları için ortak temel sınıflar."""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    """ORM nesnelerinden okunabilen, boşlukları kırpılmış API modeli."""

    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        str_strip_whitespace=True,
    )


class Message(ApiModel):
    detail: str


class PageParams(ApiModel):
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


T = TypeVar("T")


class Page(ApiModel, Generic[T]):
    """Basit sayfalama zarfı."""

    items: list[T]
    total: int
    limit: int
    offset: int
