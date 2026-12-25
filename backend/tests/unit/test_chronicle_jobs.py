"""Writer jobs of "The chronicle so far" (services/chronicle_jobs.py) on SQLite with a fake model."""

import json
from datetime import datetime, timedelta

import pytest

from services import chronicle_jobs as cj
from tests.unit.chronicle_fixtures import Conn, FakeModel, build, db


def setup(lang="el", nights=3, marks_night=None):
    rows, marks = build(lang, nights, session_mark_night=marks_night)
    raw = db(rows, marks)
    return raw, Conn(raw)


_T = [datetime(2020, 1, 1)]


def new_job(conn, scope="update", now=None):
    cur = conn.cursor()
    _T[0] += timedelta(hours=2)  # past the Update and Rewrite limits
    jid = cj.create_job(cur, 10, 2, scope, now=now or _T[0])
    cur.execute("UPDATE chronicle_jobs SET status = 'running', started_at = %s WHERE id = %s", (datetime.now(), jid))
    conn.commit()
    return cj.get_job(cur, 10, jid)


def run(conn, model=None, **kw):
    model = model or FakeModel()
    status = cj.run_job(conn, new_job(conn, kw.pop("scope", "update")), generate=model, sleep=lambda s: None,
                        ctx_tokens=kw.pop("ctx", 32768), **kw)
    return status, model


def chapters(raw):
    return [(r[0], json.loads(r[1])) for r in raw.execute(
        "SELECT chapter_key, chapter FROM chronicle_chapters WHERE kind = 'story' ORDER BY started_at")]


def test_greek_chronicle_written_end_to_end():
    raw, conn = setup("el", 3)
    status, model = run(conn)
    assert status == "done"
    chs = chapters(raw)
    assert len(chs) == 4  # 3 nights + the closed room's night
    assert {c["visibility"] for _, c in chs} == {"all", "st"}
    n1 = chs[0][1]
    assert n1["title"] == "Η νύχτα στο υπόγειο" and len(n1["summary"]) == 2
    assert all(999999 not in e["ids"] for e in n1["events"])  # unknown id dropped
    assert [c["name"] for c in n1["characters"]] == ["Κωνσταντίνος"]  # invented title dropped
    assert any(e.get("fixed") and "καταστροφική αποτυχία" in e["text"] and "rolled" not in e["text"] for e in n1["events"])
    with_notes = [c for _, c in chs if c.get("st_notes")]
    assert len(with_notes) == 1  # only night 2 has a hidden roll
    assert any(o["text"] == "brb, coffee" for _, c in chs for o in c.get("ooc") or [])
    roles = {c["role"] for c in model.calls}
    assert roles == {"chronicler_el"}
    sys0 = model.calls[0]["messages"][0]["content"]
    assert "ΓΡΑΨΕ ΤΑ ΠΑΝΤΑ ΣΤΑ ΕΛΛΗΝΙΚΑ" in sys0
    names = [c["name"] for c in model.calls]
    assert names.count("chapter") == 4 and names.count("notes") == 1 and "era" in names and "digest" in names
    digest = json.loads(raw.execute("SELECT digest FROM chronicle_digests WHERE kind = 'final'").fetchone()[0])
    assert digest["tldr"] and digest["st_so_far"] and digest["nights_total"] == 4 and digest["rooms"] == [101, 102]
    job = raw.execute("SELECT status, nights, nights_done, tokens_total, seconds_per_night FROM chronicle_jobs").fetchone()
    assert job[0] == "done" and job[1] == job[2] == 4 and job[3] > 0 and job[4] is not None
    # lobby talk is stored without a model call
    assert raw.execute("SELECT COUNT(*) FROM chronicle_chapters WHERE kind = 'lobby'").fetchone()[0] == 3


