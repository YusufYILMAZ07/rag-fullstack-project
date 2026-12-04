"""Hibrit LLM yönlendirici — bulut (ücretsiz katman) + otomatik yerel yedek.

Neden?
------
Proje %100 offline çalışabilmeli, ancak 8 GB'lık cihazlarda yerel model yavaş
kalıyor. ``LlmRouter`` ücretsiz bir bulut sağlayıcı (Gemini / Groq / OpenAI uyumlu)
varsa onu kullanır; bulut **hata verir, kotaya takılır ya da ağ yoksa** aynı istek
sessizce Ollama'ya düşer. Böylece tek bir kod yolu hem çevrimiçi hızından hem de
çevrimdışı garantiden yararlanır.

Modlar (``APP_LLM_MODE`` / ``PUT /api/settings/llm``)
-----------------------------------------------------
* ``smart``   → **Edge–Cloud yönlendirici**: kısa/basit soru-cevap (giriş
  ``smart_local_max_chars`` altında) internet olsa bile yerel Ollama'da kalır
  (sıfır maliyet, maksimum gizlilik); uzun not/Feynman/quiz/çoklu PDF sentezi
  bulut varsa buluta gider, bulut hata verirse otomatik yerele düşer.
* ``auto``    → bulut yapılandırılmışsa bulut, aksi/hatada offline (varsayılan)
* ``cloud``   → yalnızca bulut; anahtar yoksa anlaşılır hata (sessiz yedek yok)
* ``offline`` → yalnızca Ollama; hiçbir dış istek yapılmaz

Hangi arka ucun kullanıldığı ``current_route()`` ile okunur (SSE ``meta``/``done``
olayları ve not yanıtları bu bilgiyi istemciye taşır). Her çağrı ayrıca
``RouteTelemetry`` sayacına işlenir: yerel/bulut oranı, yedek sayısı ve ortalama
gecikmeler ``GET /api/settings/telemetry`` ile ``/health`` raporundan okunur.
"""

from __future__ import annotations

import logging
import time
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
    #: ``smart`` modda yönlendirme gerekçesi (ör. "smart: kısa istek → yerel").
    policy: str = ""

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


#: ``smart`` modda zorunlu olarak buluta giden görev ipuçları (büyük sentez).
_HEAVY_TASK_HINTS: frozenset[str] = frozenset(
    {"note", "notes", "feynman", "quiz", "study", "synthesis", "exam"}
)

#: Sistem isteminde geçtiğinde isteği "ağır sentez" sayan işaretler. Yalnızca
#: sistem mesajına bakılır: kullanıcı sorusunda "sınav" geçmesi kısa bir
#: soru-cevabı buluta taşımamalı.
_HEAVY_SYSTEM_MARKERS: tuple[str, ...] = (
    "ders notu",
    "feynman",
    "quiz",
    "flashcard",
    "flaş kart",
    "map-reduce",
    "ara özet",
)

#: ``classify_complexity`` için varsayılan yerel eşiği (``Settings`` ile geçersiz kılınır).
DEFAULT_SMART_LOCAL_MAX_CHARS = 3500


def _message_chars(messages: Sequence[Mapping[str, Any]]) -> int:
    """İstemin toplam giriş uzunluğu (tüm mesajların içerik karakterleri)."""
    return sum(len(str(message.get("content") or "")) for message in messages)


def _system_haystack(messages: Sequence[Mapping[str, Any]]) -> str:
    """Yalnızca sistem mesajlarının küçük harfe indirilmiş birleşimi."""
    parts = [
        str(message.get("content") or "")
        for message in messages
        if str(message.get("role") or "").lower() == "system"
    ]
    return " ".join(parts).casefold()


