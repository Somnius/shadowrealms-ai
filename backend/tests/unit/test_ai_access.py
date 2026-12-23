"""Who may use the AI routes: closed rooms, the raw AI memory, status routes, suspended play."""

import types

import pytest

from test_roll_explainer import ai_routes, client, stub_psycopg  # noqa: F401 - fixtures


class DB:
    """Answers the access queries of /api/ai/chat, /memory and the status routes."""

    open_now = 0

    def __init__(self, role="player", owner=99, is_open=True, room="ic", suspended=False):
        self.role, self.owner, self.is_open, self.room, self.suspended = role, owner, is_open, room, suspended

    def __call__(self):  # get_db()
        DB.open_now += 1
        return self

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        q = " ".join(sql.split())
        self.rows = []
        if "FROM ai_memory" in q:
            self.row, self.rows = None, [{"id": 1, "memory_type": "conversation", "content": "SECRET",
                                          "context": None, "created_at": None, "accessed_at": None}]
        elif "JOIN users u ON u.id = %s" in q:  # the memory route
            assert "c.created_by = u.id" in q and "'admin'" in q
            self.row = {"id": 3} if self.role == "admin" or self.owner == 7 else None
        elif "FROM locations l" in q:
            self.row = self.room and {"type": self.room, "is_open": self.is_open, "closure_reason": "",
                                      "game_system": "vampire"}
        elif "FROM campaigns c" in q:
            self.row = {"id": 3}
        elif "FROM campaigns" in q:
            self.row = {"created_by": self.owner}
        elif "FROM users" in q:
            self.row = {"role": self.role, "active_character_id": 5}
        elif "play_suspended" in q:
            self.row = {"user_id": 7, "play_suspended": self.suspended,
                        "play_suspension_reason_code": "custom", "play_suspension_message": "wait"}
        elif "FROM campaign_players" in q:
            self.row = {"active_character_id": 5}
        elif "FROM characters" in q:
            self.row = {"id": 5}
        else:
            raise AssertionError(q)

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows

    def close(self):
        DB.open_now -= 1


@pytest.fixture
def chat(client, ai_routes, monkeypatch):  # noqa: F811
    from services import reply_context

    DB.open_now = 0
    asked = []
    monkeypatch.setattr(ai_routes, "gpu_monitor_service", types.SimpleNamespace(
        get_performance_mode=lambda: types.SimpleNamespace(value="slow"),
        get_ai_response_config=lambda: {}, is_resource_limited=lambda: False))
    monkeypatch.setattr(reply_context, "build_reply_context", lambda *a: "")

    def fake_reply(*a, **k):
        asked.append(DB.open_now)
        return "Answer."

    monkeypatch.setattr(ai_routes, "generate_efficient_response", fake_reply)
    monkeypatch.setattr(ai_routes, "generate_ooc_room_response", lambda *a: None)
    monkeypatch.setattr(ai_routes, "store_ai_memory", lambda *a, **k: None)
    monkeypatch.setattr(ai_routes, "resolve_roll_tags", lambda resp, u, c: (resp, []))

    def post(db, **body):
        monkeypatch.setattr(ai_routes, "get_db", db)
        r = client.post("/api/ai/chat", headers=client.headers,
                        json={"message": "What was said here?", "campaign_id": 3, "location": 4, **body})
        assert DB.open_now == 0
        return r

    post.asked = asked
    return post


def test_chat_in_a_closed_room_is_for_staff(chat):
    r = chat(DB(is_open=False))
    assert r.status_code == 403 and r.get_json()["error"] == "location_closed" and chat.asked == []
    for db in (DB(is_open=False, role="helper"), DB(is_open=False, role="admin"), DB(is_open=False, owner=7)):
        assert chat(db).status_code == 200


def test_chat_refuses_a_room_outside_the_chronicle(chat):
    assert chat(DB(room=None)).status_code == 404
    assert chat(DB(), campaign_id=None).status_code == 400
    assert chat.asked == []


def test_chat_holds_no_connection_while_the_model_writes(chat):
    assert chat(DB()).status_code == 200
    assert chat.asked == [0]


def test_suspended_character_gets_no_reply_but_may_use_the_ooc_room(chat):
    r = chat(DB(suspended=True))
    assert r.status_code == 403 and r.get_json()["error_code"] == "character_suspended" and chat.asked == []
    r = chat(DB(suspended=True, room="ooc"))
    assert r.status_code == 200 and r.get_json()["ooc_no_reply"] is True


def test_raw_memory_is_for_the_creator_and_admins(client, ai_routes, monkeypatch):  # noqa: F811
    for db, status in ((DB(), 404), (DB(role="helper"), 404), (DB(owner=7), 200), (DB(role="admin"), 200)):
        monkeypatch.setattr(ai_routes, "get_db", db)
        r = client.get("/api/ai/memory/3", headers=client.headers)
        assert r.status_code == status
        assert ("SECRET" in r.get_data(as_text=True)) == (status == 200)


def test_status_routes_are_for_site_admins(client, ai_routes, monkeypatch):  # noqa: F811
    up = {name: {"available": True, "message": "ok"} for name in ("lm_studio", "ollama", "chromadb")}
    svc = types.SimpleNamespace(
        get_system_status=lambda: {"url": "x"}, test_provider=lambda *a: {"ok": True},
        check_all_services=lambda: {"all_services_ok": True, "llm_available": True, **up},
        get_primary_llm_provider=lambda: "lm_studio")
    monkeypatch.setattr(ai_routes, "get_llm_service", lambda: svc)
    monkeypatch.setattr(ai_routes, "get_health_check_service", lambda: svc)
    assert client.get("/api/ai/health").status_code == 401
    for role, status in (("player", 403), ("helper", 403), ("admin", 200)):
        monkeypatch.setattr(ai_routes, "get_db", DB(role=role))
        assert client.get("/api/ai/health", headers=client.headers).status_code == status
        assert client.get("/api/ai/llm/status", headers=client.headers).status_code == status
        assert client.post("/api/ai/llm/test", headers=client.headers, json={}).status_code == status


def test_hidden_rolls_stay_out_of_the_prompt(ai_routes, monkeypatch):  # noqa: F811
    seen = []

    class Rows:
        def cursor(self):
            return self

        def execute(self, sql, params=()):
            seen.append(" ".join(sql.split()))

        def fetchall(self):
            return [{"id": 11}]  # 12 is a hidden roll, 13 was deleted

        def close(self):
            pass

    monkeypatch.setattr(ai_routes, "get_db", Rows)
    memories = [{"content": str(i), "metadata": {"message_id": i}} for i in (11, 12, 13)]
    memories.append({"content": "no row", "metadata": {}})
    assert [m["content"] for m in ai_routes._drop_unusable_memories(memories)] == ["11", "no row"]
    monkeypatch.setattr(ai_routes, "format_message_time", lambda t: "")
    monkeypatch.setattr(Rows, "fetchall", lambda self: [])
    ai_routes.get_recent_messages(4, 3)
    assert len(seen) == 2 and all("dice_roll_hidden" in q for q in seen)
