"""PDF indeksleme dayanıklılığı: embedding partisi bölme ve yarıda kalan belgeler.

Amaç: bellek/bağlam hatasında tek bir partinin tüm belgeyi düşürmemesi, süreç
çöktüğünde ``pending``/``indexing`` kayıtların ``failed`` olarak işaretlenmesi ve
PDF baytlarının yükleme yanıtından **önce** diske yazılması.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.enums import DocumentStatus
from app.db.models import Course, Document
from app.db.session import dispose_db, get_session_factory, init_db
from app.services.ingest_service import IngestService


class FakeEmbedder:
    """Belirli bir boyutun üzerindeki partilerde hata veren sahte embedder."""

    def __init__(self, *, limit: int = 2, dim: int = 3) -> None:
        self.limit = limit
        self.dim = dim
        self.calls: list[int] = []

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(len(texts))
        if len(texts) > self.limit:
            raise RuntimeError("bağlam penceresi aşıldı")
        return [[float(len(text))] * self.dim for text in texts]


class FakeVectorStore:
    async def delete_course(self, course_id: str) -> int:  # pragma: no cover - kullanılmıyor
        return 0

    async def delete_document(self, document_id: str) -> int:  # pragma: no cover
        return 0


class FakeBm25Store:
    async def invalidate(self, course_id: str) -> None:  # pragma: no cover - kullanılmıyor
        return None


def _service(settings, embedder: FakeEmbedder) -> IngestService:
    return IngestService(settings, FakeVectorStore(), FakeBm25Store(), embedder)


def _chunks(count: int) -> list[SimpleNamespace]:
    return [SimpleNamespace(text=f"parça {index}") for index in range(count)]


async def test_embed_batch_splits_failed_batch_in_half(settings) -> None:
    embedder = FakeEmbedder(limit=2)
    service = _service(settings, embedder)

    vectors = await service._embed_batch([f"metin-{index}" for index in range(4)])

    assert len(vectors) == 4
    assert embedder.calls == [4, 2, 2]


async def test_embed_batch_reraises_when_single_text_fails(settings) -> None:
    embedder = FakeEmbedder(limit=0)
    service = _service(settings, embedder)

    with pytest.raises(RuntimeError):
        await service._embed_batch(["tek parça"])

    assert embedder.calls == [1]


async def test_embed_chunks_uses_batch_size_and_reports_progress(settings) -> None:
    settings.update_llm_settings(embedding_batch_size=2)
    embedder = FakeEmbedder(limit=2)
    service = _service(settings, embedder)
    events: list[dict] = []

    async def on_progress(payload: dict) -> None:
        events.append(payload)

    vectors = await service._embed_chunks(_chunks(5), on_progress=on_progress, document_id="doc-1")

    assert embedder.calls == [2, 2, 1]
    assert len(vectors) == 5
    assert [event["message"] for event in events] == [
        "2/5 parça vektörleştirildi",
        "4/5 parça vektörleştirildi",
        "5/5 parça vektörleştirildi",
    ]
    assert events[-1]["progress"] == pytest.approx(0.9)
    assert {event["stage"] for event in events} == {"embedding"}


async def test_embed_chunks_recovers_by_splitting(settings) -> None:
    settings.update_llm_settings(embedding_batch_size=4)
    embedder = FakeEmbedder(limit=2)
    service = _service(settings, embedder)

    vectors = await service._embed_chunks(_chunks(4), on_progress=None, document_id="doc-2")

    assert embedder.calls == [4, 2, 2]
    assert len(vectors) == 4


async def _fresh_database(settings) -> None:
    """Testler arasında paylaşılan SQLite dosyasını sıfırlar (izole sayımlar için)."""
    await dispose_db()
    settings.ensure_dirs()
    for suffix in ("", "-wal", "-shm"):
        settings.db_path.with_name(settings.db_path.name + suffix).unlink(missing_ok=True)
    await init_db()


def _document(course_id: str, status: str) -> Document:
    return Document(
        course_id=course_id,
        file_name=f"{status}.pdf",
        file_hash=status.ljust(64, "0"),
        status=status,
    )


async def test_mark_stale_documents_marks_interrupted_ingestions(settings) -> None:
    await _fresh_database(settings)
    try:
        async with get_session_factory()() as session:
            course = Course(name="Fizik")
            session.add(course)
            await session.flush()
            session.add_all(
                [
                    _document(course.id, DocumentStatus.PENDING.value),
                    _document(course.id, DocumentStatus.INDEXING.value),
                    _document(course.id, DocumentStatus.READY.value),
                    _document(course.id, DocumentStatus.FAILED.value),
                ]
            )
            await session.commit()

            changed = await IngestService.mark_stale_documents(session)

        assert changed == 2
        async with get_session_factory()() as session:
            rows = (await session.execute(select(Document))).scalars().all()
            by_status = {row.file_name: row for row in rows}
        stalled = (
            by_status[f"{DocumentStatus.PENDING.value}.pdf"],
            by_status[f"{DocumentStatus.INDEXING.value}.pdf"],
        )
        for document in stalled:
            assert document.status == DocumentStatus.FAILED.value
            assert "yarıda kaldı" in (document.error_message or "")
        assert by_status[f"{DocumentStatus.READY.value}.pdf"].status == DocumentStatus.READY.value
        assert by_status[f"{DocumentStatus.FAILED.value}.pdf"].error_message is None
    finally:
        await dispose_db()


def test_upload_writes_pdf_to_disk_before_indexing(api: SimpleNamespace) -> None:
    course_id = api.client.post("/api/courses", json={"name": "Kimya"}).json()["id"]
    data = b"%PDF-1.4\n%kalici-baytlar\n"

    response = api.client.post(
        f"/api/courses/{course_id}/documents",
        files=[("files", ("kalici.pdf", data, "application/pdf"))],
    )

    assert response.status_code == 202, response.text
    stored = list((api.settings.upload_dir / course_id).glob("*.pdf"))
    assert len(stored) == 1
    assert stored[0].read_bytes() == data

