"""Cloud voices (0.23): the site setting, the chronicle opt-in, and what goes to the speech service.
The Gemini call itself lives in the speech service (speech/tests/test_gemini.py); here it is mocked."""

import pytest

from services import cloud_voices
from services.request_validation import RequestValidationError
from services.voice_settings import validate_campaign_voice_settings
from tests.unit.test_voice_tts import api  # noqa: F401  (fixture)

ON = {"tier": "free", "model": cloud_voices.DEFAULT_MODEL}
OFF = {"tier": "off", "model": cloud_voices.DEFAULT_MODEL}


def test_read_config_defaults_and_junk():
    assert cloud_voices.read_config(lambda k: None) == OFF
    assert cloud_voices.read_config({"cloud_voices_tier": "paid", "cloud_voices_model": "x"}.get) == {
        "tier": "paid", "model": cloud_voices.DEFAULT_MODEL}
    assert cloud_voices.read_config({"cloud_voices_tier": "maybe"}.get)["tier"] == "off"


@pytest.mark.parametrize("body", [None, {"tier": "on"}, {"tier": "free", "model": "gpt"}, {"tier": "free", "x": 1},
                                  {"tier": "free", "override": "yes"}])
def test_validate_config_rejects(body):
    with pytest.raises(RequestValidationError):
        cloud_voices.validate_config(body)


def test_chronicle_opt_in_validated():
    assert validate_campaign_voice_settings({"site_cloud_voices": True})["site_cloud_voices"] is True
    with pytest.raises(RequestValidationError):
        validate_campaign_voice_settings({"site_cloud_voices": "yes"})


def test_apply_needs_site_and_chronicle():
    body = {"text": "Hi", "lang": "en", "role": "narrator", "voice": "gemini-Puck"}
    assert cloud_voices.apply(body, ON, {"site_cloud_voices": True})["cloud"] == ON
    off_site = cloud_voices.apply(body, OFF, {"site_cloud_voices": True})
    off_chron = cloud_voices.apply(body, ON, {"site_cloud_voices": False})
    for out in (off_site, off_chron):  # no cloud, and the Gemini narrator pick is dropped
        assert "cloud" not in out and "voice" not in out
    local = cloud_voices.apply({"text": "Hi", "voice": "en_US-ryan-high"}, OFF, None)
    assert local["voice"] == "en_US-ryan-high"
    # an explicit local pick (narrator slot or a character's own voice) stays local when opted in
    kept = cloud_voices.apply({"text": "Hi", "voice": "el-kostas", "gender": "male"}, ON, {"site_cloud_voices": True})
    assert "cloud" not in kept and kept["voice"] == "el-kostas"
    assert cloud_voices.apply({"text": "Hi", "gender": "male"}, ON, {"site_cloud_voices": True})["cloud"] == ON


def _settings(monkeypatch, store):
    from routes import voice
    monkeypatch.setattr(voice, "_get_setting", store.get)
    monkeypatch.setattr(voice, "_set_setting", lambda k, v: store.pop(k, None) if v is None else store.__setitem__(k, v))


def _health(monkeypatch, api, cloud):  # noqa: F811
    from services import speech_client
    base = speech_client.call_json

    def cj(method, path, body=None):
        if path == "/health":
            return 200, {"stt": {}, "tts": {}, "clips": {}, "cloud": cloud}
        return base(method, path, body)

    monkeypatch.setattr(speech_client, "call_json", cj)


def test_admin_settings_route(api, monkeypatch):  # noqa: F811
    store = {}
    _settings(monkeypatch, store)
    _health(monkeypatch, api, {"keys": {"free": True, "paid": False}})
    assert api("GET", "/api/voice/cloud-settings", 2).status_code == 403
    r = api("GET", "/api/voice/cloud-settings", 1).get_json()
    assert r["tier"] == "off" and r["keys"] == {"free": True, "paid": False}
    assert cloud_voices.DEFAULT_MODEL in r["models"]
    assert api("PUT", "/api/voice/cloud-settings", 1, {"tier": "nope"}).status_code == 400
    r = api("PUT", "/api/voice/cloud-settings", 1, {"tier": "paid", "model": "gemini-3.8-flash-tts"}).get_json()
    assert r["tier"] == "paid" and r["model"] == "gemini-3.8-flash-tts"
    assert store == {"cloud_voices_tier": "paid", "cloud_voices_model": "gemini-3.8-flash-tts"}
    api("PUT", "/api/voice/cloud-settings", 1, {"tier": "off"})
    assert store == {}


