"""Metin temizleme testleri."""

from __future__ import annotations

from dataclasses import dataclass

from app.services import text_service


@dataclass(slots=True)
class FakePage:
    number: int
    text: str


def test_dehyphenates_wrapped_words() -> None:
    assert text_service.normalize_page_text("öğ-\nrenme süreci") == "öğrenme süreci"


def test_collapses_whitespace_and_blank_lines() -> None:
    raw = "Başlık\n\n\n\nMetin    ile\ttab   ve   boşluk"
    assert text_service.normalize_page_text(raw) == "Başlık\n\nMetin ile tab ve boşluk"


def test_keeps_formula_operator_on_same_line() -> None:
    assert text_service.normalize_page_text("E =\nmc^2") == "E = mc^2"


def test_removes_repeated_headers_and_page_numbers() -> None:
    pages = [
        FakePage(number=index, text=f"BÖLÜM 1\nSayfa içeriği {index}\n{index}")
        for index in range(1, 5)
    ]
    removed = text_service.strip_running_headers(pages)

    assert removed >= 4
    assert all("BÖLÜM 1" not in page.text for page in pages)
    assert all(f"Sayfa içeriği {page.number}" in page.text for page in pages)


def test_does_not_strip_unique_lines() -> None:
    pages = [FakePage(1, "Birinci satır\nDetay"), FakePage(2, "İkinci satır\nDetay")]
    text_service.strip_running_headers(pages)
    assert pages[0].text.startswith("Birinci satır")


def test_garbled_detection() -> None:
    assert text_service.looks_garbled("\x00\x01\x02\x03\x04")
    assert not text_service.looks_garbled("Normal Türkçe metin, 42 sayfa.")
    assert text_service.looks_garbled("   ")


def test_word_count() -> None:
    assert text_service.word_count("iki kelime ve  üç") == 4
