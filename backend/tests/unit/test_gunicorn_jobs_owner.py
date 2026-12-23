"""gunicorn.conf.py: the background jobs (nightly backup, chronicle nightly run, voice sweep) run in
one worker, and a replacement takes them over when that worker ends."""

import os
import runpy
import sys
import types

import pytest

CONF = os.path.join(os.path.dirname(__file__), "..", "..", "gunicorn.conf.py")


class Log:
    def info(self, *a):
        pass


class Server:
    log = Log()


class Worker:
    def __init__(self, age):
        self.age = age
        self.pid = 1000 + age


@pytest.fixture
def conf(monkeypatch):
    started = []
    wsgi = types.ModuleType("wsgi")
    wsgi.app = object()
    wsgi.start_background_jobs = lambda app: started.append(app)
    monkeypatch.setitem(sys.modules, "wsgi", wsgi)
    monkeypatch.setenv("SR_DEFER_BACKGROUND_JOBS", "1")
    ns = runpy.run_path(CONF)

    def boot(worker):  # what the arbiter does for one worker: pre_fork in the master, post_fork in the child
        ns["pre_fork"](Server(), worker)
        ns["post_fork"](Server(), worker)

    return ns, boot, started


def test_jobs_start_in_one_worker_only(conf):
    ns, boot, started = conf
    boot(Worker(1))
    boot(Worker(2))
    assert len(started) == 1


def test_replacement_takes_the_jobs_when_the_owner_dies(conf):
    ns, boot, started = conf
    w1, w2 = Worker(1), Worker(2)
    boot(w1)
    boot(w2)
    ns["child_exit"](Server(), w1)
    boot(Worker(3))
    assert len(started) == 2


def test_no_second_start_when_another_worker_dies(conf):
    ns, boot, started = conf
    w1, w2 = Worker(1), Worker(2)
    boot(w1)
    boot(w2)
    ns["child_exit"](Server(), w2)
    boot(Worker(3))
    assert len(started) == 1


def test_reload_gives_the_jobs_to_the_new_generation(conf, monkeypatch):
    ns, boot, started = conf
    old = Worker(1)
    boot(old)
    ns2 = runpy.run_path(CONF)  # HUP loads the config file again
    new = Worker(3)
    ns2["pre_fork"](Server(), new)
    ns2["post_fork"](Server(), new)
    ns2["child_exit"](Server(), old)  # the old generation ends after the new one is up
    later = Worker(4)
    ns2["pre_fork"](Server(), later)
    ns2["post_fork"](Server(), later)
    assert len(started) == 2
