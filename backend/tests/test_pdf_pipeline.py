"""PDF çıkarımı testleri (PyMuPDF ile üretilmiş gerçek PDF + yardımcı birimler)."""

from __future__ import annotations

from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")

from app.core.errors import ValidationAppError  # noqa: E402
from app.services import pdf_service  # noqa: E402
from app.services.ingest_service import IngestService  # noqa: E402


def _make_pdf(path: Path) -> None:
    document = pymupdf.open()
    first = document.new_page()
    first.insert_text((72, 90), "Lineer Cebir Ders Notu", fontsize=18)
    first.insert_text((72, 120), "Vektor uzaylari ve dogrusal donusumler.", fontsize=11)
    first.insert_text((72, 140), "Alt uzay kavrami bu bolumde tanitilir.", fontsize=11)
    second = document.new_page()
    second.insert_text((72, 90), "Matris carpimi ve ozdegerler.", fontsize=12)
    second.insert_text((72, 120), "Determinant hesaplama ornekleri.", fontsize=11)
    document.set_metadata({"title": "Test Ders Notu", "author": "Test"})
    document.save(str(path))
    document.close()


def test_extract_pdf_reads_pages_and_text(tmp_path: Path, settings) -> None:
    path = tmp_path / "ders.pdf"
    _make_pdf(path)

    extraction = pdf_service.extract_pdf(path, settings)

    assert extraction.page_count == 2
    assert len(extraction.pages) == 2
    assert extraction.pages[0].number == 1
    assert "Lineer Cebir" in extraction.pages[0].text
    assert "Determinant" in extraction.pages[1].text
    assert extraction.char_count > 40
    assert extraction.ocr_pages == 0


def test_extract_pdf_rejects_missing_file(tmp_path: Path, settings) -> None:
    with pytest.raises(ValidationAppError):
        pdf_service.extract_pdf(tmp_path / "yok.pdf", settings)


def test_text_pages_skips_empty_pages(tmp_path: Path, settings) -> None:
    path = tmp_path / "bos-sayfali.pdf"
    document = pymupdf.open()
    document.new_page()  # tamamen boş
    page = document.new_page()
    page.insert_text((72, 90), "Ikinci sayfada metin var.", fontsize=11)
    document.save(str(path))
    document.close()

    extraction = pdf_service.extract_pdf(path, settings)

    assert extraction.page_count == 2
    assert [number for number, _ in extraction.text_pages()] == [2]


def _make_single_page_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 90), "Taranmis sayfa", fontsize=11)
    document.save(str(path))
    document.close()


def _make_header_only_pdf(path: Path) -> None:
    """Her sayfası yalnızca aynı üstbilgi satırından oluşan PDF."""
    document = pymupdf.open()
    for _ in range(3):
        page = document.new_page()
        page.insert_text((72, 90), "Lineer Cebir Ders Notu", fontsize=11)
    document.save(str(path))
    document.close()


def test_table_plain_emits_markdown_separator_and_pads_rows() -> None:
    class _Table:
        def extract(self):
            return [
                ["Ad", "Deger"],
                ["Turev", "2x"],
                ["", " "],
                ["Integral"],
            ]

    markdown = pdf_service._table_plain(_Table())
    lines = markdown.splitlines()

    assert lines[0] == "| Ad | Deger |"
    assert lines[1] == "| --- | --- |"
    assert lines[2] == "| Turev | 2x |"
    assert lines[3] == "| Integral |  |"


def test_table_plain_returns_empty_for_blank_table() -> None:
    class _Table:
        def extract(self):
            return [["", ""], ["  "]]

    assert pdf_service._table_plain(_Table()) == ""


def test_merge_tables_skips_table_already_present_in_text() -> None:
    text = "Ad Deger\nTurev 2x"
    table = "| Ad | Deger |\n| --- | --- |\n| Turev | 2x |"

    assert pdf_service._merge_tables(text, [table]) == text


def test_merge_tables_appends_table_when_only_one_cell_matches() -> None:
    # "Değer" gibi ortak tek bir hücre eşleşmesi tablonun atlanmasına yetmez.
    text = "Değer sütunu aşağıda açıklanır."
    table = "| Değer | Formül |\n| --- | --- |\n| Türev | 2x |"

    merged = pdf_service._merge_tables(text, [table])

    assert merged.startswith(text)
    assert table in merged
    assert merged.endswith("\n")


def test_prefer_ocr_replaces_garbled_text_even_when_shorter() -> None:
    garbled = "\ufffd" * 40

    assert pdf_service._prefer_ocr(garbled, "Türev tanımı") is True


