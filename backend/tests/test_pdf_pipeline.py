"""PDF çıkarımı entegrasyon testi (PyMuPDF ile üretilmiş gerçek PDF)."""

from __future__ import annotations

from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")

from app.core.errors import ValidationAppError  # noqa: E402
from app.services import pdf_service  # noqa: E402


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
