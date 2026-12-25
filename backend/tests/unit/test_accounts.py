"""Accounts: bans that run out, name/email rules, who may edit whom, the archive account, tokens."""

import contextlib
import sqlite3
import types
from datetime import datetime, timedelta, timezone

import pytest

from services.account_bans import temporary_ban_over
from services.account_identity import (
    ARCHIVE_EMAIL,
    ARCHIVE_USERNAME,
    AccountFieldError,
    clean_email,
    clean_username,
)
from services.auth_security import account_key
from services.request_validation import RequestValidationError, image_data_url

SCHEMA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL, role TEXT DEFAULT 'player', is_active INTEGER DEFAULT 1,
    created_at TEXT, updated_at TEXT, last_login TEXT, display_timezone TEXT, player_avatar_url TEXT,
    active_character_id INTEGER, token_version INTEGER DEFAULT 0,
    allow_multi_campaign_play INTEGER DEFAULT 0, self_switch_playing_character INTEGER DEFAULT 0,
    restrict_self_join_new_chronicles INTEGER DEFAULT 0,
    ban_type TEXT, ban_until TEXT, ban_reason TEXT, banned_by INTEGER, banned_at TEXT
);
CREATE TABLE campaigns (id INTEGER PRIMARY KEY, created_by INTEGER);
CREATE TABLE characters (id INTEGER PRIMARY KEY, user_id INTEGER);
CREATE TABLE user_moderation_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, admin_id INTEGER, action TEXT,
    details TEXT, created_at TEXT
);
INSERT INTO users (id, username, email, password_hash, role) VALUES
    (1, 'admin', 'admin@example.org', 'pw', 'admin'), (2, 'helper', 'helper@example.org', 'pw', 'helper'),
    (3, 'alice', 'alice@example.org', 'pw', 'player'), (4, 'bob', 'bob@example.org', 'pw', 'player');
