"""Çıkmış soru eşleştirici (exam-weighted study) uç noktası.

* ``POST /courses/{course_id}/exam-analyze`` — geçmiş sınav PDF'i **veya**
  yapıştırılmış soru metni alır; soruları ders PDF'lerine eşleştirir.

Akış %100 offline'dır: PDF metni ``pdf_service.extract_pdf`` ile çıkarılır,
sorular regex ile ayrılır ve mevcut ``HybridRetriever`` (``bge-m3`` + BM25) ile
sayfalara eşleştirilir. **Hiçbir LLM çağrısı yapılmaz**, bu yüzden yanıt
saniyeler içinde döner ve veri cihazdan çıkmaz.

İstek ``multipart/form-data`` olarak gönderilir (tek kod yolu):

* ``file``          — opsiyonel sınav PDF'i
* ``questions_text``— opsiyonel soru metni (PDF yoksa zorunlu)
* ``document_ids``  — opsiyonel, virgülle ayrılmış belge kimlikleri
* ``max_questions`` — 1–40 arası (varsayılan 40)
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import Settings, get_settings
from ..core.errors import NotFoundError, ValidationAppError
from ..core.uploads import read_upload_limited
from ..db.models import Course
from ..db.session import get_session
from ..deps import get_exam_service
from ..schemas.exam import ExamAnalysisRead
from ..services import pdf_service
from ..services.exam_service import MAX_QUESTIONS, ExamService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["exam"])


async def _get_course(session: AsyncSession, course_id: str) -> Course:
    course = await session.get(Course, course_id)
    if course is None:
        raise NotFoundError("Ders bulunamadı.", details={"course_id": course_id})
    return course


def _parse_document_ids(raw: str) -> list[str] | None:
    """``"d1, d2"`` biçimindeki filtreyi listeye çevirir (boşsa ``None``)."""
    items = [item.strip() for item in str(raw or "").split(",")]
    cleaned = [item for item in items if item]
    return cleaned or None


def _extract_pdf_sync(data: bytes, data_dir: Path, settings: Settings) -> pdf_service.PdfExtraction:
    """Geçici dosyaya yazar, metni çıkarır ve dosyayı her koşulda siler.

    Senkron tutulur: ``asyncio.to_thread`` içinde çalıştığı için bloklayan disk
    işlemleri olay döngüsünü durdurmaz (ruff ``ASYNC240`` kuralı).
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=str(data_dir), prefix="exam-", suffix=".pdf", delete=False
    ) as handle:
        handle.write(data)
        path = Path(handle.name)
    try:
        return pdf_service.extract_pdf(path, settings)
    finally:
        path.unlink(missing_ok=True)


async def _extract_exam_text(
    upload: UploadFile, *, max_mb: int, data_dir: Path
) -> tuple[str, list[str]]:
    """Yüklenen sınav PDF'inden metni çıkarır (geçici dosya hemen silinir)."""
    limit_bytes = max_mb * 1024 * 1024
    data = await read_upload_limited(upload, limit_bytes=limit_bytes, limit_mb=max_mb)
    if not data:
        raise ValidationAppError("Yüklenen sınav PDF'i boş.")

    # CPU yoğun (PyMuPDF + OCR): olay döngüsünü bloklamadan çalıştırılır.
    extraction = await asyncio.to_thread(_extract_pdf_sync, data, data_dir, get_settings())

    text = "\n\n".join(page.text for page in extraction.pages if page.text.strip())
    if not text.strip():
        raise ValidationAppError(
            "Sınav PDF'inden metin çıkarılamadı. Taranmış bir belgeyse OCR kurulumunu "
            "kontrol edin veya soruları metin olarak yapıştırın."
        )
    return text, list(extraction.warnings)


@router.post(
    "/courses/{course_id}/exam-analyze",
    response_model=ExamAnalysisRead,
    summary="Çıkmış sınav sorularını ders materyaline eşleştir",
)
async def analyze_exam(
    course_id: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    service: Annotated[ExamService, Depends(get_exam_service)],
    file: Annotated[UploadFile | None, File(description="Opsiyonel sınav PDF'i")] = None,
    questions_text: Annotated[str, Form(description="Yapıştırılan soru metni")] = "",
    document_ids: Annotated[str, Form(description="Virgülle ayrılmış belge filtreleri")] = "",
    max_questions: Annotated[int, Form(ge=1, le=MAX_QUESTIONS)] = MAX_QUESTIONS,
) -> ExamAnalysisRead:
    """Sınavı sorulara ayırır; sıcak sayfaları ve kapsanmayan soruları döndürür."""
    course = await _get_course(session, course_id)
    settings = get_settings()

    text = str(questions_text or "").strip()
    file_name = ""
    source = "text"
    extraction_warnings: list[str] = []
    if file is not None and (file.filename or ""):
        source = "pdf"
        file_name = Path(file.filename or "sinav.pdf").name
        text, extraction_warnings = await _extract_exam_text(
            file, max_mb=settings.pdf_max_mb, data_dir=settings.data_dir
        )
    if not text:
        raise ValidationAppError(
            "Sınav PDF'i yükleyin veya soruları metin olarak yapıştırın."
        )

    analysis = await service.analyze(
        course_id=course.id,
        questions_text=text,
        source=source,
        file_name=file_name,
        document_ids=_parse_document_ids(document_ids),
        max_questions=max_questions,
    )
    if extraction_warnings:
        analysis.warnings.extend(extraction_warnings)
    logger.info(
        "Sınav analizi (ders=%s, %s): %d soru, %d sıcak sayfa, %d kapsanmayan",
        course.id,
        source,
        analysis.question_count,
        len(analysis.hotspots),
        len(analysis.uncovered_questions),
    )
    return analysis
