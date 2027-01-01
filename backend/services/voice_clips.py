"""
Voice clips (docs/VOICE.md, Phase 3): what a player recorded, kept as Ogg/Opus in the speech
service for the chronicle's lifetime. The voice_clips row says whose it is, which room, and which
message it was sent with (NULL until sent). Deleted with the message and with the chronicle.
"""

import json
import logging
import os
import re

from database import ensure_voice_clips_table
from services import speech_client

logger = logging.getLogger(__name__)

CLIP_ID = re.compile(r"^[0-9a-f]{32}$")
SOURCES = ("voice", "phone-voice")


def max_clip_bytes():
    return int(os.getenv("VOICE_CLIP_MAX_BYTES", str(8 * 1024 * 1024)))


def clips_max_bytes():
    """Disk cap for all clips (VOICE_CLIPS_MAX_GB, default 20)."""
    try:
        gb = float(os.getenv("VOICE_CLIPS_MAX_GB", "20"))
    except ValueError:
        gb = 20.0
    return int(gb * 1024 ** 3)


UNMETERED_MS = 180_000  # a clip with no known length counts as the longest one


def used_bytes(cursor):
    """Rough disk use: 16 kbps Opus is 2 KB a second, plus the 48 kbps AAC copy made for phones
    that need it (6 KB a second). A clip whose length is not known yet counts as the longest allowed."""
    ensure_voice_clips_table(cursor)
    cursor.execute(
        "SELECT COALESCE(SUM(COALESCE(duration_ms, %s)), 0) AS ms FROM voice_clips", (UNMETERED_MS,)
    )
    ms = (cursor.fetchone() or {}).get("ms") or 0
    return int(ms) * 8


def record(cursor, clip_id, campaign_id, location_id, user_id, lang, duration_ms=None):
    from datetime import datetime, timezone

    ensure_voice_clips_table(cursor)
    # created_at in UTC (the column default is the database's local time; the sweep and the admin
    # count compare with UTC)
    cursor.execute(
        "INSERT INTO voice_clips (clip_id, campaign_id, location_id, user_id, lang, duration_ms, created_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (clip_id, campaign_id, location_id, user_id, lang, duration_ms, _utc_str(datetime.now(timezone.utc))),
    )


def get(cursor, clip_id):
    if not CLIP_ID.match(clip_id or ""):
        return None
    ensure_voice_clips_table(cursor)
    cursor.execute("SELECT * FROM voice_clips WHERE clip_id = %s", (clip_id,))
    return cursor.fetchone()


def note_transcript(cursor, clip_id, text, duration_s):
    ensure_voice_clips_table(cursor)
    ms = int(round(float(duration_s or 0) * 1000)) or None
    cursor.execute(
        "UPDATE voice_clips SET transcript_raw = %s, duration_ms = COALESCE(%s, duration_ms) "
        "WHERE clip_id = %s",
        (text, ms, clip_id),
    )


def note_lang(cursor, clip_id, lang):
    """The language really spoken, when the player had picked the other one."""
    ensure_voice_clips_table(cursor)
    cursor.execute("UPDATE voice_clips SET lang = %s WHERE clip_id = %s", (lang, clip_id))


def note_checked(cursor, clip_id, segments):
    """Phase 6: the checked transcript (JSON segments), or "[]" when the check changed nothing."""
    ensure_voice_clips_table(cursor)
    cursor.execute(
        "UPDATE voice_clips SET transcript_checked = %s WHERE clip_id = %s",
        (json.dumps(segments or [], ensure_ascii=False), clip_id),
    )


def checked_segments(clip):
    """None when not checked yet, [] when checked and unchanged, else the segments."""
    raw = (clip or {}).get("transcript_checked")
    if raw is None:
        return None
    try:
        segs = json.loads(raw)
    except ValueError:
        return []
    return segs if isinstance(segs, list) else []


def note_translation(cursor, clip_id, lang, text):
    ensure_voice_clips_table(cursor)
    cursor.execute(
        "UPDATE voice_clips SET translated_lang = %s, translated_text = %s WHERE clip_id = %s",
        (lang, text, clip_id),
    )


