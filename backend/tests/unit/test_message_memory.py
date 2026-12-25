"""Message memory: embedded in the background, short waits, and one Chroma client per process."""

import os
import threading
import time
import types

import pytest

from test_rule_book_retrieval import env  # noqa: F401 - fixture (stubs chromadb when missing)
from test_roll_explainer import stub_psycopg  # noqa: F401 - fixture
from services import embedding_service as es
from services import rag_service as rs


@pytest.fixture
def app():
    from flask import Flask

    return Flask(__name__)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(rs, "_shared_rag_service", None)
    monkeypatch.setattr(rs, "_shared_rag_failed_at", None)
    monkeypatch.setattr(rs, "_embed_queue", None)
    monkeypatch.setattr(rs, "_message_exists", lambda message_id: True)


LINE = {"message_id": 1, "campaign_id": 3, "location_id": 4, "user_id": 7, "content": "hi", "role": "user"}


def test_a_busy_embedder_does_not_hold_the_request(app, monkeypatch):
    release, stored = threading.Event(), []

    def store(**fields):
        release.wait(5)
        stored.append(fields["message_id"])

    monkeypatch.setattr(rs, "_shared_rag_service", types.SimpleNamespace(store_message_embedding=store))
    with app.app_context():
        t0 = time.monotonic()
        assert rs.queue_message_embedding(**LINE) is True
        assert time.monotonic() - t0 < 1 and stored == []
    release.set()
    assert rs.wait_for_message_embeddings(5) and stored == [1]


@pytest.mark.parametrize("deleted_while", ["queued", "embedding"])
def test_a_line_deleted_before_it_is_embedded_leaves_no_memory(app, monkeypatch, deleted_while):
    rows, memory, stored = {1, 2}, set(), []
    started, release = threading.Event(), threading.Event()

    def store(message_id, **fields):
        started.set()
        release.wait(5)
        stored.append(message_id)
        memory.add(message_id)

    monkeypatch.setattr(rs, "_message_exists", lambda message_id: message_id in rows)
    monkeypatch.setattr(rs, "_shared_rag_service", types.SimpleNamespace(
        store_message_embedding=store, delete_message_embeddings=lambda ids, cid: memory.difference_update(ids)))
    with app.app_context():
        rs.queue_message_embedding(**LINE)
        rs.queue_message_embedding(**{**LINE, "message_id": 2})
    assert started.wait(5)  # line 1 is being embedded, line 2 waits
    gone = 2 if deleted_while == "queued" else 1
    rows.discard(gone)
    release.set()
    assert rs.wait_for_message_embeddings(5)
    assert memory == {1, 2} - {gone}
    assert stored == ([1] if gone == 2 else [1, 2])


@pytest.mark.parametrize("kind", ["dice_roll_hidden:ab", "dice_roll_hidden", "slash_user", "slash_assistant"])
def test_hidden_rolls_and_command_lines_are_not_embedded(app, monkeypatch, kind):
    stored = []
    monkeypatch.setattr(rs, "_shared_rag_service",
                        types.SimpleNamespace(store_message_embedding=lambda **f: stored.append(f)))
    with app.app_context():
        assert rs.queue_message_embedding(**LINE, kind=kind) is False
    assert rs.wait_for_message_embeddings(5) and stored == []


def test_chroma_down_is_remembered(monkeypatch):
    tries, sleeps = [], []

    def refuse(cfg):
        tries.append(1)
        raise ConnectionError("refused")

    monkeypatch.setattr(rs, "connect_chroma", refuse)
    monkeypatch.setattr(rs.time, "sleep", sleeps.append)
    for _ in range(3):
        with pytest.raises(RuntimeError):
            rs.get_rag_service({})
    assert len(tries) == 1 and sleeps == []


def test_client_is_opened_again_after_a_fork(env, monkeypatch):  # noqa: F811
    before = env.svc.client
    assert env.svc.client is before
    other = object()
    monkeypatch.setattr(rs, "connect_chroma", lambda cfg: other)
    pid = os.getpid()
    monkeypatch.setattr(rs.os, "getpid", lambda: pid + 1)
    assert env.svc.client is other and env.svc.client is other


def test_query_embedding_waits_briefly_and_imports_keep_the_long_timeout(env, monkeypatch):  # noqa: F811
    timeouts = []

    def post(url, json=None, headers=None, timeout=None):
        timeouts.append(timeout)
        raise es.requests.RequestException("busy")

    monkeypatch.setattr(es.requests, "post", post)
    service = es.EmbeddingService({"EMBEDDING_URL": "http://embedder.invalid"})
    from services import vector_store as vs

    monkeypatch.setattr(vs, "embedding_function", lambda: service.embed_texts)
    assert rs.embed_query("hello") is None
    with pytest.raises(es.EmbeddingError):
        service.embed_texts(["a book chunk"])
    assert timeouts == [rs.QUERY_EMBED_TIMEOUT_SEC, 120]


