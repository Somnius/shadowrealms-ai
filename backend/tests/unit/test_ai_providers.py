"""Provider payloads, cloud quirks, and the role fallback chain (no real HTTP)."""

import pytest

from services import ai_providers as ap
from services import ai_roles


class FakeResp:
    def __init__(self, status, body=None, text=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = text if text is not None else str(self._body)
        self.headers = {}

    def json(self):
        return self._body


class FakeHTTP:
    """Replaces the `requests` module inside services.ai_providers."""

    RequestException = Exception

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": dict(json or {}), "headers": headers})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def http(monkeypatch):
    def install(*responses):
        fake = FakeHTTP(responses)
        monkeypatch.setattr(ap, "requests", fake)
        return fake
    return install


MSGS = [
    {"role": "system", "content": "You are the Storyteller."},
    {"role": "system", "content": "Campaign Context: Athens by night"},
    {"role": "user", "content": "I enter Elysium."},
]


def test_anthropic_payload_headers_and_no_temperature_for_sonnet_55(http):
    fake = http(FakeResp(200, {"content": [{"type": "thinking", "thinking": "..."}, {"type": "text", "text": "The doors open."}],
                               "stop_reason": "end_turn"}))
    p = ap.AnthropicProvider("sk-ant-test")
    out = p.generate(MSGS, {"model": "claude-sonnet-5-5", "max_tokens": 300, "temperature": 0.8})
    assert out == "The doors open."
    call = fake.calls[0]
    assert call["url"] == "https://api.anthropic.com/v1/messages"
    assert call["headers"]["x-api-key"] == "sk-ant-test"
    assert call["headers"]["anthropic-version"] == "2023-06-01"
    body = call["json"]
    assert "temperature" not in body
    assert body["system"] == "You are the Storyteller.\n\nCampaign Context: Athens by night"
    assert body["messages"] == [{"role": "user", "content": "I enter Elysium."}]


def test_anthropic_retries_without_temperature_on_400(http):
    fake = http(
        FakeResp(400, text='{"error":{"message":"temperature is not supported for this model"}}'),
        FakeResp(200, {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}),
    )
    assert ap.AnthropicProvider("k").generate(MSGS, {"model": "claude-haiku-4-5", "temperature": 0.5}) == "ok"
    assert "temperature" in fake.calls[0]["json"]
    assert "temperature" not in fake.calls[1]["json"]


def test_anthropic_refusal_and_auth_errors_raise(http):
    http(FakeResp(200, {"content": [], "stop_reason": "refusal"}))
    with pytest.raises(ap.ProviderError, match="refused"):
        ap.AnthropicProvider("k").generate(MSGS, {"model": "claude-sonnet-5-5"})
    http(FakeResp(401, text='{"error":{"type":"authentication_error"}}'))
    with pytest.raises(ap.ProviderError, match="401"):
        ap.AnthropicProvider("bad").generate(MSGS, {"model": "claude-sonnet-5-5"})
    with pytest.raises(ap.ProviderError, match="not set"):
        ap.AnthropicProvider("").generate(MSGS, {})


def test_openai_payload(http):
    fake = http(FakeResp(200, {"choices": [{"message": {"content": "Hi"}, "finish_reason": "stop"}]}))
    assert ap.OpenAIProvider("sk-o").generate(MSGS, {"model": "gpt-6.1-sol", "max_tokens": 50, "temperature": 0.7}) == "Hi"
    body = fake.calls[0]["json"]
    assert fake.calls[0]["url"] == "https://api.openai.com/v1/chat/completions"
    assert fake.calls[0]["headers"]["Authorization"] == "Bearer sk-o"
    assert body["reasoning_effort"] == "none" and body["max_completion_tokens"] == 50


def test_lm_studio_sends_reasoning_effort_and_rejects_empty(http):
    fake = http(FakeResp(200, {"choices": [{"message": {"content": ""}}]}))
    p = ap.LMStudioProvider("http://lm:1234", reasoning_effort="none")
    with pytest.raises(ap.ProviderError, match="empty"):
        p.generate(MSGS, {"model": "qwen/qwen3.5-9b"})
    assert fake.calls[0]["json"]["reasoning_effort"] == "none"
    assert fake.calls[0]["json"]["model"] == "qwen/qwen3.5-9b"


# --- roles + fallback ----------------------------------------------------------------------


@pytest.fixture
def roles_env(app_settings, monkeypatch):
    monkeypatch.setattr(ai_roles, "effective_lm_studio_model", lambda: "google/gemma-4-e2b")
    for k in ("STORYTELLER_EL_MODEL", "UTILITY_PROVIDER", "UTILITY_MODEL"):
        monkeypatch.delenv(k, raising=False)
    return app_settings


def test_default_chains(roles_env):
    assert ai_roles.fallback_chain("storyteller_en") == [
        ("lm_studio", "google/gemma-4-e2b"), ("ollama", "llama3.2:3b")]
    # Greek: Krikri, then whatever LM Studio has loaded (VRAM-safe), then Ollama
    assert ai_roles.fallback_chain("storyteller_el") == [
        ("lm_studio", "llama-krikri-8b-instruct"), ("lm_studio", "google/gemma-4-e2b"), ("ollama", "llama3.2:3b")]
    assert ai_roles.fallback_chain("utility") == [("ollama", "llama3.2:3b"), ("lm_studio", "google/gemma-4-e2b")]
    # The moderation classifier never falls back to the small Ollama model (it flags everything)
    assert ai_roles.fallback_chain("classifier") == [("lm_studio", "google/gemma-4-e2b")]


def test_cloud_role_falls_back_to_local(roles_env):
    ai_roles.set_role_config("storyteller_en", "anthropic", "claude-sonnet-5-5")
    chain = ai_roles.fallback_chain("storyteller_en")
    assert chain[0] == ("anthropic", "claude-sonnet-5-5")
    assert chain[1] == ("lm_studio", "google/gemma-4-e2b")

    class Failing:
        def generate(self, messages, params):
            raise ap.ProviderError("Anthropic HTTP 401")

    class Local:
        def generate(self, messages, params):
            return f"local reply from {params['model']}"

    res = ai_roles.generate_for_role("storyteller_en", MSGS, {"max_tokens": 10},
                                     builder=lambda n: Failing() if n == "anthropic" else Local())
    assert res["provider"] == "lm_studio" and res["text"] == "local reply from google/gemma-4-e2b"
    assert res["attempts"][0]["provider"] == "anthropic" and "401" in res["attempts"][0]["error"]


def test_all_fail_raises(roles_env):
    class Failing:
        def generate(self, m, p):
            raise ap.ProviderError("down")
    with pytest.raises(ap.ProviderError, match="all providers failed"):
        ai_roles.generate_for_role("utility", MSGS, {}, builder=lambda n: Failing())


def test_role_settings_validation(roles_env):
    with pytest.raises(ValueError):
        ai_roles.set_role_config("storyteller_en", "skynet", None)
    with pytest.raises(ValueError):
        ai_roles.set_role_config("narrator", "lm_studio", None)
    ai_roles.set_role_config("storyteller_el", None, "maistros-8b-instruct")
    assert ai_roles.get_role_config("storyteller_el") == {"provider": "lm_studio", "model": "maistros-8b-instruct"}
    ai_roles.set_role_config("storyteller_el", "", "")  # reset to defaults
    assert ai_roles.get_role_config("storyteller_el")["model"] == "llama-krikri-8b-instruct"


def test_snapshot_never_contains_plaintext_keys(roles_env, monkeypatch):
    from services import secret_store

    monkeypatch.setenv("FLASK_SECRET_KEY", "unit")
    secret_store.set_secret("anthropic_api_key", "sk-ant-SUPERSECRET-9876")
    snap = ai_roles.settings_snapshot()
    assert "SUPERSECRET" not in repr(snap)
    assert snap["cloud_keys"]["anthropic"] == {"set": True, "masked": "••••9876"}
    assert snap["cloud_keys"]["openai"] == {"set": False, "masked": ""}


def test_model_that_failed_to_load_is_skipped_for_a_while(roles_env, monkeypatch):
    monkeypatch.setattr(ai_roles, "_load_failed_until", {})
    calls = []

    class LM:
        def generate(self, messages, params):
            calls.append(params["model"])
            if params["model"] == "llama-krikri-8b-instruct":
                raise ap.ProviderError('LM Studio HTTP 400: {"error": {"message": "Failed to load model"}}')
            return "fallback text"

    for _ in range(2):
        res = ai_roles.generate_for_role("storyteller_el", MSGS, {}, builder=lambda n: LM())
        assert res["model"] == "google/gemma-4-e2b"
    assert calls == ["llama-krikri-8b-instruct", "google/gemma-4-e2b", "google/gemma-4-e2b"]
    assert "skipped" in res["attempts"][0]["error"]


def test_models_are_tried_again_when_the_whole_chain_is_cooling_down(roles_env, monkeypatch):
    monkeypatch.setattr(ai_roles, "_load_failed_until", {})
    down = [True]

    class LM:
        def generate(self, messages, params):
            if down[0]:
                raise ap.ProviderError("upstream command exited prematurely")
            return "back"

    chain = [("lm_studio", "a"), ("lm_studio", "b")]
    with pytest.raises(ap.ProviderError):
        ai_roles.generate_for_role("storyteller_el", MSGS, {}, chain=chain, builder=lambda n: LM())
    down[0] = False
    res = ai_roles.generate_for_role("storyteller_el", MSGS, {}, chain=chain, builder=lambda n: LM())
    assert res["model"] == "a" and list(ai_roles._load_failed_until) == [("lm_studio", "b")]


def test_openai_reasoning_effort_only_for_reasoning_models(http):
    ok = {"choices": [{"message": {"content": "Hi"}, "finish_reason": "stop"}]}
    fake = http(FakeResp(200, ok), FakeResp(200, ok))
    ap.OpenAIProvider("k").generate(MSGS, {"model": "gpt-4.1-mini"})
    ap.OpenAIProvider("k").generate(MSGS, {"model": "o4-mini"})
    assert "reasoning_effort" not in fake.calls[0]["json"]
    assert fake.calls[1]["json"]["reasoning_effort"] == "none"


def test_openai_retries_once_without_reasoning_effort_on_400(http):
    fake = http(
        FakeResp(400, text='{"error":{"message":"Unsupported parameter: reasoning_effort"}}'),
        FakeResp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}),
    )
    assert ap.OpenAIProvider("k").generate(MSGS, {"model": "gpt-6.1-sol"}) == "ok"
    assert "reasoning_effort" in fake.calls[0]["json"]
    assert "reasoning_effort" not in fake.calls[1]["json"]


