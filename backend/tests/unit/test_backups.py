import os
from datetime import datetime

from services import backups as b


def test_names():
    assert b.valid_name("sr-native-20261221-000005-test.tar")
    assert b.valid_name("sr-docker-20261221-040000-nightly.tar")
    for bad in ("../x.tar", "sr-native-2026-x.tar", "sr-native-20261221-000005-../../a.tar", "", "a/sr-native-20261221-000005.tar"):
        assert not b.valid_name(bad)
    assert not b.downloadable("sr-native-20261221-000005-secrets.tar")
    assert b.downloadable("sr-native-20261221-000005.tar")


def test_list_and_path(tmp_path, monkeypatch):
    monkeypatch.setenv("SR_BACKUP_DIR", str(tmp_path))
    for n in ("sr-native-20261220-040000-nightly.tar", "sr-native-20261221-000005-secrets.tar", "notes.txt"):
        (tmp_path / n).write_bytes(b"x")
    names = [x["name"] for x in b.list_backups()]
    assert names == ["sr-native-20261221-000005-secrets.tar", "sr-native-20261220-040000-nightly.tar"]
    assert [x["downloadable"] for x in b.list_backups()] == [False, True]
    assert b.path_of("notes.txt") is None and b.path_of("../etc/passwd") is None
    assert b.delete("sr-native-20261220-040000-nightly.tar") and not (tmp_path / "sr-native-20261220-040000-nightly.tar").exists()
    assert not b.delete("sr-native-20261220-040000-nightly.tar")


def test_nightly_due():
    ls = [{"name": "sr-native-20261221-040211-nightly.tar", "nightly": True}]
    assert not b.nightly_due(datetime(2026, 12, 21, 3, 59), [], 4)
    assert b.nightly_due(datetime(2026, 12, 21, 4, 5), [], 4)
    assert not b.nightly_due(datetime(2026, 12, 21, 9, 0), ls, 4)
    assert b.nightly_due(datetime(2026, 12, 22, 4, 1), ls, 4)


def test_docker_cannot_create(monkeypatch):
    monkeypatch.delenv("SR_BACKUP_MODE", raising=False)
    assert b.mode() == "docker" and not b.can_create() and not b.nightly_on()
    monkeypatch.setenv("SR_BACKUP_MODE", "native")
    monkeypatch.setenv("SR_BACKUP_NIGHTLY", "off")
    assert not b.nightly_on()


def test_running_follows_the_script_lock(tmp_path, monkeypatch):
    import fcntl
    monkeypatch.setenv("SR_BACKUP_DIR", str(tmp_path))
    assert b.status()["running"] is False
    fd = os.open(tmp_path / ".lock", os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        assert b.status()["running"] is True
        assert b.start_create("manual") is False
    finally:
        os.close(fd)
    assert b.status()["running"] is False


def test_status_file_is_shared(tmp_path, monkeypatch):
    monkeypatch.setenv("SR_BACKUP_DIR", str(tmp_path))
    b._save_status(None, "disk full")
    s = b.status()
    assert s["error"] == "disk full" and s["last"] is None


def test_name_with_newline_is_refused():
    assert not b.valid_name("sr-native-20261221-000000-x-secrets.tar\n")


def test_local_time_survives_a_utc_process(monkeypatch):
    """The native backend runs with TZ=UTC; the nightly hour and file times stay the server's local ones."""
    import time
    from zoneinfo import ZoneInfo
    with open("/etc/localtime", "rb") as f:
        zone = ZoneInfo.from_file(f)
    ts = 1798070400  # 2026-12-24 00:00:00 UTC
    want = datetime.fromtimestamp(ts, zone).replace(tzinfo=None)
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        assert b.local_now(ts) == want
    finally:
        monkeypatch.undo()
        time.tzset()


def test_script_is_not_run_in_utc(monkeypatch):
    seen = {}
    monkeypatch.setenv("TZ", "UTC")
    monkeypatch.setattr(b.subprocess, "run", lambda *a, **k: seen.update(k["env"]))
    b._run(["list"])
    assert "TZ" not in seen and seen["SR_BACKUP_MODE"] == "docker"
