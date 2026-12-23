"""
Pictures in chat rows (player avatar, character portrait).

Uploaded pictures are stored as data: URLs on users.player_avatar_url and characters.portrait_url.
Chat rows carry a short link to them instead (GET /api/chat-images/<kind>/<id>?v=<md5>), so a room
of 150 lines does not repeat the same picture 150 times and the browser caches it. The md5 of the
stored value is the key: only someone who was sent the link (a reader of that chat) can ask for
the picture, and a changed picture gets a new link. An address in the column is passed on as it
is; a data: URL of a type not listed here is left out (the initials show), so no row ever carries
a whole picture.
"""

from __future__ import annotations

import base64
import binascii
import re
from typing import Optional, Tuple

# Raster types only: these are served from the site's own origin, where an SVG could run script.
# Uploads are held to the same list (request_validation.image_data_url).
IMAGE_TYPES = ("png", "jpeg", "jpg", "gif", "webp", "avif", "bmp")

_TABLES = {
    "user": ("users", "player_avatar_url"),
    "character": ("characters", "portrait_url"),
}
_DATA_URL = re.compile(r"^data:image/(%s);base64," % "|".join(IMAGE_TYPES), re.IGNORECASE)
_PREFIX_CHARS = 32
_SQL_PATTERN = "^data:image/(%s);base64," % "|".join(IMAGE_TYPES)


def image_ref_sql(kind: str, id_expr: str, url_expr: str) -> str:
    """SQL for the value a chat row carries: the link for an uploaded picture, else the address."""
    assert kind in _TABLES
    return (
        f"CASE WHEN LEFT({url_expr}, {_PREFIX_CHARS}) ~* '{_SQL_PATTERN}' "
        f"THEN '/api/chat-images/{kind}/' || {id_expr} || '?v=' || md5({url_expr}) "
        f"WHEN LOWER(LEFT({url_expr}, 5)) = 'data:' THEN NULL "
        f"ELSE {url_expr} END"
    )


def decode_data_url(value) -> Optional[Tuple[str, bytes]]:
    """(mime type, bytes) of a stored picture, or None when it isn't one we serve."""
    if not isinstance(value, str):
        return None
    m = _DATA_URL.match(value[:_PREFIX_CHARS])
    if not m:
        return None
    try:
        raw = base64.b64decode(value[m.end():], validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw:
        return None
    kind = m.group(1).lower()
    return f"image/{'jpeg' if kind == 'jpg' else kind}", raw


def load_image(cursor, kind: str, item_id: int, version: str) -> Optional[Tuple[str, bytes]]:
    """The picture behind a link, or None (unknown kind, wrong or outdated key, not a picture)."""
    table = _TABLES.get(kind)
    if not table or not isinstance(version, str) or not re.fullmatch(r"[0-9a-f]{32}", version):
        return None
    cursor.execute(
        f"SELECT {table[1]} AS url FROM {table[0]} WHERE id = %s AND md5({table[1]}) = %s",
        (item_id, version),
    )
    row = cursor.fetchone()
    return decode_data_url(row.get("url")) if row else None
