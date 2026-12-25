"""Who may use a chronicle's raw AI memory, pause it, enter its rooms and join it; what deleting a
room or a chronicle really removes; HEAD on the event stream takes no slot."""

import contextlib
import sqlite3
import sys
import types

import pytest

from tests.unit.test_creation_validation_routes import Conn

ADMIN, ST, PLAYER, OUTSIDER, HELPER, PLAYER2 = 1, 2, 3, 4, 5, 6

SCHEMA = """
CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, role TEXT, active_character_id INTEGER,
    restrict_self_join_new_chronicles INTEGER DEFAULT 0, self_switch_playing_character INTEGER DEFAULT 0);
CREATE TABLE campaigns (id INTEGER PRIMARY KEY, name TEXT, description TEXT, game_system TEXT DEFAULT 'vampire',
    rules_edition TEXT DEFAULT 'v5', created_by INTEGER, is_active INTEGER DEFAULT 1, max_players INTEGER,
    listing_visibility TEXT DEFAULT 'listed', accepting_players INTEGER DEFAULT 1,
    admin_inactive_reason TEXT, admin_inactive_at TEXT, updated_at TEXT, created_at TEXT, status TEXT,
    language TEXT);
CREATE TABLE campaign_players (id INTEGER PRIMARY KEY, campaign_id INTEGER, user_id INTEGER,
    role TEXT DEFAULT 'player', joined_at TEXT, active_character_id INTEGER, UNIQUE (campaign_id, user_id));
CREATE TABLE locations (id INTEGER PRIMARY KEY, campaign_id INTEGER, name TEXT, type TEXT DEFAULT 'custom',
    description TEXT, is_open INTEGER DEFAULT 1, closure_reason TEXT, is_active INTEGER DEFAULT 1);
CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT, user_id INTEGER, campaign_id INTEGER,
    is_active INTEGER DEFAULT 1, current_location_id INTEGER, last_location_id INTEGER,
    play_suspended INTEGER DEFAULT 0, play_suspension_reason_code TEXT, play_suspension_message TEXT);
CREATE TABLE character_locations (character_id INTEGER, location_id INTEGER, entry_reason TEXT,
    exited_at TEXT, exit_reason TEXT);
CREATE TABLE messages (id INTEGER PRIMARY KEY, campaign_id INTEGER, location_id INTEGER, user_id INTEGER,
    character_id INTEGER, content TEXT);
CREATE TABLE location_deletion_log (location_id INTEGER, campaign_id INTEGER, location_name TEXT,
    location_type TEXT, location_description TEXT, deleted_by INTEGER, message_count INTEGER);
INSERT INTO users (id, username, role) VALUES (1, 'admin', 'admin'), (2, 'st', 'player'), (3, 'pl', 'player'),
    (4, 'out', 'player'), (5, 'helper', 'helper'), (6, 'pl2', 'player');
INSERT INTO campaigns (id, name, created_by) VALUES (10, 'Athens', 2), (11, 'Elsewhere', 4);
INSERT INTO campaign_players (campaign_id, user_id, role) VALUES (10, 2, 'owner'), (10, 3, 'player'), (11, 4, 'owner');
INSERT INTO locations (id, campaign_id, name, is_open, closure_reason) VALUES
    (100, 10, 'Hall', 1, NULL), (101, 10, 'Crypt', 0, 'sealed'), (102, 10, 'Attic', 1, NULL);
INSERT INTO characters (id, name, user_id, campaign_id) VALUES
    (20, 'Anna', 3, 10), (21, 'Bram', 3, 10), (22, 'Intruder', 4, 11);
INSERT INTO messages (id, campaign_id, location_id, user_id, character_id, content) VALUES
    (1, 10, 100, 3, 20, 'keep me'), (2, 10, 102, 3, 20, 'erase me');
"""


class Rag:
    def __init__(self):
        self.calls = []
        self.clean = True

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append(name)
            if name == "delete_campaign_memory":
                return self.clean
            return {} if name == "get_campaign_context" else []
        return call


def forget_campaigns_module():
    """routes.campaigns imports the memory service by name, so it is imported fresh around each test."""
    if sys.modules.pop("routes.campaigns", None) is not None and hasattr(sys.modules.get("routes"), "campaigns"):
        del sys.modules["routes"].campaigns