def test_a_failing_embedder_is_asked_once_and_its_wait_counts(env, monkeypatch):  # noqa: F811
    from services import ai_roles, ai_runtime_settings, llm_service, vector_store
    from services import smart_model_router as smr

    clock, asked, budgets = {"t": 1000.0}, [], []
    monkeypatch.setattr(smr, "time", types.SimpleNamespace(monotonic=lambda: clock["t"]))

    def hung(texts):
        asked.append(texts)
        clock["t"] += rs.QUERY_EMBED_TIMEOUT_SEC
        raise es.EmbeddingError("timed out")

    def generate(role, messages, params, budget_s=None, **kw):
        budgets.append(budget_s)
        return {"text": messages[-1]["content"], "provider": "lm_studio", "model": "m", "attempts": [], "ms": 1}

    monkeypatch.setattr(vector_store, "embedding_function", lambda: hung)
    monkeypatch.setattr(ai_runtime_settings, "get_app_setting", lambda key: None)
    monkeypatch.setattr(ai_roles, "generate_for_role", generate)
    monkeypatch.setattr(ai_roles, "storyteller_timeouts", lambda: (75.0, 85.0))
    llm = llm_service.LLMService.__new__(llm_service.LLMService)
    llm.rag_service, llm.model_router = env.svc, smr.SmartModelRouter.__new__(smr.SmartModelRouter)

    def reply(started_at):  # as routes/ai.py _storyteller_reply does
        return llm.generate_response("hello", {
            "campaign_id": 3, "ai_role": "storyteller", "reply_language": "en", "laya_intent": None,
            "started_at": started_at, "query_embedding": rs.embed_query("hello")}, {})

    assert reply(clock["t"]) == "hello"
    assert len(asked) == 1 and budgets == [80.0]
    reply(clock["t"] - 200)
    assert budgets[1] == 1.0  # used up: still a limit, never "no limit"


def test_clean_ai_forgets_the_deleted_lines(stub_psycopg, monkeypatch):  # noqa: F811
    from services import chat_cleanup, voice_audio, voice_clips

    forgot = []
    monkeypatch.setattr(voice_audio, "forget_message_audio", lambda cur, ids: forgot.append(("audio", ids)))
    monkeypatch.setattr(voice_clips, "forget_message_clips", lambda cur, ids: forgot.append(("clips", ids)))
    monkeypatch.setattr(rs, "_shared_rag_service", types.SimpleNamespace(
        delete_message_embeddings=lambda ids, cid: forgot.append(("memory", ids, cid))))

    class Conn:
        def cursor(self):
            return self

        def execute(self, *a):
            pass

        def fetchall(self):
            return [{"id": 5, "role": "user", "content": "/ai health", "ai_message_kind": "slash_user"},
                    {"id": 6, "role": "user", "content": "hello", "ai_message_kind": ""}]

        def commit(self):
            pass

    assert chat_cleanup.delete_slash_ai_messages(Conn(), 3, 4) == 1
    assert forgot == [("audio", [5]), ("clips", [5]), ("memory", [5], 3)]


def test_greek_retry_counts_the_time_of_failed_attempts(monkeypatch):
    from services import ai_roles, smart_model_router as smr

    calls = []
    monkeypatch.setattr(ai_roles, "generate_for_role", lambda *a, **k: calls.append(k) or {"text": "ναι"})
    res = {"ms": 8000, "provider": "lm_studio", "model": "m"}
    text, fix = smr.SmartModelRouter._fix_greek_script(
        "καλη漢μέρα", "storyteller_el", res, [], {}, 85, time.monotonic() - 83)
    assert fix == "stripped" and "漢" not in text and calls == []


def test_a_stripped_greek_reply_is_still_marked_as_cut():
    from services import smart_model_router as smr
    from services.ai_providers import CutText

    def fix(text):
        res = {"ms": 8000, "provider": "lm_studio", "model": "m"}
        return smr.SmartModelRouter._fix_greek_script(text, "storyteller_el", res, [], {}, 85, time.monotonic() - 83)[0]

    assert isinstance(fix(CutText("Σε κοιτά. Ο φρουρός γυ漢ρίζ")), CutText)
    assert type(fix("Σε κοιτά. γυ漢ρίζει.")) is str
