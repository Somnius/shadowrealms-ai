"""How long an unused local model stays loaded: the rules, and the calls to a fake llama-swap/gate/Redis."""

import pytest

from services import ai_providers
from services import local_model_idle as lmi
from services.request_validation import RequestValidationError

IDLE = {"in_flight": 0, "waiting": [], "idle_s": 99999}


@pytest.mark.parametrize("minutes,ttl,ours,gate,want", [
    (None, 300, 10, {}, None),                      # not set: llama-swap's own time
    (30, 300, 60, {}, "keep"),                      # longer than the ttl, used a minute ago
    (30, 300, 1799, {}, "keep"),
    (30, 300, 1800, {}, "unload"),                  # time is up
    (5, 300, 60, {}, None),                         # not longer than the ttl: nothing to keep up
    (30, 0, 60, {}, None),                          # llama-swap never unloads it
    (30, 0, 1800, {}, "unload"),
    (2, 300, 120, {}, "unload"),
    (2, 300, 120, {"in_flight": 1}, None),          # somebody is using a model
    (2, 300, 120, {"waiting": ["x"]}, None),
    (2, 300, 120, {"idle_s": 30}, None),            # another program used it since
    (2, 300, 120, {"idle_s": None}, "unload"),      # a gate that was just restarted
])
def test_decide(minutes, ttl, ours, gate, want):
    assert lmi.decide(minutes, ttl, ours, {**IDLE, **gate}) == want


@pytest.mark.parametrize("bad", [None, [], {}, {"minutes": 0}, {"minutes": 241}, {"minutes": "5"}, {"minutes": True}, {"minutes": 1.5}])
def test_validate_refuses(bad):
    with pytest.raises(RequestValidationError):
        lmi.validate_minutes(bad)


def test_validate_and_parse():
    assert lmi.validate_minutes({"minutes": None}) is None
    assert lmi.validate_minutes({"minutes": 30}) == 30
    assert [lmi.parse_minutes(v) for v in (None, "", "abc", "0", "999", "30")] == [None] * 5 + [30]


class FakeRedis:
    def __init__(self):
        self.d = {}

    def set(self, k, v, ex=None):
        self.d[k] = v.encode()

    def get(self, k):
        return self.d.get(k)

    def scan_iter(self, match):
        return [k.encode() for k in list(self.d) if k.startswith(match[:-1])]

    def delete(self, *keys):
        for k in keys:
            self.d.pop(k, None)


class Resp:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


class FakeHTTP:
    def __init__(self):
        self.running = [{"model": "strata-qwen4", "state": "ready", "ttl": 300, "cmd": "secret path"}]
        self.gate = dict(IDLE)
        self.calls = []

    def get(self, url, timeout=None):
        path = url.replace("http://gate", "")
        if path.startswith("/upstream/"):
            self.calls.append(("GET", path))
            return Resp({})
        return Resp({"/gate/status": self.gate, "/running": {"running": self.running},
                     "/v1/models": {"data": [{"id": "strata-qwen4", "meta": {"llamaswap": {"aliases": ["qwen4"]}}}, {"id": "x"}]}}[path])

    def post(self, url, timeout=None):
        self.calls.append(("POST", url.replace("http://gate", "")))
        return Resp({})


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("LOCAL_GATE_SESSION", "shadowrealms")
    monkeypatch.setenv("LM_STUDIO_URL", "http://gate/")
    http, red = FakeHTTP(), FakeRedis()
    monkeypatch.setattr(lmi, "requests", http)
    monkeypatch.setattr(lmi, "_client", lambda: red)
    monkeypatch.setattr(lmi, "get_minutes", lambda: http.minutes)
    http.minutes, http.redis = 30, red
    return http


def used(world, name, at):
    world.redis.d[lmi.KEY + name] = str(at).encode()


def test_tick_keeps_then_unloads_once(world):
    used(world, "strata-qwen4", 1000)
    lmi.tick(now=1000 + 600)
    assert world.calls == [("GET", "/upstream/strata-qwen4/sr-keepalive.txt")]
    world.calls.clear()
    lmi.tick(now=1000 + 1800)
    assert world.calls == [("POST", "/api/models/unload/strata-qwen4")]
    assert world.redis.d == {}
    world.calls.clear()
    lmi.tick(now=1000 + 1900)       # another program loaded it again: not the site's to unload
    assert world.calls == []


