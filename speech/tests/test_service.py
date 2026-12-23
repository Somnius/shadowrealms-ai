"""Files the speech service keeps: clips, their AAC copies, leftovers; stub ffmpeg, no models."""
import io
import os
import sys
import threading
import time
import types

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("multipart")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import audio, engines, main  # noqa: E402
from app.limits import Refused  # noqa: E402


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    for name in ("TTS_DIR", "CLIP_DIR", "TMP_DIR"):
        (tmp_path / name).mkdir()
        monkeypatch.setattr(main, name, str(tmp_path / name))
    monkeypatch.setattr(audio, "probe", lambda p: {
        "format": {"format_name": "ogg", "duration": "2.0"}, "streams": [{"codec_type": "audio", "codec_name": "opus"}]})
    monkeypatch.setattr(audio, "to_opus", lambda src, dst, *a, **k: open(dst, "wb").write(b"OggS"))
    return tmp_path


def send(clip=""):
    return main.stt(file=types.SimpleNamespace(file=io.BytesIO(b"raw")), lang="en", max_seconds=0, prompt="",
                    check=0, engine="", phrases="", threads=0, beam=0, retry_empty=1, clip=clip)


def test_refused_after_the_transcode_leaves_no_recording(dirs, monkeypatch):
    def full(*a, **k):
        raise Refused("queue_full")

    monkeypatch.setattr(main.stt_lane, "submit", full)
    with pytest.raises(Refused):
        send()

    def half(src, dst, *a, **k):
        open(dst, "wb").write(b"Og")
        raise Refused("transcode_failed")

    monkeypatch.setattr(audio, "to_opus", half)
    with pytest.raises(Refused):
        send()
    assert os.listdir(main.CLIP_DIR) == [] and os.listdir(main.TMP_DIR) == []


def test_accepted_recording_is_kept(dirs, monkeypatch):
    monkeypatch.setattr(main.stt_lane, "submit", lambda payload, job: job)
    job = send()
    assert os.listdir(main.CLIP_DIR) == [job["clip"] + ".ogg"] and os.listdir(main.TMP_DIR) == []


def test_the_caller_may_choose_the_clip_id(dirs, monkeypatch):
    monkeypatch.setattr(main.stt_lane, "submit", lambda payload, job: job)
    assert send("d" * 32)["clip"] == "d" * 32
    assert os.listdir(main.CLIP_DIR) == ["d" * 32 + ".ogg"]
    for bad in ("../" + "d" * 29, "D" * 32, "d" * 31, "d" * 32 + "\n"):
        with pytest.raises(Refused):
            send(bad)
    assert os.listdir(main.CLIP_DIR) == ["d" * 32 + ".ogg"]


def test_two_first_aac_requests_do_not_share_a_file(dirs, monkeypatch):
    clip = "c" * 32
    open(os.path.join(main.CLIP_DIR, clip + ".ogg"), "wb").write(b"OggS")
    both = threading.Barrier(2, timeout=5)
    used, errors = [], []

    def to_m4a(src, dst):
        used.append(dst)
        both.wait()
        open(dst, "wb").write(b"whole")

    monkeypatch.setattr(audio, "to_m4a", to_m4a)

    def get():
        try:
            main.clip_audio(clip, "m4a")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=get) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and len(set(used)) == 2
    assert open(os.path.join(main.CLIP_DIR, clip + ".m4a"), "rb").read() == b"whole"
    assert os.listdir(main.TMP_DIR) == []


def test_start_removes_leftover_files_and_folders(dirs, monkeypatch):
    open(os.path.join(main.TMP_DIR, "left.upload"), "wb").write(b"raw")
    os.makedirs(os.path.join(main.TMP_DIR, "tmpdir", "x"))
    for lane in (main.tts_lane, main.cloud_lane, main.stt_lane):
        monkeypatch.setattr(lane, "start", lambda: None)
    monkeypatch.setattr(main.pocket, "ok", lambda: True)
    monkeypatch.setattr(main.laya, "present", lambda: False)
    main._startup()
    assert os.listdir(main.TMP_DIR) == []


def test_pocket_loads_once_when_a_line_comes_during_warm_up(monkeypatch):
    loads = []

    class TTSModel:
        @staticmethod
        def load_model(config):
            loads.append(config)
            time.sleep(0.2)
            return object()

    monkeypatch.setitem(sys.modules, "pocket_tts", types.SimpleNamespace(TTSModel=TTSModel))
    engine, got = engines.PocketEngine(), []
    threads = [threading.Thread(target=lambda: got.append(engine.ok())) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert got == [True, True] and len(loads) == 1
