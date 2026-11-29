"""Metin temizleme yardımcıları.

Üç sorunu çözer:

1. **Tire kırılmaları**: PDF satır sonlarında bölünen kelimeler ("öğ-\nrenme").
2. **Formül kopmaları**: operatörle biten satırların gereksiz yere ayrılması.
3. **Üstbilgi/altbilgi tekrarı**: her sayfada yinelenen başlık ve sayfa numaralarının
   parçalara sızıp getirimi kirletmesi.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from typing import Protocol

_WS_RE = re.compile(r"[ \t\u00a0\u2007\u202f]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_HYPHEN_BREAK_RE = re.compile(r"(\w)[\u00ad-]\n(\w)")
_FORMULA_BREAK_RE = re.compile(r"([=+\-−×÷*/<>≤≥≈])\n")
_PAGE_NUMBER_RE = re.compile(
    r"^\s*(?:sayfa|page|s\.)?\s*[-–—]?\s*\d{1,4}\s*[-–—]?\s*$", re.IGNORECASE
)


class PageLike(Protocol):
    """``strip_running_headers`` için gereken en küçük arayüz."""

    number: int
    text: str


def normalize_page_text(text: str) -> str:
    """Sayfa metnini güvenli biçimde normalize eder."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00ad", "")
    cleaned = _HYPHEN_BREAK_RE.sub(r"\1\2", cleaned)
    cleaned = _FORMULA_BREAK_RE.sub(r"\1 ", cleaned)
    cleaned = _WS_RE.sub(" ", cleaned)
    cleaned = _MULTI_NL_RE.sub("\n\n", cleaned)
    return "\n".join(line.strip() for line in cleaned.splitlines()).strip()


def looks_garbled(text: str) -> bool:
    """Metin çoğunlukla kontrol/özel karakterlerden oluşuyorsa ``True``.

    Böyle sayfalarda PyMuPDF'in ürettiği metin güvenilmez olur; OCR'a düşmek
    gerekir. Eşik: anlamsız karakter oranı > %25.
    """
    stripped = (text or "").strip()
    if not stripped:
        return True

    letters_and_digits = 0
    weird = 0
    for char in stripped:
        if char.isspace():
            continue
        if char == "\ufffd":
            weird += 1
            continue
        category = unicodedata.category(char)
        if category[0] in {"L", "N"}:
            letters_and_digits += 1
        elif category in {"Cc", "Cf", "Co", "Cn"}:
            weird += 1
        else:
            letters_and_digits += 0  # noktalama: nötr

    total = letters_and_digits + weird
    if total == 0 or letters_and_digits == 0:
        return True
    return weird / total > 0.25


def strip_running_headers(pages: Sequence[PageLike], threshold: float = 0.6) -> int:
    """Sayfaların çoğunda tekrar eden kısa satırları ve sayfa numaralarını siler.

    Dönen değer: kaldırılan satır sayısı. ``pages`` yerinde güncellenir.
    """
    removed = 0
    if not pages:
        return 0

    counts: Counter[str] = Counter()
    for page in pages:
        seen: set[str] = set()
        for line in page.text.splitlines():
            normalized = " ".join(line.split()).casefold()
            if not normalized or len(normalized) > 80 or normalized in seen:
                continue
            seen.add(normalized)
            counts[normalized] += 1

    min_pages = max(3, math.ceil(len(pages) * threshold))
    repeated = {line for line, count in counts.items() if count >= min_pages}

    for page in pages:
        kept: list[str] = []
        for line in page.text.splitlines():
            normalized = " ".join(line.split()).casefold()
            if normalized in repeated or _PAGE_NUMBER_RE.match(line):
                removed += 1
                continue
            kept.append(line)
        page.text = "\n".join(kept).strip()
    return removed


def word_count(text: str) -> int:
    return len([token for token in re.split(r"\s+", text or "") if token.strip()])
