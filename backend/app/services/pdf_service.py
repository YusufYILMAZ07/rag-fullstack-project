"""PyMuPDF tabanlı, sayfa ve tablo farkındalıklı PDF metin çıkarımı.

Strateji
--------
1. Her sayfa için okuma sırasına göre metin alınır (``sort=True``).
2. Yapılandırılmış tablolar Markdown olarak eklenir (hücreler birbirine yapışmaz).
3. Sayfa metni çok kısaysa **veya** anlamsız karakterlerden oluşuyorsa (taranmış
   sayfa) yerel OCR (rapidocr) devreye girer.
4. Üstbilgi/altbilgi tekrarları belge genelinde temizlenir.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.config import Settings
from ..core.errors import ValidationAppError
from . import ocr_service, text_service

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class PageText:
    number: int
    text: str
    ocr_used: bool = False
    table_count: int = 0


@dataclass(slots=True)
class PdfExtraction:
    page_count: int
    pages: list[PageText] = field(default_factory=list)
    ocr_pages: int = 0
    table_count: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return sum(len(page.text) for page in self.pages)

    @property
    def empty_pages(self) -> list[int]:
        return [page.number for page in self.pages if not page.text.strip()]

    def text_pages(self) -> list[tuple[int, str]]:
        """Parçalamaya verilecek ``(sayfa_no, metin)`` listesi."""
        return [(page.number, page.text) for page in self.pages if page.text.strip()]


def _import_pymupdf() -> Any:
    try:
        import pymupdf  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover - eski kurulumlar
        try:
            import fitz as pymupdf  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "PyMuPDF kurulu değil. `pip install -r requirements.txt` çalıştırın."
            ) from exc
    return pymupdf


def _raw_text(page: Any) -> str:
    try:
        text = page.get_text("text", sort=True)
    except Exception:  # pragma: no cover - bozuk sayfa
        logger.debug("get_text(sort=True) başarısız; sade moda düşülüyor", exc_info=True)
        try:
            text = page.get_text("text")
        except Exception:
            return ""
    return text or ""


def _table_plain(table: Any) -> str:
    """``to_markdown`` desteklenmiyorsa hücreleri elle geçerli Markdown'a çevirir."""
    try:
        rows = table.extract()
    except Exception:  # pragma: no cover
        return ""
    normalized = [
        [" ".join(str(cell or "").split()) for cell in row] for row in rows or []
    ]
    normalized = [row for row in normalized if any(row)]
    if not normalized:
        return ""
    width = max(len(row) for row in normalized)
    lines: list[str] = []
    for position, row in enumerate(normalized):
        cells = row + [""] * (width - len(row))
        lines.append("| " + " | ".join(cells) + " |")
        if position == 0:
            # Markdown tabloları başlık ayırıcı satırı olmadan geçerli değildir.
            lines.append("| " + " | ".join(["---"] * width) + " |")
    return "\n".join(lines)


def _table_markdowns(page: Any) -> list[str]:
    """Sayfadaki tabloları Markdown metinlerine dönüştürür."""
    try:
        finder = page.find_tables()
    except Exception:
        return []
    tables = getattr(finder, "tables", None) or []
    markdowns: list[str] = []
    for table in tables:
        try:
            markdown = table.to_markdown()
        except Exception:
            markdown = _table_plain(table)
        markdown = (markdown or "").strip()
        if markdown and "|" in markdown:
            markdowns.append(markdown)
    return markdowns


def _row_cells(line: str) -> list[str]:
    return [" ".join(cell.split()) for cell in line.strip().strip("|").split("|")]


def _is_separator_cell(cell: str) -> bool:
    stripped = cell.strip()
    return bool(stripped) and set(stripped) <= {"-", ":", " "}


def _table_signature(markdown: str) -> list[str]:
    """Tablonun ayırt edici hücrelerini (ilk dolu satır) döndürür."""
    for line in markdown.splitlines():
        if not line.strip():
            continue
        cells = [
            cell for cell in _row_cells(line) if cell and not _is_separator_cell(cell)
        ]
        if cells:
            return cells[:3]
    return []


def _merge_tables(text: str, tables: list[str]) -> str:
    """Tabloları, metinde zaten geçmiyorsa sayfa metnine ekler.

    Tek bir hücreye bakmak yanıltıcıdır: "Değer" gibi ortak bir başlık neredeyse
    her sayfada geçer ve tablonun yanlışlıkla atlanmasına yol açar. Bu yüzden
    tablonun ilk dolu satırındaki **birden fazla hücre** karşılaştırılır.
    """
    haystack = " ".join(text.split()).casefold()
    extra: list[str] = []
    for markdown in tables:
        signature = [cell.casefold() for cell in _table_signature(markdown)]
        if signature:
            matches = sum(1 for cell in signature if cell in haystack)
            already_present = matches == len(signature) or (
                len(signature) >= 2 and matches >= 2
            )
            if already_present:
                continue
        extra.append(markdown)
    if not extra:
        return text
    return text.rstrip() + "\n\n" + "\n\n".join(extra) + "\n"


