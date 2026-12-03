"""Sayfa kanıtı önizlemesi testleri (``GET /api/documents/{id}/pages/{n}/preview``).

Görüntü üretimi gerçek PyMuPDF ile yapılır: PyMuPDF yoksa testler atlanır. Amaç
iki sözleşmeyi kilitlemek:

1. **Görsel kanıt**: geçerli bir PNG döner, ``Cache-Control`` başlığı vardır ve
   ``q`` alıntısı sayfada sarı vurgu olarak işaretlenir (görüntü değişir).
2. **Hata zarfı**: bilinmeyen belge / diskte olmayan PDF ``404``; aralık dışı
   sayfa, aşırı ``dpi`` veya çok uzun alıntı ``422`` döner.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pymupdf = pytest.importorskip("pymupdf")

from app.services import pdf_service  # noqa: E402

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

#: 1. sayfada geçen ve vurgu aramasında birebir bulunan uzun bir cümle.
QUOTE = "Vektor uzaylari ve dogrusal donusumler lineer cebirin temelidir"


def _pdf_bytes(tag: str = "") -> bytes:
    """İki sayfalık gerçek bir PDF üretir (her testte farklı baytlar)."""
    document = pymupdf.open()
    first = document.new_page()
    first.insert_text((72, 90), "Lineer Cebir Ders Notu", fontsize=18)
    first.insert_text((72, 130), "Vektor uzaylari ve dogrusal donusumler", fontsize=11)
    first.insert_text((72, 150), "lineer cebirin temelidir ve ilk bolumde anlatilir.", fontsize=11)
    second = document.new_page()
    second.insert_text((72, 90), "Matris carpimi ve ozdegerler.", fontsize=12)
    if tag:
        # Aynı derste iki yükleme yapılırsa SHA-256 mükerrer denetimi tetiklenmesin.
        second.insert_text((72, 120), tag, fontsize=11)
    document.set_metadata({"title": "Kanit Testi", "author": "Test"})
    data = document.tobytes()
    document.close()
    return data


def _course(api: SimpleNamespace, name: str = "Lineer Cebir") -> str:
    response = api.client.post("/api/courses", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _upload(api: SimpleNamespace, course_id: str, *, name: str = "ders.pdf", tag: str = "") -> str:
    response = api.client.post(
        f"/api/courses/{course_id}/documents",
        files=[("files", (name, _pdf_bytes(tag), "application/pdf"))],
    )
    assert response.status_code == 202, response.text
    return response.json()[0]["id"]


# ------------------------------------------------------------------ birim: vurgu


class _FakePage:
    """``search_for``/``add_highlight_annot`` çağrılarını kaydeden sahte sayfa."""

    def __init__(self, matches_at: int | None) -> None:
        self.matches_at = matches_at
        self.searches: list[str] = []
        self.annots: list[Any] = []

    def search_for(self, phrase: str) -> list[Any]:
        self.searches.append(phrase)
        if self.matches_at is not None and len(phrase.split()) == self.matches_at:
            return [object()]
        return []

    def add_highlight_annot(self, rect: Any) -> None:
        self.annots.append(rect)


def test_highlight_words_strips_punctuation_and_caps_at_eight() -> None:
    words = pdf_service._highlight_words(
        "--- (a) Limit tanimi nedir? Bu soru cok onemli ve uzun bir cumle"
    )

    assert words == ["Limit", "tanimi", "nedir", "Bu", "soru", "cok", "onemli", "ve"]
    assert pdf_service._highlight_words("   ...   ") == []
    assert pdf_service._highlight_words("") == []


def test_apply_highlight_falls_back_to_shorter_phrase() -> None:
    """8 kelimelik arama bulunamazsa 7, 6 … diye kısalır (satır sonu/tire bölünmesi)."""
    page = _FakePage(matches_at=6)

    added = pdf_service._apply_highlight(page, QUOTE)

    assert added == 1
    assert [len(phrase.split()) for phrase in page.searches] == [8, 7, 6]
    assert len(page.annots) == 1


def test_apply_highlight_returns_zero_when_nothing_matches() -> None:
    page = _FakePage(matches_at=None)

    assert pdf_service._apply_highlight(page, QUOTE) == 0
    assert page.annots == []


# ------------------------------------------------------------------ birim: render


def test_render_page_preview_returns_png(tmp_path: Path) -> None:
    path = tmp_path / "ders.pdf"
    path.write_bytes(_pdf_bytes())

    png = pdf_service.render_page_preview(path, 1)

    assert png.startswith(PNG_SIGNATURE)
    assert len(png) > 1000


def test_render_page_preview_highlight_changes_image(tmp_path: Path) -> None:
    """Aynı sayfa, aynı dpi: vurgu eklendiğinde görüntü baytları değişmeli."""
    path = tmp_path / "ders.pdf"
    path.write_bytes(_pdf_bytes())

    plain = pdf_service.render_page_preview(path, 1, dpi=110)
    highlighted = pdf_service.render_page_preview(path, 1, dpi=110, highlight_text=QUOTE)

    assert highlighted.startswith(PNG_SIGNATURE)
    assert highlighted != plain


def test_apply_highlight_marks_real_page_annotation(tmp_path: Path) -> None:
    path = tmp_path / "ders.pdf"
    path.write_bytes(_pdf_bytes())

    with pymupdf.open(str(path)) as document:
        page = document.load_page(0)
        added = pdf_service._apply_highlight(page, QUOTE)
        annots = list(page.annots() or [])

    assert added >= 1
    assert len(annots) == added


def test_render_page_preview_rejects_out_of_range_page(tmp_path: Path) -> None:
    path = tmp_path / "ders.pdf"
    path.write_bytes(_pdf_bytes())

    for page_number in (0, 3, -1):
        with pytest.raises(pdf_service.ValidationAppError):
            pdf_service.render_page_preview(path, page_number)


def test_render_page_preview_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(pdf_service.NotFoundError):
        pdf_service.render_page_preview(tmp_path / "yok.pdf", 1)


# ------------------------------------------------------------------ uç nokta


def test_preview_endpoint_returns_png_with_cache_headers(api: SimpleNamespace) -> None:
    course_id = _course(api)
    document_id = _upload(api, course_id)

    response = api.client.get(f"/api/documents/{document_id}/pages/1/preview")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "private, max-age=3600"
    assert response.content.startswith(PNG_SIGNATURE)


def test_preview_endpoint_highlights_quote(api: SimpleNamespace) -> None:
    course_id = _course(api)
    document_id = _upload(api, course_id)

    plain = api.client.get(f"/api/documents/{document_id}/pages/1/preview")
    highlighted = api.client.get(
        f"/api/documents/{document_id}/pages/1/preview", params={"q": QUOTE}
    )

    assert highlighted.status_code == 200, highlighted.text
    assert highlighted.headers["content-type"] == "image/png"
    assert highlighted.headers["x-preview-highlight"] != ""
    # Vurgu gerçekten çizildi: görüntü, vurgusuz sürümden farklı olmalı.
    assert highlighted.content != plain.content


def test_preview_endpoint_supports_page_navigation(api: SimpleNamespace) -> None:
    course_id = _course(api)
    document_id = _upload(api, course_id)

    second = api.client.get(f"/api/documents/{document_id}/pages/2/preview", params={"dpi": 96})

    assert second.status_code == 200, second.text
    assert second.content.startswith(PNG_SIGNATURE)
    assert second.headers["content-type"] == "image/png"


@pytest.mark.parametrize(
    ("params", "path_page"),
    [({"dpi": 400}, 1), ({"dpi": 10}, 1), ({}, 9), ({}, 0)],
)
def test_preview_endpoint_rejects_invalid_arguments(
    api: SimpleNamespace, params: dict[str, Any], path_page: int
) -> None:
    course_id = _course(api)
    document_id = _upload(api, course_id)

    response = api.client.get(
        f"/api/documents/{document_id}/pages/{path_page}/preview", params=params
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "validation_error"


def test_preview_endpoint_rejects_too_long_quote(api: SimpleNamespace) -> None:
    course_id = _course(api)
    document_id = _upload(api, course_id)

    response = api.client.get(
        f"/api/documents/{document_id}/pages/1/preview", params={"q": "a" * 201}
    )

    assert response.status_code == 422, response.text


def test_preview_endpoint_returns_404_for_unknown_document(api: SimpleNamespace) -> None:
    response = api.client.get("/api/documents/yok-boyle-bir-belge/pages/1/preview")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_preview_endpoint_returns_404_when_file_missing(api: SimpleNamespace) -> None:
    course_id = _course(api)
    document_id = _upload(api, course_id)
    stored = api.settings.upload_dir / course_id / f"{document_id}.pdf"
    assert stored.is_file()
    stored.unlink()

    response = api.client.get(f"/api/documents/{document_id}/pages/1/preview")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
