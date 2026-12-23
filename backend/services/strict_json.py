"""
JSON without NaN / Infinity.

Python's json accepts and writes the bare tokens NaN, Infinity and -Infinity, which JSON.parse in
a browser refuses: one such number stored in a sheet makes every list that includes it unreadable.
StrictJSONProvider refuses them in request bodies (the route sees a 400 like any malformed JSON);
loads_stored reads rows saved before that, with those numbers as null.
"""

from __future__ import annotations

import json
import math
from typing import Any

from flask.json.provider import DefaultJSONProvider


def _no_constant(token: str) -> Any:
    raise ValueError(f"{token} is not valid JSON")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):  # 1e999 parses to inf without going through parse_constant
        raise ValueError("number out of range")
    return value


class StrictJSONProvider(DefaultJSONProvider):
    def loads(self, s: str | bytes, **kwargs: Any) -> Any:
        kwargs.setdefault("parse_constant", _no_constant)
        kwargs.setdefault("parse_float", _finite_float)
        return super().loads(s, **kwargs)


def _lenient_float(text: str) -> Any:
    value = float(text)
    return value if math.isfinite(value) else None


def loads_stored(raw: Any) -> Any:
    """json.loads for a stored column: NaN, Infinity and out-of-range numbers come back as None."""
    return json.loads(raw, parse_constant=lambda _token: None, parse_float=_lenient_float)
