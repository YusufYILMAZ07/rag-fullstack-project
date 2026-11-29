"""Yerel OCR köprüsü: ``rapidocr-onnxruntime`` (pip-only, sistem bağımlılığı yok).

Taranmış sayfalarda PyMuPDF boş metin döndürür. Bu modül yalnızca gerektiğinde
(ilk OCR isteğinde) modeli yükler; ``import`` anında ONNX oturumu açılmaz.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

_ENGINE: RapidOcrEngine | None = None
_ENGINE_LOCK = threading.Lock()


def module_available() -> bool:
    """``rapidocr_onnxruntime`` kurulu mu? (model yüklemeden, hızlı kontrol)"""
    try:
        return importlib.util.find_spec("rapidocr_onnxruntime") is not None
    except (ImportError, ValueError):  # pragma: no cover
        return False


def _extract_texts(result: Any) -> list[str]:
    """RapidOCR farklı sürümlerinin dönüş biçimlerini tek listeye indirger."""
    if result is None:
        return []

    txts = getattr(result, "txts", None)
    if txts is not None:
        return [str(item) for item in txts if str(item).strip()]

    if (
        isinstance(result, tuple | list)
        and len(result) == 3
        and isinstance(result[1], list | tuple)
    ):
        return [str(item) for item in result[1] if str(item).strip()]

    if isinstance(result, list):
        texts: list[str] = []
        for item in result:
            if isinstance(item, tuple | list) and len(item) >= 2:
                texts.append(str(item[1]))
            elif getattr(item, "txt", None):
                texts.append(str(item.txt))
        return [text for text in texts if text.strip()]

    return []


class RapidOcrEngine:
    """Tembel yüklenen, süreç içinde tek RapidOCR örneği."""

    def __init__(self) -> None:
        self._reader: Any = None
        self._load_error: str | None = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return self._reader is not None

    @property
    def load_error(self) -> str | None:
        return self._load_error

    def _ensure_loaded(self) -> None:
        if self._reader is not None or self._load_error is not None:
            return
        with self._lock:
            if self._reader is not None or self._load_error is not None:
                return
            try:
                from rapidocr_onnxruntime import RapidOCR  # ağır import: bilinçli olarak tembel

                self._reader = RapidOCR()
                logger.info("rapidocr-onnxruntime motoru yüklendi")
            except Exception as exc:  # pragma: no cover - ortam hatası
                self._load_error = str(exc)
                logger.warning("OCR motoru yüklenemedi: %s", exc)

    def recognize(self, image: bytes) -> str:
        """PNG/JPEG baytlarından satır bazlı metin üretir."""
        self._ensure_loaded()
        if self._reader is None:
            return ""
        try:
            result = self._reader(image)
        except Exception:  # pragma: no cover - OCR hatası sayfayı düşürmesin
            logger.warning("OCR çağrısı başarısız", exc_info=True)
            return ""
        return "\n".join(_extract_texts(result))


def get_engine() -> RapidOcrEngine:
    """Süreç içinde tek motor (thread-safe)."""
    global _ENGINE
    if _ENGINE is None:
        with _ENGINE_LOCK:
            if _ENGINE is None:
                _ENGINE = RapidOcrEngine()
    return _ENGINE


def reset_engine() -> None:
    """Testlerde motoru sıfırlar."""
    global _ENGINE
    with _ENGINE_LOCK:
        _ENGINE = None
