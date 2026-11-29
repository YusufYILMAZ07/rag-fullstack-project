"""Günlükleme yapılandırması (harici bağımlılık yok)."""

from __future__ import annotations

import logging
import sys

_CONFIGURED = False

#: Gürültülü kütüphaneleri kıs.
_NOISY_LOGGERS = (
    "httpx",
    "httpcore",
    "chromadb",
    "urllib3",
    "uvicorn.access",
    "asyncio",
)


def configure_logging(level: str = "INFO", *, force: bool = False) -> None:
    """Kök loglayıcıyı yapılandırır; tekrar çağrılarda etkisizdir."""
    global _CONFIGURED
    if _CONFIGURED and not force:
        return

    numeric_level = getattr(logging, str(level).upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%H:%M:%S",
        )
    )

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(numeric_level)

    for name in _NOISY_LOGGERS:
        logging.getLogger(name).setLevel(max(numeric_level, logging.WARNING))

    _CONFIGURED = True
