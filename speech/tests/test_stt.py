"""Which engine transcribes, with and without Whisper, and the language detector's answer."""
import json
import os
import sys
import types

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("multipart")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import config, engines, main  # noqa: E402
from app.limits import Refused  # noqa: E402

P = dict(ogg="x.ogg", lang="en", clip="c" * 32, engine="auto", check=False, retry_empty=True)


@pytest.fixture
def stt(monkeypatch):
    s = types.SimpleNamespace(tiny=("hello", 2.0, [("hello", None)], "en"), whisper=("whisper text", 2.0, []),
                              has_tiny=True, has_whisper=False, whisper_calls=0)

    def tiny(*a):
        if isinstance(s.tiny, Exception):
            raise s.tiny
        return s.tiny

    def whisper(*a, **k):
        s.whisper_calls += 1
        if isinstance(s.whisper, Exception):
            raise s.whisper
        return s.whisper

    monkeypatch.setattr(main.tinyasr, "available", lambda lang: s.has_tiny)
    monkeypatch.setattr(main.tinyasr, "transcribe", tiny)
    monkeypatch.setattr(main.whisper, "installed", lambda: s.has_whisper)
    monkeypatch.setattr(main.whisper, "transcribe", whisper)
    monkeypatch.setattr(main, "stt_counts", dict.fromkeys(main.stt_counts, 0))
    return s


def test_auto_without_whisper_never_asks_for_it(stt):
    assert main.run_stt(P)["engine"] == "tinyasr"
    stt.tiny = ("", 2.0, [], "en")
    out = main.run_stt(P)
    assert (out["text"], out["engine"], "fallback" in out) == ("", "tinyasr", False)
    stt.tiny = RuntimeError("broken")
    with pytest.raises(RuntimeError):
        main.run_stt(P)
    stt.has_tiny = False
    with pytest.raises(Refused) as e:
        main.run_stt(P)
    assert e.value.code == "stt_missing"
    assert stt.whisper_calls == 0 and main.stt_counts["failed"] == 2


def test_auto_with_whisper_falls_back(stt):
    stt.has_whisper = True
    stt.tiny = ("", 2.0, [], "en")
    assert main.run_stt(P)["fallback"] == "tinyasr_empty"
    stt.whisper = Refused("gpu_busy")
    assert main.run_stt(P)["engine"] == "tinyasr"  # the GPU is full: the empty answer stands
    stt.whisper, stt.tiny = ("whisper text", 2.0, []), RuntimeError("broken")
    out = main.run_stt(P)
    assert (out["text"], out["fallback"], out["lang"]) == ("whisper text", "tinyasr_failed", "en")
    stt.has_tiny = False
    assert main.run_stt(P)["engine"] == "whisper"


def test_the_language_heard_is_reported_and_checked(stt, monkeypatch):
    seen = []
    monkeypatch.setattr(main.laya, "score", lambda words, probs, lang: seen.append(lang) or [])
    stt.tiny = ("καλησπέρα", 2.0, [("καλησπέρα", None)], "el")
    out = main.run_stt(dict(P, check=True))
    assert (out["lang"], out["picked"], seen) == ("el", "en", ["el"])
    assert main.stt_counts["switched"] == 1


def test_whisper_missing_is_said(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODELS_DIR", str(tmp_path))
    w = engines.WhisperEngine()
    assert w.installed() is False
    with pytest.raises(Refused) as e:
        w.transcribe("x.ogg", "en")
    assert e.value.code == "whisper_missing"


@pytest.mark.parametrize("name, repo", [
    ("large", "models--Systran--faster-whisper-large-v3"),
    ("turbo", "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo"),
    ("distil-large-v3", "models--Systran--faster-distil-whisper-large-v3"),
    ("Systran/faster-whisper-medium", "models--Systran--faster-whisper-medium"),
])
def test_whisper_is_found_by_its_short_names(tmp_path, monkeypatch, name, repo):
    import importlib.util
    monkeypatch.setattr(config, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(config, "STT_MODEL", name)
    monkeypatch.setattr(importlib.util, "find_spec", lambda n: object())
    assert engines.WhisperEngine().installed() is False
    snap = tmp_path / "faster-whisper" / repo / "snapshots" / "1"
    snap.mkdir(parents=True)
    (snap / "model.bin").write_bytes(b"x")
    assert engines.WhisperEngine().installed() is True


def test_whisper_needs_both_the_model_and_the_package(tmp_path, monkeypatch):
    import importlib.util
    monkeypatch.setattr(config, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(config, "STT_MODEL", "large-v3-turbo")
    snap = tmp_path / "faster-whisper" / "models--x--faster-whisper-large-v3-turbo" / "snapshots" / "1"
    snap.mkdir(parents=True)
    monkeypatch.setattr(importlib.util, "find_spec", lambda n: object())
    assert engines.WhisperEngine().installed() is False
    (snap / "model.bin").write_bytes(b"x")
    assert engines.WhisperEngine().installed() is True
    monkeypatch.setattr(importlib.util, "find_spec", lambda n: None)
    assert engines.WhisperEngine().installed() is False


@pytest.mark.parametrize("files, models, lid", [
    (["el.tzf", "en-ru-uk.tzf", "tinylid.bin"], ["el", "en"], True),
    (["en-ru-uk.tzf"], ["en"], False),  # no detector, one language: the picked one is used
])
def test_tinyasr_command(tmp_path, monkeypatch, files, models, lid):
    for f in [*files, "silero_vad.onnx", "sr-tinyasr"]:
        (tmp_path / f).write_bytes(b"x")
    (tmp_path / "sr-tinyasr").chmod(0o755)
    monkeypatch.setattr(config, "TINYASR_DIR", str(tmp_path))
    monkeypatch.setattr(config, "TINYASR_BIN", str(tmp_path / "sr-tinyasr"))
    cmds = []

    def run(cmd, **k):
        cmds.append(cmd)
        out = b"\0" * 64000 if cmd[0] == "ffmpeg" else json.dumps(
            {"text": " γεια ", "words": [["γεια", 0, 1]], "lang": "el", "audio_s": 1.0}).encode()
        return types.SimpleNamespace(returncode=0, stdout=out, stderr=b"")

    monkeypatch.setattr(engines.subprocess, "run", run)
    t = engines.TinyAsrEngine()
    assert t.transcribe("x.ogg", "en") == ("γεια", 1.0, [("γεια", None)], "el")
    given = [cmds[1][i + 1].split("=")[0] for i, a in enumerate(cmds[1]) if a == "--model"]
    assert given == models and ("--lid" in cmds[1]) is lid
    assert t.status()["detector"] is lid
