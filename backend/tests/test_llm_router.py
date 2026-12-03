"""Hibrit LLM yönlendiricisi (``LlmRouter``) ve kalıcı LLM ayarları testleri.

Ağa çıkılmaz: bulut ve Ollama arka uçları ``FakeBackend`` ile değiştirilir; böylece
``auto``/``cloud``/``offline`` modlarının yedekleme kararları deterministik doğrulanır.
"""

from __future__ import annotations

import json
import stat
from collections.abc import Iterator

import pytest

from app.core.config import Settings
from app.core.errors import UpstreamError
from app.services.llm_router import LlmRouter, current_route, reset_route
from app.services.llm_settings import (
    apply_llm_settings,
    env_overrides,
    load_llm_settings,
    mask_api_key,
    public_llm_settings,
    reset_llm_settings,
    save_llm_settings,
)

MESSAGES = [{"role": "user", "content": "Türev nedir?"}]
SECRET = "gsk-gizli-anahtar-1234"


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
        fail_after_tokens: int | None = None,
    ) -> None:
        self._model = model
        self.provider = provider
        self.reply = reply
        self.tokens = tokens
        self.error = error
        self.fail_after_tokens = fail_after_tokens
        self.chat_calls = 0
        self.stream_calls = 0
        self.models_calls = 0
        self.preload_calls = 0
        self.ping_calls = 0
        self.closed = 0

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
        if self.fail_after_tokens is None:
            if self.error is not None:
                raise self.error
            for token in self.tokens:
                yield token
            return
        for index in range(self.fail_after_tokens):
            yield f"parça-{index} "
        raise self.error or UpstreamError("akış koptu")

    async def list_models(self) -> list[str]:
        self.models_calls += 1
        if self.error is not None:
            raise self.error
        return ["model-a", "model-b"]

    async def preload(self) -> None:
        self.preload_calls += 1

    async def ping(self) -> tuple[bool, str]:
        self.ping_calls += 1
        return True, "hazır"

    async def aclose(self) -> None:
        self.closed += 1


@pytest.fixture(autouse=True)
def _clean_route() -> Iterator[None]:
    """Rota bilgisi contextvar'da tutulur; testler arasında sızmasın."""
    reset_route()
    yield
    reset_route()


def _router(settings, *, mode="auto", key=SECRET, offline=None, cloud=None):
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


# --------------------------------------------------------------- yönlendirme


async def test_offline_mode_never_touches_cloud(settings) -> None:
    router, _, cloud = _router(settings, mode="offline")

    assert router.prefer_cloud is False
    assert await router.chat(MESSAGES) == "yerel yanıt"
    route = router.route_info()
    assert (route.engine, route.provider, route.model) == ("offline", "ollama", "qwen2.5:3b")
    assert route.fallback_used is False
    assert cloud.chat_calls == 0


async def test_auto_mode_prefers_cloud(settings) -> None:
    router, offline, cloud = _router(settings)

    assert await router.chat(MESSAGES) == "bulut yanıtı"
    route = current_route()
    assert route is not None
    assert (route.engine, route.provider, route.model) == ("cloud", "gemini", "gemini-2.5-flash")
    assert route.fallback_used is False
    assert router.model == "gemini-2.5-flash"
    assert offline.chat_calls == 0
    assert cloud.chat_calls == 1


async def test_auto_mode_falls_back_to_offline_on_cloud_error(settings) -> None:
    cloud = FakeBackend(
        "gemini-2.5-flash", provider="gemini", error=UpstreamError("429 kota aşıldı")
    )
    router, offline, _ = _router(settings, cloud=cloud)

    assert await router.chat(MESSAGES) == "yerel yanıt"
    route = router.route_info()
    assert route.engine == "offline"
    assert route.provider == "ollama"
    assert route.fallback_used is True
    assert "kota" in route.fallback_reason
    assert offline.chat_calls == 1


async def test_cloud_mode_without_key_fails_fast_and_skips_offline(settings) -> None:
    router, offline, cloud = _router(settings, mode="cloud", key="")

    with pytest.raises(UpstreamError) as excinfo:
        await router.chat(MESSAGES)

    assert excinfo.value.status_code == 503
    assert "yapılandırılmadı" in excinfo.value.message
    assert offline.chat_calls == 0
    assert cloud.chat_calls == 0