def test_tts_job_sends_cloud_only_when_opted_in(api, monkeypatch):  # noqa: F811
    store = {"cloud_voices_tier": "free"}
    _settings(monkeypatch, store)
    api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1})
    sent = [b for m, p, b in api.speech["calls"] if p == "/tts"][-1]
    assert "cloud" not in sent  # the chronicle has not opted in
    assert api("PUT", "/api/campaigns/10/voice-settings", 1, {"site_cloud_voices": True}).status_code == 200
    api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1})
    sent = [b for m, p, b in api.speech["calls"] if p == "/tts"][-1]
    assert sent["cloud"] == {"tier": "free", "model": cloud_voices.DEFAULT_MODEL}
    got = api("GET", "/api/campaigns/10/voice-settings", 5).get_json()
    assert got["cloud_available"] is True and got["settings"]["site_cloud_voices"] is True
    store.clear()
    api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1})
    assert "cloud" not in [b for m, p, b in api.speech["calls"] if p == "/tts"][-1]


def test_fallback_key_is_remembered(api, monkeypatch):  # noqa: F811
    from services import speech_client

    def cj(method, path, body=None):
        if path == "/tts":
            return 200, {"id": "j1", "status": "queued", "key": "gemkey1", "voice": "gemini-Kore",
                         "fallback_key": "localkey1"}
        return 404, {}

    monkeypatch.setattr(speech_client, "call_json", cj)
    assert api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1}).status_code == 200
    keys = {r[0] for r in api.raw.execute("SELECT audio_key FROM voice_audio WHERE message_id = 1")}
    assert keys == {"gemkey1", "localkey1"}
    assert api("GET", "/api/voice/audio/localkey1", 5).status_code == 200


def test_preview_of_cloud_voice(api, monkeypatch):  # noqa: F811
    store = {}
    _settings(monkeypatch, store)
    body = {"voice_id": "gemini-Kore", "lang": "el"}
    assert api("POST", "/api/voice/tts/preview", 5, body).get_json()["error"] == "cloud_voices_off"
    store["cloud_voices_tier"] = "paid"
    assert api("POST", "/api/voice/tts/preview", 5, body).status_code == 200  # a player: local sample
    assert "cloud" not in [b for m, p, b in api.speech["calls"] if p == "/tts"][-1]
    api("POST", "/api/voice/tts/preview", 2, body)  # a creator, before an admin switched it on
    assert "cloud" not in [b for m, p, b in api.speech["calls"] if p == "/tts"][-1]
    api("PUT", "/api/campaigns/10/voice-settings", 1, {"site_cloud_voices": True})
    for uid in (1, 2):  # site admin, creator of a chronicle with cloud voices
        assert api("POST", "/api/voice/tts/preview", uid, body).status_code == 200
        assert [b for m, p, b in api.speech["calls"] if p == "/tts"][-1]["cloud"]["tier"] == "paid"


def test_voices_list_cloud_only_when_on(api, monkeypatch):  # noqa: F811
    from services import speech_client
    store = {}
    _settings(monkeypatch, store)
    monkeypatch.setattr(speech_client, "call_json", lambda m, p, b=None: (200, {
        "voices": [], "defaults": {}, "cloud_voices": [{"id": "gemini-Kore"}]}))
    assert api("GET", "/api/voice/voices", 5).get_json()["cloud_voices"] == []
    store["cloud_voices_tier"] = "free"
    assert api("GET", "/api/voice/voices", 5).get_json()["cloud_voices"] == [{"id": "gemini-Kore"}]


def test_health_shows_cloud_errors(api, monkeypatch):  # noqa: F811
    _settings(monkeypatch, {"cloud_voices_tier": "free"})
    _health(monkeypatch, api, {"keys": {"free": True, "paid": False}, "errors_today": 3,
                               "last_error": {"code": "rate_limited"}})
    c = api("GET", "/api/voice/health", 1).get_json()["cloud"]
    assert c["errors_today"] == 3 and c["last_error"]["code"] == "rate_limited" and c["tier"] == "free"


# --- only a site admin spends the site's key -------------------------------------------------------

def _last_tts(api):  # noqa: F811
    return [b for m, p, b in api.speech["calls"] if p == "/tts"][-1]


