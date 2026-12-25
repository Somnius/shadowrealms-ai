"""Chronicle memory: readable Greek, texts too long for the embedder, a ChromaDB that hangs."""

import json
import types

import pytest

from test_rule_book_retrieval import RULES, FakeCol, env  # noqa: F401 - fixture (stubs chromadb when missing)
from services import embedding_service as es
from services import rag_service as rs

GREEK = {"name": "Φάρος", "details": {"npc": "Ματθαίος Φαλιέρος"}, "mood": "\U0001f987"}


# --- readable text ---------------------------------------------------------------------------


@pytest.fixture
def stored(env, monkeypatch):  # noqa: F811
    """What the service hands to ChromaDB, by collection; it can be read back."""
    def add(self, documents, metadatas, ids):
        self.rows += [(i, d, m, 0.1) for i, d, m in zip(ids, documents, metadatas)]

    monkeypatch.setattr(FakeCol, "add", add, raising=False)
    return lambda name: [r[1] for r in env.client.cols[name].rows]


@pytest.mark.parametrize("store,collection", [
    (lambda s: s.store_campaign_data(3, GREEK), "campaign_memory"),
    (lambda s: s.store_world_data(3, GREEK), "world_memory"),
    (lambda s: s.store_character_data(1, 3, GREEK), "character_memory"),
    (lambda s: s.store_session_data(1, 3, GREEK), "session_memory"),
    (lambda s: s.store_rules_data(3, GREEK), "rules_memory"),
    (lambda s: s.store_interaction("Ποιος ζει στον Φάρος;", "Ματθαίος Φαλιέρος", 3, 7), "session_memory"),
])
def test_greek_is_stored_readable(env, stored, store, collection):  # noqa: F811
    assert store(env.svc)
    (doc,) = stored(collection)
    assert "Φάρος" in doc and "Ματθαίος Φαλιέρος" in doc and "\\u" not in doc
    json.loads(doc)


def test_half_a_surrogate_pair_can_still_be_stored(env, stored):  # noqa: F811
    assert env.svc.store_world_data(3, {"name": "Φ\ud83d"})
    stored("world_memory")[0].encode("utf-8")


def test_old_escaped_entries_are_read_as_text(env):  # noqa: F811
    old = json.dumps(GREEK, indent=2)
    meta = {"campaign_id": 3, "data_type": "world_building"}
    world = env.books("world_memory", ("1", old, meta, 0.1))
    env.books("campaign_memory", ("1", old, meta, 0.1))

    (memory,) = env.svc.retrieve_memories("Φάρος", "world", 3)
    assert json.loads(memory["content"]) == GREEK and "Ματθαίος Φαλιέρος" in memory["content"]
    (entry,) = env.svc.get_campaign_context(3)["campaign_data"]
    assert "Ματθαίος Φαλιέρος" in entry["content"]
    prompt = env.svc.augment_prompt("Ποιος;", 3, include_rule_books=False)
    assert "Ματθαίος Φαλιέρος" in prompt and "\\u" not in prompt
    assert world.rows[0][1] == old  # reading changes nothing in the store


@pytest.mark.parametrize("doc", [
    "He typed \\u03a6 on the terminal",                          # plain text
    '{"code": "\\u03a6"}',                                       # JSON, but not as we write it
    json.dumps({"code": "\\u03a6", "path": "C:\\users"}, indent=2),  # a typed backslash-u in an old entry
    rs._memory_json({"code": "\\u03a6", "name": "Φάρος"}),       # and in a new one
    '{\n  "broken": "\\u03',
])
def test_other_texts_with_a_backslash_u_come_through_untouched(env, doc):  # noqa: F811
    env.books("world_memory", ("1", doc, {"campaign_id": 3, "data_type": "world_building"}, 0.1))
    assert env.svc.retrieve_memories("q", "world", 3)[0]["content"] == doc


def test_chat_lines_are_never_rewritten(env):  # noqa: F811
    line = json.dumps(GREEK, indent=2)
    env.books("message_memory", ("1", line, {"campaign_id": 3}, 0.1))
    assert env.svc.retrieve_memories("q", "messages", 3)[0]["content"] == line
    assert env.svc.retrieve_relevant_messages("q", 3)[0]["content"] == line


# --- texts the embedding server refuses --------------------------------------------------------


class EmbedServer:
    """Refuses any request with a text over `limit` characters, as llama.cpp does with tokens."""

    message = "input (2736 tokens) is too large to process. increase the physical batch size (current batch size: 2048)"

    def __init__(self, limit, status=400):
        self.limit, self.status, self.requests, self.timeouts = limit, status, [], []

    def post(self, url, json=None, headers=None, timeout=None):
        texts = json["input"]
        self.requests.append(texts)
        self.timeouts.append(timeout)
        if any(len(t) > self.limit for t in texts):
            return types.SimpleNamespace(status_code=self.status, text=self.message)
        data = [{"index": i, "embedding": [float(ord(t[0])), float(len(t))]} for i, t in enumerate(texts)]
        return types.SimpleNamespace(status_code=200, text="", json=lambda: {"data": data})


def embedder(monkeypatch, server):
    monkeypatch.setattr(es.requests, "post", server.post)
    return es.EmbeddingService({"EMBEDDING_URL": "http://embedder.invalid"})


@pytest.mark.parametrize("status", [400, 500])
def test_one_long_text_does_not_lose_the_others(monkeypatch, status):
    server = EmbedServer(3000, status)
    texts = [chr(65 + i) * 10 for i in range(40)]
    texts[5] = "Φ" * 7900
    vectors = embedder(monkeypatch, server).embed_texts(texts)
    assert [v[0] for v in vectors] == [float(ord(t[0])) for t in texts]
    assert [v[1] for v in vectors] == [1975.0 if i == 5 else 10.0 for i in range(40)]
    assert len(server.requests) < 20


