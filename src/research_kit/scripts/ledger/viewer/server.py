#!/usr/bin/env python3
"""Local browser for pm/ledger.jsonl (rk ui): reads the ledger, writes only
the viewer notes and the inbox (DF-3).

Serves GET /api/ledger (the whole ledger, read fresh per request), GET /api/diff
(read-only git for a recorded entry), GET /api/notes (notes and inbox items),
GET /api/head (a change probe the open viewer polls),
GET /api/story (the project's evolution stage by stage, story.py, from the
derived index: the status page the viewer opens on), GET /api/thread (one stage's
decisions, their work and the proof), GET /api/trace (what led to an entry and what
came of it), and the built frontend bundle in ../ui/dist on 127.0.0.1. The old pages
/story and /trace lead to the status page and to the trace's chart.
Writes go through notes.py only: POST /api/notes/add, /api/notes/edit,
/api/notes/remove, /api/inbox/add and /api/inbox/withdraw, each behind
WRITE-GUARD (`_guard`): own Host and Origin, a same-origin fetch, a small JSON
body. POST /api/visit, behind the same guard, stores when the status page was
last open, in STATE_DIR. Never writes the ledger or STATUS.md, except for the repair of
a number that two computers used (`core.store.mended`, as every rk command that reads
the ledger).

GET_ROUTES and POST_ROUTES are the tables of addresses: a new one is a line there and a
function that gives the data. `Handler` checks each request and sends the answers.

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
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import FrameType, ModuleType
from typing import Any
from urllib.parse import parse_qs, quote, unquote

# started as a file, not as the installed command: Python then does not know the
# package this file is in. It is made known here, sys.path stays as it was
if not __package__:
    _kit: ModuleType = ModuleType("research_kit")
    _kit.__path__ = [str(Path(__file__).resolve().parents[3])]
    sys.modules.setdefault("research_kit", _kit)

from research_kit.scripts import constants, ledger
from research_kit.scripts.ledger import core, git, search, show, story, viewer

DIST: Path = Path(__file__).resolve().parents[3] / "ui" / "dist"
# One <port>.json per running viewer, for --status and --statusline.
STATE_DIR: Path = Path.home() / ".cache" / "research-kit" / "ui"
RK_PATH_FILE: str = "rk_path"  # in STATE_DIR: absolute path of rk.py, one line
STATE_BYTES: int = 1 << 16  # a state file is a few hundred bytes; read at most this
MAX_REPO_CHARS: int = 4096  # longest repo path --status will print
DEFAULT_PORT: int = 8765  # first port tried when no --port is given
PORT_TRIES: int = 10  # ports tried from DEFAULT_PORT upward without --port

Data = dict[str, Any]  # an answer, or the body of a POST
Answer = tuple[int, Data]  # HTTP status and data


# ---- what an address asks for -------------------------------------------------------

ENTRY_ID: re.Pattern[str] = re.compile(r"[A-Z]+-[0-9]+")


class BadQuery(ValueError):
    """A query that its address does not take (400); the text says what it wants."""


def _query(query: str) -> dict[str, list[str]]:
    """The values of each key; a key without a value has an empty one."""
    return parse_qs(query, keep_blank_values=True)


def _one(
    q: dict[str, list[str]],
    key: str,
    fits: Callable[[str], object],
    want: str,
    needed: bool = False,
) -> str:
    """The value of `key`, "" when it was not given. BadQuery with `want` when it was
    given twice, does not fit, or is `needed` and missing."""
    values: list[str] = q.get(key, [])
    if len(values) > 1 or (needed and not values) or not all(map(fits, values)):
        raise BadQuery(want)
    return values[0] if values else ""


def _is_day(text: str) -> bool:
    """Whether `text` is a day of the calendar, written YYYY-MM-DD."""
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) is not None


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


# ---- the ledger ---------------------------------------------------------------------


def _read(repo: Path) -> tuple[list[tuple[int, dict[str, object]]], dict[str, Any]]:
    """Events and folded state (values are core.model.Entry)."""
    events: list[tuple[int, dict[str, object]]] = core.store.read_events(repo)
    return events, core.model.fold(events)


def _meta(ev: dict[str, object]) -> dict[str, object]:
    """kit, sid, rules of a ledger event; a key of the wrong type is left out."""
    out: dict[str, object] = {
        k: ev[k] for k in ("kit", "sid") if isinstance(ev.get(k), str)
    }
    r: object = ev.get("rules")
    if isinstance(r, dict) and all(isinstance(v, str) for v in r.values()):
        out["rules"] = r
    return out


def payload(repo: Path) -> dict[str, object]:
    """The whole ledger as JSON-ready data: entries, raw events, known types, and
    the plan (planned stage ids in queue order, `~NN` forecast), both from the kit."""
    try:
        events, state = _read(repo)
    except core.model.LedgerError:
        # ponytail: a reader can catch a half-written last line; one retry, no
        # shared lock with writers. Add a lock if retries show up as 500s.
        time.sleep(0.05)
        events, state = _read(repo)
    return {
        "repo": str(repo),  # first key on purpose: the port probe reads a prefix
        # shown: the status to display (D-56); the shape is the core's (DB-119)
        "entries": [show.views.entry_json(state, e) for e in state.values()],
        "events": [
            {
                "line": n,
                **{k: ev.get(k) for k in ("ts", "who", "ev", "id", "f")},
                **_meta(ev),
            }
            for n, ev in events
        ],
        "types": core.model.known_types(repo),
        "plan": {
            "queue": [e.id for e in core.status.plan_queue(state)],
            "forecast": core.status.plan_forecast(state),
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
    """/api/head (B1): a few stat calls the open viewer polls, so it fetches
    /api/ledger or /api/notes again only when what they read has changed."""
    kinds: Path = repo / "pm" / "kinds"
    lp: list[Path] = [repo / ledger.constants.LEDGER_REL]
    lp += sorted(kinds.glob("*.md")) if kinds.is_dir() else []
    return {
        "ledger": _stamp(lp),
        "notes": _stamp([repo / constants.NOTES_REL, repo / constants.INBOX_REL]),
    }


# ---- story, thread, trace, find -----------------------------------------------------

# searches by meaning in turn: ten at once took 6 s, ten in a row take 1 s
FIND_LOCK: threading.Lock = threading.Lock()


def _story_data(repo: Path, query: str) -> Answer:
    """/api/story: `?stage=S-n` (one stage), `?since=YYYY-MM-DD` and
    `?visit=<ISO time or nothing>` (the visit an open page was loaded with, in place of
    the stored one), each at most once. Reads the derived index (search.index.index_dir:
    pm/.index, made on first use). story.py and search/index.py load on first use, so a
    viewer without them still serves everything else."""
    q: dict[str, list[str]] = _query(query)
    stage: str = _one(q, "stage", ENTRY_ID.fullmatch, "expected one stage id")
    since: str = _one(q, "since", _is_day, "expected since=YYYY-MM-DD")
    visit: str = _one(
        q, "visit", lambda v: not v or _moment(v),
        "expected visit=<ISO time with its zone>",
    )
    if "visit" not in q:
        visit = story.story.last_visit(repo, STATE_DIR)
    had: frozenset[str] | None = story.story.lines_then(repo, STATE_DIR, visit)
    data: Data = {}
    for attempt in (0, 1):
        with contextlib.closing(search.index.open_index(repo)) as con:
            try:
                data = story.story.build(
                    con, stage, since, repo=repo, visit=visit, had=had
                )
                break
            except core.model.LedgerError:
                if attempt:
                    raise
                time.sleep(0.05)  # a half-written last line, as in payload()
    if stage and not data["stages"]:
        return 404, {"error": f"no such stage {stage}"}
    return 200, data


def _thread_data(repo: Path, query: str) -> Answer:
    """/api/thread: `?stage=S-n`, or `?stage=` for what stands outside a stage: its
    decisions, their work and the proof (story.story.thread; may run git)."""
    sid: str = _one(
        _query(query), "stage", lambda s: not s or ENTRY_ID.fullmatch(s),
        "expected one stage id, or stage= for outside a stage", needed=True,
    )
    with contextlib.closing(search.index.open_index(repo)) as con:
        if sid and not con.execute(
            "SELECT 1 FROM entries WHERE id = ? AND type = 'stage'", (sid,)
        ).fetchone():
            return 404, {"error": f"no such stage {sid}"}
        return 200, story.story.thread(con, repo, sid)


def _trace_query(query: str) -> tuple[str, int, str]:
    """Root, depth and side of a trace: `?root=<what rk trace takes>`, `?id=<ID>` or
    `?path=<PATH>` (exactly one), optional `depth` (1 to 6, default 2) and `side` (up,
    down, both). BadQuery says what else was expected."""
    q: dict[str, list[str]] = _query(query)
    roots: list[str] = [x for key in ("id", "path", "root") for x in q.get(key, [])]
    if len(roots) != 1:
        raise BadQuery("expected one of root, id or path")
    root: str = roots[0]
    if "id" in q and not re.fullmatch(r"[A-Z]{1,3}-[1-9][0-9]*", root):
        raise BadQuery("expected one entry id")
    if not root.strip() or len(root) > 500 or "\x00" in root:
        raise BadQuery("expected one path")
    depth: str = _one(
        q, "depth", re.compile(r"[1-6]").fullmatch, "expected depth 1 to 6"
    )
    side: str = _one(
        q, "side", ("up", "down", "both").__contains__, "expected side up, down or both"
    )
    return root, int(depth or 2), side or "both"


def _trace_data(repo: Path, query: str) -> Answer:
    """/api/trace (_trace_query): the lineage of story.trace.trace."""
    root, depth, side = _trace_query(query)
    with contextlib.closing(search.index.open_index(repo)) as con:
        try:
            return 200, story.trace.trace(con, root, depth, side, repo=repo)
        except KeyError:
            return 404, {"error": f"no such entry {root}"}


def _find_data(repo: Path, query: str) -> Answer:
    """/api/find: `?q=<words>&limit=<1..100>` answers with what `rk find --json`
    prints (lookup.py is the one implementation of the lookup)."""
    q: dict[str, list[str]] = _query(query)
    text: str = _one(
        q, "q", lambda x: x.strip() and len(x) <= 200 and "\x00" not in x,
        "expected one q (1 to 200 characters)", needed=True,
    )
    limit: str = _one(
        q, "limit", lambda x: re.fullmatch(r"[0-9]{1,3}", x) and 1 <= int(x) <= 100,
        "expected limit 1 to 100",
    )
    try:  # DB-132: returned, not printed: stdout is process-wide, a lock is not
        with FIND_LOCK:
            return 200, search.lookup.find_data(
                repo, " ".join(text.split()), int(limit or 10)
            )
    except search.lookup.RecallError as e:
        return 500, {"error": str(e) or "find failed"}


# ---- the user's visits --------------------------------------------------------------

VISIT_LOCK: threading.Lock = threading.Lock()  # two tabs that post at once
VISITS_KEPT: int = 100  # visits whose lines are known: for a page that stays open
# ponytail: at 8 bytes a ledger line half a million lines fit; beyond that only the
# times are kept and decide. Drop the lines of the oldest visit if a ledger gets there.
VISIT_BYTES: int = 1 << 22


def _visits(name: str) -> Data:
    """The visit file `name` of STATE_DIR. A broken file counts as no earlier visit; in
    an older one, or when they are broken, `lines` and `had` are empty."""
    try:
        old: object = json.loads(_read_small(STATE_DIR / name, VISIT_BYTES) or b"{}")
    except (ValueError, RecursionError):
        old = {}
    was: Data = old if isinstance(old, dict) else {}
    text, had = was.get("lines"), was.get("had")
    if (
        isinstance(text, str)
        and len(text) % constants.LINE_KEY == 0
        and isinstance(had, dict)
    ):
        return was
    return {**was, "lines": "", "had": {}}


def _lines_now(repo: Path, text: str) -> str:
    """`text`, the line keys known so far, and behind them those that are new in the
    ledger, each once."""
    n: int = constants.LINE_KEY
    try:
        keys: list[str] = story.story.line_keys(repo)
    except OSError:  # no ledger to read just now
        keys = []
    known: list[str] = [text[k : k + n] for k in range(0, len(text), n)]
    return "".join(dict.fromkeys([*known, *keys]))


def _visit(repo: Path) -> bool:
    """/api/visit: the user has the status page open now. Per computer and project
    STATE_DIR keeps `last`, the newest such moment, and `before`, where "since your
    last visit" starts: the old `last` once that visit is over
    (story.story.visit_over), so a reload or a page left open moves nothing. Beside the
    times stand the ledger's lines, since those of a second computer come later than
    they are dated: `lines` all of them in the order in which they came, `had` how many
    there were at each visit (story.story.lines_then). Whether it could be stored."""
    name: str = story.story.visit_name(repo)
    with VISIT_LOCK:
        was: Data = _visits(name)
        had: dict[str, Any] = was["had"]
        now: datetime.datetime = datetime.datetime.now().astimezone()
        before: object = was.get("before")
        if _moment(was.get("last")) and story.story.visit_over(was, now):
            before = was["last"]
        else:
            had.pop(str(was.get("last")), None)  # the same visit goes on
        text: str = _lines_now(repo, was["lines"])
        stamp: str = now.isoformat(timespec="seconds")
        count: int = len(text) // constants.LINE_KEY
        had = dict([*had.items(), (stamp, count)][-VISITS_KEPT:])
        if len(text) + 100 * VISITS_KEPT > VISIT_BYTES:
            text, had = "", {}
        return _write_in_state_dir(name, json.dumps({
            "before": before if _moment(before) else "", "last": stamp,
            "had": had, "lines": text,
        })) is not None


# ---- what git shows of an entry -----------------------------------------------------

DIFF_BLOCK_BYTES: int = 100_000
# all blocks of one /api/diff answer (DB-108 F5); git's own output is still read
# whole per commit (git.reading._git captures it)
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
Block = dict[str, object]  # the diff of one file, as the viewer gets it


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
    start, mark, hunks = block.partition(b"\n@@")
    start = re.sub(
        rb'"((?:[^"\\\n]|\\.)*)"',
        lambda m: re.sub(rb"\\([0-7]{3}|.)", _unescape, m[1]),
        start,
    )
    return start + mark + hunks


def _diff_blocks(raw: bytes, commit: str) -> list[Block]:
    """One block per file of git's output, its paths unquoted (`_unquote_head`), each
    cut at DIFF_BLOCK_BYTES on a character boundary: its UTF-8 form never exceeds
    the cap (DB-108 cap edge)."""
    blocks: list[Block] = []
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


def _size(block: Block) -> int:
    """The bytes of a block that count for DIFF_TOTAL_BYTES."""
    return len(str(block["patch"]).encode("utf-8"))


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


def _base(repo: Path) -> str:
    """The branch that work lands on."""
    return str(core.config.read_config(repo).get("base", "main"))


def _not_on_base(repo: Path, commits: list[str]) -> set[str]:
    """Those of `commits` that the base branch does not have; none when git cannot
    tell (no such branch here, an unreadable config)."""
    try:
        base: str = _base(repo)
    except core.model.LedgerError:
        return set()
    r = git.reading._git(repo, [
        "log", "--no-show-signature", "--format=%H", *commits, f"^{base}", "--",
    ]) if commits else None  # fmt: skip
    if r is None or r.returncode != 0:
        return set()
    full: list[str] = r.stdout.decode("ascii", "replace").split()
    starts: set[str] = {h[:n] for n in {len(c) for c in commits} for h in full}
    return {c for c in commits if c.lower() in starts}


def _sides(repo: Path, commit: str, later: str) -> set[bytes]:
    """Which of the two has commits that the other lacks: b"<" the first, b">" the
    second. Empty when git cannot tell."""
    r = git.reading._git(repo, [
        "log", "--no-show-signature", "--left-right", "--format=%m",
        f"{commit}...{later}", "--",
    ])  # fmt: skip
    return set(r.stdout.split()) if r and r.returncode == 0 else set()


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
                    sides: set[bytes] = _sides(repo, commit, later)
                    apart[pair] = len(sides) == 2  # each has commits the other lacks
                    if sides == {b">"}:
                        after[commit] |= {later, *after[later]}
                if apart.get(pair):
                    out[commit, change] = later
                    break
            else:
                holders[change].insert(0, commit)
    return out


def _rebased(again: dict[tuple[str, bytes], str]) -> str:
    """The note on the changes that `_held_later` found, in the entry's order: `again`
    was filled from the last commit on."""
    old: list[str] = list(dict.fromkeys(c for c, _ in reversed(again)))
    new: list[str] = list(dict.fromkeys(reversed(again.values())))
    return (
        f"{', '.join(old)} left out where {', '.join(new)} "
        f"hold{'s' * (len(new) == 1)} the same change (rebased)"
    )


class _Diff:
    """What git shows of the commits of an entry, or of its branch when it has none."""

    def __init__(self, repo: Path, entry: core.model.Entry) -> None:
        """Asks git for all of it, but where git cannot be used at all."""
        self.repo: Path = repo
        self.entry: core.model.Entry = entry
        self.source: str = "none"
        self.files: list[Block] = []
        self.missing: list[str] = []  # commits git does not have
        self.skipped: dict[str, None] = {}  # paths git cannot use (DB-108 F4, F7)
        self.notes: list[str] = []
        if note := git.reading._git_skip(repo):
            self.notes.append(note)
        elif entry.commits:
            self._read_commits()
        elif entry.branch:
            self._read_branch(entry.branch)

    def data(self) -> Data:
        """The answer of /api/diff."""
        if self.skipped:
            self.notes.insert(
                0, "skipped recorded paths git cannot use: " + ", ".join(self.skipped)
            )
        return {
            "id": self.entry.id, "source": self.source, "files": self.files,
            "missing": self.missing, "note": "; ".join(self.notes),
        }

    def _read_commits(self) -> None:
        """The changes of each commit; one that a later commit has too is left out."""
        self.source = "commits"
        done: list[tuple[str, list[bytes]]] = []  # commit, change of each block
        blocks: list[list[Block]] = []
        for commit in self.entry.commits:
            raw: bytes | None = self._patch(commit)
            if raw is not None:
                done.append((commit, _diff_changes(raw)))
                blocks.append(_diff_blocks(raw, commit))
        every: list[Block] = [b for found in blocks for b in found]
        again: dict[tuple[str, bytes], str] = _held_later(self.repo, done)
        once: list[Block] = [
            b
            for (commit, changes), found in zip(done, blocks)
            for b, change in zip(found, changes)
            if (commit, change) not in again
        ]
        if again and sum(map(_size, once)) > DIFF_TOTAL_BYTES:
            again, once = {}, every  # the later commit may be behind the cut
        self._add(once)
        if again:
            self.notes.append(_rebased(again))

    def _patch(self, commit: str) -> bytes | None:
        """What git shows of `commit` in the recorded files; None when it does not have
        the commit (then `missing` names it) or can use none of the paths."""
        if not ledger.constants.HASH_RE.fullmatch(commit):
            self.missing.append(commit)
            return None
        selected: list[dict[str, object]] = [
            f for f in self.entry.files if f["commit"] == commit
        ] or self.entry.files
        paths: list[str] = _diff_paths(selected, self.skipped)
        if selected and not paths:
            return None  # an unusable recorded path must not select the whole commit
        result = git.reading._git(self.repo, [
            "show", "--format=", "--patch", "--diff-merges=first-parent",
            *DIFF_OPTIONS, commit, "--", *paths,
        ])  # fmt: skip
        if result is None or result.returncode != 0:
            self.missing.append(commit)
            return None
        return result.stdout

    def _read_branch(self, branch: str) -> None:
        """The changes of `branch` since it left the base branch."""
        ref: str = f"refs/heads/{branch}"
        exists = (
            git.reading._git(self.repo, ["rev-parse", "--verify", "--quiet", ref])
            if ledger.constants.GITNAME_RE.fullmatch(branch) else None
        )
        if exists is None or exists.returncode != 0:
            self.notes.append(f"branch {branch} not found")
            return
        base: str = _base(self.repo)
        self.source = "branch"
        paths: list[str] = _diff_paths(self.entry.files, self.skipped)
        if self.entry.files and not paths:
            return  # as in _patch: not the whole branch instead
        result = git.reading._git(
            self.repo, ["diff", *DIFF_OPTIONS, f"{base}...{ref}", "--", *paths]
        )
        if result is None or result.returncode != 0:  # DB-108 F3
            self.notes.append(f"git cannot diff {base}...{branch}")
        else:
            self._add(_diff_blocks(result.stdout, ""))

    def _add(self, blocks: list[Block]) -> None:
        """Adds `blocks` while the answer stays within DIFF_TOTAL_BYTES: the first that
        does not fit and all after it are left out, and a note says so."""
        used: int = 0
        for b in blocks:
            used += _size(b)
            if used > DIFF_TOTAL_BYTES:
                self.notes.append(
                    f"diff cut: more changes than {DIFF_TOTAL_BYTES} bytes; "
                    f"{len(self.files)} files shown"
                )
                return
            self.files.append(b)


def _diff_payload(repo: Path, query: str) -> Answer:
    """/api/diff: `?id=<ID>`, what git shows of that entry."""
    eid: str = _one(
        _query(query), "id", ENTRY_ID.fullmatch, "expected one entry id", needed=True
    )
    entry: core.model.Entry | None = core.store.load(repo).get(eid)
    if entry is None:
        return 404, {"error": f"no such entry {eid}"}
    return 200, _Diff(repo, entry).data()


# ---- the addresses ------------------------------------------------------------------

OLD_PAGES: tuple[str, ...] = ("/story", "/trace")  # once pages of their own
# address: its answer for the project and the query. The lambdas find their function at
# each request: a module loads when it is first used, a test puts another in its place
GET_ROUTES: dict[str, Callable[[Path, str], Answer]] = {
    "/api/ledger": lambda repo, query: (200, payload(repo)),
    "/api/head": lambda repo, query: (200, head(repo)),
    "/api/notes": lambda repo, query: (200, viewer.notes.payload(repo)),
    "/api/diff": lambda repo, query: _diff_payload(repo, query),
    "/api/story": _story_data,
    "/api/thread": _thread_data,
    "/api/trace": _trace_data,
    "/api/find": _find_data,
}


def _noted(write: Callable[[Path, Data], object]) -> Callable[[Path, Data], Data]:
    """`write`, a change through notes.py, answering with all notes and items after
    it. Every write of the viewer is by `user`."""

    def answer(repo: Path, b: Data) -> Data:
        """Writes `b`; the notes and items as they are now."""
        write(repo, b)
        return viewer.notes.payload(repo)

    return answer


# address: the exact keys and types of its body (WRITE-GUARD (f)), and its answer
POST_ROUTES: dict[str, tuple[dict[str, type], Callable[[Path, Data], Data]]] = {
    "/api/notes/add": (
        {"text": str, "links": list},
        _noted(lambda repo, b: viewer.notes.add_note(
            repo, constants.USER, b["text"], b["links"])),
    ),
    "/api/notes/edit": (  # an edit keeps the links
        {"id": str, "text": str},
        _noted(lambda repo, b: viewer.notes.edit_note(repo, b["id"], b["text"])),
    ),
    "/api/notes/remove": (
        {"id": str}, _noted(lambda repo, b: viewer.notes.remove_note(repo, b["id"]))
    ),
    "/api/inbox/add": (
        {"type": str, "title": str, "text": str, "links": list},
        _noted(lambda repo, b: viewer.notes.add_item(
            repo, constants.USER, b["type"], b["title"], b["text"], b["links"])),
    ),
    "/api/inbox/withdraw": (  # D-211
        {"id": str}, _noted(lambda repo, b: viewer.notes.withdraw_item(repo, b["id"]))
    ),
    # when the status page was last open; touches no file of the project
    "/api/visit": ({}, lambda repo, b: {"stored": _visit(repo)}),
}


# ---- the server ---------------------------------------------------------------------

BODY_MAX: int = 65536  # WRITE-GUARD (e): the largest POST body read
# Fixed types for what the bundle holds: on Windows mimetypes reads the registry,
# where .js is often text/plain, and a browser refuses that as a module script.
BUNDLE_TYPES: dict[str, str] = {
    ".html": "text/html", ".js": "text/javascript", ".css": "text/css",
    ".svg": "image/svg+xml", ".woff2": "font/woff2",
}
PLAIN: str = "text/plain; charset=utf-8"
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


class Handler(BaseHTTPRequestHandler):
    """Checks a request, finds its address in the tables and sends the answer."""

    project: Path  # the repo that is shown; make_handler sets both
    bundle: Path  # the folder of the built frontend, resolved

    # -- sending

    def log_message(self, format: str, *args: object) -> None:
        """Logs nothing: the terminal belongs to the user."""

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
        """Sends a whole answer, which no browser keeps; `extra`: more headers."""
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: object) -> None:
        """Sends `obj` as JSON."""
        self._send(code, "application/json; charset=utf-8", json.dumps(obj).encode())

    def _answer(self, ask: Callable[[], Answer], refused: int) -> None:
        """Sends what `ask` gives, or its error as JSON. `refused`: the status of a
        LedgerError, 500 for a ledger that cannot be read, 400 for a value that cannot
        be written."""
        try:
            code, data = ask()
        except BadQuery as e:
            code, data = 400, {"error": str(e)}
        except viewer.notes.StoreError as e:  # R8: a store that does not parse
            code, data = 500, {"error": str(e)}
        except core.model.LedgerError as e:
            code, data = refused, {"error": str(e)}
        except Exception as e:  # e.g. a non-UTF-8 pm/kinds file, pm/ not writable
            code, data = 500, {"error": f"{type(e).__name__}: {e}"}
        self._json(code, data)

    # -- checks

    def _host_ok(self) -> bool:
        """Host is 127.0.0.1:<port> or localhost:<port>: blocks DNS rebinding.
        Answers 403 when it is not."""
        port: int = self.connection.getsockname()[1]
        ok: bool = self.headers.get("Host") in (
            f"127.0.0.1:{port}",
            f"localhost:{port}",
        )
        if not ok:
            self.send_error(403, "bad Host header")
        return ok

    def _guard(self, keys: dict[str, type]) -> Data | None:
        """WRITE-GUARD (a)-(f) in order; the first failure answers and gives
        None. Nothing under pm/ is opened before it passes."""
        if not self._host_ok():  # (a) 403
            return None
        h = self.headers
        size: str = h.get("Content-Length", "")
        if h.get("Origin") != f"http://{h.get('Host')}":  # (b)
            self.send_error(403, "bad Origin header")
        elif h.get("Sec-Fetch-Site", "same-origin") != "same-origin":  # (c)
            self.send_error(403, "not a same-origin request")
        elif (
            h.get("Content-Type", "").split(";")[0].strip().lower()
            != "application/json"
        ):  # (d)
            self.send_error(415, "want application/json")
        elif "Transfer-Encoding" in h or not re.fullmatch(r"[0-9]+", size):  # (e)
            self.send_error(411, "want a Content-Length, no chunked body")
        elif int(size) > BODY_MAX:
            self.send_error(413, f"body over {BODY_MAX} bytes")
        else:
            return self._body(int(size), keys)  # (f)
        return None

    def _body(self, size: int, keys: dict[str, type]) -> Data | None:
        """The body, a JSON object with exactly `keys`; answers 400 to any other."""
        try:
            body: object = json.loads(self.rfile.read(size).decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):  # crit2 m1
            body = None
        if (
            isinstance(body, dict)
            and set(body) == set(keys)
            and all(isinstance(body[k], t) for k, t in keys.items())
        ):
            return body
        want: str = ", ".join(f"{k} ({t.__name__})" for k, t in keys.items())
        self._json(
            400, {"error": f"want a JSON object with exactly {want or 'no keys'}"}
        )
        return None

    # -- the methods

    def do_GET(self) -> None:
        """Data (GET_ROUTES), the way on from an old page, or a file of the bundle."""
        if not self._host_ok():
            return
        path, _, query = self.path.split("#", 1)[0].partition("?")
        site: str = self.headers.get("Sec-Fetch-Site", "none")
        asks_data: bool = path.startswith("/api/") or path in OLD_PAGES
        if asks_data and site not in ("same-origin", "none"):
            # DB-108 F6: another site's page must not make git run (no-cors);
            # /story and /trace lead to views that ask for the same data
            self.send_error(403, "cross-site request")
        elif path in OLD_PAGES:
            self._to_view(path, query)
        elif path in GET_ROUTES:
            self._answer(lambda: GET_ROUTES[path](self.project, query), refused=500)
        else:
            self._send_file(path)

    def do_POST(self) -> None:
        """A write (POST_ROUTES), once `_guard` has let it through."""
        if self.path not in POST_ROUTES:
            self._not_allowed()
            return
        keys, write = POST_ROUTES[self.path]
        body: Data | None = self._guard(keys)
        if body is not None:
            given: Data = body
            self._answer(lambda: (200, write(self.project, given)), refused=400)

    def _not_allowed(self) -> None:
        """Refuses a method, or a POST to an address that takes none."""
        if self._host_ok():
            self.send_error(405)

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _not_allowed

    def _to_view(self, path: str, query: str) -> None:
        """From an old page on to the view that tells the same, the status page (D-661)
        or the chart (T-546), which says when the root is unknown."""
        view: str = "overview"
        if path == "/trace":
            try:
                view = "trace?root=" + quote(_trace_query(query)[0], safe="")
            except BadQuery as e:
                self._send(400, PLAIN, f"{e}\n".encode())
                return
        self._send(302, PLAIN, b"", (("Location", f"/#/{view}"),))

    def _send_file(self, path: str) -> None:
        """Sends a file of the bundle, 404 when it has none at `path`."""
        file: Path | None = self._bundled(unquote(path).lstrip("/") or "index.html")
        if file is None:
            self.send_error(404)
            return
        ctype: str | None = (
            BUNDLE_TYPES.get(file.suffix.lower()) or mimetypes.guess_type(file.name)[0]
        )
        self._send(200, ctype or "application/octet-stream", file.read_bytes())

    def _bundled(self, rel: str) -> Path | None:
        """The file `rel` of the bundle; None for one that is not there or lies outside
        of it."""
        if Path(rel).anchor:  # Windows: \\host\share\x would ask that host
            return None
        try:
            file: Path = (self.bundle / rel).resolve()
            ok: bool = file.is_file() and file.is_relative_to(self.bundle)
        except (OSError, ValueError):  # e.g. an embedded NUL byte
            return None
        return file if ok else None


def make_handler(repo: Path, dist: Path) -> type[BaseHTTPRequestHandler]:
    """The handler that shows `repo` with the frontend bundle in `dist`."""

    class Bound(Handler):
        """Handler for this one project: the server makes one per connection."""

        project = repo
        bundle = dist.resolve()

    return Bound


# ---- who holds a port ---------------------------------------------------------------

PROBE_BYTES: int = 1 << 20  # read at most this much of a holder's answer
PROBE_SECONDS: float = 2.0  # one deadline over connect and all reads


def _taken(port: int) -> bool:
    """Something answers on 127.0.0.1:port. Catches a 0.0.0.0 listener, which
    SO_REUSEADDR lets a 127.0.0.1 bind shadow on macOS; SO_REUSEADDR itself stays
    on so a restart does not fail on the last run's TIME_WAIT sockets."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
    except (OSError, OverflowError, ValueError):
        return False
    return True