def test_prefer_ocr_requires_meaningful_output() -> None:
    assert pdf_service._prefer_ocr("\ufffd" * 40, "kısa") is False
    assert pdf_service._prefer_ocr("Anlamlı ve temiz metin", "kısa") is False
    assert pdf_service._prefer_ocr("kısa", "daha uzun OCR çıktısı") is True


def test_ocr_page_forwards_confidence_threshold(monkeypatch, settings) -> None:
    received: dict[str, object] = {}

    class _Engine:
        def recognize(self, image: bytes, *, min_confidence: float) -> str:
            received["image"] = image
            received["min_confidence"] = min_confidence
            return "Türev"

    class _Pixmap:
        def tobytes(self, fmt: str) -> bytes:
            received["fmt"] = fmt
            return b"png"

    class _Page:
        number = 1

        def get_pixmap(self, *, dpi: int, alpha: bool) -> _Pixmap:
            received["dpi"] = dpi
            received["alpha"] = alpha
            return _Pixmap()

    monkeypatch.setattr(pdf_service.ocr_service, "module_available", lambda: True)
    monkeypatch.setattr(pdf_service.ocr_service, "get_engine", lambda: _Engine())

    assert pdf_service._ocr_page(_Page(), settings) == "Türev"
    assert received["min_confidence"] == settings.ocr_min_confidence
    assert received["dpi"] == settings.ocr_dpi
    assert received["alpha"] is False
    assert received["fmt"] == "png"


class _OcrEngineStub:
    def recognize(self, image: bytes, *, min_confidence: float) -> str:
        return "Düzgün OCR metni"


def test_extract_pdf_prefers_ocr_for_garbled_page(
    tmp_path: Path, monkeypatch, settings
) -> None:
    path = tmp_path / "bozuk.pdf"
    _make_single_page_pdf(path)
    monkeypatch.setattr(pdf_service, "_raw_text", lambda page: "\ufffd" * 60)
    monkeypatch.setattr(pdf_service.ocr_service, "module_available", lambda: True)
    monkeypatch.setattr(pdf_service.ocr_service, "get_engine", lambda: _OcrEngineStub())

    extraction = pdf_service.extract_pdf(
        path, settings.model_copy(update={"ocr_enabled": True})
    )

    assert extraction.ocr_pages == 1
    assert extraction.pages[0].ocr_used is True
    assert extraction.pages[0].text == "Düzgün OCR metni"
    assert any("OCR" in warning for warning in extraction.warnings)


def test_running_headers_removed_and_char_count_drops_to_zero(
    tmp_path: Path, settings
) -> None:
    path = tmp_path / "sadece-ustbilgi.pdf"
    _make_header_only_pdf(path)

    extraction = pdf_service.extract_pdf(path, settings)
    assert extraction.char_count > 0

    removed = pdf_service.clean_repeated_lines(extraction, settings)

    assert removed == 3
    assert extraction.char_count == 0
    assert extraction.empty_pages == [1, 2, 3]


async def test_prepare_reports_header_only_pdf_distinctly(
    tmp_path: Path, settings
) -> None:
    path = tmp_path / "sadece-ustbilgi.pdf"
    _make_header_only_pdf(path)
    service = IngestService(settings, None, None, None)  # type: ignore[arg-type]

    with pytest.raises(ValidationAppError) as excinfo:
        await service._prepare(
            stored_path=path,
            course_id="course-1",
            document_id="doc-1",
            file_name="sadece-ustbilgi.pdf",
            file_hash="hash",
            on_progress=None,
        )

    message = str(excinfo.value)
    assert "üstbilgi" in message
    assert "taranmış" not in message


async def test_prepare_reports_unreadable_pdf_distinctly(
    tmp_path: Path, monkeypatch, settings
) -> None:
    path = tmp_path / "bos.pdf"
    _make_header_only_pdf(path)
    extraction = pdf_service.extract_pdf(path, settings)
    for page in extraction.pages:
        page.text = ""
    monkeypatch.setattr(pdf_service, "extract_pdf", lambda *args, **kwargs: extraction)
    monkeypatch.setattr(pdf_service, "clean_repeated_lines", lambda *args, **kwargs: 0)
    service = IngestService(settings, None, None, None)  # type: ignore[arg-type]

    with pytest.raises(ValidationAppError) as excinfo:
        await service._prepare(
            stored_path=path,
            course_id="course-1",
            document_id="doc-1",
            file_name="bos.pdf",
            file_hash="hash",
            on_progress=None,
        )

    message = str(excinfo.value)
    assert "taranmış" in message
    assert "üstbilgi" not in message
