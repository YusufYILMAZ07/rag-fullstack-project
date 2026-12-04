"""Ders notu uç noktaları (Map-Reduce üretim + dışa aktarma).

* ``POST /notes`` — not üretir, SQLite'a kaydeder (``save=false`` ile yalnızca üretir)
* ``POST /notes/stream`` — aynı üretim (**SSE**: ``stage`` → ``token``* → ``done`` | ``error``)
* ``GET /notes?course_id=`` — not listesi (özet)
* ``GET/DELETE /notes/{id}`` — tek not
* ``GET /notes/{id}/export?format=md|pdf`` — indirilebilir dosya

Adım bilgisi ``mapping``/``reducing`` olarak yayınlanır. Nihai not yazılırken
modelin ürettiği her parça **anında** ``token`` olayı olarak iletilir; istemci
not tamamlanmasını beklemeden metni göstermeye başlar. Kayıt işlemi, istek
oturumundan bağımsız ayrı bir SQLite oturumunda yapılır: istemci koparsa akış
görevi iptal edilirken paylaşılan istek oturumunda commit/rollback yarışı
oluşmaz.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.errors import AppError, NotFoundError
from ..core.sse import SSE_HEADERS, with_heartbeat
from ..core.utils import compact_ws, new_id, truncate, utcnow
from ..db.models import Course, Note
from ..db.session import get_session, get_session_factory
from ..deps import get_export_service, get_llm, get_note_service
from ..schemas.common import Message
from ..schemas.note import NoteGenerateRequest, NoteRead, NoteSummary
from ..services.export_service import ExportService
from ..services.llm_router import LlmRouter, reset_route
from ..services.note_service import GeneratedNote, NoteService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/notes", tags=["notes"])

#: Servis aşamaları → istemciye bildirilen aşama adları.
#: ``condense`` (uzun bölümün ön sıkıştırması) da ``mapping`` sayılır; eksik
#: olduğunda bu olaylar sessizce düşüyor ve istemci %5'te donuyor görünüyordu.
_STAGE_EVENTS = {
    "planned": "mapping",
    "condense": "mapping",
    "map": "mapping",
    "reduce": "reducing",
    "final": "reducing",
}


def _route_fields(llm: LlmRouter | None) -> dict[str, Any]:
    """Aktif motoru ``stage`` olayına ekler.

    İlk olaydan itibaren gönderildiğinde istemci "Yerel/Bulut + model" rozetini
    üretim bitmeden gösterebilir; ``fallback_used`` alanı buluttan yerele düşüş
    olduğunda ara olaylarda da güncellenir.
    """
    if llm is None:
        return {}
    info = llm.route_info()
    return {
        "engine": info.engine,
        "provider": info.provider,
        "model": info.model,
        "fallback_used": info.fallback_used,
        "fallback_reason": info.fallback_reason,
    }


async def _get_course(session: AsyncSession, course_id: str) -> Course:
    course = await session.get(Course, course_id)
    if course is None:
        raise NotFoundError("Ders bulunamadı.", details={"course_id": course_id})
    return course


async def _get_note(session: AsyncSession, note_id: str) -> Note:
    note = await session.get(Note, note_id)
    if note is None:
        raise NotFoundError("Ders notu bulunamadı.", details={"note_id": note_id})
    return note


async def _save_note(
    session: AsyncSession, payload: NoteGenerateRequest, generated: GeneratedNote
) -> Note:
    note = Note(
        course_id=payload.course_id,
        title=generated.title,
        format=payload.format.value,
        focus=payload.focus.value,
        markdown=generated.markdown,
        char_count=len(generated.markdown),
        model=generated.model,
        map_unit_count=generated.unit_count,
        duration_ms=generated.duration_ms,
        source_document_ids=list(generated.document_ids),
        warnings=list(generated.warnings),
    )
    session.add(note)
    await session.commit()
    await session.refresh(note)
    logger.info("Ders notu kaydedildi: %s (%d karakter)", note.id, note.char_count)
    return note


def _summary(note: Note) -> NoteSummary:
    return NoteSummary(
        id=note.id,
        course_id=note.course_id,
        title=note.title,
        format=note.format,
        focus=note.focus,
        char_count=note.char_count,
        model=note.model,
        excerpt=truncate(compact_ws(note.markdown), 200),
        created_at=note.created_at,
    )


def _stage_event(
    update: dict[str, Any], *, route: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """Servis ilerleme gövdesini SSE ``stage`` olayına çevirir."""
    stage = _STAGE_EVENTS.get(str(update.get("stage") or ""))
    if stage is None:
        return None
    data: dict[str, Any] = {
        "stage": stage,
        "message": str(update.get("message") or ""),
        "progress": float(update.get("progress") or 0.0),
    }
    if "index" in update:
        data["index"] = int(update["index"])
    if "total" in update:
        data["total"] = int(update["total"])
    if route:
        data.update(route)
    return {"event": "stage", "data": data}


def _done_payload(
    payload: NoteGenerateRequest, generated: GeneratedNote, note: Note | None
) -> dict[str, Any]:
    return {
        "saved": note is not None,
        "note": NoteRead.model_validate(note).model_dump(mode="json") if note else None,
        "title": generated.title,
        "char_count": len(generated.markdown),
        "model": generated.model,
        "engine": generated.engine,
        "provider": generated.provider,
        "fallback_used": generated.fallback_used,
        "fallback_reason": generated.fallback_reason,
        "map_unit_count": generated.unit_count,
        "duration_ms": generated.duration_ms,
        "warnings": list(generated.warnings),
        "course_id": payload.course_id,
        "format": payload.format.value,
        "focus": payload.focus.value,
    }


@router.post(
    "",
    response_model=NoteRead,
    status_code=status.HTTP_201_CREATED,
    summary="Ders notu üret",
)
async def create_note(
    payload: NoteGenerateRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    notes: Annotated[NoteService, Depends(get_note_service)],
) -> NoteRead:
    """Map-Reduce hattıyla not üretir; ``save=true`` ise SQLite'a kaydeder."""
    course = await _get_course(session, payload.course_id)
    reset_route()
    generated = await notes.generate(
        course_id=course.id,
        course_name=course.name,
        note_format=payload.format,
        focus=payload.focus,
        document_ids=payload.document_ids,
        title=payload.title,
        page_start=payload.page_start,
        page_end=payload.page_end,
    )
    if payload.save:
        note = await _save_note(session, payload, generated)
        return NoteRead.model_validate(note)

    now = utcnow()
    return NoteRead(
        id=new_id(),
        course_id=course.id,
        title=generated.title,
        format=payload.format,
        focus=payload.focus,
        markdown=generated.markdown,
        char_count=len(generated.markdown),
        model=generated.model,
        map_unit_count=generated.unit_count,
        duration_ms=generated.duration_ms,
        source_document_ids=list(generated.document_ids),
        warnings=list(generated.warnings),
        created_at=now,
        updated_at=now,
    )