def test_only_an_admin_switches_a_chronicle_on(api, monkeypatch):  # noqa: F811
    _settings(monkeypatch, {"cloud_voices_tier": "paid"})
    url = "/api/campaigns/10/voice-settings"
    assert api("PUT", url, 2, {"site_cloud_voices": True}).status_code == 403  # the creator
    assert api("GET", url, 2).get_json()["settings"]["site_cloud_voices"] is False
    assert api("GET", url, 2).get_json()["can_enable_cloud"] is False
    r = api("PUT", url, 1, {"site_cloud_voices": True})
    assert r.status_code == 200 and r.get_json()["can_enable_cloud"] is True
    # the creator can save the other settings with it on, and switch it off, but not on again
    assert api("PUT", url, 2, {"site_cloud_voices": True, "max_clip_seconds": 60}).status_code == 200
    assert api("PUT", url, 2, {"site_cloud_voices": False}).status_code == 200
    assert api("PUT", url, 2, {"site_cloud_voices": True}).status_code == 403


def test_an_old_opt_in_by_the_creator_no_longer_counts(api, monkeypatch):  # noqa: F811
    _settings(monkeypatch, {"cloud_voices_tier": "paid"})
    api("GET", "/api/campaigns/10/voice-settings", 2)  # makes the column
    api.raw.execute("UPDATE campaigns SET voice_settings = '{\"cloud_voices\": true}' WHERE id = 10")
    api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1})
    assert "cloud" not in _last_tts(api)
    # an open tab from before the update still saves
    assert api("PUT", "/api/campaigns/10/voice-settings", 2, {"cloud_voices": True}).status_code == 200
    api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1})
    assert "cloud" not in _last_tts(api)


# --- a player's own key ----------------------------------------------------------------------------

KEY = "AIzaSyTESTtestTESTtestTESTtest_-12345"


@pytest.fixture
def google(monkeypatch, api):  # noqa: F811
    """The speech service's /cloud/check, with a settable answer."""
    from services import speech_client
    monkeypatch.setenv("FLASK_SECRET_KEY", "unit-test-flask-secret-of-enough-length")
    base, box = speech_client.call_json, {"answer": (200, {"ok": True})}

    def cj(method, path, body=None):
        if path == "/cloud/check":
            box["asked"] = body
            return box["answer"]
        return base(method, path, body)

    monkeypatch.setattr(speech_client, "call_json", cj)
    return box


def test_own_key_is_encrypted_and_never_returned(api, google):  # noqa: F811
    url = "/api/voice/gemini-key"
    assert api("GET", url, 5).get_json() == {"set": False, "masked": "", "override": False}
    r = api("PUT", url, 5, {"key": f" {KEY} "})
    assert r.get_json() == {"set": True, "masked": "••••2345", "checked": True, "override": False}
    assert google["asked"] == {"key": KEY}
    stored = api.raw.execute("SELECT user_id, key_enc FROM user_gemini_keys").fetchall()
    assert len(stored) == 1 and stored[0][0] == 5 and KEY not in stored[0][1]
    assert KEY not in api("GET", url, 5).get_data(as_text=True)
    assert api("GET", url, 3).get_json()["set"] is False  # nobody else's
    api("PUT", url, 5, {"key": KEY[:-4] + "9876"})
    assert api("GET", url, 5).get_json()["masked"] == "••••9876"
    assert api("DELETE", url, 5).get_json() == {"set": False, "masked": "", "override": False}
    assert api.raw.execute("SELECT COUNT(*) FROM user_gemini_keys").fetchone()[0] == 0


@pytest.mark.parametrize("key", [None, "", "short", 5, "a" * 201, KEY + "\r\nX-Evil: 1", "κλειδί" * 5])
def test_own_key_shape(api, google, key):  # noqa: F811
    assert api("PUT", "/api/voice/gemini-key", 5, {"key": key}).status_code == 400
    assert "asked" not in google


@pytest.mark.parametrize("answer,status,checked", [
    ((200, {"ok": False, "error": "http_400"}), 400, None),
    ((200, {"ok": False, "error": "http_403"}), 400, None),
    ((200, {"ok": False, "error": "rate_limited"}), 200, False),
    ((200, {"ok": False, "error": "network"}), 200, False),
    ((404, {}), 200, False),
])
def test_own_key_is_asked_about_first(api, google, answer, status, checked):  # noqa: F811
    google["answer"] = answer
    r = api("PUT", "/api/voice/gemini-key", 5, {"key": KEY})
    assert r.status_code == status and r.get_json().get("checked") == checked
    assert api("GET", "/api/voice/gemini-key", 5).get_json()["set"] is (status == 200)