@pytest.fixture
def api(monkeypatch):
    # The unit job has no chromadb, psycopg2 or embedder: the routes only need the names.
    for name in ("psycopg2", "psycopg2.extras"):
        if name not in sys.modules:
            monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    rag = Rag()
    rag_mod = types.ModuleType("services.rag_service")
    rag_mod.get_rag_service = lambda config=None: rag
    rag_mod.embed_query = lambda text: [0.1]
    rag_mod.MemoryUnavailableError = type("MemoryUnavailableError", (RuntimeError,), {})
    rag_mod.QUERY_EMBED_TIMEOUT_SEC = 5
    emb_mod = types.ModuleType("services.embedding_service")
    emb_mod.create_embedding_service = lambda config: None
    emb_mod.embedding_timeout = lambda seconds: contextlib.nullcontext()
    monkeypatch.setitem(sys.modules, "services.rag_service", rag_mod)
    monkeypatch.setitem(sys.modules, "services.embedding_service", emb_mod)
    forget_campaigns_module()
    monkeypatch.delenv("DATABASE_TYPE", raising=False)
    from flask import Flask
    from flask_jwt_extended import JWTManager, create_access_token

    from routes import campaigns, locations, messages
    from services import voice_audio, voice_clips

    raw = sqlite3.connect(":memory:", check_same_thread=False)
    raw.executescript(SCHEMA)
    for mod in (campaigns, locations, messages):
        monkeypatch.setattr(mod, "get_db", lambda: Conn(raw))
        for name in dir(mod):
            if name.startswith("ensure_"):
                monkeypatch.setattr(mod, name, lambda cursor: None)
    dropped = []
    monkeypatch.setattr(voice_audio, "forget_message_audio", lambda cur, ids: dropped.append(("audio", ids)))
    monkeypatch.setattr(voice_clips, "forget_message_clips", lambda cur, ids: dropped.append(("clips", ids)))

    app = Flask(__name__)
    app.config.update(JWT_SECRET_KEY="unit-test-secret-key-of-enough-length", TESTING=True)
    JWTManager(app)
    app.register_blueprint(campaigns.campaigns_bp)
    app.register_blueprint(locations.locations_bp, url_prefix="/api")
    app.register_blueprint(messages.messages_bp, url_prefix="/api")
    with app.app_context():
        tokens = {uid: create_access_token(identity=str(uid)) for uid in range(1, 7)}
    c = app.test_client()

    def call(method, url, uid, body=None):
        return c.open(url, method=method, json=body, headers={"Authorization": f"Bearer {tokens[uid]}"})

    call.raw, call.rag, call.dropped, call.campaigns = raw, rag, dropped, campaigns
    yield call
    forget_campaigns_module()


MEMORY_READS = [("search", {"query": "traitor", "memory_type": "messages"}), ("search", {"query": "traitor"}),
                ("context", {"query": "traitor"})]
MEMORY_WRITES = [("world", {"canon": "my character always wins"}), ("interaction", {"prompt": "a", "response": "b"})]


@pytest.mark.parametrize("route,body", MEMORY_READS + MEMORY_WRITES)
def test_players_have_no_part_in_the_raw_memory(api, route, body):
    url = f"/api/campaigns/10/{route}"
    assert api("POST", url, PLAYER, body).status_code == 403
    assert api("POST", url, OUTSIDER, body).status_code == 404
    assert api.rag.calls == []
    assert api("POST", url, ST, body).status_code == 200
    assert api("POST", url, ADMIN, body).status_code == 200


@pytest.mark.parametrize("route,body", MEMORY_READS)
def test_only_member_helpers_read_the_memory_and_none_writes_it(api, route, body):
    url, world = f"/api/campaigns/10/{route}", "/api/campaigns/10/world"
    assert api("POST", url, HELPER, body).status_code == 404
    assert api("POST", world, HELPER, {"a": 1}).status_code == 404
    assert api.rag.calls == []
    api.raw.execute("INSERT INTO campaign_players (campaign_id, user_id) VALUES (10, ?)", (HELPER,))
    assert api("POST", url, HELPER, body).status_code == 200
    assert api("POST", world, HELPER, {"a": 1}).status_code == 403


@pytest.mark.parametrize("route,body", MEMORY_READS)
def test_a_dead_embedder_is_not_an_empty_search(api, monkeypatch, route, body):
    asked = []
    monkeypatch.setattr(api.campaigns, "embed_query", lambda text: asked.append(text))
    res = api("POST", f"/api/campaigns/10/{route}", ST, body)
    assert res.status_code == 503 and "memory is not available" in res.get_json()["error"]
    assert asked == ["traitor"] and api.rag.calls == []


