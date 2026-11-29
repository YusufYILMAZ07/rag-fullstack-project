"""Test yapılandırması.

Tüm testler geçici bir ``APP_DATA_DIR`` kullanır; gerçek ``data/`` klasörüne
(SQLite/Chroma) dokunulmaz. OCR testlerde kapalıdır (hızlı ve deterministik).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def isolated_data_dir(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    data_dir = tmp_path_factory.mktemp("app-data")
    os.environ["APP_DATA_DIR"] = str(data_dir)
    os.environ["APP_LOG_LEVEL"] = "WARNING"
    os.environ["APP_OCR_ENABLED"] = "false"

    from app.core.config import get_settings

    get_settings.cache_clear()
    yield data_dir
    get_settings.cache_clear()


@pytest.fixture()
def settings(isolated_data_dir: Path):
    from app.core.config import get_settings

    get_settings.cache_clear()
    return get_settings()
