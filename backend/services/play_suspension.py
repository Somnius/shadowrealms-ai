"""Shared payloads when a character's play is suspended by staff."""

CONTACT_HINT = (
    "Contact your Campaign Manager (chronicle owner) or a site Administrator "
    "for more information."
)

ALLOWED_REASON_CODES = frozenset(
    {"pending_downtime", "pending_more_information", "custom"}
)


def suspended_json(reason_code, message):
    return {
        "error": "Character play is suspended",
        "error_code": "character_suspended",
        "reason_code": reason_code,
        "message": (message or "").strip(),
        "contact_hint": CONTACT_HINT,
    }


def suspension_for(cursor, character_id, owner_id=None):
    """The suspended_json payload when this character's play is suspended, else None.

    With owner_id only that player's own character counts, so staff acting for somebody
    else's character are not held.
    """
    if character_id is None:
        return None
    cursor.execute(
        """
        SELECT user_id, play_suspended, play_suspension_reason_code, play_suspension_message
        FROM characters WHERE id = %s
        """,
        (character_id,),
    )
    row = cursor.fetchone()
    if not row or not row.get("play_suspended"):
        return None
    if owner_id is not None and str(row.get("user_id")) != str(owner_id):
        return None
    return suspended_json(
        row.get("play_suspension_reason_code") or "custom",
        row.get("play_suspension_message"),
    )
