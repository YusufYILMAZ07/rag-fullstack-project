"""Flashcard ve mini quiz üretimi (LLM → katı JSON → Pydantic doğrulaması).

Modelin serbest metin döndürme riskine karşı iki katmanlı koruma vardır:
``extract_json_object`` ile gövde ayıklanır, ardından Pydantic şeması doğrular.
Geçersiz kart/soru tek tek atılır; üretim tümden düşmez. JSON hiç çözümlenemezse
aynı istem **bir kez** yeniden denenir (``_parse`` boş gövde döndürür).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from ..core.config import Settings
from ..core.errors import UpstreamError
from ..core.utils import extract_json_object
from ..rag.prompts import build_study_messages
from .llm_service import OllamaLlm

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]


class _CardPayload(BaseModel):
    front: str = Field(min_length=3)
    back: str = Field(min_length=1)
    source: str = ""


class _QuestionPayload(BaseModel):
    question: str = Field(min_length=5)
    options: list[str]
    answer_index: int = 0
    explanation: str = ""
    source: str = ""

    @field_validator("options")
    @classmethod
    def _exactly_four(cls, value: list[str]) -> list[str]:
        options = [str(item).strip() for item in value if str(item).strip()]
        if len(options) != 4:
            raise ValueError("Tam olarak 4 seçenek gerekir")
        return options

    @field_validator("answer_index")
    @classmethod
    def _index_in_range(cls, value: int) -> int:
        if not 0 <= int(value) <= 3:
            raise ValueError("answer_index 0-3 aralığında olmalı")
        return int(value)


class _StudyPayload(BaseModel):
    cards: list[_CardPayload] = Field(default_factory=list)
    questions: list[_QuestionPayload] = Field(default_factory=list)


@dataclass(slots=True)
class StudyCard:
    front: str
    back: str
    source: str = ""


@dataclass(slots=True)
class StudyQuestion:
    question: str
    options: list[str]
    answer_index: int
    explanation: str = ""
    source: str = ""


@dataclass(slots=True)
class StudySet:
    cards: list[StudyCard] = field(default_factory=list)
    questions: list[StudyQuestion] = field(default_factory=list)
    model: str = ""


def _windows(text: str, budget: int, *, max_windows: int = 6) -> list[str]:
    """Uzun metni ~``budget`` karakterlik pencerelere böler (paragraf sınırlarına saygılı)."""
    paragraphs = [chunk.strip() for chunk in (text or "").split("\n\n") if chunk.strip()]
    windows: list[str] = []
    current: list[str] = []
    size = 0
    for paragraph in paragraphs:
        if current and size + len(paragraph) > budget:
            windows.append("\n\n".join(current))
            current, size = [], 0
        current.append(paragraph)
        size += len(paragraph)
    if current:
        windows.append("\n\n".join(current))
    if not windows:
        return []

    while len(windows) > max_windows:
        merged: list[str] = []
        for index in range(0, len(windows), 2):
            merged.append("\n\n".join(windows[index : index + 2]))
        windows = merged
    return windows


def _distribute(total: int, buckets: int) -> list[int]:
    if buckets <= 0:
        return []
    base, remainder = divmod(max(0, total), buckets)
    return [base + (1 if index < remainder else 0) for index in range(buckets)]


class StudyService:
    """Not metninden flashcard ve quiz üretir (DB kaydı router'da)."""

    def __init__(self, settings: Settings, llm: OllamaLlm) -> None:
        self._settings = settings
        self._llm = llm

    async def generate(
        self,
        *,
        source_text: str,
        course_name: str,
        card_count: int = 10,
        question_count: int = 5,
        on_progress: ProgressCallback | None = None,
    ) -> StudySet:
        text = (source_text or "").strip()
        if len(text) < 200:
            raise UpstreamError(
                "Çalışma seti üretmek için yeterli metin yok; daha uzun bir ders notu seçin."
            )
        if card_count <= 0 and question_count <= 0:
            return StudySet(model=self._llm.model)

        windows = _windows(text, self._settings.note_reduce_input_chars)
        if not windows:
            raise UpstreamError("Kaynak metin pencerelere ayrılamadı.")

        card_budget = _distribute(card_count, len(windows))
        question_budget = _distribute(question_count, len(windows))

        cards: list[StudyCard] = []
        questions: list[StudyQuestion] = []
        total = len(windows)

        for index, window in enumerate(windows):
            need_cards, need_questions = card_budget[index], question_budget[index]
            if need_cards == 0 and need_questions == 0:
                continue

            await self._progress(
                on_progress,
                stage="generate",
                index=index + 1,
                total=total,
                message=f"Pencere {index + 1}/{total}: kart ve sorular üretiliyor",
                progress=(index + 1) / total,
            )
            messages = build_study_messages(
                text=window,
                card_count=need_cards,
                question_count=need_questions,
                course_name=course_name,
            )
            payload = self._parse(
                await self._llm.chat(messages, temperature=0.2, format="json")
            )
            if not payload.cards and not payload.questions:
                # Bozuk/boş JSON: temizleme başarısız olduysa **bir kez** yeniden dene.
                logger.warning(
                    "Pencere %d/%d için geçerli JSON alınamadı; 1 kez yeniden deneniyor",
                    index + 1,
                    total,
                )
                payload = self._parse(
                    await self._llm.chat(messages, temperature=0.2, format="json")
                )
            cards.extend(
                StudyCard(front=item.front.strip(), back=item.back.strip(), source=item.source)
                for item in payload.cards
            )
            questions.extend(
                StudyQuestion(
                    question=item.question.strip(),
                    options=list(item.options),
                    answer_index=item.answer_index,
                    explanation=item.explanation.strip(),
                    source=item.source,
                )
                for item in payload.questions
            )

        unique_cards = _dedupe(cards, key=lambda card: card.front)
        unique_questions = _dedupe(questions, key=lambda item: item.question)
        cards = unique_cards[:card_count] if card_count else []
        questions = unique_questions[:question_count] if question_count else []

        if card_count and not cards:
            raise UpstreamError(
                "Model geçerli flashcard üretemedi. Daha küçük bir not veya farklı model deneyin."
            )
        if question_count and not questions:
            # Yalnızca quiz istenip model boş dönerse sessizce boş liste dönme.
            raise UpstreamError(
                "Model geçerli quiz sorusu üretemedi. Daha küçük bir not veya farklı model deneyin."
            )
        return StudySet(cards=cards, questions=questions, model=self._llm.model)

    # ----------------------------------------------------------------- internal
    def _parse(self, raw: str) -> _StudyPayload:
        try:
            data = extract_json_object(raw)
        except ValueError as exc:
            logger.warning("Çalışma seti JSON çözümlenemedi: %s | %s", exc, raw[:300])
            return _StudyPayload()

        try:
            return _StudyPayload.model_validate(data)
        except ValidationError as exc:
            logger.warning("Çalışma seti şema doğrulaması başarısız: %s", exc)

        cards: list[_CardPayload] = []
        for item in data.get("cards") or []:
            try:
                cards.append(_CardPayload.model_validate(item))
            except ValidationError:
                continue

        questions: list[_QuestionPayload] = []
        for item in data.get("questions") or []:
            try:
                questions.append(_QuestionPayload.model_validate(item))
            except ValidationError:
                continue

        return _StudyPayload(cards=cards, questions=questions)

    @staticmethod
    async def _progress(callback: ProgressCallback | None, **payload: Any) -> None:
        if callback is None:
            return
        try:
            await callback(payload)
        except Exception:  # pragma: no cover - istemci koptu
            logger.debug("İlerleme geri çağrısı başarısız", exc_info=True)


def _dedupe(items: Sequence[Any], *, key: Callable[[Any], str]) -> list[Any]:
    seen: set[str] = set()
    unique: list[Any] = []
    for item in items:
        fingerprint = " ".join(key(item).split()).casefold()
        if not fingerprint or fingerprint in seen:
            continue
        seen.add(fingerprint)
        unique.append(item)
    return unique
