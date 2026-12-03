"""PDF yükleme + indeksleme hattı.

Adımlar
-------
1. Dosya doğrulama (boyut, PDF imzası) ve **SHA-256** hesaplama
2. Aynı PDF'in tekrar indekslenmesini engelleme (409 Conflict)
3. Diske yazma → PyMuPDF ile sayfa/tablo/OCR çıkarımı (CPU işi thread'de)
4. Üstbilgi temizliği + sayfa bazlı parçalama (900/180)
5. ``bge-m3`` ile toplu embedding → ChromaDB ``upsert``
6. BM25 indeksini geçersiz kılma/yeniden kurma
7. Belge durumunu ``ready`` yapma; hata olursa Chroma temizliği + ``failed``
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import Settings
from ..core.enums import DocumentStatus
from ..core.errors import (
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    ValidationAppError,
)
from ..core.utils import safe_filename, utcnow
from ..db.models import Course, Document
from ..rag.bm25 import Bm25Store
from ..rag.chunking import Chunk, ChunkingStats, build_chunks
from ..rag.embeddings import OllamaEmbedder
from ..rag.vector_store import VectorStore
from ..schemas.document import IndexReport
from . import pdf_service

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(slots=True)
class _Prepared:
    page_count: int
    char_count: int
    ocr_pages: int
    table_count: int
    removed_repeated_lines: int
    chunks: list[Chunk] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class IngestService:
    """PDF → ChromaDB + BM25 hattının tek sorumlusu."""

    def __init__(
        self,
        settings: Settings,
        vector_store: VectorStore,
        bm25_store: Bm25Store,
        embedder: OllamaEmbedder,
    ) -> None:
        self._settings = settings
        self._vector_store = vector_store
        self._bm25_store = bm25_store
        self._embedder = embedder

    # ------------------------------------------------------------------ public
    async def ingest(
        self,
        session: AsyncSession,
        *,
        course_id: str,
        file_name: str,
        data: bytes,
        document_id: str | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> IndexReport:
        """PDF'i indeksler ve rapor döndürür.

        ``document_id`` verilirse router'ın önceden oluşturduğu ``pending`` kayıt
        yeniden kullanılır; böylece istemci yükleme yanıtında belge kimliğini alıp
        SSE ile ilerlemeyi izleyebilir. Verilmezse kayıt burada açılır.
        """
        started = time.perf_counter()
        settings = self._settings

        course = await session.get(Course, course_id)
        if course is None:
            raise NotFoundError("Ders bulunamadı.")

        display_name = safe_filename(file_name)
        self.validate_upload(display_name, data)

        file_hash = await asyncio.to_thread(self._sha256, data)

        if document_id is None:
            await self.reject_duplicate(session, course_id, file_hash, display_name)
            document = Document(
                course_id=course_id,
                file_name=display_name,
                file_hash=file_hash,
                status=DocumentStatus.INDEXING.value,
            )
            session.add(document)
            await session.commit()
            await session.refresh(document)
            document_id = document.id
        else:
            document = await session.get(Document, document_id)
            if document is None or document.course_id != course_id:
                raise NotFoundError("Belge bulunamadı.")
            # Router kaydı pending olarak açtı ve mükerrer denetimini yaptı.
            document.file_name = display_name
            document.file_hash = file_hash
            document.status = DocumentStatus.INDEXING.value
            document.error_message = None

        stored_path = settings.upload_dir / course_id / f"{document_id}.pdf"
        document.stored_path = str(stored_path)
        await session.commit()

        await self._progress(
            on_progress,
            stage="stored",
            message="PDF kaydedildi, metin çıkarımı başlıyor",
            document_id=document_id,
            progress=0.05,
        )

        try:
            await asyncio.to_thread(self._write_file, stored_path, data)
            prepared = await self._prepare(
                stored_path=stored_path,
                course_id=course_id,
                document_id=document_id,
                file_name=display_name,
                file_hash=file_hash,
                on_progress=on_progress,
            )
            embeddings = await self._embed_chunks(
                prepared.chunks, on_progress=on_progress, document_id=document_id
            )
            await self._vector_store.upsert(prepared.chunks, embeddings)
            await self._refresh_lexical_index(course_id)

            document.page_count = prepared.page_count
            document.char_count = prepared.char_count
            document.chunk_count = len(prepared.chunks)
            document.ocr_page_count = prepared.ocr_pages
            document.table_count = prepared.table_count
            document.warnings = prepared.warnings
            document.status = DocumentStatus.READY.value
            document.error_message = None
            document.indexed_at = utcnow()
            await session.commit()

            duration_ms = int((time.perf_counter() - started) * 1000)
            await self._progress(
                on_progress,
                stage="done",
                message=f"{len(prepared.chunks)} parça indekslendi",
                document_id=document_id,
                progress=1.0,
            )
            return IndexReport(
                document_id=document_id,
                course_id=course_id,
                file_name=display_name,
                file_hash=file_hash,
                page_count=prepared.page_count,
                char_count=prepared.char_count,
                chunk_count=len(prepared.chunks),
                ocr_page_count=prepared.ocr_pages,
                table_count=prepared.table_count,
                removed_repeated_lines=prepared.removed_repeated_lines,
                duration_ms=duration_ms,
                warnings=prepared.warnings,
            )
        except Exception as exc:
            await self._cleanup_failure(session, document_id, course_id, stored_path, exc)
            raise

    async def delete_document(self, session: AsyncSession, document_id: str) -> dict[str, Any]:
        """Belgeyi, vektörlerini ve dosyasını siler (tekil PDF silme ucu için)."""
        document = await session.get(Document, document_id)
        if document is None:
            raise NotFoundError("Belge bulunamadı.")

        course_id = document.course_id
        stored_path = Path(document.stored_path) if document.stored_path else None
        removed_chunks = await self._vector_store.delete_document(document_id)
        await self._bm25_store.invalidate(course_id)

        if stored_path is not None:
            await asyncio.to_thread(self._unlink_quietly, stored_path)

        await session.delete(document)
        await session.commit()
        logger.info("Belge silindi: %s (%d parça)", document_id, removed_chunks)
        return {
            "document_id": document_id,
            "course_id": course_id,
            "removed_chunks": removed_chunks,
        }

    async def purge_course(self, course_id: str) -> int:
        """Dersin tüm vektörlerini temizler (ders silme ucu için)."""
        removed = await self._vector_store.delete_course(course_id)
        await self._bm25_store.invalidate(course_id)
        return removed

    async def store_upload(self, stored_path: Path, data: bytes) -> None:
        """Ham baytları diske yazar (router yükleme yanıtından önce çağırır).

        Dosya istek işlenirken yazıldığı için yükleme yanıtı döndüğü anda PDF
        diskte hazırdır: silme ucu dosyayı bulur, süreç yeniden başlasa bile
        içerik kaybolmaz ve arka plan görevi bellekteki baytlara bağımlı kalmaz.
        """
        await asyncio.to_thread(self._write_file, stored_path, data)

    @staticmethod
    async def mark_stale_documents(session: AsyncSession) -> int:
        """Süreç çöktüğünde yarıda kalan belgeleri ``failed`` durumuna çeker.

        ``pending``/``indexing`` durumundaki kayıtlar için arka plan görevi artık
        yoktur; arayüzde sonsuza kadar "indeksleniyor" görünmemeleri ve aynı
        PDF'in yeniden yüklenebilmesi için açılışta işaretlenirler.
        """
        stale = (
            (
                await session.execute(
                    select(Document).where(
                        Document.status.in_(
                            [DocumentStatus.PENDING.value, DocumentStatus.INDEXING.value]
                        )
                    )
                )
            )
            .scalars()
            .all()
        )
        if not stale:
            return 0
        for document in stale:
            document.status = DocumentStatus.FAILED.value
            document.error_message = (
                "İndeksleme yarıda kaldı (sunucu yeniden başladı). PDF'i tekrar yükleyin."
            )
        await session.commit()
        logger.warning("Yarıda kalan %d belge 'failed' olarak işaretlendi", len(stale))
        return len(stale)

    # ----------------------------------------------------------------- internal
    async def _prepare(
        self,
        *,
        stored_path: Path,
        course_id: str,
        document_id: str,
        file_name: str,
        file_hash: str,
        on_progress: ProgressCallback | None,
    ) -> _Prepared:
        settings = self._settings
        loop = asyncio.get_running_loop()

        def _page_done(done: int, total: int) -> None:
            """Thread'den çağrılır: ilerleme olayı olay döngüsüne güvenle aktarılır."""
            if on_progress is None:
                return
            payload = {
                "stage": "extracting",
                "message": f"{done}/{total} sayfa okundu",
                "document_id": document_id,
                "progress": 0.05 + 0.2 * (done / max(total, 1)),
            }
            loop.call_soon_threadsafe(
                lambda: asyncio.ensure_future(self._progress(on_progress, **payload))
            )

        extraction = await asyncio.to_thread(
            pdf_service.extract_pdf, stored_path, settings, on_page=_page_done
        )
        removed_lines = await asyncio.to_thread(
            pdf_service.clean_repeated_lines, extraction, settings
        )

        warnings = list(extraction.warnings)
        if removed_lines:
            warnings.append(f"{removed_lines} tekrar eden üstbilgi/altbilgi satırı temizlendi.")

        # ``char_count`` temizlikten SONRA yeniden hesaplanır: üstbilgi temizliği
        # sayfaları boşaltmış olabilir ve eski değer yanıltıcı olurdu.
        char_count = extraction.char_count
        if char_count == 0:
            if removed_lines:
                raise ValidationAppError(
                    "PDF metni yalnızca tekrar eden üstbilgi/altbilgi satırlarından "
                    "oluşuyordu; indekslenecek içerik kalmadı."
                )
            raise ValidationAppError(
                "PDF'ten metin çıkarılamadı. Belge taranmışsa OCR kurulumunu doğrulayın."
            )

        await self._progress(
            on_progress,
            stage="extracted",
            message=f"{extraction.page_count} sayfa okundu ({extraction.ocr_pages} OCR)",
            document_id=document_id,
            progress=0.25,
        )

        stats = ChunkingStats()

        def _chunk() -> list[Chunk]:
            return build_chunks(
                course_id=course_id,
                doc_id=document_id,
                file_name=file_name,
                file_hash=file_hash,
                pages=extraction.text_pages(),
                settings=settings,
                stats=stats,
            )

        chunks = await asyncio.to_thread(_chunk)
        if not chunks:
            raise ValidationAppError(
                "PDF içeriği parçalanamadı; sayfalar çok kısa veya boş olabilir."
            )

        await self._progress(
            on_progress,
            stage="chunked",
            message=f"{len(chunks)} parça oluşturuldu",
            document_id=document_id,
            progress=0.35,
        )
        return _Prepared(
            page_count=extraction.page_count,
            char_count=char_count,
            ocr_pages=extraction.ocr_pages,
            table_count=extraction.table_count,
            removed_repeated_lines=removed_lines,
            chunks=chunks,
            warnings=warnings,
        )

    async def _embed_chunks(
        self,
        chunks: Sequence[Chunk],
        *,
        on_progress: ProgressCallback | None,
        document_id: str,
    ) -> list[list[float]]:
        batch_size = max(1, self._settings.embedding_batch_size)
        vectors: list[list[float]] = []
        total = len(chunks)
        for start in range(0, total, batch_size):
            batch = chunks[start : start + batch_size]
            vectors.extend(await self._embed_batch([chunk.text for chunk in batch]))
            done = min(start + batch_size, total)
            await self._progress(
                on_progress,
                stage="embedding",
                message=f"{done}/{total} parça vektörleştirildi",
                document_id=document_id,
                progress=0.35 + 0.55 * (done / total),
            )
        return vectors

    async def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Bir partiyi vektörleştirir; bellek/bağlam hatasında partiyi ikiye böler.

        ``bge-m3`` çok uzun partilerde (veya bellek baskısı altında) topluca hata
        döndürebilir. Tek bir başarısız parti tüm belgeyi ``failed`` yapmak yerine
        yarıya bölünerek yeniden denenir; hata gerçekten kalıcıysa yine yükselir.
        """
        try:
            return await self._embedder.embed_documents(texts)
        except Exception:
            if len(texts) <= 1:
                raise
            middle = len(texts) // 2
            logger.warning(
                "Embedding partisi başarısız (%d parça); iki alt partiye bölünüyor",
                len(texts),
                exc_info=True,
            )
            return await self._embed_batch(texts[:middle]) + await self._embed_batch(
                texts[middle:]
            )

    async def _refresh_lexical_index(self, course_id: str) -> None:
        await self._bm25_store.invalidate(course_id)
        try:
            await self._bm25_store.rebuild(course_id)
        except Exception as exc:  # pragma: no cover - BM25 ikincil güçlendirme
            logger.warning("BM25 indeksi kurulamadı (getirim vektörle sürer): %s", exc)

    async def _cleanup_failure(
        self,
        session: AsyncSession,
        document_id: str,
        course_id: str,
        stored_path: Path,
        error: Exception,
    ) -> None:
        logger.exception("İndeksleme başarısız (belge=%s)", document_id)
        await session.rollback()
        try:
            await self._vector_store.delete_document(document_id)
            await self._bm25_store.invalidate(course_id)
        except Exception:  # pragma: no cover - temizlik hatası asıl hatayı gizlemesin
            logger.warning("Kısmi indeks temizliği başarısız", exc_info=True)
        await asyncio.to_thread(self._unlink_quietly, stored_path)

        try:
            document = await session.get(Document, document_id)
            if document is not None:
                document.status = DocumentStatus.FAILED.value
                document.error_message = str(error)[:1000]
                await session.commit()
        except Exception:  # pragma: no cover
            logger.warning("Belge durumu güncellenemedi", exc_info=True)

    async def reject_duplicate(
        self, session: AsyncSession, course_id: str, file_hash: str, file_name: str
    ) -> None:
        """Aynı hash'e sahip *kullanılabilir* bir PDF varsa 409 verir.

        ``failed`` durumundaki kayıtlar engel sayılmaz: indekslenmemiş (dolayısıyla
        içeriği erişilemeyen) bir PDF öğrenciyi kilitlememelidir. Aynı derste
        kalmış başarısız satırın ``course_id + file_hash`` tekil kısıtını serbest
        bırakması ve varsa yarım kalan dosyasının temizlenmesi için yeni yükleme
        başlamadan önce bu kayıt silinir.

        Router yükleme öncesi çağırır; ``ingest`` de doğrudan kullanımda çağırır.
        """
        rows = (
            (await session.execute(select(Document).where(Document.file_hash == file_hash)))
            .scalars()
            .all()
        )
        stale_failures: list[Document] = []
        for existing in rows:
            if self._is_failed(existing):
                # Başarısız belge indeks içermez; yalnızca aynı dersteki satır silinir.
                if existing.course_id == course_id:
                    stale_failures.append(existing)
                continue
            if existing.course_id == course_id:
                raise ConflictError(
                    f"'{file_name}' bu derste zaten yüklü; aynı PDF tekrar indekslenmez.",
                    details={"document_id": existing.id, "status": existing.status},
                )
            raise ConflictError(
                "Bu PDF başka bir derste zaten indekslenmiş.",
                details={
                    "document_id": existing.id,
                    "course_id": existing.course_id,
                    "file_name": existing.file_name,
                },
            )

        for existing in stale_failures:
            await self._discard_failed(session, existing)

    @staticmethod
    def _is_failed(document: Document) -> bool:
        return document.status == DocumentStatus.FAILED.value

    async def _discard_failed(self, session: AsyncSession, document: Document) -> None:
        """Başarısız eski belgeyi (satır + kalan dosya + kısmi indeks) temizler."""
        document_id = document.id
        course_id = document.course_id
        stored_path = Path(document.stored_path) if document.stored_path else None

        await session.delete(document)
        await session.commit()

        if stored_path is not None:
            await asyncio.to_thread(self._unlink_quietly, stored_path)

        try:
            await self._vector_store.delete_document(document_id)
            await self._bm25_store.invalidate(course_id)
        except Exception:  # pragma: no cover - kısmi indeks zaten yok sayılabilir
            logger.warning(
                "Başarısız belgenin kısmi indeksi temizlenemedi: %s", document_id, exc_info=True
            )
        logger.info("Başarısız belge kaydı temizlendi: %s (ders=%s)", document_id, course_id)

    def validate_upload(self, file_name: str, data: bytes) -> None:
        """Boyut, uzantı ve PDF imzası denetimi (router ve servis ortak kullanır)."""
        if not data:
            raise ValidationAppError("Boş dosya yüklenemez.")
        if not file_name.lower().endswith(".pdf"):
            raise ValidationAppError("Yalnızca .pdf uzantılı dosyalar kabul edilir.")
        limit = self._settings.pdf_max_mb * 1024 * 1024
        if len(data) > limit:
            raise PayloadTooLargeError(
                f"PDF boyutu {self._settings.pdf_max_mb} MB sınırını aşıyor.",
                details={"size_bytes": len(data), "limit_bytes": limit},
            )
        if not data.lstrip()[:5].startswith(b"%PDF"):
            raise ValidationAppError("Dosya geçerli bir PDF değil (imza bulunamadı).")

    @staticmethod
    def _sha256(data: bytes) -> str:
        digest = hashlib.sha256()
        digest.update(data)
        return digest.hexdigest()

    @staticmethod
    def _write_file(path: Path, data: bytes) -> None:
        """PDF'i diske yazar; router aynı içeriği yazdıysa tekrar yazmaz."""
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if path.exists() and path.stat().st_size == len(data):
                logger.debug("PDF zaten diskte; yeniden yazılmadı: %s", path)
                return
        except OSError:  # pragma: no cover - yarış durumu: yazmayı dene
            logger.debug("Dosya durumu okunamadı: %s", path, exc_info=True)
        path.write_bytes(data)

    @staticmethod
    def _unlink_quietly(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:  # pragma: no cover
            logger.debug("Dosya silinemedi: %s", path, exc_info=True)

    @staticmethod
    async def _progress(callback: ProgressCallback | None, **payload: Any) -> None:
        if callback is None:
            return
        try:
            await callback(payload)
        except Exception:  # pragma: no cover - istemci koptu
            logger.debug("İlerleme geri çağrısı başarısız", exc_info=True)
