"""Chat rooms: what a member may post and read (routes/messages.py, dice and chronicle routes).

The route tests need a real PostgreSQL with the schema loaded (SRAI_TEST_PG_DSN, as in
test_assistant_grants.py); everything they add is deleted at the end.
"""

import base64
import json
import os
import time

import pytest

from services import message_actions
from services.chat_images import decode_data_url, image_ref_sql, load_image
from services.play_suspension import suspension_for

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 300
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()


def test_reply_excerpt_is_fast_on_long_runs_of_spaces():
    t0 = time.perf_counter()
    message_actions.reply_excerpt("[[roll:" + " " * 100_000 + "x\n")
    message_actions.reply_excerpt("[[roll:" * 20_000)
    assert time.perf_counter() - t0 < 1
    assert message_actions.reply_excerpt("Try: [[roll:  Wits + Awareness | 5 dice ]] now") == "Try: Wits + Awareness now"


def test_only_raster_pictures_are_served():
    assert decode_data_url(PNG_URL) == ("image/png", PNG)
    assert decode_data_url("data:image/JPG;base64,AAAA") == ("image/jpeg", b"\0\0\0")
    for bad in (None, "", "https://example.org/a.png", "data:image/svg+xml;base64,AAAA",
                "data:text/html;base64,AAAA", "data:image/png;base64,***"):
        assert decode_data_url(bad) is None
    assert "%" not in image_ref_sql("user", "u.id", "u.player_avatar_url")  # goes into queries with params


class OneRow:
    def __init__(self, row):
        self.row = row

    def execute(self, *a):
        pass

    def fetchone(self):
        return self.row


def test_picture_links_need_the_whole_key():
    assert load_image(OneRow({"url": PNG_URL}), "user", 1, "") is None
    assert load_image(OneRow({"url": PNG_URL}), "locations", 1, "a" * 32) is None
    assert load_image(OneRow(None), "user", 1, "a" * 32) is None


def test_suspension_for():
    row = {"user_id": 3, "play_suspended": True, "play_suspension_reason_code": None, "play_suspension_message": " Talk to me "}
    held = suspension_for(OneRow(row), 9)
    assert held["error_code"] == "character_suspended" and held["message"] == "Talk to me"
    assert suspension_for(OneRow(row), 9, 3) and suspension_for(OneRow(row), 9, 4) is None
    assert suspension_for(OneRow({**row, "play_suspended": False}), 9) is None
    assert suspension_for(OneRow(row), None) is None


def test_a_nul_character_is_a_bad_request(monkeypatch):
    pytest.importorskip("psycopg2")
    from flask import Flask
    from flask_jwt_extended import JWTManager, create_access_token

    from routes import messages

    def no_db():
        raise AssertionError("refused before the database")

    monkeypatch.setattr(messages, "get_db", no_db)
    app = Flask(__name__)
    app.config.update(JWT_SECRET_KEY="unit-test-secret-key-of-enough-length", TESTING=True)
    JWTManager(app)
    app.register_blueprint(messages.messages_bp, url_prefix="/api")
    with app.app_context():
        headers = {"Authorization": f"Bearer {create_access_token(identity='3')}"}
    for body in ({"content": "x\x00y"}, {"content": "Hello", "original": {"text": "Γεια\x00", "lang": "el"}}):
        r = app.test_client().post("/api/campaigns/1/locations/1", json=body, headers=headers)
        assert r.status_code == 400, r.get_json()


# --- against a real PostgreSQL ----------------------------------------------------------------

PG_DSN = os.environ.get("SRAI_TEST_PG_DSN")
needs_pg = pytest.mark.skipif(not PG_DSN, reason="SRAI_TEST_PG_DSN not set")


