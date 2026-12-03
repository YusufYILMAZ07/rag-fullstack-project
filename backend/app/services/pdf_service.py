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
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.config import Settings
from ..core.errors import NotFoundError, ValidationAppError
from . import ocr_service, text_service

logger = logging.getLogger(__name__)

#: Sayfa ilerlemesini bildiren geri çağırma: ``(tamamlanan, toplam)``.
PageProgress = Callable[[int, int], None]

#: Tablo çıkarımının denenmesi için gereken en az metin satırı (``find_tables`` pahalı).
_TABLE_MIN_LINES = 3

#: Kanıt vurgusu için aranan ifadenin en az/en çok kelime sayısı.
_HIGHLIGHT_MIN_WORDS = 4
_HIGHLIGHT_MAX_WORDS = 8

#: Kelime ayırıcı (boşluk/sekme/satır sonu).
_WORD_RE = re.compile(r"\S+")

#: Kelime kenarlarındaki noktalama; arama ifadesini bozmasın diye kırpılır.
_WORD_STRIP = ".,;:!?()[]{}<>\"'“”‘’«»…-–—*#/\\|"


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


def _may_have_tables(page: Any, text: str) -> bool:
    """``find_tables`` çağrısının anlamlı olup olmadığını ucuz sezgilerle belirler.

    ``page.find_tables()`` vektör çizimlerini tarayarak tablo arar ve taranmış
    sayfalarda (metin katmanı yok) tamamen boşa çalışır; 100+ sayfalık bir
    taramada indekslemeyi dakikalarca uzatabilir. Metin katmanı olmayan ya da
    tablo oluşturamayacak kadar az satır içeren sayfalarda çağrı atlanır.
    """
    stripped = text.strip()
    if len(stripped) < 20:
        return False
    if len(stripped.splitlines()) < _TABLE_MIN_LINES:
        return False
    try:
        if not page.get_contents():
            return False
    except Exception:  # pragma: no cover - bozuk sayfa: temkinli davran
        return True
    return True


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
    pixmap = None
    try:
        # Gri tonlama: renkli rasterleştirmeye göre ~3× daha küçük pixmap →
        # PNG kodlama + OCR beslemesi belirgin biçimde hızlanır (doğruluk aynı).
        try:
            colorspace = _import_pymupdf().csGRAY
            pixmap = page.get_pixmap(
                dpi=settings.ocr_dpi, colorspace=colorspace, alpha=False
            )
        except Exception:  # pragma: no cover - eski PyMuPDF: renkliye dön
            pixmap = page.get_pixmap(dpi=settings.ocr_dpi, alpha=False)
        return engine.recognize(
            pixmap.tobytes("png"), min_confidence=settings.ocr_min_confidence
        )
    except Exception:  # pragma: no cover - OCR/grafik hatası
        logger.warning(
            "Sayfa %s OCR sırasında hata verdi", getattr(page, "number", "?"), exc_info=True
        )
        return ""
    finally:
        # Büyük sayfalarda pixmap bellekte kalmasın (özellikle 40+ sayfalık taramalar).
        pixmap = None


