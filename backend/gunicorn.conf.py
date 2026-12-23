"""
Production server settings (v0.9 phase 5; docs/SECURITY_MODEL.md "Production server").

gthread workers: each request (including a ~55 s Server-Sent Events stream from routes/events.py
and a Storyteller reply of up to ~55 s) holds one thread, so the thread count must leave room
next to the SSE cap (SR_EVENTS_MAX_STREAMS, per process). For gthread workers `timeout` is the
worker heartbeat, not a per-request limit, so long streams are fine.

--preload: the app (and migrate_db) is built once in the master, then forked; background
threads (RAG re-embed, nightly backup, chronicle nightly run, voice clip sweep) are started in
one worker after the fork, because threads don't survive fork() and locks held by them could
deadlock the children. When that worker dies, the next one booted takes the jobs over.
Every value can be overridden with the environment variable named next to it.
"""

import os

os.environ.setdefault("SR_DEFER_BACKGROUND_JOBS", "1")

try:
    # Escape CR/LF and control characters in every log record, gunicorn's own included
    # (user agents and paths reach the access/error logs). main.py installs it as well.
    from services.log_safety import install_log_sanitizer

    install_log_sanitizer()
except ImportError:  # pragma: no cover - config file loaded from another directory
    pass


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# Loopback only: nginx on this host is the only client. Anything that can reach this port can
# send its own X-Forwarded-For, which the app trusts for one hop (rate limits, lockouts).
bind = os.environ.get("GUNICORN_BIND", "127.0.0.1:5000")
workers = _int("GUNICORN_WORKERS", 2)
worker_class = "gthread"
threads = _int("GUNICORN_THREADS", 48)
timeout = _int("GUNICORN_TIMEOUT", 120)             # heartbeat for gthread workers
graceful_timeout = _int("GUNICORN_GRACEFUL_TIMEOUT", 30)
keepalive = _int("GUNICORN_KEEPALIVE", 5)
preload_app = True
max_requests = 0                                     # no periodic recycling (SSE streams would drop)
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1,::1")
limit_request_line = 8190
limit_request_fields = 100
limit_request_field_size = 8190

# Access log to stdout; %(U)s is the path WITHOUT the query string so SSE ?ticket= values and
# other query parameters never land in the logs. %({x-forwarded-for}i)s is the client nginx saw.
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOGLEVEL", "info")
access_log_format = '%({x-forwarded-for}i)s "%(m)s %(U)s" %(s)s %(B)s %(M)sms "%(a)s"'
proc_name = "shadowrealms-backend"


# The worker that runs the background jobs, tracked in the master. A reload (HUP) loads this
# file again, so the first worker of the new generation becomes the owner.
_jobs_worker = None


def pre_fork(server, worker):
    global _jobs_worker
    if _jobs_worker is None:
        _jobs_worker = worker


def child_exit(server, worker):
    # Runs in the master for every worker that ends (crash, OOM kill, missed heartbeat).
    global _jobs_worker
    if worker is _jobs_worker:
        _jobs_worker = None
        server.log.info("Background jobs worker (pid %s) ended; the next worker started takes them over",
                        worker.pid)


def post_fork(server, worker):
    # Background jobs in exactly one worker: the nightly backup, the chronicle nightly run and
    # the voice clip sweep are long-running loops, so a replacement must start them again.
    if worker is _jobs_worker:
        try:
            import wsgi

            wsgi.start_background_jobs(wsgi.app)
        except Exception as e:  # noqa: BLE001
            server.log.warning("Background jobs not started: %s", e)