def test_shortening_stops(monkeypatch):
    server = EmbedServer(0)
    with pytest.raises(es.EmbeddingError):
        embedder(monkeypatch, server).embed_texts(["Φ" * 7900])
    assert len(server.requests) == 1 + es.MAX_HALVINGS


@pytest.mark.parametrize("status,message", [
    (500, "upstream command exited prematurely"), (500, "the model took too long to load"),
    (400, "unknown model"), (401, EmbedServer.message)])
def test_other_errors_are_not_retried(monkeypatch, status, message):
    server = EmbedServer(0, status)
    server.message = message
    with pytest.raises(es.EmbeddingError, match=str(status)):
        embedder(monkeypatch, server).embed_texts(["a", "b"])
    assert len(server.requests) == 1


def test_a_waiting_player_waits_once_for_all_the_tries(monkeypatch):
    server, clock = EmbedServer(100), {"t": 0.0}
    monkeypatch.setattr(es, "time", types.SimpleNamespace(monotonic=lambda: clock["t"]))
    post = server.post

    def slow(*a, **k):
        clock["t"] += 2
        return post(*a, **k)

    service = embedder(monkeypatch, server)
    monkeypatch.setattr(es.requests, "post", slow)
    with es.embedding_timeout(5), pytest.raises(es.EmbeddingError):
        service.embed_texts(["Φ" * 7900])
    assert server.timeouts == [5, 3.0, 1.0]


def test_a_long_message_is_embedded_shortened_and_stored_whole(env, stored, monkeypatch):  # noqa: F811
    service = embedder(monkeypatch, EmbedServer(3000))
    from services import vector_store as vs

    monkeypatch.setattr(vs, "embedding_function", lambda: service.embed_texts)
    line = "Φ" * 7900
    assert rs.embed_query(line) == [float(ord("Φ")), 1975.0]
    add = FakeCol.add
    monkeypatch.setattr(FakeCol, "add", lambda self, documents, **k: (
        service.embed_texts(documents), add(self, documents, **k)))
    assert env.svc.store_message_embedding(1, 3, 4, 7, line, "user")
    assert stored("message_memory") == [line]


# --- ChromaDB doesn't answer ---------------------------------------------------------------------


@pytest.fixture(params=["builtin", "httpx"])
def hung(env, monkeypatch, request):  # noqa: F811
    """Every ChromaDB query times out; the list of collections asked."""
    error = TimeoutError if request.param == "builtin" else pytest.importorskip("httpx").ReadTimeout
    asked = []

    def query(self, **kw):
        asked.append(self.name)
        raise error("timed out")

    monkeypatch.setattr(FakeCol, "query", query)
    return asked


def test_a_hung_chroma_is_asked_once_per_request(env, hung):  # noqa: F811
    with pytest.raises(rs.MemoryUnavailableError):
        env.svc.retrieve_memories("q", "world", 3, strict=True)
    hung.clear()
    with pytest.raises(rs.MemoryUnavailableError):
        env.svc.get_campaign_context(3, "q", query_embedding=[0.1], strict=True)
    assert hung == ["campaign_memory"]


def test_a_reply_goes_on_without_a_hung_chroma(env, hung):  # noqa: F811
    env.books("rule_books_classic")
    assert env.svc.augment_prompt("hello", 3, rules_edition="classic", game_system="vampire",
                                  intent=RULES) == "hello"
    assert hung == ["campaign_memory"]
    assert env.svc.retrieve_memories("q", "world", 3) == []
    assert env.svc.retrieve_relevant_messages("q", 3) == []
    assert env.svc.get_campaign_context(3, "q")["characters"] == []


def test_a_dead_embedder_is_reported_when_asked_to(env, monkeypatch):  # noqa: F811
    def down(self, **kw):
        raise es.EmbeddingError("unreachable")

    monkeypatch.setattr(FakeCol, "query", down)
    with pytest.raises(rs.MemoryUnavailableError):
        env.svc.get_campaign_context(3, strict=True)
    assert env.svc.get_campaign_context(3)["rules"] == []


def test_the_context_is_not_searched_twice(env):  # noqa: F811
    context = {**env.svc.get_campaign_context(3, "q"), "world_data": [{"content": "The mill burned."}]}
    asked = len(env.client.cols["world_memory"].queries)
    prompt = env.svc.augment_prompt("q", 3, include_rule_books=False, context=context)
    assert "The mill burned." in prompt
    assert len(env.client.cols["world_memory"].queries) == asked


def test_connecting_to_a_hung_chroma_gives_up(monkeypatch):
    timeouts = []

    def get(url, timeout=None):
        timeouts.append(timeout)
        raise rs.requests.RequestException("timed out")

    monkeypatch.setattr(rs.requests, "get", get)
    monkeypatch.setattr(rs.chromadb, "HttpClient", lambda **k: pytest.fail("this call has no timeout"))
    with pytest.raises(rs.MemoryUnavailableError):
        rs.create_rag_service({}, retries=1)
    assert timeouts == [rs.CHROMA_CONNECT_TIMEOUT_S]


def test_starting_with_a_hung_chroma_tries_one_collection(monkeypatch, env):  # noqa: F811
    from services import vector_store as vs

    asked = []

    def refuse(client, name, ef=None):
        asked.append(name)
        raise TimeoutError("timed out")

    monkeypatch.setattr(vs, "get_rag_collection", refuse)
    rs.RAGService({})
    assert len(asked) == 1
