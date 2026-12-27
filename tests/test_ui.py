#!/usr/bin/env python3
"""Tests for ledger/viewer, but for its notes.
Run: python3 -I test_ui.py (prints PASS/FAIL per test)."""

from __future__ import annotations

import atexit
import contextlib
import datetime
import errno
import hashlib
import http.client
import importlib.util
import io
import itertools
import json
import os
import random
import re
import select
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import ModuleSpec, SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import Any, TypeVar
from unittest import mock
from urllib.parse import urlsplit

T = TypeVar("T")  # what the call that run_bounded guards gives back

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import test_stand_in as stand  # noqa: E402
from ledger_lines import append, in_weeks, init, put, read, write  # noqa: E402

PROJECT: str = "0123456789abcdef"  # the ledger of a test is in weekly files

# loaded by path, viewer/server.py makes the package known
_spec: ModuleSpec | None = importlib.util.spec_from_file_location(
    "ui", stand.SCRIPTS / "ledger" / "viewer" / "server.py"
)
assert _spec is not None and _spec.loader is not None
ui: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ui)
viewer_answers: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.viewer.answers"
)
viewer_diff: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.viewer.diff"
)
viewer_running: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.viewer.running"
)
note_ops: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.operations.entries.notes"
)
ledger_git: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.git.reading"
)
git_call_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.git_call"
)
stage_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.stage"
)
change_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.change"
)
errors_mod: ModuleType = importlib.import_module("research_kit.scripts.ledger.errors")
session_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.session"
)
old_ledger_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.migrations.v0_3_9_to_v0_3_10.old_ledger"
)
reading_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.reading"
)
moving: ModuleType = importlib.import_module(
    "research_kit.scripts.migrations.v0_3_9_to_v0_3_10.move"
)
views: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.reports.views"
)
kit_const: ModuleType = importlib.import_module("research_kit.scripts.constants")
ledger_const: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.constants"
)
WINDOWS: bool = os.name == "nt"
REAL_DIST: Path = ui.DIST
RK_PY: Path = stand.SCRIPTS / "rk.py"
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # hermetic: no claims (S-6 R2)
os.environ.pop("RK_SESSION_ID", None)  # read first by the core (arch1-r6 I6)
os.environ.pop("CODEX_THREAD_ID", None)  # a Codex shell sets it; read by the core
os.environ.pop("OPENCODE_SESSION_ID", None)  # an opencode shell sets it; same
os.environ.pop("VIBE_SESSION", None)  # a Vibe shell sets it; rk looks the id up
os.environ.pop("RK_VIBE_PID", None)
# rk keeps the lines it wrote in its cache folder: never the real ~/.cache
_CACHE: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
os.environ["XDG_CACHE_HOME"] = _CACHE.name

# main() writes a state file: never into the real ~/.cache, whatever a test does.
_STATE_ROOT: str = tempfile.mkdtemp(prefix="rk-ui-state-")
atexit.register(shutil.rmtree, _STATE_ROOT, ignore_errors=True)
viewer_running.STATE_DIR = Path(_STATE_ROOT) / "ui"

TWO: list[str] = [
    '{"ts":"2026-11-13T12:00:00+01:00","who":"lead","ev":"add","id":"T-1","f":'
    '{"type":"task","title":"a","status":"open","owner":"x","stage":"","note":"n",'
    '"links":[],"refs":[]}}',
    '{"ts":"2026-11-13T12:05:00+01:00","who":"hook","ev":"set","id":"T-1","f":'
    '{"status":"running"}}',
    '{"ts":"2026-11-13T12:06:00+01:00","who":"lead","ev":"add","id":"D-1","f":'
    '{"type":"decision","title":"b","status":"done","owner":"user","stage":"",'
    '"note":"","links":["T-1"],"refs":[],"source":"old.md:3","legacy_id":"D-07",'
    '"imported":true,"date":"2026-10-01"}}',
]


@contextlib.contextmanager
def tmpdir() -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as d:
        yield Path(d).resolve()


def mk_repo(tmp: Path, lines: list[str], project: str = PROJECT) -> Path:
    """A repo dir under tmp whose ledger holds `lines`, in weekly files; in one file
    for project ""."""
    repo: Path = tmp / "repo"
    if project and any('"ev": "renumber"' in ln for ln in lines):
        write(repo, lines)  # its links take their fixed ids from the real move
        moving.migrate(repo)
    else:
        write(repo, in_weeks(lines) if project else lines, project)
    return repo


def mk_dist(tmp: Path) -> Path:
    """A fake built bundle tmp/ui/dist, plus tmp/ui/secret.txt beside it."""
    dist: Path = tmp / "ui" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><p>rk ui</p>")
    (dist / "assets" / "app.js").write_text("console.log(1);")
    (tmp / "ui" / "secret.txt").write_text("secret")
    return dist


def serve(repo: Path, dist: Path) -> tuple[ThreadingHTTPServer, str]:
    """Handler on 127.0.0.1, free port, daemon thread; returns server, base URL."""
    server: ThreadingHTTPServer = ui.ThreadingHTTPServer(  # as main() makes it
        ("127.0.0.1", 0), ui.make_handler(repo, dist)
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def req(
    base: str, path: str, method: str = "GET", host: str | None = None
) -> tuple[int, dict[str, str], bytes]:
    """Raw request (path sent as given, no client-side normalising).

    host: None = the client's default Host header, "" = no Host header."""
    u = urlsplit(base)
    conn: http.client.HTTPConnection = http.client.HTTPConnection(
        u.hostname or "", u.port, timeout=5
    )
    try:
        if host is None:
            conn.request(method, path)
        else:
            conn.putrequest(method, path, skip_host=True)
            if host:
                conn.putheader("Host", host)
            conn.endheaders()
        r: http.client.HTTPResponse = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    finally:
        conn.close()


@contextlib.contextmanager
def running(
    lines: list[str], project: str = PROJECT
) -> Iterator[tuple[Path, Path, str]]:
    """repo, dist, base URL of a served temp repo; shuts the server down."""
    with tmpdir() as tmp:
        repo: Path = mk_repo(tmp, lines, project)
        dist: Path = mk_dist(tmp)
        server, base = serve(repo, dist)
        try:
            yield repo, dist, base
        finally:
            server.shutdown()
            server.server_close()


def call_main(argv: list[str]) -> tuple[int, str]:
    """ui.main(argv) with stderr captured. Under QuickServer: a main() that gets
    as far as serving returns at once, so a broken test fails instead of hanging."""
    err: io.StringIO = io.StringIO()
    with contextlib.redirect_stderr(err), patched(ThreadingHTTPServer=quick_server()):
        rc: int = ui.main(argv)
    return rc, err.getvalue()


def test_head_changes_only_with_its_files() -> None:
    """B1: GET /api/head is the viewer's cheap change probe: `ledger` follows
    pm/ledger.jsonl and pm/kinds/*.md, `notes` the two notes stores; reading
    changes neither, and the probe writes nothing."""
    with running(TWO) as (repo, _dist, base):
        def head() -> dict[str, str]:
            status, _h, body = req(base, "/api/head")
            assert status == 200, body
            got: dict[str, str] = json.loads(body)
            assert set(got) == {"ledger", "notes"}, got
            return got

        before: dict[str, bytes] = pm_snapshot(repo)
        h0: dict[str, str] = head()
        assert req(base, "/api/ledger")[0] == 200 and head() == h0
        assert pm_snapshot(repo) == before  # no store file made by the probe
        append(repo, *in_weeks([TWO[1]], read(repo)))
        h1: dict[str, str] = head()
        assert h1["ledger"] != h0["ledger"] and h1["notes"] == h0["notes"]
        (repo / "pm" / "kinds").mkdir()
        (repo / "pm" / "kinds" / "x.md").write_text("# x\n")
        h2: dict[str, str] = head()
        assert h2["ledger"] != h1["ledger"] and h2["notes"] == h1["notes"]
        assert post_json(base, "/api/notes/add", {"text": "t", "links": []})[0] == 200
        h3: dict[str, str] = head()
        assert h3["notes"] != h2["notes"] and h3["ledger"] == h2["ledger"]
        old: str = TWO[1].replace("11-13", "11-06")  # a line of the week before
        append(repo, *in_weeks([old], read(repo)))
        h4: dict[str, str] = head()
        append(repo, *in_weeks([old.replace("running", "done")], read(repo)))
        assert head()["ledger"] != h4["ledger"]


# what a stage that opens needs (T-508), once D-1 is there
WHY: tuple[str, ...] = ("--why", "d", "--why-by", "agent", "--from", "D-1")


def rk_run(repo: Path, *argv: str) -> None:
    """rk.py <argv> --repo <repo>; any non-zero exit fails the test. An add or
    supersede gets `--desc d` unless it has one (DB-106), a decision what follows
    and why (D-636)."""
    if argv[:1] in (("add",), ("supersede",)) and "--desc" not in argv:
        argv = (*argv, "--desc", "d")
    if argv[:1] == ("supersede",) or argv[:2] == ("add", "decision"):
        argv = (*argv, "--then", "nothing:d", "--because", "d")
    r: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(RK_PY), *argv, "--repo", str(repo)],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, (argv, r.stdout, r.stderr)


CLAIMED: list[str] = [
    '{"ts":"2026-11-20T09:00:00+01:00","who":"lead","ev":"add","id":"S-1","f":'
    '{"type":"stage","title":"01-software-a","status":"open","owner":"lead",'
    '"stage":"","note":"","links":[],"refs":[]}}',
    '{"ts":"2026-11-20T09:01:00+01:00","who":"lead","ev":"add","id":"S-2","f":'
    '{"type":"stage","title":"02-software-b","status":"open","owner":"lead",'
    '"stage":"","note":"","links":[],"refs":[]}}',
    '{"ts":"2026-11-20T09:02:00+01:00","who":"lead","ev":"claim","id":"S-1","f":'
    '{"session":"aaaaaaaa-session-a"}}',
]


def ids_of(lines: list[str]) -> set[str]:
    """The entries that the ledger lines `lines` are about."""
    return {json.loads(x)["id"] for x in lines}


def served_ids(base: str, path: str = "/api/ledger") -> set[str]:
    """The entries in the 200 answer of `path`."""
    status, _h, body = req(base, path)
    assert status == 200, (path, status, body[:300])
    return {e["id"] for e in json.loads(body)["entries"]}


def test_broken_line_in_weekly_files_stops_nothing() -> None:
    """R10: the answer holds every other entry and the broken line's bytes stay."""
    with running(TWO + ["not json"]) as (repo, _dist, base):
        assert served_ids(base) == ids_of(TWO)
        assert served_ids(base, "/api/entries") == ids_of(TWO)
        for path in ("/api/trace?id=T-1", "/api/find?q=a", "/api/story",
                     "/api/thread?stage="):
            assert req(base, path)[0] == 200, path
        assert "not json" in read(repo)
        # an old commit is checked out while it runs: the ledger is one file again
        (repo / "pm/ledger").rename(repo.parent / "away")
        (repo / "pm/ledger.jsonl").write_text("\n".join(TWO) + "\n")
        before: dict[str, bytes] = pm_snapshot(repo)
        for path in ("/api/ledger", "/api/entries", "/api/story", "/api/notes"):
            status, _h, body = req(base, path)
            assert status != 200 and b"rk migrate" in body, (path, status, body)
        for path, obj in ROUTES.items():
            status, got = post_json(base, path, obj)
            assert status != 200 and "rk migrate" in got["error"], (path, status, got)
        assert pm_snapshot(repo) == before


def test_static_and_traversal() -> None:
    with running(TWO) as (_repo, dist, base):
        status, _h, body = req(base, "/")
        assert status == 200 and body == (dist / "index.html").read_bytes()
        status, headers, body = req(base, "/assets/app.js")
        assert status == 200 and body == b"console.log(1);"
        assert "javascript" in headers["content-type"], headers
        for path in (
            "/nope.js",
            "/../secret.txt",
            "/%2e%2e/secret.txt",
            "/assets/../../secret.txt",
            "/assets/%2e%2e/%2e%2e/secret.txt",
            "//etc/passwd",
            "/assets",
            "/%00",
        ):
            status, _h, body = req(base, path)
            assert status == 404 and b"secret" not in body, (path, status)