def classify_complexity(
    messages: Sequence[Mapping[str, Any]],
    task_hint: str | None = None,
    *,
    threshold: int = DEFAULT_SMART_LOCAL_MAX_CHARS,
) -> str:
    """``smart`` modda isteğin hangi motora gideceğini belirler.

    Kurallar (öncelik sırasıyla):

    1. ``task_hint`` ağır bir görevi işaret ediyorsa (``note``, ``feynman``,
       ``quiz`` …) → ``cloud``.
    2. Sistem istemi ağır sentez görevi içeriyorsa (not üretimi, ara özet) →
       ``cloud``; kısa bir soru-cevap bu kalıba girmez.
    3. Toplam giriş ``threshold`` karakterin altındaysa → ``local``
       (sıfır maliyet, veri cihazdan çıkmaz).
    4. Aksi hâlde → ``cloud`` (geniş bağlamlı sentez).
    """
    hint = (task_hint or "").strip().lower()
    if hint in _HEAVY_TASK_HINTS:
        return "cloud"
    haystack = _system_haystack(messages)
    if any(marker in haystack for marker in _HEAVY_SYSTEM_MARKERS):
        return "cloud"
    return "local" if _message_chars(messages) < threshold else "cloud"


@dataclass(slots=True)
class RouteTelemetry:
    """Edge–Cloud yönlendirmesinin süreç içi sayaçları (sır içermez).

    ``local_ratio_pct`` gizlilik/maliyet göstergesidir: yüksek oran, işlerin
    çoğunun cihazda kaldığını gösterir. Sayaçlar süreç ömrü boyunca birikir.
    """

    local_calls: int = 0
    cloud_calls: int = 0
    fallback_calls: int = 0
    local_ms_total: float = 0.0
    cloud_ms_total: float = 0.0
    last_engine: str = ""
    last_policy: str = ""

    def record(self, info: RouteInfo, elapsed_ms: float) -> None:
        """Tek çağrının sonucunu sayaca işler (motor + yedek durumu)."""
        elapsed = max(float(elapsed_ms), 0.0)
        if info.engine == "cloud":
            self.cloud_calls += 1
            self.cloud_ms_total += elapsed
        else:
            self.local_calls += 1
            self.local_ms_total += elapsed
        if info.fallback_used:
            self.fallback_calls += 1
        self.last_engine = info.engine
        self.last_policy = info.policy

    def snapshot(self) -> dict[str, Any]:
        """JSON'a hazır özet (oranlar yüzde, gecikmeler milisaniye)."""
        total = self.local_calls + self.cloud_calls
        local_ratio = round(100.0 * self.local_calls / total, 1) if total else 0.0
        return {
            "local_calls": self.local_calls,
            "cloud_calls": self.cloud_calls,
            "fallback_calls": self.fallback_calls,
            "total_calls": total,
            "local_ratio_pct": local_ratio,
            "cloud_ratio_pct": round(100.0 - local_ratio, 1) if total else 0.0,
            "avg_local_ms": (
                round(self.local_ms_total / self.local_calls) if self.local_calls else 0
            ),
            "avg_cloud_ms": (
                round(self.cloud_ms_total / self.cloud_calls) if self.cloud_calls else 0
            ),
            "last_engine": self.last_engine,
            "last_policy": self.last_policy,
        }

    def reset(self) -> None:
        """Sayaçları sıfırlar (testler ve elle teşhis için)."""
        for name in (
            "local_calls",
            "cloud_calls",
            "fallback_calls",
        ):
            setattr(self, name, 0)
        self.local_ms_total = 0.0
        self.cloud_ms_total = 0.0
        self.last_engine = ""
        self.last_policy = ""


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
        #: Yerel/bulut dağılımı, yedek sayısı ve ortalama gecikmeler.
        self.telemetry = RouteTelemetry()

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
    def decide_target(
        self, messages: Sequence[Mapping[str, Any]], task_hint: str | None = None
    ) -> str:
        """Bu isteğin hangi motora gideceğini söyler: ``local`` / ``cloud``.

        * ``cloud`` modunda yapılandırma eksikse anlaşılır hata (sessiz yedek yok).
        * ``offline`` modunda veya bulut yapılandırılmamışsa her zaman ``local``.
        * ``smart`` modunda :func:`classify_complexity` karar verir.
        * ``auto`` modunda bulut varsa ``cloud``.
        """
        settings = self._settings
        if settings.llm_mode == "cloud" and not settings.cloud_enabled:
            raise self._not_configured()
        if settings.llm_mode == "offline" or not settings.cloud_enabled:
            return "local"
        if settings.llm_mode == "smart":
            return classify_complexity(
                messages, task_hint, threshold=settings.smart_local_max_chars
            )
        return "cloud"

    def _policy_note(self, decision: str) -> str:
        """``smart`` modda yönlendirme gerekçesi (diğer modlarda boş)."""
        if self._settings.llm_mode != "smart":
            return ""
        if decision == "fallback":
            return "smart: bulut hatası → yerel yedek"
        if decision == "local":
            return "smart: kısa istek → yerel (gizlilik/maliyet)"
        return "smart: uzun sentez → bulut"

    async def chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        num_ctx: int | None = None,
        num_predict: int | None = None,
        format: str | None = None,
        task_hint: str | None = None,
    ) -> str:
        target = self.decide_target(messages, task_hint)
        if target == "local":
            started = time.perf_counter()
            text = await self._offline.chat(
                messages,
                model=model,
                temperature=temperature,
                num_ctx=num_ctx,
                num_predict=num_predict,
                format=format,
            )
            self._record(
                RouteInfo(
                    "offline",
                    "ollama",
                    self._offline.model,
                    policy=self._policy_note("local"),
                ),
                started,
            )
            return text

        started = time.perf_counter()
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
            fallback_started = time.perf_counter()
            text = await self._offline.chat(
                messages,
                model=model,
                temperature=temperature,
                num_ctx=num_ctx,
                num_predict=num_predict,
                format=format,
            )
            self._record(
                RouteInfo(
                    "offline",
                    "ollama",
                    self._offline.model,
                    True,
                    reason,
                    self._policy_note("fallback"),
                ),
                fallback_started,
            )
            return text

        self._record(
            RouteInfo(
                "cloud",
                self._cloud.provider,
                self._cloud.model,
                policy=self._policy_note("cloud"),
            ),
            started,
        )
        return text

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        num_ctx: int | None = None,
        num_predict: int | None = None,
        task_hint: str | None = None,
    ) -> AsyncIterator[str]:
        target = self.decide_target(messages, task_hint)
        if target == "local":
            started = time.perf_counter()
            async for delta in self._offline.stream_chat(
                messages,
                model=model,
                temperature=temperature,
                num_ctx=num_ctx,
                num_predict=num_predict,
            ):
                yield delta
            self._record(
                RouteInfo(
                    "offline",
                    "ollama",
                    self._offline.model,
                    policy=self._policy_note("local"),
                ),
                started,
            )
            return

        started = time.perf_counter()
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
                    RouteInfo(
                        "cloud",
                        self._cloud.provider,
                        self._cloud.model,
                        True,
                        reason,
                        self._policy_note("fallback"),
                    ),
                    started,
                )
                raise self._as_upstream(exc) from exc
            logger.warning(
                "Bulut akışı başlamadı (%s): %s — yerel modele geçiliyor.",
                self._cloud.provider,
                reason,
            )
            fallback_started = time.perf_counter()
            self._record(
                RouteInfo(
                    "offline",
                    "ollama",
                    self._offline.model,
                    True,
                    reason,
                    self._policy_note("fallback"),
                ),
                fallback_started,
            )
            async for delta in self._offline.stream_chat(
                messages,
                model=model,
                temperature=temperature,
                num_ctx=num_ctx,
                num_predict=num_predict,
            ):
                yield delta
            return

        self._record(
            RouteInfo(
                "cloud",
                self._cloud.provider,
                self._cloud.model,
                policy=self._policy_note("cloud"),
            ),
            started,
        )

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
    def _record(self, info: RouteInfo, started: float | None = None) -> None:
        """Rotayı bağlama/örneğe yazar ve telemetri sayacına işler."""
        _route.set(info)
        self._last_route = info
        elapsed_ms = (time.perf_counter() - started) * 1000 if started is not None else 0.0
        self.telemetry.record(info, elapsed_ms)

    def telemetry_snapshot(self) -> dict[str, Any]:
        """Yerel/bulut dağılımı özeti (``/api/settings/telemetry`` ve ``/health``)."""
        snapshot = self.telemetry.snapshot()
        snapshot["mode"] = self._settings.llm_mode
        snapshot["cloud_enabled"] = self._settings.cloud_enabled
        return snapshot

    def reset_telemetry(self) -> None:
        """Sayaçları sıfırlar (teşhis/ölçüm oturumları arasında)."""
        self.telemetry.reset()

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