def test_english_chronicle_uses_the_english_role_and_prompt():
    raw, conn = setup("en", 2)
    _s, model = run(conn)
    assert {c["role"] for c in model.calls} == {"chronicler_en"}
    assert "Write everything in ENGLISH" in model.calls[0]["messages"][0]["content"]


def test_mixed_chronicle_follows_the_campaign_language_when_set():
    raw, conn = setup("mixed", 4)
    raw.execute("UPDATE campaigns SET language = 'en'")
    raw.commit()
    _s, model = run(conn)
    assert {c["role"] for c in model.calls} == {"chronicler_en"}


def test_sixty_nights_partial_then_continues_and_only_stale_rewritten():
    raw, conn = setup("el", 60)
    status, _m = run(conn)
    assert status == "partial"
    job = raw.execute("SELECT nights, nights_total, nights_done FROM chronicle_jobs ORDER BY id DESC").fetchone()
    assert job == (40, 61, 40)  # 60 nights + one closed-room night; 40 per run
    status, _m = run(conn)
    assert status == "done"
    assert len(chapters(raw)) == 61
    assert raw.execute("SELECT COUNT(*) FROM chronicle_digests WHERE kind = 'era'").fetchone()[0] == 7
    status, model = run(conn)  # nothing changed: no chapter calls, digests reused
    assert status == "done" and model.calls == []
    # a new message in the last night: that night only
    raw.execute("INSERT INTO messages (id, campaign_id, location_id, user_id, character_id, content, created_at, lang) "
                "SELECT (SELECT MAX(id) FROM messages) + 1, 10, location_id, 3, 20, 'Νέα γραμμή.', datetime(MAX(created_at), '+1 minute'), 'el' "
                "FROM messages WHERE location_id = (SELECT location_id FROM messages WHERE id = (SELECT MAX(id) FROM messages WHERE location_id != 100))")
    raw.commit()
    _s, model = run(conn)
    assert [c["name"] for c in model.calls].count("chapter") == 1


def test_session_mark_rewrites_and_removes_orphans():
    raw, conn = setup("el", 2)
    run(conn)
    before = {k for k, _ in chapters(raw)}
    rows, marks = build("el", 2, session_mark_night=1)
    # the same chronicle, now with a mark and one more line after it
    raw2 = db(rows, marks)
    conn2 = Conn(raw2)
    run(conn2)
    after = {k for k, _ in chapters(raw2)}
    assert len(after) == len(before) + 1
    # orphans: a deleted message that started a night removes that chapter's old key
    first_key = sorted(after)[0]
    lid, mid = first_key.split(":")
    raw2.execute("DELETE FROM messages WHERE id = ?", (int(mid),))
    raw2.commit()
    run(conn2)
    assert first_key not in {k for k, _ in chapters(raw2)}


def test_wrong_language_is_retried_once_with_the_reason():
    raw, conn = setup("el", 1)
    model = FakeModel(wrong_language_first=True)
    run(conn, model)
    chapter_calls = [c for c in model.calls if c["name"] == "chapter"]
    assert len(chapter_calls) == 2
    assert "Η απάντηση δεν ήταν στα ελληνικά" in chapter_calls[1]["messages"][-1]["content"]
    assert chapter_calls[1]["messages"][-2]["role"] == "assistant"  # its own answer, then the reason
    assert chapters(raw)[0][1]["title"] == "Η νύχτα στο υπόγειο"


def test_context_overflow_waits_and_splits_the_night():
    raw, conn = setup("el", 1)
    model = FakeModel(overflow_once=True)
    waits = []
    status = cj.run_job(conn, new_job(conn), generate=model, sleep=waits.append, ctx_tokens=32768)
    assert status == "done"
    chapter_calls = [c for c in model.calls if c["name"] == "chapter"]
    assert len(chapter_calls) == 3  # the failed call, then two halves
    assert chapters(raw)[0][1]["parts"] == 2
    assert sum(waits) >= 29  # waited about 30 s first


