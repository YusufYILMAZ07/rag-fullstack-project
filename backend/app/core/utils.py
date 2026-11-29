"""Ortak yardımcılar (kimlik, tarih, dosya adı, güvenli JSON çıkarma)."""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from datetime import UTC, datetime
from typing import Any

_WS_RE = re.compile(r"\s+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*|\s*```$", re.MULTILINE)


def utcnow() -> datetime:
    """Saat dilimi bilinçli UTC zaman damgası."""
    return datetime.now(UTC)


def new_id() -> str:
    return uuid.uuid4().hex


def compact_ws(text: str) -> str:
    """Tüm boşluk dizilerini tek boşluğa indirger."""
    return _WS_RE.sub(" ", text or "").strip()


def truncate(text: str, limit: int, *, suffix: str = "…") -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    if limit <= len(suffix):
        return text[:limit]
    return text[: limit - len(suffix)].rstrip() + suffix


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def safe_filename(name: str, *, fallback: str = "belge.pdf", max_length: int = 120) -> str:
    """Yol ayırıcılarını ve kontrol karakterlerini temizler (dizin kaçışını engeller)."""
    candidate = unicodedata.normalize("NFC", name or "").strip()
    candidate = candidate.replace("\\", "/").split("/")[-1]
    candidate = _CONTROL_RE.sub("", candidate).strip(" .")
    if not candidate:
        return fallback
    if len(candidate) > max_length:
        stem, dot, ext = candidate.rpartition(".")
        if dot and len(ext) <= 8:
            candidate = stem[: max_length - len(ext) - 1] + "." + ext
        else:
            candidate = candidate[:max_length]
    return candidate or fallback


def strip_code_fences(text: str) -> str:
    """```dil ... ``` sarmalını kaldırır (LLM çıktıları için)."""
    stripped = (text or "").strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if len(lines) >= 2 and lines[-1].strip().startswith("```"):
        return "\n".join(lines[1:-1]).strip()
    return stripped.removeprefix("```").strip()


def extract_json_object(text: str) -> dict[str, Any]:
    """LLM yanıtından ilk geçerli JSON nesnesini çıkarır.

    ```json ... ``` sarmalı, baştaki/sondaki açıklamalar ve süslü parantez
    dengesizlikleri tolere edilir; bulunamazsa ``ValueError`` yükseltilir.
    """
    raw = strip_code_fences(text or "")
    if not raw:
        raise ValueError("Boş yanıt: JSON bulunamadı")

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        return parsed

    start = raw.find("{")
    if start == -1:
        raise ValueError("Yanıtta JSON nesnesi yok")

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(raw)):
        char = raw[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                snippet = raw[start : index + 1]
                try:
                    candidate = json.loads(snippet)
                except json.JSONDecodeError as exc:  # pragma: no cover - bozuk yanıt
                    raise ValueError(f"JSON çözümlenemedi: {exc}") from exc
                if isinstance(candidate, dict):
                    return candidate
                raise ValueError("JSON nesnesi bekleniyordu")
    raise ValueError("Yanıtta dengeli bir JSON nesnesi bulunamadı")


def humanize_chars(count: int) -> str:
    if count < 1000:
        return f"{count} karakter"
    return f"{count / 1000:.1f} bin karakter"
