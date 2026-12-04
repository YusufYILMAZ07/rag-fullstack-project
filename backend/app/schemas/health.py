"""Offline sağlık raporu şemaları (``GET /health``)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from ..core.enums import ComponentState
from .common import ApiModel


class ComponentHealth(ApiModel):
    name: str
    state: ComponentState
    detail: str = ""
    latency_ms: float | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class ModelHealth(ApiModel):
    llm: str
    embedding: str
    embedding_dim: int
    num_ctx: int


class HealthReport(ApiModel):
    status: Literal["ok", "degraded", "down"]
    app: str
    version: str
    offline_only: bool = True
    checked_at: datetime
    models: ModelHealth
    components: list[ComponentHealth] = Field(default_factory=list)
    settings: dict[str, Any] = Field(default_factory=dict)
    #: Edge–Cloud yönlendirme sayacı (yerel/bulut oranı, yedek, gecikme).
    telemetry: dict[str, Any] = Field(default_factory=dict)
