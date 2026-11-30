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


def _to_confidence(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract_pairs(result: Any) -> list[tuple[str, float | None]]:
    """RapidOCR farklı sürümlerinin dönüş biçimlerini (metin, güven) çiftlerine indirger."""
    if result is None:
        return []

    txts = getattr(result, "txts", None)
    if txts is not None:
        scores = getattr(result, "scores", None)
        score_list = list(scores) if scores is not None else []
        return [
            (str(text), _to_confidence(score_list[index]) if index < len(score_list) else None)
            for index, text in enumerate(txts)
        ]

    if (
        isinstance(result, tuple | list)
        and len(result) == 3
        and isinstance(result[1], list | tuple)
    ):
        texts = result[1]
        scores = result[2] if isinstance(result[2], list | tuple) else []
        return [
            (str(text), _to_confidence(scores[index]) if index < len(scores) else None)
            for index, text in enumerate(texts)
        ]

    if isinstance(result, list):
        pairs: list[tuple[str, float | None]] = []
        for item in result:
            if isinstance(item, tuple | list) and len(item) >= 2:
                confidence = _to_confidence(item[2]) if len(item) >= 3 else None
                pairs.append((str(item[1]), confidence))
            elif getattr(item, "txt", None):
                pairs.append((str(item.txt), _to_confidence(getattr(item, "score", None))))
        return pairs

    return []


def _extract_texts(result: Any, *, min_confidence: float = 0.35) -> list[str]:
    """Sonuçtan metinleri çıkarır; güveni eşiğin altında kalan satırları atar."""
    texts: list[str] = []
    for text, confidence in _extract_pairs(result):
        cleaned = str(text).strip()
        if not cleaned:
            continue
        if confidence is not None and confidence < min_confidence:
            continue
        texts.append(str(text))
    return texts


class RapidOcrEngine:
    """Tembel yüklenen, süreç içinde tek RapidOCR örneği."""

    def __init__(self, *, min_confidence: float = 0.35) -> None:
        self._reader: Any = None
        self._load_error: str | None = None
        self._lock = threading.Lock()
        self.min_confidence = min_confidence

    @property
    def available(self) -> bool:
        """Motor kullanılabilir mi?

        Daha önce yükleme denenip başarısız olduysa ``False``; aksi hâlde paket
        **kurulabilir/import edilebilir** olduğu sürece ``True`` döner. Böylece
        model henüz yüklenmemiş olsa bile yetenek raporu yanlışlıkla ``False``
        demez.
        """
        if self._reader is not None:
            return True
        if self._load_error is not None:
            return False
        return module_available()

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

    def recognize(self, image: bytes, *, min_confidence: float | None = None) -> str:
        """PNG/JPEG baytlarından satır bazlı metin üretir.

        ``min_confidence`` verilmezse motorun varsayılanı kullanılır; güven
        değeri düşük satırlar (OCR gürültüsü) metne hiç karışmaz.
        """
        self._ensure_loaded()
        if self._reader is None:
            return ""
        try:
            result = self._reader(image)
        except Exception:  # pragma: no cover - OCR hatası sayfayı düşürmesin
            logger.warning("OCR çağrısı başarısız", exc_info=True)
            return ""
        threshold = self.min_confidence if min_confidence is None else min_confidence
        return "\n".join(_extract_texts(result, min_confidence=threshold))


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