def test_small_context_splits_never_shrinks():
    raw, conn = setup("el", 1)
    model = FakeModel()
    run(conn, model, ctx=2000)
    assert all(c["kw"].get("shrink") is False for c in model.calls)


def test_cancel_stops_the_stream():
    raw, conn = setup("el", 3)

    class CancelAfterFirst(FakeModel):
        def __call__(self, role, messages, params, **kw):
            if len(self.calls) == 1:
                raw.execute("UPDATE chronicle_jobs SET cancel_requested = 1")
                raw.commit()
            return super().__call__(role, messages, params, **kw)

    clock = iter(range(0, 10_000, 2))
    status = cj.run_job(conn, new_job(conn), generate=CancelAfterFirst(), sleep=lambda s: None, ctx_tokens=32768,
                        clock=lambda: next(clock))
    assert status == "cancelled"
    assert raw.execute("SELECT status FROM chronicle_jobs").fetchone()[0] == "cancelled"
    assert len(chapters(raw)) == 1


def test_failure_is_recorded():
    raw, conn = setup("el", 1)

    def broken(role, messages, params, **kw):
        from services.ai_providers import ProviderError

        raise ProviderError("all providers failed")

    status = cj.run_job(conn, new_job(conn), generate=broken, sleep=lambda s: None, ctx_tokens=32768)
    assert status == "failed"
    # a short code for the panel; the provider's text (it can name the LM Studio address) only in the log
    assert raw.execute("SELECT error FROM chronicle_jobs").fetchone()[0] == "model_failed"


def test_too_few_story_messages_writes_nothing():
    raw, conn = setup("el", 1)
    raw.execute("DELETE FROM messages WHERE id > 1003")
    raw.commit()
    status, model = run(conn)
    assert status == "done" and model.calls == []


def test_job_limits():
    raw, conn = setup("el", 1)
    cur = conn.cursor()
    t = datetime(2026, 10, 17, 12)
    jid = cj.create_job(cur, 10, 2, "update", now=t)
    with pytest.raises(cj.JobRefused) as e:
        cj.create_job(cur, 10, 2, "update", now=t)
    assert e.value.status == 409
    raw.execute("UPDATE chronicle_jobs SET status = 'done'")
    with pytest.raises(cj.JobRefused) as e:
        cj.create_job(cur, 10, 2, "update", now=t + timedelta(minutes=4))
    assert e.value.status == 429 and e.value.retry_after > 0
    cj.create_job(cur, 10, 2, "all", now=t + timedelta(minutes=4))
    raw.execute("UPDATE chronicle_jobs SET status = 'done'")
    with pytest.raises(cj.JobRefused):
        cj.create_job(cur, 10, 2, "all", now=t + timedelta(minutes=40))
    assert cj.cancel_job(cur, 10, jid) is False  # already finished
    j2 = cj.create_job(cur, 10, 2, "update", now=t + timedelta(minutes=10))
    assert cj.cancel_job(cur, 10, j2) is True
    assert cj.get_job(cur, 10, j2)["status"] == "cancelled"
    # a cancelled or failed job doesn't count against the 5 minutes
    j3 = cj.create_job(cur, 10, 2, "update", now=t + timedelta(minutes=11))
    raw.execute("UPDATE chronicle_jobs SET status = 'failed' WHERE id = ?", (j3,))
    cj.create_job(cur, 10, 2, "update", now=t + timedelta(minutes=12))