def test_chain_time_budget_caps_attempt_timeouts(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(ai_roles.time, "monotonic", lambda: clock["t"])
    seen = []

    class Slow:
        def generate(self, messages, params):
            seen.append(params["timeout"])
            clock["t"] += params["timeout"]
            raise ap.ProviderError("timed out")

    chain = [("lm_studio", "a"), ("lm_studio", "b"), ("ollama", "c")]
    with pytest.raises(ap.ProviderError) as e:
        ai_roles.generate_for_role("storyteller_en", MSGS, {"timeout": 45}, chain=chain,
                                   builder=lambda n: Slow(), budget_s=55)
    assert seen == [45, 10]  # second attempt gets what is left; third is skipped
    assert "time budget" in str(e.value)


def test_storyteller_timeouts_env(monkeypatch):
    monkeypatch.delenv("STORYTELLER_ATTEMPT_TIMEOUT", raising=False)
    monkeypatch.delenv("STORYTELLER_TIME_BUDGET", raising=False)
    assert ai_roles.storyteller_timeouts() == (45.0, 55.0)
    monkeypatch.setenv("STORYTELLER_ATTEMPT_TIMEOUT", "30")
    monkeypatch.setenv("STORYTELLER_TIME_BUDGET", "bogus")
    assert ai_roles.storyteller_timeouts() == (30.0, 55.0)


# --- local gate (oc-gate + llama-swap) ---------------------------------------------------------


def test_lm_studio_sends_gate_session_header_only_when_set(http):
    ok = {"choices": [{"message": {"content": "hi"}}]}
    fake = http(FakeResp(200, ok), FakeResp(200, ok))
    ap.LMStudioProvider("http://gate:6262", gate_session="shadowrealms").generate(MSGS, {"model": "strata-qwen4"})
    ap.LMStudioProvider("http://lm:1234").generate(MSGS, {"model": "x"})
    h = fake.calls[0]["headers"]
    assert h["x-opencode-session"] == "shadowrealms" and h["x-oc-priority"] == "1" and h["x-oc-oneshot"] == "1"
    assert not {"x-opencode-session", "x-oc-priority", "x-oc-oneshot"} & set(fake.calls[1]["headers"])


def test_build_provider_reads_local_gate_session(monkeypatch):
    monkeypatch.setenv("LOCAL_GATE_SESSION", "shadowrealms")
    assert ai_roles.build_provider("lm_studio").gate_session == "shadowrealms"
    monkeypatch.delenv("LOCAL_GATE_SESSION")
    assert ai_roles.build_provider("lm_studio").gate_session == ""


@pytest.mark.parametrize("msg", [
    'LM Studio HTTP 400: {"error": {"message": "Failed to load model"}}',
    'LM Studio HTTP 500: {"src":"llama-swap","error":{"message":"unspecific error: upstream command exited prematurely"}}',
    'LM Studio HTTP 500: {"src":"llama-swap","error":{"message":"unspecific error: health check timed out after 300s"}}',
])
def test_load_failures_from_lm_studio_and_llama_swap(msg):
    assert ai_roles._is_load_failure(ap.ProviderError(msg))


def test_other_errors_are_not_load_failures():
    assert not ai_roles._is_load_failure(ap.ProviderError("LM Studio HTTP 404: no router for requested model"))
    assert not ai_roles._is_load_failure(ap.ProviderError("ReadTimeout: read timed out"))


def test_embedding_url_overrides_lm_studio_url(monkeypatch):
    from services.embedding_service import EmbeddingService
    monkeypatch.setenv("LM_STUDIO_URL", "http://gate:6262")
    monkeypatch.setenv("EMBEDDING_URL", "http://swap:6263/")
    assert EmbeddingService({"LM_STUDIO_URL": "http://gate:6262"}).lm_studio_url == "http://swap:6263"
    from services.vector_store import LMStudioEmbeddingFunction
    assert LMStudioEmbeddingFunction(url="http://books:1234").service.lm_studio_url == "http://books:1234"
    monkeypatch.delenv("EMBEDDING_URL")
    assert EmbeddingService({}).lm_studio_url == "http://gate:6262"


# --- answers cut at the token limit --------------------------------------------------------------

CUT_ANSWERS = [
    (lambda: ap.LMStudioProvider("http://lm:1234"),
     lambda why: {"choices": [{"message": {"content": "He waits. The do"}, "finish_reason": why}]}, "length", "stop"),
    (lambda: ap.OllamaProvider("http://o:11434"),
     lambda why: {"message": {"content": "He waits. The do"}, "done_reason": why}, "length", "stop"),
    (lambda: ap.AnthropicProvider("k"),
     lambda why: {"content": [{"type": "text", "text": "He waits. The do"}], "stop_reason": why}, "max_tokens", "end_turn"),
    (lambda: ap.AnthropicProvider("k"),
     lambda why: {"content": [{"type": "text", "text": "He waits. The do"}], "stop_reason": why},
     "model_context_window_exceeded", "end_turn"),
    (lambda: ap.OpenAIProvider("k"),
     lambda why: {"choices": [{"message": {"content": "He waits. The do"}, "finish_reason": why}]}, "length", "stop"),
]


@pytest.mark.parametrize("provider,body,cut,done", CUT_ANSWERS)
def test_a_cut_answer_is_marked_not_changed_and_not_an_error(http, provider, body, cut, done):
    http(FakeResp(200, body(cut)), FakeResp(200, body(done)))
    first = provider().generate(MSGS, {"model": "m"})
    # callers that parse the answer get every character of it
    assert isinstance(first, ap.CutText) and first == "He waits. The do"
    assert type(provider().generate(MSGS, {"model": "m"})) is str


def test_the_cut_mark_survives_the_fallback_chain():
    class Cut:
        def generate(self, messages, params):
            return ap.CutText("He waits. The do")

    res = ai_roles.generate_for_role("storyteller_en", MSGS, {}, chain=[("lm_studio", "m")], builder=lambda n: Cut())
    assert isinstance(res["text"], ap.CutText)


@pytest.mark.parametrize("cut,want", [
    ("The door opens. Marcus steps ins", "The door opens."),
    ("The door opens. Marcus nods.", "The door opens. Marcus nods."),
    ("He turns. Roll [[roll: Wits + Stealth]] to pass him and then the", "He turns. Roll [[roll: Wits + Stealth]]"),
    ("He turns. Roll [[roll: Wits + Stealth]], and", "He turns. Roll [[roll: Wits + Stealth]]"),
    ("He turns. Roll [[roll: Wits + Stealth]] or [[roll: Wits + Str", "He turns. Roll [[roll: Wits + Stealth]]"),
    ("You enter. You meet Fr. Donov", "You enter."),
    ("You enter. It is No. 5 on the", "You enter."),
    ("Βρίσκεσαι έξω. Στη Λεωφ. Συγγρ", "Βρίσκεσαι έξω."),
    # half a tag goes, a whole one stays
    ("The guard turns. [[roll: Dexterity + Ste", "The guard turns."),
    ("The guard turns. [[roll: Dexterity + Stealth, difficulty 2]", "The guard turns. [[roll: Dexterity + Stealth, difficulty 2]"),
    ("The guard turns. [[roll: Dexterity + Stealth, difficulty 2]] You wai",
     "The guard turns. [[roll: Dexterity + Stealth, difficulty 2]]"),
    ("The guard turns. [", "The guard turns."),
    ("Ο φρουρός γυρίζει. [[ρίψη: Dexterity", "Ο φρουρός γυρίζει."),
    # quotes and emphasis left open are closed
    ('He leans in. "Stay back. You are not welcome. The Prin', 'He leans in. "Stay back. You are not welcome."'),
    ('"Stay back," she says. "Now." The rain fal', '"Stay back," she says. "Now."'),
    ("Σε κοιτάζει. «Άργησες. Ο Πρίγκι", "Σε κοιτάζει. «Άργησες.»"),
    ("*The wind howls. The door cre", "*The wind howls.*"),
    ("**Marcus** nods. **The Pri", "**Marcus** nods."),
    # Greek question marks, both characters; an English semicolon ends nothing
    ("Τι ακριβώς νόμιζες; Πίσω του μια σκι", "Τι ακριβώς νόμιζες;"),
    ("Τι ακριβώς νόμιζες\u037e Πίσω του μια σκι", "Τι ακριβώς νόμιζες\u037e"),
    ("— Ποιος είσαι;\n\n— Κανείς που να", "— Ποιος είσαι;"),
    ("He runs. The street is empty; Nobody foll", "He runs."),
    # marks inside a sentence
    ("You wait. You see Mr. Smi", "You wait."),
    ("Περιμένεις. Βλέπεις τον κ. Παπαδ", "Περιμένεις."),
    ("You wait. He pauses... and then he", "You wait."),
    ('You wait. "Who are you?" he asks, step', "You wait."),
    ("It costs 3.5 coins. Pay 2.", "It costs 3.5 coins. Pay 2."),
    ("What do you do?\n1. Fight the guard.\n2. Ru", "What do you do?\n1. Fight the guard."),
    # no complete sentence: the last whole word
    ("The tall man walks towards the gat", "The tall man walks towards the…"),
    ('"Come with me, chil', '"Come with me…"'),
    ("[[roll: Dexterity + Ste", "…"),
    ("Ο", "Ο…"),
])
def test_trim_cut_reply(cut, want):
    assert ap.trim_cut_reply(ap.CutText(cut)) == want


def test_a_reply_cut_anywhere_is_never_empty_and_never_holds_half_a_tag():
    full = ('Rain falls. "Who sent you?" Marcus asks. «Κανείς», λες. *He waits…* '
            "[[roll: Wits + Awareness, difficulty 3]] Then silence.")
    for n in range(1, len(full) + 1):
        out = ap.trim_cut_reply(full[:n])
        assert out.strip() and "[" not in out.replace("[[roll: Wits + Awareness, difficulty 3]", "")
