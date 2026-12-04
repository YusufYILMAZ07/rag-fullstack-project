"""``/api/settings/llm`` uçlarının testleri: kalıcılık, maskeleme ve doğrulama.

Ağ çağrısı yapılmaz: ``/test`` ucu yapılandırma yokken erken döner, ``/route`` ucu
son çağrının rotasını (yoksa tercih edilen arka ucu) raporlar.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

SECRET = "sk-test-1234567890"


@pytest.fixture(autouse=True)
def _clean_settings_file(settings) -> Iterator[None]:
    """Ayar dosyası oturum verisiyle paylaşılır; her testten önce/sonra silinir."""
    path = settings.llm_settings_path
    path.unlink(missing_ok=True)
    yield
    path.unlink(missing_ok=True)


def _get(api: SimpleNamespace):
    return api.client.get("/api/settings/llm")


def _put(api: SimpleNamespace, **payload):
    return api.client.put("/api/settings/llm", json=payload)


def test_get_returns_masked_defaults(api: SimpleNamespace) -> None:
    response = _get(api)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["llm_mode"] == "auto"
    assert payload["cloud_key_set"] is False
    assert payload["cloud_configured"] is False
    assert payload["cloud_api_key_masked"] == ""
    assert payload["offline_model"] == api.settings.llm_model
    assert set(payload["available_providers"]) == {"gemini", "groq", "openai", "custom"}
    assert payload["default_models"]["groq"].startswith("llama")
    assert payload["env_locked"] == []
    assert SECRET not in response.text


def test_put_persists_settings_without_leaking_key(api: SimpleNamespace) -> None:
    response = _put(
        api,
        llm_mode="cloud",
        cloud_provider="groq",
        cloud_api_key=SECRET,
        cloud_model="llama-3.3-70b-versatile",
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["llm_mode"] == "cloud"
    assert payload["cloud_provider"] == "groq"
    assert payload["cloud_model"] == "llama-3.3-70b-versatile"
    assert payload["cloud_key_set"] is True
    assert payload["cloud_api_key_masked"] == "sk-t…7890"
    assert payload["cloud_configured"] is True
    assert SECRET not in response.text

    saved = json.loads(api.settings.llm_settings_path.read_text("utf-8"))
    assert saved["cloud_api_key"] == SECRET
    assert api.settings.cloud_api_key == SECRET
    assert _get(api).json()["cloud_key_set"] is True


def test_put_with_blank_key_keeps_stored_secret(api: SimpleNamespace) -> None:
    _put(api, cloud_provider="groq", cloud_api_key=SECRET)

    response = _put(api, llm_mode="auto", cloud_api_key="   ")

    assert response.status_code == 200, response.text
    assert api.settings.cloud_api_key == SECRET
    assert response.json()["cloud_key_set"] is True
    stored = json.loads(api.settings.llm_settings_path.read_text("utf-8"))
    assert stored["cloud_api_key"] == SECRET


def test_provider_change_resets_model_override(api: SimpleNamespace) -> None:
    _put(api, cloud_provider="groq", cloud_model="llama-3.3-70b-versatile", cloud_api_key=SECRET)

    response = _put(api, cloud_provider="openai")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["cloud_provider"] == "openai"
    assert payload["cloud_model_override"] == ""
    assert payload["cloud_model"] == "gpt-4o-mini"
    assert api.settings.cloud_api_key == SECRET


def test_put_accepts_custom_base_url(api: SimpleNamespace) -> None:
    response = _put(
        api,
        cloud_provider="custom",
        cloud_api_key=SECRET,
        cloud_base_url="https://llm.example.com/v1",
    )

    assert response.status_code == 200, response.text
    assert response.json()["cloud_base_url"] == "https://llm.example.com/v1"
    assert response.json()["cloud_configured"] is True


def test_put_validates_payload(api: SimpleNamespace) -> None:
    for payload in (
        {"cloud_provider": "kaos"},
        {"llm_mode": "kaos"},
        {"cloud_base_url": "ftp://ornek"},
    ):
        response = _put(api, **payload)
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "validation_error"
    assert not api.settings.llm_settings_path.exists()


def test_delete_resets_to_env_defaults(api: SimpleNamespace) -> None:
    _put(api, llm_mode="cloud", cloud_provider="groq", cloud_api_key=SECRET)
    assert api.settings.llm_settings_path.exists()

    response = api.client.delete("/api/settings/llm")

    assert response.status_code == 200, response.text
    assert "sıfırlandı" in response.json()["detail"]
    assert not api.settings.llm_settings_path.exists()
    payload = _get(api).json()
    assert payload["llm_mode"] == "auto"
    assert payload["cloud_key_set"] is False


def test_route_endpoint_reports_offline_mode(api: SimpleNamespace) -> None:
    _put(api, llm_mode="offline")

    response = api.client.get("/api/settings/llm/route")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["engine"] == "offline"
    assert payload["provider"] == "ollama"
    assert payload["model"] == api.settings.llm_model
    assert payload["fallback_used"] is False
    assert payload["fallback_reason"] == ""


def test_route_endpoint_reports_cloud_preference(api: SimpleNamespace) -> None:
    _put(api, llm_mode="auto", cloud_provider="groq", cloud_api_key=SECRET)

    payload = api.client.get("/api/settings/llm/route").json()

    assert payload["engine"] == "cloud"
    assert payload["provider"] == "groq"
    assert payload["model"] == "llama-3.3-70b-versatile"


def test_test_endpoint_reports_missing_config(api: SimpleNamespace) -> None:
    _put(api, llm_mode="offline")

    response = api.client.post("/api/settings/llm/test")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is False
    assert payload["mode"] == "offline"
    assert "yapılandırılmadı" in payload["detail"]
    assert payload["models"] == []


def test_blank_dotenv_value_does_not_lock_field(settings, monkeypatch, tmp_path) -> None:
    """``APP_CLOUD_API_KEY=`` gibi boş tanım alanı "env'den geliyor" saymaz.

    Regresyon: ``.env`` dosyasında kalan boş satır, arayüzden kaydedilen API
    anahtarının başlangıçta yüklenmesini engelliyordu (anahtar sessizce yok
    sayılıyor, not üretimi yerel modele düşüyordu).
    """
    from app.services import llm_settings

    (tmp_path / ".env").write_text(
        "APP_CLOUD_API_KEY=\nAPP_CLOUD_PROVIDER=groq\n", encoding="utf-8"
    )
    monkeypatch.setattr(llm_settings, "PROJECT_DIR", tmp_path)
    monkeypatch.setattr(llm_settings, "BACKEND_DIR", tmp_path / "backend")
    monkeypatch.delenv("APP_CLOUD_API_KEY", raising=False)

    locked = llm_settings.env_overrides(settings)

    assert "cloud_api_key" not in locked  # boş tanım kilitlemez
    assert "cloud_provider" in locked  # dolu tanım eskisi gibi kazanır


def test_saved_key_survives_blank_dotenv_entry(api: SimpleNamespace, monkeypatch, tmp_path) -> None:
    """Arayüzden kaydedilen anahtar, ``.env``'deki boş satıra rağmen yüklenir."""
    from app.core.config import Settings
    from app.services import llm_settings

    (tmp_path / ".env").write_text("APP_CLOUD_API_KEY=\n", encoding="utf-8")
    monkeypatch.setattr(llm_settings, "PROJECT_DIR", tmp_path)
    monkeypatch.setattr(llm_settings, "BACKEND_DIR", tmp_path / "backend")
    monkeypatch.delenv("APP_CLOUD_API_KEY", raising=False)

    llm_settings.save_llm_settings(
        api.settings, {"cloud_api_key": SECRET, "cloud_provider": "groq"}
    )

    restarted = Settings()  # sunucu yeniden başladı
    applied = llm_settings.load_llm_settings(restarted)

    assert applied["cloud_api_key"] == SECRET
    assert restarted.cloud_api_key == SECRET
    assert restarted.cloud_enabled is True
