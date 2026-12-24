#!/usr/bin/env python3
"""Local browser for pm/ledger.jsonl (rk ui): reads the ledger, writes only
the viewer notes and the inbox (DF-3).

Serves GET /api/ledger (the whole ledger, read fresh per request), GET /api/diff
(read-only git for a recorded entry), GET /api/notes (notes and inbox items),
GET /api/head (a change probe the open viewer polls),
GET /api/story (the project's evolution stage by stage, story.py, from the
derived index: the overview the viewer opens on), GET /api/thread (one stage's
decisions, their work and the proof), GET /api/trace (what led to an entry and what
came of it), and the built frontend bundle in ../ui/dist on 127.0.0.1. The old pages
/story and /trace lead to the overview and to the trace's chart.
Writes go through notes.py only: POST /api/notes/add, /api/notes/edit,
/api/notes/remove, /api/inbox/add and /api/inbox/withdraw, each behind
WRITE-GUARD (`_guard`): own Host and Origin, a same-origin fetch, a small JSON
body. POST /api/visit, behind the same guard, stores when the overview was last
open, in STATE_DIR. Never writes the ledger or STATUS.md, except for the repair of
a number that two computers used (`ledger.mended`, as every rk command that reads
the ledger).

Usage:
  rk ui [--repo DIR] [--port N] [--no-open]
  rk ui --status       list running viewers
  rk ui --statusline   segment for a Claude Code status line

While serving it keeps ~/.cache/research-kit/ui/<port>.json (pid, port, repo)
for the two options above and removes it on exit (SIGTERM included).
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import errno
import hashlib
import http.server
import importlib.util
import json
import mimetypes
import os
import re
import select
import signal
import socket
import socketserver
import stat
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from http.server import BaseHTTPRequestHandler
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import FrameType, ModuleType
from typing import Any
from urllib.parse import parse_qs, quote, unquote

DIST: Path = Path(__file__).resolve().parent.parent / "ui" / "dist"
# One <port>.json per running viewer, for --status and --statusline.
STATE_DIR: Path = Path.home() / ".cache" / "research-kit" / "ui"
RK_PATH_FILE: str = "rk_path"  # in STATE_DIR: absolute path of rk.py, one line
# Fixed types for what the bundle holds: on Windows mimetypes reads the registry,
# where .js is often text/plain, and a browser refuses that as a module script.
BUNDLE_TYPES: dict[str, str] = {
    ".html": "text/html", ".js": "text/javascript", ".css": "text/css",
    ".svg": "image/svg+xml", ".woff2": "font/woff2",
}
MAX_REPO_CHARS: int = 4096  # longest repo path --status will print
STATE_BYTES: int = 1 << 16  # a state file is a few hundred bytes; read at most this
DEFAULT_PORT: int = 8765  # first port tried when no --port is given
PORT_TRIES: int = 10  # ports tried from DEFAULT_PORT upward without --port
DIFF_BLOCK_BYTES: int = 100_000
# all blocks of one /api/diff answer (DB-108 F5); git's own output is still read
# whole per commit (ledger._git captures it)
DIFF_TOTAL_BYTES: int = 2_000_000
DIFF_OPTIONS: tuple[str, ...] = (
    "--no-color", "--no-textconv", "--no-ext-diff", "--relative", "-M",
    "--src-prefix=a/", "--dst-prefix=b/",
)
# lines of a file's diff that a rebase changes though the change is the same: which
# contents, how alike after a rename, where in the file
DIFF_PLACE: re.Pattern[bytes] = re.compile(
    rb"^(?:index |(?:dis)?similarity index |(@@) ).*", re.MULTILINE
)
# A write to a socket whose peer is gone. macOS is said to report EPROTOTYPE or
# EINVAL for it instead of EPIPE / ECONNRESET (not reproduced here; covered by
# a unit test); ConnectionError covers the usual two.
HANGUP_ERRNOS: frozenset[int] = frozenset(
    {errno.EPIPE, errno.ECONNRESET, errno.EPROTOTYPE, errno.EINVAL}
)


class ThreadingHTTPServer(http.server.ThreadingHTTPServer):
    """The standard one, with room for more connections that wait to be taken: at its
    default of 5 some are reset when several tabs load at once."""

    request_queue_size: int = 128
    # on Windows it would let a second viewer take a port that is in use
    allow_reuse_address: bool = sys.platform != "win32"

    def server_bind(self) -> None:
        """As the standard one, but without looking up the computer's name: nothing
        here needs it, and where nobody answers the start waits for it."""
        socketserver.TCPServer.server_bind(self)
        # pyrefly: ignore[bad-assignment] -- the address of a TCP server is (str, int)
        self.server_name, self.server_port = self.server_address[:2]


# requests run at the same time and a module may load another one: no request gets
# a half-loaded module
LOAD_LOCK: threading.RLock = threading.RLock()
# searches by meaning in turn: ten at once took 6 s, ten in a row take 1 s
FIND_LOCK: threading.Lock = threading.Lock()


def _load_ledger(name: str = "rk_ledger", file: str = "ledger.py") -> ModuleType:
    """`file` next to this file: python3 -I drops the script dir from sys.path."""
    with LOAD_LOCK:
        if name in sys.modules:
            return sys.modules[name]
        spec: ModuleSpec | None = importlib.util.spec_from_file_location(
            name, Path(__file__).with_name(file)
        )
        assert spec is not None and spec.loader is not None
        mod: ModuleType = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod  # dataclasses look the module up here
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(name, None)
            raise
        load: object = getattr(mod, "LOAD", None)
        if isinstance(load, list):  # story.py, recall.py load through it (DB-199)
            load[:] = [_load_ledger]
        return mod


ledger: ModuleType = _load_ledger()
notes: ModuleType = _load_ledger("rk_notes", "notes.py")
BODY_MAX: int = 65536  # WRITE-GUARD (e): the largest POST body read
# WRITE-GUARD (f): each POST route and the exact keys and types of its body
WRITE_ROUTES: dict[str, dict[str, type]] = {
    "/api/notes/add": {"text": str, "links": list},
    "/api/notes/edit": {"id": str, "text": str},  # an edit keeps the links
    "/api/notes/remove": {"id": str},
    "/api/inbox/add": {"type": str, "title": str, "text": str, "links": list},
    "/api/inbox/withdraw": {"id": str},  # D-211
    "/api/visit": {},  # when the overview was last open; no file of the project
}


def _write(repo: Path, path: str, b: dict[str, Any]) -> None:
    """The route's write through notes.py; every viewer write is by `user`."""
    if path == "/api/notes/add":
        notes.add_note(repo, notes.USER, b["text"], b["links"])
    elif path == "/api/notes/edit":
        notes.edit_note(repo, b["id"], b["text"])
    elif path == "/api/notes/remove":
        notes.remove_note(repo, b["id"])
    elif path == "/api/inbox/withdraw":
        notes.withdraw_item(repo, b["id"])
    else:
        notes.add_item(repo, notes.USER, b["type"], b["title"], b["text"], b["links"])