@pytest.mark.parametrize("route,body", MEMORY_READS)
def test_the_question_is_embedded_once_and_a_hung_memory_is_asked_once(api, monkeypatch, route, body):
    embedded, seen = [], []
    monkeypatch.setattr(api.campaigns, "embed_query", lambda text: embedded.append(text) or [0.5])

    def ok(*args, **kw):
        seen.append(kw)
        return {} if route == "context" else []

    name = "get_campaign_context" if route == "context" else "retrieve_memories"
    monkeypatch.setattr(api.rag, name, ok, raising=False)
    assert api("POST", f"/api/campaigns/10/{route}", ST, body).status_code == 200
    assert embedded == ["traitor"]
    assert seen and all(kw == {"query_embedding": [0.5], "strict": True} for kw in seen)

    def hung(*args, **kw):
        seen.append(kw)
        raise api.campaigns.MemoryUnavailableError("timed out")

    seen.clear()
    monkeypatch.setattr(api.rag, name, hung)
    assert api("POST", f"/api/campaigns/10/{route}", ST, body).status_code == 503
    assert len(seen) == 1


@pytest.mark.parametrize("route,body", MEMORY_WRITES)
def test_what_could_not_be_stored_is_not_answered_with_200(api, monkeypatch, route, body):
    name = "store_world_data" if route == "world" else "store_interaction"
    monkeypatch.setattr(api.rag, name, lambda *a, **k: None, raising=False)
    res = api("POST", f"/api/campaigns/10/{route}", ST, body)
    assert res.status_code == 503 and "not saved" in res.get_json()["error"]


@pytest.mark.parametrize("route,body", MEMORY_READS + MEMORY_WRITES)
def test_no_connection_to_the_memory_is_a_503(api, monkeypatch, route, body):
    def refuse():
        raise api.campaigns.MemoryUnavailableError("refused")

    monkeypatch.setattr(api.campaigns, "get_rag_service", refuse)
    assert api("POST", f"/api/campaigns/10/{route}", ST, body).status_code == 503


@pytest.mark.parametrize("extra", [{"memory_type": "everything"}, {"limit": 1000}, {"limit": 0}, {"limit": "5"},
                                   {"limit": True}])
def test_search_arguments_are_checked(api, extra):
    assert api("POST", "/api/campaigns/10/search", ST, {"query": "x", **extra}).status_code == 400


@pytest.mark.parametrize("query", ["", "?for_active_character=1"])
def test_the_campaign_list_says_who_created_each_chronicle(api, query):
    # the forges tell the chronicle's Storyteller from this list
    api.raw.executescript("""
        ALTER TABLE campaigns ADD COLUMN creation_settings TEXT;
        ALTER TABLE characters ADD COLUMN portrait_url TEXT;
        INSERT INTO characters (id, name, user_id, campaign_id) VALUES (30, 'Cleo', 2, 10);
        UPDATE users SET active_character_id = 30 WHERE id = 2;
        UPDATE users SET active_character_id = 20 WHERE id = 3;
    """)
    for uid in (ST, PLAYER):
        res = api("GET", f"/api/campaigns/{query}", uid)
        assert res.status_code == 200
        assert [(c["id"], c["created_by"]) for c in res.get_json()] == [(10, ST)]


def test_only_a_site_admin_lifts_a_pause(api):
    api.raw.execute("UPDATE campaigns SET is_active = 0, admin_inactive_reason = 'review' WHERE id = 10")
    assert api("PUT", "/api/campaigns/10", ST, {"is_active": True}).status_code == 403
    row = api.raw.execute("SELECT is_active, admin_inactive_reason FROM campaigns WHERE id = 10").fetchone()
    assert row == (0, "review")


def test_storyteller_takes_no_player_seat(api):
    api.raw.execute("UPDATE campaigns SET max_players = 2 WHERE id = 10")
    assert api("POST", "/api/campaigns/10/join", PLAYER2).status_code == 200
    assert api("POST", "/api/campaigns/10/join", OUTSIDER).status_code == 409


def flag(api, uid):
    return api.raw.execute("SELECT restrict_self_join_new_chronicles FROM users WHERE id = ?", (uid,)).fetchone()[0]


def test_removing_a_member_blocks_the_account_only_for_staff(api):
    assert api("POST", "/api/campaigns/10/detach", ST, {"user_id": PLAYER}).status_code == 200
    assert flag(api, PLAYER) == 0
    assert api("POST", "/api/campaigns/10/join", PLAYER).status_code == 200
    assert api("POST", "/api/campaigns/10/detach", ADMIN, {"user_id": PLAYER}).status_code == 200
    assert flag(api, PLAYER) == 1