def test_estimate_falls_back_to_six_seconds_a_night():
    raw, conn = setup("el", 3)
    est = cj.estimate(conn.cursor(), 10)
    assert est["nights_to_write"] == 4 and est["seconds_per_night"] == 6.0
    assert est["seconds"] == (4 + 1 + 1) * 6 and est["capped"] is False and est["enough"] is True
    assert est["quiet_minutes"] == 10
    # after a run, one new night costs that night, its era and the join, not every era
    run(conn2 := setup("el", 30)[1])
    raw3 = conn2._raw
    raw3.execute("INSERT INTO messages (id, campaign_id, location_id, user_id, character_id, content, created_at, lang) "
                 "SELECT (SELECT MAX(id) FROM messages) + 1, 10, 101, 3, 20, 'Νέα.', datetime(MAX(created_at), '+1 day'), 'el' FROM messages")
    raw3.commit()
    est = cj.estimate(conn2.cursor(), 10)
    assert est["nights_to_write"] == 1 and est["seconds"] == 3 * est["seconds_per_night"]
    raw2, conn2 = setup("el", 50)
    est = cj.estimate(conn2.cursor(), 10)
    assert est["capped"] is True and est["nights_to_write"] == 40


def test_progress_written_at_most_every_one_and_a_half_seconds():
    raw, conn = setup("el", 1)
    job = new_job(conn)
    now = [0.0]
    p = cj.Progress(conn, job["id"], clock=lambda: now[0])
    writes = []
    orig = p.conn.cursor

    def counting_cursor():
        c = orig()
        real = c.execute

        def ex(sql, params=()):
            if sql.startswith("UPDATE chronicle_jobs"):
                writes.append(1)
            return real(sql, params)

        c.execute = ex
        return c

    p.conn = type("C", (), {"cursor": staticmethod(counting_cursor), "commit": conn.commit, "rollback": conn.rollback})()
    for _ in range(10):
        p.token()
        p.tick()
        now[0] += 0.5
    assert len(writes) == 4  # at 0, 1.5, 3.0, 4.5
    p.set_eta(100)
    p.set_eta(140)
    assert p.fields["eta_s"] == 100  # never jumps up
    assert 1.4 <= p.fields["tok_per_s"] <= 2.6


def test_job_json_has_no_requester():
    raw, conn = setup("el", 1)
    j = cj.job_json(new_job(conn))
    assert "requested_by" not in j and j["status"] == "running" and j["elapsed_s"] >= 0


def test_wrong_language_twice_is_translated():
    raw, conn = setup("el", 1)
    model = FakeModel(wrong_language=2)
    run(conn, model)
    ch = chapters(raw)[0][1]
    assert ch.get("translated") is True and "check" not in ch
    assert ch["summary"][0] == "Μεταφρασμένο κείμενο."
    assert any(c["role"] == "translator" for c in model.calls)


def test_translation_failure_keeps_and_flags_the_night():
    raw, conn = setup("el", 1)
    run(conn, FakeModel(wrong_language=2, translate_fails=True))
    ch = chapters(raw)[0][1]
    assert ch["check"] == ["language"] and not ch.get("translated")


def test_cut_at_max_tokens_halves_without_waiting():
    raw, conn = setup("el", 1)
    model = FakeModel(length_once=True)
    waits = []
    assert cj.run_job(conn, new_job(conn), generate=model, sleep=waits.append, ctx_tokens=32768) == "done"
    assert chapters(raw)[0][1]["parts"] == 2 and waits == []


def test_claim_skips_a_chronicle_that_is_not_quiet():
    raw, conn = setup("el", 1)
    raw.executescript("""
        INSERT INTO campaigns (id, name, created_by) VALUES (11, 'Busy table', 2);
        INSERT INTO locations (id, campaign_id, name) VALUES (201, 11, 'Bar');
    """)
    raw.execute("INSERT INTO messages (id, campaign_id, location_id, user_id, content, created_at) VALUES (9001, 11, 201, 2, 'now', ?)",
                (datetime.now().isoformat(" "),))
    cur = conn.cursor()
    busy = cj.create_job(cur, 11, 2, "update")  # older, but its table is playing
    quiet = cj.create_job(cur, 10, 2, "update")
    conn.commit()
    got = cj.claim(conn)
    assert got["id"] == quiet and got["status"] == "running"
    assert cj.get_job(cur, 11, busy)["status"] == "waiting"
    assert cj.claim(conn) is None  # the waiting row was just checked: not again within 5 s


