"""Şema testleri: kaynak atıf etiketi ve JSON çıkarma yardımcıları."""

from __future__ import annotations

import pytest

from app.core.utils import extract_json_object, safe_filename, truncate
from app.schemas.chat import Citation


def test_citation_label_includes_page() -> None:
    citation = Citation(doc_id="d1", file_name="Ders.pdf", page_number=12)
    assert citation.label == "[Ders.pdf, s. 12]"
    assert citation.model_dump()["label"] == "[Ders.pdf, s. 12]"


def test_citation_label_without_page() -> None:
    citation = Citation(doc_id="d1", file_name="Ders.pdf")
    assert citation.label == "[Ders.pdf]"


def test_extract_json_from_fenced_block() -> None:
    raw = (
        "İşte istediğin JSON:\n"
        '```json\n{"cards": [{"front": "Soru", "back": "Cevap"}]}\n```\n'
        "Umarım yardımcı olur."
    )
    payload = extract_json_object(raw)
    assert payload["cards"][0]["front"] == "Soru"


def test_extract_json_with_surrounding_text() -> None:
    raw = (
        'Sonuç: {"questions": [{"question": "2+2?", '
        '"options": ["3", "4", "5", "6"]}]} teşekkürler'
    )
    payload = extract_json_object(raw)
    assert payload["questions"][0]["options"][1] == "4"


def test_extract_json_raises_without_object() -> None:
    with pytest.raises(ValueError):
        extract_json_object("JSON yok burada")


def test_safe_filename_strips_paths() -> None:
    assert safe_filename("../../etc/passwd.pdf") == "passwd.pdf"
    assert safe_filename("") == "belge.pdf"


def test_truncate_keeps_limit() -> None:
    text = truncate("a" * 100, 10)
    assert len(text) == 10