def _first_bytes(port: int, enough: int) -> bytes:
    """The start of what 127.0.0.1:port answers to GET /api/ledger, up to more than
    `enough` bytes of the body; b"" on any failure. A raw socket, so no redirect is
    followed and the one deadline (PROBE_SECONDS, checked between reads, each waits at
    most for what is left of it) also covers a holder that drips header bytes."""
    deadline: float = time.monotonic() + PROBE_SECONDS
    buf: bytearray = bytearray()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as s:
            s.sendall(
                f"GET /api/ledger HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()
            )
            while len(buf) < PROBE_BYTES:
                left: float = deadline - time.monotonic()
                if left <= 0:
                    return b""
                s.settimeout(left)
                chunk: bytes = s.recv(65536)
                buf += chunk
                end: int = buf.find(b"\r\n\r\n")
                if not chunk or (end >= 0 and len(buf) > end + 4 + enough):
                    break
    except (OSError, OverflowError, ValueError):
        return b""
    return bytes(buf)


def _is_viewer_of(port: int, repo: Path) -> bool:
    """True if 127.0.0.1:port answers GET /api/ledger like a viewer of `repo`.

    The holder is untrusted and nothing it sends is kept: the answer must be a
    200 whose body starts with the exact bytes our own payload() would start
    with for this repo (`{"repo": "<str(repo)>"` then `,` or `}`). Any failure is
    False."""
    want: bytes = b'{"repo": ' + json.dumps(str(repo)).encode()
    answer: bytes = _first_bytes(port, len(want))
    body: bytes = answer.partition(b"\r\n\r\n")[2]
    return (
        answer.startswith(b"HTTP/1.")
        and answer[8:13] == b" 200 "
        and body.startswith((want + b",", want + b"}"))
    )