@router.post("/stream", summary="Ders notu üretimi (SSE)")
async def stream_note(
    payload: NoteGenerateRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    notes: Annotated[NoteService, Depends(get_note_service)],
    llm: Annotated[LlmRouter | None, Depends(get_llm)] = None,
) -> StreamingResponse:
    """Üretimi arka planda sürdürüp aşamaları, token'ları ve sonucu SSE ile yayınlar.

    ``token`` olayları modelin akışından geldiği anda iletilir. Not kaydı,
    istek oturumundan bağımsız kısa ömürlü bir oturumda yapılır; istemci
    bağlantıyı kopardığında akış görevi iptal edilir ve bu oturum kapanırken
    yarım işlem geri alınır.

    Her ``stage`` olayı motor bilgisini (``engine``/``provider``/``model``) de
    taşır; böylece istemci rozeti üretim bitmeden gösterebilir. ``llm``
    bağımlılığı isteğe bağlıdır (testlerde doğrudan çağrılabilsin diye).
    """
    course = await _get_course(session, payload.course_id)
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def on_progress(update: dict[str, Any]) -> None:
        queue.put_nowait({"kind": "progress", "payload": update})

    async def on_token(text: str) -> None:
        if text:
            queue.put_nowait({"kind": "token", "text": text})

    async def produce() -> None:
        try:
            reset_route()
            generated = await notes.generate(
                course_id=course.id,
                course_name=course.name,
                note_format=payload.format,
                focus=payload.focus,
                document_ids=payload.document_ids,
                title=payload.title,
                page_start=payload.page_start,
                page_end=payload.page_end,
                on_progress=on_progress,
                on_token=on_token,
            )
            note: Note | None = None
            if payload.save:
                # İstek oturumu yanıt bitince kapanır; üretim dakikalar sürebilir.
                # Ayrı oturum, istemci kopması hâlinde commit/rollback yarışını önler.
                async with get_session_factory()() as task_session:
                    note = await _save_note(task_session, payload, generated)
            queue.put_nowait({"kind": "result", "generated": generated, "note": note})
        except AppError as exc:
            queue.put_nowait({"kind": "error", "message": exc.message})
        except Exception:
            logger.exception("Not akışı çöktü (ders=%s)", payload.course_id)
            queue.put_nowait(
                {
                    "kind": "error",
                    "message": "Ders notu üretilirken beklenmeyen bir hata oluştu.",
                }
            )
        finally:
            queue.put_nowait(None)

    task: asyncio.Task[None] | None = None

    async def events() -> AsyncIterator[dict[str, Any]]:
        nonlocal task
        task = asyncio.create_task(produce(), name="note-stream")
        try:
            yield {
                "event": "stage",
                "data": {
                    "stage": "mapping",
                    "message": "Planlama başladı",
                    "progress": 0.0,
                    **_route_fields(llm),
                },
            }
            while True:
                item = await queue.get()
                if item is None:
                    return
                kind = item.get("kind")
                if kind == "progress":
                    # Ara olaylarda güncel rota yeniden eklenir: buluttan yerele
                    # düşüş (fallback_used) istemciye anında yansır.
                    event = _stage_event(item["payload"], route=_route_fields(llm))
                    if event is not None:
                        yield event
                    continue
                if kind == "token":
                    yield {"event": "token", "data": {"text": item["text"]}}
                    continue
                if kind == "error":
                    yield {"event": "error", "data": {"message": item["message"]}}
                    return
                generated: GeneratedNote = item["generated"]
                yield {
                    "event": "done",
                    "data": _done_payload(payload, generated, item["note"]),
                }
                return
        finally:
            if task is not None and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    return StreamingResponse(
        with_heartbeat(events(), request=request),
        media_type="text/event-stream",
        headers=dict(SSE_HEADERS),
    )


