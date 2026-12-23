"""The native install's scripts (native/, scripts/sr-backup.sh) against a throwaway SR_HOME with stub binaries."""
import importlib.util
import os
import shutil
import subprocess
import tarfile
import time

import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SR_NATIVE = os.path.join(REPO, "native", "sr-native.sh")
SR_BACKUP = os.path.join(REPO, "scripts", "sr-backup.sh")

pytestmark = pytest.mark.skipif(not (os.path.isfile(SR_NATIVE) and os.path.isdir("/proc/self")),
                                reason="needs the whole repository on Linux")


@pytest.fixture
def home(tmp_path):
    for d in ("run", "logs", "data/pg", "data/chroma", "runtime/pgsql/bin"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "settings.env").write_text("POSTGRES_USER=u\nPOSTGRES_PASSWORD=p\nPOSTGRES_DB=d\nTZ=Asia/Tokyo\nVERSION=0.0.1\n")
    return tmp_path


def _stub(home, name, body="exit 0"):
    p = home / "runtime" / "pgsql" / "bin" / name
    p.write_text("#!/bin/sh\n" + body + "\n")
    p.chmod(0o755)


def _run(script, home, *args, cwd=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SR_")}
    env.update(SR_HOME=str(home), SR_BACKUP_MODE="native")
    return subprocess.run([script, *args], capture_output=True, text=True, env=env, cwd=cwd, timeout=60)


def _pid_id(pid):
    with open(f"/proc/{pid}/stat") as f:
        started = f.read().rsplit(") ", 1)[1].split()[19]
    with open("/proc/sys/kernel/random/boot_id") as f:
        return f"{f.read().strip()} {started}\n"


def test_rendered_environment_is_utc_and_has_the_code_version(home):
    spec = importlib.util.spec_from_file_location("render_env", os.path.join(REPO, "native", "render_env.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.main(str(home))
    backend = (home / "run" / "backend.env").read_text().splitlines()
    assert "export TZ=UTC" in backend and "export PGTZ=UTC" in backend
    assert f"export VERSION={m.repo_version()}" in backend and m.repo_version() != "0.0.1"
    assert "export TZ=UTC" in (home / "run" / "speech.env").read_text().splitlines()


def test_stop_leaves_another_program_with_a_reused_pid_alone(home):
    other = subprocess.Popen(["sleep", "60"])
    try:
        (home / "run" / "redis.pid").write_text(f"{other.pid}\n")
        (home / "run" / "redis.start").write_text("another-boot 1\n")
        r = _run(SR_NATIVE, home, "stop")
        assert r.returncode == 0, r.stderr
        assert other.poll() is None and "redis: stopped" not in r.stdout
        assert not (home / "run" / "redis.pid").exists()
    finally:
        other.kill()
        other.wait()


def test_stop_waits_for_the_backend_to_end(home):
    # started through a shell that exits, so init reaps it and its pid really goes away
    pid = int(subprocess.run(
        ["bash", "-c", "(trap 'sleep 1.5; exit 0' TERM; while :; do sleep 0.1; done) >/dev/null 2>&1 & echo $!"],
        capture_output=True, text=True).stdout)
    (home / "run" / "backend.pid").write_text(f"{pid}\n")
    (home / "run" / "backend.start").write_text(_pid_id(pid))
    time.sleep(0.3)
    r = _run(SR_NATIVE, home, "stop")
    assert "backend: stopped" in r.stdout, r.stdout + r.stderr
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def _backup(home):
    for name in ("pg_ctl", "pg_dump"):
        _stub(home, name, 'while [ $# -gt 0 ]; do [ "$1" = -f ] && echo dump >"$2"; shift; done; exit 0')
    _stub(home, "postgres", "echo 'postgres (PostgreSQL) 16.1'")
    _stub(home, "psql", f'while [ $# -gt 0 ]; do [ "$1" = -f ] && cp "$2" "{home}/ran.sql"; shift; done; exit 0')
    # a relative path from another folder
    r = _run("./sr-backup.sh", home, "create", cwd=os.path.dirname(SR_BACKUP))
    assert r.returncode == 0, r.stderr
    return r.stdout.split()[0]


def test_restore_replaces_the_whole_schema_in_one_transaction(home):
    name = _backup(home)
    _stub(home, "pg_restore", "echo 'CREATE TABLE public.t ();'")
    r = _run("./sr-backup.sh", home, "restore", name, "--yes", cwd=os.path.dirname(SR_BACKUP))
    assert "pre-restore backup: sr-native-" in r.stdout, r.stderr
    sql = (home / "ran.sql").read_text()
    order = [sql.index(s) for s in ("BEGIN;", "DROP SCHEMA IF EXISTS public CASCADE;", "CREATE SCHEMA public;",
                                    "CREATE TABLE public.t", "COMMIT;")]
    assert order == sorted(order)


def test_restore_never_runs_half_a_dump(home):
    name = _backup(home)
    _stub(home, "pg_restore", "echo 'CREATE TABLE public.t ();'; exit 1")
    r = _run(SR_BACKUP, home, "restore", name, "--yes", "--no-pre-backup")
    assert r.returncode != 0 and "restore failed while restoring the database" in r.stderr
    assert not (home / "ran.sql").exists() and "pre-restore" not in r.stdout + r.stderr


def test_backup_holds_the_parts_it_lists(home):
    with tarfile.open(home / "backups" / _backup(home)) as t:
        assert {"manifest.json", "db.dump", "chroma.tar.gz"} <= set(t.getnames())


not_root = pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")


@not_root
def test_restore_changes_nothing_when_the_files_cant_be_put_back(home):
    archive = home / "data" / "chronicle_archive" / "1-x"
    archive.mkdir(parents=True)
    (archive / "minutes.md").write_text("m")
    name = _backup(home)
    _stub(home, "pg_restore", "echo 'CREATE TABLE public.t ();'")
    archive.chmod(0o500)
    try:
        r = _run(SR_BACKUP, home, "restore", name, "--yes", "--no-pre-backup")
    finally:
        archive.chmod(0o700)
    assert r.returncode != 0 and str(archive) in r.stderr and "nothing was changed" in r.stderr
    assert not (home / "ran.sql").exists() and not list((home / "data").glob("chroma.old-*"))
    assert not list((home / "backups").glob(".restore.*"))


@not_root
def test_docker_backup_and_restore_of_archives_only_root_can_read(tmp_path):
    root = tmp_path / "repo"
    archive = root / "data" / "chronicle_archive" / "1-x"
    for d in (archive, root / "data" / "vector_db", root / "scripts", root / "backend", tmp_path / "bin"):
        d.mkdir(parents=True)
    (archive / "minutes.md").write_text("before")
    shutil.copy(SR_BACKUP, root / "scripts")
    (root / "env.template").write_text("VERSION=0.0.1\n")
    (root / "site.sh").write_text("#!/bin/sh\nexit 0\n")
    (root / "site.sh").chmod(0o755)
    # the one-off container is root: the stub opens the folder for the time of its tar
    docker = tmp_path / "bin" / "docker"
    docker.write_text(f"""#!/bin/bash
case "$*" in
  "compose run "*" backend "*)
    while [ "$1" != backend ]; do shift; done; shift
    chmod 700 "{archive}"; tar "${{@/\\/app\\/data/{str(root / 'data').replace('/', chr(92) + '/')}}}"; rc=$?
    chmod 000 "{archive}"; exit $rc ;;
  *"postgres --version") echo "postgres (PostgreSQL) 16.1" ;;
  *pg_dump*) echo dump ;;
  *psql*) cat >/dev/null ;;
esac
""")
    docker.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("SR_")}
    env.update(SR_BACKUP_MODE="docker", PATH=f"{docker.parent}:{env['PATH']}")

    def run(*args):
        return subprocess.run([str(root / "scripts" / "sr-backup.sh"), *args], capture_output=True, text=True,
                              env=env, timeout=60)

    archive.chmod(0)
    try:
        r = run("create")
        assert r.returncode == 0, r.stderr
        archive.chmod(0o700)
        (archive / "minutes.md").write_text("after")
        archive.chmod(0)
        r = run("restore", r.stdout.split()[0], "--yes")
        assert r.returncode == 0, r.stderr
    finally:
        archive.chmod(0o700)
    assert (archive / "minutes.md").read_text() == "before"
