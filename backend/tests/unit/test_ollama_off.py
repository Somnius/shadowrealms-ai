import pytest

from services import ai_roles
from services.ai_providers import ollama_enabled


@pytest.mark.parametrize("value,on", [(None, True), ("http://localhost:11434", True), ("", False),
                                      ("  ", False), ("off", False), ("OFF", False), ("none", False)])
def test_ollama_enabled(monkeypatch, value, on):
    if value is None:
        monkeypatch.delenv("OLLAMA_URL", raising=False)
    else:
        monkeypatch.setenv("OLLAMA_URL", value)
    assert ollama_enabled() is on


@pytest.fixture
def no_settings(monkeypatch):
    monkeypatch.setattr("services.ai_runtime_settings.get_app_setting", lambda k, d=None: None)
    monkeypatch.setattr(ai_roles, "effective_lm_studio_model", lambda: "strata-qwen4")
    monkeypatch.delenv("UTILITY_PROVIDER", raising=False)
    monkeypatch.delenv("UTILITY_MODEL", raising=False)


def test_off_no_ollama_anywhere(monkeypatch, no_settings):
    monkeypatch.setenv("OLLAMA_URL", "")
    assert ai_roles.role_defaults()["utility"] == {"provider": "lm_studio", "model": ""}
    for role in ai_roles.ROLES:
        assert all(p != "ollama" for p, _ in ai_roles.fallback_chain(role)), role
    snap = ai_roles.settings_snapshot()
    assert "ollama" not in snap["providers"] and snap["ollama_enabled"] is False


def test_off_ignores_an_old_ollama_pick(monkeypatch, no_settings):
    monkeypatch.setenv("OLLAMA_URL", "")
    picks = {"ai_role:utility:provider": "ollama", "ai_role:utility:model": "llama3.2:3b"}
    monkeypatch.setattr("services.ai_runtime_settings.get_app_setting", lambda k, d=None: picks.get(k))
    assert ai_roles.get_role_config("utility") == {"provider": "lm_studio", "model": ""}
    assert ai_roles.fallback_chain("utility", {"provider": "ollama", "model": "x"})[0] == ("lm_studio", "strata-qwen4")
    assert ai_roles.test_provider("ollama")["ok"] is False


def test_on_keeps_the_docker_behaviour(monkeypatch, no_settings):
    monkeypatch.delenv("OLLAMA_URL", raising=False)
    assert ai_roles.role_defaults()["utility"]["provider"] == "ollama"
    assert ("ollama", "llama3.2:3b") in ai_roles.fallback_chain("storyteller_en")


def test_health_reports_off_without_probing(monkeypatch):
    from services.health_check import HealthCheckService
    monkeypatch.setenv("OLLAMA_URL", "")
    h = HealthCheckService()
    monkeypatch.setattr(h, "check_ollama", lambda *a: pytest.fail("probed Ollama"))
    monkeypatch.setattr(h, "check_lm_studio", lambda *a: (True, "ok"))
    monkeypatch.setattr(h, "check_chromadb", lambda *a: (True, "ok"))
    r = h.check_all_services()
    assert r["ollama"]["disabled"] is True and r["llm_available"] is True


def test_off_keeps_a_non_ollama_utility_from_env(monkeypatch, no_settings):
    monkeypatch.setenv("OLLAMA_URL", "")
    monkeypatch.setenv("UTILITY_PROVIDER", "lm_studio")
    monkeypatch.setenv("UTILITY_MODEL", "sr-krikri")
    assert ai_roles.role_defaults()["utility"] == {"provider": "lm_studio", "model": "sr-krikri"}
