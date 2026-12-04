"""Feynman aktif öğrenme ve kavram yanılgısı tespiti uç noktaları.

* ``POST /courses/{course_id}/feynman/evaluate`` — anlatımı değerlendirir ve kaydeder
* ``GET  /courses/{course_id}/feynman/history`` — geçmiş değerlendirmeler (yeniden eskiye)
* ``DELETE /feynman/{session_id}`` — tek kaydı siler

Değerlendirme yalnızca dersin indekslenmiş içeriği varsa yapılır (``404``);
atıflar modelin yazdığı sayfaya değil, getirilen parçalara göre üretilir.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.errors import NotFoundError
from ..db.models import Course, FeynmanSession
from ..db.session import get_session
from ..deps import get_feynman_service
from ..schemas.feynman import (
    FeynmanEvaluateRequest,
    FeynmanSessionRead,
)
from ..services.feynman_service import FeynmanService

router = APIRouter(tags=["feynman"])


async def _get_course(session: AsyncSession, course_id: str) -> Course:
    course = await session.get(Course, course_id)
    if course is None:
        raise NotFoundError("Ders bulunamadı.", details={"course_id": course_id})
    return course


@router.post(
    "/courses/{course_id}/feynman/evaluate",
    response_model=FeynmanSessionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Feynman anlatımını değerlendir",
)
async def evaluate_feynman(
    course_id: str,
    payload: FeynmanEvaluateRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    service: Annotated[FeynmanService, Depends(get_feynman_service)],
) -> FeynmanSessionRead:
    """Öğrencinin anlatımını puanlar; yanılgı ve eksikleri kaydeder."""
    course = await _get_course(session, course_id)
    evaluation = await service.evaluate(
        topic=payload.topic,
        explanation=payload.explanation,
        course_id=course.id,
        course_name=course.name,
        top_k=payload.top_k,
    )

    row = FeynmanSession(
        course_id=course.id,
        topic=payload.topic.strip(),
        explanation=payload.explanation.strip(),
        score=evaluation.score,
        mastery=evaluation.mastery.value,
        feedback=evaluation.feedback,
        missing_points=list(evaluation.missing_points),
        misconceptions=[item.model_dump(mode="json") for item in evaluation.misconceptions],
        follow_up_question=evaluation.follow_up_question,
        citations=[citation.model_dump(mode="json") for citation in evaluation.citations],
        retrieved_chunks=evaluation.retrieved_chunks,
        model=evaluation.model,
        engine=evaluation.engine,
        provider=evaluation.provider,
        fallback_used=evaluation.fallback_used,
        fallback_reason=evaluation.fallback_reason,
        latency_ms=evaluation.latency_ms,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return FeynmanSessionRead.model_validate(row)


@router.get(
    "/courses/{course_id}/feynman/history",
    response_model=list[FeynmanSessionRead],
    summary="Feynman değerlendirme geçmişi",
)
async def list_feynman_sessions(
    course_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[FeynmanSessionRead]:
    """Dersin değerlendirmelerini yeniden eskiye döndürür."""
    await _get_course(session, course_id)
    rows = (
        await session.execute(
            select(FeynmanSession)
            .where(FeynmanSession.course_id == course_id)
            .order_by(FeynmanSession.created_at.desc())
            .limit(limit)
        )
    ).scalars()
    return [FeynmanSessionRead.model_validate(row) for row in rows]


@router.delete(
    "/feynman/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Feynman kaydını sil",
)
async def delete_feynman_session(
    session_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    row = await session.get(FeynmanSession, session_id)
    if row is None:
        raise NotFoundError(
            "Feynman değerlendirmesi bulunamadı.", details={"session_id": session_id}
        )
    await session.delete(row)
    await session.commit()