def attach_error(clip, user_id, campaign_id, location_id):
    """Why this clip cannot be sent with a new message here, or None."""
    if clip is None:
        return "clip_not_found"
    if int(clip["user_id"]) != int(user_id):
        return "clip_not_found"
    if int(clip["campaign_id"]) != int(campaign_id) or int(clip.get("location_id") or 0) != int(location_id):
        return "clip_wrong_room"
    if clip.get("message_id"):
        return "clip_already_sent"
    return None


def attach(cursor, clip_id, message_id):
    """Link the clip to its message. False when another send got it first (the caller rolls back)."""
    cursor.execute(
        "UPDATE voice_clips SET message_id = %s WHERE clip_id = %s AND message_id IS NULL",
        (message_id, clip_id),
    )
    return cursor.rowcount == 1


def _drop_files(clip_ids):
    """Ask speech to delete the files. Returns the ids it could not delete."""
    failed = []
    for cid in clip_ids:
        try:
            status, _ = speech_client.call_json("DELETE", f"/clips/{cid}")
        except speech_client.SpeechUnavailable:
            logger.warning("speech service down: clip %s left on disk", cid[:8])
            failed.append(cid)
            continue
        if status not in (200, 404):  # a 401 too: the two services may hold different secrets
            logger.warning("speech could not delete clip %s (%s)", cid[:8], status)
            failed.append(cid)
    return failed


RETRY_CREATED_AT = "2000-01-01 00:00:00"  # old enough for the next sweep to take it


def keep_for_retry(cursor, clips, created_at=RETRY_CREATED_AT):
    """A deleted clip whose file is still on disk ([(clip_id, campaign_id)]) gets a bare row back:
    nobody's, unsent, no transcript, so nobody can play or send it and the daily sweep deletes
    the file once the speech service answers."""
    ensure_voice_clips_table(cursor)
    for cid, campaign_id in clips:
        cursor.execute("DELETE FROM voice_clips WHERE clip_id = %s", (cid,))
        cursor.execute(
            "INSERT INTO voice_clips (clip_id, campaign_id, user_id, created_at) VALUES (%s, %s, 0, %s)",
            (cid, campaign_id, created_at),
        )


def keep_failed_upload(cursor, clip_id, campaign_id):
    """The upload gave no answer, but the speech service may still be writing the file. The row is
    dated now, so the sweep takes it a day later and not before the file is there."""
    from datetime import datetime, timezone

    keep_for_retry(cursor, [(clip_id, campaign_id)], _utc_str(datetime.now(timezone.utc)))


def forget_message_clips(cursor, message_ids):
    """Delete the clips sent with these messages (rows and files). Returns the clip ids."""
    ids = [int(i) for i in (message_ids or [])]
    if not ids:
        return []
    ensure_voice_clips_table(cursor)
    ph = ", ".join(["%s"] * len(ids))
    cursor.execute(f"SELECT clip_id, campaign_id FROM voice_clips WHERE message_id IN ({ph})", tuple(ids))
    owner = {r["clip_id"]: r["campaign_id"] for r in cursor.fetchall()}
    gone = list(owner)
    cursor.execute(f"DELETE FROM voice_clips WHERE message_id IN ({ph})", tuple(ids))
    keep_for_retry(cursor, [(c, owner[c]) for c in _drop_files(gone)])
    return gone


def forget_campaign_clips(cursor, campaign_id):
    """Delete the rows of every clip of a chronicle (sent or not). Returns the clip ids; the
    caller deletes the files after its commit (drop_files), so a failed delete keeps them, and
    gives the ids drop_files returns to keep_for_retry."""
    ensure_voice_clips_table(cursor)
    cursor.execute("SELECT clip_id FROM voice_clips WHERE campaign_id = %s", (campaign_id,))
    gone = [r["clip_id"] for r in cursor.fetchall()]
    cursor.execute("DELETE FROM voice_clips WHERE campaign_id = %s", (campaign_id,))
    return gone