async def test_cloud_mode_does_not_silently_fall_back(settings) -> None:
    cloud = FakeBackend("gemini-2.5-flash", provider="gemini", error=RuntimeError("ağ yok"))
    router, offline, _ = _router(settings, mode="cloud", cloud=cloud)

    with pytest.raises(UpstreamError):
        await router.chat(MESSAGES)

    assert offline.chat_calls == 0


async def test_stream_falls_back_when_cloud_fails_before_first_token(settings) -> None:
    cloud = FakeBackend(
        "gemini-2.5-flash", provider="gemini", error=UpstreamError("bağlantı kurulamadı")
    )
    router, offline, _ = _router(settings, cloud=cloud)

    tokens = [token async for token in router.stream_chat(MESSAGES)]

    assert tokens == ["yerel-1 ", "yerel-2"]
    route = router.route_info()
    assert route.engine == "offline"
    assert route.fallback_used is True
    assert "bağlantı" in route.fallback_reason
    assert offline.stream_calls == 1


async def test_stream_midflight_failure_raises_without_duplicating_text(settings) -> None:
    cloud = FakeBackend(
        "gemini-2.5-flash",
        provider="gemini",
        error=UpstreamError("akış yarıda kesildi"),
        fail_after_tokens=1,
    )
    router, offline, _ = _router(settings, cloud=cloud)

    seen: list[str] = []
    with pytest.raises(UpstreamError):
        async for token in router.stream_chat(MESSAGES):
            seen.append(token)

    assert seen == ["parça-0 "]
    route = router.route_info()
    assert route.engine == "cloud"
    assert route.fallback_used is True
    assert "yarıda" in route.fallback_reason
    assert offline.stream_calls == 0


async def test_stream_in_cloud_mode_propagates_error(settings) -> None:
    cloud = FakeBackend(
        "gemini-2.5-flash", provider="gemini", error=RuntimeError("kota"), fail_after_tokens=1
    )
    router, offline, _ = _router(settings, mode="cloud", cloud=cloud)

    with pytest.raises(UpstreamError):
        async for _ in router.stream_chat(MESSAGES):
            pass

    assert offline.stream_calls == 0


async def test_route_info_defaults_to_preferred_backend(settings) -> None:
    router, _, _ = _router(settings)

    assert current_route() is None
    default = router.route_info()
    assert default.engine == "cloud"
    assert default.model == "gemini-2.5-flash"
    assert default.fallback_used is False

    reset_route()
    assert current_route() is None


async def test_route_info_survives_request_context_reset(settings) -> None:
    router, _, _ = _router(settings)

    assert await router.chat(MESSAGES) == "bulut yanıtı"
    reset_route()
    assert current_route() is None

    route = router.route_info()
    assert (route.engine, route.provider, route.model) == ("cloud", "gemini", "gemini-2.5-flash")
    assert route.fallback_used is False
    assert router.model == "gemini-2.5-flash"


async def test_route_info_keeps_last_fallback_after_request_context_reset(settings) -> None:
    cloud = FakeBackend(
        "gemini-2.5-flash", provider="gemini", error=UpstreamError("429 kota aşıldı")
    )
    router, _, _ = _router(settings, cloud=cloud)

    assert await router.chat(MESSAGES) == "yerel yanıt"
    reset_route()

    route = router.route_info()
    assert route.engine == "offline"
    assert route.fallback_used is True
    assert "kota" in route.fallback_reason


async def test_reset_last_route_returns_to_preferred_backend(settings) -> None:
    cloud = FakeBackend(
        "gemini-2.5-flash", provider="gemini", error=UpstreamError("429 kota aşıldı")
    )
    router, _, _ = _router(settings, cloud=cloud)

    assert await router.chat(MESSAGES) == "yerel yanıt"
    assert router.route_info().fallback_used is True

    router.reset_last_route()
    route = router.route_info()
    assert (route.engine, route.provider, route.model) == ("cloud", "gemini", "gemini-2.5-flash")
    assert route.fallback_used is False


async def test_preload_and_ping_follow_active_backend(settings) -> None:
    router, offline, cloud = _router(settings)

    await router.preload()
    await router.ping()

    assert offline.preload_calls == 0
    assert offline.ping_calls == 0
    assert cloud.ping_calls == 1

    await router.aclose()
    assert offline.closed == 1
    assert cloud.closed == 1


