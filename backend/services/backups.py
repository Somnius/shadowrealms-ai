"""
Backups from the admin panel and the nightly run (docs/BACKUPS.md). Both call scripts/sr-backup.sh,
the same script an admin runs by hand; restore is only done with that script, never from here.

The panel can back up now, list, download and delete. A backup made with --with-secrets is never
listed for download. The nightly run (SR_BACKUP_NIGHTLY, on by default on the native install) makes
a "-nightly" backup once a day after SR_BACKUP_HOUR (default 4) and keeps the newest SR_BACKUP_KEEP (7).

On the Docker install the backend container can't reach the database container's pg_dump, so there
the panel only lists and downloads; backups are made with the script on the host.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

NAME_RE = re.compile(r"^sr-(native|docker)-[0-9]{8}-[0-9]{6}(-[a-z0-9-]{1,32})?\.tar$")
SCRIPT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "sr-backup.sh"))


def mode() -> str:
    return "native" if (os.environ.get("SR_BACKUP_MODE") or "") == "native" else "docker"


def backup_dir() -> str:
    d = os.environ.get("SR_BACKUP_DIR")
    if d:
        return d
    if mode() == "native":
        home = os.environ.get("SR_HOME") or os.path.expanduser("~/.local/share/shadowrealms")
        return os.path.join(home, "backups")
    return os.path.abspath(os.path.join(os.path.dirname(SCRIPT), "..", "data", "backups"))


def can_create() -> bool:
    return mode() == "native" and os.access(SCRIPT, os.X_OK)


def valid_name(name: str) -> bool:
    return bool(name) and bool(NAME_RE.fullmatch(name))


def downloadable(name: str) -> bool:
    return valid_name(name) and not name.endswith("-secrets.tar")


def path_of(name: str) -> Optional[str]:
    """The file for a valid backup name, or None. Names never contain a path."""
    if not valid_name(name):
        return None
    p = os.path.join(backup_dir(), name)
    return p if os.path.isfile(p) else None


def local_now(ts: Optional[float] = None) -> datetime:
    """The server's local wall-clock time (naive), also when the process itself runs with TZ=UTC
    as the native backend does: the nightly hour and the backup names are local (docs/BACKUPS.md)."""
    try:
        with open("/etc/localtime", "rb") as f:
            zone = ZoneInfo.from_file(f)
    except (OSError, ValueError):
        return datetime.fromtimestamp(ts) if ts is not None else datetime.now()
    return datetime.fromtimestamp(time.time() if ts is None else ts, zone).replace(tzinfo=None)


def list_backups() -> List[Dict]:
    d = backup_dir()
    out = []
    try:
        names = os.listdir(d)
    except OSError:
        return []
    for n in names:
        if not valid_name(n):
            continue
        st = os.stat(os.path.join(d, n))
        out.append({
            "name": n,
            "size": st.st_size,
            "created": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "nightly": n.endswith("-nightly.tar"),
            "secrets": n.endswith("-secrets.tar"),
            "downloadable": downloadable(n),
        })
    out.sort(key=lambda b: b["name"], reverse=True)
    return out


_status_lock = threading.Lock()
_local_running = False


def _lock_held() -> bool:
    """True while any process holds the script's lock (a backup is running)."""
    import fcntl
    path = os.path.join(backup_dir(), ".lock")
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def _status_file() -> str:
    return os.path.join(backup_dir(), ".status.json")


def _save_status(last: Optional[str], error: Optional[str]) -> None:
    try:
        tmp = _status_file() + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"last": last, "error": error, "at": int(time.time())}, f)
        os.replace(tmp, _status_file())
    except OSError as e:
        logger.warning("backup status not saved: %s", type(e).__name__)


def status() -> Dict:
    """Shared by every worker: running from the lock, last result from .status.json."""
    out = {"running": False, "last": None, "error": None, "at": None}
    try:
        with open(_status_file()) as f:
            out.update({k: v for k, v in json.load(f).items() if k in ("last", "error", "at")})
    except (OSError, ValueError):
        pass
    with _status_lock:
        out["running"] = _local_running or _lock_held()
    return out


def _run(args: List[str], timeout: int = 1800) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["SR_BACKUP_MODE"] = mode()
    env.pop("TZ", None)  # the script names backups by the server's local time, not this process's UTC
    return subprocess.run([SCRIPT, *args], capture_output=True, text=True, timeout=timeout, env=env)


def _create_job(tag: str) -> bool:
    global _local_running
    ok = False
    try:
        r = _run(["create", "--tag", tag])
        if r.returncode == 0:
            ok = True
            _save_status((r.stdout.strip().split() or [None])[0], None)
        else:
            err = (r.stderr.strip().splitlines() or ["backup failed"])[-1][:200]
            logger.warning("backup (%s) failed: %s", tag, err)
            _save_status(None, err)
    except Exception as e:  # noqa: BLE001
        logger.warning("backup (%s) failed: %s", tag, type(e).__name__)
        _save_status(None, type(e).__name__)
    finally:
        with _status_lock:
            _local_running = False
    return ok


def start_create(tag: str = "manual") -> bool:
    """Start a backup in the background; False if one is already running (in any worker)."""
    global _local_running
    with _status_lock:
        if _local_running or _lock_held():
            return False
        _local_running = True
    threading.Thread(target=_create_job, args=(tag,), name="backup", daemon=True).start()
    return True


def delete(name: str) -> bool:
    p = path_of(name)
    if not p:
        return False
    os.remove(p)
    return True


# ---- nightly -----------------------------------------------------------------------------------

def nightly_on() -> bool:
    v = (os.environ.get("SR_BACKUP_NIGHTLY") or "").strip().lower()
    if v in ("0", "false", "off", "no"):
        return False
    return can_create()


def _hour() -> int:
    try:
        return min(23, max(0, int(os.environ.get("SR_BACKUP_HOUR", "4"))))
    except ValueError:
        return 4


def _keep() -> int:
    try:
        return max(1, int(os.environ.get("SR_BACKUP_KEEP", "7")))
    except ValueError:
        return 7


def nightly_due(now: datetime, backups: List[Dict], hour: int) -> bool:
    """Due once a day: past `hour`, and no nightly backup made today after that hour."""
    if now.hour < hour:
        return False
    today = now.strftime("%Y%m%d")
    for b in backups:
        if b["nightly"] and b["name"].split("-")[2] == today:
            return False
    return True


def _loop() -> None:
    global _local_running
    retry_after = 0.0
    while True:
        try:
            if (nightly_on() and time.time() >= retry_after and not status()["running"]
                    and nightly_due(local_now(), list_backups(), _hour())):
                with _status_lock:
                    _local_running = True
                if _create_job("nightly"):
                    _run(["prune", str(_keep())], timeout=120)
                else:
                    retry_after = time.time() + 3600  # a failing backup is tried once an hour, not every 10 minutes
        except Exception as e:  # noqa: BLE001
            logger.warning("nightly backup: %s", type(e).__name__)
        time.sleep(600)


_started = False


def start_nightly() -> bool:
    """One thread, in the first gunicorn worker only (main.start_background_jobs)."""
    global _started
    if _started or not nightly_on():
        return False
    _started = True
    threading.Thread(target=_loop, name="backup-nightly", daemon=True).start()
    return True
