"""Bulut LLM istemcisi — Gemini / Groq / OpenAI uyumlu uçlar (tek arayüz).

``OllamaLlm`` ile **aynı** yöntem imzalarını sunar (``chat``, ``stream_chat``,
``list_models``, ``ensure_ready``, ``preload``, ``ping``, ``aclose``); böylece
``LlmRouter`` iki arka ucu birbirinin yerine kullanabilir.

Sağlayıcı farkları
------------------
* ``gemini``: ``/models/{model}:generateContent`` (+ ``?alt=sse`` akışı), kimlik
  doğrulama ``x-goog-api-key`` başlığıyla; ``system`` mesajları
  ``systemInstruction`` alanına taşınır, ``assistant`` rolü ``model`` olur.
* ``groq`` / ``openai`` / ``custom``: OpenAI uyumlu ``/chat/completions``,
  kimlik doğrulama ``Authorization: Bearer``.

Dış istekler yalnızca ``cloud_enabled`` doğruysa yapılır; mod ``offline`` iken
``LlmRouter`` bu sınıfı hiç çağırmaz (bkz. ``llm_router.py``).
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import httpx

from ..core.config import Settings
from ..core.errors import UpstreamError
from ..core.http import get_http_client
from .llm_service import _normalize_messages

logger = logging.getLogger(__name__)

#: OpenAI uyumlu sağlayıcılar (``/chat/completions``).
_OPENAI_COMPATIBLE = frozenset({"groq", "openai", "custom"})

#: Sağlayıcı hata kodlarına eşlik eden anlaşılır ipuçları.
_STATUS_HINTS: dict[int, str] = {
    400: "İstek sağlayıcı tarafından reddedildi; model adını ve içerik uzunluğunu kontrol edin.",
    401: "API anahtarı geçersiz. Ayarlar panelinden anahtarı yenileyin.",
    403: "API anahtarının bu model için yetkisi yok.",
    404: "Model bulunamadı; bulut model adını kontrol edin.",
    413: "İçerik sağlayıcının bağlam sınırını aşıyor; daha küçük parçalarla deneyin.",
    429: "Bulut kotası/hız sınırı aşıldı; kısa bir süre sonra tekrar deneyin.",
    500: "Sağlayıcı geçici bir hata döndürdü.",
    502: "Sağlayıcı geçici bir hata döndürdü.",
    503: "Sağlayıcı geçici olarak kullanılamıyor.",
    504: "Sağlayıcı zaman aşımına uğradı.",
}


def _gemini_text(payload: Any) -> str:
    """Gemini yanıtındaki tüm metin parçalarını birleştirir."""
    if not isinstance(payload, dict):
        return ""
    parts_text: list[str] = []
    for candidate in payload.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        content = candidate.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        for part in parts or []:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts_text.append(part["text"])
    return "".join(parts_text)


def _openai_text(payload: Any) -> str:
    """OpenAI uyumlu ``choices[0].message.content`` alanını okur."""
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message")
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    return content if isinstance(content, str) else ""


def _openai_delta(payload: Any) -> str:
    """OpenAI uyumlu akış parçasındaki ``choices[0].delta.content`` alanı."""
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    delta = choices[0].get("delta")
    if not isinstance(delta, dict):
        return ""
    content = delta.get("content")
    return content if isinstance(content, str) else ""


class CloudLlm:
    """Bulut sohbet tamamlama istemcisi (paylaşılan HTTP bağlantısını kullanır)."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._client = client or get_http_client()

    # ------------------------------------------------------------------ public
    @property
    def provider(self) -> str:
        return self._settings.cloud_provider

    @property
    def model(self) -> str:
        return self._settings.cloud_model_name

    @property
    def configured(self) -> bool:
        return self._settings.cloud_enabled

    async def chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        num_ctx: int | None = None,  # arayüz uyumu: bulut API'si bu alanı kullanmaz
        num_predict: int | None = None,
        format: str | None = None,
    ) -> str:
        target = self._resolve_model(model)
        heat = self._heat(temperature)
        if self._is_gemini:
            payload = self._gemini_payload(
                messages, temperature=heat, num_predict=num_predict, fmt=format
            )
            data = await self._post_json(
                self._url(f"/models/{target}:generateContent"), payload
            )
            text = _gemini_text(data)
        else:
            payload = self._openai_payload(
                messages,
                model=target,
                temperature=heat,
                num_predict=num_predict,
                fmt=format,
                stream=False,
            )
            data = await self._post_json(self._url("/chat/completions"), payload)
            text = _openai_text(data)

        if not text.strip():
            raise UpstreamError(
                "Bulut model boş yanıt döndürdü.",
                details={"provider": self.provider, "model": target},
            )
        return text.strip()

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        num_ctx: int | None = None,  # arayüz uyumu: bulut API'si bu alanı kullanmaz
        num_predict: int | None = None,
    ) -> AsyncIterator[str]:
        target = self._resolve_model(model)
        heat = self._heat(temperature)
        if self._is_gemini:
            url = self._url(f"/models/{target}:streamGenerateContent?alt=sse")
            payload = self._gemini_payload(
                messages, temperature=heat, num_predict=num_predict
            )
        else:
            url = self._url("/chat/completions")
            payload = self._openai_payload(
                messages,
                model=target,
                temperature=heat,
                num_predict=num_predict,
                fmt=None,
                stream=True,
            )

        try:
            async with self._client.stream(
                "POST",
                url,
                json=payload,
                headers=self._headers(),
                timeout=httpx.Timeout(self._settings.cloud_timeout_seconds, connect=10.0),
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "ignore")
                    raise self._status_error(response.status_code, body)
                async for line in response.aiter_lines():
                    delta = self._parse_stream_line(line)
                    if delta:
                        yield delta
        except httpx.TransportError as exc:
            raise self._network_error() from exc

    async def list_models(self) -> list[str]:
        """Sağlayıcının sunduğu modelleri listeler (``/models``)."""
        try:
            response = await self._client.get(
                self._url("/models"),
                headers=self._headers(),
                timeout=self._settings.cloud_timeout_seconds,
            )
        except httpx.TransportError as exc:
            raise self._network_error() from exc
        if response.status_code >= 400:
            raise self._status_error(response.status_code, response.text)
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstreamError(
                "Bulut model listesi JSON değil.", details={"provider": self.provider}
            ) from exc
        if not isinstance(payload, dict):
            return []
        if self._is_gemini:
            return [
                str(item.get("name", "")).removeprefix("models/")
                for item in payload.get("data") or payload.get("models") or []
                if isinstance(item, dict) and item.get("name")
            ]
        return [
            str(item.get("id", ""))
            for item in payload.get("data") or []
            if isinstance(item, dict) and item.get("id")
        ]

    async def ensure_ready(self) -> None:
        """Yapılandırmanın eksiksiz olduğunu doğrular (ağ çağrısı yapmaz)."""
        if not self.configured:
            raise UpstreamError(
                "Bulut LLM yapılandırılmadı.",
                details={
                    "mode": self._settings.llm_mode,
                    "provider": self.provider,
                    "hint": "Ayarlar panelinden sağlayıcı + API anahtarı girin ya da "
                    "APP_LLM_MODE=offline ile yalnızca yerel modeli kullanın.",
                },
            )
        if not self.model:
            raise UpstreamError(
                "Bulut model adı boş.",
                details={"provider": self.provider, "hint": "Bulut model alanını doldurun."},
            )

    async def preload(self) -> None:
        """Bulut modelleri ön yükleme gerektirmez (arayüz uyumu için no-op)."""
        return None

    async def ping(self) -> tuple[bool, str]:
        if not self.configured:
            return False, "Bulut LLM kapalı (anahtar yok)"
        try:
            models = await self.list_models()
        except UpstreamError as exc:
            return False, exc.message
        return True, f"{self.provider} erişilebilir ({len(models)} model)"

    async def aclose(self) -> None:
        """Paylaşılan istemci kapanışta merkezî olarak kapatılır."""
        return None

    # ---------------------------------------------------------------- internal
    @property
    def _is_gemini(self) -> bool:
        return self.provider == "gemini"

    def _url(self, suffix: str) -> str:
        return f"{self._settings.cloud_url.rstrip('/')}{suffix}"

    def _resolve_model(self, override: str | None) -> str:
        """Çağrı bazlı model geçersiz kılmayı uygular (yerel Ollama modeli hariç)."""
        candidate = (override or "").strip()
        if candidate and candidate != self._settings.llm_model:
            return candidate
        model = self.model
        if not model:
            raise UpstreamError(
                "Bulut model adı tanımlı değil.",
                details={"provider": self.provider, "hint": "Ayarlar panelinden model seçin."},
            )
        return model

    def _heat(self, temperature: float | None) -> float:
        return self._settings.llm_temperature if temperature is None else float(temperature)

    def _headers(self) -> dict[str, str]:
        key = self._settings.cloud_api_key.strip()
        headers = {"Content-Type": "application/json"}
        if not key:
            return headers
        if self._is_gemini:
            headers["x-goog-api-key"] = key
        else:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _gemini_payload(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        temperature: float,
        num_predict: int | None,
        fmt: str | None = None,
    ) -> dict[str, Any]:
        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        for message in _normalize_messages(messages):
            if message["role"] == "system":
                system_parts.append(message["content"])
                continue
            role = "model" if message["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": message["content"]}]})

        generation: dict[str, Any] = {"temperature": temperature}
        if num_predict is not None:
            generation["maxOutputTokens"] = int(num_predict)
        if fmt == "json":
            generation["responseMimeType"] = "application/json"

        payload: dict[str, Any] = {"contents": contents, "generationConfig": generation}
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        return payload

    def _openai_payload(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str,
        temperature: float,
        num_predict: int | None,
        fmt: str | None,
        stream: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": _normalize_messages(messages),
            "temperature": temperature,
            "stream": stream,
        }
        if num_predict is not None:
            payload["max_tokens"] = int(num_predict)
        if fmt == "json":
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _parse_stream_line(self, raw: str) -> str:
        line = (raw or "").strip()
        if not line or line.startswith(":"):
            return ""
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line or line == "[DONE]":
            return ""
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            # SSE yorumları / kalp atışları sessizce yutulur.
            return ""
        if self._is_gemini:
            return _gemini_text(item)
        return _openai_delta(item)

    async def _post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post(
                url,
                json=payload,
                headers=self._headers(),
                timeout=self._settings.cloud_timeout_seconds,
            )
        except httpx.TransportError as exc:
            raise self._network_error() from exc
        if response.status_code >= 400:
            raise self._status_error(response.status_code, response.text)
        try:
            data = response.json()
        except ValueError as exc:
            raise UpstreamError(
                "Bulut LLM yanıtı JSON değil.",
                details={"provider": self.provider, "status": response.status_code},
            ) from exc
        if not isinstance(data, dict):
            raise UpstreamError(
                "Bulut LLM yanıtı beklenen biçimde değil.",
                details={"provider": self.provider},
            )
        return data

    def _network_error(self) -> UpstreamError:
        return UpstreamError(
            "Bulut LLM'e ulaşılamadı (ağ bağlantısı veya güvenlik duvarı).",
            details={
                "provider": self.provider,
                "hint": "İnternet bağlantısını doğrulayın; çevrimdışı çalışmak için "
                "modu 'offline' yapın.",
            },
        )

    def _status_error(self, status: int, body: str) -> UpstreamError:
        detail = _snippet(body)
        message = f"Bulut LLM hatası ({self.provider}, HTTP {status})."
        hint = _STATUS_HINTS.get(status)
        details: dict[str, Any] = {"provider": self.provider, "status": status}
        if hint:
            details["hint"] = hint
        if detail:
            details["response"] = detail
        return UpstreamError(message, details=details)


def _snippet(body: str, limit: int = 400) -> str:
    """Sağlayıcı yanıtından kısa bir hata özeti çıkarır (anahtar sızdırmaz)."""
    text = (body or "").strip()
    if not text:
        return ""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return text[:limit]
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if isinstance(message, str) and message.strip():
                return message.strip()[:limit]
        if isinstance(error, str) and error.strip():
            return error.strip()[:limit]
    return text[:limit]
