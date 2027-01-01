"""
Speech recognition engine (docs/VOICE.md, Admin -> AI system -> Speech recognition).

The speech service has two engines: tinyasr (CPU, small, works while the GPU is full of a chat
model) and Whisper (GPU, needs ~2 GB of free VRAM; an optional extra). The site admin picks:
  auto     tinyasr first; Whisper, if installed, when tinyasr is missing, fails, or hears nothing
           (retry_empty)
  tinyasr  tinyasr only
  whisper  Whisper only (the behaviour before 0.34)
The settings live in app_settings and travel with every /stt request, so a change applies to the
next recording without restarting anything.

tinyasr gives no per-word confidence, so the transcript check (Laya) asks about its words with the
confidence "unknown"; those flags are less sure, so they need tinyasr_flag (default 0.9, measured:
no false flags on 38 known-right Greek words, where Whisper's 0.7 flagged 4) before a word is sent
to Krikri.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from services.request_validation import RequestValidationError

ENGINES = ("auto", "tinyasr", "whisper")
DEFAULTS = {"engine": "auto", "threads": 4, "beam": 4, "retry_empty": True, "tinyasr_flag": 0.9}
SETTINGS = {  # field -> app_settings key
    "engine": "stt_engine",
    "threads": "stt_tinyasr_threads",
    "beam": "stt_tinyasr_beam",
    "retry_empty": "stt_retry_empty",
    "tinyasr_flag": "stt_tinyasr_flag",
}
THREADS = (1, 8)       # the speech service is capped at 8 CPUs
BEAM = (1, 8)          # tinyasr's beam width (1 = greedy, fastest; 4 = its default)
FLAG = (0.5, 0.99)


def _int(v: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        return default
    return n if lo <= n <= hi else default


def _float(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        x = float(str(v).strip())
    except (TypeError, ValueError):
        return default
    return x if lo <= x <= hi else default


def read_config(get: Callable[[str], Optional[str]]) -> Dict[str, Any]:
    """The admin's settings from a getter of app settings; anything unknown reads as the default."""
    engine = get(SETTINGS["engine"]) or DEFAULTS["engine"]
    retry = get(SETTINGS["retry_empty"])
    return {
        "engine": engine if engine in ENGINES else DEFAULTS["engine"],
        "threads": _int(get(SETTINGS["threads"]), *THREADS, DEFAULTS["threads"]),
        "beam": _int(get(SETTINGS["beam"]), *BEAM, DEFAULTS["beam"]),
        "retry_empty": DEFAULTS["retry_empty"] if retry is None else retry == "1",
        "tinyasr_flag": _float(get(SETTINGS["tinyasr_flag"]), *FLAG, DEFAULTS["tinyasr_flag"]),
    }


def validate_config(data: Any, current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A PUT body over the current settings -> the full settings; strict (a bad field saves nothing)."""
    if not isinstance(data, dict):
        raise RequestValidationError("speech recognition settings must be an object")
    unknown = set(data) - set(SETTINGS)
    if unknown:
        raise RequestValidationError(f"unknown setting: {sorted(unknown)[0]}"[:120])
    out = dict(current or DEFAULTS)
    if "engine" in data:
        if data["engine"] not in ENGINES:
            raise RequestValidationError("engine must be one of: auto, tinyasr, whisper")
        out["engine"] = data["engine"]
    for key, (lo, hi) in (("threads", THREADS), ("beam", BEAM)):
        if key in data:
            v = data[key]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise RequestValidationError(f"{key} must be a whole number from {lo} to {hi}")
            out[key] = v
    if "retry_empty" in data:
        if not isinstance(data["retry_empty"], bool):
            raise RequestValidationError("retry_empty must be true or false")
        out["retry_empty"] = data["retry_empty"]
    if "tinyasr_flag" in data:
        v = data["tinyasr_flag"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not FLAG[0] <= float(v) <= FLAG[1]:
            raise RequestValidationError(f"tinyasr_flag must be from {FLAG[0]} to {FLAG[1]}")
        out["tinyasr_flag"] = round(float(v), 2)
    return out


def to_settings(cfg: Dict[str, Any]) -> Dict[str, Optional[str]]:
    """app_settings values for a validated config; defaults are stored as None (deleted)."""
    out: Dict[str, Optional[str]] = {}
    for field, key in SETTINGS.items():
        v = cfg[field]
        if v == DEFAULTS[field]:
            out[key] = None
        elif isinstance(v, bool):
            out[key] = "1" if v else "0"
        else:
            out[key] = str(v)
    return out


def stt_fields(cfg: Dict[str, Any]) -> Dict[str, str]:
    """The form fields for the speech service's POST /stt."""
    return {"engine": cfg["engine"], "threads": str(cfg["threads"]), "beam": str(cfg["beam"]),
            "retry_empty": "1" if cfg["retry_empty"] else "0"}


def flag_for(cfg: Dict[str, Any], job: Dict[str, Any], default: float) -> float:
    """Laya's threshold for a finished job: tinyasr's words have no confidence, so they need more."""
    return cfg["tinyasr_flag"] if job.get("engine") == "tinyasr" else default
