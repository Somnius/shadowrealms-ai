"""
How long an unused local chat model stays loaded (docs/LOCAL_GATE.md, Admin -> AI system).

llama-swap unloads a model after its own `ttl`, and that file belongs to whoever runs the server.
With a time set in Admin, one background thread does the rest over HTTP, without touching the file:
  longer than the ttl   while the site used the model less than that long ago, a small request resets
                        llama-swap's idle clock. Its path ends in .txt, which llama-swap refuses
                        (409) when the model isn't loaded, so it never loads or swaps a model.
  time is up            the model is unloaded, if nobody else used the gate meanwhile either.
Only models this site used are touched, and another model can still take the GPU at any time. If the
site stops, llama-swap's ttl applies again. Needs the local gate (LOCAL_GATE_SESSION): its status
says whether another program is using a model.

Last-use times live in Redis, because both gunicorn workers send requests and one runs the thread.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import requests

from services.request_validation import RequestValidationError

logger = logging.getLogger(__name__)

SETTING = "local_model_idle_minutes"
MINUTES = (1, 240)
TICK = 20              # seconds between checks; must stay below any llama-swap ttl
KEY = "sr:local-model-used:"
KEY_TTL = 24 * 3600
TIMEOUT = 5
UNLOAD_TIMEOUT = 90    # llama-swap answers once the model has stopped (its unloadTimeout, 60 s here)

_redis = None
_started = False
_lock = threading.Lock()


def enabled() -> bool:
    return bool(os.environ.get("LOCAL_GATE_SESSION", "").strip())


def base_url() -> str:
    return (os.environ.get("LM_STUDIO_URL") or "http://localhost:1234").rstrip("/")


def _client():
    global _redis
    if _redis is None:
        import redis

        from services.app_security import redis_url

        _redis = redis.Redis.from_url(redis_url(), socket_timeout=2, socket_connect_timeout=2)
    return _redis


# -- the setting ------------------------------------------------------------------------------

def parse_minutes(raw: Any) -> Optional[int]:
    """The stored setting; None = leave it to llama-swap (also for anything unreadable)."""
    try:
        n = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return n if MINUTES[0] <= n <= MINUTES[1] else None


def get_minutes() -> Optional[int]:
    from services.ai_runtime_settings import get_app_setting

    return parse_minutes(get_app_setting(SETTING))


def validate_minutes(data: Any) -> Optional[int]:
    if not isinstance(data, dict) or "minutes" not in data:
        raise RequestValidationError("minutes is needed (a number, or null for llama-swap's own time)")
    v = data["minutes"]
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not MINUTES[0] <= v <= MINUTES[1]:
        raise RequestValidationError(f"minutes must be a whole number from {MINUTES[0]} to {MINUTES[1]}, or null")
    return v


def set_minutes(minutes: Optional[int]) -> None:
    from services.ai_runtime_settings import set_app_setting

    set_app_setting(SETTING, None if minutes is None else str(minutes))


# -- last use ---------------------------------------------------------------------------------

def touch(model: str) -> None:
    """The site is using this model now. Never raises: a reply must not fail over it."""
    if not model or not enabled():
        return
    try:
        _client().set(KEY + model, str(time.time()), ex=KEY_TTL)
    except Exception as e:  # noqa: BLE001
        logger.debug("local model last use not saved: %s", type(e).__name__)


def _last_uses() -> Dict[str, float]:
    r = _client()
    out = {}
    for raw in r.scan_iter(match=KEY + "*"):
        key = raw.decode() if isinstance(raw, bytes) else raw
        v = r.get(key)
        if v is not None:
            out[key[len(KEY):]] = float(v)
    return out


def _forget(names: List[str]) -> None:
    if names:
        _client().delete(*[KEY + n for n in names])


# -- llama-swap and the gate ------------------------------------------------------------------

def _get(path: str) -> Dict[str, Any]:
    r = requests.get(base_url() + path, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError("unexpected answer")
    return data


def _aliases() -> Dict[str, str]:
    """alias -> model id; an admin may have picked a model by its alias."""
    out = {}
    for m in _get("/v1/models").get("data") or []:
        meta = (m.get("meta") or {}).get("llamaswap") or {}
        for a in meta.get("aliases") or []:
            out[a] = m["id"]
    return out


def snapshot() -> Dict[str, Any]:
    """{'gate': status, 'models': [{id, ttl, last, names}], 'gone': [names]}: the loaded models this
    site used, and the last-use names whose model isn't loaded. Raises when something is unreachable."""
    gate = _get("/gate/status")
    if "in_flight" not in gate:
        raise ValueError("no gate")
    running = {m["model"]: m for m in _get("/running").get("running") or []}
    uses = _last_uses()
    aliases = _aliases() if any(n not in running for n in uses) else {}
    models: Dict[str, Dict[str, Any]] = {}
    gone = []
    for name, last in uses.items():
        mid = name if name in running else aliases.get(name, name)
        m = running.get(mid)
        if m is None:
            gone.append(name)
        elif m.get("state") == "ready":
            row = models.setdefault(mid, {"id": mid, "ttl": int(m.get("ttl") or 0), "last": 0.0, "names": []})
            row["last"] = max(row["last"], last)
            row["names"].append(name)
    return {"gate": gate, "models": list(models.values()), "gone": gone}