# ---- notes and inbox routes (DF-3: arch1-r2 R3, R4, R8-R10, HTTP-API, WRITE-GUARD)

ROUTES: dict[str, dict[str, object]] = {  # each route with a body it accepts
    "/api/notes/add": {"text": "t", "links": ["T-1"]},
    # blind7 F7: no links
    "/api/notes/edit": {"id": "N-1", "text": "t2", "was": "t"},
    "/api/notes/remove": {"id": "N-1"},
    "/api/inbox/add": {"type": "debt", "title": "t", "text": "x", "links": []},
    "/api/inbox/withdraw": {"id": "I-1"},  # D-211
}


def post_raw(
    base: str, path: str, body: bytes, headers: dict[str, str]
) -> tuple[int, dict[str, str], bytes]:
    """POST with exactly `headers` (no Host, Content-Length or encoding added)."""
    u = urlsplit(base)
    conn: http.client.HTTPConnection = http.client.HTTPConnection(
        u.hostname or "", u.port, timeout=5
    )
    try:
        conn.putrequest("POST", path, skip_host=True, skip_accept_encoding=True)
        for k, v in headers.items():
            conn.putheader(k, v)
        conn.endheaders()
        if body:
            conn.send(body)
        r: http.client.HTTPResponse = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    finally:
        conn.close()


def good(base: str, body: bytes) -> dict[str, str]:
    """Headers that pass WRITE-GUARD for `body`."""
    host: str = f"127.0.0.1:{urlsplit(base).port}"
    return {"Host": host, "Origin": f"http://{host}",
            "Content-Type": "application/json", "Content-Length": str(len(body))}


def post_json(base: str, path: str, obj: object) -> tuple[int, dict[str, Any]]:
    body: bytes = json.dumps(obj).encode()
    status, headers, raw = post_raw(base, path, body, good(base, body))
    assert not any(k.startswith("access-control-") for k in headers), headers
    return status, json.loads(raw) if raw.startswith(b"{") else {}


def pm_snapshot(repo: Path) -> dict[str, bytes]:
    """The files of pm/ and the weekly ledger files; not the index, which is derived
    and which git does not take."""
    pm: Path = repo / "pm"
    return {p.relative_to(pm).as_posix(): p.read_bytes()
            for p in sorted([*pm.iterdir(), *pm.glob("ledger/*/*.jsonl")])
            if p.is_file()}


def test_notes_post_routes_answer_get_body() -> None:
    """HTTP-API: 200 with the body of GET /api/notes after the write."""
    with running(TWO) as (repo, _dist, base):
        for path in ("/api/notes/add", "/api/inbox/add"):
            status, got = post_json(base, path, ROUTES[path])
            assert status == 200, (path, got)
            assert got == json.loads(req(base, "/api/notes")[2]), (path, got)
        status, got = post_json(base, "/api/notes/edit", ROUTES["/api/notes/edit"])
        assert status == 200 and got["notes"][0]["text"] == "t2", got
        note: dict[str, Any] = got["notes"][0]
        assert set(note) == {"id", "text", "links", "author", "created", "updated",
                             "history"}, note
        assert [h["ev"] for h in note["history"]] == ["add", "edit"], note
        it: dict[str, Any] = got["inbox"][0]
        assert (it["id"], it["type"], it["status"], it["entry"]) == (
            "I-1", "debt", "pending", ""), it
        status, got = post_json(base, "/api/notes/remove", ROUTES["/api/notes/remove"])
        assert status == 200 and got["notes"] == [], got
        assert len((repo / "pm" / "viewer-notes.jsonl").read_text().splitlines()) == 3


def test_write_guard() -> None:
    """R9: WRITE-GUARD (a)-(f) on each route, the status named there; a refusal
    opens no file under pm/ (listing and bytes unchanged)."""
    with running(TWO) as (repo, _dist, base):
        note_ops.add_note(
            repo, "user", "seed", []
        )  # N-1 for edit and remove
        port: int | None = urlsplit(base).port
        for path, obj in [*ROUTES.items(), ("/api/visit", {})]:
            body: bytes = json.dumps(obj).encode()
            ok_h: dict[str, str] = good(base, body)
            cases: list[tuple[int, dict[str, str | None], bytes]] = [
                (403, {"Host": f"evil.example:{port}"}, body),  # (a)
                (403, {"Host": None}, body),
                (403, {"Origin": None}, body),  # (b)
                (403, {"Origin": "null"}, body),
                (403, {"Origin": f"http://127.0.0.1:{port}1"}, body),
                (403, {"Origin": f"https://127.0.0.1:{port}"}, body),
                (403, {"Origin": f"http://localhost:{port}"}, body),
                (403, {"Origin": "http://evil.example"}, body),
                (403, {"Sec-Fetch-Site": "cross-site"}, body),  # (c)
                (403, {"Sec-Fetch-Site": "same-site"}, body),
                (403, {"Sec-Fetch-Site": "none"}, body),
                (415, {"Content-Type": "text/plain"}, body),  # (d)
                (415, {"Content-Type": None}, body),
                (415, {"Content-Type": "application/x-www-form-urlencoded"}, body),
                (411, {"Content-Length": None}, b""),  # (e)
                (411, {"Content-Length": "+5"}, b""),
                (411, {"Content-Length": "1e3"}, b""),
                (411, {"Content-Length": None, "Transfer-Encoding": "chunked"},
                 b"0\r\n\r\n"),
                (413, {"Content-Length": "66000"}, b"x" * 66000),
                (400, {"Content-Length": "3"}, b"\xff\xfe{"),  # (f)
                (400, {"Content-Length": "3"}, b"{x}"),
                (400, {"Content-Length": "2"}, b"[]"),
            ]
            for key in obj:  # a missing key, an extra key, a wrong type
                less: bytes = json.dumps(
                    {k: v for k, v in obj.items() if k != key}
                ).encode()
                cases.append((400, {"Content-Length": str(len(less))}, less))
                wrong: bytes = json.dumps({**obj, key: 5}).encode()
                cases.append((400, {"Content-Length": str(len(wrong))}, wrong))
            more: bytes = json.dumps({**obj, "extra": 1}).encode()
            cases.append((400, {"Content-Length": str(len(more))}, more))
            before: dict[str, bytes] = pm_snapshot(repo)
            for want, change, data in cases:
                h: dict[str, str] = {
                    k: v for k, v in {**ok_h, **change}.items() if v is not None
                }
                status, headers, raw = post_raw(base, path, data, h)
                assert status == want, (path, change, data[:20], status)
                if "Host" not in change:  # what the page can meet: one readable line
                    assert json.loads(raw)["error"], (path, change, raw)
                assert not any(k.startswith("access-control-") for k in headers)
                assert pm_snapshot(repo) == before, (path, change)
            for ctype in ("application/json; charset=utf-8", "Application/JSON"):
                h = {**ok_h, "Content-Type": ctype, "Sec-Fetch-Site": "same-origin",
                     "Host": f"localhost:{port}", "Origin": f"http://localhost:{port}"}
                status, _h, raw = post_raw(base, "/api/notes/add",
                                           b'{"text": "c", "links": []}',
                                           {**h, "Content-Length": "26"})
                assert status == 200, (ctype, raw)


def test_post_never_writes_the_ledger() -> None:
    """R10: with every file of the ledger at mode 0444 every POST route answers 200,
    the store gets its line and the ledger's bytes are unchanged."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("SKIP test_post_never_writes_the_ledger: root ignores mode 0444")
        return
    with running(TWO) as (repo, _dist, base):
        files: list[Path] = sorted((repo / "pm").rglob("*.jsonl"))
        assert len(files) > 1, files  # the weekly files, where the lines are
        before: list[bytes] = [f.read_bytes() for f in files]
        for f in files:
            f.chmod(0o444)
        try:
            for path, obj in ROUTES.items():
                status, got = post_json(base, path, obj)
                assert status == 200, (path, got)
        finally:
            for f in files:
                f.chmod(0o644)
        assert [f.read_bytes() for f in files] == before
        assert not (repo / "pm" / "STATUS.md").exists()
        assert len((repo / "pm" / "viewer-notes.jsonl").read_text().splitlines()) == 3
        assert len((repo / "pm" / "inbox.jsonl").read_text().splitlines()) == 2


# ---- /api/diff (CX3 = T-143, D-159) -------------------------------------------------

DIFF_KEYS: frozenset[str] = frozenset({"id", "source", "files", "missing", "note"})
DIFF_FILE_KEYS: frozenset[str] = frozenset({"commit", "header", "patch", "truncated"})
DIFF_CAP: int = 100_000  # bytes of patch per file block
# the test's own git calls: no inherited GIT_DIR & co. (a gate run from a git hook)
GIT_TEST_ENV: dict[str, str] = {
    k: v for k, v in os.environ.items() if not k.startswith("GIT_")
}


def no_git(name: str) -> bool:
    """True, with a printed reason, when git is not on PATH: the test is skipped."""
    if shutil.which("git") is None:
        print(f"SKIP {name}: git is not on PATH")
        return True
    return False


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    """git in `repo` for a test's setup (never the server's); stdout, stripped.
    `env` adds to GIT_TEST_ENV, e.g. a commit date."""
    r: subprocess.CompletedProcess[bytes] = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True,
        env={**GIT_TEST_ENV, **(env or {})},
        timeout=60,
    )
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout.decode("utf-8").strip()


def commit(
    repo: Path, files: dict[str, str], msg: str, when: str | None = None
) -> str:
    """Write `files` (name -> text, line ends as given), add them by name, commit;
    the short hash. `when`: author and committer date of this commit (ISO 8601)."""
    for name, text in files.items():
        (repo / name).write_bytes(text.encode("utf-8"))
    git(repo, "add", "--", *files)
    env: dict[str, str] | None = (
        {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when} if when else None
    )
    git(repo, "commit", "-q", "-m", msg, env=env)
    return git(repo, "rev-parse", "--short", "HEAD")


def git_repo(tmp: Path) -> tuple[Path, str, str]:
    """mk_repo's dir as a git repo on branch main (user, no signing, no hooks set
    locally): commit 1 adds a.txt, commit 2 adds a line to a.txt and adds b.txt.
    pm/ is never added. Returns the repo and the two short hashes."""
    repo: Path = mk_repo(tmp, [])
    git(repo, "init", "-q")
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "config", "user.name", "rk test")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "config", "core.hooksPath", str(tmp / "no-hooks"))
    h1: str = commit(repo, {"a.txt": "one\n"}, "first")
    h2: str = commit(repo, {"a.txt": "one\nadded line\n", "b.txt": "bee\n"}, "second")
    return repo, h1, h2


def entry_line(id_: str, **f: object) -> str:
    """A ledger line: add task `id_` with extra fields `f` (files, commits, branch)."""
    fields: dict[str, object] = {
        "type": "task", "title": "t", "status": "open", "owner": "x", "stage": "",
        "note": "", "links": [], "refs": [], **f,
    }
    return json.dumps(
        {"ts": "2026-11-23T12:00:00+01:00", "who": "lead", "ev": "add", "id": id_,
         "f": fields}
    )


def fchange(path: str, commit_: str) -> dict[str, object]:
    """One item of an entry's `files` (exactly ledger.model.FILE_KEYS)."""
    return {"path": path, "old": "", "status": "M", "add": 1, "del": 0,
            "commit": commit_}


@contextlib.contextmanager
def serving(repo: Path, lines: list[str]) -> Iterator[str]:
    """Write `lines` as repo's ledger and serve repo; the base URL."""
    put(repo, lines, PROJECT)
    server, base = serve(repo, mk_dist(repo.parent))
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()


def get_diff(base: str, path: str) -> tuple[int, dict[str, Any]]:
    """GET `path`: status and JSON object; JSON content type, no-store on a 200."""
    status, headers, body = req(base, path)
    ctype: str = headers.get("content-type", "")
    assert ctype.startswith("application/json"), (path, status, headers, body[:200])
    if status == 200:
        assert headers.get("cache-control") == "no-store", headers
    got: object = json.loads(body)
    assert isinstance(got, dict), got
    return status, got


