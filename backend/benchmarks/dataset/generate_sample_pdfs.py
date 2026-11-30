"""Türkçe karakterli sentetik ders PDF'lerini üretir.

Kullanım::

    cd backend
    .venv/bin/python -m benchmarks.dataset.generate_sample_pdfs
    .venv/bin/python -m benchmarks.dataset.generate_sample_pdfs --output /tmp/pdfs

Türkçe (ğ, ş, ı, İ, ö, ü) karakterleri için Unicode TTF gerekir. Font arama
sırası: ``APP_BENCHMARK_FONT`` → ``app/assets/fonts/DejaVuSans.ttf`` → yaygın
Linux/macOS sistem yolları. Font bulunamazsa anlaşılır bir hata verilir; böylece
bozuk karakterli PDF üretilmez.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from .corpus import DOCUMENTS, PDF_DIR, DocumentSpec

FONT_CANDIDATES = (
    "app/assets/fonts/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/DejaVuSans.ttf",
)


def find_unicode_font() -> Path:
    """Türkçe karakterleri destekleyen ilk TTF dosyasını döndürür."""
    override = os.environ.get("APP_BENCHMARK_FONT")
    candidates = [Path(override)] if override else []
    candidates.extend(Path(path) for path in FONT_CANDIDATES)
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise RuntimeError(
        "Türkçe karakterli PDF için Unicode TTF bulunamadı. "
        "`./setup_offline.sh` ile DejaVuSans.ttf indirin veya "
        "APP_BENCHMARK_FONT=/yol/font.ttf ayarlayın."
    )


def _styles(font_name: str):
    from reportlab.lib.enums import TA_JUSTIFY
    from reportlab.lib.styles import ParagraphStyle

    return {
        "title": ParagraphStyle(
            name="BenchTitle",
            fontName=font_name,
            fontSize=17,
            leading=21,
            spaceAfter=6,
        ),
        "heading": ParagraphStyle(
            name="BenchHeading",
            fontName=font_name,
            fontSize=13,
            leading=17,
            spaceBefore=4,
            spaceAfter=8,
        ),
        "body": ParagraphStyle(
            name="BenchBody",
            fontName=font_name,
            fontSize=10.5,
            leading=15,
            alignment=TA_JUSTIFY,
            spaceAfter=8,
        ),
        "footer": ParagraphStyle(
            name="BenchFooter", fontName=font_name, fontSize=8, leading=10
        ),
    }


def _make_footer(font_name: str, document: DocumentSpec):
    from reportlab.lib.pagesizes import A4

    def draw(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont(font_name, 8)
        canvas.setFillGray(0.4)
        canvas.drawString(56, 30, document.title)
        canvas.drawRightString(A4[0] - 56, 30, f"Sayfa {doc.page}")
        canvas.restoreState()

    return draw


def generate_pdfs(
    output_dir: Path | str = PDF_DIR, *, force: bool = False
) -> list[Path]:
    """Üç sentetik PDF'i üretir; var olan dosyalar ``force`` değilse korunur."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    font_path = find_unicode_font()
    font_name = "BenchmarkUnicode"
    if font_name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(font_name, str(font_path)))
    styles = _styles(font_name)

    written: list[Path] = []
    for document in DOCUMENTS:
        target = output / document.file_name
        if target.exists() and not force:
            written.append(target)
            continue

        doc = SimpleDocTemplate(
            str(target),
            pagesize=A4,
            leftMargin=2 * cm,
            rightMargin=2 * cm,
            topMargin=1.8 * cm,
            bottomMargin=2.2 * cm,
            title=document.title,
            author="Offline Ders Notu — Adım 4/4 benchmark",
        )
        story = [Paragraph(document.title, styles["title"]), Spacer(1, 8)]
        for index, page in enumerate(document.pages, start=1):
            if index > 1:
                story.append(PageBreak())
            story.append(Paragraph(page.heading, styles["heading"]))
            for paragraph in page.paragraphs:
                story.append(Paragraph(paragraph, styles["body"]))

        doc.build(
            story,
            onFirstPage=_make_footer(font_name, document),
            onLaterPages=_make_footer(font_name, document),
        )
        written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=PDF_DIR, help="PDF çıktı klasörü")
    parser.add_argument("--force", action="store_true", help="Var olan PDF'leri yeniden üret")
    args = parser.parse_args(argv)

    paths = generate_pdfs(args.output, force=args.force)
    print("Üretilen PDF'ler:")
    for document, path in zip(DOCUMENTS, paths, strict=True):
        print(f"  - {path} ({len(document.pages)} sayfa, {path.stat().st_size} bayt)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
