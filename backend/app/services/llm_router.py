"""Hibrit LLM yönlendirici — bulut (ücretsiz katman) + otomatik yerel yedek.

Neden?
------
Proje %100 offline çalışabilmeli, ancak 8 GB'lık cihazlarda yerel model yavaş
kalıyor. ``LlmRouter`` ücretsiz bir bulut sağlayıcı (Gemini / Groq / OpenAI uyumlu)
varsa onu kullanır; bulut **hata verir, kotaya takılır ya da ağ yoksa** aynı istek
sessizce Ollama'ya düşer. Böylece tek bir kod yolu hem çevrimiçi hızından hem de
çevrimdışı garantiden yararlanır.

Modlar (``APP_LLM_MODE`` / ``PUT /api/settings/llm``)
----------------------------------------------------
* ``auto``    → bulut yapılandırılmışsa bulut, aksi/hatada offline (varsayılan)
* ``cloud``   → yalnızca bulut; anahtar yoksa anlaşılır hata (sessiz yedek yok)
* ``offline`` → yalnızca Ollama; hiçbir dış istek yapılmaz

Hangi arka ucun kullanıldığı ``current_route()`` ile okunur (SSE ``meta``/``done``
olayları ve not yanıtları bu bilgiyi istemciye taşır).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any

from ..core.config import Settings
from ..core.errors import AppError, UpstreamError
from .cloud_llm import CloudLlm
from .llm_service import OllamaLlm

logger = logging.getLogger(__name__)


@dataclass(slots=True, frozen=True)
class RouteInfo:
    """Tek bir çağrıda fiilen kullanılan arka ucun kimliği."""

    #: ``cloud`` veya ``offline``
    engine: str
    #: ``gemini`` / ``groq`` / ``openai`` / ``custom`` / ``ollama``
    provider: str
    model: str
    #: Buluttan yerel modele düşüldü mü?
    fallback_used: bool = False
    #: Düşüş nedeni (kullanıcıya gösterilebilir, sır içermez).
    fallback_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_route: ContextVar[RouteInfo | None] = ContextVar("llm_route", default=None)


def current_route() -> RouteInfo | None:
    """Bu görev bağlamında son LLM çağrısının rotası (yoksa ``None``)."""
    return _route.get()


def reset_route() -> None:
    """Rota bilgisini temizler (yeni bir sohbet turu başlarken)."""
    _route.set(None)


def _describe(exc: Exception) -> str:
    if isinstance(exc, AppError):
        return exc.message
    return str(exc) or exc.__class__.__name__


class LlmRouter:
    """``OllamaLlm`` arayüzünü birebir sunan bulut/offline yönlendirici."""

    def __init__(
        self,
        settings: Settings,
        *,
        offline: OllamaLlm | None = None,
        cloud: CloudLlm | None = None,
    ) -> None:
        self._settings = settings
        self._offline = offline or OllamaLlm(settings)
        self._cloud = cloud if cloud is not None else CloudLlm(settings)
        # Bağlam değişkeni istek bitince kaybolur; `/settings/llm/route` gibi
        # sonraki istekler için son rotayı örnek üzerinde de sakla.
        self._last_route: RouteInfo | None = None

    # ------------------------------------------------------------ properties
    @property
    def mode(self) -> str:
        return self._settings.llm_mode

    @property
    def cloud(self) -> CloudLlm:
        return self._cloud

    @property
    def offline(self) -> OllamaLlm:
        return self._offline

    @property
    def prefer_cloud(self) -> bool:
        """Bulut ilk tercih mi (mod ``offline`` değil ve yapılandırma tam)."""
        return self._settings.llm_mode != "offline" and self._settings.cloud_enabled

    @property
    def model(self) -> str:
        """Son çağrının modeli; çağrı yoksa tercih edilen arka ucun modeli."""
        return self.route_info().model

    def route_info(self) -> RouteInfo:
        """Son çağrının rotası; hiç çağrı yoksa tercihe göre varsayılan."""
        route = current_route() or self._last_route
        if route is not None:
            return route
        if self.prefer_cloud:
            return RouteInfo("cloud", self._cloud.provider, self._cloud.model)
        return RouteInfo("offline", "ollama", self._offline.model)

    def reset_last_route(self) -> None:
        """Kaydedilen son rotayı unut (ayar değişince eski motor rozeti kalmasın)."""
        self._last_route = None
        reset_route()

    # -------------------------------------------------------------- public API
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
        if not self.prefer_cloud:
            if self._settings.llm_mode == "cloud":
                raise self._not_configured()
            text = await self._offline.chat(
                messages,
                model=model,
                temperature=temperature,
                num_ctx=num_ctx,
                num_predict=num_predict,
                format=format,
            )
            self._record(RouteInfo("offline", "ollama", self._offline.model))
            return text

        try:
            text = await self._cloud.chat(
                messages,
                model=model,
                temperature=temperature,
                num_predict=num_predict,
                format=format,
            )
        except Exception as exc:  # buluttaki her hata yedeğe düşer (mod kararı aşağıda)
            reason = _describe(exc)
            if self._settings.llm_mode == "cloud":
                raise self._as_upstream(exc) from exc
            logger.warning(
                "Bulut LLM başarısız (%s): %s — yerel modele geçiliyor.",
                self._cloud.provider,
                reason,
            )
            text = await self._offline.chat(
                messages,
                model=model,
                temperature=temperature,
                num_ctx=num_ctx,
                num_predict=num_predict,
                format=format,
            )
            self._record(RouteInfo("offline", "ollama", self._offline.model, True, reason))
            return text

        self._record(RouteInfo("cloud", self._cloud.provider, self._cloud.model))
        return text

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        num_ctx: int | None = None,
        num_predict: int | None = None,
    ) -> AsyncIterator[str]:
        if not self.prefer_cloud:
            if self._settings.llm_mode == "cloud":
                raise self._not_configured()
            self._record(RouteInfo("offline", "ollama", self._offline.model))
            async for delta in self._offline.stream_chat(
                messages,
                model=model,
                temperature=temperature,
                num_ctx=num_ctx,
                num_predict=num_predict,
            ):
                yield delta
            return

        emitted = False
        try:
            async for delta in self._cloud.stream_chat(
                messages,
                model=model,
                temperature=temperature,
                num_predict=num_predict,
            ):
                emitted = True
                yield delta
        except Exception as exc:  # yedeğe düşüp düşmeyeceğine aşağıda karar verilir
            reason = _describe(exc)
            if self._settings.llm_mode == "cloud":
                raise self._as_upstream(exc) from exc
            if emitted:
                # Parçalar istemciye gitti; baştan akıtmak metni ikiye katlar.
                logger.warning("Bulut akışı yarıda kesildi (%s): %s", self._cloud.provider, reason)
                self._record(
                    RouteInfo("cloud", self._cloud.provider, self._cloud.model, True, reason)
                )
                raise self._as_upstream(exc) from exc
            logger.warning(
                "Bulut akışı başlamadı (%s): %s — yerel modele geçiliyor.",
                self._cloud.provider,
                reason,
            )
            self._record(RouteInfo("offline", "ollama", self._offline.model, True, reason))
            async for delta in self._offline.stream_chat(
                messages,
                model=model,
                temperature=temperature,
                num_ctx=num_ctx,
                num_predict=num_predict,
            ):
                yield delta
            return

        self._record(RouteInfo("cloud", self._cloud.provider, self._cloud.model))

    async def list_models(self) -> list[str]:
        """Yerel (Ollama) modeller — sağlık raporu bu listeyi kullanır."""
        return await self._offline.list_models()

    async def cloud_models(self) -> list[str]:
        """Bulut sağlayıcısının model listesi (yapılandırma yoksa boş)."""
        if not self._settings.cloud_enabled:
            return []
        try:
            return await self._cloud.list_models()
        except UpstreamError as exc:
            logger.info("Bulut model listesi alınamadı: %s", exc.message)
            return []

    async def ensure_ready(self) -> None:
        """Tercih edilen arka ucun kullanılabilir olduğunu doğrular."""
        if self.prefer_cloud or self._settings.llm_mode == "cloud":
            await self._cloud.ensure_ready()
            return
        await self._offline.ensure_ready()

    async def preload(self) -> None:
        """Bulut tercih ediliyorsa yerel modeli belleğe yüklemeye çalışmaz."""
        if self.prefer_cloud:
            logger.debug("Bulut modu etkin; yerel model ön yüklemesi atlandı.")
            return
        await self._offline.preload()

    async def ping(self) -> tuple[bool, str]:
        if self.prefer_cloud:
            return await self._cloud.ping()
        return await self._offline.ping()

    async def aclose(self) -> None:
        await self._cloud.aclose()
        await self._offline.aclose()

    # ---------------------------------------------------------------- internal
    def _record(self, info: RouteInfo) -> None:
        _route.set(info)
        self._last_route = info

    def _not_configured(self) -> UpstreamError:
        return UpstreamError(
            "Bulut LLM yapılandırılmadı; mod 'cloud' olduğu için yerel modele düşülmedi.",
            details={
                "mode": self._settings.llm_mode,
                "provider": self._settings.cloud_provider,
                "hint": "Ayarlar panelinden API anahtarı girin veya modu 'auto'/'offline' yapın.",
            },
        )

    @staticmethod
    def _as_upstream(exc: Exception) -> UpstreamError:
        """Beklenmeyen istisnaları tek biçimli 503 hatasına dönüştürür."""
        if isinstance(exc, UpstreamError):
            return exc
        if isinstance(exc, AppError):
            return UpstreamError(exc.message, details=exc.details)
        return UpstreamError(
            "Bulut LLM isteği tamamlanamadı.", details={"reason": _describe(exc)}
        )