def test_tick_finds_a_model_by_its_alias_and_takes_the_newest_use(world):
    used(world, "qwen4", 2000)
    used(world, "strata-qwen4", 1000)
    lmi.tick(now=2000 + 1700)
    assert world.calls == [("GET", "/upstream/strata-qwen4/sr-keepalive.txt")]


def test_tick_forgets_a_model_that_was_swapped_out(world):
    used(world, "sr-krikri", 1000)
    lmi.tick(now=1010)
    assert world.calls == [] and world.redis.d == {}


def test_tick_leaves_a_model_that_is_still_starting(world):
    world.running[0]["state"] = "starting"
    used(world, "strata-qwen4", 1000)
    lmi.tick(now=1010)
    assert world.calls == [] and world.redis.d


def test_tick_without_a_setting_asks_nothing(world):
    world.minutes = None
    used(world, "strata-qwen4", 0)
    lmi.tick(now=99999)
    assert world.calls == [] and world.redis.d


def test_status_shows_only_the_sites_models_and_no_command(world):
    world.running.append({"model": "someone-elses", "state": "ready", "ttl": 300})
    lmi.touch("strata-qwen4")
    s = lmi.status()
    assert s["available"] and s["minutes"] == 30
    assert s["models"] == [{"id": "strata-qwen4", "ttl_minutes": 5.0, "idle_s": 0}]


def test_status_without_a_gate(world, monkeypatch):
    monkeypatch.delenv("LOCAL_GATE_SESSION")
    assert lmi.status() == {"minutes": 30, "gate": False, "available": False, "models": []}
    lmi.touch("strata-qwen4")
    assert world.redis.d == {} and lmi.start() is False


def test_touch_never_raises(world, monkeypatch):
    def boom():
        raise OSError("redis is down")
    monkeypatch.setattr(lmi, "_client", boom)
    lmi.touch("strata-qwen4")
    assert lmi.status()["available"] is False


def test_the_provider_marks_start_and_end_of_a_request_also_when_it_fails(world, monkeypatch):
    seen = []
    monkeypatch.setattr(lmi, "touch", seen.append)
    p = ai_providers.LMStudioProvider("http://gate", gate_session="shadowrealms")
    monkeypatch.setattr(ai_providers, "_post", lambda *a: (_ for _ in ()).throw(ai_providers.ProviderError("down")))
    with pytest.raises(ai_providers.ProviderError):
        p.generate([], {"model": "strata-qwen4"})
    assert seen == ["strata-qwen4", "strata-qwen4"]
    with pytest.raises(ai_providers.ProviderError):
        ai_providers.LMStudioProvider("http://gate").generate([], {"model": "strata-qwen4"})
    assert len(seen) == 2       # no gate, nothing to record


def test_route_is_admin_only_and_saves(world, monkeypatch):
    import sys
    import types

    if "psycopg2" not in sys.modules:
        pg = types.ModuleType("psycopg2")
        pg.extras = types.ModuleType("psycopg2.extras")
        monkeypatch.setitem(sys.modules, "psycopg2", pg)
        monkeypatch.setitem(sys.modules, "psycopg2.extras", pg.extras)
    from flask import Flask
    from flask_jwt_extended import JWTManager, create_access_token

    from routes import admin

    class Cur:
        def execute(self, sql, args):
            self.uid = str(args[0])

        def fetchone(self):
            return {"role": {"1": "admin", "2": "player"}[self.uid]}

        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()

        def close(self):
            pass

    monkeypatch.setattr(admin, "get_db", lambda: Conn())
    monkeypatch.setattr(lmi, "set_minutes", lambda m: setattr(world, "minutes", m))
    app = Flask(__name__)
    app.config.update(JWT_SECRET_KEY="unit-test-secret-key-of-enough-length", TESTING=True)
    JWTManager(app)
    app.register_blueprint(admin.bp, url_prefix="/api/admin")
    with app.app_context():
        tok = {u: {"Authorization": f"Bearer {create_access_token(identity=u)}"} for u in ("1", "2")}
    c, url = app.test_client(), "/api/admin/local-model-idle"
    assert c.get(url, headers=tok["2"]).status_code == 403
    assert c.put(url, headers=tok["2"], json={"minutes": 5}).status_code == 403
    assert c.put(url, headers=tok["1"], json={"minutes": 0}).status_code == 400
    assert world.minutes == 30
    r = c.put(url, headers=tok["1"], json={"minutes": 5})
    assert r.status_code == 200 and r.get_json()["minutes"] == 5
    assert c.put(url, headers=tok["1"], json={"minutes": None}).get_json()["minutes"] is None