@pytest.fixture
def world(monkeypatch):
    psycopg2 = pytest.importorskip("psycopg2")
    import psycopg2.extras
    from flask import Flask
    from flask_jwt_extended import JWTManager, create_access_token

    import services.ooc_monitor as ooc_monitor
    import services.rag_service as rag_service
    from routes import campaigns, dice, messages

    monkeypatch.setenv("DATABASE_TYPE", "postgresql")

    def connect():
        conn = psycopg2.connect(PG_DSN)
        conn.cursor_factory = psycopg2.extras.RealDictCursor
        return conn

    class Monitor:
        last_warning = None

        def check_user_ban(self, *a):
            return False, ""

        def check_message(self, **k):
            return False, None, False

    for mod in (campaigns, dice, messages):
        monkeypatch.setattr(mod, "get_db", connect)
    monkeypatch.setattr(ooc_monitor, "create_ooc_monitor", Monitor)
    monkeypatch.setattr(rag_service, "queue_message_embedding", lambda **k: None)
    monkeypatch.setattr(messages, "assistant_post_allowed", lambda *a: True)

    db = connect()
    db.autocommit = True
    cur = db.cursor()

    def one(sql, *params):
        cur.execute(sql + " RETURNING id", params)
        return cur.fetchone()["id"]

    tag = f"rm{time.time_ns()}"
    user = lambda name, role="player": one(  # noqa: E731
        "INSERT INTO users (username, email, password_hash, role) VALUES (%s, %s, 'x', %s)",
        f"{tag}{name}", f"{tag}{name}@example.org", role)
    w = type("W", (), {})()
    w.admin, w.st, w.pat, w.eve = user("a", "admin"), user("s"), user("p"), user("e")
    w.camp = one("INSERT INTO campaigns (name, description, game_system, created_by, rules_edition) VALUES ('A', '', 'vampire', %s, 'v5')", w.st)
    other = one("INSERT INTO campaigns (name, description, game_system, created_by) VALUES ('B', '', 'vampire', %s)", w.eve)
    w.room = one("INSERT INTO locations (name, type, campaign_id, created_by) VALUES ('Elysium', 'custom', %s, %s)", w.camp, w.st)
    char = lambda name, uid, camp: one(  # noqa: E731
        "INSERT INTO characters (name, system_type, attributes, skills, background, user_id, campaign_id) "
        "VALUES (%s, 'vampire', '{}', '{}', '', %s, %s)", name, uid, camp)
    w.mara, w.foreign = char("Mara", w.pat, w.camp), char("EveChar", w.eve, other)
    cur.execute("INSERT INTO campaign_players (campaign_id, user_id, active_character_id) VALUES (%s, %s, %s)", (w.camp, w.pat, w.mara))
    w.cur = cur

    app = Flask(__name__)
    app.config.update(JWT_SECRET_KEY="unit-test-secret-key-of-enough-length", TESTING=True)
    JWTManager(app)
    app.register_blueprint(messages.messages_bp, url_prefix="/api")
    app.register_blueprint(dice.dice_bp, url_prefix="/api")
    app.register_blueprint(campaigns.campaigns_bp, url_prefix="/api/campaigns")
    client = app.test_client()
    with app.app_context():
        tokens = {u: create_access_token(identity=str(u)) for u in (w.admin, w.st, w.pat, w.eve)}
    w.client = client
    w.call = lambda uid, method, path, body=None: client.open(  # noqa: E731
        path, method=method, json=body, headers={"Authorization": f"Bearer {tokens[uid]}"})
    w.room_path = f"/api/campaigns/{w.camp}/locations/{w.room}"
    w.post = lambda uid, **body: w.call(uid, "POST", w.room_path, {"content": "Hello", **body})  # noqa: E731
    yield w
    cur.execute("DELETE FROM campaigns WHERE id = ANY(%s)", ([w.camp, other],))
    cur.execute("DELETE FROM users WHERE id = ANY(%s)", ([w.admin, w.st, w.pat, w.eve],))
    db.close()


@needs_pg
def test_message_types_and_length(world):
    w = world
    for uid in (w.pat, w.st):
        r = w.post(uid, message_type="system")
        assert r.status_code == 403 and r.get_json()["code"] == "system_message_forbidden"
    for bad in ("zzz", "dice", 5, ["ic"]):
        assert w.post(w.pat, message_type=bad).status_code == 400
    for good in ("ic", "ooc", "action", None):
        assert w.post(w.pat, message_type=good).status_code == 201
    assert w.post(w.admin, message_type="system").status_code == 201

    r = w.post(w.pat, content="x" * 8001)
    assert r.status_code == 400 and r.get_json()["code"] == "message_too_long" and r.get_json()["max_chars"] == 8000
    assert w.post(w.pat, content="x" * 8000).status_code == 201
    assert w.post(w.pat, content="x" * 20000, role="assistant").status_code == 201
    assert w.post(w.pat, content="x" * 32001, role="assistant").status_code == 400


@needs_pg
def test_a_storyteller_line_keeps_no_character(world):
    for cid in (world.foreign, 2_000_000_000):
        r = world.post(world.pat, role="assistant", character_id=cid)
        assert r.status_code == 201
        row = r.get_json()["data"]
        assert row["character_id"] is None and not row["character_name"]