def test_room_name_title_is_asked_again_then_falls_back():
    raw, conn = setup("el", 1)
    model = FakeModel(chapter_title="The Echoing Basement")
    run(conn, model)
    assert chapters(raw)[0][1]["title"] == "Η νύχτα στο υπόγειο"  # the title-only answer
    assert [c["name"] for c in model.calls].count("title") == 1
    raw2, conn2 = setup("el", 1)
    run(conn2, FakeModel(chapter_title="The Echoing Basement", title_answer="Basement night"))
    assert chapters(raw2)[0][1]["title"].startswith("Νύχτα της ") and "The Echoing Basement" in chapters(raw2)[0][1]["title"]


def test_spellings_include_npcs_and_rooms_in_the_chronicles_language():
    raw, conn = setup("el", 1)
    raw.execute("INSERT INTO npcs (id, campaign_id, name) VALUES (31, 10, 'Maro')")
    names = cj.spelling_names(conn.cursor(), 10, "el")
    assert "Μαρώ" in names and "Maro" not in names and "The Echoing Basement" in names and "Marcus Vell" in names
    assert "Maro" in cj.spelling_names(conn.cursor(), 10, "en")
    model = FakeModel()
    run(conn, model)
    assert "Μαρώ" in model.calls[0]["messages"][0]["content"] and "The Echoing Basement" in model.calls[0]["messages"][0]["content"]


def _digests(raw):
    return raw.execute("SELECT kind, era, lang, digest, source_hash, written_at FROM chronicle_digests "
                       "ORDER BY kind, era, lang").fetchall()


def test_rewrite_everything_writes_the_story_so_far_again():
    raw, conn = setup("el", 3)
    run(conn)
    before = _digests(raw)
    status, model = run(conn, scope="all")
    assert status == "done"
    names = [c["name"] for c in model.calls]
    assert "era" in names and "digest" in names
    assert [r[4] for r in _digests(raw)] != [r[4] for r in before]
    status, model = run(conn)  # nothing changed since: nothing is written
    assert status == "done" and model.calls == []


class _OneNightTooLong(FakeModel):
    """The night in Elysium never fits in the answer, however small its parts."""

    def __call__(self, role, messages, params, **kw):
        from services.ai_providers import ProviderError

        if params.get("response_format", {}).get("json_schema", {}).get("name") == "chapter" \
                and "Elysium" in messages[1]["content"]:
            self.calls.append({"role": role, "name": "chapter-cut", "messages": messages, "kw": kw})
            raise ProviderError("LM Studio: finish_reason=length")
        return super().__call__(role, messages, params, **kw)


def test_a_night_the_model_cannot_finish_does_not_hold_back_the_others():
    raw, conn = setup("el", 5)
    for _ in range(2):
        status, model = run(conn, _OneNightTooLong())
        assert status == "failed"
        assert raw.execute("SELECT error FROM chronicle_jobs ORDER BY id DESC").fetchone()[0] == "model_failed"
        rooms = [c["room"] for _, c in chapters(raw)]
        assert rooms.count("The Echoing Basement") == 3 and "Elysium" not in rooms
        assert cj.stored_digest(conn.cursor(), 10, "el")["so_far"]
    assert not any(c["name"] in ("era", "digest") for c in model.calls)  # second run: the digests were current
    status, _ = run(conn)  # the model manages the night now
    assert status == "done" and [c["room"] for _, c in chapters(raw)].count("Elysium") == 2