#: Bu uzunluktan kısa OCR çıktısı güvenilmez sayılır ve bozuk sayfayı değiştirmez.
_MIN_OCR_CHARS = 10


def _prefer_ocr(text: str, ocr_text: str) -> bool:
    """OCR metninin PyMuPDF metninin yerine geçip geçmeyeceğine karar verir.

    Sayfa anlamsız karakterlerden oluşuyorsa (``looks_garbled``) OCR çıktısı
    yeterince uzunsa **uzunluk karşılaştırması yapılmadan** kullanılır; aksi
    hâlde yalnızca OCR daha fazla metin verdiyse tercih edilir.
    """
    cleaned = ocr_text.strip()
    if len(cleaned) < _MIN_OCR_CHARS:
        return False
    if text_service.looks_garbled(text):
        return True
    return len(cleaned) > len(text.strip())


def _ocr_page(page: Any, settings: Settings) -> str:
    if not ocr_service.module_available():
        logger.info("OCR modülü kurulu değil; taranmış sayfa atlanıyor")
        return ""
    engine = ocr_service.get_engine()
    try:
        pixmap = page.get_pixmap(dpi=settings.ocr_dpi, alpha=False)
        return engine.recognize(
            pixmap.tobytes("png"), min_confidence=settings.ocr_min_confidence
        )
    except Exception:  # pragma: no cover - OCR/grafik hatası
        logger.warning(
            "Sayfa %s OCR sırasında hata verdi", getattr(page, "number", "?"), exc_info=True
        )
        return ""


def extract_pdf(path: Path, settings: Settings) -> PdfExtraction:
    """PDF dosyasını sayfa sayfa okur (CPU yoğun: ``asyncio.to_thread`` içinde çağırın)."""
    pymupdf = _import_pymupdf()
    if not path.exists():
        raise ValidationAppError("PDF dosyası bulunamadı.")

    try:
        document = pymupdf.open(str(path))
    except Exception as exc:
        raise ValidationAppError(
            "PDF açılamadı; dosya bozuk veya desteklenmeyen biçimde olabilir."
        ) from exc

    warnings: list[str] = []
    pages: list[PageText] = []
    ocr_pages = 0
    table_total = 0

    with document:
        if getattr(document, "needs_pass", False):
            raise ValidationAppError(
                "PDF parola korumalı. Lütfen şifresiz bir sürümünü yükleyin."
            )
        page_count = int(document.page_count)
        if page_count == 0:
            raise ValidationAppError("PDF içinde sayfa bulunamadı.")

        ocr_limit = settings.ocr_max_pages or page_count
        ocr_attempts = 0

        for index in range(page_count):
            page = document.load_page(index)
            raw = _raw_text(page)
            tables = _table_markdowns(page)
            if tables:
                raw = _merge_tables(raw, tables)
                table_total += len(tables)

            text = text_service.normalize_page_text(raw)
            ocr_used = False
            needs_ocr = settings.ocr_enabled and (
                len(text.strip()) < settings.ocr_min_page_chars
                or text_service.looks_garbled(text)
            )
            if needs_ocr and ocr_attempts < ocr_limit:
                ocr_attempts += 1
                ocr_text = text_service.normalize_page_text(_ocr_page(page, settings))
                if _prefer_ocr(text, ocr_text):
                    text = ocr_text
                    ocr_used = True
                    ocr_pages += 1

            pages.append(
                PageText(
                    number=index + 1,
                    text=text,
                    ocr_used=ocr_used,
                    table_count=len(tables),
                )
            )

    if not any(page.text.strip() for page in pages):
        warnings.append(
            "PDF'ten metin çıkarılamadı. Belge taranmış olabilir; OCR kurulumunu "
            "(`pip install rapidocr-onnxruntime`) kontrol edin."
        )
    if ocr_pages:
        warnings.append(f"{ocr_pages} sayfa OCR ile okundu.")
    if table_total:
        warnings.append(f"{table_total} tablo yapılandırılmış biçimde çıkarıldı.")

    return PdfExtraction(
        page_count=page_count,
        pages=pages,
        ocr_pages=ocr_pages,
        table_count=table_total,
        warnings=warnings,
    )


def clean_repeated_lines(
    extraction: PdfExtraction, settings: Settings
) -> int:
    """Belge genelinde tekrar eden üstbilgi/altbilgi satırlarını temizler."""
    return text_service.strip_running_headers(
        extraction.pages, threshold=settings.pdf_repeat_line_threshold
    )
