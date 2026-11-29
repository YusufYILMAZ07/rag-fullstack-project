"""Belge indeksleme ilerlemesi için süreç içi yayın kanalı (SSE).

Uygulama tek süreç / tek kullanıcı için tasarlandığından olaylar bellekte tutulur:

* **Geçmiş tamponu** — akış bittikten sonra bağlanan istemci son durumu da alır.
* **Canlı fan-out** — indeksleme arka planda sürerken bağlı istemcilere anında iletilir.

Süreç yeniden başlarsa tampon temizlenir; istemci ``GET /api/documents/{id}`` ile
kalıcı durumu her zaman okuyabilir. Ek bağımlılık (Redis vb.) yoktur.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

logger = logging.getLogger(__name__)


class ProgressHub:
    """Belge kimliğine göre ilerleme olaylarını yayınlar ve abonelere dağıtır."""

    def __init__(self, history: int = 64) -> None:
        self._history = max(1, history)
        self._events: dict[str, deque[dict[str, Any]]] = {}
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._lock = asyncio.Lock()

    async def publish(self, document_id: str, event: dict[str, Any]) -> None:
        """Olayı geçmişe ekler ve bağlı tüm istemcilere iletir."""
        payload = dict(event)
        payload["document_id"] = document_id

        async with self._lock:
            buffer = self._events.setdefault(
                document_id, deque(maxlen=self._history)
            )
            buffer.append(payload)
            subscribers = tuple(self._subscribers.get(document_id, ()))

        for queue in subscribers:
            queue.put_nowait(payload)

    async def snapshot(self, document_id: str) -> list[dict[str, Any]]:
        """Bellekteki geçmiş olayların kopyasını döndürür."""
        async with self._lock:
            return list(self._events.get(document_id, ()))

    @asynccontextmanager
    async def subscribe(
        self, document_id: str
    ) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        """Abone olur; geçmiş olaylar kuyruğa önceden yazılır."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        async with self._lock:
            self._subscribers.setdefault(document_id, set()).add(queue)
            replay = list(self._events.get(document_id, ()))
        for event in replay:
            queue.put_nowait(event)
        try:
            yield queue
        finally:
            async with self._lock:
                subscribers = self._subscribers.get(document_id)
                if subscribers is not None:
                    subscribers.discard(queue)
                    if not subscribers:
                        self._subscribers.pop(document_id, None)

    async def clear(self, document_id: str) -> None:
        """Belge silindiğinde tamponu ve abonelikleri temizler."""
        async with self._lock:
            self._events.pop(document_id, None)
            self._subscribers.pop(document_id, None)

    @property
    def active_documents(self) -> int:
        """Bellekte ilerleme geçmişi tutulan belge sayısı (sağlık/teşhis için)."""
        return len(self._events)
