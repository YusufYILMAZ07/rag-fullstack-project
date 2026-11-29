"""Ders notlarını ``.md`` veya ``.pdf`` olarak dışa aktarma (tamamen offline).

PDF üretimi
-----------
ReportLab (saf Python, sistem bağımlılığı yok) kullanılır. Türkçe karakterlerin
(ğ, ş, İ, ı) doğru görünmesi için Unicode TTF aranır: önce ``APP_EXPORT_FONT_PATH``,
sonra proje içindeki ``assets/fonts`` klasörü, sonra işletim sisteminin yaygın
fontları. Hiçbiri bulunamazsa Helvetica'ya düşülür ve uyarı kaydedilir.
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.config import BACKEND_DIR, Settings
from ..core.errors import ExportError
from ..core.utils import safe_filename

logger = logging.getLogger(__name__)

_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*]+)\*(?!\*)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_ORDERED_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_RULE_RE = re.compile(r"^\s*([-*_])\1{2,}\s*$")

_FONT_DIR = BACKEND_DIR / "app" / "assets" / "fonts"

#: (normal, kalın, eğik) yolları; var olan ilk küme kullanılır.
_FONT_CANDIDATES: list[tuple[str | None, str | None, str | None]] = [
    (
        str(_FONT_DIR / "DejaVuSans.ttf"),
        str(_FONT_DIR / "DejaVuSans-Bold.ttf"),
        str(_FONT_DIR / "DejaVuSans-Oblique.ttf"),
    ),
    (
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Italic.ttf",
    ),
    (
        "/Library/Fonts/Arial Unicode.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/Library/Fonts/Arial Italic.ttf",
    ),
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
    ),
    (
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
    ),
    # Dağıtıma göre değişen yollar (Arch/Fedora için dejavu, Noto fallback).
    (
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Oblique.ttf",
    ),
    (
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Italic.ttf",
    ),
    (
        "/usr/share/fonts/google-noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/google-noto/NotoSans-Italic.ttf",
    ),
    # macOS kullanıcı fontları (Font Book ile kurulan Arial Unicode vb.).
    (
        str(Path.home() / "Library/Fonts/Arial Unicode.ttf"),
        str(Path.home() / "Library/Fonts/Arial Bold.ttf"),
        str(Path.home() / "Library/Fonts/Arial Italic.ttf"),
    ),
]


@dataclass(slots=True)
class ExportResult:
    filename: str
    media_type: str
    content: bytes


class ExportService:
    """Markdown → .md / .pdf dönüştürücü."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._fonts: tuple[str, str, str] | None = None
        self._unicode_font = False

    # ------------------------------------------------------------------ fonts
    def _resolve_fonts(self) -> tuple[str, str, str]:
        if self._fonts is not None:
            return self._fonts

        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        candidates: list[tuple[str | None, str | None, str | None]] = []
        if self._settings.export_font_path:
            candidates.append((self._settings.export_font_path, None, None))
        candidates.extend(_FONT_CANDIDATES)

        for normal, bold, italic in candidates:
            if not normal or not Path(normal).exists():
                continue
            try:
                pdfmetrics.registerFont(TTFont("NoteBody", normal))
            except Exception as exc:  # pragma: no cover - bozuk font dosyası
                logger.debug("Font yüklenemedi (%s): %s", normal, exc)
                continue

            bold_name = "NoteBody"
            if bold and Path(bold).exists():
                try:
                    pdfmetrics.registerFont(TTFont("NoteBody-Bold", bold))
                    bold_name = "NoteBody-Bold"
                except Exception:
                    pass

            italic_name = "NoteBody"
            if italic and Path(italic).exists():
                try:
                    pdfmetrics.registerFont(TTFont("NoteBody-Italic", italic))
                    italic_name = "NoteBody-Italic"
                except Exception:
                    pass

            pdfmetrics.registerFontFamily(
                "NoteBody",
                normal="NoteBody",
                bold=bold_name,
                italic=italic_name,
                boldItalic=bold_name,
            )
            self._fonts = ("NoteBody", bold_name, italic_name)
            self._unicode_font = True
            logger.info("PDF dışa aktarma fontu: %s", normal)
            return self._fonts

        self._fonts = ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique")
        self._unicode_font = False
        logger.warning(
            "Unicode TTF font bulunamadı; PDF'te Türkçe karakterler bozuk görünebilir. "
            "APP_EXPORT_FONT_PATH ile bir .ttf yolu verin."
        )
        return self._fonts

    # ------------------------------------------------------------------ styles
    def _styles(self) -> dict[str, Any]:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_JUSTIFY, TA_LEFT
        from reportlab.lib.styles import ParagraphStyle

        body, bold, _italic = self._resolve_fonts()
        base = ParagraphStyle(
            "body",
            fontName=body,
            fontSize=10.5,
            leading=15.5,
            alignment=TA_JUSTIFY,
            spaceAfter=5,
        )
        return {
            "body": base,
            "h1": ParagraphStyle(
                "h1", parent=base, fontName=bold, fontSize=19, leading=24,
                spaceBefore=10, spaceAfter=8, alignment=TA_LEFT,
            ),
            "h2": ParagraphStyle(
                "h2", parent=base, fontName=bold, fontSize=15, leading=20,
                spaceBefore=10, spaceAfter=5, alignment=TA_LEFT,
            ),
            "h3": ParagraphStyle(
                "h3", parent=base, fontName=bold, fontSize=12.5, leading=17,
                spaceBefore=8, spaceAfter=4, alignment=TA_LEFT,
            ),
            "h4": ParagraphStyle(
                "h4", parent=base, fontName=bold, fontSize=11, leading=15.5,
                spaceBefore=6, spaceAfter=3, alignment=TA_LEFT,
            ),
            "quote": ParagraphStyle(
                "quote", parent=base, leftIndent=14, textColor=colors.HexColor("#3f3f46")
            ),
            "code": ParagraphStyle(
                "code", parent=base, fontSize=8.8, leading=12, leftIndent=8,
                backColor=colors.HexColor("#f4f4f5"), spaceBefore=4, spaceAfter=6,
            ),
        }

    # ------------------------------------------------------------------ inline
    def _inline(self, text: str) -> str:
        """Markdown satır içi biçimlerini ReportLab mini-HTML'ine çevirir."""
        escaped = (
            (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        )
        escaped = _LINK_RE.sub(r"\1", escaped)
        escaped = _INLINE_CODE_RE.sub(r"\1", escaped)
        escaped = _BOLD_RE.sub(r"<b>\1</b>", escaped)
        escaped = _ITALIC_RE.sub(r"<i>\1</i>", escaped)
        return escaped

    def _table(self, lines: list[str], styles: dict[str, Any]) -> Any:
        from reportlab.lib import colors
        from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

        rows: list[list[Any]] = []
        for line in lines:
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if cells and all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells if cell):
                continue
            rows.append([Paragraph(self._inline(cell), styles["body"]) for cell in cells])

        if not rows:
            return Spacer(1, 4)
        table = Table(rows, hAlign="LEFT", repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d4d4d8")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f4f4f5")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return table

    def _build_story(self, markdown: str, styles: dict[str, Any]) -> list[Any]:
        """Markdown'u ReportLab flowable listesine dönüştürür."""
        from reportlab.platypus import (
            ListFlowable,
            ListItem,
            Paragraph,
            Preformatted,
            Spacer,
        )

        story: list[Any] = []
        lines = markdown.splitlines()
        total = len(lines)
        index = 0

        while index < total:
            line = lines[index].rstrip()
            stripped = line.strip()

            if not stripped:
                story.append(Spacer(1, 4))
                index += 1
                continue

            if stripped.startswith("```"):
                index += 1
                code: list[str] = []
                while index < total and not lines[index].strip().startswith("```"):
                    code.append(lines[index])
                    index += 1
                index += 1
                story.append(Preformatted("\n".join(code), styles["code"]))
                continue

            heading = _HEADING_RE.match(line)
            if heading:
                level = min(len(heading.group(1)), 4)
                story.append(Paragraph(self._inline(heading.group(2)), styles[f"h{level}"]))
                index += 1
                continue

            if stripped.startswith("|"):
                table_lines: list[str] = []
                while index < total and lines[index].strip().startswith("|"):
                    table_lines.append(lines[index])
                    index += 1
                story.append(self._table(table_lines, styles))
                continue

            if _BULLET_RE.match(line):
                items: list[str] = []
                while index < total and _BULLET_RE.match(lines[index]):
                    match = _BULLET_RE.match(lines[index])
                    items.append(match.group(1) if match else "")
                    index += 1
                story.append(
                    ListFlowable(
                        [
                            ListItem(Paragraph(self._inline(item), styles["body"]))
                            for item in items
                        ],
                        bulletType="bullet",
                        start="•",
                        leftIndent=16,
                    )
                )
                story.append(Spacer(1, 4))
                continue

            if _ORDERED_RE.match(line):
                ordered: list[str] = []
                while index < total and _ORDERED_RE.match(lines[index]):
                    match = _ORDERED_RE.match(lines[index])
                    ordered.append(match.group(1) if match else "")
                    index += 1
                story.append(
                    ListFlowable(
                        [
                            ListItem(Paragraph(self._inline(item), styles["body"]))
                            for item in ordered
                        ],
                        bulletType="1",
                        leftIndent=18,
                    )
                )
                story.append(Spacer(1, 4))
                continue

            if stripped.startswith(">"):
                story.append(Paragraph(self._inline(stripped.lstrip("> ")), styles["quote"]))
                index += 1
                continue

            if _RULE_RE.match(line):
                story.append(Spacer(1, 8))
                index += 1
                continue

            paragraph = [stripped]
            index += 1
            while index < total:
                candidate = lines[index].strip()
                if (
                    not candidate
                    or candidate.startswith(("```", "|", ">"))
                    or _HEADING_RE.match(candidate)
                    or _BULLET_RE.match(candidate)
                    or _ORDERED_RE.match(candidate)
                ):
                    break
                paragraph.append(candidate)
                index += 1
            story.append(Paragraph(self._inline(" ".join(paragraph)), styles["body"]))

        return story

    @staticmethod
    def _ensure_title(markdown: str, title: str) -> str:
        text = (markdown or "").strip()
        heading = re.match(r"(?m)^#\s+(.+)$", text)
        if heading:
            return f"# {title}\n" + text[heading.end() :].lstrip()
        return f"# {title}\n\n{text}" if text else f"# {title}"

    # ------------------------------------------------------------------ public
    def to_markdown(
        self, *, title: str, markdown: str, meta: dict[str, str] | None = None
    ) -> ExportResult:
        text = self._ensure_title(markdown, title)
        if meta:
            header = "\n".join(f"> {key}: {value}" for key, value in meta.items())
            text = f"{text}\n\n{header}\n"
        filename = f"{safe_filename(title, fallback='ders-notu')}.md"
        return ExportResult(
            filename=filename,
            media_type="text/markdown; charset=utf-8",
            content=text.encode("utf-8"),
        )

    def to_pdf(
        self, *, title: str, markdown: str, meta: dict[str, str] | None = None
    ) -> ExportResult:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

        buffer = io.BytesIO()
        body_font, _, _ = self._resolve_fonts()
        try:
            document = SimpleDocTemplate(
                buffer,
                pagesize=A4,
                leftMargin=18 * mm,
                rightMargin=18 * mm,
                topMargin=18 * mm,
                bottomMargin=18 * mm,
                title=title,
                author="Offline Ders Notu",
                subject="Ders notu",
                creator="Offline Ders Notu",
            )
            styles = self._styles()
            story: list[Any] = []
            if meta:
                meta_line = " · ".join(f"{key}: {value}" for key, value in meta.items())
                story.append(Paragraph(self._inline(meta_line), styles["quote"]))
                story.append(Spacer(1, 6))
            story.extend(self._build_story(self._ensure_title(markdown, title), styles))

            def _footer(canvas: Any, doc: Any) -> None:
                canvas.saveState()
                canvas.setFont(body_font, 7.5)
                canvas.setFillGray(0.45)
                canvas.drawString(18 * mm, 10 * mm, title[:90])
                canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"sayfa {doc.page}")
                canvas.restoreState()

            document.build(story, onFirstPage=_footer, onLaterPages=_footer)
        except Exception as exc:
            raise ExportError(
                "PDF oluşturulamadı.", details={"error": str(exc)}
            ) from exc

        filename = f"{safe_filename(title, fallback='ders-notu')}.pdf"
        return ExportResult(
            filename=filename, media_type="application/pdf", content=buffer.getvalue()
        )
