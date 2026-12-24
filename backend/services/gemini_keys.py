"""
A player's own Google Gemini key (docs/VOICE.md, "Your own Gemini key"): lines that player listens
to are spoken by Gemini on their key, before the site's key unless the admin's override is on.

Kept encrypted (services/secret_store.py) in its own table, so no query over `users` can carry it.
The key goes to the speech service for the line being made, and nowhere else: it is never logged and
the API only ever returns whether it is set and its last four characters.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from services.request_validation import RequestValidationError
from services.secret_store import decrypt_secret, encrypt_secret, mask_secret

_KEY = re.compile(r"[A-Za-z0-9_.\-]{20,200}")


def clean_key(value: Any) -> str:
    key = value.strip() if isinstance(value, str) else ""
    if not _KEY.fullmatch(key):
        raise RequestValidationError("This does not look like a Gemini API key")
    return key


def get_key(cursor, user_id) -> Optional[str]:
    """The player's key, or None (unset, or unreadable after a FLASK_SECRET_KEY change)."""
    cursor.execute("SELECT key_enc FROM user_gemini_keys WHERE user_id = %s", (user_id,))
    row = cursor.fetchone()
    return decrypt_secret(row["key_enc"]) if row else None


def set_key(cursor, user_id, key: str) -> None:
    delete_key(cursor, user_id)
    cursor.execute("INSERT INTO user_gemini_keys (user_id, key_enc) VALUES (%s, %s)",
                   (user_id, encrypt_secret(key)))


def delete_key(cursor, user_id) -> None:
    cursor.execute("DELETE FROM user_gemini_keys WHERE user_id = %s", (user_id,))


def status(key: Optional[str]) -> Dict[str, Any]:
    return {"set": bool(key), "masked": mask_secret(key)}