"""
PNG = "data:image/png;base64,iVBORw0KGgo="


# ---------------------------------------------------------------- rules without a database


def test_temporary_ban_over():
    now = datetime(2026, 5, 1, 12, 0)
    past, future = now - timedelta(minutes=1), now + timedelta(minutes=1)
    assert temporary_ban_over("temporary", past, now) is True
    assert temporary_ban_over("temporary", past.isoformat(), now) is True
    assert temporary_ban_over("temporary", future, now) is False
    assert temporary_ban_over("permanent", past, now) is False
    assert temporary_ban_over(None, past, now) is False
    assert temporary_ban_over("temporary", None, now) is False


@pytest.mark.parametrize("bad", [None, 5, {}, "", "  ", "ab", "a b c", "x" * 151, ARCHIVE_USERNAME, "IC_History_Archive "])
def test_bad_usernames(bad):
    with pytest.raises(AccountFieldError) as e:
        clean_username(bad)
    assert e.value.code == "USERNAME_INVALID"


@pytest.mark.parametrize("bad", [None, [], "", "notmail", "a b@c.d", "x" * 250 + "@a.bc", ARCHIVE_EMAIL.upper()])
def test_bad_emails(bad):
    with pytest.raises(AccountFieldError):
        clean_email(bad)


HIDDEN = ["\u200b", "\u00ad", "\u2060", "\u200f", "\u202e", "\ufeff", "\u0000", "\u0001", "\u007f", "\u034f",
          "\u115f", "\u3164", "\uffa0", "\u2800", "\ufe0f", "\U000e0100", "\U000e0041", "\ud800", "\ue000"]


@pytest.mark.parametrize("char", HIDDEN)
def test_characters_that_do_not_show_are_refused(char):
    for name in ("dtadmin" + char, char + "dtadmin", "dt" + char + "admin", char * 3):
        with pytest.raises(AccountFieldError):
            clean_username(name)
    with pytest.raises(AccountFieldError):
        clean_email(f"a{char}b@example.org")


def test_good_names_are_stripped():
    for name in ("Μαρία", "Дмитрий", "José", "王小明", "x_-.1"):
        assert clean_username(f" {name} ") == name
    assert clean_email(" a@b.gr ") == "a@b.gr"


def test_image_data_url():
    assert image_data_url(None, "x", 100) is None and image_data_url("", "x", 100) is None
    for good in (PNG, "data:image/JPG;base64,AAAA", "data:image/avif;base64,AAAA"):
        assert image_data_url(good, "x", 100) == good
    for bad in ("https://other.example/p.gif", "//other.example/p.gif", "data:text/html;base64,AAAA", 5,
                "data:image/svg+xml;base64,AAAA", "data:image/heic;base64,AAAA",
                PNG + '" onload="x', PNG + "A" * 100):
        with pytest.raises(RequestValidationError):
            image_data_url(bad, "x", 100)


# ---------------------------------------------------------------- routes


@pytest.fixture
def api(monkeypatch):
    pytest.importorskip("flask_jwt_extended")
    monkeypatch.delenv("DATABASE_TYPE", raising=False)
    from flask import Flask
    from flask_jwt_extended import JWTManager, create_access_token

    from routes import admin, auth, users
    from services import moderation_audit
    from tests.unit.downtime_fixtures import Conn

    raw = sqlite3.connect(":memory:", check_same_thread=False)
    raw.executescript(SCHEMA)
    for mod in (admin, auth, users, moderation_audit):
        monkeypatch.setattr(mod, "get_db", lambda: Conn(raw), raising=False)
        for name in [n for n in vars(mod) if n.startswith("ensure_")]:
            monkeypatch.setattr(mod, name, lambda cursor: None)
    events = []
    monkeypatch.setattr(auth, "log_auth_event", lambda event, **kw: events.append(event))
    monkeypatch.setattr(auth, "verify_password", lambda pw, h: h is not None and pw == h)
    monkeypatch.setattr(auth, "needs_rehash", lambda h: False)
    throttle = types.SimpleNamespace(store=None, locked_for=lambda c: 0, fail=lambda c: 0, clear=lambda c: None)
    monkeypatch.setattr(auth, "get_throttle", lambda: throttle)
    monkeypatch.setattr(auth, "is_known_ip", lambda *a: False)
    monkeypatch.setattr(auth, "remember_ip", lambda *a: None)

    app = Flask(__name__)
    app.config.update(JWT_SECRET_KEY="unit-test-secret-key-of-enough-length", TESTING=True)
    JWTManager(app)
    app.register_blueprint(auth.bp, url_prefix="/api/auth")
    app.register_blueprint(users.bp, url_prefix="/api/users")
    app.register_blueprint(admin.bp, url_prefix="/api/admin")
    with app.app_context():
        tokens = {uid: create_access_token(identity=str(uid)) for uid in (1, 2, 3, 4)}
    client = app.test_client()

    def call(method, url, uid=None, body=None):
        headers = {"Authorization": f"Bearer {tokens[uid]}"} if uid else {}
        return client.open("/api" + url, method=method, json=body, headers=headers)

    def sql(q, params=()):
        rows = raw.execute(q, params).fetchall()
        raw.commit()
        return rows

    def login(name):
        return call("POST", "/auth/login", None, {"username": name, "password": "pw"})

    return types.SimpleNamespace(call=call, sql=sql, login=login, events=events)


def _ban(api, uid=3, **body):
    r = api.call("POST", f"/admin/users/{uid}/ban", 1, {"ban_type": "temporary", "duration_hours": 1, **body})
    assert r.status_code == 200, r.get_json()


def _expire(api, uid=3):
    api.sql("UPDATE users SET ban_until = ? WHERE id = ?", ((datetime.now() - timedelta(days=2)).isoformat(" "), uid))


def test_login_after_a_temporary_ban_ran_out(api):
    _ban(api)
    assert api.login("alice").status_code == 403
    _expire(api)
    r = api.login("alice")
    assert r.status_code == 200, r.get_json()
    assert api.sql("SELECT is_active, ban_type, ban_until FROM users WHERE id = 3") == [(1, None, None)]
    assert "ban_expired" in api.events


def test_user_list_lifts_an_expired_ban(api):
    _ban(api)
    _expire(api)
    row = next(u for u in api.call("GET", "/admin/users", 1).get_json() if u["id"] == 3)
    assert (row["is_active"], row["is_banned"]) == (True, False)


def test_permanent_bans_and_deactivated_accounts_stay_off(api):
    _ban(api, ban_type="permanent")
    assert api.login("alice").status_code == 403
    # deactivated on purpose while a temporary ban was running
    _ban(api, uid=4)
    assert api.call("DELETE", "/users/4", 1).status_code == 200
    _expire(api, 4)
    assert api.login("bob").status_code == 403


def test_unknown_user_is_404(api):
    assert api.call("PUT", "/admin/users/999", 1, {"username": "nobody"}).status_code == 404
    assert api.call("POST", "/admin/users/999/ban", 1, {"ban_type": "permanent"}).status_code == 404
    assert api.call("POST", "/admin/users/999/unban", 1).status_code == 404


@pytest.mark.parametrize("url,uid", [("/users/3", 3), ("/admin/users/3", 1)])
def test_edits_follow_the_registration_rules(api, url, uid):
    for body in ({"username": ""}, {"username": "a b"}, {"username": None}, {"username": {"a": 1}},
                 {"username": ARCHIVE_USERNAME.upper()}, {"email": "junk"}, {"email": ARCHIVE_EMAIL}):
        assert api.call("PUT", url, uid, body).status_code == 400, body
    assert api.call("PUT", url, uid, {"username": "BOB"}).status_code == 409
    assert api.call("PUT", url, uid, {"email": "Bob@Example.org"}).status_code == 409
    assert api.sql("SELECT username, email FROM users WHERE id = 3") == [("alice", "alice@example.org")]
    assert api.call("PUT", url, uid, {"username": "Alice "}).status_code == 200
    assert api.sql("SELECT username FROM users WHERE id = 3") == [("Alice",)]


@pytest.mark.parametrize("url,uid", [("/users/3", 3), ("/admin/users/3", 1)])
def test_final_sigma_is_the_same_name(api, url, uid):
    api.sql("UPDATE users SET username = 'νικος' WHERE id = 4")
    for name in ("ΝΙΚΟΣ", "νικοσ", "Νικος"):
        assert account_key(name) == account_key("νικος")
        assert api.call("PUT", url, uid, {"username": name}).status_code == 409, name


LOOKALIKES = [
    ("dtadmin", "dt\u0430dmin"),             # Cyrillic a
    ("dtadmin", "dtadmi\u03b7"),             # Greek eta
    ("DTAdmin", "d\u03c4\u03b1dm\u03b9n"),       # Greek tau, alpha, iota; other letter case
    ("dtadmin", "\uff44\uff54\uff41\uff44\uff4d\uff49\uff4e"),  # full-width
    ("dtadmin", "\U0001d41dtadmin"),          # mathematical bold d
    ("dtadmin\u200b", "dtadmin"),            # an account from before the rule
    ("Anna", "\u0391\u039d\u039d\u0391"),       # ANNA in Greek capitals
    ("\u0391\u039d\u039d\u0391", "anna"),       # and the other way round
    ("\u03bd\u03af\u03ba\u03b7", "N\u00cdKH"),     # νίκη, its capitals in Latin letters
    ("Mike", "\u041c\u0456\u043a\u0435"),       # Cyrillic
    ("Yannis", "\u04aeannis"),               # Cyrillic straight U
    ("vasilis", "\u0475asilis"),             # Cyrillic izhitsa
    ("bob", "\u042cob"),                     # Cyrillic soft sign
    ("\u0393\u03b9\u03ce\u03c1\u03b3\u03bf\u03c2", "\u0413\u03b9\u03ce\u03c1\u03b3\u03bf\u03c2"),  # Γιώργος, Cyrillic Ge
    ("\u03a0\u03b1\u03cd\u03bb\u03bf\u03c2", "\u041f\u03b1\u03cd\u03bb\u03bf\u03c2"),  # Παύλος, Cyrillic Pe
    ("\u03a6\u03af\u03bb\u03b9\u03c0\u03c0\u03bf\u03c2", "\u0424\u03af\u03bb\u03b9\u03c0\u03c0\u03bf\u03c2"),  # Φίλιππος, Cyrillic Ef
]


@pytest.mark.parametrize("url,uid", [("/users/3", 3), ("/admin/users/3", 1)])
@pytest.mark.parametrize("theirs,mine", LOOKALIKES)
def test_a_look_alike_name_is_taken(api, url, uid, theirs, mine):
    api.sql("UPDATE users SET username = ? WHERE id = 4", (theirs,))
    r = api.call("PUT", url, uid, {"username": mine})
    assert (r.status_code, r.get_json()["code"]) == (409, "USERNAME_TAKEN")
    assert api.sql("SELECT username FROM users WHERE id = 3") == [("alice",)]


def test_names_in_another_alphabet_stay_free(api):
    api.sql("UPDATE users SET username = 'Νίκος' WHERE id = 4")
    for name in ("Νίκη", "Ελένη", "Κατερίνα", "Дмитрий", "Иван", "ΑΝΝΑ", "Nikos", "Маша"):
        assert api.call("PUT", "/users/3", 3, {"username": name}).status_code == 200, name


@pytest.mark.parametrize("url,uid", [("/users/3", 3), ("/admin/users/3", 1)])
def test_an_old_name_with_hidden_characters_still_works(api, url, uid):
    old = "alice\u200b"
    api.sql("UPDATE users SET username = ? WHERE id = 3", (old,))
    assert api.login(old).status_code == 200
    body = {"username": old, "email": "new@example.org"}
    assert api.call("PUT", url, uid, body).status_code == 200
    assert api.call("PUT", "/users/me", 3, {"player_avatar_url": PNG}).status_code == 200
    assert api.sql("SELECT username, email, player_avatar_url FROM users WHERE id = 3") == [(old, "new@example.org", PNG)]
    # its own look-alike is not somebody else's name
    assert api.call("PUT", url, uid, {"username": "alice"}).status_code == 200


def test_registration_refuses_a_name_that_shares_lockout_counters(api, monkeypatch):
    from routes import auth

    released = []
    monkeypatch.setattr(auth, "claim_invite_code", lambda code: "player")
    monkeypatch.setattr(auth, "release_invite_code", released.append)
    api.sql("UPDATE users SET username = 'νικος' WHERE id = 4")
    for name, email in (("ΝΙΚΟΣ", "new@example.org"), ("newname", "BOB@example.org"), ("\u0430dmin", "new@example.org")):
        r = api.call("POST", "/auth/register", None, {
            "username": name, "email": email, "password": "violet crow at noon", "invite_code": "code"})
        assert (r.status_code, r.get_json()["code"]) == (400, "ALREADY_REGISTERED")
    assert released == ["code"] * 3
    for name, email in (("admin\u200b", "new@example.org"), ("new\x00name", "new@example.org"), ("newname", "n\x00@example.org")):
        assert api.call("POST", "/auth/register", None, {
            "username": name, "email": email, "password": "violet crow at noon", "invite_code": "code"}).status_code == 400
    assert api.sql("SELECT COUNT(*) FROM users") == [(4,)]


def test_an_old_odd_name_does_not_block_other_edits(api):
    api.sql("UPDATE users SET username = 'a b' WHERE id = 3")
    r = api.call("PUT", "/admin/users/3", 1, {"username": "a b", "email": "new@example.org"})
    assert r.status_code == 200
    assert api.sql("SELECT username, email FROM users WHERE id = 3") == [("a b", "new@example.org")]


def test_only_admins_edit_other_people(api):
    assert api.call("PUT", "/users/1", 2, {"username": "nobody1"}).status_code == 403
    assert api.call("PUT", "/users/4", 3, {"username": "nobody1"}).status_code == 403
    assert api.call("PUT", "/users/4", 1, {"username": "robert"}).status_code == 200
    assert api.sql("SELECT user_id, admin_id FROM user_moderation_log") == [(4, 1)]


def test_avatar_on_another_server_is_refused(api):
    r = api.call("PUT", "/users/me", 3, {"player_avatar_url": "https://other.example/p.gif?who=1"})
    assert r.status_code == 400
    assert api.sql("SELECT player_avatar_url FROM users WHERE id = 3") == [(None,)]


def test_password_change_ignores_the_account_wide_lock(api, monkeypatch):
    from routes import auth

    seen = []
    monkeypatch.setattr(auth, "login_checks", lambda name, ip, known_ip=False: seen.append(known_ip) or [])
    api.call("POST", "/auth/change-password", 3, {"current_password": "nope", "new_password": "violet crow at noon"})
    assert seen == [True]


# ---------------------------------------------------------------- the archive account


def test_archive_account_is_never_somebody_elses(monkeypatch):
    monkeypatch.delenv("DATABASE_TYPE", raising=False)
    from services.user_account_delete import ArchiveAccountTaken, get_or_create_archive_user_id
    from tests.unit.downtime_fixtures import Cur

    monkeypatch.setattr(Cur, "lastrowid", property(lambda self: self._c.lastrowid), raising=False)
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    cur = Cur(conn)
    for column, value in (("username", ARCHIVE_USERNAME), ("email", ARCHIVE_EMAIL)):
        conn.execute(f"UPDATE users SET {column} = ? WHERE id = 3", (value,))
        with pytest.raises(ArchiveAccountTaken):
            get_or_create_archive_user_id(cur)
        conn.execute("UPDATE users SET username = 'alice', email = 'alice@example.org' WHERE id = 3")
    archive_id = get_or_create_archive_user_id(cur)
    assert archive_id not in (1, 2, 3, 4)
    assert get_or_create_archive_user_id(cur) == archive_id


def test_archive_account_cannot_be_edited_or_switched_on(api):
    api.sql("INSERT INTO users (id, username, email, password_hash, is_active) VALUES (9, ?, ?, 'x', 0)",
            (ARCHIVE_USERNAME, ARCHIVE_EMAIL))
    assert api.call("PUT", "/admin/users/9", 1, {"username": "other"}).status_code == 400
    assert api.call("PUT", "/users/9", 1, {"is_active": True}).status_code == 400
    assert api.call("POST", "/admin/users/9/unban", 1).status_code == 404
    assert api.sql("SELECT username, is_active FROM users WHERE id = 9") == [(ARCHIVE_USERNAME, 0)]


def test_archive_account_stays_off_after_an_old_temporary_ban(api):
    api.sql("INSERT INTO users (id, username, email, password_hash, is_active) VALUES (9, ?, ?, 'pw', 0)",
            (ARCHIVE_USERNAME, ARCHIVE_EMAIL))
    body = {"ban_type": "temporary", "duration_hours": 1}
    assert api.call("POST", "/admin/users/9/ban", 1, body).status_code == 400
    # a ban from before that was refused
    api.sql("UPDATE users SET ban_type = 'temporary' WHERE id = 9")
    _expire(api, 9)
    assert api.call("GET", "/admin/users", 1).status_code == 200
    assert api.login(ARCHIVE_USERNAME).status_code == 403
    assert api.sql("SELECT is_active FROM users WHERE id = 9") == [(0,)]
    # switched on by an old unban
    api.sql("UPDATE users SET is_active = 1 WHERE id = 9")
    assert api.login(ARCHIVE_USERNAME).status_code == 403


# ---------------------------------------------------------------- session tokens


def test_refresh_past_the_session_limit_is_refused(monkeypatch):
    from services import auth_tokens

    monkeypatch.setattr(auth_tokens, "_conn", lambda: pytest.fail("no database needed"))
    old = int(datetime.now(timezone.utc).timestamp()) - (auth_tokens.session_max_days() * 86400 + 5)
    assert auth_tokens.consume_refresh({"jti": "j", "fam": "f", "auth_time": old}) == ("expired", None)


def test_no_new_token_for_a_revoked_chain(monkeypatch):
    pytest.importorskip("flask_jwt_extended")
    from flask import Flask
    from flask_jwt_extended import JWTManager

    from services import auth_tokens

    statements = []
    revoked = {"value": True}

    class FakeCursor:
        def execute(self, sql, params=()):
            statements.append(sql)

        def fetchone(self):
            return {"x": 1} if revoked["value"] else None

    @contextlib.contextmanager
    def fake_conn():
        yield types.SimpleNamespace(cursor=FakeCursor)

    monkeypatch.setattr(auth_tokens, "_conn", fake_conn)
    monkeypatch.setattr(auth_tokens, "_is_pg", lambda: True)
    monkeypatch.setattr(auth_tokens.random, "random", lambda: 1.0)
    app = Flask(__name__)
    app.config.update(JWT_SECRET_KEY="unit-test-secret-key-of-enough-length")
    JWTManager(app)
    user = {"id": 3, "username": "alice", "role": "player", "token_version": 0}
    with app.app_context():
        assert auth_tokens.issue_tokens(user, family_id="fam") is None
        assert "pg_advisory_xact_lock" in statements[0]
        assert not any(s.startswith("INSERT") for s in statements)
        revoked["value"] = False
        assert auth_tokens.issue_tokens(user, family_id="fam")["refresh_token"]
        assert statements[-1].startswith("INSERT INTO auth_refresh_tokens")


def test_an_admin_cannot_ban_their_own_account(api):
    r = api.call("POST", "/admin/users/1/ban", 1, {"ban_type": "permanent"})
    assert r.status_code == 400
    assert api.sql("SELECT is_active FROM users WHERE id = 1") == [(1,)]


def test_a_nul_at_login_is_a_wrong_login(api):
    for creds in ({"username": "ali\x00ce", "password": "pw"}, {"username": "alice", "password": "p\x00w"}):
        r = api.call("POST", "/auth/login", None, creds)
        assert (r.status_code, r.get_json()["code"]) == (401, "INVALID_CREDENTIALS")
