"""Akıllı Edge–Cloud yönlendirici (``smart`` mod) ve telemetri testleri.

Ağa çıkılmaz: bulut ve Ollama arka uçları ``FakeBackend`` ile değiştirilir.
Doğrulananlar: karmaşıklık sınıflandırması, yerel/bulut kararı, yedek geçiş,
telemetri sayaçları ve ``GET /api/settings/telemetry`` sözleşmesi.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.core.errors import UpstreamError
from app.services.llm_router import (
    DEFAULT_SMART_LOCAL_MAX_CHARS,
    LlmRouter,
    RouteInfo,
    RouteTelemetry,
    classify_complexity,
    reset_route,
)

SECRET = "sk-smart-1234567890"
SHORT_MESSAGES = [{"role": "user", "content": "Türev nedir?"}]
NOTE_SYSTEM = (
    "Sen ders notu üreten bir asistansın. Verilen bölümü Markdown ders notuna çevir."
)


class FakeBackend:
    """``OllamaLlm``/``CloudLlm`` yerine geçen, çağrıları sayan sahte arka uç."""

    def __init__(
        self,
        model: str,
        *,
        provider: str = "ollama",
        reply: str = "yanıt",
        tokens: tuple[str, ...] = ("parça-1 ", "parça-2"),
        error: Exception | None = None,
    ) -> None:
        self._model = model
        self.provider = provider
        self.reply = reply
        self.tokens = tokens
        self.error = error
        self.chat_calls = 0
        self.stream_calls = 0

    @property
    def model(self) -> str:
        return self._model

    async def chat(self, messages, **kwargs) -> str:
        self.chat_calls += 1
        if self.error is not None:
            raise self.error
        return self.reply

    async def stream_chat(self, messages, **kwargs):
        self.stream_calls += 1
        if self.error is not None:
            raise self.error
        for token in self.tokens:
            yield token

    async def list_models(self) -> list[str]:
        return ["model-a"]

    async def preload(self) -> None:
        return None

    async def ping(self) -> tuple[bool, str]:
        return True, "hazır"

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _clean_route() -> Iterator[None]:
    reset_route()
    yield
    reset_route()


def _router(settings, *, mode="smart", key=SECRET, offline=None, cloud=None):
    settings.update_llm_settings(
        llm_mode=mode,
        cloud_provider="gemini",
        cloud_api_key=key,
        cloud_model="",
        cloud_base_url="",
    )
    offline = offline or FakeBackend(
        "qwen2.5:3b", reply="yerel yanıt", tokens=("yerel-1 ", "yerel-2")
    )
    cloud = cloud or FakeBackend(
        "gemini-2.5-flash", provider="gemini", reply="bulut yanıtı", tokens=("bulut-1 ",)
    )
    return LlmRouter(settings, offline=offline, cloud=cloud), offline, cloud


# ------------------------------------------------------- karmaşıklık sınıflaması


def test_classify_short_question_stays_local() -> None:
    assert classify_complexity(SHORT_MESSAGES) == "local"


def test_classify_long_input_goes_cloud() -> None:
    long_messages = [{"role": "user", "content": "x" * DEFAULT_SMART_LOCAL_MAX_CHARS}]
    assert classify_complexity(long_messages) == "cloud"


def test_classify_uses_custom_threshold() -> None:
    messages = [{"role": "user", "content": "x" * 400}]
    assert classify_complexity(messages, threshold=300) == "cloud"
    assert classify_complexity(messages, threshold=900) == "local"


def test_classify_task_hint_forces_cloud_even_for_short_prompt() -> None:
    assert classify_complexity(SHORT_MESSAGES, "note") == "cloud"
    assert classify_complexity(SHORT_MESSAGES, "Feynman") == "cloud"
    # Bilinmeyen ipucu yönlendirmeyi değiştirmez.
    assert classify_complexity(SHORT_MESSAGES, "sohbet") == "local"


def test_classify_system_prompt_marks_heavy_synthesis() -> None:
    messages = [{"role": "system", "content": NOTE_SYSTEM}, *SHORT_MESSAGES]
    assert classify_complexity(messages) == "cloud"


def test_classify_ignores_question_text_markers() -> None:
    """Kısa bir sohbet sorusunda "sınav/quiz" geçmesi buluta taşımamalı."""
    messages = [{"role": "user", "content": "Sınavda quiz sorusu nasıl çıkar?"}]
    assert classify_complexity(messages) == "local"


# ----------------------------------------------------------------- yönlendirme


async def test_smart_mode_keeps_short_question_on_device(settings) -> None:
    router, offline, cloud = _router(settings)

    assert await router.chat(SHORT_MESSAGES) == "yerel yanıt"

    route = router.route_info()
    assert (route.engine, route.provider) == ("offline", "ollama")
    assert route.fallback_used is False
    assert "yerel" in route.policy
    assert offline.chat_calls == 1
    assert cloud.chat_calls == 0


async def test_smart_mode_sends_long_synthesis_to_cloud(settings) -> None:
    router, offline, cloud = _router(settings)
    long_messages = [{"role": "system", "content": NOTE_SYSTEM}]

    assert await router.chat(long_messages) == "bulut yanıtı"

    route = router.route_info()
    assert (route.engine, route.model) == ("cloud", "gemini-2.5-flash")
    assert "bulut" in route.policy
    assert cloud.chat_calls == 1
    assert offline.chat_calls == 0


async def test_smart_mode_falls_back_to_local_when_cloud_fails(settings) -> None:
    cloud = FakeBackend(
        "gemini-2.5-flash", provider="gemini", error=UpstreamError("429 kota aşıldı")
    )
    router, offline, _ = _router(settings, cloud=cloud)

    assert await router.chat([{"role": "system", "content": NOTE_SYSTEM}]) == "yerel yanıt"

    route = router.route_info()
    assert route.engine == "offline"
    assert route.fallback_used is True
    assert "kota" in route.fallback_reason
    assert "yedek" in route.policy
    assert offline.chat_calls == 1


async def test_smart_mode_without_key_runs_fully_offline(settings) -> None:
    router, offline, cloud = _router(settings, key="")

    assert router.decide_target(SHORT_MESSAGES) == "local"
    assert await router.chat(SHORT_MESSAGES) == "yerel yanıt"
    assert cloud.chat_calls == 0
    assert offline.chat_calls == 1


async def test_smart_mode_stream_short_question_uses_local(settings) -> None:
    router, offline, cloud = _router(settings)

    tokens = [token async for token in router.stream_chat(SHORT_MESSAGES)]

    assert tokens == ["yerel-1 ", "yerel-2"]
    assert offline.stream_calls == 1
    assert cloud.stream_calls == 0
    assert router.route_info().engine == "offline"


async def test_auto_mode_still_prefers_cloud_for_short_question(settings) -> None:
    """``smart`` dışındaki modların davranışı değişmemeli."""
    router, offline, cloud = _router(settings, mode="auto")

    assert await router.chat(SHORT_MESSAGES) == "bulut yanıtı"
    assert router.route_info().policy == ""
    assert offline.chat_calls == 0
    assert cloud.chat_calls == 1


# -------------------------------------------------------------------- telemetri


def test_telemetry_snapshot_ratios_and_latency() -> None:
    telemetry = RouteTelemetry()
    assert telemetry.snapshot()["local_ratio_pct"] == 0.0

    telemetry.record(RouteInfo("offline", "ollama", "qwen2.5:3b"), 100)
    telemetry.record(RouteInfo("offline", "ollama", "qwen2.5:3b"), 300)
    telemetry.record(RouteInfo("cloud", "gemini", "gemini-2.5-flash"), 900)
    telemetry.record(
        RouteInfo("offline", "ollama", "qwen2.5:3b", True, "kota", "smart: yedek"),
        500,
    )

    snapshot = telemetry.snapshot()
    assert snapshot["local_calls"] == 3
    assert snapshot["cloud_calls"] == 1
    assert snapshot["fallback_calls"] == 1
    assert snapshot["total_calls"] == 4
    assert snapshot["local_ratio_pct"] == 75.0
    assert snapshot["cloud_ratio_pct"] == 25.0
    assert snapshot["avg_local_ms"] == 300
    assert snapshot["avg_cloud_ms"] == 900
    assert snapshot["last_policy"] == "smart: yedek"

    telemetry.reset()
    assert telemetry.snapshot()["total_calls"] == 0


async def test_router_counts_calls_and_fallbacks(settings) -> None:
    cloud = FakeBackend(
        "gemini-2.5-flash", provider="gemini", error=UpstreamError("bağlantı yok")
    )
    router, _, _ = _router(settings, cloud=cloud)

    await router.chat(SHORT_MESSAGES)  # yerel
    await router.chat([{"role": "system", "content": NOTE_SYSTEM}])  # bulut → yedek

    snapshot = router.telemetry_snapshot()
    assert snapshot["local_calls"] == 2
    assert snapshot["cloud_calls"] == 0
    assert snapshot["fallback_calls"] == 1
    assert snapshot["local_ratio_pct"] == 100.0
    assert snapshot["mode"] == "smart"
    assert snapshot["cloud_enabled"] is True

    router.reset_telemetry()
    assert router.telemetry_snapshot()["total_calls"] == 0


def test_settings_telemetry_endpoint_reports_counters(settings, make_api) -> None:
    from app.deps import get_llm

    router, _, _ = _router(settings)
    router.telemetry.record(
        RouteInfo("offline", "ollama", "qwen2.5:3b", policy="smart: kısa istek → yerel"),
        240,
    )

    api = make_api({get_llm: lambda: router})
    response = api.client.get("/api/settings/telemetry")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["local_calls"] == 1
    assert payload["cloud_calls"] == 0
    assert payload["local_ratio_pct"] == 100.0
    assert payload["avg_local_ms"] == 240
    assert payload["mode"] == "smart"
    assert payload["cloud_enabled"] is True
    assert "cihazda" in payload["privacy_label"]
    assert SECRET not in response.text


def test_health_report_includes_telemetry(settings, make_api) -> None:
    """``/health`` telemetriyi de döndürür (Sistem Durumu kartı bunu gösterir).

    Sayaç doğrulaması ``/api/settings/telemetry`` testinde yapılır; burada
    raporun alanı gerçekten taşıdığı ve modun yansıtıldığı garanti edilir.
    """
    api = make_api()
    response = api.client.get("/health")

    assert response.status_code == 200, response.text
    payload = response.json()
    telemetry = payload["telemetry"]
    assert set(telemetry) >= {
        "local_calls",
        "cloud_calls",
        "fallback_calls",
        "local_ratio_pct",
        "avg_local_ms",
        "avg_cloud_ms",
        "mode",
    }
    assert telemetry["mode"] == settings.llm_mode
    assert telemetry["local_ratio_pct"] == 0.0
