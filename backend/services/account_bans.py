"""Site bans on user accounts: when a temporary ban is over and how it is lifted."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

# Used by unban and by the automatic expiry, so both leave the same row behind.
LIFT_BAN_SQL = (
    "UPDATE users SET ban_type = NULL, ban_until = NULL, ban_reason = NULL, "
    "banned_by = NULL, banned_at = NULL, is_active = TRUE"
)

# For an account that is switched off on purpose: an old temporary ban must not switch it back on.
CLEAR_BAN_COLUMNS_SQL = "ban_type = NULL, ban_until = NULL, ban_reason = NULL, banned_by = NULL, banned_at = NULL"


def temporary_ban_over(ban_type: Any, ban_until: Any, now: Optional[datetime] = None) -> bool:
    """True for a temporary ban whose end has passed. ban_until is datetime.now() time, as ban_user writes it (UTC on the server)."""
    if ban_type != "temporary" or not ban_until:
        return False
    if isinstance(ban_until, str):
        try:
            ban_until = datetime.fromisoformat(ban_until)
        except ValueError:
            return False
    if ban_until.tzinfo is not None:
        ban_until = ban_until.astimezone().replace(tzinfo=None)
    return (now or datetime.now()) >= ban_until
