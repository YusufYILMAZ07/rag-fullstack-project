"""Sunucu taraflı olay (SSE) sözleşmesi — tüm akış uçları bu yardımcıları kullanır.

Çerçeve (her olaydan sonra bir boş satır)::

    event: token
    data: {"text": "Türev, "}

15 saniye boyunca yeni olay gelmezse istemciye ``": ping"`` yorum satırı gönderilir;
tarayıcı/istemci bağlantıyı canlı tutar, JSON ayrıştırıcısı bu satırı yok sayar.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Mapping
from typing import Any

from fastapi import Request
from fastapi.responses import StreamingResponse

logger = logging.getLogger(__name__)

#: Veri gelmediğinde gönderilecek keep-alive aralığı (saniye).
SSE_HEARTBEAT_SECONDS = 15.0
#: Tüm SSE yanıtlarında kullanılan ortak başlıklar (ara sunucu tamponlaması kapalı).
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def sse_event(event: str, data: Mapping[str, Any] | None = None) -> str:
    """Tek bir SSE olayını standart çerçeveyle biçimlendirir."""
    payload = json.dumps(dict(data or {}), ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def sse_heartbeat() -> str:
    """İstemciye gönderilen keep-alive yorum satırı."""
    return ": ping\n\n"


def sse_from_mapping(item: Mapping[str, Any]) -> str:
    """``{"event": ..., "data": {...}}`` sözlüğünü SSE metnine çevirir."""
    data = item.get("data")
    return sse_event(
        str(item.get("event") or "message"), data if isinstance(data, Mapping) else {}
    )


async def with_heartbeat(
    events: AsyncIterator[Mapping[str, Any]],
    *,
    request: Request | None = None,
    interval: float = SSE_HEARTBEAT_SECONDS,
) -> AsyncIterator[str]:
    """Olay akışını 15 sn'lik keep-alive satırlarıyla ve kopma denetimiyle sarar.

    Kaynak akış ``{"event": ..., "data": {...}}`` sözlükleri üretir; bu yardımcı
    bunları SSE metnine çevirir. İstemci koptuğunda kaynak jeneratör kapatılır.
    """
    iterator = events.__aiter__()
    pending: asyncio.Future[Mapping[str, Any]] = asyncio.ensure_future(anext(iterator))
    try:
        while True:
            if request is not None and await request.is_disconnected():
                return
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield sse_heartbeat()
                continue
            try:
                item = pending.result()
            except StopAsyncIteration:
                return
            yield sse_from_mapping(item)
            pending = asyncio.ensure_future(anext(iterator))
    finally:
        if not pending.done():
            pending.cancel()
            with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                await pending
        aclose = getattr(iterator, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except (RuntimeError, StopAsyncIteration):
                logger.debug("SSE kaynağı kapatılırken hata", exc_info=True)


def event_stream_response(
    events: AsyncIterator[Mapping[str, Any]], *, request: Request | None = None
) -> StreamingResponse:
    """Olay sözlüğü akışından standart bir ``text/event-stream`` yanıtı üretir."""
    return StreamingResponse(
        with_heartbeat(events, request=request),
        media_type="text/event-stream",
        headers=dict(SSE_HEADERS),
    )