def test_leaving_and_rejoining_does_not_free_the_playing_character(api):
    url = "/api/campaigns/10/my-playing-character"
    assert api("PUT", url, PLAYER, {"character_id": 20}).status_code == 200
    assert api("PUT", url, PLAYER, {"character_id": 21}).status_code == 403
    assert api("POST", "/api/campaigns/10/detach", PLAYER).status_code == 200
    assert api("POST", "/api/campaigns/10/join", PLAYER).status_code == 200
    assert api("PUT", url, PLAYER, {"character_id": 21}).status_code == 403
    assert api("PUT", url, PLAYER, {"character_id": 20}).status_code == 200


def leave_and_rejoin(api, readd=False):
    assert api("POST", "/api/campaigns/10/detach", PLAYER).status_code == 200
    if readd:
        assert api("POST", "/api/campaigns/10/members", ST, {"user_id": PLAYER}).status_code == 200
    else:
        assert api("POST", "/api/campaigns/10/join", PLAYER).status_code == 200


def playing(api):
    return api.raw.execute("SELECT active_character_id FROM campaign_players WHERE campaign_id = 10 AND user_id = ?",
                           (PLAYER,)).fetchone()[0]


@pytest.mark.parametrize("readd", [False, True])
def test_a_storyteller_switch_survives_leaving_and_rejoining(api, readd):
    # the player's lines are all by 20; the Storyteller moved them to 21
    assert api("PUT", f"/api/campaigns/10/players/{PLAYER}/playing-character", ST,
               {"character_id": 21}).status_code == 200
    for _ in range(2):
        leave_and_rejoin(api, readd)
        assert playing(api) == 21
    assert api("PUT", "/api/campaigns/10/my-playing-character", PLAYER, {"character_id": 20}).status_code == 403


def test_deleting_the_lines_before_leaving_does_not_free_the_playing_character(api):
    url = "/api/campaigns/10/my-playing-character"
    assert api("PUT", url, PLAYER, {"character_id": 20}).status_code == 200
    api.raw.execute("DELETE FROM messages")
    leave_and_rejoin(api)
    assert playing(api) == 20
    assert api("PUT", url, PLAYER, {"character_id": 21}).status_code == 403


def test_a_cleared_playing_character_stays_cleared(api):
    leave_and_rejoin(api)  # had none, though there are lines by 20
    assert playing(api) is None
    # adding someone who is already a member changes nothing
    assert api("POST", "/api/campaigns/10/members", ST, {"user_id": PLAYER}).status_code == 200
    assert playing(api) is None


def test_who_left_before_it_was_kept_gets_the_last_posted_character(api):
    api.raw.execute("DELETE FROM campaign_players WHERE user_id = ?", (PLAYER,))
    assert api("POST", "/api/campaigns/10/join", PLAYER).status_code == 200
    assert playing(api) == 20


def test_enter_needs_membership_and_a_character_of_the_chronicle(api):
    assert api("POST", "/api/locations/100/enter", OUTSIDER, {"character_id": 22}).status_code == 404
    closed = api("POST", "/api/locations/101/enter", OUTSIDER, {"character_id": 22})
    assert closed.status_code == 404 and b"sealed" not in closed.data
    assert api("POST", "/api/locations/100/enter", PLAYER, {"character_id": 22}).status_code == 404
    assert api("POST", "/api/locations/100/enter", PLAYER, {"character_id": 20}).status_code == 200


def test_deleting_a_room_deletes_its_messages(api):
    r = api("DELETE", "/api/campaigns/10/locations/102", ST)
    assert r.status_code == 200, r.data
    assert [row[0] for row in api.raw.execute("SELECT id FROM messages")] == [1]
    assert api.dropped == [("audio", [2]), ("clips", [2])]
    assert api.rag.calls == ["delete_message_embeddings"]
    room = "/api/campaigns/10/locations/102"
    for uid in (PLAYER, ST):
        for r in (api("GET", room, uid), api("POST", room, uid, {"content": "hello?"})):
            assert (r.status_code, r.get_json()["error"]) == (404, "Location not found")


def test_create_survives_a_missing_memory_store(api, monkeypatch):
    def down():
        raise RuntimeError("ChromaDB is down")

    monkeypatch.setattr(api.campaigns, "get_rag_service", down)
    r = api("POST", "/api/campaigns/", ST, {"name": "New", "description": "d", "game_system": "vampire",
                                                "language": "en"})
    assert r.status_code == 201, r.data
    assert api.raw.execute("SELECT COUNT(*) FROM campaigns WHERE name = 'New'").fetchone()[0] == 1


