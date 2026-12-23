"""sync_wod_books.py: resuming a download and applying a saved duplicate choice. No network."""
import sys
import types

import pytest


class _Bar:
    def __init__(self, *a, **k):
        pass

    def update(self, n):
        pass

    def close(self):
        pass


@pytest.fixture
def sync(monkeypatch, tmp_path):
    # Only the HTTP session and the progress bar are replaced; stub the imports that may be missing.
    stubs = {"bs4": {"BeautifulSoup": object}, "tqdm": {"tqdm": _Bar}, "dotenv": {"load_dotenv": lambda *a, **k: None},
             "requests": {"Session": object}, "urllib3": None}
    for name, attrs in stubs.items():
        try:
            __import__(name)
        except ImportError:
            if attrs is None:
                pytest.skip(f"{name} not installed")
            mod = types.ModuleType(name)
            for k, v in attrs.items():
                setattr(mod, k, v)
            monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "sync_wod_books", raising=False)
    import sync_wod_books as mod

    monkeypatch.setattr(mod, "tqdm", _Bar)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    s = mod.WoDBookSyncer.__new__(mod.WoDBookSyncer)
    s.base_url = "http://books.invalid/"
    s.local_base_dir = tmp_path
    s.downloaded_files, s.skipped_files, s.failed_files = [], [], []
    return s


class _Resp:
    def __init__(self, status, body=b"", headers=None):
        self.status_code, self.body, self.headers = status, body, headers or {}

    def iter_content(self, chunk_size=8192):
        yield self.body

    def close(self):
        pass


class _Session:
    """A server holding `body`; with ranges=False it ignores Range and sends the whole file."""

    def __init__(self, body, ranges):
        self.body, self.ranges = body, ranges

    def get(self, url, headers=None, stream=True, timeout=30):
        rng = (headers or {}).get("Range")
        if not rng or not self.ranges:
            return _Resp(200, self.body, {"content-length": str(len(self.body))})
        start = int(rng.split("=")[1].rstrip("-"))
        if start >= len(self.body):
            return _Resp(416)
        return _Resp(206, self.body[start:], {"content-range": f"bytes {start}-{len(self.body) - 1}/{len(self.body)}"})


BODY = bytes(range(256)) * 4  # 1024 bytes


def _download(sync, existing, ranges, remote_size=len(BODY)):
    sync.session = _Session(BODY, ranges)
    sync.get_remote_file_size = lambda url: remote_size
    path = sync.local_base_dir / "book.pdf"
    path.write_bytes(existing)
    assert sync.download_file("http://books.invalid/book.pdf", path) is True
    return path.read_bytes()


def test_resume_appends_the_missing_part(sync):
    assert _download(sync, BODY[:400], ranges=True) == BODY


def test_server_without_range_replaces_the_partial_file(sync):
    assert _download(sync, BODY[:400], ranges=False) == BODY


def test_oversized_local_file_is_downloaded_again(sync):
    assert _download(sync, BODY[:400] + BODY, ranges=True) == BODY


def test_416_with_unknown_remote_size_keeps_the_file(sync):
    assert _download(sync, BODY, ranges=True, remote_size=None) == BODY
    assert sync.skipped_files == ["book.pdf"]


def _copies(sync, *rel):
    out = []
    for r in rel:
        p = sync.local_base_dir / r
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"same")
        out.append({"path": p, "relative": r, "size": 4, "size_mb": 0.0, "hash": "h1"})
    return out


def test_saved_keep_one_with_the_kept_file_gone_deletes_nothing(sync, monkeypatch):
    files = _copies(sync, "x/k.pdf", "z/k.pdf")
    sync.find_duplicates = lambda: {"k.pdf": {"all_files": files, "by_hash": {"h1": files}}}
    sync.load_duplicate_choices = lambda: {"k.pdf": {"action": "keep_one", "keep_paths": ["old/k.pdf"], "hash": "h1"}}
    sync.save_duplicate_choices = lambda choices: None
    asked = []

    def fake_input(prompt=""):
        asked.append(prompt)
        raise KeyboardInterrupt  # the question was reached; stop there

    monkeypatch.setattr("builtins.input", fake_input)
    try:
        sync.handle_duplicates_interactive()
    except KeyboardInterrupt:
        pass
    assert asked
    assert all(f["path"].exists() for f in files)


def test_saved_keep_one_still_applies_when_the_kept_file_is_there(sync, monkeypatch):
    files = _copies(sync, "old/k.pdf", "z/k.pdf")
    sync.find_duplicates = lambda: {"k.pdf": {"all_files": files, "by_hash": {"h1": files}}}
    sync.load_duplicate_choices = lambda: {"k.pdf": {"action": "keep_one", "keep_paths": ["old/k.pdf"], "hash": "h1"}}
    sync.save_duplicate_choices = lambda choices: None
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked although the saved choice is valid"))
    sync.handle_duplicates_interactive()
    assert [f["path"].exists() for f in files] == [True, False]