def _port_taken_message(port: int, ours: bool) -> str:
    """One of two texts built only from our own values, never the holder's. The
    second makes no claim about the holder: it also covers a slow or broken
    viewer of this repo and a path spelled differently."""
    if ours:
        return (
            "a ledger viewer for this repo already runs at "
            f"http://127.0.0.1:{port}/; pick another --port for a second one"
        )
    return (
        f"127.0.0.1:{port} is taken, and what holds it was not confirmed "
        "as this repo's ledger viewer; pick another --port"
    )


# ---- the files in STATE_DIR ---------------------------------------------------------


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
        for d in (cache, STATE_DIR.parent, STATE_DIR):
            _mkdir_private(d)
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
    the path of rk.py, one line, so a status line command can
    find rk.py on any install; never removed, the next viewer start rewrites it;
    a failure there is silent."""
    final: Path | None = _write_in_state_dir(
        f"{port}.json",
        json.dumps({"pid": os.getpid(), "port": port, "repo": str(repo)}),
    )
    if final is not None:
        rk: Path = Path(__file__).resolve().parents[2] / "rk.py"
        _write_in_state_dir(RK_PATH_FILE, f"{rk}\n")
    return final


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


def _pid_alive(pid: int) -> bool:
    """Whether a process `pid` runs, whoever owns it; always true on Windows."""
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
        try:
            d: object = json.loads(_read_small(f) or b"null")
        except (ValueError, RecursionError):
            continue
        valid: tuple[int, int, str] | None = _valid_state(d, f.name)
        if valid is None:
            continue
        if _pid_alive(valid[1]):
            out.append(valid)
        elif prune:
            with contextlib.suppress(OSError):
                f.unlink()
    return sorted(out)


# ---- rk ui --status, rk ui --statusline ---------------------------------------------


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


def _waiting(fd: int) -> bytes | None:
    """What lies ready in the pipe `fd`, after half a second at most. None for an open
    pipe nobody writes to: no wait for its end."""
    got: list[bytes] = []

    def read() -> None:
        """Takes what is there; no wait for EOF."""
        with contextlib.suppress(OSError):
            got.append(os.read(fd, 1 << 20))

    if sys.platform == "win32":  # select takes only sockets there
        t: threading.Thread = threading.Thread(target=read, daemon=True)
        t.start()
        t.join(0.5)
    else:
        with contextlib.suppress(OSError):
            if select.select([fd], [], [], 0.5)[0]:
                read()
    return got[0] if got else None


def _stdin_dir() -> Path | None:
    """workspace.current_dir or cwd of the JSON a status line command gets on
    stdin (Claude Code pipes it); None for a tty, no data, or anything else."""
    if sys.stdin is None or sys.stdin.isatty():
        return None
    raw: str | bytes | None
    try:
        fd: int = sys.stdin.fileno()
    except (OSError, ValueError):  # not a real file descriptor (a test double)
        raw = sys.stdin.read(1 << 20)
    else:
        raw = _waiting(fd)
    try:
        data: object = json.loads(raw or "null")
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
        repo: Path = core.model.find_repo(start, explicit=repo_arg is not None)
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


# ---- rk ui --------------------------------------------------------------------------


def _options() -> argparse.ArgumentParser:
    """The options of rk ui."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk ui",
        description="Serve a browser view of pm/ledger.jsonl on 127.0.0.1. It opens "
        "on the status page: what waits for you, what happened since your last visit, "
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
    return p


