"""Ders (course) uç noktaları.

* ``POST /courses`` — yeni ders
* ``GET /courses`` — ders listesi (belge/not/parça sayılarıyla)
* ``GET/PATCH/DELETE /courses/{id}`` — tek ders

Ders silme işlemi üç katmanı birlikte temizler: ChromaDB vektörleri + BM25
indeksi (``IngestService.purge_course``), diskteki PDF klasörü ve SQLite
kayıtları (belgeler/notlar FK ``ON DELETE CASCADE`` ile).
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import get_settings
from ..core.errors import NotFoundError
from ..db.models import Course, Document, Note
from ..db.session import get_session
from ..deps import get_ingest_service
from ..schemas.course import CourseCreate, CourseDeleteResult, CourseRead, CourseUpdate
from ..services.ingest_service import IngestService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/courses", tags=["courses"])

CourseStats = dict[str, tuple[int, int, int]]


async def _course_stats(session: AsyncSession, course_ids: Sequence[str]) -> CourseStats:
    """Ders başına (belge, parça, not) sayılarını iki sorguda toplar (N+1 yok)."""
    if not course_ids:
        return {}

    document_rows = (
        await session.execute(
            select(
                Document.course_id,
                func.count(Document.id),
                func.coalesce(func.sum(Document.chunk_count), 0),
            )
            .where(Document.course_id.in_(course_ids))
            .group_by(Document.course_id)
        )
    ).all()
    note_rows = (
        await session.execute(
            select(Note.course_id, func.count(Note.id))
            .where(Note.course_id.in_(course_ids))
            .group_by(Note.course_id)
        )
    ).all()

    stats: CourseStats = {
        course_id: (int(documents), int(chunks), 0)
        for course_id, documents, chunks in document_rows
    }
    for course_id, notes in note_rows:
        documents, chunks, _ = stats.get(course_id, (0, 0, 0))
        stats[course_id] = (documents, chunks, int(notes))
    return stats


def _to_read(course: Course, stats: CourseStats) -> CourseRead:
    documents, chunks, notes = stats.get(course.id, (0, 0, 0))
    return CourseRead(
        id=course.id,
        name=course.name,
        description=course.description,
        created_at=course.created_at,
        updated_at=course.updated_at,
        document_count=documents,
        note_count=notes,
        chunk_count=chunks,
    )


async def _get_course(session: AsyncSession, course_id: str) -> Course:
    course = await session.get(Course, course_id)
    if course is None:
        raise NotFoundError("Ders bulunamadı.", details={"course_id": course_id})
    return course


def _rmtree_quietly(path: Path) -> None:
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        return
    except OSError:  # pragma: no cover - disk hatası silmeyi engellemesin
        logger.warning("Ders klasörü silinemedi: %s", path, exc_info=True)


@router.get("", response_model=list[CourseRead], summary="Dersleri listele")
async def list_courses(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[CourseRead]:
    """Tüm dersleri, belge/not/parça sayılarıyla birlikte döndürür."""
    courses = (
        (
            await session.execute(
                select(Course).order_by(Course.created_at.desc(), Course.name)
            )
        )
        .scalars()
        .all()
    )
    stats = await _course_stats(session, [course.id for course in courses])
    return [_to_read(course, stats) for course in courses]


@router.post(
    "",
    response_model=CourseRead,
    status_code=status.HTTP_201_CREATED,
    summary="Ders oluştur",
)
async def create_course(
    payload: CourseCreate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CourseRead:
    course = Course(name=payload.name, description=payload.description)
    session.add(course)
    await session.commit()
    await session.refresh(course)
    logger.info("Ders oluşturuldu: %s (%s)", course.name, course.id)
    return _to_read(course, {})


@router.get("/{course_id}", response_model=CourseRead, summary="Ders ayrıntısı")
async def get_course(
    course_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CourseRead:
    course = await _get_course(session, course_id)
    stats = await _course_stats(session, [course_id])
    return _to_read(course, stats)


@router.patch("/{course_id}", response_model=CourseRead, summary="Ders güncelle")
async def update_course(
    course_id: str,
    payload: CourseUpdate,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CourseRead:
    course = await _get_course(session, course_id)
    updates = payload.model_dump(exclude_unset=True)
    # ``exclude_none`` kullanılmaz: ``description: null`` alanı temizlemek için geçerlidir.
    if "description" in updates and updates["description"] is None:
        updates["description"] = ""
    # Zorunlu alan ``name`` null olamaz; açıkça null gönderilirse yok sayılır.
    if updates.get("name") is None:
        updates.pop("name", None)
    for field, value in updates.items():
        setattr(course, field, value)
    if updates:
        await session.commit()
        await session.refresh(course)
    stats = await _course_stats(session, [course_id])
    return _to_read(course, stats)


@router.delete(
    "/{course_id}", response_model=CourseDeleteResult, summary="Ders ve tüm verileri sil"
)
async def delete_course(
    course_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    ingest: Annotated[IngestService, Depends(get_ingest_service)],
) -> CourseDeleteResult:
    """Dersi, PDF'lerini, vektörlerini, BM25 indeksini ve notlarını siler."""
    course = await _get_course(session, course_id)
    removed_documents = int(
        await session.scalar(
            select(func.count(Document.id)).where(Document.course_id == course_id)
        )
        or 0
    )

    removed_chunks = await ingest.purge_course(course_id)
    await asyncio.to_thread(_rmtree_quietly, get_settings().upload_dir / course_id)

    await session.delete(course)
    await session.commit()
    logger.info(
        "Ders silindi: %s (%d belge, %d parça)",
        course_id,
        removed_documents,
        removed_chunks,
    )
    return CourseDeleteResult(
        course_id=course_id,
        removed_documents=removed_documents,
        removed_chunks=removed_chunks,
    )