def extract_pdf(
    path: Path,
    settings: Settings,
    *,
    on_page: PageProgress | None = None,
) -> PdfExtraction:
    """PDF dosyasını sayfa sayfa okur (CPU yoğun: ``asyncio.to_thread`` içinde çağırın).

    ``on_page`` verilirse her sayfa bittiğinde ``(tamamlanan, toplam)`` ile
    çağrılır; SSE ilerleme çubuğu uzun taramalarda donmuş görünmez.
    """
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
            # ``find_tables`` pahalıdır: yalnızca tablo barındırabilecek sayfalarda çağrılır.
            tables = _table_markdowns(page) if _may_have_tables(page, raw) else []
            if tables:
                raw = _merge_tables(raw, tables)
                table_total += len(tables)

            text = text_service.normalize_page_text(raw)
            ocr_used = False
            stripped = text.strip()
            needs_ocr = settings.ocr_enabled and (
                len(stripped) < settings.ocr_min_page_chars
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
            # Sayfa nesnesini serbest bırak: büyük belgelerde bellek şişmesini önler.
            page = None
            if on_page is not None:
                try:
                    on_page(index + 1, page_count)
                except Exception:  # pragma: no cover - geri çağırma hatası akışı kesmez
                    logger.debug("Sayfa ilerleme geri çağrısı hata verdi", exc_info=True)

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


def _highlight_words(text: str) -> list[str]:
    """Vurgu araması için metnin ilk anlamlı kelimelerini döndürür.

    Yalnızca noktalama işaretlerinden oluşan (``"---"``, ``"|"``) veya tek
    karakterlik parçalar atlanır: bunlar ``search_for`` için anlamsızdır ve
    yanlış yerlere vurgu koyar. En fazla :data:`_HIGHLIGHT_MAX_WORDS` kelime
    tutulur; daha uzun arama ifadeleri PDF'te nadiren birebir bulunur.
    """
    words: list[str] = []
    for raw in _WORD_RE.findall(text or ""):
        token = raw.strip(_WORD_STRIP)
        if len(token) < 2 or not any(char.isalnum() for char in token):
            continue
        words.append(token)
        if len(words) >= _HIGHLIGHT_MAX_WORDS:
            break
    return words


def _apply_highlight(page: Any, text: str) -> int:
    """Alıntının ilk anlamlı 4–8 kelimesini sayfada sarı yarı-saydam vurgular.

    Arama ifadesi birebir bulunamazsa daha kısa (8 → 4 kelime) parçalarla
    yeniden denenir: PDF metni satır sonu/tire ile bölünmüş olabilir ve uzun
    ifadeler bu yüzden eşleşmez. Eklenen vurgu sayısını döndürür.
    """
    words = _highlight_words(text)
    if not words:
        return 0
    # 8'den 4'e doğru küçülen adaylar; 4'ten kısa alıntılarda tek aday kalır.
    upper = min(len(words), _HIGHLIGHT_MAX_WORDS)
    sizes = list(range(upper, _HIGHLIGHT_MIN_WORDS - 1, -1))
    if not sizes:
        sizes = [len(words)]
    for size in sizes:
        phrase = " ".join(words[:size])
        try:
            rects = page.search_for(phrase)
        except Exception:  # pragma: no cover - bozuk sayfa/metin katmanı
            logger.debug("Vurgu araması başarısız: %r", phrase, exc_info=True)
            return 0
        if not rects:
            continue
        added = 0
        for rect in rects:
            try:
                annot = page.add_highlight_annot(rect)
                if annot is not None:
                    # Görünüm akışı (PDF yeniden açılmadan) hemen güncellensin.
                    annot.update()
                added += 1
            except Exception:  # pragma: no cover - açıklama eklenemeyen sayfa
                logger.debug("Vurgu açıklaması eklenemedi", exc_info=True)
        if added:
            return added
    return 0


def _render_open_document(
    document: Any,
    page_number: int,
    *,
    dpi: int,
    highlight_text: str | None,
) -> bytes:
    """Açık bir PyMuPDF belgesinden tek sayfayı PNG baytlarına çevirir."""
    if getattr(document, "needs_pass", False):
        raise ValidationAppError("PDF parola korumalı; sayfa önizlemesi oluşturulamıyor.")
    page_count = int(document.page_count)
    if page_number < 1 or page_number > page_count:
        raise ValidationAppError(
            f"Sayfa numarası belge aralığının dışında (1–{page_count}).",
            details={"page_number": page_number, "page_count": page_count},
        )

    page = None
    pixmap = None
    try:
        page = document.load_page(page_number - 1)
        if highlight_text:
            _apply_highlight(page, highlight_text)
        try:
            # `alpha=False`: saydamlık katmanı PNG'yi büyütür, kanıt için gereksiz.
            pixmap = page.get_pixmap(dpi=dpi, alpha=False)
        except Exception as exc:  # pragma: no cover - bozuk/boş sayfa
            raise ValidationAppError("Sayfa görüntüsü oluşturulamadı.") from exc
        return pixmap.tobytes("png")
    finally:
        # Büyük sayfalarda pixmap bellekte kalmasın (200 dpi'da onlarca MB).
        pixmap = None
        page = None


def render_page_preview(
    path: Path,
    page_number: int,
    *,
    dpi: int = 130,
    highlight_text: str | None = None,
) -> bytes:
    """Tek bir PDF sayfasını PNG baytlarına çevirir (CPU işi: ``asyncio.to_thread``).

    ``highlight_text`` verilirse metnin ilk anlamlı 4–8 kelimesi sayfada sarı,
    yarı-saydam bir vurgu ile işaretlenir; sohbet yanıtındaki kaynak atfı
    böylece tıklanabilir görsel kanıta dönüşür.

    Hatalar uygulama hata zarfına uygun biçimde fırlatılır: dosya diskte yoksa
    ``404`` (``NotFoundError``), sayfa numarası aralık dışındaysa ``422``
    (``ValidationAppError``).
    """
    if not path.exists():
        raise NotFoundError(
            "Belgenin PDF dosyası diskte bulunamadı; yeniden yüklemeniz gerekebilir.",
            details={"path": str(path)},
        )
    pymupdf = _import_pymupdf()
    try:
        with pymupdf.open(str(path)) as document:
            return _render_open_document(
                document, page_number, dpi=dpi, highlight_text=highlight_text
            )
    except ValidationAppError:
        raise
    except Exception as exc:
        raise ValidationAppError(
            "PDF açılamadı; dosya bozuk veya desteklenmeyen biçimde olabilir."
        ) from exc