@needs_pg
def test_a_suspended_character_is_not_played(world):
    w = world
    roll = w.call(w.pat, "POST", f"/api/campaigns/{w.camp}/roll", {"pool_size": 5, "character_id": w.mara})
    assert roll.status_code == 200, roll.get_json()
    roll_id = roll.get_json()["roll_id"]
    chronicle = f"/api/campaigns/{w.camp}"
    assert w.call(w.pat, "GET", chronicle).status_code == 200

    w.cur.execute("UPDATE characters SET play_suspended = TRUE, play_suspension_message = 'Wait' WHERE id = %s", (w.mara,))
    refused = [
        w.post(w.pat),
        w.post(w.pat, character_id=w.mara),
        w.call(w.pat, "POST", f"{chronicle}/roll", {"pool_size": 5, "character_id": w.mara}),
        w.call(w.pat, "POST", f"{chronicle}/roll", {"pool_size": 5, "location_id": w.room}),
        w.call(w.pat, "POST", f"{chronicle}/roll/{roll_id}/reroll", {"indices": [0]}),
        w.call(w.pat, "POST", f"{chronicle}/rouse", {"location_id": w.room, "speak_as": "character"}),
        w.call(w.pat, "POST", f"{chronicle}/roll/contested", {"attacker_pool": 3, "defender_pool": 3, "attacker_character_id": w.mara}),
        w.call(w.pat, "PUT", f"{chronicle}/my-playing-character", {"character_id": w.mara}),
        w.call(w.pat, "GET", chronicle),
    ]
    assert [(r.status_code, (r.get_json() or {}).get("error_code")) for r in refused] == [(403, "character_suspended")] * len(refused)
    # the player's own voice, and the Storyteller, are not held
    assert w.post(w.pat, speak_as="player").status_code == 201
    assert w.call(w.st, "GET", chronicle).status_code == 200
    # with no character chosen, the player's only one counts
    w.cur.execute("UPDATE campaign_players SET active_character_id = NULL WHERE campaign_id = %s", (w.camp,))
    assert w.call(w.pat, "GET", chronicle).status_code == 403
    w.cur.execute("UPDATE characters SET play_suspended = FALSE WHERE id = %s", (w.mara,))
    assert w.post(w.pat).status_code == 201


@needs_pg
def test_a_deleted_room_is_gone(world):
    w = world
    assert w.call(w.pat, "GET", w.room_path).status_code == 200
    w.cur.execute("UPDATE locations SET is_active = FALSE WHERE id = %s", (w.room,))
    assert w.post(w.pat).status_code == 404
    assert w.call(w.pat, "GET", w.room_path).status_code == 404
    assert w.call(w.pat, "GET", f"{w.room_path}/read-state?character_id={w.mara}").status_code == 404


@needs_pg
def test_the_unread_marker_skips_hidden_rolls_for_players(world):
    w = world
    w.cur.execute(
        "INSERT INTO messages (campaign_id, location_id, user_id, message_type, content, role, ai_message_kind) "
        "VALUES (%s, %s, %s, 'action', 'secret', 'user', 'dice_roll_hidden:1') RETURNING id", (w.camp, w.room, w.st))
    hidden = w.cur.fetchone()["id"]
    path = f"{w.room_path}/read-state?character_id={w.mara}"
    assert w.call(w.pat, "GET", path).get_json()["first_unread_message_id"] is None
    assert w.call(w.admin, "GET", path).get_json()["first_unread_message_id"] == hidden
    mark = lambda uid: w.call(uid, "POST", f"{w.room_path}/read-state",  # noqa: E731
                              {"character_id": w.mara, "last_read_message_id": hidden}).status_code
    assert (mark(w.pat), mark(w.admin)) == (404, 200)
    w.cur.execute("DELETE FROM location_reads WHERE character_id = %s", (w.mara,))
    shown = w.post(w.st, speak_as="staff").get_json()["data"]["id"]
    assert w.call(w.pat, "GET", path).get_json()["first_unread_message_id"] == shown


@needs_pg
def test_uploaded_pictures_are_links_in_chat_rows(world):
    w = world
    w.cur.execute("UPDATE users SET player_avatar_url = %s WHERE id = %s", (PNG_URL, w.pat))
    w.cur.execute("UPDATE characters SET portrait_url = 'https://example.org/p.png' WHERE id = %s", (w.mara,))
    assert w.post(w.pat).status_code == 201
    r = w.call(w.pat, "GET", f"{w.room_path}?recent=1")
    assert "data:image" not in json.dumps(r.get_json())
    row = r.get_json()[-1]
    assert row["character_portrait_url"] == "https://example.org/p.png"
    link = row["player_avatar_url"]
    assert link.startswith(f"/api/chat-images/user/{w.pat}?v=")
    pic = w.client.get(link)  # no session, as from an <img>
    assert pic.status_code == 200 and pic.data == PNG and pic.mimetype == "image/png"
    assert "immutable" in pic.headers["Cache-Control"] and pic.headers["X-Content-Type-Options"] == "nosniff"
    assert w.client.get(link[:-1] + ("0" if link[-1] != "0" else "1")).status_code == 404
    # every type that can be uploaded gets a link; any other data: URL is left out of the row
    for url, linked in ((PNG_URL.replace("png", "avif"), True), (PNG_URL.replace("png", "PNG"), True),
                        (PNG_URL.replace("png", "svg+xml"), False), ("DATA:text/plain,x", False)):
        w.cur.execute("UPDATE users SET player_avatar_url = %s WHERE id = %s", (url, w.pat))
        link = w.call(w.pat, "GET", f"{w.room_path}?recent=1").get_json()[-1]["player_avatar_url"]
        assert (w.client.get(link).data == PNG) if linked else (link is None)
