"""Kaynak atıflı soru-cevap (RAG) şemaları."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field, computed_field

from ..core.enums import ChatRole
from .common import ApiModel


class Citation(ApiModel):
    """Tek bir kaynak referansı: ``[DosyaAdı.pdf, s. 12]``."""

    doc_id: str
    file_name: str
    page_number: int = 0
    chunk_id: str = ""
    snippet: str = ""
    score: float = 0.0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def label(self) -> str:
        if self.page_number:
            return f"[{self.file_name}, s. {self.page_number}]"
        return f"[{self.file_name}]"


class AskRequest(ApiModel):
    course_id: str = Field(min_length=1)
    question: str = Field(min_length=2, max_length=2000)
    session_id: str | None = Field(
        default=None, description="Verilmezse yeni bir sohbet oturumu açılır."
    )
    document_ids: list[str] | None = Field(
        default=None, description="Yalnızca bu PDF'lerde arama yapılır."
    )
    top_k: int | None = Field(default=None, ge=1, le=20)
    stream: bool = Field(default=False, description="True ise SSE akışı döner.")


class AskResponse(ApiModel):
    session_id: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    model: str = ""
    retrieved_chunks: int = 0
    latency_ms: int = 0
    grounded: bool = True
    #: ``cloud`` (Gemini/Groq/uyumlu API) veya ``offline`` (Ollama).
    engine: str = ""
    provider: str = ""
    fallback_used: bool = False
    fallback_reason: str = ""


class ChatMessageRead(ApiModel):
    id: str
    course_id: str
    session_id: str
    role: ChatRole
    content: str
    citations: list[Citation] = Field(default_factory=list)
    model: str = ""
    latency_ms: int = 0
    created_at: datetime


StreamEventName = Literal["meta", "token", "citations", "error", "done"]


class StreamEvent(ApiModel):
    """SSE olay zarfı (``data: {"event": ..., "data": {...}}``)."""

    event: StreamEventName
    data: dict[str, Any] = Field(default_factory=dict)