def forget_sent_clips(cursor, campaign_id):
    """Delete the rows of the chronicle's sent clips (attached to a message) and clear the
    messages' clip_id. Unsent drafts are left to the orphan sweep. Returns the clip ids; the caller
    deletes the files after its commit (drop_files) and gives the ones that stayed to keep_for_retry."""
    ensure_voice_clips_table(cursor)
    cursor.execute(
        "SELECT clip_id FROM voice_clips WHERE campaign_id = %s AND message_id IS NOT NULL", (campaign_id,)
    )
    gone = [r["clip_id"] for r in cursor.fetchall()]
    for cid in gone:
        cursor.execute("UPDATE messages SET clip_id = NULL, clip_ms = NULL WHERE clip_id = %s", (cid,))
        cursor.execute("DELETE FROM voice_clips WHERE clip_id = %s", (cid,))
    return gone


def drop_files(clip_ids):
    """Delete clip files (after the rows are committed). Returns the ids that could not go."""
    return _drop_files(clip_ids)


ORPHAN_HOURS = 24


def _utc_str(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def sweep_orphans(cursor, hours=ORPHAN_HOURS, now=None):
    """Clips recorded but never sent, older than `hours`: rows and files go. Returns the ids."""
    from datetime import datetime, timedelta, timezone

    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    ensure_voice_clips_table(cursor)
    cursor.execute(
        "SELECT clip_id FROM voice_clips WHERE message_id IS NULL AND created_at < %s",
        (_utc_str(now - timedelta(hours=hours)),),
    )
    gone = [r["clip_id"] for r in cursor.fetchall()]
    if not gone:
        return []
    # rows first, only those still unsent (one may have been sent since the select)
    ph = ", ".join(["%s"] * len(gone))
    cursor.execute(f"SELECT * FROM voice_clips WHERE message_id IS NULL AND clip_id IN ({ph})", tuple(gone))
    rows = {r["clip_id"]: dict(r) for r in cursor.fetchall()}
    gone = list(rows)
    if not gone:
        return []
    ph = ", ".join(["%s"] * len(gone))
    cursor.execute(f"DELETE FROM voice_clips WHERE message_id IS NULL AND clip_id IN ({ph})", tuple(gone))
    cursor.execute(f"SELECT clip_id FROM voice_clips WHERE clip_id IN ({ph})", tuple(gone))
    sent = {r["clip_id"] for r in cursor.fetchall()}  # sent in between: not ours to delete
    gone = [c for c in gone if c not in sent]
    # a row whose file could not be deleted comes back, so the next sweep tries again
    failed = set(_drop_files(gone))
    for cid in failed:
        row = rows[cid]
        cols = ", ".join(row)
        cursor.execute(f"INSERT INTO voice_clips ({cols}) VALUES ({', '.join(['%s'] * len(row))})", tuple(row.values()))
    return [c for c in gone if c not in failed]


def minutes_today(cursor, now=None):
    """[{user_id, username, clips, minutes}] recorded since midnight UTC, most first."""
    from datetime import datetime, timezone

    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    ensure_voice_clips_table(cursor)
    cursor.execute(
        "SELECT c.user_id, u.username, COUNT(*) AS n, COALESCE(SUM(c.duration_ms), 0) AS ms "
        "FROM voice_clips c LEFT JOIN users u ON u.id = c.user_id "
        "WHERE c.created_at >= %s AND c.user_id <> 0 "
        "GROUP BY c.user_id, u.username ORDER BY ms DESC",
        (_utc_str(now.replace(hour=0, minute=0, second=0, microsecond=0)),),
    )
    return [{"user_id": r["user_id"], "username": r.get("username"), "clips": int(r["n"]),
             "minutes": round(int(r["ms"] or 0) / 60000, 1)} for r in cursor.fetchall()]


def sweep_loop(app, every_seconds=86400):
    """Background thread: sweep on start, then daily. Never raises."""
    import time

    from database import get_db

    while True:
        try:
            with app.app_context():
                conn = get_db()
                try:
                    gone = sweep_orphans(conn.cursor())
                    conn.commit()
                finally:
                    conn.close()
            if gone:
                logger.info("voice: %d unsent clips older than %d h removed", len(gone), ORPHAN_HOURS)
        except Exception as e:  # noqa: BLE001
            logger.warning("voice clip sweep failed: %s", type(e).__name__)
        time.sleep(every_seconds)