@pytest.mark.parametrize("which", ["retry", "notes"])
def test_a_cut_retry_or_notes_answer_does_not_stop_the_run(which):
    from services.ai_providers import ProviderError

    class Cut(FakeModel):
        def __call__(self, role, messages, params, **kw):
            name = params.get("response_format", {}).get("json_schema", {}).get("name")
            if which == "notes" and name == "notes":
                raise ProviderError("LM Studio: finish_reason=length")
            if which == "retry" and name == "chapter" and "Elysium" in messages[1]["content"]:
                if len(messages) > 2:
                    raise ProviderError("LM Studio: finish_reason=length")
                return {"text": "not json", "model": "fake"}
            return super().__call__(role, messages, params, **kw)

    raw, conn = setup("el", 5)
    status, _ = run(conn, Cut())
    assert status == "failed"
    assert raw.execute("SELECT error FROM chronicle_jobs ORDER BY id DESC").fetchone()[0] == \
        ("no_json" if which == "retry" else "model_failed")
    assert chapters(raw) and cj.stored_digest(conn.cursor(), 10, "el")["so_far"]


def test_a_model_that_is_down_stops_the_run_at_the_first_night():
    raw, conn = setup("el", 3)
    calls = []

    def broken(role, messages, params, **kw):
        from services.ai_providers import ProviderError

        calls.append(1)
        raise ProviderError("all providers failed")

    assert cj.run_job(conn, new_job(conn), generate=broken, sleep=lambda s: None, ctx_tokens=32768) == "failed"
    assert len(calls) == 1


def test_readers_follow_the_language_the_story_was_written_in():
    raw, conn = setup("en", 3)
    run(conn)
    cur = conn.cursor()
    camp = cj.campaign_row(cur, 10)
    assert cj.chronicle_lang(cur, camp) == "en"
    # recent lines in the other language, enough to turn the last-500 rule
    for i in range(60):
        raw.execute("INSERT INTO messages (id, campaign_id, location_id, user_id, character_id, message_type, content, "
                    "role, created_at, speaker_mode, lang) VALUES (?, 10, 100, 3, 20, 'ic', ?, 'user', ?, 'character', 'el')",
                    (5000 + i, "Κατεβαίνω στο υπόγειο και κοιτάζω τις σκιές.", datetime(2026, 11, 1, 21, i).isoformat(" ")))
    raw.commit()
    assert cj.chronicle_lang(cur, camp) == "en"
    assert cj.stored_digest(cur, 10, cj.chronicle_lang(cur, camp)) is not None


def test_an_edit_keeps_the_digest_it_was_opened_from():
    raw, conn = setup("el", 3)
    run(conn)
    cur = conn.cursor()
    opened = cj.edit_base(cj.stored_digest(cur, 10, "el"))
    raw.execute("UPDATE chronicle_digests SET source_hash = 'written-again' WHERE kind = 'final'")
    raw.commit()
    assert cj.save_edit(cur, 10, "el", "# mine\n", 2, base=opened)
    d = cj.stored_digest(cur, 10, "el")
    assert cj.edit_state(d)["edited"] and cj.edit_state(d)["newer"]
    assert cj.edit_base(d) == opened  # saved again from the box: still behind
    assert cj.save_edit(cur, 10, "el", None, 2, keep=True)
    d = cj.stored_digest(cur, 10, "el")
    assert not cj.edit_state(d)["newer"] and cj.edit_base(d) == "written-again"
    assert cj.save_edit(cur, 10, "el", "# mine\n", 2)  # no base sent: the current digest, as before
    assert not cj.edit_state(cj.stored_digest(cur, 10, "el"))["newer"]


def test_deleted_chat_takes_the_old_story_with_it():
    raw, conn = setup("el", 3)
    run(conn)
    assert _digests(raw)
    raw.execute("DELETE FROM messages")
    raw.commit()
    status, model = run(conn)
    assert status == "done" and model.calls == []
    assert chapters(raw) == [] and _digests(raw) == []


