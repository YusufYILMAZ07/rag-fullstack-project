"""API ve servislerde paylaşılan numaralandırmalar."""

from __future__ import annotations

from enum import StrEnum


class NoteFormat(StrEnum):
    """Ders notu biçimleri."""

    CORNELL = "cornell"
    QUICK_SUMMARY = "quick_summary"
    DETAILED = "detailed"


class NoteFocus(StrEnum):
    """Ders notu odağı."""

    CONCEPTS = "concepts"
    FORMULAS = "formulas"
    EXAM = "exam"


class DocumentStatus(StrEnum):
    PENDING = "pending"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class ChatRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class ComponentState(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"
    DISABLED = "disabled"