def _listen(repo: Path, wanted: int | None) -> ThreadingHTTPServer:
    """The server for `repo` on the port `wanted`, else on the first free one of
    PORT_TRIES. Refuses when none is free, or when a viewer of this repo runs on one of
    them: never a second viewer by accident."""
    explicit: bool = wanted is not None  # an explicit port means that port
    ports: list[int] = (
        [DEFAULT_PORT + i for i in range(PORT_TRIES)] if wanted is None else [wanted]
    )
    # check and probe all ports at once: about one deadline, not one per port
    with ThreadPoolExecutor(max_workers=len(ports)) as pool:
        taken: list[int] = [q for q, t in zip(ports, pool.map(_taken, ports)) if t]
        found: list[bool] = list(pool.map(_is_viewer_of, taken, [repo] * len(taken)))
    viewers: list[int] = [q for q, ok in zip(taken, found) if ok]
    if viewers or (explicit and taken):
        shown: int = viewers[0] if viewers else taken[0]  # ports ascend
        raise core.model.LedgerError(_port_taken_message(shown, bool(viewers)))
    for port in ports:
        if port not in taken and (server := _bind(repo, port, explicit)) is not None:
            return server
    raise core.model.LedgerError(
        f"127.0.0.1:{ports[0]} to {ports[-1]} are all taken; pick a --port"
    )