def diff_ok(
    got: dict[str, Any], id_: str, source: str | None
) -> list[dict[str, Any]]:
    """A 200 body: exactly the spec's keys and types (source checked unless None);
    its file blocks, each patch starting with its header line."""
    assert set(got) == DIFF_KEYS, got
    assert got["id"] == id_, got
    assert got["source"] in ("commits", "branch", "none"), got
    if source is not None:
        assert got["source"] == source, got
    assert isinstance(got["note"], str), got
    assert isinstance(got["missing"], list), got
    assert all(isinstance(h, str) for h in got["missing"]), got
    files: list[dict[str, Any]] = got["files"]
    assert isinstance(files, list), got
    for f in files:
        assert set(f) == DIFF_FILE_KEYS, f
        assert all(isinstance(f[k], str) for k in ("commit", "header", "patch")), f
        assert isinstance(f["truncated"], bool), f
        assert f["patch"].split("\n", 1)[0] == f["header"], f
    return files


def block(files: list[dict[str, Any]], name: str) -> dict[str, Any]:
    """The one file block whose header names `name` (not renamed)."""
    hits: list[dict[str, Any]] = [
        f for f in files if f["header"] == f"diff --git a/{name} b/{name}"
    ]
    assert len(hits) == 1, (name, [f["header"] for f in files])
    return hits[0]


def test_api_diff_commits() -> None:
    """The entry's stored commit, limited to its files; no files: whole commit."""
    if no_git("test_api_diff_commits"):
        return
    with tmpdir() as tmp:
        repo, _h1, h2 = git_repo(tmp)
        led: list[str] = [
            entry_line("T-1", commits=[h2], files=[fchange("a.txt", h2)]),
            entry_line("T-2", commits=[h2]),
        ]
        with serving(repo, led) as base:
            status, got = get_diff(base, "/api/diff?id=T-1")
            assert status == 200, (status, got)
            files: list[dict[str, Any]] = diff_ok(got, "T-1", "commits")
            assert got["missing"] == [] and got["note"] == "", got
            # b.txt is in the commit but not in the entry's files
            assert [f["header"] for f in files] == ["diff --git a/a.txt b/a.txt"], got
            a: dict[str, Any] = files[0]
            assert a["commit"] == h2 and a["truncated"] is False, a
            plines: list[str] = a["patch"].splitlines()
            assert "+added line" in plines and "+one" not in plines, a  # commit 2 only
            status, got = get_diff(base, "/api/diff?id=T-2")
            assert status == 200, (status, got)
            files = diff_ok(got, "T-2", "commits")
            assert sorted(f["header"] for f in files) == [
                "diff --git a/a.txt b/a.txt", "diff --git a/b.txt b/b.txt"
            ], got
            assert all(f["commit"] == h2 for f in files), got
            assert "+bee" in block(files, "b.txt")["patch"].splitlines(), got


def test_api_diff_per_file_cap() -> None:
    """Each file block is capped at 100_000 bytes (head kept); the others whole."""
    if no_git("test_api_diff_per_file_cap"):
        return
    with tmpdir() as tmp:
        repo, _h1, _h2 = git_repo(tmp)
        big: str = "".join(f"line {i:05d} {'x' * 48}\n" for i in range(3000))  # 183 kB
        h3: str = commit(repo, {"big.txt": big, "small.txt": "small\n"}, "third")
        led: list[str] = [entry_line(
            "T-1", commits=[h3],
            files=[fchange("big.txt", h3), fchange("small.txt", h3)],
        )]
        with serving(repo, led) as base:
            status, got = get_diff(base, "/api/diff?id=T-1")
            with mock.patch.object(viewer_diff, "DIFF_TOTAL_BYTES", 1000):
                cut: dict[str, Any] = get_diff(base, "/api/diff?id=T-1")[1]
    assert len(cut["files"]) < 2 and "cut" in cut["note"], cut["note"]
    assert status == 200, (status, got)
    files: list[dict[str, Any]] = diff_ok(got, "T-1", "commits")
    assert len(files) == 2, [f["header"] for f in files]
    b: dict[str, Any] = block(files, "big.txt")
    assert b["truncated"] is True, {k: b[k] for k in ("header", "truncated")}
    assert len(b["patch"].encode("utf-8")) <= DIFF_CAP, len(b["patch"].encode("utf-8"))
    assert "+line 00000 " + "x" * 48 in b["patch"].splitlines(), b["patch"][:300]
    assert "+line 02999 " + "x" * 48 not in b["patch"].splitlines()
    s: dict[str, Any] = block(files, "small.txt")
    assert s["truncated"] is False and "+small" in s["patch"].splitlines(), s


def test_api_diff_ledger_values_are_no_git_options() -> None:
    """Hostile values stored in the ledger (a hand-written line passes the ledger's
    checks): a commit, a branch and a file path that look like git options. 200,
    nothing is run as an option, so nothing is written (crit1 F1)."""
    if no_git("test_api_diff_ledger_values_are_no_git_options"):
        return
    with tmpdir() as tmp:
        repo, _h1, h2 = git_repo(tmp)
        out_x: Path = tmp / "x"
        out_y: Path = tmp / "y"
        evil_commit: str = f"--output={out_x}"
        led: list[str] = [
            entry_line("T-1", commits=[evil_commit]),
            entry_line("T-2", branch="-x"),
            entry_line(
                "T-3", commits=[h2], files=[fchange(f"--output={out_y}", h2)]
            ),
            entry_line("T-4", commits=[h2], files=[fchange("*", h2)]),  # no glob
            entry_line("T-5", commits=[h2]), entry_line("T-6", branch="t/T-6"),
        ]
        # DB-108: programs that the repo's own git config names never run
        ran: Path = tmp / "ext-ran"
        conv: Path = tmp / "textconv-ran"
        git(repo, "branch", "t/T-6", "HEAD")
        git(repo, "reset", "-q", "--hard", "HEAD~1")
        git(repo, "config", "diff.external", f"f() {{ touch '{ran}'; }}; f")
        git(repo, "config", "diff.tc.textconv",
            f"f() {{ touch '{conv}'; cat \"$1\"; }}; f")
        (repo / ".git" / "info").mkdir(exist_ok=True)
        (repo / ".git" / "info" / "attributes").write_text("*.txt diff=tc\n")
        with serving(repo, led) as base:
            status1, got1 = get_diff(base, "/api/diff?id=T-1")
            status2, got2 = get_diff(base, "/api/diff?id=T-2")
            status3, got3 = get_diff(base, "/api/diff?id=T-3")
            status4, got4 = get_diff(base, "/api/diff?id=T-4")
            get_diff(base, "/api/diff?id=T-5")
            get_diff(base, "/api/diff?id=T-6")
        written: list[str] = [p.name for p in (out_x, out_y, ran, conv) if p.exists()]
    assert (status1, status2, status3, status4) == (200,) * 4, (got1, got2, got3, got4)
    assert diff_ok(got1, "T-1", "commits") == [], got1
    assert got1["missing"] == [evil_commit], got1  # not a hash: never given to git
    assert diff_ok(got2, "T-2", "none") == [], got2
    assert got2["note"] == "branch -x not found", got2
    assert diff_ok(got3, "T-3", "commits") == [], got3  # a literal path, no match
    assert got3["missing"] == [], got3  # DB-108 R2
    # Not pinned on purpose (DB-108 R1, defence in depth): the `--` before the paths
    # and the GITNAME_RE re-check of the branch. A :(literal) path never starts with
    # `-`, and the branch reaches git only as refs/heads/<branch>.
    # "*" is a literal name, not a glob: commit h2 touches a.txt and b.txt, no match
    assert diff_ok(got4, "T-4", "commits") == [] and got4["missing"] == [], got4
    assert written == [], written


# ---- DB-108 (F3-F8, cap edge, F2 leftovers) -------------------------------------


# ---- T-555: a rebased change is shown once ---------------------------------------

ROWS: str = "".join(f"row {i}\n" for i in range(30))


def shown(repo: Path, *hashes: str, **more: object) -> tuple[list[str], str]:
    """`<hash> <path>` of each block /api/diff gives for an entry with `hashes`, and
    its note."""
    put(repo, [entry_line("T-1", commits=list(hashes), **more)], PROJECT)
    code, got = viewer_diff.payload(repo, "id=T-1")
    assert code == 200, (code, got)
    return [
        f"{f['commit']} {f['header'].rpartition(' b/')[2]}"
        for f in diff_ok(got, "T-1", "commits")
    ], got["note"]


def rebased(repo: Path, onto: str, when: str | None = None) -> str:
    """Rebase the branch that is out onto `onto`; the short hash of its tip.
    `when`: committer date of the rewritten commits (the author date is kept)."""
    env: dict[str, str] | None = {"GIT_COMMITTER_DATE": when} if when else None
    git(repo, "rebase", "-q", onto, env=env)
    return git(repo, "rev-parse", "--short", "HEAD")


def test_api_diff_rebased_change_once() -> None:
    """The old and the new hash of a rebased commit: each file's change once, at the
    later one, though its lines moved; a file whose change differs at both. A second
    rebase: the last one has it, and the note names that one for both. The committer
    dates are pinned: the note goes by them, not by the list (DB-412)."""
    if no_git("test_api_diff_rebased_change_once"):
        return
    with tmpdir() as tmp:
        repo, _h1, _h2 = git_repo(tmp)
        commit(repo, {"a.txt": ROWS, "c.txt": "c\n"}, "rows")
        git(repo, "checkout", "-q", "-b", "t/T-1")
        old: str = commit(
            repo, {"a.txt": ROWS + "mine\n", "n.txt": "new\n"}, "the work",
            when="2026-01-01T10:00:00+00:00",
        )
        git(repo, "checkout", "-q", "main")
        commit(repo, {"a.txt": "top\ntop 2\n" + ROWS}, "main goes on")
        git(repo, "checkout", "-q", "t/T-1")
        new: str = rebased(repo, "main", when="2026-01-01T11:00:00+00:00")
        assert old != new
        rows: list[dict[str, object]] = [
            fchange(p, h) for h in (old, new) for p in ("a.txt", "n.txt")
        ]
        once: tuple[list[str], str] = (
            [f"{new} a.txt", f"{new} n.txt"],
            f"{old} left out where {new} holds the same change (rebased)",
        )
        assert shown(repo, old, new) == once
        assert shown(repo, old, new, files=rows) == once
        assert shown(repo, new) == (once[0], "")
        assert shown(repo, old, "deadbee")[0] == [f"{old} a.txt", f"{old} n.txt"]
        git(repo, "checkout", "-q", "main")
        commit(repo, {"c.txt": "c\nmore\n"}, "main goes on again")
        git(repo, "checkout", "-q", "t/T-1")
        last: str = rebased(repo, "main", when="2026-01-01T12:00:00+00:00")
        assert shown(repo, old, new, last) == (
            [f"{last} a.txt", f"{last} n.txt"],
            f"{old}, {new} left out where {last} holds the same change (rebased)",
        )
        (repo / "n.txt").write_text("new\nand fixed\n")
        git(repo, "commit", "-q", "-a", "--amend", "-m", "the work",
            env={"GIT_COMMITTER_DATE": "2026-01-01T13:00:00+00:00"})
        fixed: str = git(repo, "rev-parse", "--short", "HEAD")
        assert shown(repo, last, fixed) == (
            [f"{last} n.txt", f"{fixed} a.txt", f"{fixed} n.txt"],
            f"{last} left out where {fixed} holds the same change (rebased)",
        )


def rebased_pair(tmp: Path, d_old: str, d_new: str) -> tuple[Path, str, str]:
    """A repo whose branch t/T-1 held the work as `old` (committer date d_old) and
    rebased onto main as `new` (d_new); the repo and the two short hashes."""
    repo, _h1, _h2 = git_repo(tmp)
    commit(repo, {"a.txt": ROWS, "c.txt": "c\n"}, "rows")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    old: str = commit(
        repo, {"a.txt": ROWS + "mine\n", "n.txt": "new\n"}, "the work", when=d_old
    )
    git(repo, "checkout", "-q", "main")
    commit(repo, {"a.txt": "top\ntop 2\n" + ROWS}, "main goes on")
    git(repo, "checkout", "-q", "t/T-1")
    new: str = rebased(repo, "main", when=d_new)
    assert old != new
    return repo, old, new


