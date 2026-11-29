"""Ollama üzerinden yerel embedding istemcisi (``bge-m3``, 1024 boyut).

Tasarım notları
---------------
* PyTorch/sentence-transformers yok: model Ollama sürecinde çalışır, biz yalnızca
  HTTP kullanırız (8 GB cihazda bellek ve kurulum maliyeti düşük kalır).
* Yeni ``/api/embed`` ucu toplu (batch) giriş destekler; eski Ollama sürümleri
  için ``/api/embeddings`` ucuna geri düşülür.
* Vektörler L2 normalize edilir → kosinüs benzerliği sıralaması korunur.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
from collections.abc import Sequence

import httpx

from ..core.config import Settings
from ..core.errors import UpstreamError
from ..core.http import get_http_client
from ..services.ollama import list_models, model_matches

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class _EndpointMissingError(Exception):
    """Ollama sürümü ``/api/embed`` ucunu desteklemiyor."""


def _normalize(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return list(vector)
    return [value / norm for value in vector]


class OllamaEmbedder:
    """Yerel embedding üretici (tek örnek, paylaşılan HTTP istemcisi)."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client or get_http_client()

    @property
    def model(self) -> str:
        return self._settings.embedding_model

    # ------------------------------------------------------------------ public
    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Metinleri toplu olarak vektörleştirir."""
        cleaned = [text.strip() for text in texts]
        if not cleaned:
            return []
        if any(not text for text in cleaned):
            raise UpstreamError("Boş metin için embedding üretilemez")

        vectors: list[list[float]] = []
        batch_size = max(1, self._settings.embedding_batch_size)
        for start in range(0, len(cleaned), batch_size):
            batch = cleaned[start : start + batch_size]
            vectors.extend(await self._embed_batch(batch))
            logger.debug(
                "Embedding ilerlemesi: %d/%d",
                min(start + batch_size, len(cleaned)),
                len(cleaned),
            )
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        query = (text or "").strip()
        if not query:
            raise UpstreamError("Boş sorgu için embedding üretilemez")
        return (await self._embed_batch([query]))[0]

    async def installed_models(self) -> list[str]:
        return await list_models(self._settings, self._client)

    async def model_installed(self) -> bool:
        installed = await self.installed_models()
        return any(model_matches(name, self.model) for name in installed)

    # ----------------------------------------------------------------- internal
    async def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        payload: dict[str, object] = {
            "model": self.model,
            "input": texts,
            "truncate": True,
            "keep_alive": self._settings.embed_keep_alive,
        }
        try:
            data = await self._post("/api/embed", payload)
            vectors = data.get("embeddings")
        except _EndpointMissingError:
            logger.debug("/api/embed yok; /api/embeddings ucuna geri düşülüyor")
            vectors = []
            for text in texts:
                legacy = await self._post(
                    "/api/embeddings",
                    {
                        "model": self.model,
                        "prompt": text,
                        "keep_alive": self._settings.embed_keep_alive,
                    },
                )
                vectors.append(legacy.get("embedding"))

        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise UpstreamError(
                "Embedding yanıtı beklenen sayıda vektör içermiyor.",
                details={"expected": len(texts)},
            )

        normalized: list[list[float]] = []
        for vector in vectors:
            if not isinstance(vector, list) or not vector:
                raise UpstreamError("Embedding yanıtında geçersiz vektör var.")
            if len(vector) != self._settings.embedding_dim:
                raise UpstreamError(
                    f"Embedding boyutu {len(vector)}, beklenen {self._settings.embedding_dim}. "
                    "APP_EMBEDDING_MODEL / APP_EMBEDDING_DIM ayarlarını kontrol edin.",
                    details={"model": self.model},
                )
            normalized.append(_normalize([float(value) for value in vector]))
        return normalized

    async def _post(self, path: str, payload: dict[str, object]) -> dict[str, object]:
        url = f"{self._settings.ollama_url}{path}"
        last_error: Exception | None = None

        for attempt in range(3):
            try:
                response = await self._client.post(
                    url, json=payload, timeout=self._settings.embedding_timeout
                )
            except httpx.TransportError as exc:
                last_error = exc
                await asyncio.sleep(0.5 * (attempt + 1) + random.random() * 0.2)
                continue

            if response.status_code == 404:
                message = ""
                try:
                    body = response.json()
                    if isinstance(body, dict):
                        message = str(body.get("error", ""))
                except ValueError:  # pragma: no cover - gövde JSON değil
                    message = ""
                if "not found" in message.lower() or "pull" in message.lower():
                    raise UpstreamError(
                        f"Embedding modeli kurulu değil: {self.model}",
                        details={"hint": f"`ollama pull {self.model}`"},
                    )
                raise _EndpointMissingError(path)

            if response.status_code in _RETRYABLE_STATUS and attempt < 2:
                last_error = UpstreamError(f"Ollama {response.status_code} döndürdü: {path}")
                await asyncio.sleep(0.6 * (attempt + 1))
                continue

            if response.status_code >= 400:
                raise UpstreamError(
                    f"Embedding isteği başarısız ({response.status_code}).",
                    details={"path": path, "body": response.text[:300]},
                )

            try:
                data = response.json()
            except ValueError as exc:  # pragma: no cover - bozuk yanıt
                raise UpstreamError("Embedding yanıtı JSON değil.") from exc
            if not isinstance(data, dict):
                raise UpstreamError("Embedding yanıtı beklenen biçimde değil.")
            return data

        raise UpstreamError(
            "Yerel embedding servisi (Ollama) yanıt vermedi.",
            details={"model": self.model, "error": str(last_error)},
        )