@router.get("", response_model=list[NoteSummary], summary="Notları listele")
async def list_notes(
    session: Annotated[AsyncSession, Depends(get_session)],
    course_id: Annotated[str | None, Query(description="Ders filtresi")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[NoteSummary]:
    """Yeni notlar önce gelir; ``course_id`` verilirse o dersle sınırlanır."""
    if course_id is not None:
        await _get_course(session, course_id)
    statement = select(Note).order_by(Note.created_at.desc(), Note.id.desc()).limit(limit)
    if course_id is not None:
        statement = statement.where(Note.course_id == course_id)
    notes = (await session.execute(statement)).scalars().all()
    return [_summary(note) for note in notes]


@router.get("/{note_id}", response_model=NoteRead, summary="Not ayrıntısı")
async def get_note(
    note_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> NoteRead:
    note = await _get_note(session, note_id)
    return NoteRead.model_validate(note)


@router.delete("/{note_id}", response_model=Message, summary="Notu sil")
async def delete_note(
    note_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Message:
    note = await _get_note(session, note_id)
    await session.delete(note)
    await session.commit()
    logger.info("Ders notu silindi: %s", note_id)
    return Message(detail="Ders notu silindi.")


@router.get("/{note_id}/export", summary="Notu md/pdf olarak indir")
async def export_note(
    note_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    exporter: Annotated[ExportService, Depends(get_export_service)],
    export_format: Annotated[
        Literal["md", "pdf"], Query(alias="format", description="md veya pdf")
    ] = "md",
) -> Response:
    """Unicode güvenli dosya adıyla ``Content-Disposition: attachment`` döner."""
    note = await _get_note(session, note_id)
    meta = {"Format": note.format, "Odak": note.focus, "Model": note.model}
    if export_format == "pdf":
        result = await asyncio.to_thread(
            exporter.to_pdf, title=note.title, markdown=note.markdown, meta=meta
        )
    else:
        result = await asyncio.to_thread(
            exporter.to_markdown, title=note.title, markdown=note.markdown, meta=meta
        )

    disposition = f"attachment; filename*=UTF-8''{quote(result.filename)}"
    return Response(
        content=result.content,
        media_type=result.media_type,
        headers={"Content-Disposition": disposition},
    )
