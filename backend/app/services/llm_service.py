"""Ollama üzerinden yerel LLM istemcisi (varsayılan ``qwen2.5:3b``).

Önemli noktalar
---------------
* Model **import anında yüklenmez**; yükleme Ollama sürecine aittir ve istek
  anında gerçekleşir (``lifespan`` içinde isteğe bağlı ön yükleme vardır).
* 8 GB cihazlarda eşzamanlı üretim sayısı semafor ile 1'e sınırlanır.
* ``stream_chat`` NDJSON satırlarını ayrıştırıp SSE için token akışı verir.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import httpx

from ..core.config import Settings
from ..core.errors import UpstreamError
from ..core.http import get_http_client
from .ollama import clear_model_cache, list_models, resolve_model

logger = logging.getLogger(__name__)

_VALID_ROLES = {"system", "user", "assistant"}


def _normalize_messages(
    messages: Sequence[Mapping[str, Any]],
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for message in messages:
        role = str(message.get("role") or "user").lower()
        content = str(message.get("content") or "")
        if role not in _VALID_ROLES:
            role = "user"
        if content.strip():
            normalized.append({"role": role, "content": content})
    if not normalized:
        raise UpstreamError("LLM'e gönderilecek mesaj bulunamadı.")
    return normalized


class OllamaLlm:
    """Sohbet tamamlama istemcisi (tek örnek, paylaşılan HTTP bağlantısı)."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client or get_http_client()
        self._semaphore = asyncio.Semaphore(settings.llm_max_concurrency)

    @property
    def model(self) -> str:
        return self._settings.llm_model

    # ------------------------------------------------------------------ public
    async def chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        num_ctx: int | None = None,
        num_predict: int | None = None,
        format: str | None = None,
    ) -> str:
        payload = self._payload(
            messages,
            model=model,
            temperature=temperature,
            num_ctx=num_ctx,
            num_predict=num_predict,
        )
        payload["stream"] = False
        if format:
            payload["format"] = format

        async with self._semaphore:
            data = await self._request(
                "/api/chat", payload, total_timeout=self._settings.llm_request_timeout
            )

        message = data.get("message")
        content = str(message.get("content", "")) if isinstance(message, dict) else ""
        if not content.strip():
            raise UpstreamError(
                "Yerel model boş yanıt döndürdü.", details={"model": payload.get("model")}
            )
        return content.strip()

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        num_ctx: int | None = None,
        num_predict: int | None = None,
    ) -> AsyncIterator[str]:
        payload = self._payload(
            messages,
            model=model,
            temperature=temperature,
            num_ctx=num_ctx,
            num_predict=num_predict,
        )
        payload["stream"] = True

        async with self._semaphore:
            async for delta in self._stream("/api/chat", payload):
                yield delta

    async def list_models(self) -> list[str]:
        return await list_models(self._settings, self._client)

    async def ensure_ready(self) -> None:
        """Seçili modelin kurulu olduğunu doğrular; değilse anlaşılır hata verir."""
        installed = await self.list_models()
        if resolve_model(installed, self.model) is None:
            # Kullanıcı `ollama pull` sonrası anında tekrar deneyebilsin.
            clear_model_cache()
            raise UpstreamError(
                f"Yerel LLM kurulu değil: {self.model}",
                details={
                    "installed": installed,
                    "hint": f"Terminalde `ollama pull {self.model}` komutunu çalıştırın.",
                },
            )

    async def preload(self) -> None:
        """Modeli belleğe önceden yükler (``keep_alive`` süresince kalır)."""
        payload: dict[str, Any] = {
            "model": self.model,
            "keep_alive": self._settings.llm_keep_alive,
            "stream": False,
        }
        try:
            await self._request("/api/generate", payload, total_timeout=180)
            logger.info("Model ön yüklendi: %s", self.model)
        except UpstreamError as exc:
            logger.warning("Model ön yükleme başarısız (%s): %s", self.model, exc.message)

    async def ping(self) -> tuple[bool, str]:
        try:
            models = await self.list_models()
        except UpstreamError as exc:
            return False, exc.message
        if not models:
            return True, "Ollama çalışıyor, kurulu model yok"
        return True, f"Ollama çalışıyor ({len(models)} model)"

    async def aclose(self) -> None:
        """Paylaşılan istemci uygulama kapanışında kapatılır; burada iş yok."""
        return None

    # ----------------------------------------------------------------- internal
    def _payload(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None,
        temperature: float | None,
        num_ctx: int | None,
        num_predict: int | None,
    ) -> dict[str, Any]:
        options: dict[str, Any] = {
            "temperature": (
                temperature if temperature is not None else self._settings.llm_temperature
            ),
            "num_ctx": num_ctx or self._settings.llm_num_ctx,
        }
        if num_predict is not None:
            options["num_predict"] = num_predict
        return {
            "model": model or self.model,
            "messages": _normalize_messages(messages),
            "options": options,
            "keep_alive": self._settings.llm_keep_alive,
        }

    async def _request(
        self, path: str, payload: dict[str, Any], *, total_timeout: float
    ) -> dict[str, Any]:
        url = f"{self._settings.ollama_url}{path}"
        try:
            response = await self._client.post(url, json=payload, timeout=total_timeout)
        except httpx.TimeoutException as exc:
            # Zaman aşımı, bağlantı reddinden farklıdır: Ollama ayakta ama model
            # isteği bitiremiyor (8 GB cihazda 600 sn'lik sınır aşılabilir).
            # Kullanıcıya "sunucu kapalı" demek yanlış yönlendirir; küçük sayfa
            # aralığı veya bulut motoru önerilir.
            raise UpstreamError(
                "Yerel LLM yanıt süresi doldu (zaman aşımı). "
                "Daha küçük sayfa aralığı seçin veya Bulut LLM'i etkinleştirin.",
                details={
                    "timeout_seconds": total_timeout,
                    "model": payload.get("model"),
                    "hint": "Ayarlar → AI Motoru → Akıllı/Hibrit mod ile bulut "
                    "motorunu etkinleştirin ya da sayfa aralığını daraltın.",
                },
            ) from exc
        except httpx.TransportError as exc:
            raise UpstreamError(
                "Yerel LLM servisine (Ollama) ulaşılamadı.",
                details={"hint": "Terminalde `ollama serve` komutunu çalıştırın."},
            ) from exc

        if response.status_code == 404:
            raise self._missing_model_error(payload.get("model"), response.text)
        if response.status_code >= 400:
            raise UpstreamError(
                f"LLM isteği başarısız ({response.status_code}).",
                details={"body": response.text[:400]},
            )

        try:
            data = response.json()
        except ValueError as exc:  # pragma: no cover - bozuk yanıt
            raise UpstreamError("LLM yanıtı JSON değil.") from exc
        if not isinstance(data, dict):
            raise UpstreamError("LLM yanıtı beklenen biçimde değil.")
        if data.get("error"):
            raise UpstreamError(str(data["error"]))
        return data

    async def _stream(self, path: str, payload: dict[str, Any]) -> AsyncIterator[str]:
        url = f"{self._settings.ollama_url}{path}"
        try:
            async with self._client.stream(
                "POST", url, json=payload, timeout=httpx.Timeout(None, connect=10.0)
            ) as response:
                if response.status_code == 404:
                    body = (await response.aread()).decode("utf-8", "ignore")
                    raise self._missing_model_error(payload.get("model"), body)
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "ignore")
                    raise UpstreamError(
                        f"LLM akışı başarısız ({response.status_code}).",
                        details={"body": body[:400]},
                    )

                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:  # pragma: no cover - kısmi satır
                        continue
                    if not isinstance(item, dict):
                        continue
                    if item.get("error"):
                        raise UpstreamError(str(item["error"]))
                    message = item.get("message")
                    delta = message.get("content", "") if isinstance(message, dict) else ""
                    if delta:
                        yield str(delta)
                    if item.get("done"):
                        break
        except httpx.TransportError as exc:
            raise UpstreamError(
                "LLM akışı sırasında bağlantı koptu.",
                details={"hint": "Ollama servisinin çalıştığını doğrulayın."},
            ) from exc

    @staticmethod
    def _missing_model_error(model: Any, body: str) -> UpstreamError:
        name = str(model or "")
        return UpstreamError(
            f"Model kurulu değil veya erişilemiyor: {name or 'bilinmiyor'}",
            details={
                "hint": f"Terminalde `ollama pull {name}` komutunu çalıştırın.",
                "body": (body or "")[:300],
            },
        )