def _read(
    repo: Path,
) -> tuple[list[tuple[int, dict[str, object]]], dict[str, Any]]:
    """Events and folded state (values are ledger.Entry)."""
    events: list[tuple[int, dict[str, object]]] = ledger.read_events(repo)
    return events, ledger.fold(events)


def _meta(ev: dict[str, object]) -> dict[str, object]:
    """kit, sid, rules of a ledger event; a key of the wrong type is left out."""
    out: dict[str, object] = {}
    for k in ("kit", "sid"):
        if isinstance(ev.get(k), str):
            out[k] = ev[k]
    r: object = ev.get("rules")
    if isinstance(r, dict) and all(isinstance(v, str) for v in r.values()):
        out["rules"] = r
    return out


def payload(repo: Path) -> dict[str, object]:
    """The whole ledger as JSON-ready data: entries, raw events, known types, and
    the plan (planned stage ids in queue order, `~NN` forecast), both from the kit."""
    try:
        events, state = _read(repo)
    except ledger.LedgerError:
        # ponytail: a reader can catch a half-written last line; one retry, no
        # shared lock with writers. Add a lock if retries show up as 500s.
        time.sleep(0.05)
        events, state = _read(repo)
    return {
        "repo": str(repo),  # first key on purpose: the port probe reads a prefix
        # shown: the status to display (D-56); the shape is the core's (DB-119)
        "entries": [ledger.entry_json(state, e) for e in state.values()],
        "events": [
            {
                "line": n,
                **{k: ev.get(k) for k in ("ts", "who", "ev", "id", "f")},
                **_meta(ev),
            }
            for n, ev in events
        ],
        "types": ledger.known_types(repo),
        "plan": {
            "queue": [e.id for e in ledger.plan_queue(state)],
            "forecast": ledger.plan_forecast(state),
        },
    }


def _stamp(paths: list[Path]) -> str:
    """inode, size and mtime of each file, "-" for a missing one: changes when
    any of them is written, replaced, added or removed."""
    parts: list[str] = []
    for p in paths:
        try:
            st: os.stat_result = p.stat()
            parts.append(f"{st.st_ino}.{st.st_size}.{st.st_mtime_ns}")
        except OSError:
            parts.append("-")
    return " ".join(parts)


def head(repo: Path) -> dict[str, str]:
    """GET /api/head (B1): a few stat calls the open viewer polls, so it fetches
    /api/ledger or /api/notes again only when what they read has changed."""
    kinds: Path = repo / "pm" / "kinds"
    lp: list[Path] = [repo / ledger.LEDGER_REL]
    lp += sorted(kinds.glob("*.md")) if kinds.is_dir() else []
    return {
        "ledger": _stamp(lp),
        "notes": _stamp([repo / notes.NOTES_REL, repo / notes.INBOX_REL]),
    }


def _story_data(repo: Path, query: str) -> tuple[int, dict[str, Any]]:
    """The story for /api/story: `?stage=S-n` (one stage),
    `?since=YYYY-MM-DD` and `?visit=<ISO time or nothing>` (the visit an open page
    was loaded with, in place of the stored one), each at most once. Reads the
    derived index (rkindex.index_dir: pm/.index, made on first use). story.py and
    rkindex.py load on first use, so a viewer without them still serves everything
    else."""
    q: dict[str, list[str]] = parse_qs(query, keep_blank_values=True)
    stages: list[str] = q.get("stage", [])
    sinces: list[str] = q.get("since", [])
    visits: list[str] = q.get("visit", [])
    if len(stages) > 1 or (stages and not re.fullmatch(r"[A-Z]+-[0-9]+", stages[0])):
        return 400, {"error": "expected one stage id"}
    if len(sinces) > 1 or (sinces and not _is_day(sinces[0])):
        return 400, {"error": "expected since=YYYY-MM-DD"}
    if len(visits) > 1 or (visits and visits[0] and _moment(visits[0]) is None):
        return 400, {"error": "expected visit=<ISO time with its zone>"}
    since: str = sinces[0] if sinces else ""
    stage: str = stages[0] if stages else ""
    story: Any = _load_ledger("rk_story", "story.py")
    rkindex: Any = _load_ledger("rk_index", "rkindex.py")
    visit: str = visits[0] if visits else story.last_visit(repo, STATE_DIR)
    had: frozenset[str] | None = story.lines_then(repo, STATE_DIR, visit)
    data: dict[str, Any] = {}
    for attempt in (0, 1):
        con: Any = rkindex.open_index(repo)
        try:
            data = story.build(con, stage, since, repo=repo, visit=visit, had=had)
            break
        except ledger.LedgerError:
            if attempt:
                raise
            time.sleep(0.05)  # a half-written last line, as in payload()
        finally:
            con.close()
    if stage and not data["stages"]:
        return 404, {"error": f"no such stage {stage}"}
    return 200, data


def _thread_data(repo: Path, query: str) -> tuple[int, dict[str, Any]]:
    """/api/thread: `?stage=S-n`, or `?stage=` for what stands outside a stage: its
    decisions, their work and the proof (story.thread; may run git)."""
    stages: list[str] = parse_qs(query, keep_blank_values=True).get("stage", [])
    if len(stages) != 1 or not re.fullmatch(r"([A-Z]+-[0-9]+)?", stages[0]):
        return 400, {"error": "expected one stage id, or stage= for outside a stage"}
    sid: str = stages[0]
    story: Any = _load_ledger("rk_story", "story.py")
    con: Any = _load_ledger("rk_index", "rkindex.py").open_index(repo)
    try:
        if sid and not con.execute(
            "SELECT 1 FROM entries WHERE id = ? AND type = 'stage'", (sid,)
        ).fetchone():
            return 404, {"error": f"no such stage {sid}"}
        return 200, story.thread(con, repo, sid)
    finally:
        con.close()


VISIT_LOCK: threading.Lock = threading.Lock()  # two tabs that post at once
VISITS_KEPT: int = 100  # visits whose lines are known: for a page that stays open
# ponytail: at 8 bytes a ledger line half a million lines fit; beyond that only the
# times are kept and decide. Drop the lines of the oldest visit if a ledger gets there.
VISIT_BYTES: int = 1 << 22