def test_deleted_chat_keeps_the_edit_copy_on_an_empty_digest():
    raw, conn = setup("el", 3)
    run(conn)
    cur = conn.cursor()
    cj.save_edit(cur, 10, "el", "# mine\n", 2)
    conn.commit()
    raw.execute("DELETE FROM messages")
    raw.commit()
    run(conn)
    rows = _digests(raw)
    assert [(r[0], r[1]) for r in rows] == [("final", 0)]
    d = cj.stored_digest(cur, 10, "el")
    assert d["_edited_markdown"] == "# mine\n" and d["so_far"] == [] and d["tldr"] == ""
    assert cj.edit_state(d)["newer"]
    run(conn)  # a second Update leaves it alone
    assert [r[4:] for r in _digests(raw)] == [r[4:] for r in rows]


def _set_language(raw, lang):
    raw.execute("UPDATE campaigns SET language = ?", (lang,))
    raw.commit()


def test_readers_follow_a_language_that_is_current_again_without_writing():
    raw, conn = setup("en", 3)
    cur = conn.cursor()
    run(conn)
    _set_language(raw, "el")
    run(conn)
    _set_language(raw, None)
    assert cj.chronicle_lang(cur, cj.campaign_row(cur, 10)) == "el"  # until the next Update
    status, model = run(conn)
    assert status == "done" and model.calls == []
    assert cj.plan(cur, 10)["lang"] == cj.chronicle_lang(cur, cj.campaign_row(cur, 10)) == "en"
    before = _digests(raw)
    run(conn)
    assert _digests(raw) == before  # already the newest: left alone


def _leave_two_english_messages(raw):
    raw.execute("DELETE FROM messages")
    for i in range(2):
        raw.execute("INSERT INTO messages (id, campaign_id, location_id, user_id, character_id, message_type, content, "
                    "role, created_at, speaker_mode, lang) VALUES (?, 10, 101, 3, 20, 'ic', 'I walk down the street.', "
                    "'user', ?, 'character', 'en')", (7000 + i, datetime(2026, 11, 1, 21, i).isoformat(" ")))
    raw.commit()


def test_deleted_story_goes_when_the_messages_left_are_in_the_other_language():
    raw, conn = setup("el", 3)
    run(conn)
    _leave_two_english_messages(raw)
    status, model = run(conn)
    assert status == "done" and model.calls == []
    assert chapters(raw) == [] and _digests(raw) == []
    cur = conn.cursor()
    assert cj.chronicle_lang(cur, cj.campaign_row(cur, 10)) == "en"


def test_few_messages_keep_the_translation_of_a_story_that_still_has_a_night():
    raw, conn = setup("el", 3)
    run(conn)
    cj.Runner(conn, {"id": 1, "campaign_id": 10}, ctx_tokens=32768)._save_digest(
        "final", 0, {"so_far": ["x"]}, "h", lang="en", translated_from="el")
    raw.execute("DELETE FROM messages WHERE id > 1003")
    raw.commit()
    assert run(conn)[0] == "done"
    assert len(chapters(raw)) == 1
    assert {r[2] for r in _digests(raw) if r[0] == "final"} == {"el", "en"}


class _AlwaysCut(FakeModel):
    """One kind of call never gives a finished answer."""

    def __init__(self, which, error="LM Studio: finish_reason=length"):
        super().__init__()
        self.which, self.error = which, error

    def __call__(self, role, messages, params, **kw):
        from services.ai_providers import ProviderError

        if params.get("response_format", {}).get("json_schema", {}).get("name") == self.which:
            self.calls.append({"role": role, "name": self.which, "messages": messages, "kw": kw})
            raise ProviderError(self.error)
        return super().__call__(role, messages, params, **kw)


@pytest.mark.parametrize("error", ["LM Studio: finish_reason=length",
                                   "LM Studio HTTP 400: Context size has been exceeded."])
