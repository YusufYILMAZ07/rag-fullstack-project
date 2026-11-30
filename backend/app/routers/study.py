"""Flashcard / quiz üretimi ve SM-2 tekrar takvimi uç noktaları.

* ``POST /study/generate`` — ders veya not üzerinden kart + 4 şıklı quiz üretir
* ``GET /study/due?course_id=`` — zamanı gelen kartlar (SM-2)
* ``GET /courses/{id}/flashcards`` — dersin tüm kartları
* ``GET /courses/{id}/quiz`` — SQLite'a kaydedilmiş quiz soruları (``limit``)
* ``POST /flashcards/{id}/review`` — SM-2 kalite puanı (0-5) ile tekrarı işler

Üretim çıktısı Pydantic ile katı doğrulanır; bozuk JSON'da servis bir kez
yeniden dener. Kartlar ``due_at=şimdi`` ile açılır, yani hemen çalışılabilir.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.errors import NotFoundError, ValidationAppError
from ..core.utils import utcnow
from ..db.models import Course, Flashcard, Note, QuizQuestion
from ..db.session import get_session
from ..deps import get_study_service, get_vector_store
from ..rag.vector_store import VectorStore
from ..schemas.flashcard import (
    FlashcardRead,
    FlashcardReviewRequest,
    FlashcardReviewResult,
    QuizQuestionRead,
    StudySetRequest,
    StudySetResponse,
)
from ..services.srs import SrsState
from ..services.srs import review as apply_review
from ..services.study_service import StudyService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["study"])

#: Dersten üretilecek kaynak metnin üst sınırı (LLM bağlamını korur).
_MAX_SOURCE_CHARS = 60_000
#: Çalışma seti üretimi için gereken asgari kaynak uzunluğu.
_MIN_SOURCE_CHARS = 200


async def _get_course(session: AsyncSession, course_id: str) -> Course:
    course = await session.get(Course, course_id)
    if course is None:
        raise NotFoundError("Ders bulunamadı.", details={"course_id": course_id})
    return course


async def _source_from_vectors(vector_store: VectorStore, course_id: str) -> str:
    """Dersin indekslenmiş parçalarını tek metinde birleştirir (sıralı, sınırlı)."""
    records = await vector_store.fetch_all(where={"course_id": course_id})
    parts = [record.text.strip() for record in records if (record.text or "").strip()]
    return "\n\n".join(parts)[:_MAX_SOURCE_CHARS]


def _ensure_source(text: str) -> str:
    source = (text or "").strip()
    if len(source) < _MIN_SOURCE_CHARS:
        raise ValidationAppError(
            "Çalışma seti üretmek için yeterli metin yok; daha uzun bir ders notu seçin.",
            details={"chars": len(source), "min_chars": _MIN_SOURCE_CHARS},
        )
    return source


@router.post(
    "/study/generate",
    response_model=StudySetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Flashcard ve quiz üret",
)
async def generate_study_set(
    payload: StudySetRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    study: Annotated[StudyService, Depends(get_study_service)],
    vector_store: Annotated[VectorStore, Depends(get_vector_store)],
) -> StudySetResponse:
    """``note_id`` verilirse not metni, verilmezse dersin indeksli içeriği kullanılır."""
    course = await _get_course(session, payload.course_id)

    note: Note | None = None
    if payload.note_id is not None:
        note = await session.get(Note, payload.note_id)
        if note is None or note.course_id != course.id:
            raise NotFoundError(
                "Ders notu bulunamadı.", details={"note_id": payload.note_id}
            )
        source_text = note.markdown
    else:
        source_text = await _source_from_vectors(vector_store, course.id)

    study_set = await study.generate(
        source_text=_ensure_source(source_text),
        course_name=course.name,
        card_count=payload.card_count,
        question_count=payload.question_count,
    )

    now = utcnow()
    cards = [
        Flashcard(
            course_id=course.id,
            note_id=payload.note_id,
            front=card.front,
            back=card.back,
            source_ref=card.source,
            due_at=now,
        )
        for card in study_set.cards
    ]
    questions = [
        QuizQuestion(
            course_id=course.id,
            note_id=payload.note_id,
            question=item.question,
            options=list(item.options),
            correct_index=item.answer_index,
            explanation=item.explanation,
            source_ref=item.source,
        )
        for item in study_set.questions
    ]
    session.add_all([*cards, *questions])
    await session.commit()
    for row in (*cards, *questions):
        await session.refresh(row)

    logger.info(
        "Çalışma seti üretildi: ders=%s, %d kart, %d soru",
        course.id,
        len(cards),
        len(questions),
    )
    return StudySetResponse(
        course_id=course.id,
        note_id=payload.note_id,
        flashcards=[FlashcardRead.model_validate(card) for card in cards],
        quiz=[QuizQuestionRead.model_validate(item) for item in questions],
        model=study_set.model,
    )


@router.get(
    "/study/due", response_model=list[FlashcardRead], summary="Zamanı gelen kartlar"
)
async def due_flashcards(
    session: Annotated[AsyncSession, Depends(get_session)],
    course_id: Annotated[str | None, Query(description="Ders filtresi")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[FlashcardRead]:
    """``due_at <= şimdi`` olan kartları tekrar tarihine göre sıralar."""
    if course_id is not None:
        await _get_course(session, course_id)
    statement = (
        select(Flashcard)
        .where(Flashcard.due_at <= utcnow())
        .order_by(Flashcard.due_at.asc(), Flashcard.created_at.asc())
        .limit(limit)
    )
    if course_id is not None:
        statement = statement.where(Flashcard.course_id == course_id)
    rows = (await session.execute(statement)).scalars().all()
    return [FlashcardRead.model_validate(row) for row in rows]


@router.get(
    "/courses/{course_id}/flashcards",
    response_model=list[FlashcardRead],
    summary="Dersin flashcard'ları",
)
async def list_flashcards(
    course_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[FlashcardRead]:
    """Dersin tüm kartlarını (tekrar durumuyla) yeni→eski sırada döndürür."""
    await _get_course(session, course_id)
    rows = (
        (
            await session.execute(
                select(Flashcard)
                .where(Flashcard.course_id == course_id)
                .order_by(Flashcard.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [FlashcardRead.model_validate(row) for row in rows]


@router.get(
    "/courses/{course_id}/quiz",
    response_model=list[QuizQuestionRead],
    summary="Dersin quiz soruları",
)
async def list_quiz_questions(
    course_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[
        int, Query(ge=1, le=200, description="Döndürülecek soru sayısı")
    ] = 20,
    offset: Annotated[
        int, Query(ge=0, description="Sayfalama için atlanacak soru sayısı")
    ] = 0,
) -> list[QuizQuestionRead]:
    """Dersin kayıtlı quiz sorularını yeni→eski sırada sayfalar.

    ``limit`` en fazla 200'dür; ``offset`` ile tüm sorular sayfa sayfa çekilip
    istemcide silme yerine upsert edilebilir.
    """
    await _get_course(session, course_id)
    rows = (
        (
            await session.execute(
                select(QuizQuestion)
                .where(QuizQuestion.course_id == course_id)
                .order_by(QuizQuestion.created_at.desc(), QuizQuestion.id.desc())
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [QuizQuestionRead.model_validate(row) for row in rows]


@router.post(
    "/flashcards/{card_id}/review",
    response_model=FlashcardReviewResult,
    summary="Kartı SM-2 ile tekrar et",
)
async def review_flashcard(
    card_id: str,
    payload: FlashcardReviewRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> FlashcardReviewResult:
    """Kalite puanına (0-5) göre aralık, kolaylık ve sonraki tekrar tarihini günceller."""
    card = await session.get(Flashcard, card_id)
    if card is None:
        raise NotFoundError("Flashcard bulunamadı.", details={"card_id": card_id})

    now = utcnow()
    result = apply_review(
        SrsState(
            ease_factor=card.ease_factor,
            interval_days=card.interval_days,
            repetitions=card.repetitions,
        ),
        payload.quality,
        now=now,
    )
    card.ease_factor = result.ease_factor
    card.interval_days = result.interval_days
    card.repetitions = result.repetitions
    card.due_at = result.due_at
    card.last_reviewed_at = now
    await session.commit()
    await session.refresh(card)

    logger.info(
        "Kart tekrar edildi: %s (kalite=%d, aralık=%d gün)",
        card.id,
        payload.quality,
        card.interval_days,
    )
    return FlashcardReviewResult(
        id=card.id,
        ease_factor=card.ease_factor,
        interval_days=card.interval_days,
        repetitions=card.repetitions,
        due_at=card.due_at,
    )
