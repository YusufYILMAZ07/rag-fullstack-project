"""Adım 1 performans/offline iyileştirmelerinin doğrulama testleri.

* Yeni varsayılanlar (keep-alive, OCR DPI/sayfa, PDF boyutu, CORS regex)
* ``ProgressHub`` davranışı (geçmiş tekrarı, canlı fan-out, temizlik)
* ``HybridRetriever.invalidate_course`` → yalnızca ilgili dersin BM25 önbelleği
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.services.progress_hub import ProgressHub


def test_performance_defaults(settings) -> None:
    assert settings.llm_keep_alive == "2m"
    assert settings.embed_keep_alive == "30s"
    assert settings.ocr_dpi == 150
    assert settings.ocr_max_pages == 40
    assert settings.pdf_max_mb == 50


def test_cors_regex_allows_local_ports(settings) -> None:
    pattern = re.compile(settings.cors_origin_regex)
    assert pattern.fullmatch("http://localhost:5173")
    assert pattern.fullmatch("http://127.0.0.1:8080")
    assert pattern.fullmatch("https://localhost")
    assert not pattern.fullmatch("https://example.com")


def test_cors_headers_for_localhost_port(settings) -> None:
    from app.main import create_app

    with TestClient(create_app()) as client:
        response = client.get(
            "/health/live", headers={"Origin": "http://localhost:51234"}
        )

    assert response.headers.get("access-control-allow-origin") == "http://localhost:51234"


async def test_progress_hub_replays_history_and_clears() -> None:
    hub = ProgressHub()
    await hub.publish("doc-1", {"stage": "stored", "message": "kaydedildi", "progress": 0.05})

    async with hub.subscribe("doc-1") as queue:
        replayed = queue.get_nowait()

    assert replayed["stage"] == "stored"
    assert replayed["document_id"] == "doc-1"

    await hub.clear("doc-1")
    assert await hub.snapshot("doc-1") == []
    assert hub.active_documents == 0


async def test_progress_hub_fans_out_live_events() -> None:
    hub = ProgressHub()
    async with hub.subscribe("doc-2") as queue:
        await hub.publish("doc-2", {"stage": "done", "message": "bitti", "progress": 1.0})
        event = await asyncio.wait_for(queue.get(), timeout=1.0)

    assert event["stage"] == "done"
    assert hub.active_documents == 1


async def test_retriever_invalidates_only_given_course(settings) -> None:
    from app.rag.retriever import HybridRetriever

    class _Bm25:
        def __init__(self) -> None:
            self.invalidated: list[str] = []

        async def invalidate(self, course_id: str) -> None:
            self.invalidated.append(course_id)

    bm25 = _Bm25()
    retriever = HybridRetriever(
        settings, SimpleNamespace(), SimpleNamespace(), bm25  # type: ignore[arg-type]
    )

    await retriever.invalidate_course("course-a")

    assert bm25.invalidated == ["course-a"]
