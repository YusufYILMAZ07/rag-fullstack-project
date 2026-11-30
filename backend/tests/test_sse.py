"""``app/core/sse.py`` SSE sözleşmesinin doğrudan birim testleri.

Kapsam:

* UTF-8 Türkçe gövdenin kaçış dizisi üretmeden çerçevelenmesi
* ``: ping`` keep-alive yorum satırı
* ``with_heartbeat`` idempotent davranışı: beklerken ping, istemci erken
  kapandığında kaynağın tüketilmemesi ve jeneratörün kapatılması
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any

from app.core.sse import (
    SSE_HEADERS,
    event_stream_response,
    sse_event,
    sse_from_mapping,
    sse_heartbeat,
    with_heartbeat,
)


def _payload(frame: str) -> dict[str, Any]:
    """``event: ...\\ndata: {...}\\n\\n`` çerçevesinden JSON gövdesini çıkarır."""
    assert frame.endswith("\n\n")
    _, _, body = frame.partition("data: ")
    return json.loads(body.strip())


class _FakeRequest:
    """``Request.is_disconnected`` yerine geçen sayaçlı sahte istek."""

    def __init__(self, *, disconnect_after: int | None = None) -> None:
        self._disconnect_after = disconnect_after
        self.calls = 0

    async def is_disconnected(self) -> bool:
        self.calls += 1
        if self._disconnect_after is None:
            return False
        return self.calls > self._disconnect_after


def test_sse_event_keeps_turkish_utf8_without_escapes() -> None:
    frame = sse_event("token", {"text": "Türev, fonksiyonun değişim oranıdır."})

    assert frame.startswith("event: token\ndata: ")
    assert frame.endswith("\n\n")
    assert "Türev" in frame
    assert "\\u" not in frame
    assert _payload(frame)["text"] == "Türev, fonksiyonun değişim oranıdır."


def test_sse_event_defaults_to_empty_object_and_stringifies_dates() -> None:
    assert sse_event("done") == "event: done\ndata: {}\n\n"

    frame = sse_event("meta", {"when": datetime(2026, 11, 30, 12, 30)})
    assert _payload(frame) == {"when": "2026-11-30 12:30:00"}


def test_sse_heartbeat_is_comment_line() -> None:
    assert sse_heartbeat() == ": ping\n\n"


def test_sse_from_mapping_uses_event_name_and_rejects_non_mapping_data() -> None:
    assert sse_from_mapping(
        {"event": "token", "data": {"text": "a"}}
    ) == sse_event("token", {"text": "a"})
    assert sse_from_mapping({"event": "", "data": "metin"}) == (
        "event: message\ndata: {}\n\n"
    )
    assert sse_from_mapping({"data": {"x": 1}}) == "event: message\ndata: {\"x\": 1}\n\n"


async def test_with_heartbeat_emits_ping_while_waiting_for_first_event() -> None:
    async def events() -> AsyncIterator[Mapping[str, Any]]:
        await asyncio.sleep(0.05)
        yield {"event": "token", "data": {"text": "Türev"}}

    frames = [frame async for frame in with_heartbeat(events(), interval=0.01)]

    assert frames[0] == ": ping\n\n"
    assert all(frame == ": ping\n\n" for frame in frames[:-1])
    assert frames[-1].startswith("event: token\n")
    assert _payload(frames[-1]) == {"text": "Türev"}


async def test_with_heartbeat_stops_and_closes_source_on_disconnect() -> None:
    closed = False

    async def events() -> AsyncIterator[Mapping[str, Any]]:
        nonlocal closed
        try:
            yield {"event": "token", "data": {"text": "ilk"}}
            await asyncio.sleep(5.0)  # istemci bu sırada kopar
            yield {"event": "token", "data": {"text": "ikinci"}}
        finally:
            closed = True

    request = _FakeRequest(disconnect_after=1)
    frames = [
        frame
        async for frame in with_heartbeat(events(), request=request, interval=0.01)
    ]

    assert frames == [sse_event("token", {"text": "ilk"})]
    assert request.calls == 2
    assert closed is True


async def test_with_heartbeat_closes_source_after_completion() -> None:
    closed = False

    async def events() -> AsyncIterator[Mapping[str, Any]]:
        nonlocal closed
        try:
            yield {"event": "done", "data": {"ok": True}}
        finally:
            closed = True

    frames = [frame async for frame in with_heartbeat(events(), interval=0.01)]

    assert frames == [sse_event("done", {"ok": True})]
    assert closed is True


async def test_event_stream_response_sets_sse_headers() -> None:
    async def events() -> AsyncIterator[Mapping[str, Any]]:
        yield {"event": "done", "data": {}}

    response = event_stream_response(events())

    assert response.media_type == "text/event-stream"
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert SSE_HEADERS == {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
