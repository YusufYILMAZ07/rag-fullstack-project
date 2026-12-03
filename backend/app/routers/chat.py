"""Kaynak atıflı soru-cevap (RAG) uç noktaları.

* ``POST /chat/ask`` — JSON yanıt (``stream=true`` ise aynı uç SSE döner)
* ``POST /chat/ask/stream`` — **SSE**: ``meta`` → ``citations`` → ``token``* → ``done``
* ``GET /courses/{id}/chat/history`` — oturum bazlı sohbet geçmişi
* ``DELETE /courses/{id}/chat/history`` — geçmişi temizler

Her soru ve yanıt SQLite'a yazılır; yanıtla birlikte ``[Dosya.pdf, s. 12]``
biçimli deterministik atıf listesi döner.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import get_settings
from ..core.enums import ChatRole
from ..core.errors import AppError, NotFoundError
from ..core.sse import SSE_HEADERS, with_heartbeat
from ..core.utils import new_id
from ..db.models import ChatMessage, Course
from ..db.session import get_session, get_session_factory
from ..deps import get_qa_service
from ..rag.qa import QaAnswer, QaService
from ..schemas.chat import AskRequest, AskResponse, ChatMessageRead, Citation
from ..schemas.common import Message
from ..services.llm_router import reset_route

logger = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])

_SSE_ERROR_MESSAGE = "Soru-cevap akışı sırasında beklenmeyen bir hata oluştu."


async def _get_course(session: AsyncSession, course_id: str) -> Course:
    course = await session.get(Course, course_id)
    if course is None:
        raise NotFoundError("Ders bulunamadı.", details={"course_id": course_id})
    return course


async def _load_history(
    session: AsyncSession, session_id: str, limit: int
) -> list[tuple[str, str]]:
    """Oturumun son ``limit`` mesajını kronolojik sırayla döndürür."""
    if limit <= 0:
        return []
    rows = (
        (
            await session.execute(
                select(ChatMessage)
                .where(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [(row.role, row.content) for row in reversed(rows)]


async def _save_turn(
    session: AsyncSession,
    *,
    course_id: str,
    session_id: str,
    question: str,
    answer: str,
    citations: Sequence[Citation],
    model: str,
    latency_ms: int,
) -> None:
    """Kullanıcı sorusunu ve asistan yanıtını tek işlemde kaydeder."""
    payload = [citation.model_dump(mode="json") for citation in citations]
    session.add_all(
        [
            ChatMessage(
                course_id=course_id,
                session_id=session_id,
                role=ChatRole.USER.value,
                content=question,
            ),
            ChatMessage(
                course_id=course_id,
                session_id=session_id,
                role=ChatRole.ASSISTANT.value,
                content=answer,
                citations=payload,
                model=model,
                latency_ms=latency_ms,
            ),
        ]
    )
    await session.commit()


def _to_response(session_id: str, result: QaAnswer) -> AskResponse:
    return AskResponse(
        session_id=session_id,
        answer=result.answer,
        citations=result.citations,
        model=result.model,
        retrieved_chunks=len(result.used_chunks),
        latency_ms=result.latency_ms,
        grounded=result.grounded,
        engine=result.engine,
        provider=result.provider,
        fallback_used=result.fallback_used,
        fallback_reason=result.fallback_reason,
    )


_PERSIST_ATTEMPTS = 2


async def _persist_turn(**kwargs: Any) -> None:
    """Sohbet turunu **kendi oturumunda** yazar.

    SSE sırasında istek oturumu istemci kopsa da kapanabilir; ayrı oturum
    kullanmak yanıtın geçmişe her koşulda yazılmasını sağlar. Yazma başarısız
    olursa akış bozulmaz, yalnızca günlüğe hata düşer (kullanıcı yanıtı görür).
    """
    for attempt in range(1, _PERSIST_ATTEMPTS + 1):
        try:
            async with get_session_factory()() as task_session:
                await _save_turn(task_session, **kwargs)
            return
        except Exception:  # geçmiş kaydı akışı engellememeli
            if attempt >= _PERSIST_ATTEMPTS:
                logger.exception(
                    "Sohbet turu kaydedilemedi (oturum=%s)", kwargs.get("session_id")
                )
                return
            await asyncio.sleep(0.05 * attempt)


async def _stream_response(
    payload: AskRequest,
    request: Request,
    session: AsyncSession,
    qa: QaService,
) -> StreamingResponse:
    """Soru-cevap akışını standart SSE olaylarıyla yayınlar ve geçmişi kaydeder."""
    course = await _get_course(session, payload.course_id)
    session_id = payload.session_id or new_id()
    history = await _load_history(
        session, session_id, get_settings().chat_history_messages
    )

    async def events() -> AsyncIterator[dict[str, Any]]:
        answer_parts: list[str] = []
        citations: list[Citation] = []
        model = ""
        latency_ms = 0
        grounded = True
        # Önceki turun rota bilgisi yeni yanıta sızmasın.
        reset_route()
        try:
            async for item in qa.stream_answer(
                question=payload.question,
                course_id=course.id,
                document_ids=payload.document_ids,
                top_k=payload.top_k,
                history=history,
            ):
                name = str(item.get("event") or "")
                data = dict(item.get("data") or {})
                if name == "meta":
                    model = str(data.get("model") or "")
                    data["session_id"] = session_id
                elif name == "citations":
                    citations = [
                        Citation.model_validate(entry)
                        for entry in data.get("citations") or []
                    ]
                elif name == "token":
                    answer_parts.append(str(data.get("text") or ""))
                elif name == "error":
                    yield {"event": "error", "data": data}
                    return
                elif name == "done":
                    latency_ms = int(data.get("latency_ms") or 0)
                    if not citations:
                        citations = [
                            Citation.model_validate(entry)
                            for entry in data.get("citations") or []
                        ]
                    grounded = bool(data.get("grounded", True))
                    await _persist_turn(
                        course_id=course.id,
                        session_id=session_id,
                        question=payload.question,
                        answer="".join(answer_parts),
                        citations=citations,
                        model=model or str(data.get("model") or ""),
                        latency_ms=latency_ms,
                    )
                    data["session_id"] = session_id
                    data["grounded"] = grounded
                yield {"event": name or "message", "data": data}
        except AppError as exc:
            yield {"event": "error", "data": {"message": exc.message}}
        except Exception:
            logger.exception("Sohbet akışı çöktü (ders=%s)", payload.course_id)
            yield {"event": "error", "data": {"message": _SSE_ERROR_MESSAGE}}

    return StreamingResponse(
        with_heartbeat(events(), request=request),
        media_type="text/event-stream",
        headers=dict(SSE_HEADERS),
    )


@router.post("/chat/ask", response_model=AskResponse, summary="Kaynak atıflı soru sor")
async def ask(
    payload: AskRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    qa: Annotated[QaService, Depends(get_qa_service)],
) -> AskResponse | StreamingResponse:
    """``stream=true`` ise ``/chat/ask/stream`` ile aynı SSE akışını döndürür."""
    if payload.stream:
        return await _stream_response(payload, request, session, qa)

    course = await _get_course(session, payload.course_id)
    session_id = payload.session_id or new_id()
    history = await _load_history(
        session, session_id, get_settings().chat_history_messages
    )
    reset_route()
    result = await qa.answer(
        question=payload.question,
        course_id=course.id,
        document_ids=payload.document_ids,
        top_k=payload.top_k,
        history=history,
    )
    await _save_turn(
        session,
        course_id=course.id,
        session_id=session_id,
        question=payload.question,
        answer=result.answer,
        citations=result.citations,
        model=result.model,
        latency_ms=result.latency_ms,
    )
    return _to_response(session_id, result)


@router.post("/chat/ask/stream", summary="Kaynak atıflı soru-cevap (SSE)")
async def ask_stream(
    payload: AskRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    qa: Annotated[QaService, Depends(get_qa_service)],
) -> StreamingResponse:
    """``meta`` → ``citations`` → ``token``* → ``done``; hata olursa ``error``."""
    return await _stream_response(payload, request, session, qa)


@router.get(
    "/courses/{course_id}/chat/history",
    response_model=list[ChatMessageRead],
    summary="Sohbet geçmişi",
)
async def chat_history(
    course_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    session_id: Annotated[str | None, Query(description="Oturum filtresi")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ChatMessageRead]:
    """Kronolojik sırayla döner; ``session_id`` verilmezse tüm oturumlar gelir."""
    await _get_course(session, course_id)
    statement = (
        select(ChatMessage)
        .where(ChatMessage.course_id == course_id)
        .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
        .limit(limit)
    )
    if session_id is not None:
        statement = statement.where(ChatMessage.session_id == session_id)
    rows = (await session.execute(statement)).scalars().all()
    return [ChatMessageRead.model_validate(row) for row in rows]


@router.delete(
    "/courses/{course_id}/chat/history",
    response_model=Message,
    summary="Sohbet geçmişini temizle",
)
async def clear_chat_history(
    course_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    session_id: Annotated[
        str | None, Query(description="Yalnızca bu oturumu temizler")
    ] = None,
) -> Message:
    """Dersin tüm sohbetini (veya tek oturumunu) siler."""
    await _get_course(session, course_id)
    statement = delete(ChatMessage).where(ChatMessage.course_id == course_id)
    if session_id is not None:
        statement = statement.where(ChatMessage.session_id == session_id)
    result = await session.execute(statement)
    await session.commit()
    removed = int(result.rowcount or 0)
    logger.info("Sohbet geçmişi temizlendi: ders=%s, %d mesaj", course_id, removed)
    return Message(detail=f"{removed} mesaj silindi.")