def _bind(repo: Path, port: int, explicit: bool) -> ThreadingHTTPServer | None:
    """The server for `repo` on `port`; None when another program has just taken it,
    which an `explicit` port refuses, as any other failure."""
    try:
        return ThreadingHTTPServer(("127.0.0.1", port), make_handler(repo, DIST))
    except (OSError, OverflowError) as e:
        if not (isinstance(e, OSError) and e.errno == errno.EADDRINUSE):
            why: str = (e.strerror if isinstance(e, OSError) else None) or str(e)
            raise core.model.LedgerError(
                f"cannot listen on 127.0.0.1:{port}: {why}; pick another --port"
            ) from None
    if explicit:  # taken after all (e.g. bound, not listening): say so
        raise core.model.LedgerError(
            _port_taken_message(port, _is_viewer_of(port, repo))
        )
    # ponytail: lost a race for this port; go on to the next free one with
    # no new probe round, so a viewer of this repo that won it is not seen.
    return None


def _on_term(signum: int, frame: FrameType | None) -> None:
    """SIGTERM / SIGHUP end serve_forever like Ctrl-C."""
    raise KeyboardInterrupt


@contextlib.contextmanager
def _held(sigs: list[int]) -> Iterator[None]:
    """`sigs` and Ctrl-C wait until the block has ended; one that came meanwhile raises
    KeyboardInterrupt then. main is the only thread yet, so its mask holds the signal
    for the process."""
    if not hasattr(signal, "pthread_sigmask"):  # Windows
        yield
        return
    old: set[int | signal.Signals] = signal.pthread_sigmask(
        signal.SIG_BLOCK, [*sigs, signal.SIGINT]
    )
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old)