def test_own_key_speaks_only_for_its_listener(api, google, monkeypatch):  # noqa: F811
    store = {}
    _settings(monkeypatch, store)
    api("PUT", "/api/voice/gemini-key", 5, {"key": KEY})
    own = {"tier": "own", "model": cloud_voices.DEFAULT_MODEL, "key": KEY}
    for tier in ("", "paid"):  # the site off, or on but not for this chronicle
        store["cloud_voices_tier"] = tier
        r = api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1})
        assert _last_tts(api)["cloud"] == own and KEY not in r.get_data(as_text=True)
        api("POST", "/api/voice/tts/jobs", 3, {"message_id": 1})
        assert "cloud" not in _last_tts(api)
    # where an admin switched the chronicle on, their own key still comes first; the rest use the site's
    site = {"tier": "paid", "model": cloud_voices.DEFAULT_MODEL}
    api("PUT", "/api/campaigns/10/voice-settings", 1, {"site_cloud_voices": True})
    for uid, cloud in ((5, own), (3, site)):
        api("POST", "/api/voice/tts/jobs", uid, {"message_id": 1})
        assert _last_tts(api)["cloud"] == cloud


def test_admin_override_puts_the_site_key_first(api, google, monkeypatch):  # noqa: F811
    store = {"cloud_voices_tier": "paid"}
    _settings(monkeypatch, store)
    api("PUT", "/api/voice/gemini-key", 5, {"key": KEY})
    assert api("GET", "/api/voice/cloud-settings", 1).get_json()["override"] is False
    r = api("PUT", "/api/voice/cloud-settings", 1, {"tier": "paid", "override": True}).get_json()
    assert r["override"] is True and store["cloud_voices_override"] == "1"
    assert api("PUT", "/api/voice/cloud-settings", 1, {"tier": "paid"}).get_json()["override"] is True  # not sent: kept
    assert api("PUT", "/api/voice/cloud-settings", 5, {"tier": "paid", "override": False}).status_code == 403
    assert api("GET", "/api/voice/gemini-key", 5).get_json()["override"] is True
    api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1})
    assert _last_tts(api)["cloud"]["tier"] == "own"  # the site's voices are not on for this chronicle
    api("PUT", "/api/campaigns/10/voice-settings", 1, {"site_cloud_voices": True})
    api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1})
    assert _last_tts(api)["cloud"] == {"tier": "paid", "model": cloud_voices.DEFAULT_MODEL}
    api("PUT", "/api/voice/cloud-settings", 1, {"tier": "paid", "override": False})
    assert "cloud_voices_override" not in store


def test_own_key_keeps_a_picked_local_voice():
    asked = []
    out = cloud_voices.apply({"text": "Hi", "voice": "el-kostas"}, OFF, None, lambda: asked.append(1) or KEY)
    assert "cloud" not in out and out["voice"] == "el-kostas" and not asked
    out = cloud_voices.apply({"text": "Hi", "voice": "gemini-Puck"}, OFF, None, lambda: KEY)
    assert out["cloud"]["tier"] == "own" and out["voice"] == "gemini-Puck"


def test_own_key_sample(api, google, monkeypatch):  # noqa: F811
    _settings(monkeypatch, {"cloud_voices_tier": "paid"})
    body = {"voice_id": "gemini-Kore", "lang": "en", "own_key": True}
    assert api("POST", "/api/voice/tts/preview", 1, body).status_code == 400  # no key of their own
    api("PUT", "/api/voice/gemini-key", 1, {"key": KEY})
    assert api("POST", "/api/voice/tts/preview", 1, body).status_code == 200
    assert _last_tts(api)["cloud"]["tier"] == "own"  # never the site's, even for an admin


def test_a_changed_server_secret_reads_as_no_key(api, google, monkeypatch):  # noqa: F811
    api("PUT", "/api/voice/gemini-key", 5, {"key": KEY})
    monkeypatch.setenv("FLASK_SECRET_KEY", "another-flask-secret-of-enough-length")
    assert api("GET", "/api/voice/gemini-key", 5).get_json()["set"] is False
    assert api("POST", "/api/voice/tts/jobs", 5, {"message_id": 1}).status_code == 200


def test_a_failed_gemini_line_is_reported(api, monkeypatch):  # noqa: F811
    from services import speech_client
    monkeypatch.setattr(speech_client, "call_json", lambda m, p, b=None: (200, {
        "id": "job12345", "status": "done", "key": "localkey1", "cloud_error": "rate_limited"}))
    r = api("GET", "/api/voice/tts/jobs/job12345", 5).get_json()
    assert r["state"] == "done" and r["cloud_error"] == "rate_limited"