def decide(minutes: Optional[int], ttl: int, ours: float, gate: Dict[str, Any]) -> Optional[str]:
    """'keep', 'unload' or None (nothing to do) for a loaded model the site used `ours` seconds ago."""
    if minutes is None:
        return None
    limit = minutes * 60
    if ours < limit:
        return "keep" if 0 < ttl < limit else None
    if gate.get("in_flight") or gate.get("waiting"):
        return None
    others = gate.get("idle_s")     # since the gate's last request, from any program
    if others is not None and others < limit:
        return None
    return "unload"


def tick(now: Optional[float] = None) -> None:
    minutes = get_minutes()
    if minutes is None:
        return
    snap = snapshot()
    _forget(snap["gone"])           # unloaded or swapped out: whoever loads it next decides about it
    now = time.time() if now is None else now
    for m in snap["models"]:
        what = decide(minutes, m["ttl"], now - m["last"], snap["gate"])
        mid = quote(m["id"], safe="")
        if what == "keep":
            requests.get(f"{base_url()}/upstream/{mid}/sr-keepalive.txt", timeout=TIMEOUT)
        elif what == "unload":
            r = requests.post(f"{base_url()}/api/models/unload/{mid}", timeout=UNLOAD_TIMEOUT)
            r.raise_for_status()
            _forget(m["names"])
            logger.info("unloaded %s after %d idle minutes", m["id"], minutes)


def status() -> Dict[str, Any]:
    """For Admin: the setting, whether it can work here, and the loaded models the site used."""
    out: Dict[str, Any] = {"minutes": get_minutes(), "gate": enabled(), "available": False, "models": []}
    if not enabled():
        return out
    try:
        snap = snapshot()
    except Exception as e:  # noqa: BLE001
        logger.warning("local model state not readable: %s", type(e).__name__)
        return out
    now = time.time()
    out["available"] = True
    out["models"] = [{"id": m["id"], "ttl_minutes": round(m["ttl"] / 60, 1), "idle_s": max(0, int(now - m["last"]))}
                     for m in snap["models"]]
    return out


def _loop() -> None:
    failing = False
    while True:
        time.sleep(TICK)
        try:
            tick()
            failing = False
        except Exception as e:  # noqa: BLE001
            if not failing:         # once per outage, not every 20 s
                logger.warning("local model idle check failed: %s", type(e).__name__)
            failing = True


def start() -> bool:
    """One thread, in the first worker only (main.start_background_jobs)."""
    global _started
    if not enabled():
        return False
    with _lock:
        if not _started:
            threading.Thread(target=_loop, name="local-model-idle", daemon=True).start()
            _started = True
    return True
