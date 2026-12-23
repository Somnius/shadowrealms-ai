"""The AI gate: LM Studio's API key and Storyteller roles on a cloud provider."""

import types

import pytest

from services import health_check
from services.health_check import HealthCheckService


@pytest.fixture
def keyed_server(monkeypatch):
    def get(url, headers=None, timeout=None):
        ok = (headers or {}).get("Authorization") == "Bearer k"
        return types.SimpleNamespace(status_code=200 if ok else 401, json=lambda: {"data": [{"id": "m"}]})

    monkeypatch.setattr(health_check.requests, "get", get, raising=False)
    monkeypatch.setenv("OLLAMA_URL", "")


def test_lm_studio_check_sends_the_api_key(monkeypatch, keyed_server):
    monkeypatch.delenv("LM_STUDIO_API_KEY", raising=False)
    assert HealthCheckService().check_lm_studio("http://lm")[0] is False
    monkeypatch.setenv("LM_STUDIO_API_KEY", "k")
    assert HealthCheckService().check_lm_studio("http://lm")[0] is True


def test_old_provider_sends_the_api_key(monkeypatch, keyed_server):
    from services import llm_service

    monkeypatch.setattr(llm_service, "resolve_lm_studio_model_id", lambda *a: "m")
    monkeypatch.setattr(llm_service.requests, "get", health_check.requests.get, raising=False)
    provider = llm_service.LMStudioProvider({"LM_STUDIO_URL": "http://lm", "LM_STUDIO_API_KEY": "k"})
    assert provider.is_available() is True
    assert provider.get_model_info()["status"] == "available"


@pytest.mark.parametrize("role,provider,saved_key,up", [
    ("storyteller_en", "anthropic", "anthropic_api_key", True),
    ("storyteller_el", "openai", "openai_api_key", True),
    ("storyteller_en", "anthropic", None, False),  # picked, but no key saved
    ("chronicler_en", "anthropic", "anthropic_api_key", False),  # doesn't answer the chat
    (None, None, "anthropic_api_key", False),  # key saved, no role uses it
])
def test_cloud_storyteller_without_a_local_model(monkeypatch, app_settings, role, provider, saved_key, up):
    if role:
        app_settings[f"ai_role:{role}:provider"] = provider
    monkeypatch.setattr("services.secret_store.get_secret", lambda name: "x" if name == saved_key else None)
    monkeypatch.setenv("OLLAMA_URL", "")
    h = HealthCheckService()
    monkeypatch.setattr(h, "check_lm_studio", lambda *a: (False, "down"))
    monkeypatch.setattr(h, "check_chromadb", lambda *a: (True, "ok"))
    r = h.check_all_services()
    assert r["llm_available"] is up and r["all_services_ok"] is up


def test_settings_that_cannot_be_read_count_as_no_cloud(monkeypatch):
    def boom(role):
        raise RuntimeError("database down")

    monkeypatch.setattr("services.ai_roles.get_role_config", boom)
    assert HealthCheckService().cloud_storyteller_configured() is False
