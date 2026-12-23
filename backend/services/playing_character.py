"""
Per-campaign playing character resolution and storyteller checks.
"""

from __future__ import annotations

import os
from typing import Any, Optional


def _is_active_char_sql(alias: str = "ch") -> str:
    db = os.getenv("DATABASE_TYPE", "sqlite").lower()
    if db == "postgresql":
        return f"({alias}.is_active IS NULL OR {alias}.is_active IS TRUE)"
    return f"({alias}.is_active IS NULL OR {alias}.is_active = 1)"


def effective_playing_character_id(
    cursor: Any, user_id: int, campaign_id: int
) -> Optional[int]:
    """
    Prefer campaign_players.active_character_id when valid;
    else single active character in campaign;
    else users.active_character_id if it matches this campaign.
    """
    ichar = _is_active_char_sql("ch")

    cursor.execute(
        """
        SELECT active_character_id FROM campaign_players
        WHERE campaign_id = %s AND user_id = %s
        """,
        (campaign_id, user_id),
    )
    cp_row = cursor.fetchone()
    cp_ac = cp_row.get("active_character_id") if cp_row else None

    if cp_ac is not None:
        cursor.execute(
            f"""
            SELECT ch.id FROM characters ch
            WHERE ch.id = %s AND ch.user_id = %s AND ch.campaign_id = %s
              AND {ichar}
            """,
            (cp_ac, user_id, campaign_id),
        )
        if cursor.fetchone():
            return int(cp_ac)

    cursor.execute(
        f"""
        SELECT ch.id FROM characters ch
        WHERE ch.user_id = %s AND ch.campaign_id = %s
          AND {ichar}
        ORDER BY ch.id ASC
        """,
        (user_id, campaign_id),
    )
    rows = cursor.fetchall()
    if len(rows) == 1:
        cid = int(rows[0]["id"])
        cursor.execute(
            """
            UPDATE campaign_players
            SET active_character_id = %s
            WHERE campaign_id = %s AND user_id = %s
              AND active_character_id IS NULL
            """,
            (cid, campaign_id, user_id),
        )
        return cid

    cursor.execute(
        "SELECT active_character_id FROM users WHERE id = %s",
        (user_id,),
    )
    urow = cursor.fetchone() or {}
    aid = urow.get("active_character_id")
    if aid is not None:
        cursor.execute(
            f"""
            SELECT ch.id FROM characters ch
            WHERE ch.id = %s AND ch.user_id = %s AND ch.campaign_id = %s
              AND {ichar}
            """,
            (aid, user_id, campaign_id),
        )
        if cursor.fetchone():
            return int(aid)

    if len(rows) > 1:
        return int(rows[0]["id"])
    return None


def keep_playing_character(cursor: Any, campaign_id: int, user_id: int) -> None:
    """Call before a membership row is deleted: remembers its playing character (or that it had
    none), so leaving and coming back is no way around the Storyteller's approval of a switch."""
    from database import ensure_campaign_former_players_table

    ensure_campaign_former_players_table(cursor)
    cursor.execute(
        """
        INSERT INTO campaign_former_players (campaign_id, user_id, character_id)
        SELECT campaign_id, user_id, active_character_id FROM campaign_players
        WHERE campaign_id = %s AND user_id = %s
        ON CONFLICT (campaign_id, user_id) DO UPDATE SET character_id = excluded.character_id
        """,
        (campaign_id, user_id),
    )


def restore_playing_character(cursor: Any, campaign_id: int, user_id: int) -> None:
    """Call after a membership row was added: gives a returning member the playing character
    they left with. An inactive one comes back too, as if they had never left."""
    from database import ensure_campaign_former_players_table

    ensure_campaign_former_players_table(cursor)
    cursor.execute(
        "SELECT character_id FROM campaign_former_players WHERE campaign_id = %s AND user_id = %s",
        (campaign_id, user_id),
    )
    left = cursor.fetchone()
    if left:
        character_id = left["character_id"]
        cursor.execute(
            "DELETE FROM campaign_former_players WHERE campaign_id = %s AND user_id = %s",
            (campaign_id, user_id),
        )
    else:
        # Left before the table existed: the character they last posted with.
        cursor.execute(
            f"""
            SELECT m.character_id FROM messages m
            JOIN characters ch ON ch.id = m.character_id
            WHERE m.campaign_id = %s AND m.user_id = %s
              AND ch.user_id = %s AND ch.campaign_id = %s
              AND {_is_active_char_sql("ch")}
            ORDER BY m.id DESC LIMIT 1
            """,
            (campaign_id, user_id, user_id, campaign_id),
        )
        character_id = (cursor.fetchone() or {}).get("character_id")
    if character_id is None:
        return
    cursor.execute(
        """
        UPDATE campaign_players SET active_character_id = %s
        WHERE campaign_id = %s AND user_id = %s
          AND EXISTS (SELECT 1 FROM characters WHERE id = %s AND user_id = %s AND campaign_id = %s)
        """,
        (character_id, campaign_id, user_id, character_id, user_id, campaign_id),
    )


def is_site_staff_role(role: Optional[str]) -> bool:
    return role in ("admin", "helper")


def is_campaign_storyteller_or_staff(
    cursor: Any, user_id: int, campaign_id: int
) -> bool:
    """Campaign creator or site admin/helper."""
    cursor.execute("SELECT role FROM users WHERE id = %s", (user_id,))
    ur = cursor.fetchone()
    if not ur:
        return False
    role = ur.get("role")
    if is_site_staff_role(role):
        return True
    cursor.execute("SELECT created_by FROM campaigns WHERE id = %s", (campaign_id,))
    crow = cursor.fetchone()
    if not crow or crow.get("created_by") is None:
        return False
    return str(crow["created_by"]) == str(user_id)


def can_view_character_sheet(cursor: Any, user_id: int, character: Any) -> bool:
    """Who may read a full character sheet (GET /api/characters/<id> and its PDF).

    The character's owner, the Storyteller of its chronicle (the campaign creator), and site
    admins/helpers. A ghoul has no chronicle of its own: the Storyteller of its domitor's chronicle
    may read it (the domitor being the owner's character the ghoul's sheet names).
    """
    if not character:
        return False
    if str(character.get("user_id")) == str(user_id):
        return True
    campaign_id = character.get("campaign_id")
    if campaign_id is None:
        from services.retainers import domitor_id

        dom = domitor_id(character.get("wod_meta"))
        if dom is not None:
            cursor.execute(
                "SELECT campaign_id FROM characters WHERE id = %s AND user_id = %s",
                (dom, character.get("user_id")),
            )
            row = cursor.fetchone()
            campaign_id = row.get("campaign_id") if row else None
    return is_campaign_storyteller_or_staff(cursor, user_id, campaign_id)
