"""
Cloud voices (docs/VOICE.md, 0.23): Google Gemini TTS, off unless the site admin turns it on, for the
site and for the chronicle. The speech service makes the call and holds the site's keys (GEMINI_API_KEY
for the free tier, GEMINI_API_KEY_PAID for the paid tier); this side only decides which lines ask for it.
A player's own key (services/gemini_keys.py) comes first for the lines that player listens to, in any
chronicle, unless the admin's override puts the site's key first where it is on.
Settings live in app_settings: cloud_voices_tier (off | free | paid), cloud_voices_model and
cloud_voices_override (the site's key before the players' own; off by default).
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from services.request_validation import RequestValidationError
from services.voice_settings import normalize_campaign_voice_settings

TIERS = ("off", "free", "paid")
MODELS = ("gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview",
          "gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts")
DEFAULT_MODEL = MODELS[0]
SETTING_TIER = "cloud_voices_tier"
SETTING_MODEL = "cloud_voices_model"
SETTING_OVERRIDE = "cloud_voices_override"
PREFIX = "gemini-"


def read_config(get: Callable[[str], Optional[str]]) -> Dict[str, str]:
    """{tier, model} from a getter of app settings; anything unknown reads as off / the default."""
    tier = get(SETTING_TIER) or "off"
    model = get(SETTING_MODEL) or DEFAULT_MODEL
    return {"tier": tier if tier in TIERS else "off", "model": model if model in MODELS else DEFAULT_MODEL}


def read_override(get: Callable[[str], Optional[str]]) -> bool:
    return get(SETTING_OVERRIDE) == "1"


def validate_config(data: Any) -> Dict[str, Any]:
    """A PUT body -> {tier, model, override}; strict. override is None when not sent (left as it is)."""
    if not isinstance(data, dict):
        raise RequestValidationError("cloud voice settings must be an object")
    unknown = set(data) - {"tier", "model", "override"}
    if unknown:
        raise RequestValidationError(f"unknown setting: {sorted(unknown)[0]}"[:120])
    tier, model = data.get("tier"), data.get("model", DEFAULT_MODEL)
    if tier not in TIERS:
        raise RequestValidationError("tier must be one of: off, free, paid")
    if model not in MODELS:
        raise RequestValidationError("model must be one of the listed Gemini TTS models")
    override = data.get("override")
    if override is not None and not isinstance(override, bool):
        raise RequestValidationError("override must be true or false")
    return {"tier": tier, "model": model, "override": override}


def is_cloud_voice(voice_id: Any) -> bool:
    return isinstance(voice_id, str) and voice_id.startswith(PREFIX)


def active_for(config: Dict[str, str], campaign_settings: Any) -> bool:
    return config.get("tier") in ("free", "paid") and bool(
        normalize_campaign_voice_settings(campaign_settings).get("site_cloud_voices"))


def own_cloud(key: str) -> Dict[str, str]:
    """The `cloud` part of a /tts body on a player's own key: always the default (cheapest) model."""
    return {"tier": "own", "model": DEFAULT_MODEL, "key": key}


def apply(body: Dict[str, Any], config: Dict[str, str], campaign_settings: Any,
          own_key: Callable[[], Optional[str]] = lambda: None, override: bool = False) -> Dict[str, Any]:
    """The POST /tts body for one line. Gemini on the listener's own key (own_key(), read only when
    needed), else on the site's key when the site and the chronicle allow it; `override` puts the
    site's key first where it is allowed. A line with an explicit local voice (a narrator pick or a
    character's own voice) stays local; without Gemini a Gemini narrator pick is dropped so the local
    default speaks."""
    out = dict(body)
    if out.get("voice") and not is_cloud_voice(out["voice"]):
        return out
    site = active_for(config, campaign_settings)
    key = None if site and override else own_key()
    if key:
        out["cloud"] = own_cloud(key)
    elif site:
        out["cloud"] = {"tier": config["tier"], "model": config["model"]}
    else:
        out.pop("voice", None)
    return out