def _moment(text: object) -> datetime.datetime | None:
    """The time an ISO text with its zone names; None for anything else, also for one
    that this computer's calendar cannot hold."""
    try:
        t: datetime.datetime | None = (
            datetime.datetime.fromisoformat(text) if isinstance(text, str) else None
        )
        return t.astimezone() if t is not None and t.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def _visit(repo: Path) -> bool:
    """POST /api/visit: the user has the overview open now. Per computer and project
    STATE_DIR keeps `last`, the newest such moment, and `before`, where "since your
    last visit" starts: the old `last` once that visit is over
    (story.visit_over), so a reload or a page left open moves nothing. Beside the times
    stand the ledger's lines, since those of a second computer come later than they are
    dated: `lines` all of them in the order in which they came, `had` how many there
    were at each visit (story.lines_then). A broken file counts as no earlier visit.
    Whether it could be stored."""
    story: Any = _load_ledger("rk_story", "story.py")
    name: str = story.visit_name(repo)
    with VISIT_LOCK:
        try:
            old: object = json.loads(
                _read_small(STATE_DIR / name, VISIT_BYTES) or b"{}")
        except (ValueError, RecursionError):
            old = {}
        was: dict[str, Any] = old if isinstance(old, dict) else {}
        n: int = story.LINE_KEY
        text, had = was.get("lines"), was.get("had")
        if not isinstance(text, str) or len(text) % n or not isinstance(had, dict):
            text, had = "", {}  # an older file, or a broken one
        now: datetime.datetime = datetime.datetime.now().astimezone()
        before: object = was.get("before")
        if _moment(was.get("last")) and story.visit_over({**was, "had": had}, now):
            before = was["last"]
        else:
            had.pop(str(was.get("last")), None)  # the same visit goes on
        try:
            keys: list[str] = story.line_keys(repo)
        except OSError:  # no ledger to read just now
            keys = []
        text = "".join(dict.fromkeys(
            [*(text[k:k + n] for k in range(0, len(text), n)), *keys]))
        stamp: str = now.isoformat(timespec="seconds")
        had = dict([*had.items(), (stamp, len(text) // n)][-VISITS_KEPT:])
        if len(text) + 100 * VISITS_KEPT > VISIT_BYTES:
            text, had = "", {}
        return _write_in_state_dir(name, json.dumps({
            "before": before if _moment(before) else "", "last": stamp,
            "had": had, "lines": text,
        })) is not None


def _trace_query(query: str) -> tuple[str, int, str]:
    """Root, depth and side of a trace: `?root=<what rk trace takes>`, `?id=<ID>` or
    `?path=<PATH>` (exactly one), optional `depth` (1 to 6, default 2) and `side` (up,
    down, both). ValueError says what else was expected."""
    q: dict[str, list[str]] = parse_qs(query, keep_blank_values=True)
    ids, paths, roots = q.get("id", []), q.get("path", []), q.get("root", [])
    depths, sides = q.get("depth", []), q.get("side", [])
    if len(ids) + len(paths) + len(roots) != 1:
        raise ValueError("expected one of root, id or path")
    root: str = (ids or paths or roots)[0]
    if ids and not re.fullmatch(r"[A-Z]{1,3}-[1-9][0-9]*", root):
        raise ValueError("expected one entry id")
    if not root.strip() or len(root) > 500 or "\x00" in root:
        raise ValueError("expected one path")
    if len(depths) > 1 or (depths and not re.fullmatch(r"[1-6]", depths[0])):
        raise ValueError("expected depth 1 to 6")
    if len(sides) > 1 or (sides and sides[0] not in ("up", "down", "both")):
        raise ValueError("expected side up, down or both")
    return root, int(depths[0]) if depths else 2, sides[0] if sides else "both"


def _trace_data(repo: Path, query: str) -> tuple[int, dict[str, Any]]:
    """/api/trace (_trace_query): the lineage of story.trace."""
    try:
        root, depth, side = _trace_query(query)
    except ValueError as e:
        return 400, {"error": str(e)}
    story: Any = _load_ledger("rk_story", "story.py")
    rkindex: Any = _load_ledger("rk_index", "rkindex.py")
    con: Any = rkindex.open_index(repo)
    try:
        return 200, story.trace(con, root, depth, side, repo=repo)
    except KeyError:
        return 404, {"error": f"no such entry {root}"}
    finally:
        con.close()


def _find_data(repo: Path, query: str) -> tuple[int, dict[str, Any]]:
    """/api/find: `?q=<words>&limit=<1..100>` answers with what `rk find --json`
    prints (recall.py is the one implementation of the lookup)."""
    q: dict[str, list[str]] = parse_qs(query, keep_blank_values=True)
    texts, limits = q.get("q", []), q.get("limit", [])
    if len(texts) != 1 or not texts[0].strip() or len(texts[0]) > 200 \
            or "\x00" in texts[0]:
        return 400, {"error": "expected one q (1 to 200 characters)"}
    if len(limits) > 1 or (limits and not (
            re.fullmatch(r"[0-9]{1,3}", limits[0]) and 1 <= int(limits[0]) <= 100)):
        return 400, {"error": "expected limit 1 to 100"}
    recall: Any = _load_ledger("rk_recall", "recall.py")
    try:  # DB-132: returned, not printed: stdout is process-wide, a lock is not
        with FIND_LOCK:
            data: dict[str, Any] = recall.find_data(
                repo, " ".join(texts[0].split()), int(limits[0]) if limits else 10
            )
    except recall.RecallError as e:
        return 500, {"error": str(e) or "find failed"}
    return 200, data


def _is_day(text: str) -> bool:
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) is not None


def _usable(path: str) -> bool:
    """A recorded path git can take: relative, inside the repo, no NUL."""
    if not path or "\x00" in path:
        return False
    norm: Path = Path(os.path.normpath(path))
    # anchor: on Windows /x and C:x are not absolute, yet not inside the repo
    return not norm.anchor and norm.parts[:1] != ("..",)


def _diff_paths(
    files: list[dict[str, object]], skipped: dict[str, None]
) -> list[str]:
    """Git pathspecs for the recorded paths, including both sides of a rename; a
    path git cannot use is added to `skipped` instead (DB-108 F4, F7)."""
    paths: dict[str, None] = {}
    for file in files:
        keys: tuple[str, ...] = ("path", "old") if file["status"] == "R" else ("path",)
        for key in keys:
            path: object = file[key]
            if key == "old" and path == "":
                continue  # a rename without its old name: nothing to add
            if isinstance(path, str) and _usable(path):
                paths[f":(literal){path}"] = None
            else:
                skipped[repr(path)[1:-1] if path else '""'] = None
    return list(paths)


def _unescape(found: re.Match[bytes]) -> bytes:
    """One escape of git's C quoting; a newline and the like stay as written."""
    code: bytes = found[1]
    if len(code) == 3:
        return bytes([int(code, 8)])
    return {b'"': b'"', b"\\": b"\\", b"t": b"\t"}.get(code, found[0])


def _unquote_head(block: bytes) -> bytes:
    """`block` with the paths of its head lines as the files are named: git writes
    one with a quote, a backslash, a tab or a non-ASCII byte as a C string
    (core.quotePath switches off the last case only). The hunks stay as they are."""
    head, mark, hunks = block.partition(b"\n@@")
    head = re.sub(
        rb'"((?:[^"\\\n]|\\.)*)"',
        lambda m: re.sub(rb"\\([0-7]{3}|.)", _unescape, m[1]),
        head,
    )
    return head + mark + hunks


def _diff_blocks(raw: bytes, commit: str) -> list[dict[str, object]]:
    """One block per file of git's output, its paths unquoted (`_unquote_head`), each
    cut at DIFF_BLOCK_BYTES on a character boundary: its UTF-8 form never exceeds
    the cap (DB-108 cap edge)."""
    blocks: list[dict[str, object]] = []
    starts: list[int] = [
        m.start() for m in re.finditer(rb"^diff --git ", raw, re.MULTILINE)
    ]
    for start, end in zip(starts, starts[1:] + [len(raw)]):
        text: bytes = _unquote_head(raw[start:end])
        cut: int = min(len(text), DIFF_BLOCK_BYTES)
        while 0 < cut < len(text) and text[cut] & 0xC0 == 0x80:
            cut -= 1  # text[cut] continues a character begun before the cut
        patch: str = text[:cut].decode("utf-8", errors="replace")
        # a byte that is no UTF-8 grew to a 3-byte U+FFFD: cut again, whole chars
        patch = patch.encode("utf-8")[:DIFF_BLOCK_BYTES].decode("utf-8", "ignore")
        blocks.append({
            "commit": commit,
            "header": patch.partition("\n")[0],
            "patch": patch,
            "truncated": len(text) > DIFF_BLOCK_BYTES,
        })
    return blocks


def _diff_changes(raw: bytes) -> list[bytes]:
    """A fingerprint of the change in each block of `_diff_blocks`: its path, status
    and hunks, not where in the file they are. A binary file has no hunks: there the
    `index` line, which names both contents, counts too."""
    out: list[bytes] = []
    for text in re.split(rb"^(?=diff --git )", raw, flags=re.MULTILINE)[1:]:
        if not re.search(rb"^Binary files ", text, re.MULTILINE):
            text = DIFF_PLACE.sub(rb"\1", text)
        out.append(hashlib.sha256(text).digest())
    return out


def _not_on_base(repo: Path, commits: list[str]) -> set[str]:
    """Those of `commits` that the base branch does not have; none when git cannot
    tell (no such branch here, an unreadable config)."""
    try:
        base: str = str(ledger.read_config(repo).get("base", "main"))
    except ledger.LedgerError:
        return set()
    r = ledger._git(repo, [
        "log", "--no-show-signature", "--format=%H", *commits, f"^{base}", "--",
    ]) if commits else None  # fmt: skip
    if r is None or r.returncode != 0:
        return set()
    full: list[str] = r.stdout.decode("ascii", "replace").split()
    starts: set[str] = {h[:n] for n in {len(c) for c in commits} for h in full}
    return {c for c in commits if c.lower() in starts}


def _held_later(
    repo: Path, done: list[tuple[str, list[bytes]]]
) -> dict[tuple[str, bytes], str]:
    """(commit, change) -> the later commit in `done` that has the same change, when
    the base branch does not have the commit and neither of the two comes after the
    other in git: what a rebase leaves. A commit on the base is work that landed; on
    one line of history the work was undone and done again: not in here. Asks git once
    for two commits, and not for what follows from an answer it has."""
    old: set[str] = _not_on_base(repo, [c for c, _ in done])
    out: dict[tuple[str, bytes], str] = {}
    holders: dict[bytes, list[str]] = {}  # those that show the change, next one first
    after: dict[str, set[str]] = {c: set() for c, _ in done}  # c -> known descendants
    apart: dict[tuple[str, str], bool] = {}
    for commit, changes in reversed(done):
        for change in changes:
            holders.setdefault(change, [])
            for later in holders[change] if commit in old else ():
                pair: tuple[str, str] = (commit, later)
                if later not in after[commit] and pair not in apart:
                    r = ledger._git(repo, [
                        "log", "--no-show-signature", "--left-right", "--format=%m",
                        f"{commit}...{later}", "--",
                    ])  # fmt: skip
                    sides: set[bytes] = (
                        set(r.stdout.split()) if r and r.returncode == 0 else set()
                    )
                    apart[pair] = len(sides) == 2  # each has commits the other lacks
                    if sides == {b">"}:
                        after[commit] |= {later, *after[later]}
                if apart.get(pair):
                    out[commit, change] = later
                    break
            else:
                holders[change].insert(0, commit)
    return out


def _diff_payload(repo: Path, query: str) -> tuple[int, dict[str, object]]:
    ids: list[str] = parse_qs(query, keep_blank_values=True).get("id", [])
    if len(ids) != 1 or not re.fullmatch(r"[A-Z]+-[0-9]+", ids[0]):
        return 400, {"error": "expected one entry id"}
    entry_id: str = ids[0]
    entry: ledger.Entry | None = ledger.load(repo).get(entry_id)
    if entry is None:
        return 404, {"error": f"no such entry {entry_id}"}

    files: list[dict[str, object]] = []
    missing: list[str] = []
    note: str = ledger._git_skip(repo)
    data: dict[str, object] = {
        "id": entry_id, "source": "none", "files": files, "missing": missing,
        "note": note,
    }
    if note:
        return 200, data

    skipped: dict[str, None] = {}  # recorded paths git cannot use (DB-108 F4, F7)
    notes: list[str] = []
    used: int = 0

    def fits(blocks: list[dict[str, object]]) -> bool:
        """Add `blocks` while the answer stays within DIFF_TOTAL_BYTES; False at
        the first that does not fit: it and all later changes are left out."""
        nonlocal used
        for b in blocks:
            size: int = len(str(b["patch"]).encode("utf-8"))
            if used + size > DIFF_TOTAL_BYTES:
                notes.append(
                    f"diff cut: more changes than {DIFF_TOTAL_BYTES} bytes; "
                    f"{len(files)} files shown"
                )
                return False
            used += size
            files.append(b)
        return True

    if entry.commits:
        data["source"] = "commits"
        done: list[tuple[str, list[bytes]]] = []  # commit, change of each block
        blocks: list[list[dict[str, object]]] = []
        for commit in entry.commits:
            if not ledger.HASH_RE.fullmatch(commit):
                missing.append(commit)
                continue
            selected: list[dict[str, object]] = [
                f for f in entry.files if f["commit"] == commit
            ] or entry.files
            paths: list[str] = _diff_paths(selected, skipped)
            if selected and not paths:
                continue  # an unusable recorded path must not select the whole commit
            args: list[str] = [
                "show", "--format=", "--patch", "--diff-merges=first-parent",
                *DIFF_OPTIONS, commit, "--", *paths,
            ]
            result = ledger._git(repo, args)
            if result is None or result.returncode != 0:
                missing.append(commit)
            else:
                done.append((commit, _diff_changes(result.stdout)))
                blocks.append(_diff_blocks(result.stdout, commit))
        again: dict[tuple[str, bytes], str] = _held_later(repo, done)
        once: list[list[dict[str, object]]] = [
            [b for b, x in zip(found, changes) if (commit, x) not in again]
            for (commit, changes), found in zip(done, blocks)
        ]
        if again and sum(
            len(str(b["patch"]).encode("utf-8")) for found in once for b in found
        ) > DIFF_TOTAL_BYTES:  # fmt: skip
            again, once = {}, blocks  # the later commit may be behind the cut
        for found in once:
            if not fits(found):
                break
        if again:  # in the entry's order: it was filled from the last commit on
            old: list[str] = list(dict.fromkeys(c for c, _ in reversed(again)))
            new: list[str] = list(dict.fromkeys(reversed(again.values())))
            notes.append(
                f"{', '.join(old)} left out where {', '.join(new)} "
                f"hold{'s' * (len(new) == 1)} the same change (rebased)"
            )
    elif entry.branch:
        branch: str = entry.branch
        ref: str = f"refs/heads/{branch}"
        exists = (
            ledger._git(repo, ["rev-parse", "--verify", "--quiet", ref])
            if ledger.GITNAME_RE.fullmatch(branch) else None
        )
        if exists is None or exists.returncode != 0:
            data["note"] = f"branch {branch} not found"
            return 200, data
        base: str = str(ledger.read_config(repo).get("base", "main"))
        data["source"] = "branch"
        paths = _diff_paths(entry.files, skipped)
        if paths or not entry.files:
            result = ledger._git(
                repo, ["diff", *DIFF_OPTIONS, f"{base}...{ref}", "--", *paths]
            )
            if result is None or result.returncode != 0:  # DB-108 F3
                notes.append(f"git cannot diff {base}...{branch}")
            else:
                fits(_diff_blocks(result.stdout, ""))
    if skipped:
        notes.insert(0, "skipped recorded paths git cannot use: " + ", ".join(skipped))
    data["note"] = "; ".join(notes)
    return 200, data


def make_handler(repo: Path, dist: Path) -> type[BaseHTTPRequestHandler]:
    root: Path = dist.resolve()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def handle_one_request(self) -> None:
            """A client that hangs up early (a probing second rk ui) is not an
            error on any path, send_error's 403 / 404 / 405 included."""
            try:
                super().handle_one_request()
            except OSError as e:
                if not (isinstance(e, ConnectionError) or e.errno in HANGUP_ERRNOS):
                    raise  # e.g. a failing file read is not a hang-up
                self.close_connection = True

        def send_error(
            self, code: int, message: str | None = None, explain: str | None = None
        ) -> None:
            """Takes in the body of the refused request first: Windows cuts a
            connection closed on unread data, and the answer is lost with it."""
            headers: Message | None = getattr(self, "headers", None)  # a bad first line
            size: str = headers.get("Content-Length", "") if headers else ""
            if re.fullmatch(r"[0-9]{1,5}", size) and int(size) <= BODY_MAX:
                self.connection.settimeout(1)  # one that never comes
                with contextlib.suppress(OSError):
                    self.rfile.read(int(size))
            super().send_error(code, message, explain)

        def _send(
            self, code: int, ctype: str, body: bytes,
            extra: tuple[tuple[str, str], ...] = (),
        ) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: object) -> None:
            body: bytes = json.dumps(obj).encode()
            self._send(code, "application/json; charset=utf-8", body)

        def _host_ok(self) -> bool:
            """Host is 127.0.0.1:<port> or localhost:<port>: blocks DNS rebinding."""
            port: int = self.connection.getsockname()[1]
            ok: bool = self.headers.get("Host") in (
                f"127.0.0.1:{port}",
                f"localhost:{port}",
            )
            if not ok:
                self.send_error(403, "bad Host header")
            return ok

        def do_GET(self) -> None:
            if not self._host_ok():
                return
            path, _, query = self.path.split("#", 1)[0].partition("?")
            site: str = self.headers.get("Sec-Fetch-Site", "none")
            if (path.startswith("/api/") or path in ("/story", "/trace")) and (
                site not in ("same-origin", "none")
            ):
                # DB-108 F6: another site's page must not make git run (no-cors);
                # /story and /trace lead to views that ask for the same data
                self.send_error(403, "cross-site request")
                return
            if path in ("/story", "/trace"):
                self._to_view(path, query)
                return
            if path in ("/api/ledger", "/api/diff", "/api/notes", "/api/story",
                        "/api/thread", "/api/trace", "/api/find", "/api/head"):
                try:
                    if path == "/api/head":
                        code, data = 200, head(repo)
                    elif path == "/api/diff":
                        code, data = _diff_payload(repo, query)
                    elif path == "/api/notes":
                        code, data = 200, notes.payload(repo)
                    elif path == "/api/story":
                        code, data = _story_data(repo, query)
                    elif path == "/api/thread":
                        code, data = _thread_data(repo, query)
                    elif path == "/api/trace":
                        code, data = _trace_data(repo, query)
                    elif path == "/api/find":
                        code, data = _find_data(repo, query)
                    else:
                        code, data = 200, payload(repo)
                except ledger.LedgerError as e:
                    self._json(500, {"error": str(e)})
                    return
                except Exception as e:  # e.g. a non-UTF-8 pm/kinds file
                    self._json(500, {"error": f"{type(e).__name__}: {e}"})
                    return
                self._json(code, data)
                return
            rel: str = unquote(path).lstrip("/") or "index.html"
            if Path(rel).anchor:  # Windows: \\host\share\x would ask that host
                self.send_error(404)
                return
            try:
                target: Path = (root / rel).resolve()
                ok: bool = target.is_file() and target.is_relative_to(root)
            except (OSError, ValueError):  # e.g. an embedded NUL byte
                ok = False
            if not ok:
                self.send_error(404)
                return
            # pyrefly: ignore[unbound-name] -- ok is true only when target is set
            guess: str | None = BUNDLE_TYPES.get(target.suffix.lower()) or (
                mimetypes.guess_type(target.name)[0]
            )
            ctype: str = guess or "application/octet-stream"
            self._send(200, ctype, target.read_bytes())

        def _to_view(self, path: str, query: str) -> None:
            """GET /story and /trace, once pages of their own: on to the view that
            tells the same, the overview (D-661) or the chart (T-546), which says
            when the root is unknown."""
            plain: str = "text/plain; charset=utf-8"
            view: str = "overview"
            if path == "/trace":
                try:
                    view = "trace?root=" + quote(_trace_query(query)[0], safe="")
                except ValueError as e:
                    self._send(400, plain, f"{e}\n".encode())
                    return
            self._send(302, plain, b"", (("Location", f"/#/{view}"),))

        def _not_allowed(self) -> None:
            if self._host_ok():
                self.send_error(405)

        do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _not_allowed

        def _guard(self, keys: dict[str, type]) -> dict[str, Any] | None:
            """WRITE-GUARD (a)-(f) in order; the first failure answers and gives
            None. Nothing under pm/ is opened before it passes."""
            if not self._host_ok():  # (a) 403
                return None
            h = self.headers
            if h.get("Origin") != f"http://{h.get('Host')}":  # (b)
                self.send_error(403, "bad Origin header")
                return None
            if h.get("Sec-Fetch-Site", "same-origin") != "same-origin":  # (c)
                self.send_error(403, "not a same-origin request")
                return None
            ctype: str = h.get("Content-Type", "").split(";")[0].strip().lower()
            if ctype != "application/json":  # (d)
                self.send_error(415, "want application/json")
                return None
            size: str = h.get("Content-Length", "")
            if "Transfer-Encoding" in h or not re.fullmatch(r"[0-9]+", size):  # (e)
                self.send_error(411, "want a Content-Length, no chunked body")
                return None
            if int(size) > BODY_MAX:
                self.send_error(413, f"body over {BODY_MAX} bytes")
                return None
            try:  # (f)
                body: object = json.loads(self.rfile.read(int(size)).decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError):  # crit2 m1
                body = None
            if not (
                isinstance(body, dict)
                and set(body) == set(keys)
                and all(isinstance(body[k], t) for k, t in keys.items())
            ):
                want: str = (
                    ", ".join(f"{k} ({t.__name__})" for k, t in keys.items())
                    or "no keys"
                )
                self._json(400, {"error": f"want a JSON object with exactly {want}"})
                return None
            return body

        def do_POST(self) -> None:
            path: str = self.path
            if path not in WRITE_ROUTES:
                self._not_allowed()
                return
            body: dict[str, Any] | None = self._guard(WRITE_ROUTES[path])
            if body is None:
                return
            data: dict[str, object]
            try:
                if path == "/api/visit":  # touches no file of the project
                    data = {"stored": _visit(repo)}
                else:
                    _write(repo, path, body)
                    data = notes.payload(repo)
            except notes.StoreError as e:  # R8: a store that does not parse
                self._json(500, {"error": str(e)})
                return
            except ledger.LedgerError as e:  # a refused value
                self._json(400, {"error": str(e)})
                return
            except Exception as e:  # e.g. pm/ not writable
                self._json(500, {"error": f"{type(e).__name__}: {e}"})
                return
            self._json(200, data)

    return Handler


def _taken(port: int) -> bool:
    """Something answers on 127.0.0.1:port. Catches a 0.0.0.0 listener, which
    SO_REUSEADDR lets a 127.0.0.1 bind shadow on macOS; SO_REUSEADDR itself stays
    on so a restart does not fail on the last run's TIME_WAIT sockets."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
    except (OSError, OverflowError, ValueError):
        return False
    return True


PROBE_BYTES: int = 1 << 20  # read at most this much of a holder's answer
PROBE_SECONDS: float = 2.0  # one deadline over connect and all reads


def _is_viewer_of(port: int, repo: Path) -> bool:
    """True if 127.0.0.1:port answers GET /api/ledger like a viewer of `repo`.

    The holder is untrusted and nothing it sends is kept: the answer must be a
    200 whose body starts with the exact bytes our own payload() would start
    with for this repo (`{"repo": "<str(repo)>"` then `,` or `}`). A raw socket,
    so no redirect is followed and the one deadline (PROBE_SECONDS, checked
    between reads, each waits at most for what is left of it) also covers a holder
    that drips header bytes. Any failure is False."""
    want: bytes = b'{"repo": ' + json.dumps(str(repo)).encode()
    req: bytes = (
        f"GET /api/ledger HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()
    )
    deadline: float = time.monotonic() + PROBE_SECONDS
    buf: bytearray = bytearray()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as s:
            s.sendall(req)
            while len(buf) < PROBE_BYTES:
                left: float = deadline - time.monotonic()
                if left <= 0:
                    return False
                s.settimeout(left)
                chunk: bytes = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
                end: int = buf.find(b"\r\n\r\n")
                if end >= 0 and len(buf) > end + 4 + len(want):
                    break
    except (OSError, OverflowError, ValueError):
        return False
    end = buf.find(b"\r\n\r\n")
    if end < 0 or not bytes(buf[:12]).startswith(b"HTTP/1."):
        return False
    if bytes(buf[8:13]) != b" 200 ":
        return False
    body: bytes = bytes(buf[end + 4 :])
    return body.startswith(want) and body[len(want) : len(want) + 1] in (b",", b"}")


def _port_taken_message(port: int, viewer: bool) -> str:
    """One of two texts built only from our own values, never the holder's. The
    second makes no claim about the holder: it also covers a slow or broken
    viewer of this repo and a path spelled differently."""
    if viewer:
        return (
            "error: a ledger viewer for this repo already runs at "
            f"http://127.0.0.1:{port}/; pick another --port for a second one"
        )
    return (
        f"error: 127.0.0.1:{port} is taken, and what holds it was not confirmed "
        "as this repo's ledger viewer; pick another --port"
    )


def _own_private_dir(d: Path) -> bool:
    """d is a real directory (no symlink) owned by us and not group or world
    writable."""
    try:
        st: os.stat_result = os.lstat(d)
    except OSError:
        return False
    if not stat.S_ISDIR(st.st_mode):
        return False
    if not hasattr(os, "getuid"):  # no uids or modes to check (Windows)
        return True
    return st.st_uid == os.getuid() and not st.st_mode & 0o022


def _state_dir_ok() -> bool:
    """STATE_DIR and its parent are own, private directories (see
    _own_private_dir; whoever can write the parent can swap STATE_DIR): only then
    are files in STATE_DIR written or trusted. The parent's parent (~/.cache) is
    not judged."""
    return _own_private_dir(STATE_DIR.parent) and _own_private_dir(STATE_DIR)


def _mkdir_private(d: Path) -> None:
    """Create d with mode 0700 whatever the umask; an existing d is left as is."""
    try:
        os.mkdir(d, 0o700)
    except FileExistsError:
        return
    os.chmod(d, 0o700)


def _write_in_state_dir(name: str, text: str) -> Path | None:
    """STATE_DIR/<name> = text (mode 0600): a temp file created exclusively and
    without following a symlink, in the same dir, then os.replace. A leftover at
    the temp name (a crash, a reused pid, a planted link) is unlinked first, not
    followed. The file holds os.fsencode(text), so a path the locale cannot encode
    is written as the file system has it. None if the dirs are not ours or private,
    or on any error; no temp file stays."""
    try:
        data: bytes = os.fsencode(text)  # before the create: nothing to clean up
        cache: Path = STATE_DIR.parent.parent  # ~/.cache: private if we create it
        cache.parent.mkdir(parents=True, exist_ok=True)
        _mkdir_private(cache)
        _mkdir_private(STATE_DIR.parent)
        _mkdir_private(STATE_DIR)
        if not _state_dir_ok():
            return None
        tmp: Path = STATE_DIR / f".{name}.{os.getpid()}.tmp"
        flags: int = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        tmp.unlink(missing_ok=True)  # first: on Windows O_EXCL follows a dangling link
        fd: int = os.open(tmp, flags, 0o600)
        final: Path = STATE_DIR / name
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, final)
        except OSError:
            tmp.unlink(missing_ok=True)  # ours: created O_EXCL above
            raise
    except (OSError, ValueError):
        return None
    return final


def _write_state(port: int, repo: Path) -> Path | None:
    """Write STATE_DIR/<port>.json ({"pid", "port", "repo"}) for --status and
    --statusline; None (the caller says so) if that fails. Also STATE_DIR/rk_path,
    the path of the rk.py beside this file, one line, so a status line command can
    find rk.py on any install; never removed, the next viewer start rewrites it;
    a failure there is silent."""
    final: Path | None = _write_in_state_dir(
        f"{port}.json",
        json.dumps({"pid": os.getpid(), "port": port, "repo": str(repo)}),
    )
    if final is not None:
        rk: Path = Path(__file__).resolve().with_name("rk.py")
        _write_in_state_dir(RK_PATH_FILE, f"{rk}\n")
    return final


def _pid_alive(pid: int) -> bool:
    if pid <= 0:  # os.kill(0, 0) would address a whole process group
        return False
    if sys.platform == "win32":  # os.kill terminates the process there
        return True  # ponytail: no liveness check on Windows; --status still probes
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True  # it exists, another user owns it
    except (OSError, OverflowError):
        return False
    return True


def _read_small(f: Path, most: int = STATE_BYTES) -> bytes | None:
    """Content of a regular file of at most `most` bytes, else None. A symlink is
    not followed and a FIFO or device is never read, so this cannot block."""
    flags: int = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    if not hasattr(os, "O_NOFOLLOW") and f.is_symlink():  # Windows
        return None
    try:
        fd: int = os.open(f, flags | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data: bytes = os.read(fd, most + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return data if len(data) <= most else None


def _valid_state(d: object, name: str) -> tuple[int, int, str] | None:
    """(port, pid, repo) if `d` is the content of the state file `name`: a dict
    with pid (1 to 2**31-1) and port (1 to 65535) as real ints (no bool) and a
    printable repo of 1 to MAX_REPO_CHARS chars, stored as <port>.json."""
    if not isinstance(d, dict):
        return None
    pid, port, repo = d.get("pid"), d.get("port"), d.get("repo")
    if type(pid) is not int or type(port) is not int or not isinstance(repo, str):
        return None
    if not (0 < pid < 2**31 and 0 < port < 65536 and name == f"{port}.json"):
        return None
    if not (0 < len(repo) <= MAX_REPO_CHARS and repo.isprintable()):
        return None
    return port, pid, repo


def _read_states(prune: bool) -> list[tuple[int, int, str]]:
    """(port, pid, repo) of every valid state file (see _valid_state) with a live
    pid, sorted by port. Nothing is read from a directory that is not ours and
    private. prune: delete the file of a dead pid (our own stale file). Nothing
    is probed here."""
    out: list[tuple[int, int, str]] = []
    if not _state_dir_ok():
        return out
    for f in STATE_DIR.glob("*.json"):
        raw: bytes | None = _read_small(f)
        try:
            d: object = None if raw is None else json.loads(raw)
        except (ValueError, RecursionError):
            continue
        valid: tuple[int, int, str] | None = _valid_state(d, f.name)
        if valid is None:
            continue
        port, pid, repo = valid
        if _pid_alive(pid):
            out.append((port, pid, repo))
        elif prune:
            try:
                f.unlink()
            except OSError:
                pass
    return sorted(out)


def _say(text: str) -> None:
    """Print to stdout; what the terminal cannot encode becomes "?" (DB-73)."""
    enc: str = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(enc, "replace").decode(enc), flush=True)


def _status() -> int:
    """One line per live viewer, `<port>  <repo>`, by port; else `no viewer runs`.
    Live: typed state file, live pid, and the port confirmed as a viewer of that
    repo (probed in parallel). The repo shown is the state file's, never the
    port holder's."""
    states: list[tuple[int, int, str]] = _read_states(prune=True)
    with ThreadPoolExecutor(max_workers=max(1, len(states))) as pool:
        ok: list[bool] = list(
            pool.map(
                _is_viewer_of, [s[0] for s in states], [Path(s[2]) for s in states]
            )
        )
    lines: list[str] = [f"{s[0]}  {s[2]}" for s, good in zip(states, ok) if good]
    _say("\n".join(lines) if lines else "no viewer runs")
    return 0


def _stdin_dir() -> Path | None:
    """workspace.current_dir or cwd of the JSON a status line command gets on
    stdin (Claude Code pipes it); None for a tty, no data, or anything else."""
    if sys.stdin is None or sys.stdin.isatty():
        return None
    raw: str | bytes
    try:
        fd: int = sys.stdin.fileno()
    except (OSError, ValueError):  # not a real file descriptor (a test double)
        raw = sys.stdin.read(1 << 20)
    else:
        got: list[bytes] = []

        def read() -> None:
            try:
                got.append(os.read(fd, 1 << 20))  # what is there; no wait for EOF
            except OSError:
                pass

        if sys.platform == "win32":  # select takes only sockets there
            t: threading.Thread = threading.Thread(target=read, daemon=True)
            t.start()
            t.join(0.5)
        else:
            try:
                if select.select([fd], [], [], 0.5)[0]:
                    read()
            except OSError:
                pass
        if not got:
            return None  # an open pipe nobody writes to: do not wait for it
        raw = got[0]
    try:
        data: object = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    ws: object = data.get("workspace")
    d: object = ws.get("current_dir") if isinstance(ws, dict) else None
    d = d or data.get("cwd")
    return Path(d) if isinstance(d, str) and d else None


def _statusline(repo_arg: Path | None) -> int:
    """Print `🔍rk:<port>` (lowest port, wrapped in an OSC 8 hyperlink to
    http://127.0.0.1:<port>/) if a state file of the repo here has a live pid,
    else nothing. For a status line script: no probe, no network, never an error
    text, exit 0 always."""
    try:
        start: Path = repo_arg or _stdin_dir() or Path.cwd()
        repo: Path = ledger.find_repo(start, explicit=repo_arg is not None)
        # ponytail: pid alive only, so a reused pid could show a stale port;
        # `--status` does the real check.
        ports: list[int] = [
            port for port, _pid, r in _read_states(prune=False) if r == str(repo)
        ]
        if ports:  # an OSC 8 terminal link to our own port; plain text elsewhere
            link: str = f"\x1b]8;;http://127.0.0.1:{ports[0]}/\x1b\\"
            print(f"{link}🔍rk:{ports[0]}\x1b]8;;\x1b\\", end="", flush=True)
    except Exception:  # a status line must stay quiet, whatever went wrong
        pass
    return 0


def _on_term(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt  # SIGTERM / SIGHUP end serve_forever like Ctrl-C


def main(argv: list[str]) -> int:
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk ui",
        description="Serve a browser view of pm/ledger.jsonl on 127.0.0.1. It opens "
        "on the overview: what waits for you, what happened since your last visit, "
        "what comes next, and how each stage came about and ended. In the project it "
        "writes only the viewer notes and the inbox, never the ledger.",
    )
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    p.add_argument(
        "--port",
        type=int,
        help=f"default: the first free port from {DEFAULT_PORT}, {PORT_TRIES} tried",
    )
    p.add_argument("--no-open", action="store_true", help="do not open a browser")
    p.add_argument(
        "--status", action="store_true", help="list running viewers and exit"
    )
    p.add_argument(
        "--statusline",
        action="store_true",
        help="print the status line segment for this repo's viewer, or nothing",
    )
    a: argparse.Namespace = p.parse_args(argv)
    if a.status:
        return _status()
    if a.statusline:
        return _statusline(a.repo)
    try:
        repo: Path = (
            ledger.find_repo(a.repo, explicit=True)
            if a.repo
            else ledger.find_repo(Path.cwd())
        )
    except ledger.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if not (DIST / "index.html").is_file():
        print(
            f"error: no built bundle in {DIST}; run: cd {DIST.parent} && npm ci && "
            "npm run build",
            file=sys.stderr,
        )
        return 1
    explicit: bool = a.port is not None  # an explicit port means that port
    ports: list[int] = (
        [a.port] if explicit else [DEFAULT_PORT + i for i in range(PORT_TRIES)]
    )
    # check and probe all ports at once: about one deadline, not one per port
    with ThreadPoolExecutor(max_workers=len(ports)) as pool:
        taken: list[int] = [q for q, t in zip(ports, pool.map(_taken, ports)) if t]
        found: list[bool] = list(pool.map(_is_viewer_of, taken, [repo] * len(taken)))
    viewers: list[int] = [q for q, ok in zip(taken, found) if ok]
    if viewers or (explicit and taken):  # never a second viewer by accident
        shown: int = viewers[0] if viewers else taken[0]  # ports ascend
        print(_port_taken_message(shown, bool(viewers)), file=sys.stderr)
        return 1
    server: ThreadingHTTPServer | None = None
    for port in ports:
        if port in taken:
            continue
        try:
            server = ThreadingHTTPServer(
                ("127.0.0.1", port), make_handler(repo, DIST)
            )
            break
        except (OSError, OverflowError) as e:
            if not (isinstance(e, OSError) and e.errno == errno.EADDRINUSE):
                why: str = (e.strerror if isinstance(e, OSError) else None) or str(e)
                print(
                    f"error: cannot listen on 127.0.0.1:{port}: {why}; "
                    "pick another --port",
                    file=sys.stderr,
                )
                return 1
            if explicit:  # taken after all (e.g. bound, not listening): say so
                print(
                    _port_taken_message(port, _is_viewer_of(port, repo)),
                    file=sys.stderr,
                )
                return 1
            # ponytail: lost a race for this port; go on to the next free one with
            # no new probe round, so a viewer of this repo that won it is not seen.
    if server is None:
        print(
            f"error: 127.0.0.1:{ports[0]} to {ports[-1]} are all taken; "
            "pick a --port",
            file=sys.stderr,
        )
        return 1
    url: str = f"http://127.0.0.1:{server.server_port}/"
    # SIGTERM (a stopped background task) and SIGHUP (a closed terminal) end
    # serve_forever like Ctrl-C; installed before the state file exists
    sigs: list[int] = [signal.SIGTERM]
    if hasattr(signal, "SIGHUP"):
        sigs.append(signal.SIGHUP)
    old: dict[int, Any] = {s: signal.signal(s, _on_term) for s in sigs}
    state: Path | None = None
    held: set[int | signal.Signals] | None = None
    try:
        # a stop signal or Ctrl-C waits while the state files are written, so it
        # ends the viewer only once `state` is set and finally removes the file
        # (DB-224);
        # main is the only thread yet, so its mask holds the signal for the process
        if hasattr(signal, "pthread_sigmask"):  # not on Windows
            held = signal.pthread_sigmask(signal.SIG_BLOCK, [*sigs, signal.SIGINT])
        try:
            state = _write_state(server.server_port, repo)
        finally:
            if held is not None:  # a held signal raises KeyboardInterrupt here
                signal.pthread_sigmask(signal.SIG_SETMASK, held)
        # what the terminal cannot encode in the repo path becomes "?" (DB-73)
        _say(f"rk ui: {repo} at {url}")
        if state is None:  # after the first line, which is the one that is read
            print(
                f"warning: cannot write a state file in {STATE_DIR}; --status "
                "and --statusline will not list this viewer",
                file=sys.stderr,
            )
        if not a.no_open:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for s, h in old.items():
            signal.signal(s, signal.SIG_DFL if h is None else h)
        server.server_close()
        if state is not None:
            try:
                state.unlink()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