async def test_preload_hits_offline_when_cloud_disabled(settings) -> None:
    router, offline, cloud = _router(settings, mode="offline")

    await router.preload()
    await router.ping()

    assert offline.preload_calls == 1
    assert offline.ping_calls == 1
    assert cloud.ping_calls == 0


async def test_cloud_models_degrades_to_empty_list(settings) -> None:
    router, _, cloud = _router(settings)
    assert await router.cloud_models() == ["model-a", "model-b"]
    assert cloud.models_calls == 1

    cloud.error = UpstreamError("geçersiz anahtar")
    assert await router.cloud_models() == []

    disabled, _, _ = _router(settings, mode="offline")
    assert await disabled.cloud_models() == []


# ------------------------------------------------------------------ ayarlar


def test_mask_api_key_variants() -> None:
    assert mask_api_key("") == ""
    assert mask_api_key("   ") == ""
    assert mask_api_key("kisa") == "****"
    assert mask_api_key(SECRET) == "gsk-…1234"


def test_save_writes_secret_file_and_public_view_is_masked(settings) -> None:
    settings.update_llm_settings(
        llm_mode="cloud",
        cloud_provider="groq",
        cloud_api_key=SECRET,
        cloud_model="llama-3.3-70b-versatile",
    )

    path = save_llm_settings(settings)

    assert path == settings.llm_settings_path
    assert json.loads(path.read_text("utf-8"))["cloud_api_key"] == SECRET
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    public = public_llm_settings(settings)
    assert public["cloud_model"] == "llama-3.3-70b-versatile"
    assert public["cloud_key_set"] is True
    assert public["cloud_api_key_masked"] == "gsk-…1234"
    assert public["env_locked"] == []
    assert SECRET not in json.dumps(public, ensure_ascii=False)


def test_load_restores_saved_settings(settings) -> None:
    settings.update_llm_settings(
        llm_mode="cloud",
        cloud_provider="groq",
        cloud_api_key=SECRET,
        cloud_model="llama-3.3-70b-versatile",
    )
    save_llm_settings(settings)

    fresh = Settings()
    applied = load_llm_settings(fresh)

    assert applied["llm_mode"] == "cloud"
    assert applied["cloud_provider"] == "groq"
    assert fresh.cloud_api_key == SECRET
    assert fresh.cloud_enabled is True
    assert fresh.cloud_model_name == "llama-3.3-70b-versatile"


def test_load_keeps_env_locked_fields(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    settings.update_llm_settings(cloud_provider="groq", cloud_api_key=SECRET)
    save_llm_settings(settings)
    monkeypatch.setenv("APP_CLOUD_PROVIDER", "openai")

    fresh = Settings()
    applied = load_llm_settings(fresh)

    assert "cloud_provider" not in applied
    assert fresh.cloud_provider == "openai"
    assert applied["cloud_api_key"] == SECRET
    assert "cloud_provider" in env_overrides(fresh)


def test_apply_from_ui_overrides_env(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_CLOUD_API_KEY", "env-anahtar")

    assert apply_llm_settings(settings, {"cloud_api_key": "dosya-anahtar"}) == {}
    assert settings.cloud_api_key == ""

    applied = apply_llm_settings(settings, {"cloud_api_key": "dosya-anahtar"}, respect_env=False)

    assert applied["cloud_api_key"] == "dosya-anahtar"
    assert settings.cloud_api_key == "dosya-anahtar"


def test_apply_ignores_invalid_values(settings) -> None:
    assert apply_llm_settings(settings, {"llm_mode": "kaos", "cloud_provider": "yok"}) == {}
    assert apply_llm_settings(settings, {"cloud_base_url": "ftp://x"}) == {}
    assert settings.llm_mode == "auto"
    assert settings.cloud_base_url == ""


def test_reset_removes_file_and_restores_defaults(settings) -> None:
    settings.update_llm_settings(
        llm_mode="cloud",
        cloud_provider="openai",
        cloud_api_key=SECRET,
        cloud_model="gpt-4o-mini",
    )
    save_llm_settings(settings)

    reset_llm_settings(settings)

    defaults = Settings()
    assert not settings.llm_settings_path.exists()
    for key in ("llm_mode", "cloud_provider", "cloud_api_key", "cloud_model", "cloud_base_url"):
        assert getattr(settings, key) == getattr(defaults, key)