@pytest.mark.parametrize("which", ["era", "st", "digest"])
def test_a_digest_answer_that_never_fits_still_gives_the_story_so_far(which, error):
    raw, conn = setup("el", 12)  # two eras
    status, _ = run(conn, _AlwaysCut(which, error))
    assert status == "done"
    d = cj.stored_digest(conn.cursor(), 10, "el")
    assert d["so_far"] and d["st_so_far"]
    assert len([r for r in _digests(raw) if r[0] == "era"]) == 2
    status, model = run(conn, _AlwaysCut(which, error))
    assert status == "done" and model.calls == []  # not asked again until a night changes


def test_an_era_cut_once_is_written_in_halves():
    class CutLong(FakeModel):
        def __call__(self, role, messages, params, **kw):
            from services.ai_providers import ProviderError

            name = params.get("response_format", {}).get("json_schema", {}).get("name")
            if name == "era" and messages[1]["content"].count("\n\n") > 2:
                raise ProviderError("LM Studio: finish_reason=length")
            return super().__call__(role, messages, params, **kw)

    raw, conn = setup("el", 5)
    status, model = run(conn, CutLong())
    assert status == "done" and [c["name"] for c in model.calls].count("era") == 2
    era = cj.stored_digest(conn.cursor(), 10, "el", "era", 0)
    assert len(era["so_far"]) == 2 and len(era["threads_open"]) == 2


def test_a_model_that_goes_down_at_the_digests_fails_the_job():
    raw, conn = setup("el", 3)
    assert run(conn, _AlwaysCut("era", "all providers failed"))[0] == "failed"
    assert _digests(raw) == []


def test_claim_leaves_a_job_another_worker_holds(monkeypatch):
    raw, conn = setup("el", 1)
    cur = conn.cursor()
    jid = cj.create_job(cur, 10, 2, "update")
    old = datetime.now() - timedelta(seconds=cj.STALE_JOB_S + 5)
    cur.execute("UPDATE chronicle_jobs SET status = 'running', phase = 'writing', updated_at = %s WHERE id = %s", (old, jid))
    raw.execute("INSERT INTO messages (id, campaign_id, location_id, user_id, content, created_at) VALUES (9001, 10, 101, 2, 'now', ?)",
                (datetime.now().isoformat(" "),))
    conn.commit()
    monkeypatch.setattr(cj, "_try_lock", lambda cur, cid: False)  # its writer is alive, only slow
    assert cj.claim(conn) is None
    assert cj.get_job(cur, 10, jid)["status"] == "running"
    monkeypatch.setattr(cj, "_try_lock", lambda cur, cid: True)  # the writer is gone: play comes first
    assert cj.claim(conn) is None
    assert cj.get_job(cur, 10, jid)["status"] == "waiting"


def test_the_writer_waits_long_enough_for_an_answer_in_one_piece(monkeypatch):
    seen = []

    class Watch(FakeModel):
        def __call__(self, role, messages, params, **kw):
            seen.append(params["stream_idle_timeout"])
            return super().__call__(role, messages, params, **kw)

    monkeypatch.delenv("CHRONICLE_IDLE_TIMEOUT_S", raising=False)
    _raw, conn = setup("el", 1)
    assert run(conn, Watch())[0] == "done"
    assert set(seen) == {300.0}
    for value, want in (("240", 240.0), ("0", 10.0), ("soon", 300.0)):
        monkeypatch.setenv("CHRONICLE_IDLE_TIMEOUT_S", value)
        assert cj.idle_timeout_seconds() == want


def test_no_transaction_stays_open_while_the_model_writes():
    log = []

    class Watched(Conn):
        def cursor(self):
            log.append("read")
            return super().cursor()

        def commit(self):
            log.append("commit")
            super().commit()

    class Watch(FakeModel):
        def __call__(self, role, messages, params, **kw):
            assert log[-1] == "commit"  # the busy check's read is over
            return super().__call__(role, messages, params, **kw)

    raw, _ = setup("el", 1)
    conn = Watched(raw)
    assert run(conn, Watch(), busy=lambda: bool(conn.cursor()) and False)[0] == "done"