def _serve(server: ThreadingHTTPServer, repo: Path, open_page: bool) -> None:
    """Serves until Ctrl-C or a stop signal; the state file is there as long."""
    url: str = f"http://127.0.0.1:{server.server_port}/"
    # SIGTERM (a stopped background task) and SIGHUP (a closed terminal) end
    # serve_forever like Ctrl-C; installed before the state file exists
    sigs: list[int] = [signal.SIGTERM]
    if hasattr(signal, "SIGHUP"):
        sigs.append(signal.SIGHUP)
    old: dict[int, Any] = {s: signal.signal(s, _on_term) for s in sigs}
    state: Path | None = None
    try:
        # a stop signal ends the viewer only once `state` is set, so that finally
        # removes the file (DB-224)
        with _held(sigs):
            state = _write_state(server.server_port, repo)
        # what the terminal cannot encode in the repo path becomes "?" (DB-73)
        _say(f"rk ui: {repo} at {url}")
        if state is None:  # after the first line, which is the one that is read
            print(
                f"warning: cannot write a state file in {STATE_DIR}; --status "
                "and --statusline will not list this viewer",
                file=sys.stderr,
            )
        if open_page:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for s, h in old.items():
            signal.signal(s, signal.SIG_DFL if h is None else h)
        server.server_close()
        if state is not None:
            with contextlib.suppress(OSError):
                state.unlink()


def main(argv: list[str]) -> int:
    """rk ui: serves the viewer until it is stopped, or does what --status or
    --statusline asks; exit 1 with one line on stderr when it cannot start."""
    a: argparse.Namespace = _options().parse_args(argv)
    if a.status:
        return _status()
    if a.statusline:
        return _statusline(a.repo)
    try:
        repo: Path = (
            core.model.find_repo(a.repo, explicit=True)
            if a.repo
            else core.model.find_repo(Path.cwd())
        )
        if not (DIST / "index.html").is_file():
            raise core.model.LedgerError(
                f"no built bundle in {DIST}; run: cd {DIST.parent} && npm ci && "
                "npm run build"
            )
        server: ThreadingHTTPServer = _listen(repo, a.port)
    except core.model.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    _serve(server, repo, open_page=not a.no_open)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
