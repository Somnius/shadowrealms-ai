"""
Site admins named in SR_AUTO_JOIN_USERS (comma-separated usernames) join every new chronicle
as members with the role 'admin', so it shows up in their chronicle hall. That role is left out
of the max_players count: an auto-joined admin never takes a player's seat.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import List

logger = logging.getLogger(__name__)

ROLE = "admin"


def usernames() -> List[str]:
    raw = os.environ.get("SR_AUTO_JOIN_USERS") or ""
    return [u.strip() for u in raw.split(",") if u.strip()]


def join_new_campaign(cursor, campaign_id: int, creator_id: int) -> int:
    """Add the configured users (site admins only) to a new chronicle; returns how many joined.
    Never raises: a failure here must not fail creating the chronicle."""
    names = usernames()
    if not names:
        return 0
    joined = 0
    try:
        cursor.execute(
            "SELECT id FROM users WHERE username = ANY(%s) AND role = 'admin' AND id <> %s",
            (names, creator_id),
        )
        for row in cursor.fetchall():
            cursor.execute(
                """
                INSERT INTO campaign_players (campaign_id, user_id, joined_at, role)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (campaign_id, user_id) DO NOTHING
                """,
                (campaign_id, row["id"], datetime.now(), ROLE),
            )
            joined += 1
    except Exception as e:  # noqa: BLE001
        logger.warning("auto-join for campaign %s failed: %s", campaign_id, type(e).__name__)
    return joined