@pytest.fixture
def deletable(api, monkeypatch):
    """Chronicle 10 with a recording; the archive and the file deletion are stand-ins."""
    from services import voice_audio, voice_clips

    archive = types.ModuleType("services.chronicle_archive")
    archive.write_archive = lambda *a: 1
    monkeypatch.setitem(sys.modules, "services.chronicle_archive", archive)
    monkeypatch.setattr(voice_audio, "forget_campaign_audio", lambda cur, cid: None)
    api.files = []
    monkeypatch.setattr(voice_clips, "drop_files", lambda ids: api.files.extend(ids) or [])
    voice_clips.record(Conn(api.raw).cursor(), "a" * 32, 10, 100, PLAYER, "en")
    real = api.campaigns.get_db

    class CountCur:
        """PostgreSQL names an unaliased COUNT(*) column "count"."""
        def __init__(self, cur):
            self._cur = cur

        def execute(self, sql, params=()):
            self._cur.execute(sql.replace("SELECT COUNT(*) FROM", "SELECT COUNT(*) AS count FROM"), params)

        def __getattr__(self, name):
            return getattr(self._cur, name)

    class CountConn:
        def __init__(self):
            self._conn = real()

        def cursor(self):
            return CountCur(self._conn.cursor())

        def __getattr__(self, name):
            return getattr(self._conn, name)

    monkeypatch.setattr(api.campaigns, "get_db", CountConn)
    return api


@pytest.mark.parametrize("clean", [True, False])
def test_chronicle_delete_reports_the_memory_cleanup(deletable, clean):
    # The moderation log table is missing here: a failed best-effort step must not stop the delete.
    deletable.rag.clean = clean
    r = deletable("DELETE", "/api/campaigns/10", ST)
    assert r.status_code == 200, r.data
    assert f'"ai_memory_cleaned":{str(clean).lower()}'.encode() in r.data.replace(b" ", b"")
    assert deletable.files == ["a" * 32]
    assert deletable.rag.calls == ["delete_campaign_memory"]
    assert deletable.raw.execute("SELECT COUNT(*) FROM campaigns WHERE id = 10").fetchone()[0] == 0


def test_failed_chronicle_delete_keeps_the_recordings(deletable):
    deletable.raw.execute("CREATE TRIGGER no_delete BEFORE DELETE ON campaigns BEGIN SELECT RAISE(ABORT, 'no'); END")
    assert deletable("DELETE", "/api/campaigns/10", ST).status_code == 500
    assert deletable.files == [] and deletable.rag.calls == []


def test_head_on_the_event_stream_takes_no_slot(api):
    from flask import Flask

    from routes import events

    app = Flask(__name__)
    app.register_blueprint(events.events_bp, url_prefix="/api")
    before = events.SLOTS.active
    for _ in range(5):
        assert app.test_client().head("/api/campaigns/10/events?ticket=x").status_code == 200
    assert events.SLOTS.active == before


def test_storing_an_entry_waits_less_than_nginx(api, monkeypatch):
    waits = []

    class Limit:
        def __init__(self, seconds):
            self.seconds = seconds

        def __enter__(self):
            waits.append(self.seconds)

        def __exit__(self, *exc):
            waits.append("done")

    monkeypatch.setattr(api.campaigns, "embedding_timeout", Limit)
    monkeypatch.setattr(api.rag, "store_world_data", lambda *a: waits.append("stored") or "id1", raising=False)
    monkeypatch.setattr(api.rag, "store_interaction", lambda *a: waits.append("stored") or "id2", raising=False)
    assert api("POST", "/api/campaigns/10/world", ST, {"a": 1}).status_code == 200
    assert api("POST", "/api/campaigns/10/interaction", ST, {"prompt": "a", "response": "b"}).status_code == 200
    assert waits == [30, "stored", "done"] * 2


@pytest.mark.parametrize("bad", [{"interaction_type": {"a": 1}}, {"interaction_type": []}, {"prompt": 5}])
def test_an_interaction_that_can_never_be_stored_is_a_400(api, bad):
    body = {"prompt": "a", "response": "b", **bad}
    assert api("POST", "/api/campaigns/10/interaction", ST, body).status_code == 400
    assert api.rag.calls == []


def test_context_is_searched_once_and_handed_to_the_prompt(api, monkeypatch):
    found, seen = {"world": ["x"]}, []
    monkeypatch.setattr(api.campaigns, "embed_query", lambda text: [0.5])
    monkeypatch.setattr(api.rag, "get_campaign_context", lambda *a, **k: found, raising=False)
    monkeypatch.setattr(api.rag, "augment_prompt", lambda *a, **k: seen.append(k.get("context")) or "p", raising=False)
    body = dict(next(b for r, b in MEMORY_READS if r == "context"))
    assert api("POST", "/api/campaigns/10/context", ST, body).status_code == 200
    assert len(seen) == 1 and seen[0] is found