def test_api_diff_note_goes_by_dates() -> None:
    """DB-412: the note names the older commit by its own date, not by the order of
    the entry's list: listed newest first, the older one is still left out."""
    if no_git("test_api_diff_note_goes_by_dates"):
        return
    with tmpdir() as tmp:
        repo, old, new = rebased_pair(
            tmp, "2026-01-01T10:00:00+00:00", "2026-01-01T11:00:00+00:00"
        )
        assert shown(repo, new, old) == (
            [f"{new} a.txt", f"{new} n.txt"],
            f"{old} left out where {new} holds the same change (rebased)",
        )


def test_api_diff_note_equal_dates() -> None:
    """DB-412: same change, same committer date (two computers in one second): the
    change is shown once, at the later one of the list, and the note names no order
    between the two."""
    if no_git("test_api_diff_note_equal_dates"):
        return
    with tmpdir() as tmp:
        repo, old, new = rebased_pair(
            tmp, "2026-01-01T10:00:00+00:00", "2026-01-01T10:00:00+00:00"
        )
        note: str = (
            f"{old} left out, {new} holds the same change (rebased); "
            f"same second, no order between them"
        )
        assert shown(repo, old, new) == ([f"{new} a.txt", f"{new} n.txt"], note)
        back: str = (
            f"{new} left out, {old} holds the same change (rebased); "
            f"same second, no order between them"
        )
        assert shown(repo, new, old) == ([f"{old} a.txt", f"{old} n.txt"], back)


def test_api_diff_note_of_a_branch_rebased_in_one_second() -> None:
    """git writes all commits of a branch anew within one second: each is later than its
    own old one, so the note keeps the order."""
    if no_git("test_api_diff_note_of_a_branch_rebased_in_one_second"):
        return
    with tmpdir() as tmp:
        repo, _h1, _h2 = git_repo(tmp)
        git(repo, "checkout", "-q", "-b", "t/T-1")
        old: list[str] = [
            commit(repo, {f"{n}.txt": n}, n, when=f"2026-01-01T10:0{i}:00+00:00")
            for i, n in enumerate(("x", "y"))
        ]
        git(repo, "checkout", "-q", "main")
        commit(repo, {"c.txt": "c\n"}, "main goes on")
        git(repo, "checkout", "-q", "t/T-1")
        last: str = rebased(repo, "main", when="2026-01-01T11:00:00+00:00")
        new: list[str] = [git(repo, "rev-parse", "--short", "HEAD~1"), last]
        assert shown(repo, *old, *new) == (
            [f"{new[0]} x.txt", f"{new[1]} y.txt"],
            f"{', '.join(old)} left out where {', '.join(new)} hold the same change "
            "(rebased)",
        )


def test_api_diff_landed_commit_counts_as_the_later_one() -> None:
    """Another computer's clock may give the commit that landed the earlier date: the
    change is still shown once, there, whatever the order of the list."""
    if no_git("test_api_diff_landed_commit_counts_as_the_later_one"):
        return
    with tmpdir() as tmp:
        repo, _h1, _h2 = git_repo(tmp)
        git(repo, "checkout", "-q", "-b", "t/T-1")
        old: str = commit(
            repo, {"n.txt": "new\n"}, "the work", when="2026-01-01T10:00:00+00:00"
        )
        git(repo, "checkout", "-q", "main")
        commit(repo, {"c.txt": "c\n"}, "main goes on")
        for when in ("2026-01-01T09:00:00+00:00", "2026-01-01T10:00:00+00:00"):
            git(repo, "cherry-pick", old, env={"GIT_COMMITTER_DATE": when})
            landed: str = git(repo, "rev-parse", "--short", "HEAD")
            want: tuple[list[str], str] = (
                [f"{landed} n.txt"],
                f"{old} left out where {landed} holds the same change (rebased)",
            )
            assert shown(repo, old, landed) == want, when
            assert shown(repo, landed, old) == want, when
            git(repo, "reset", "-q", "--hard", "HEAD~1")


def same_viewer_msg(port: int) -> str:
    return (
        "error: a ledger viewer for this repo already runs at "
        f"http://127.0.0.1:{port}/; pick another --port for a second one\n"
    )


class QuickServer(ui.ThreadingHTTPServer):
    """Binds like the real one but serve_forever returns at once, so main()
    prints its first line, closes the socket and returns 0."""

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        return


def home(name: str) -> ModuleType:
    """The viewer's file that defines `name`; running.py for __file__ (each has it)."""
    parts: tuple[ModuleType, ...] = (viewer_running, viewer_answers, viewer_diff)
    return next((m for m in parts if name in vars(m)), ui)


