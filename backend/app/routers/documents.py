"""PDF belgesi uç noktaları.

* ``POST /courses/{course_id}/documents`` — bir veya birden çok PDF yükler
  (202 döner; indeksleme arka planda sürer)
* ``GET /courses/{course_id}/documents`` — dersin belgeleri
* ``GET /documents/{id}`` — belge ayrıntısı/durumu
* ``GET /documents/{id}/pages/{page}/preview`` — sayfanın PNG önizlemesi
  (opsiyonel ``q`` ile kaynak atfı vurgulanır)
* ``GET /documents/{id}/status`` — indeksleme ilerlemesi (**SSE**)
* ``DELETE /documents/{id}`` — belgeyi, vektörlerini ve PDF dosyasını siler

Yükleme yanıtı beklemeden döner; istemci ``status`` akışıyla ilerlemeyi izler,
koparsa ``GET /documents/{id}`` ile kalıcı durumu yeniden okur.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import get_settings
from ..core.enums import DocumentStatus
from ..core.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
    ValidationAppError,
)
from ..core.sse import event_stream_response
from ..core.utils import safe_filename
from ..db.models import Course, Document
from ..db.session import get_session, get_session_factory
from ..deps import get_ingest_service, get_progress_hub
from ..schemas.document import DocumentDeleteResult, DocumentProgress, DocumentRead
from ..services import pdf_service
from ..services.ingest_service import IngestService
from ..services.progress_hub import ProgressHub

logger = logging.getLogger(__name__)

router = APIRouter(tags=["documents"])

_READ_CHUNK_BYTES = 1024 * 1024
_TERMINAL_STATUSES = frozenset({DocumentStatus.READY.value, DocumentStatus.FAILED.value})
#: Önizleme yanıtı tarayıcı/istemci önbelleğinde kısa süre tutulur (diskten okuma).
_PREVIEW_CACHE_CONTROL = "private, max-age=3600"
_STAGE_STATUS: dict[str, DocumentStatus] = {
    "stored": DocumentStatus.PENDING,
    "extracted": DocumentStatus.INDEXING,
    "chunked": DocumentStatus.INDEXING,
    "embedding": DocumentStatus.INDEXING,
    "done": DocumentStatus.READY,
    "error": DocumentStatus.FAILED,
}


async def _read_upload_limited(
    upload: UploadFile, *, limit_bytes: int, limit_mb: int
) -> bytes:
    """PDF'i 1 MB'lık parçalarla okur; boyut sınırı aşıldığı anda 413 fırlatır.

    Tüm gövdeyi RAM'e almadan sınırı kontrol ettiği için 50 MB'lık bir dosyanın
    bile yalnızca sınırı aşan kısmı okunur, geri kalanı hiç indirilmez.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > limit_bytes:
            raise PayloadTooLargeError(
                f"PDF boyutu {limit_mb} MB sınırını aşıyor.",
                details={"limit_bytes": limit_bytes, "read_bytes": total},
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _event_from_document(document: Document) -> dict[str, Any]:
    """Kalıcı kayıttan tek seferlik durum olayı üretir (geçmiş yoksa)."""
    current = DocumentStatus(document.status)
    if current is DocumentStatus.READY:
        message = "İndeksleme tamamlandı."
    elif current is DocumentStatus.FAILED:
        message = document.error_message or "İndeksleme başarısız."
    else:
        message = "İndeksleme sürüyor."
    return {
        "event": "progress",
        "data": DocumentProgress(
            document_id=document.id,
            status=current,
            stage=current.value,
            message=message,
            progress=1.0 if current is DocumentStatus.READY else 0.0,
        ).model_dump(mode="json"),
    }


def _event_from_progress(document_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Servis ilerleme olayını SSE sözleşmesine çevirir."""
    stage = str(payload.get("stage", "indexing"))
    progress = min(1.0, max(0.0, float(payload.get("progress", 0.0) or 0.0)))
    data = DocumentProgress(
        document_id=document_id,
        status=_STAGE_STATUS.get(stage, DocumentStatus.INDEXING),
        stage=stage,
        message=str(payload.get("message", "")),
        progress=progress,
    )
    return {"event": "progress", "data": data.model_dump(mode="json")}


async def _get_document(session: AsyncSession, document_id: str) -> Document:
    document = await session.get(Document, document_id)
    if document is None:
        raise NotFoundError("Belge bulunamadı.", details={"document_id": document_id})
    return document


def _resolve_document_path(document: Document) -> Path:
    """Belgenin diskteki PDF yolunu çözer (kayıt boşsa kurallı yola düşer)."""
    stored = (document.stored_path or "").strip()
    if stored:
        return Path(stored)
    # Eski kayıtlarda `stored_path` boş olabilir: yükleme kuralı bellidir.
    return get_settings().upload_dir / document.course_id / f"{document.id}.pdf"


async def run_ingest(
    document_id: str,
    course_id: str,
    file_name: str,
    data: bytes,
    hub: ProgressHub,
) -> None:
    """Arka plan görevi: PDF'i indeksler, ilerlemeyi SSE kanalına yayınlar."""
    ingest = get_ingest_service()
    try:
        async with get_session_factory()() as session:
            await ingest.ingest(
                session,
                course_id=course_id,
                file_name=file_name,
                data=data,
                document_id=document_id,
                on_progress=lambda event: hub.publish(document_id, event),
            )
    except AppError as exc:
        logger.warning("İndeksleme başarısız (belge=%s): %s", document_id, exc.message)
        await hub.publish(
            document_id,
            {"stage": "error", "message": exc.message, "progress": 0.0},
        )
    except Exception:  # pragma: no cover - beklenmeyen çökme
        logger.exception("İndeksleme görevi çöktü (belge=%s)", document_id)
        await hub.publish(
            document_id,
            {
                "stage": "error",
                "message": "İndeksleme sırasında beklenmeyen bir hata oluştu.",
                "progress": 0.0,
            },
        )


@router.post(
    "/courses/{course_id}/documents",
    response_model=list[DocumentRead],
    status_code=status.HTTP_202_ACCEPTED,
    summary="PDF yükle (indeksleme arka planda)",
)
async def upload_documents(
    course_id: str,
    files: Annotated[list[UploadFile], File(description="Bir veya birden çok PDF")],
    background_tasks: BackgroundTasks,
    session: Annotated[AsyncSession, Depends(get_session)],
    ingest: Annotated[IngestService, Depends(get_ingest_service)],
    hub: Annotated[ProgressHub, Depends(get_progress_hub)],
) -> list[DocumentRead]:
    """PDF'leri doğrular, SHA-256 mükerrer denetimi yapar ve indekslemeyi başlatır."""
    course = await session.get(Course, course_id)
    if course is None:
        raise NotFoundError("Ders bulunamadı.", details={"course_id": course_id})
    if not files:
        raise ValidationAppError("En az bir PDF yüklenmeli.")
    if len(files) > 20:
        raise ValidationAppError("Tek istekte en fazla 20 PDF yüklenebilir.")

    # 1) Tüm dosyaları doğrula; hiçbiri yazılmadan önce hata verirsek kısmi yükleme olmaz.
    settings = get_settings()
    limit_bytes = settings.pdf_max_mb * 1024 * 1024
    prepared: list[tuple[str, str, bytes]] = []
    seen_hashes: set[str] = set()
    for upload in files:
        file_name = safe_filename(upload.filename or "belge.pdf")
        data = await _read_upload_limited(
            upload, limit_bytes=limit_bytes, limit_mb=settings.pdf_max_mb
        )
        ingest.validate_upload(file_name, data)
        # Hash hesaplama CPU işidir; olay döngüsünü bloklamamak için thread'e taşınır.
        digest = (await asyncio.to_thread(hashlib.sha256, data)).hexdigest()
        if digest in seen_hashes:
            raise ConflictError(
                f"'{file_name}' aynı istekte birden fazla kez gönderildi.",
                details={"file_name": file_name},
            )
        seen_hashes.add(digest)
        prepared.append((file_name, digest, data))

    # 2) Veritabanında (ders içi/dersler arası) mükerrer var mı?
    for file_name, digest, _ in prepared:
        await ingest.reject_duplicate(session, course_id, digest, file_name)

    # 3) Kayıtları aç ve indekslemeyi arka plana bırak.
    upload_dir = settings.upload_dir / course_id
    accepted: list[DocumentRead] = []
    for file_name, digest, data in prepared:
        document = Document(
            course_id=course_id,
            file_name=file_name,
            file_hash=digest,
            status=DocumentStatus.PENDING.value,
        )
        session.add(document)
        await session.commit()
        await session.refresh(document)
        # İndeksleme başlamadan önce yol belli olsun; silme ucu dosyayı bulabilsin.
        stored_path = upload_dir / f"{document.id}.pdf"
        document.stored_path = str(stored_path)
        await session.commit()
        # Baytlar yanıt dönmeden diske yazılır: arka plan görevi bu dosyayı
        # yeniden yazmaz ve silme ucu her zaman PDF'i bulur.
        await ingest.store_upload(stored_path, data)
        accepted.append(DocumentRead.model_validate(document))
        background_tasks.add_task(run_ingest, document.id, course_id, file_name, data, hub)

    logger.info("%d PDF kuyruğa alındı (ders=%s)", len(accepted), course_id)
    return accepted


@router.get(
    "/courses/{course_id}/documents",
    response_model=list[DocumentRead],
    summary="Dersin belgeleri",
)
async def list_documents(
    course_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[DocumentRead]:
    course = await session.get(Course, course_id)
    if course is None:
        raise NotFoundError("Ders bulunamadı.", details={"course_id": course_id})
    documents = (
        (
            await session.execute(
                select(Document)
                .where(Document.course_id == course_id)
                .order_by(Document.created_at.desc(), Document.file_name)
            )
        )
        .scalars()
        .all()
    )
    return [DocumentRead.model_validate(document) for document in documents]


@router.get("/documents/{document_id}", response_model=DocumentRead, summary="Belge ayrıntısı")
async def get_document(
    document_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DocumentRead:
    document = await _get_document(session, document_id)
    return DocumentRead.model_validate(document)


@router.get(
    "/documents/{document_id}/pages/{page_number}/preview",
    response_class=Response,
    responses={
        200: {"content": {"image/png": {}}, "description": "Sayfanın PNG görüntüsü"},
        404: {"description": "Belge veya diskteki PDF dosyası bulunamadı"},
        422: {"description": "Sayfa numarası/dpi aralık dışında"},
    },
    summary="Sayfa kanıtı önizlemesi (PNG, opsiyonel vurgu)",
)
async def document_page_preview(
    document_id: str,
    page_number: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    q: Annotated[
        str | None,
        Query(
            max_length=200,
            description="Sayfada vurgulanacak alıntı (ilk anlamlı 4–8 kelimesi işaretlenir)",
        ),
    ] = None,
    dpi: Annotated[int, Query(ge=72, le=200, description="Görüntü çözünürlüğü")] = 130,
) -> Response:
    """Belgenin tek sayfasını PNG olarak döndürür; ``q`` verilirse alıntı vurgulanır.

    Sohbetteki kaynak atfı tıklandığında istemci bu ucu çağırır: kullanıcı
    yanıtın hangi sayfadan geldiğini **görerek** doğrular. Görüntü üretimi CPU
    yoğun olduğu için olay döngüsü bloklanmaz (``asyncio.to_thread``).
    """
    document = await _get_document(session, document_id)
    path = _resolve_document_path(document)
    if not path.is_file():
        raise NotFoundError(
            "Belgenin PDF dosyası diskte bulunamadı; yeniden yüklemeniz gerekebilir.",
            details={"document_id": document_id},
        )

    highlight = (q or "").strip() or None
    png = await asyncio.to_thread(
        pdf_service.render_page_preview,
        path,
        page_number,
        dpi=dpi,
        highlight_text=highlight,
    )
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "Cache-Control": _PREVIEW_CACHE_CONTROL,
            # Vurgu metni önbellek anahtarına girsin: aynı sayfa farklı alıntılarla istenir.
            "X-Preview-Highlight": hashlib.sha256(
                (highlight or "").encode("utf-8")
            ).hexdigest()[:16],
        },
    )


@router.get("/documents/{document_id}/status", summary="İndeksleme ilerlemesi (SSE)")
async def document_status(
    document_id: str,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    hub: Annotated[ProgressHub, Depends(get_progress_hub)],
) -> StreamingResponse:
    """Belge hazır/hata ise tek olayla biter; değilse ilerleme akışını açar."""
    document = await _get_document(session, document_id)
    snapshot_event = _event_from_document(document)
    snapshot_status = snapshot_event["data"]["status"]

    async def events() -> AsyncIterator[dict[str, Any]]:
        async with hub.subscribe(document_id) as queue:
            if queue.empty():
                # Sunucu yeni açıldı ya da olay üretilmedi: kalıcı durumu bildir.
                yield snapshot_event
                if snapshot_status in _TERMINAL_STATUSES:
                    return
            while True:
                payload = await queue.get()
                event = _event_from_progress(document_id, payload)
                yield event
                if event["data"]["status"] in _TERMINAL_STATUSES:
                    return

    return event_stream_response(events(), request=request)


@router.delete(
    "/documents/{document_id}",
    response_model=DocumentDeleteResult,
    summary="Belgeyi ve indeksini sil",
)
async def delete_document(
    document_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    ingest: Annotated[IngestService, Depends(get_ingest_service)],
    hub: Annotated[ProgressHub, Depends(get_progress_hub)],
) -> DocumentDeleteResult:
    """ChromaDB parçalarını, diskteki PDF'i, SQLite kaydını ve BM25 önbelleğini siler."""
    result = await ingest.delete_document(session, document_id)
    await hub.clear(document_id)
    return DocumentDeleteResult(**result)
