"""Flashcard ve mini quiz şemaları."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from .common import ApiModel


class FlashcardRead(ApiModel):
    id: str
    course_id: str
    note_id: str | None = None
    front: str
    back: str
    source_ref: str = ""
    ease_factor: float = 2.5
    interval_days: int = 0
    repetitions: int = 0
    due_at: datetime
    last_reviewed_at: datetime | None = None
    created_at: datetime


class FlashcardReviewRequest(ApiModel):
    quality: int = Field(
        ge=0,
        le=5,
        description="SM-2 kalite puanı: 0-2 tekrar gerekli, 3 zor, 4 iyi, 5 kolay.",
    )


class FlashcardReviewResult(ApiModel):
    id: str
    ease_factor: float
    interval_days: int
    repetitions: int
    due_at: datetime


class QuizQuestionRead(ApiModel):
    id: str
    course_id: str
    note_id: str | None = None
    question: str
    options: list[str] = Field(default_factory=list)
    correct_index: int = 0
    explanation: str = ""
    source_ref: str = ""
    created_at: datetime


class StudySetRequest(ApiModel):
    course_id: str = Field(min_length=1)
    note_id: str | None = Field(
        default=None, description="Kaynağı belirli bir ders notuyla sınırlar."
    )
    card_count: int = Field(default=10, ge=1, le=50)
    question_count: int = Field(default=5, ge=0, le=20)


class StudySetResponse(ApiModel):
    course_id: str
    note_id: str | None = None
    flashcards: list[FlashcardRead] = Field(default_factory=list)
    quiz: list[QuizQuestionRead] = Field(default_factory=list)
    model: str = ""