@contextlib.contextmanager
def patched(**values: object) -> Iterator[None]:
    """Set values of the viewer's modules for the block (start port, tries,
    deadline...)."""
    old: dict[str, Any] = {k: getattr(home(k), k) for k in values}
    for k, v in values.items():
        setattr(home(k), k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(home(k), k, v)


@contextlib.contextmanager
def port_run(
    n: int, listening: bool = True
) -> Iterator[tuple[list[socket.socket], list[int]]]:
    """n sockets on consecutive free 127.0.0.1 ports (listening, or only bound),
    and the ports. A caller closes the socket of every port it wants free. The
    run starts below the OS ephemeral ranges (macOS 49152+, Linux 32768+), so the
    client sockets of a connect check cannot sit on a port the test means to bind."""
    socks: list[socket.socket] = []
    try:
        for _ in range(200):
            base: int = random.randrange(10000, 30000)
            try:
                for i in range(n):
                    s: socket.socket = socket.socket()
                    socks.append(s)
                    s.bind(("127.0.0.1", base + i))
            except (OSError, OverflowError):  # a port of the run is in use
                for s in socks:
                    s.close()
                socks.clear()
                continue
            break
        else:
            raise AssertionError("no run of free ports found")
        for s in socks:
            if listening:
                s.listen()
        yield socks, [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()


def serve_on(port: int, repo: Path, dist: Path) -> ThreadingHTTPServer:
    """A viewer of `repo` on a chosen port (daemon thread); caller shuts it down."""
    server: ThreadingHTTPServer = ThreadingHTTPServer(
        ("127.0.0.1", port), ui.make_handler(repo, dist)
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def quick_server() -> type[ThreadingHTTPServer]:
    """QuickServer, or the QuickServer subclass a test has patched in."""
    cur: type[ThreadingHTTPServer] = ui.ThreadingHTTPServer
    return cur if issubclass(cur, QuickServer) else QuickServer


def call_main_io(argv: list[str], stdin: str = "") -> tuple[int, str, str]:
    """ui.main(argv) with stdout and stderr captured, and `stdin` as its standard
    input: rc, stdout, stderr. Under QuickServer, like call_main."""
    out: io.StringIO = io.StringIO()
    err: io.StringIO = io.StringIO()
    old_stdin: Any = sys.stdin
    sys.stdin = io.StringIO(stdin)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with patched(ThreadingHTTPServer=quick_server()):
                rc: int = ui.main(argv)
    finally:
        sys.stdin = old_stdin
    return rc, out.getvalue(), err.getvalue()


def test_default_port_walks_past_viewer_of_other_repo() -> None:
    with tmpdir() as tmp, tmpdir() as tmp2, port_run(3) as (socks, ports):
        other: Path = mk_repo(tmp2, TWO)
        dist: Path = mk_dist(tmp)
        ui.DIST = dist
        for s in socks:
            s.close()
        viewer: ThreadingHTTPServer = serve_on(ports[0], mk_repo(tmp, TWO), dist)
        try:
            with patched(
                DEFAULT_PORT=ports[0], PORT_TRIES=2, ThreadingHTTPServer=QuickServer
            ):
                rc, out, err = call_main_io(["--repo", str(other), "--no-open"])
        finally:
            viewer.shutdown()
            viewer.server_close()
        # outside the ports a plain start walks: only its state file tells of it
        above: ThreadingHTTPServer = serve_on(ports[2], other, dist)
        state: Path | None = viewer_running.write_state(ports[2], other)
        assert state is not None
        try:
            with patched(DEFAULT_PORT=ports[0], PORT_TRIES=2, PROBE_SECONDS=20):
                again = call_main_io(["--repo", str(other), "--no-open"])
        finally:
            state.unlink()
            above.shutdown()
            above.server_close()
    assert again == (1, "", same_viewer_msg(ports[2])), again
    assert rc == 0 and err == "", (rc, err)
    assert out == f"rk ui: {other} at http://127.0.0.1:{ports[1]}/\n", out


def put_state(state: Path, port: int, pid: int, repo: str) -> Path:
    """A viewer state file as viewer/running.py writes it (or a faked one)."""
    state.mkdir(parents=True, exist_ok=True)
    # viewer/running.py only trusts a private dir, whatever the umask
    state.chmod(0o700)
    f: Path = state / f"{port}.json"
    f.write_text(json.dumps({"pid": pid, "port": port, "repo": repo}))
    return f


ENDED: list[subprocess.Popen[bytes]] = []  # their pids, while these objects live, are
# given to no other process on Windows, which else does so at once


def dead_pid() -> int:
    """pid of a process this test started and has already reaped."""
    ENDED.append(subprocess.Popen([sys.executable, "-c", "pass"]))
    ENDED[-1].wait()
    return ENDED[-1].pid


def test_state_file_removed_on_sigterm() -> None:
    if WINDOWS:
        print("SKIP on Windows: a program is ended at once there, no signal reaches it")
        return
    state_file_removed_on_signal(signal.SIGTERM)


def state_file_removed_on_signal(sig: int) -> None:
    """A real viewer process (started here, stopped here) with HOME in a temp
    dir: the state file lands in ~/.cache/research-kit/ui and `sig` removes it."""
    assert (REAL_DIST / "index.html").is_file(), "ui/dist is not built"
    with tmpdir() as tmp, port_run(1) as (socks, ports):
        repo: Path = mk_repo(tmp, TWO)
        home: Path = tmp / "home"
        home.mkdir()
        socks[0].close()
        f: Path = home / ".cache" / "research-kit" / "ui" / f"{ports[0]}.json"
        cmd: list[str] = [sys.executable, "-I", str(RK_PY), "ui", "--repo", str(repo)]
        proc: subprocess.Popen[bytes] = subprocess.Popen(
            cmd + ["--port", str(ports[0]), "--no-open"],
            env=dict(os.environ, HOME=str(home)),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            # only so that a viewer that hangs does not hang the suite
            deadline: float = time.monotonic() + 120
            while not f.is_file():
                if proc.poll() is not None:
                    raise AssertionError(proc.stderr.read() if proc.stderr else b"")
                assert time.monotonic() < deadline, "no state file after 120 s"
                time.sleep(0.05)
            got: dict[str, Any] = json.loads(f.read_text())
            assert got == {"pid": proc.pid, "port": ports[0], "repo": str(repo)}, got
            proc.send_signal(sig)  # SIGTERM: how a stopped task ends; SIGHUP: tty gone
            assert proc.wait(timeout=120) == 0
            assert not f.exists(), f"state file left behind after signal {sig}"
            rk: Path = f.parent / "rk_path"  # stays: the next start rewrites it
            assert rk.read_text() == f"{RK_PY.resolve()}\n"
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc.stderr:
                proc.stderr.close()


def test_status_lists_live_viewers_only() -> None:
    with tmpdir() as tmp, tmpdir() as tmp2, port_run(4) as (socks, ports):
        repo: Path = mk_repo(tmp, TWO)
        other: Path = mk_repo(tmp2, TWO)
        dist: Path = mk_dist(tmp)
        state: Path = tmp / "state"
        for s in socks:
            s.close()
        # every holder answers at once, so the long limit below costs no time
        stranger, asked = squatter(200, b"{}", port=ports[2])
        viewers: list[ThreadingHTTPServer] = [
            serve_on(ports[0], repo, dist),  # live: the one that must be listed
            stranger,
            serve_on(ports[3], other, dist),  # live pid, but a viewer of another repo
        ]
        put_state(state, ports[0], os.getpid(), str(repo))
        put_state(state, ports[1], dead_pid(), str(repo))  # dead pid: pruned
        put_state(state, ports[2], os.getpid(), str(repo))  # port holds a non-viewer
        put_state(state, ports[3], os.getpid(), str(repo))
        (state / "7.json").write_text("not json")
        (state / "8.json").write_text(json.dumps({"pid": "1", "port": 8, "repo": "/r"}))
        (state / "9.json").write_text(json.dumps({"pid": 1, "port": 8, "repo": "/r"}))
        try:
            with patched(STATE_DIR=state, PROBE_SECONDS=20):
                rc, out, err = call_main_io(["--status"])
        finally:
            for v in viewers:
                v.shutdown()
                v.server_close()
        assert rc == 0 and err == "" and asked, (rc, err, asked)
        assert out == f"{ports[0]}  {repo}\n", out
        assert not (state / f"{ports[1]}.json").exists()
        for p in (ports[2], ports[3], 7, 8, 9):  # skipped, not removed
            assert (state / f"{p}.json").exists(), p


def test_statusline() -> None:
    def seg(port: int) -> str:
        """The exact bytes: OSC 8 link to our port, U+1F50D, rk:<port>, link end."""
        return (
            f"\x1b]8;;http://127.0.0.1:{port}/\x1b\\\U0001f50drk:{port}\x1b]8;;\x1b\\"
        )

    with tmpdir() as tmp, tmpdir() as tmp2, tmpdir() as bare:
        repo: Path = mk_repo(tmp, TWO)
        other: Path = mk_repo(tmp2, TWO)
        state: Path = tmp / "state"
        put_state(state, 51001, os.getpid(), str(repo))
        put_state(state, 51000, os.getpid(), str(repo))  # lowest wins
        put_state(state, 51002, dead_pid(), str(other))  # dead pid: not shown
        put_state(state, 51003, os.getpid(), str(other))

        def line(argv: list[str], stdin: str = "") -> str:
            with patched(STATE_DIR=state):
                rc, out, err = call_main_io(["--statusline"] + argv, stdin)
            assert rc == 0 and err == "", (rc, err)
            return out

        # nothing listens on these ports: no probe, the pid alone decides
        assert line(["--repo", str(repo)]) == seg(51000)
        # the bytes, spelled out once: ESC ] 8 ; ; URL ESC \ text ESC ] 8 ; ; ESC \
        assert seg(51000) == (
            "\x1b]8;;http://127.0.0.1:51000/\x1b\\"
            "\U0001f50d"
            "rk:51000"
            "\x1b]8;;\x1b\\"
        )
        assert line(["--repo", str(other)]) == seg(51003)
        # the directory from the JSON a status line command gets on stdin
        ws: str = json.dumps({"workspace": {"current_dir": str(repo)}, "cwd": "/"})
        assert line([], ws) == seg(51000)
        assert line([], json.dumps({"cwd": str(repo / "pm")})) == seg(51000)
        r, w = os.pipe()
        os.write(w, ws.encode())  # w stays open, as a caller may leave it
        buf: io.StringIO = io.StringIO()
        join: Callable[[threading.Thread, float | None], None] = threading.Thread.join

        def patient(t: threading.Thread, timeout: float | None = None) -> None:
            join(t, 60)

        with os.fdopen(r) as pipe_in:
            try:
                with patched(STATE_DIR=state), mock.patch.object(sys, "stdin", pipe_in):
                    with mock.patch.object(threading.Thread, "join", patient):
                        with contextlib.redirect_stdout(buf):
                            run_bounded(lambda: ui.main(["--statusline"]))
            finally:
                os.close(w)
        assert buf.getvalue() == seg(51000), buf.getvalue()
        # nothing: no repo, a repo without a viewer, junk input, a broken state
        assert line([], json.dumps({"cwd": str(bare)})) == ""
        assert line(["--repo", str(bare)]) == ""
        assert line([], "not json") == ""
        assert line([], json.dumps({"cwd": 5})) == ""
        (state / "51000.json").write_text("not json")
        (state / "51001.json").write_text(json.dumps({"pid": 1, "port": 51001}))
        assert line(["--repo", str(repo)]) == ""


def test_state_dir_must_be_ours_and_private() -> None:
    if WINDOWS:
        print("SKIP on Windows: a folder has no mode and no uid there")
        return
    with tmpdir() as tmp, port_run(1) as (socks, ports):
        repo: Path = mk_repo(tmp, TWO)
        ui.DIST = mk_dist(tmp)
        state: Path = tmp / "state"
        old: Path = put_state(state, 51300, os.getpid(), str(repo))
        state.chmod(0o770)  # group writable: not used for reading or writing
        with patched(STATE_DIR=state):
            assert call_main_io(["--status"]) == (0, "no viewer runs\n", "")
            argv: list[str] = ["--statusline", "--repo", str(repo)]
            assert call_main_io(argv) == (0, "", "")
            socks[0].close()
            buf: io.StringIO = io.StringIO()  # one stream: the order is the point
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                with patched(DEFAULT_PORT=ports[0], PORT_TRIES=1):
                    with patched(ThreadingHTTPServer=QuickServer):
                        rc: int = ui.main(["--repo", str(repo), "--no-open"])
        assert rc == 0, rc
        assert buf.getvalue() == (
            f"rk ui: {repo} at http://127.0.0.1:{ports[0]}/\n"  # first line first
            f"warning: cannot write a state file in {state}; --status and "
            "--statusline will not list this viewer\n"
        ), buf.getvalue()
        assert list(state.iterdir()) == [old]  # nothing written there
        assert not (state / "rk_path").exists()
        # the owner check, with another uid
        state.chmod(0o700)

        def other_uid() -> int:
            return real_uid() + 1

        real_uid: Callable[[], int] = os.getuid
        with patched(STATE_DIR=state):
            assert viewer_running._state_dir_ok()
            # a link at the name of the file beside it is not followed; an error
            # leaves nothing; Windows gets the tries that a file in use needs
            secret: Path = tmp / "secret"
            secret.write_text("mine")
            (state / f".x.{os.getpid()}.tmp").symlink_to(secret)
            made: Path | None = viewer_running.write_in_state_dir("x", "new")
            assert made and made.read_text() == "new" and not made.is_symlink()
            assert (secret.read_text(), made.stat().st_mode & 0o777) == ("mine", 0o600)
            for tries, windows in ((1, False), (2, True)):
                busy: list[object] = [PermissionError(13, "in use")] * tries
                with mock.patch.object(
                    os, "replace", side_effect=[*busy, None]
                ), mock.patch.object(ledger_const, "WINDOWS", windows):
                    made = viewer_running.write_in_state_dir("y", "new")
                assert (made is not None) is windows, windows
                if not windows:
                    assert {f.name for f in state.iterdir()} == {old.name, "x"}
            setattr(os, "getuid", other_uid)
            try:
                assert not viewer_running._state_dir_ok()
            finally:
                setattr(os, "getuid", real_uid)
            tmp.chmod(0o770)  # who writes the parent can swap the folder
            try:
                assert not viewer_running._state_dir_ok()
            finally:
                tmp.chmod(0o700)


def run_bounded(fn: Callable[[], T], seconds: float = 60) -> T:
    """fn() in a daemon thread; fails (instead of hanging) if it never ends. The limit
    is no measure of speed: a call that is at fault here waits for ever."""
    box: list[T] = []

    def target() -> None:
        box.append(fn())

    t: threading.Thread = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(seconds)
    assert not t.is_alive(), f"blocked for more than {seconds} s"
    return box[0]


def squatter(
    code: int, body: bytes, location: str | None = None, port: int = 0
) -> tuple[ThreadingHTTPServer, list[tuple[str, str, str | None]]]:
    """HTTP server on `port` (0: a free one) that answers everything with a canned reply and
    records (method, path, Host) of each request for /api/ledger, the address rk asks: other
    programs on the computer look at open ports too, with a `GET /` (DB-379)."""
    seen: list[tuple[str, str, str | None]] = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            if self.path == "/api/ledger":
                seen.append((self.command, self.path, self.headers.get("Host")))
            self.send_response(code)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Quiet(ThreadingHTTPServer):
        def handle_error(self, request: object, client_address: object) -> None:
            """One that hangs up: no word on stderr, which the tests compare."""

    server: ThreadingHTTPServer = Quiet(("127.0.0.1", port), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


class FakeConn:
    """Client socket stand-in: serves one canned request, every write fails."""

    def __init__(self, request: bytes, exc: OSError) -> None:
        self.request: bytes = request
        self.exc: OSError = exc
        self.writes: int = 0

    def makefile(self, mode: str, bufsize: int = -1) -> io.BytesIO:
        return io.BytesIO(self.request)

    def getsockname(self) -> tuple[str, int]:
        return ("127.0.0.1", FAKE_PORT)

    def sendall(self, data: bytes) -> None:
        self.writes += 1
        raise self.exc

    def close(self) -> None:
        pass


FAKE_PORT: int = 4321


def fake_request(method: str, path: str, host: str | None = None) -> bytes:
    h: str = host or f"127.0.0.1:{FAKE_PORT}"
    return f"{method} {path} HTTP/1.0\r\nHost: {h}\r\n\r\n".encode()


FAKE_REQUESTS: dict[str, bytes] = {  # answer: request
    "403": fake_request("GET", "/api/ledger", "evil.example"),
    "404": fake_request("GET", "/nope"),
    "405": fake_request("POST", "/api/ledger"),
    "200 json": fake_request("GET", "/api/ledger"),
    "200 file": fake_request("GET", "/"),
}


def drive(repo: Path, dist: Path, request: bytes, exc: OSError) -> FakeConn:
    """Run one request through the viewer's handler; its write raises `exc`."""
    conn: FakeConn = FakeConn(request, exc)
    handler: Any = ui.make_handler(repo, dist)  # Any: FakeConn is no socket
    handler(conn, ("127.0.0.1", 1), None)
    return conn


def dist_stamp(ui_dir: Path) -> str:
    """sha256 hex over the bundle inputs in sorted POSIX-path order, each as
    <path> NUL <bytes, CRLF read as LF> NUL: src/** and public/** (if present),
    index.html, package.json, package-lock.json, vite.config.ts,
    ui/tsconfig*.json. Paths with a segment starting with "." are skipped, and so
    is every symlink (never followed). Same as ui/stamp.mjs."""
    rels: list[str] = []
    for sub in ("src", "public"):
        for top, _dirs, names in os.walk(ui_dir / sub):  # does not enter a dir link
            for name in names:
                p: Path = Path(top) / name
                rel: str = p.relative_to(ui_dir).as_posix()
                dot: bool = any(seg.startswith(".") for seg in rel.split("/"))
                if p.is_file() and not p.is_symlink() and not dot:
                    rels.append(rel)
    rels += ["index.html", "package.json", "package-lock.json", "vite.config.ts"]
    rels += [
        p.name
        for p in ui_dir.glob("tsconfig*.json")
        if p.is_file() and not p.is_symlink()
    ]
    h = hashlib.sha256()
    for rel in sorted(rels):
        data: bytes = (ui_dir / rel).read_bytes().replace(b"\r\n", b"\n")
        h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def test_dist_fresh() -> None:
    ui_dir: Path = REAL_DIST.parent
    stamp: Path = REAL_DIST / "src.sha256"
    stale: str = f"ui/dist is stale: run npm run build in {ui_dir}"
    assert stamp.is_file(), f"{stale} (no src.sha256)"
    assert stamp.read_text().strip() == dist_stamp(ui_dir), stale


STORY: list[str] = CLAIMED + [
    '{"ts":"2026-11-20T09:05:00+01:00","who":"lead","ev":"add","id":"T-1","f":'
    '{"type":"task","title":"x <b>bold</b>","status":"running","owner":"arch",'
    '"stage":"S-1","note":"","links":[],"refs":[]}}',
]


@contextlib.contextmanager
def story_running(
    lines: list[str], project: str = PROJECT
) -> Iterator[tuple[Path, str]]:
    """A served temp repo whose index lives in a temp dir (RK_INDEX_DIR): the
    story routes build the derived index, which never goes under pm/ or ~/."""
    old: str | None = os.environ.get("RK_INDEX_DIR")
    with tmpdir() as idx:
        os.environ["RK_INDEX_DIR"] = str(idx)
        try:
            with running(lines, project) as (repo, _dist, base):
                yield repo, base
        finally:
            if old is None:
                os.environ.pop("RK_INDEX_DIR", None)
            else:
                os.environ["RK_INDEX_DIR"] = old


def get_json(base: str, path: str) -> tuple[int, dict[str, Any]]:
    status, _h, body = req(base, path)
    return status, json.loads(body)


def test_api_story_200() -> None:
    """T-221: GET /api/story is the story of the ledger as JSON (data.build)."""
    with story_running(STORY) as (repo, base):
        put_visit(repo, json.dumps({"before": VISIT_AT, "last": VISIT_AT}))
        status, headers, body = req(base, "/api/story")
        assert status == 200, (status, body)
        assert headers["content-type"].startswith("application/json"), headers
        assert headers["cache-control"] == "no-store", headers
        got: dict[str, Any] = json.loads(body)
        story: ModuleType = importlib.import_module(
            "research_kit.scripts.ledger.trace.story"
        )
        rkindex: ModuleType = importlib.import_module(
            "research_kit.scripts.ledger.persistence.reading"
        )
        con: Any = reading_mod.open_index(repo)
        try:
            want: dict[str, Any] = json.loads(json.dumps(
                story.build(con, repo=repo, visit=VISIT_AT)))
        finally:
            con.close()
    assert got == want, (got, want)
    assert set(got) >= {"project", "stages", "unstaged"}, set(got)
    assert [s["id"] for s in got["stages"]] == ["S-1", "S-2"], got["stages"]
    s1: dict[str, Any] = got["stages"][0]
    assert (s1["open"], s1["entries"]) == (True, 1), s1
    assert got["strip"]["work"]["items"][0]["title"] == "x <b>bold</b>"


VISIT_AT: str = "2026-12-21T18:40:00+01:00"


# ---- POST /api/visit (T-522): when the user last opened the overview ----------------


def ago(minutes: float) -> str:
    then: datetime.datetime = (
        datetime.datetime.now().astimezone() - datetime.timedelta(minutes=minutes)
    )
    return then.isoformat(timespec="seconds")


def visit_file(repo: Path) -> Path:
    story: Any = importlib.import_module("research_kit.scripts.ledger.trace.visits")
    return viewer_running.STATE_DIR / story.file_name(repo)


def put_visit(repo: Path, text: str) -> None:
    assert viewer_running.write_in_state_dir(visit_file(repo).name, text) is not None


def shift_visits(repo: Path, hours: float) -> dict[str, Any]:
    """The visit file as it stood that many `hours` ago, all its times moved back
    (negative: a clock that ran ahead then); what stands in it now."""
    d: dict[str, Any] = json.loads(visit_file(repo).read_text())

    def moved(ts: str) -> str:
        then: datetime.datetime = datetime.datetime.fromisoformat(
            ts) - datetime.timedelta(hours=hours)
        return then.isoformat(timespec="seconds")

    d = {**d, "counts": {moved(k): n for k, n in d["counts"].items()},
         **{k: moved(d[k]) for k in ("before", "last") if d[k]}}
    put_visit(repo, json.dumps(d))
    return d


def strip_of(base: str, visit: str | None = None) -> list[tuple[str, str]]:
    """(id, what) of the strip's items, of the page's own visit when it names one."""
    query: str = "" if visit is None else "?visit=" + visit.replace("+", "%2B")
    status, got = get_json(base, "/api/story" + query)
    assert status == 200, (status, got)
    return [(x["id"], x["what"]) for x in got["strip"]["items"]]


def test_what_a_pull_brings_is_new_since_the_visit() -> None:
    """Two computers and a real `git pull` (merge=union): what the pull brings stands
    in the strip though it is older than the visit, each once, and is no news at the
    visit after it. A page left open keeps the strip it was loaded with."""
    if no_git("test_what_a_pull_brings_is_new_since_the_visit"):
        return

    def line(hours: float, ev: str, eid: str, **f: object) -> str:
        return json.dumps({"ts": ago(60 * hours), "who": "lead", "ev": ev, "id": eid,
                           "f": f})

    def new(hours: float, eid: str, typ: str, status: str) -> str:
        return line(hours, "add", eid, type=typ, title=f"title {eid}", status=status,
                    owner="user", stage="", note="", links=[], refs=[])

    def log(repo: Path, *lines: str) -> None:
        append(repo, *in_weeks(lines, read(repo)))
        git(repo, "add", "pm/ledger.jsonl", "pm/ledger")
        git(repo, "commit", "-q", "-m", "ledger")

    with story_running([]) as (here, base):
        shared, there = here.parent / "shared.git", here.parent / "there"
        git(here.parent, "init", "-q", "--bare", "-b", "main", str(shared))
        git(here, "init", "-q", "-b", "main")
        git(here, "remote", "add", "origin", str(shared))
        for repo in (here, there):
            if repo == there:
                git(here.parent, "clone", "-q", str(shared), str(there))
            for k, v in (("user.name", "tester"), ("user.email", "t@example.invalid"),
                         ("commit.gpgsign", "false"), ("pull.rebase", "false"),
                         ("core.hooksPath", str(here.parent / "no-hooks"))):
                git(repo, "config", k, v)
            if repo == here:
                (here / ".gitattributes").write_text(
                    "pm/ledger.jsonl merge=union\npm/ledger/**/*.jsonl merge=union\n")
                git(here, "add", ".gitattributes")
                log(here, new(9, "T-1", "task", "open"), new(8, "D-9", "decision",
                                                             "done"))
                git(here, "push", "-q", "-u", "origin", "main")
        assert post_json(base, "/api/visit", {})[0] == 200
        first: str = shift_visits(here, 3)["last"]  # we looked three hours ago
        log(there, new(5, "D-1", "decision", "done"),
            line(4.5, "set", "T-1", status="done", checked="ran it"))
        git(there, "push", "-q")
        log(here, new(1, "D-2", "decision", "done"))
        git(here, "pull", "-q", "--no-edit")
        text: str = "\n".join(read(here))
        assert len(text.splitlines()) == 5 and "<<<" not in text, text
        assert text.index('"D-1"') < text.index('"D-2"') or (
            text.index('"D-2"') < text.index('"D-1"')), "in whatever order git chose"

        want: list[tuple[str, str]] = [
            ("D-1", "decided, arrived since"), ("T-1", "finished, arrived since"),
            ("D-2", "decided")]
        for _ in range(2):  # the visit, and a reload
            assert post_json(base, "/api/visit", {})[0] == 200
            assert strip_of(base) == want, strip_of(base)
        shift_visits(here, 1)  # an hour later: all of it was there at the last visit
        assert post_json(base, "/api/visit", {})[0] == 200
        assert strip_of(base) == [], strip_of(base)
        older: str = min(json.loads(visit_file(here).read_text())["counts"])
        assert older < first, "that visit, an hour older by now"
        assert strip_of(base, older) == want, "the page that was open all the time"
        kept: bytes = visit_file(here).read_bytes()
        strip_of(base, ago(60 * 48))  # the page's choice: two days
        assert visit_file(here).read_bytes() == kept, "moves no visit"
        put_visit(here, json.dumps({"before": ago(120), "last": ago(120),
                                    "lines": "", "had": {}}))
        assert strip_of(base) == [("D-2", "decided")], "an older file: the time"


def _ev(n: int, kind: str, eid: str, **f: object) -> str:
    return json.dumps({
        "ts": f"2026-11-20T09:{n:02d}:00+01:00", "who": "lead", "ev": kind,
        "id": eid, "f": f,
    })


def _add(n: int, eid: str, typ: str, title: str, status: str, stage: str,
         **f: object) -> str:
    return _ev(n, "add", eid, type=typ, title=title, status=status, owner="user",
               stage=stage, note="n", links=f.pop("links", []), refs=[], **f)


FILE_A: dict[str, object] = {
    "path": "src/a.py", "old": "", "status": "A", "add": 12, "del": 0,
    "commit": "abc1234",
}
LINEAGE: list[str] = [
    _add(0, "S-1", "stage", "01-software-a", "open", ""),
    _add(1, "D-1", "decision", "use plain text files", "done", "S-1"),
    _add(2, "T-1", "task", "parse the input", "running", "S-1", links=["D-1"],
         files=[FILE_A], commits=["abc1234"]),
    _add(3, "DB-1", "debt", "no retry", "open", "S-1", links=["T-1"]),
]


def _tasks(*of: str) -> list[str]:
    """A stage and the done tasks "T-2 T-1": T-2, which links to T-1."""
    return [_add(0, "S-1", "stage", "01-software-a", "open", "")] + [
        _add(i, x.split()[0], "task", f"task {i}", "done", "S-1", links=x.split()[1:])
        for i, x in enumerate(of, 1)
    ]


def _ways_to_entries() -> None:
    """D-712: the way to an entry outside the chart, which the server draws."""

    def told(tr: dict[str, Any]) -> list[str]:
        return [f"{n['id']} {n['parent']} {n['depth']} {n['label']} {n['more']}"
                for n in tr["nodes"]]

    chain: list[str] = ["T-1", "T-2 T-1", "T-3 T-2", "T-4 T-3", "T-5 T-4", "T-6 T-1"]
    with story_running(_tasks(*chain)) as (_repo, base):
        url: str = "/api/trace?id=T-5"
        tr: dict[str, Any] = get_json(base, url)[1]
        # T-6 is tied to the origin by an older and a newer step only: no way
        assert tr["reach"] == ["T-1", "T-2", "T-3", "T-4", "T-5"], tr["reach"]
        assert [n["id"] for n in tr["nodes"]] == ["T-4", "T-3"], tr["nodes"]
        assert get_json(base, url + "&with=T-6,T-99") == (200, tr)
        grown: dict[str, Any] = get_json(base, url + "&with=T-1,T-2")[1]
        assert told(grown) == [
            "T-1 T-2 4 FOLLOWS 0", "T-2 T-3 3 FOLLOWS 0",
            "T-3 T-4 2 FOLLOWS 0", "T-4 T-5 1 FOLLOWS 0",
        ], told(grown)
        assert grown["nodes"][0]["checks"] == [], grown["nodes"][0]
        for bad in ("&with=", "&with=T-1,", "&with=x", "&with=T-1&with=T-2"):
            status, _err = get_json(base, url + bad)
            assert status == 400, (bad, status)
    # 13 links make T-2 a hub: there is a way to it and none through it
    hub: list[str] = [f"T-{k} T-2" for k in range(20, 31)]
    with story_running(_tasks(*chain, *hub)) as (_repo, base):
        tr = get_json(base, "/api/trace?id=T-5&with=T-1")[1]
        assert tr["reach"] == ["T-2", "T-3", "T-4", "T-5"], tr["reach"]
        assert [n["id"] for n in tr["nodes"]] == ["T-4", "T-3"], tr["nodes"]
    # a card counts no more what was added under it
    wide: list[str] = ["T-1", "T-2", "T-3", "T-4", "T-5 T-1 T-2 T-3 T-4", "T-6 T-5"]
    with story_running(_tasks(*wide)) as (_repo, base):
        assert "T-5 T-6 1 FOLLOWS 1" in told(get_json(base, "/api/trace?id=T-6")[1])
        tr = get_json(base, "/api/trace?id=T-6&with=T-4")[1]
        assert told(tr)[-2:] == ["T-4 T-5 2 FOLLOWS 0", "T-5 T-6 1 FOLLOWS 0"], tr
    # nor is it among those that the full chart left out
    many: list[str] = [f"T-{k}" for k in range(1, 32)]
    with story_running(_tasks(*many, "T-40 " + " ".join(many))) as (_repo, base):
        tr = get_json(base, "/api/trace?id=T-40")[1]
        assert [c["id"] for c in tr["cut"]] == ["T-31"], tr["cut"]
        tr = get_json(base, "/api/trace?id=T-40&with=T-31")[1]
        assert tr["cut"] == [] and len(tr["nodes"]) == 31, tr["cut"]
    # of two ways of one length the one that is partly drawn
    with story_running(_tasks("T-1", "T-2 T-1", "T-3 T-1", "T-4 T-2 T-3")) as served:
        way: Any = importlib.import_module("research_kit.scripts.ledger.trace.way")
        con: Any = reading_mod.open_index(served[0])
        try:
            graph: Any = way._Graph(con, None)
            for drawn in ("T-2", "T-3"):
                assert graph.way("T-4", "T-1", {drawn}) == [drawn, "T-1"], drawn
        finally:
            con.close()


def test_api_trace() -> None:
    """T-226: GET /api/trace walks one entry or lists the entries of one file."""
    _ways_to_entries()
    with story_running(LINEAGE) as (repo, base):
        status, tr = get_json(base, "/api/trace?id=T-1")
        assert status == 200, (status, tr)
        story: Any = importlib.import_module("research_kit.scripts.ledger.trace.way")
        rkindex: ModuleType = importlib.import_module(
            "research_kit.scripts.ledger.persistence.reading"
        )
        con: Any = reading_mod.open_index(repo)
        try:
            want: dict[str, Any] = json.loads(
                json.dumps(story.trace(con, "T-1", ways=[]))
            )
        finally:
            con.close()
        assert tr == want, (tr, want)
        assert [(n["id"], n["side"]) for n in tr["nodes"]] == [
            ("D-1", "up"), ("DB-1", "down")], tr["nodes"]
        status, up = get_json(base, "/api/trace?id=T-1&side=up&depth=1")
        assert status == 200 and [n["id"] for n in up["nodes"]] == ["D-1"], up
        status, path = get_json(base, "/api/trace?path=src/a.py")
        assert status == 200 and path["kind"] == "path", (status, path)
        assert [n["id"] for n in path["nodes"]] == ["T-1", "D-1"], path["nodes"]
        status, err = get_json(base, "/api/trace?id=T-99")
        assert status == 404 and "T-99" in err["error"], (status, err)
        # T-522: `root` takes what `rk trace` takes, an id or a path
        assert get_json(base, "/api/trace?root=T-1") == (200, tr)
        assert get_json(base, "/api/trace?root=src/a.py") == (200, path)
        assert get_json(base, "/api/trace?root=T-99")[0] == 404
        for bad in ("root=", "root=T-1&id=T-1", "root=T-1&root=D-1", "root=a%00b",
                    "", "id=nope", "id=T-1&path=src/a.py", "path=", "id=T-1&depth=0",
                    "id=T-1&depth=9", "id=T-1&depth=x", "id=T-1&side=sideways",
                    "id=T-1&id=D-1", "path=a%00b"):
            status, err = get_json(base, "/api/trace?" + bad)
            assert status == 400 and set(err) == {"error"}, (bad, status, err)


def test_api_find() -> None:
    """T-226: GET /api/find is what `rk find --json` prints (search/find.py)."""
    with story_running(LINEAGE) as (repo, base):
        status, got = get_json(base, "/api/find?q=plain+text+files")
        assert status == 200, (status, got)
        commands: Any = importlib.import_module(
            "research_kit.scripts.ledger.cli"
        )
        out: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc: int = commands.main(["find", "--repo", str(repo), "--limit", "10",
                                     "--json", "--", "plain", "text", "files"])
        assert rc == 0, out.getvalue()
        assert got == json.loads(out.getvalue()), (got, out.getvalue())
        assert set(got) >= {"hits", "total", "backend"}, set(got)
        assert got["hits"][0]["id"] == "D-1", got["hits"]
        status, one = get_json(base, "/api/find?q=plain&limit=1")
        assert status == 200 and len(one["hits"]) <= 1, one
        status, none = get_json(base, "/api/find?q=qqqzzz")
        assert status == 200 and none["hits"] == [], (status, none)
        for bad in ("", "q=", "q=%20%20", "q=a&q=b", "q=a&limit=0", "q=a&limit=x",
                    "q=a&limit=101", "q=a&limit=1&limit=2"):
            status, err = get_json(base, "/api/find?" + bad)
            assert status == 400 and set(err) == {"error"}, (bad, status, err)
        # words that look like options are words (`--` before them), not flags
        status, odd = get_json(base, "/api/find?q=--json+--limit")
        assert status == 200 and odd["hits"] == [], (status, odd)


def test_trace_and_find_same_origin_rule() -> None:
    with story_running(LINEAGE) as (_repo, base):
        port: int | None = urlsplit(base).port
        for path in ("/", "/assets/app.js", "/api/ledger", "/api/diff?id=T-1"):
            assert req(base, path, host="evil.example")[0] == 403, path
        for path in ("/api/trace?id=T-1", "/api/find?q=plain", "/trace?id=T-1",
                     "/api/thread?stage=S-1", "/api/ledger", *NEW_PATHS):
            for site, want in (("cross-site", 403), ("same-site", 403),
                               ("same-origin", 200), ("none", 200), (None, 200)):
                u = urlsplit(base)
                conn: http.client.HTTPConnection = http.client.HTTPConnection(
                    u.hostname or "", u.port, timeout=5
                )
                try:
                    conn.putrequest("GET", path, skip_host=True)
                    conn.putheader("Host", f"127.0.0.1:{port}")
                    if site is not None:
                        conn.putheader("Sec-Fetch-Site", site)
                    conn.endheaders()
                    r: http.client.HTTPResponse = conn.getresponse()
                    body: bytes = r.read()
                finally:
                    conn.close()
                if want == 200 and path.startswith("/trace"):
                    want = 302  # to the chart in the viewer (T-546)
                assert r.status == want, (path, site, r.status)
                if want == 403:
                    assert b"nodes" not in body and b"hits" not in body, body
                    assert r.getheader("Location") is None, path
            assert req(base, path, host="evil.example")[0] == 403, path
            assert req(base, path, method="POST")[0] == 405, path


def test_trace_and_find_write_nothing_under_pm() -> None:
    with story_running(LINEAGE) as (repo, base):
        before: dict[str, bytes] = {
            str(p.relative_to(repo)): p.read_bytes()
            for p in repo.rglob("*") if p.is_file()
        }
        for path in ("/api/trace?id=T-1", "/api/trace?path=src/a.py",
                     "/api/find?q=plain", "/api/thread?stage=S-1",
                     "/api/thread?stage=", *NEW_PATHS):
            assert req(base, path)[0] == 200, path
        after: dict[str, bytes] = {
            str(p.relative_to(repo)): p.read_bytes()
            for p in repo.rglob("*") if p.is_file()
        }
    assert before == after, (sorted(before), sorted(after))


# ---- the list, one entry, the log, a match (T-795) ----------------------------------

NEW_PATHS: tuple[str, ...] = (
    "/api/entries", "/api/entry?id=T-1", "/api/log", "/api/match?text=plain"
)


def _raw(ts: str, ev: str, eid: str, sid: str = "", **f: object) -> str:
    """A ledger line of the time `ts`."""
    line: dict[str, object] = {"ts": ts, "who": "lead", "ev": ev, "id": eid, "f": f}
    return json.dumps({**line, "sid": sid} if sid else line)


def _new(ts: str, eid: str, typ: str, title: str, status: str, **f: object) -> str:
    """The line that adds an entry."""
    return _raw(ts, "add", eid, **{
        "type": typ, "title": title, "status": status, "owner": "lead", "stage": "",
        "note": "", "links": [], "refs": [], **f,
    })


def _at(hour: int, day: int = 20) -> str:
    return f"2026-11-{day}T{hour:02d}:00:00+01:00"


FILE_B: dict[str, object] = {**FILE_A, "path": "docs/B.md", "old": "docs/old.md",
                             "status": "R", "commit": "beef123"}
# a stage from its plan to its end, one with a claim that was given up, an import, a
# release, and two computers that both logged a T-3
LIFE: list[str] = [
    _new(_at(8), "S-1", "stage", "software-a", "planned", queue="1"),
    _new(_at(8, 21), "S-2", "stage", "02-software-b", "open"),
    _new(_at(9), "T-1", "task", "parse", "open", stage="S-1", desc="reads Plain text",
         note="an agent's note", files=[FILE_A, FILE_B], commits=["abc1234"],
         fixes="DB-1", source="the Audit"),
    _raw(_at(10), "set", "S-1", status="open", title="01-software-a"),
    _raw(_at(11), "set", "T-1", status="running"),
    _raw(_at(12), "set", "T-1", status="done", milestone="1.0"),
    _raw(_at(13), "set", "T-1", note="later"),
    _raw(_at(14), "set", "S-1", status="done"),
    _new(_at(15), "D-1", "decision", "old rule", "done", imported=True,
         date="2026-10-01", refs=["src/a.py:7", "out/run:2/x.csv"],
         legacy_id="W1", then="T-1"),
    _raw(_at(9, 21), "claim", "S-2", session="aaaaaaaa-1"),
    _raw(_at(10, 21), "claim", "S-2", session=""),
    _new(_at(11, 21), "S-3", "stage", "software-c", "planned", queue="2"),
    _new(_at(12, 21), "T-2", "task", "waits", "open", stage="S-3"),
    _new(_at(13, 21), "T-3", "task", "of one computer", "open"),
    _raw(_at(14, 21), "set", "T-3", note="on one or the other"),
    _new(_at(15, 21), "T-3", "task", "of the other computer", "open", links=["T-1"]),
    _raw(_at(16, 21), "set", "D-1", links=["T-3"]),
]


def life() -> list[str]:
    """LIFE with the renumber line that gives the later T-3 a number of its own."""
    raw, said, _state = old_ledger_mod.repaired(
        "".join(x + "\n" for x in LIFE).encode()
    )
    assert len(said) == 1, said
    return raw.decode().splitlines()


def test_api_entries_is_a_short_list() -> None:
    """Every entry in ledger order, each field as /api/ledger has it, no long text; and
    the times that a card, a stage and a release show, worked out from the lines."""
    with story_running(life()) as (_repo, base):
        status, got = get_json(base, "/api/entries")
        whole: dict[str, Any] = get_json(base, "/api/ledger")[1]
    assert status == 200, got
    for key in ("repo", "types", "plan"):
        assert got[key] == whole[key], key
    assert [e["id"] for e in got["entries"]] == [e["id"] for e in whole["entries"]]
    for e, full in zip(got["entries"], whole["entries"]):
        assert not {"note", "desc", "files", "refs", "commits", "lines"} & set(e), e
        for key in ("title", "status", "shown", "stage", "links", "created", "updated"):
            assert e[key] == full[key], (e["id"], key)
        for key in ("started", "claim", "unclaimed"):
            assert e.get(key, "") == full[key], (e["id"], key)
        assert e["extra"].items() <= full["extra"].items(), e
    es: dict[str, dict[str, Any]] = {e["id"]: e for e in got["entries"]}
    assert (es["S-1"]["opened_at"], es["S-1"]["status_at"]) == (_at(10), _at(14))
    assert "opened_at" not in es["S-2"], es["S-2"]  # never planned
    # done before it was marked as a release: that moment counts, not the mark
    assert (es["T-1"]["released_at"], es["T-1"]["status_at"]) == (_at(12), _at(12))
    assert "status_at" not in es["D-1"], es["D-1"]  # the day of the import
    assert es["D-1"]["extra"] == {
        "imported": True, "date": "2026-10-01", "legacy_id": "W1", "then": "T-1",
    }, es["D-1"]
    assert es["T-1"]["extra"] == {"milestone": "1.0", "fixes": "DB-1"}, es["T-1"]
    assert es["T-2"]["shown"] == "planned", es["T-2"]
    # which text there is to ask for: the description before the note
    assert [es[x].get("text") for x in ("T-1", "T-3", "T-2")] == ["desc", "note", None]


def test_api_entries_says_what_to_check_again() -> None:
    """What rests on a replaced decision has the words of its mark and, unless it is
    finished, the decisions that no longer count (T-906)."""
    task: dict[str, str] = {"typ": "task", "title": "work"}
    lines: list[str] = [
        _new(_at(8), "D-1", "decision", "old rule", "done"),
        _new(_at(9), "T-1", **task, status="running", rests_on="D-1"),
        _new(_at(9), "T-2", **task, status="done", rests_on="D-1"),
        _new(_at(9), "T-3", **task, status="open", links=["D-1"]),
        _new(_at(10), "D-2", "decision", "new rule", "done", supersedes="D-1"),
        _raw(_at(10), "set", "D-1", status="superseded", superseded_by="D-2"),
    ]
    with story_running(lines) as (_repo, base):
        got: dict[str, Any] = get_json(base, "/api/entries")[1]
        needs: list[dict[str, Any]] = get_json(base, "/api/story")[1]["strip"]["needs"]
    es: dict[str, dict[str, Any]] = {e["id"]: e for e in got["entries"]}
    assert {i: e["gone"] for i, e in es.items() if "gone" in e} == {"T-1": ["D-1"]}, es
    assert [i for i, e in es.items() if "check_again" in e] == ["T-1", "T-2"], es
    assert es["T-1"]["check_again"] == needs[0]["why"], (es["T-1"], needs)
    assert es["T-1"]["extra"]["rests_on"] == "D-1", es["T-1"]


def test_api_entry_is_the_whole_entry_with_its_lines() -> None:
    """For each entry what /api/ledger holds of it, also where two entries had one
    number; no line number."""
    with story_running(life()) as (_repo, base):
        whole: dict[str, Any] = get_json(base, "/api/ledger")[1]
        for e in whole["entries"]:
            status, got = get_json(base, f"/api/entry?id={e['id']}")
            assert status == 200 and set(got) == {"entry", "events"}, got
            del e["lines"]
            got["entry"].pop("paused", None)
            assert got["entry"] == e, (got["entry"], e)
            for v in got["events"]:  # the words for the page, below
                v.pop("did", None), v.pop("opens", None)
            held: list[str] = [v.pop("held") for v in got["events"] if "held" in v]
            assert held == (["aaaaaaaa-1"] if e["id"] == "S-2" else []), (e["id"], held)
            assert got["events"] == [
                {k: x for k, x in v.items() if k != "line"}
                for v in whole["events"] if v["id"] == e["id"]
            ], e["id"]
        moved: dict[str, Any] = get_json(base, "/api/entry?id=T-4")[1]
        assert moved["entry"]["title"] == "of the other computer", moved
        assert get_json(base, "/api/entry?id=T-9")[0] == 404
        for bad in ("", "id=", "id=t-1", "id=T-1&id=T-2", "id=T-1%0a"):
            status, err = get_json(base, "/api/entry?" + bad)
            assert status == 400 and set(err) == {"error"}, (bad, status, err)
    # what each change of the status did, the line that gave a stage its number, and
    # that a reason was the one of a pause
    lines: list[str] = [
        _new(_at(8), "S-1", "stage", "paper-a", "planned"),
        _raw(_at(9), "set", "S-1", status="open", title="01-paper-a"),
        _raw(_at(10), "set", "S-1", status="done"),
        _raw(_at(11), "set", "S-1", status="open"),
        _raw(_at(12), "set", "S-1", reason="pause"),
        _raw(_at(13), "claim", "S-1", session=""),
        _new(_at(8), "D-1", "decision", "old", "done"),
        _raw(_at(9), "set", "D-1", status="superseded", superseded_by="D-2"),
    ]
    with story_running(lines) as (_repo, base):
        stage: dict[str, Any] = get_json(base, "/api/entry?id=S-1")[1]
        old: dict[str, Any] = get_json(base, "/api/entry?id=D-1")[1]
    assert [v.get("did") for v in stage["events"]] == [
        None, "opened", "closed", "reopened", None, None,
    ], stage
    assert [i for i, v in enumerate(stage["events"]) if v.get("opens")] == [1], stage
    assert stage["entry"]["paused"] is True and "paused" not in old["entry"], old
    assert old["events"][1]["did"] == "superseded by D-2", old


@contextlib.contextmanager
def index_held(repo: Path) -> Iterator[sqlite3.Connection]:
    """Another session writes the index of `repo`, until its connection rolls back."""
    index_reading: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.persistence.reading"
    )
    index_database: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.persistence.sqlite.database"
    )
    con: sqlite3.Connection = sqlite3.connect(
        index_database.index_dir(repo) / index_database.INDEX_FILE, isolation_level=None,
        check_same_thread=False,
    )
    with contextlib.closing(con):
        con.execute("BEGIN IMMEDIATE")
        yield con


def test_no_old_rows_while_another_session_writes_the_index() -> None:
    """The ledger has changed and another session holds the index: the answer comes from
    the lines and is the new one."""
    with story_running(LINEAGE) as (repo, base):
        assert len(get_json(base, "/api/entries")[1]["entries"]) == 4
        append(repo, *in_weeks([_add(9, "T-2", "task", "new", "open", "S-1")],
                               read(repo)))
        with index_held(repo):
            got: dict[str, Any] = get_json(base, "/api/entries")[1]
            status, told_then = get_json(base, "/api/story")
        assert status == 200 and '"T-2"' in json.dumps(told_then), told_then
        assert [e["id"] for e in got["entries"]][-1] == "T-2", got
        data: ModuleType = importlib.import_module(
            "research_kit.scripts.ledger.trace.data"
        )
        real: Callable[..., Any] = data.all_rows
        was: dict[str, Any] = get_json(base, "/api/story")[1]
        late: list[str] = [_add(9, "T-3", "task", "from elsewhere", "open", "S-1")]

        def slow(c: sqlite3.Connection, sql: str) -> Any:
            out: Any = real(c, sql)
            if "FROM entries ORDER BY first_line" in sql and late:
                append(repo, *in_weeks([late.pop()], read(repo)))
                reading_mod.open_index(repo).close()
            return out

        with mock.patch.object(data, "all_rows", slow):
            told: dict[str, Any] = get_json(base, "/api/story")[1]
        assert not late and told == was, (told, was)  # nothing of the new line
        assert "from elsewhere" in json.dumps(get_json(base, "/api/story")[1])


def test_api_log_in_pieces() -> None:
    """The pieces put together are the whole log: days, then times, both ways; an
    imported entry on its own day; the fields of a change, none of an add."""
    with story_running(life()) as (repo, base):
        whole: dict[str, Any] = get_json(base, "/api/ledger")[1]
        n: int = len(whole["events"])
        for order in ("newest", "oldest"):
            status, log = get_json(base, f"/api/log?order={order}")
            assert status == 200 and log["total"] == n == len(log["events"]), log
            days: list[str] = [v["day"] for v in log["events"]]
            assert days == sorted(days, reverse=order == "newest"), days
            parts: list[dict[str, Any]] = [
                get_json(base, f"/api/log?order={order}&skip={k}&limit=4")[1]
                for k in range(0, n + 4, 4)
            ]
            assert [v for p in parts for v in p["events"]] == log["events"], order
            assert {p["total"] for p in parts} == {n}, order
        assert get_json(base, "/api/log")[1] == get_json(base, "/api/log?order=newest")[1]
        old: dict[str, Any] = log["events"][0]
        assert (old["id"], old["ev"], old["day"]) == ("D-1", "add", "2026-10-01"), old
        assert not any(v["f"] for v in log["events"] if v["ev"] == "add"), log
        # a set shows what it wrote, under the numbers of now
        sets: list[tuple[str, object]] = sorted(
            (v["ts"], json.dumps(v["f"])) for v in log["events"] if v["ev"] == "set")
        assert sets == sorted((v["ts"], json.dumps(v["f"]))
                              for v in whole["events"] if v["ev"] == "set"), sets
        some: dict[str, Any] = get_json(base, "/api/log?ids=S-2,T-2&order=oldest")[1]
        assert some["total"] == 4, some
        assert [(v["id"], v["ev"], v.get("held")) for v in some["events"]] == [
            ("S-2", "add", None), ("S-2", "claim", None),
            ("S-2", "claim", "aaaaaaaa-1"), ("T-2", "add", None)], some
        for bad in ("ids=", "ids=T-1,", "ids=x", "skip=-1", "skip=x", "limit=0",
                    "limit=1001", "order=", "order=up", "limit=1&limit=2"):
            status, err = get_json(base, "/api/log?" + bad)
            assert status == 400 and set(err) == {"error"}, (bad, status, err)
        older: str = _raw("2026-11-02T08:00:00+01:00", "set", "T-2", note="sooner")
        append(repo, *in_weeks([older], read(repo)))  # older than the entry's add
        some = get_json(base, "/api/log?ids=T-2&order=oldest")[1]
        assert [v["ev"] for v in some["events"]] == ["set", "add"], some
        twice: list[str] = [  # in one second: the newest first still turns them round
            _raw("2027-03-02T08:00:00+01:00", "set", "T-2", note=n) for n in "ab"
        ]
        append(repo, *in_weeks(twice, read(repo)))
        some = get_json(base, "/api/log?ids=T-2&limit=2")[1]
        assert [v["f"]["note"] for v in some["events"]] == ["b", "a"], some


def test_api_match() -> None:
    """Which entries hold a text, a file or a commit that the list does not carry."""
    with story_running(life()) as (_repo, base):
        for query, want in (
            ("text=plain+TEXT", ["T-1"]), ("text=LATER", ["T-1"]),  # desc, note
            ("text=w1", ["D-1"]), ("text=computer", ["T-3", "T-4"]),
            ("text=nowhere", []), ("text=audit", ["T-1"]),  # the source
            ("file=A.py", ["T-1", "D-1"]), ("file=./src/a.py:9", ["T-1", "D-1"]),
            ("file=old.md", ["T-1"]), ("file=a.py&whole=1", []),
            ("file=+src/a.py+", ["T-1", "D-1"]), ("file=run:2/X", ["D-1"]),
            ("file=src/a.py&whole=1", ["T-1", "D-1"]),
            ("commit=beef", ["T-1"]), ("commit=ABC1234567", ["T-1"]),
            ("commit=c1234", []), ("text=rule&file=a.py", ["D-1"]),
            ("commit=beef123" + "0" * 33, ["T-1"]), ("file=a.py:", ["D-1"]),
            ("file=b.MD&commit=beef", ["T-1"]), ("file=x.csv&commit=beef", []),
        ):
            assert get_json(base, "/api/match?" + query) == (200, {"ids": want}), query
        for bad in ("", "text=", "text=+", "whole=1", "file=a&whole=2", "text=a&text=b",
                    "text=" + "x" * 501):
            status, err = get_json(base, "/api/match?" + bad)
            assert status == 400 and set(err) == {"error"}, (bad, status, err)


def test_api_origin() -> None:
    """Where a file comes from: the task that made it, its reason, its check; what the
    ledger cannot tell for sure is left out."""
    def files(status: str, path: str) -> list[dict[str, object]]:
        return [{"path": path, "old": "", "status": status, "add": 1, "del": 0,
                 "commit": "beef123"}]

    lines: list[str] = [
        _new(_at(8), "D-1", "decision", "rule", "done", then="T-1"),
        _new(_at(9), "T-1", "task", "work", "done", files=files("A", "a.py")),
        _new(_at(10), "T-2", "task", "review of the work", "done", links=["T-1"]),
        _new(_at(11), "T-3", "task", "more", "done", files=files("M", "old.py")),
        _new(_at(12), "D-2", "decision", "about b", "done", refs=["b.py"]),
        _new(_at(13), "T-4", "task", "plain", "open", refs=["c.py"]),
    ]
    with story_running(lines) as (_repo, base):
        for path, want in (
            ("a.py", {"made": "T-1", "because": "D-1", "checked": "T-2"}),
            ("old.py", {}),  # the file was there before
            ("b.py", {}),  # no task made it
            ("c.py", {"made": "T-4"}),
            ("none.py", {}),
        ):
            assert get_json(base, "/api/origin?file=" + path) == (200, want), path
        for bad in ("", "file=", "file=a&file=b"):
            status, err = get_json(base, "/api/origin?" + bad)
            assert status == 400 and set(err) == {"error"}, (bad, status, err)


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # SystemExit from argparse too
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=3, file=sys.stdout)
        finally:
            ui.DIST = REAL_DIST
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
