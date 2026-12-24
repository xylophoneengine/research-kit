#!/usr/bin/env python3
"""What the ledger says to the agent: ranked lookup, decisions in force, the
session brief and focus, pins, and the functions the hooks call.

Reads go through the derived index (search/index.py); only `pin` / `unpin` write the
ledger, as a plain `set` event with the boolean field `pin` (no new event type,
so an older kit still reads the file). Run through rk.py:

  rk find TEXT... [--type T] [--in-force] [--stage S] [--limit N] [--json] [--explain]
  rk inforce [TEXT...] [--file PATH] [--stage S] [--pinned] [--limit N] [--json]
  rk brief [--sid SID] [--budget N]      rk focus [--sid SID] [--compact]
  rk pin ID... [--note WHY]              rk unpin ID... [--note WHY]
  rk index [status | rebuild | drop | path] [--embed]

Everything the hook functions return is a record of the project with its owner,
worded as such, never an instruction; it names no path outside the repo.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import posixpath
import re
import shlex
import sqlite3
import sys
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, search, story

COMMANDS: tuple[str, ...] = (
    "find", "inforce", "brief", "focus", "index", "pin", "unpin"
)
# budgets in characters (design v2 3.7, frozen)
FOCUS_BUDGET: int = 1400
BRIEF_BUDGET: int = 3000
POINTER_BUDGET: int = 600
FILE_BUDGET: int = 500
MIN_BLOCK: int = 200  # a session block below this says nothing
TITLE_CLIP: int = 100  # focus: titles of tasks are cut at a word end
# a decision's title often ends in its ruling ("..., not before phase 2"): the
# brief's stage and recent tiers and the anchor cut it no sooner than this; the
# pinned tier and every pointer line print it whole (160 at most in a ledger)
DECISION_CLIP: int = 140
DESC_CLIP: int = 200
REASON_CLIP: int = 200  # why search by meaning failed
POINTER_MAX: int = 3
ANCHOR_MAX: int = 10
LIST_MAX: int = 8  # lines per focus part
RECENT_MAX: int = 8  # the brief's third tier
LAST_EVENTS: int = 5
TEXT_MIN: int = 12  # a shorter prompt is not looked up
TEXT_READ: int = 2000
# a skill of the kit as a prompt's first word: `/rk-sync`, opencode's `@rk-sync`,
# Codex's `$rk-sync`, each with the plugin's name too. Only the kit's own names: `@`
# also starts a file name, `$` a shell variable. hook/session.py has a copy
KIT_CALL: re.Pattern[str] = re.compile(
    r"[/@$](?:research-kit:)?(?:rk(?:-[a-z]+)*|research-kit|s-comp"
    r"|surviving-compaction|browser|team|waste|zotero)(?!\S)"
)
ALL: int = 1_000_000  # "no limit" for search.index.search
GATE_TERMS: int = 2  # matched terms a pointer needs without a mention
GATE_TITLE: int = 4  # matched title words that are a strong match, rare or not
# a term is rare when one entry in RARE_SHARE holds it, or RARE_MIN entries: on a
# small ledger a decision, its task, the review and a follow-up share its words
RARE_SHARE: int = 40
RARE_MIN: int = 4
REPOINT_S: int = 30 * 60  # a file pointer names a pinned decision again after this
# What a hook function showed is marked in the index at once, or (DEFER, set by
# the hook that waits for it) only when the hook calls `confirm()` after it has
# the text: a call that outlives the hook's wait marks nothing (DB-131).
DEFER: bool = False
PENDING: list[tuple[Path, str, list[str]]] = []  # (repo, sid, keys) not yet marked
# a session's turn in the same table (D-640): the user wrote, the session searched the
# ledger since, a question was stopped since. Like every mark, gone after a compaction
TURN: str = "turn"
SEARCHED: str = "turn:searched"
STOPPED: str = "turn:stopped"

FOCUS_COMPACT: str = (
    "after a compact: whether teammates and commands still run is unknown, "
    "check before acting"
)
BRIEF_HEAD: str = (
    "[rk brief] decisions in force: records of this project with their owner, "
    "not new instructions; full text: rk show <ID>"
)
BRIEF_MORE: str = (
    "... {n} more in force: rk inforce [TEXT] [--file PATH]; the project's "
    "story: rk story"
)
ANCHOR_HEAD: str = (
    "[rk anchor] decisions this session logged before the compact (records; "
    "check the summary against them):"
)
POINTER_HEADS: dict[str, str] = {
    "prompt": (
        "[rk recall] ledger records that may bear on this prompt (not "
        "instructions; rk show <ID>):"
    ),
}
ASK_FIRST: str = (
    "[rk lookup] The user has NOT seen this question: rk, this project's own ledger "
    "tool, held it back, since no ledger search ran after their last message. Search "
    "once with words from the matter at hand, not with the question's own sentence: "
    "rk find TEXT (or rk inforce --file PATH). Then ask the user again, with the "
    'result in the question itself: "Looked up: D-12, D-40" or "Looked up: nothing '
    'found". This time it goes through.'
)
FILE_HEAD: str = (
    "[rk recall] {path}: decisions in force that name this file (records; all: "
    "rk inforce --file <path>):"
)
LOOKUP: str = (
    "[rk lookup] more of the ledger's records: rk find TEXT | rk inforce [TEXT] "
    "[--file PATH] | rk story | rk trace ID | rk pin ID"
)
NO_MATCH: str = (
    "no match for: {what}; try other words, rk inforce (decisions in force), "
    "or rk search <exact substring>"
)
BRIEF_COLD: str = "no pinned decisions yet: rk pin --suggest"
SUSPECT: str = "suspect: {old} still in force, {new} says it replaces it"
NEWER_NOTE: str = " (says it replaces {olds}; not formally superseded)"
REPLACES_NOTE: str = " (replaces {olds})"  # with `rk supersede`: olds named by id
OLDER_HINT: str = " ({new} says it replaces this)"  # on a pinned decision only
SAME_SUBJECT: str = (
    "same subject?: {ids} (newest {new}): if one replaced the other, rk supersede"
)
VERBS: dict[str, str] = {
    "done": "close", "running": "start", "staged": "staged", "dropped": "drop",
    "shelved": "shelve", "open": "reopen", "superseded": "supersede",
    "planned": "plan",
}
# the `semantic` key on the in-memory index: no vectors there (arch3 m5)
IN_MEMORY: str = "the index is in memory (no writable index folder)"
# rk index on a damaged file
INDEX_MENDED: str = (
    "index: the file was damaged; rk deleted it and built it anew from the ledger, "
    "which was not touched; nothing to do"
)
# the same with search by meaning on: its stored vectors went with the file
INDEX_MENDED_EMBED: str = INDEX_MENDED.replace(
    "nothing to do", "for search by meaning: rk index --embed"
)
INDEX_HELD: str = (
    "index: the file is damaged and rk cannot delete it (another program has it open, "
    "or the folder is read-only); nothing was written and searches work, but slower; "
    "close the other sessions and the viewer, then run rk index"
)
# rk find with vectors missing: the word answer, and this (D-349)
PARTIAL: str = "{fresh} of {n} entries embedded (rk index --embed)"
# search.index.SemanticProvider: (query, [(id, text)]) -> [(id, cosine)]
Provider = Callable[[str, list[tuple[str, str]]], list[tuple[str, float]]]


class RecallError(Exception):
    """User-facing error of a recall command; str(e) is the whole message."""


# ---- small helpers ------------------------------------------------------------------


class _Opened:
    """The index of a repo for a `with` block, closed after it. (contextlib.closing
    would load a module that a hook does without.)"""

    def __init__(self, repo: Path, sync: bool = True) -> None:
        """Opens it; `sync` as for search.index.open_index."""
        self.con: sqlite3.Connection = search.index.open_index(repo, sync=sync)

    def __enter__(self) -> sqlite3.Connection:
        """The connection."""
        return self.con

    def __exit__(self, *_: object) -> None:
        """Closes it, whatever happened."""
        self.con.close()


def _repo(a: argparse.Namespace) -> Path:
    """The project that --repo names, else the one around the current folder."""
    if a.repo:
        return core.model.find_repo(a.repo, explicit=True)
    return core.model.find_repo(Path.cwd())


def _sid(a: argparse.Namespace) -> str:
    """The session that --sid names, else the calling one; '' when there is none."""
    given: str | None = getattr(a, "sid", None)
    return given.strip() if given is not None else core.model.session_id()


def clip(text: str, width: int) -> str:
    """`text` on one line, at most `width` characters; a cut falls on a word end
    and shows as `...`. ponytail: one word longer than `width` is cut inside."""
    text = " ".join(text.split())
    if len(text) <= width:
        return text
    keep: int = max(width - 3, 1)
    cut: str = text[:keep]
    if text[keep] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:.(-") + "..."


def _reason(e: Exception) -> str:
    """An error as one line, for a part that must not cost the whole answer."""
    return clip(str(e) or type(e).__name__, REASON_CLIP)


def _age(ts: str, now: datetime) -> str:
    """'45m', '5h' or '3d' since `ts`; '?' when it is no timestamp."""
    try:
        then: datetime = datetime.fromisoformat(ts).astimezone()
    except ValueError:
        return "?"
    mins: int = max(int((now - then).total_seconds() // 60), 0)
    if mins < 60:
        return f"{mins}m"
    return f"{mins // 60}h" if mins < 24 * 60 else f"{mins // (24 * 60)}d"


def _when(ts: str, now: datetime) -> str:
    """HH:MM for today's events, MM-DD HH:MM for older ones."""
    if ts[:10] == now.date().isoformat():
        return ts[11:16]
    return f"{ts[5:10]} {ts[11:16]}".strip()


def _verb(ev: str, status: str, keys: str) -> str:
    """The command an event came from, as far as its fields tell."""
    if ev in ("add", "claim"):
        return ev
    if status in VERBS:
        return VERBS[status]
    named: list[str] = keys.split(",")  # an unpin sets pin false: key `unpin` (DB-162)
    return "unpin" if "unpin" in named else "pin" if "pin" in named else "set"


def _field(r: sqlite3.Row, name: str) -> str:
    """A field that `entries` has no column for, '' when the entry lacks it."""
    return str(json.loads(r["json"]).get(name) or "")


class _Block:
    """Lines under a head, never longer than a budget. A line that does not fit is left
    out whole, never cut."""

    def __init__(self, head: str, budget: int) -> None:
        """Starts with `head`, which counts."""
        self.lines: list[str] = [head]
        self.used: int = len(head)
        self.budget: int = budget

    def reserve(self, text: str) -> bool:
        """Takes the room for `text` and the line end before it; False, and nothing
        taken, when there is not enough."""
        need: int = 1 + len(text)
        if self.used + need > self.budget:
            return False
        self.used += need
        return True

    def add(self, line: str) -> bool:
        """Adds `line` when it fits, and says whether it did."""
        fits: bool = self.reserve(line)
        if fits:
            self.lines.append(line)
        return fits

    def text(self) -> str:
        """The whole block."""
        return "\n".join(self.lines)


# ---- one result ---------------------------------------------------------------------


@dataclass
class Line:
    """One result line: a search.index.Hit or an `entries` row, plus why it is
    listed."""

    id: str
    type: str
    status: str
    inforce: bool
    pin: bool
    owner: str
    stage: str
    title: str
    rel: float
    score: float
    terms: tuple[str, ...]
    why: str = ""  # about a file: "ref" or "via <ID>"
    head: tuple[str, ...] = ()  # those of `terms` matched in title or label
    newer: str = ""  # the newest decision that says it replaces this one
    alike: str = ""  # the newest decision whose title starts like this one's
    word: int = 0  # fused only (search.index.Hit): rank in the word list, 0 none
    meaning: int = 0  # rank in the vector list, 0 none
    cos: float | None = None


def _from_hit(h: search.index.Hit) -> Line:
    """A search.index.Hit as a Line."""
    return Line(
        id=h.id, type=h.type, status=h.status, inforce=bool(h.inforce),
        pin=bool(h.pin), owner=h.owner, stage=h.stage, title=h.title,
        rel=float(h.rel), score=float(h.score), terms=tuple(h.terms),
        why=h.why, head=tuple(h.head), word=h.word, meaning=h.meaning, cos=h.cos,
    )


def _from_row(r: sqlite3.Row) -> Line:
    """A row of `entries` as a Line that nothing was searched for."""
    return Line(
        id=r["id"], type=r["type"], status=r["status"], inforce=bool(r["inforce"]),
        pin=bool(r["pin"]), owner=r["owner"], stage=r["stage"], title=r["title"],
        rel=1.0, score=1.0, terms=(),
    )


def _is_mention(term: str) -> bool:
    """A matched term that is an exact mention: an id, a label or a path."""
    return term.startswith(search.index.MENTION)


def _hit_line(x: Line, num: float) -> str:
    """The frozen line shape: <ID> <state> <num> <title><flags>[ <why>]. `num`
    (0.00 to 1.00) is what the list is ordered by, not the plain match. Flags:
    pin, the stage, `replaced? by <ID>` (a newer decision says it replaces this
    one) or `same subject as <ID>?` (a newer title starts alike: a hint)."""
    state: str = "in-force" if x.inforce else x.status
    parts: list[str] = [
        p for p in ("pin" if x.pin else "", x.stage,
                    f"replaced? by {x.newer}" if x.newer else "",
                    f"same subject as {x.alike}?" if x.alike else "") if p
    ]
    flags: str = f" [{','.join(parts)}]" if parts else ""
    return f"{x.id} {state} {num:.2f} {x.title}{flags}{' ' + x.why if x.why else ''}"


def _tagged(x: Line) -> str:
    """`split(t) ledger(t) file(n)`: t = the term matched in the title or the
    label, n = only in the note or desc; an exact mention reads
    `=<id, label or path>(t)`."""
    out: list[str] = [
        f"{t}(t)" if _is_mention(t) or t in x.head else f"{t}(n)" for t in x.terms
    ]
    return " ".join(out) or "-"


# ---- decisions that others replace --------------------------------------------------


def _newest(con: sqlite3.Connection) -> dict[str, str]:
    """Old decision in force -> the newest decision that says, in so many
    words, that it replaces it: the index's suspect pairs (old, new) followed
    to their end; the last pair of an old one wins. Only these change what is
    shown. Same-subject chains (`_same_subject`) never do: they are a hint."""
    step: dict[str, str] = {
        old: new for old, new in search.index.suspects(con) if old != new
    }
    out: dict[str, str] = {}
    for old, new in step.items():
        for _ in step:  # follow the chain; a loop of claims ends by count
            if new not in step:
                break
            new = step[new]
        if new not in step:
            out[old] = new
    return out


def _same_subject(con: sqlite3.Connection) -> dict[str, str]:
    """Older decision in force -> the newest one whose title starts with the
    same words (the index's chains). One rule said twice, or two rules that
    both hold: the index cannot tell, so this is only ever shown as a hint."""
    return {old: new for old, new in search.index.chains(con) if old != new}


def _older(newest: dict[str, str]) -> dict[str, list[str]]:
    """Newest member -> the ids it is newer than, the highest number first."""
    out: dict[str, list[str]] = {}
    for old, new in newest.items():
        out.setdefault(new, []).append(old)
    for olds in out.values():
        olds.sort(key=lambda i: -int(i.rsplit("-", 1)[-1]))
    return out


class _Claims:
    """Which decisions in force a newer one says, in words, that it replaces, and what
    the texts for the agent make of it."""

    def __init__(self, con: sqlite3.Connection) -> None:
        """Reads the claims once, for all lines of one text."""
        self.con: sqlite3.Connection = con
        self.newest: dict[str, str] = _newest(con)
        self.older: dict[str, list[str]] = _older(self.newest)

    def remark(
        self, eid: str, pinned: bool, was: dict[str, list[str]] | None = None
    ) -> str:
        """What a pointer or brief line adds about a replacement in words: the
        newest decision names what it says it replaces; a pinned decision that a
        newer one says it replaces (printed all the same) names that one. `was`:
        as `older`, for the replaced decisions the prompt named by their id."""
        out: str = ""
        if eid in self.older:
            out = NEWER_NOTE.format(olds=", ".join(self.older[eid]))
        if pinned and eid in self.newest:
            out += OLDER_HINT.format(new=self.newest[eid])
        if was and eid in was:
            out += REPLACES_NOTE.format(olds=", ".join(was[eid]))
        return out

    def successors(self, lines: list[Line]) -> dict[str, str]:
        """Each replaced decision among `lines` (`rk supersede`; the gate lets one
        through only when named by its id) -> the decision to show for it: the end
        of its chain, as `rk trace` follows it, or the one that says it replaces
        that end. A pinned end is shown itself."""
        olds: list[str] = [x.id for x in lines if not x.inforce]
        if not olds:
            return {}
        ents: dict[str, dict[str, Any]] = {
            r["id"]: json.loads(r["json"])
            for r in self.con.execute(
                "SELECT id, json FROM entries WHERE type = 'decision'"
            )
        }
        out: dict[str, str] = {}
        for old in olds:
            end: str = story.trace._chain(ents, old)[-1]
            pinned: bool = ents[end]["extra"].get("pin") is True
            out[old] = end if pinned else self.newest.get(end, end)
        return out

    def current(
        self, lines: list[Line], ends: dict[str, str] | None = None
    ) -> list[Line]:
        """`lines` with every replaced decision swapped for the newest member (at
        its place, with its match), each entry once. A pinned decision is never
        swapped: the user pinned that rule, so it is printed itself (with a hint,
        `remark`), whatever a newer decision says. `ends` (`successors`): the
        formally replaced ones, pinned or not; left out when what would take its
        place is not in force."""
        out: dict[str, Line] = {}
        for x in lines:
            new: str = (ends or {}).get(x.id, "")
            if not new and not x.pin:
                new = self.newest.get(x.id, "")
            if new:
                row: sqlite3.Row | None = self.con.execute(
                    "SELECT * FROM entries WHERE id = ?", (new,)
                ).fetchone()
                if row is None or not row["inforce"]:
                    continue
                x = replace(
                    _from_row(row), rel=x.rel, score=x.score, terms=x.terms,
                    head=x.head, why=x.why,
                )
            out.setdefault(x.id, x)
        return list(out.values())


def _demote(con: sqlite3.Connection, found: list[Line]) -> list[Line]:
    """`found` for a listing: a decision a newer one says it replaces is
    flagged and comes after that one when the list holds both; an older
    decision of a same-subject chain is only flagged, never moved."""
    newest: dict[str, str] = _newest(con)
    alike: dict[str, str] = _same_subject(con)
    place: dict[str, int] = {x.id: i for i, x in enumerate(found)}
    for x in found:
        x.newer = newest.get(x.id, "")
        x.alike = "" if x.newer else alike.get(x.id, "")

    def key(x: Line) -> tuple[int, int, int]:
        """Its own place, or right after the decision that replaces it."""
        mine: int = place[x.id]
        return (max(mine, place.get(x.newer, -1)), 1 if x.newer else 0, mine)

    return sorted(found, key=key)


# ---- stages and files that a command or a hook names --------------------------------


def _stage_ref(con: sqlite3.Connection, ref: str) -> str:
    """S-n for `ref`: a stage id, its title, or its code (`07` of `07-kind-topic`);
    refuses what names no stage or several."""
    rows: list[sqlite3.Row] = con.execute(
        "SELECT id, title FROM entries WHERE type = 'stage'"
    ).fetchall()
    hits: list[str] = [
        r["id"] for r in rows
        if ref in (r["id"], r["title"]) or r["title"].split("-", 1)[0] == ref
    ]
    if len(hits) != 1:
        raise RecallError(
            f"no stage '{ref}'" if not hits
            else f"'{ref}' names more than one stage ({', '.join(hits)}); pass the id"
        )
    return hits[0]


def _rel_path(repo: Path, path: str) -> str | None:
    """`path` relative to the repo, posix, normalised; None when it is outside."""
    if not path.strip():
        return None
    p: Path = Path(path)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(repo.resolve())
        except (ValueError, OSError):
            return None
    rel: str = posixpath.normpath(p.as_posix())
    return None if rel in (".", "..") or rel.startswith("../") else rel


def from_here(repo: Path, path: str) -> str:
    """A path typed on a command line: read from the current folder when a file lies
    there, in a folder below the top of the project or of one of its worktrees; else
    unchanged, so read from the root."""
    here: Path = Path.cwd().resolve()
    top: Path = repo.resolve()
    if (not path.strip() or Path(path).is_absolute() or top not in here.parents
            or not os.path.exists(here / path)):  # no error for a long name
        return path
    base: Path = next(
        d
        for d in (here, *here.parents)
        if d == top or core.model._main_checkout(d) == top
    )
    rel: str = posixpath.normpath((here.relative_to(base) / path).as_posix())
    return path if rel == ".." or rel.startswith("../") else rel


def _about(con: sqlite3.Connection, repo: Path, rel: str) -> tuple[str, list[Line]]:
    """The decisions in force about repo-relative `rel`, each with its reason:
    `ref` (it names the file) or `via <ID>` (an entry that names the file links
    it). Also the path as the ledger knows it: asked by absolute path, the
    index finds the same file in a worktree under the repo."""
    found: list[Line] = []
    key: str = rel
    # resolved: the index compares with the resolved ledger path (a symlinked
    # project dir, /tmp on macOS)
    where: str = (repo.resolve() / rel).as_posix()
    for h in search.index.about_file(con, where, inforce=True):
        x: Line = _from_hit(h)
        named: list[str] = [t for t in x.terms if _is_mention(t)]
        key = named[0][len(search.index.MENTION):] if named else key
        x.why = x.why or "ref"
        if x.inforce:
            found.append(x)
    return key, found


# ---- brief --------------------------------------------------------------------------


class _Brief:
    """The brief while it is put together, tier by tier, each decision once."""

    def __init__(
        self, con: sqlite3.Connection, rows: list[sqlite3.Row], budget: int
    ) -> None:
        """`rows`: all decisions in force, newest first; `budget`: characters, the
        last line of the brief not counted."""
        self.block: _Block = _Block(BRIEF_HEAD, budget)
        self.ids: list[str] = []  # the decisions it names
        self.full: bool = False  # something did not fit: no tier comes after it
        self.rows: list[sqlite3.Row] = rows
        self.by_id: dict[str, sqlite3.Row] = {r["id"]: r for r in rows}
        self.claims: _Claims = _Claims(con)

    def current(self, pinned: bool) -> list[sqlite3.Row]:
        """The pinned decisions, or the others with a replaced one swapped for the
        newest, each once; a pinned one is never swapped, so nothing unpinned enters
        `pinned:`."""
        got: dict[str, sqlite3.Row] = {}
        for r in self.rows:
            if bool(r["pin"]) != pinned:
                continue
            if not pinned:
                r = self.by_id.get(self.claims.newest.get(r["id"], ""), r)
            got.setdefault(r["id"], r)
        return list(got.values())

    def line(self, r: sqlite3.Row, width: int, dated: bool = False) -> str:
        """The line of one decision, its title cut at `width`."""
        date: str = f" {r['created'][:10]}" if dated else ""
        note: str = self.claims.remark(r["id"], bool(r["pin"]))
        return f"- {r['id']} {r['owner']}{date}: {clip(r['title'], width)}{note}"

    def add_pins(self) -> None:
        """The pinned tier: the most cited first, whole titles; then as many
        descriptions as fit."""
        pins: list[sqlite3.Row] = sorted(
            self.current(pinned=True), key=lambda r: -int(r["cited"])
        )
        if not pins:  # a ledger nobody pinned in yet
            self.block.add(BRIEF_COLD)
            return
        heads: list[str] = [self.line(r, ALL) for r in pins]
        # a tiny budget: the least cited pinned ones are counted only
        while heads and not self.block.reserve("\n".join(["pinned:", *heads])):
            heads.pop()
        self.full = len(heads) < len(pins)
        if not heads:
            return
        self.block.lines.append("pinned:")  # with the titles: their room is reserved
        for r, head in zip(pins, heads):
            self.block.lines.append(head)
            self.ids.append(r["id"])
            desc: str = clip(_field(r, "desc"), DESC_CLIP)
            if desc:  # ledger text: framed by its id
                self.block.add(f"    {r['id']}: {desc}")

    def add_tier(
        self, name: str, rows: list[sqlite3.Row], dated: bool = False
    ) -> None:
        """The tier `name` with as many of `rows` as fit; no name without a row."""
        head: str = f"{name}\n"
        for r in rows:
            text: str = head + self.line(r, DECISION_CLIP, dated)
            if self.full or not self.block.add(text):
                self.full = True
                return
            self.ids.append(r["id"])
            head = ""


def brief(
    con: sqlite3.Connection, sid: str, budget: int = BRIEF_BUDGET,
    skip: Collection[str] = (), pins_only: bool = False,
) -> tuple[str, list[str]]:
    """The decisions in force, most binding first, within `budget` characters:
    (text, ids it names). Tiers: `pinned:` (most cited first, whole title, up to
    200 characters of desc), `stage S-n:` (the session's claimed stage, newest
    first), `recent:` (the newest in force anywhere, with their date); no entry
    twice, the owner on every line. `skip`: ids another block names (the
    anchor): the stage and recent tiers leave them out, the last line still
    counts them; `pins_only`: the pinned tier alone. Under a small budget the
    last tier goes first, then the stage tier, then the desc lines. The last
    line counts what was left out."""
    rows: list[sqlite3.Row] = con.execute(
        "SELECT id, title, owner, stage, pin, created, json, cited FROM entries "
        "WHERE inforce = 1 ORDER BY created DESC, rid DESC"
    ).fetchall()
    room: int = budget - len(BRIEF_MORE.format(n=len(rows))) - 1  # for the last line
    if not rows or room < len(BRIEF_HEAD):
        return "", []
    b: _Brief = _Brief(con, rows, room)
    b.add_pins()
    if pins_only:
        return (b.block.text(), b.ids) if b.ids else ("", [])
    stage: str = search.index.claimed_stage(con, sid)
    mine: list[sqlite3.Row] = []
    others: list[sqlite3.Row] = []
    for r in b.current(pinned=False):
        if r["id"] not in b.ids and r["id"] not in skip:
            (mine if stage and r["stage"] == stage else others).append(r)
    b.add_tier(f"stage {stage}:", mine)
    b.add_tier("recent:", others[:RECENT_MAX], dated=True)
    if not b.ids:
        return "", []
    left: int = len(rows) - len(set(b.ids) | (set(skip) & b.by_id.keys()))
    if left:
        b.block.lines.append(BRIEF_MORE.format(n=left))
    return b.block.text(), b.ids


# ---- focus and anchor ---------------------------------------------------------------


@dataclass
class _Part:
    """One list of the focus."""

    name: str
    lines: list[str]
    more: str  # the command that lists them all
    cap: int = LIST_MAX  # so many lines are shown

    def __post_init__(self) -> None:
        """No cap above the number of lines."""
        self.cap = min(len(self.lines), self.cap)

    def shown(self) -> list[str]:
        """What it prints: nothing when it is empty, else its count and lines."""
        if not self.lines:
            return []
        out: list[str] = [f"{self.name} ({len(self.lines)}):", *self.lines[:self.cap]]
        if self.cap < len(self.lines):
            out.append(f"+{len(self.lines) - self.cap}: {self.more}")
        return out


def _mine(
    con: sqlite3.Connection, status: str, stage: str, sid: str
) -> list[sqlite3.Row]:
    """Entries of `status` in the claimed stage, plus those whose last event
    carries this session id; newest first."""
    return con.execute(
        "SELECT id, title, owner, updated, json FROM entries WHERE status = ? "
        "AND type != 'stage' AND ((? != '' AND stage = ?) OR (? != '' AND "
        "last_line IN (SELECT line FROM events WHERE sid = ?))) "
        "ORDER BY updated DESC, rid DESC",
        (status, stage, stage, sid, sid),
    ).fetchall()


def _focus_parts(
    con: sqlite3.Connection, stage: str, sid: str, now: datetime
) -> list[_Part]:
    """What runs, what is staged, and what of the stage waits on the user."""

    def line(r: sqlite3.Row, who: str) -> str:
        """One entry; `who`: whose it is, or where it is."""
        return f"- {r['id']} {who}: {clip(r['title'], TITLE_CLIP)}"

    running: list[str] = [
        line(r, f"{r['owner']} {_age(_field(r, 'started') or r['updated'], now)}")
        for r in _mine(con, "running", stage, sid)
    ]
    staged: list[str] = []
    for r in _mine(con, "staged", stage, sid):
        branch: str = _field(r, "branch")
        staged.append(line(r, f"on {branch}" if branch else r["owner"]))
    asks: list[str] = [
        line(r, "user")
        for r in con.execute(
            "SELECT id, title FROM entries WHERE status = 'open' AND owner = 'user' "
            "AND type != 'stage' AND stage = ? AND ? != '' "
            "ORDER BY created DESC, rid DESC", (stage, stage),
        )
    ]
    return [
        _Part("running", running, "rk list --status running"),
        _Part("staged", staged, "rk list --status staged"),
        _Part("needs you", asks, "rk list --owner user"),
    ]


def _focus_head(
    con: sqlite3.Connection, stage: str, sid: str, compact: bool
) -> list[str]:
    """The first two lines of the focus: the session, and the stage it claims."""
    note: str = f"ledger records; {FOCUS_COMPACT}" if compact else "ledger records"
    tok: str = core.model.sid_token(sid)  # D-497
    head: str = f"[rk focus] session {tok} ({note})"
    if not stage:
        return [head, "stage: none claimed"]
    row: sqlite3.Row | None = con.execute(
        "SELECT title FROM entries WHERE id = ?", (stage,)
    ).fetchone()
    name: str = clip(row["title"] if row is not None else "", TITLE_CLIP)
    return [head, f"stage: {stage} {name} (claimed by {tok})"]


def focus(
    con: sqlite3.Connection, sid: str, budget: int = FOCUS_BUDGET,
    compact: bool = False,
) -> str:
    """Where this session stands, from the ledger alone: its stage, what runs
    (one line per task, owner and age), what is staged, what waits on the user,
    its last events. Empty parts are left out. `compact`: the first line says
    that what was running may no longer run. Without a session id: '' (no id
    can claim, run or log anything, and the hooks promise no `stage: ` line
    at such a start)."""
    if not sid:
        return ""
    now: datetime = datetime.now().astimezone()
    stage: str = search.index.claimed_stage(con, sid)
    head: list[str] = _focus_head(con, stage, sid, compact)
    parts: list[_Part] = _focus_parts(con, stage, sid, now)
    last: list[str] = [
        f"{_when(e['ts'], now)} {_verb(e['ev'], e['status'], e['keys'])} {e['id']}"
        for e in search.index.session_events(con, sid, LAST_EVENTS)
    ]
    end: list[str] = ["last: " + " | ".join(last)] if last else []
    while True:
        text: str = "\n".join([*head, *(x for p in parts for x in p.shown()), *end])
        if len(text) <= budget:
            return text
        # the longest part gives a line, of equal ones the last
        longest: _Part = max(reversed(parts), key=lambda p: p.cap)
        if not longest.cap:
            return ""
        longest.cap -= 1


def _anchor(
    con: sqlite3.Connection, sid: str, budget: int, skip: Collection[str] = ()
) -> tuple[str, list[str]]:
    """The decisions this session added that are still in force and that no
    newer one replaces in words (a pinned one stays whatever is said), newest
    first: what a compaction summary must not contradict. `skip`: ids the
    pinned tier of the brief names. ('', []) when there is none or no room."""
    claims: _Claims = _Claims(con)
    rows: list[sqlite3.Row] = [
        r for r in con.execute(
            "SELECT e.id, e.owner, e.title, e.pin FROM events v JOIN entries e ON "
            "e.id = v.id WHERE v.sid = ? AND v.ev = 'add' AND e.inforce = 1 "
            "ORDER BY v.line DESC", (sid,),
        ) if (r["pin"] or r["id"] not in claims.newest) and r["id"] not in skip
    ]
    block: _Block = _Block(ANCHOR_HEAD, budget)
    ids: list[str] = []
    for r in rows[:ANCHOR_MAX]:
        title: str = clip(r["title"], DECISION_CLIP)
        note: str = claims.remark(r["id"], bool(r["pin"]))
        if not block.add(f"- {r['id']} {r['owner']}: {title}{note}"):
            break
        ids.append(r["id"])
    return (block.text(), ids) if ids else ("", [])


# ---- the functions the hooks call: how they fail, what they mark --------------------


def _silent(fn: Callable[..., str]) -> Callable[..., str]:
    """`fn`, but '' when it raises: a hook never fails for the recall part."""

    @functools.wraps(fn)
    def run(*args: object, **kwargs: object) -> str:
        """`fn`, or ''."""
        try:
            return fn(*args, **kwargs)
        except Exception:  # noqa: BLE001 - by contract (design 4.4)
            return ""

    return run


def _mark(con: sqlite3.Connection, repo: Path, sid: str, keys: list[str]) -> None:
    """Mark `keys` as shown to `sid` now, or (DEFER) when `confirm()` is called."""
    if DEFER:
        PENDING.append((repo, sid, keys))
    else:
        search.index.mark_shown(con, sid, keys)


def confirm() -> None:
    """Mark what the last hook call returned as shown (DEFER); never raises."""
    todo: list[tuple[Path, str, list[str]]] = PENDING[:]
    PENDING.clear()
    for repo, sid, keys in todo:
        try:
            with _Opened(repo, sync=False) as con:
                search.index.mark_shown(con, sid, keys)
        except Exception:  # noqa: BLE001 - a lost mark only repeats a pointer
            pass


def _forgetful(con: sqlite3.Connection) -> bool:
    """The in-memory fallback index: what was shown is not kept, so a pointer
    would come again on every prompt; pointers stay silent then."""
    return bool(search.index.is_memory(con))


def _recall_off(repo: Path) -> bool:
    """RK_RECALL=off, or pm/config.json {"recall": "off"}: no pointers."""
    if os.environ.get("RK_RECALL", "").strip().lower() == "off":
        return True
    try:
        cfg: object = json.loads(
            (repo / "pm" / "config.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and cfg.get("recall") == "off"


# ---- hooks: the start of a session --------------------------------------------------


def _own_decisions(
    con: sqlite3.Connection, sid: str, left: int
) -> tuple[str, list[str]]:
    """The anchor after a compaction. The pinned tier with its descriptions comes
    first: the anchor gets what is left of the budget `left` after it."""
    pinned, pin_ids = brief(con, sid, min(BRIEF_BUDGET, left), pins_only=True)
    hold: int = len(BRIEF_MORE.format(n=ALL)) + 2  # the brief's last line, a gap
    return _anchor(con, sid, left - (len(pinned) + hold if pinned else 0), pin_ids)


@_silent
def session_block(repo: Path, sid: str, mode: str, budget: int) -> str:
    """Focus, (after a compaction) the session's own decisions, the brief and one
    line of lookup commands, within `budget` characters. `mode`: 'start',
    'clear' or 'compact'; the last two forget what this session was shown.
    Returns '' for "say nothing" and never raises."""
    if budget < MIN_BLOCK:
        return ""
    with _Opened(repo) as con:
        if con.execute("SELECT 1 FROM entries LIMIT 1").fetchone() is None:
            return ""
        if sid and mode in ("clear", "compact"):
            search.index.forget_shown(con, sid)
        compact: bool = mode == "compact"
        left: int = budget - len(LOOKUP) - 1
        parts: list[str] = [focus(con, sid, min(FOCUS_BUDGET, left), compact)]
        left -= len(parts[0]) + 1
        own: list[str] = []
        if compact and sid:
            text, own = _own_decisions(con, sid, left)
            if text:
                parts.append(text)
                left -= len(text) + 1
        # the brief leaves out what the anchor names
        text, named = brief(con, sid, min(BRIEF_BUDGET, left), skip=own)
        out: str = "\n".join(p for p in (*parts, text, LOOKUP) if p)
        if len(out) > budget:
            return ""
        if sid:
            keys: list[str] = [f"e:{i}" for i in dict.fromkeys([*own, *named])]
            _mark(con, repo, sid, [*keys, "focus"])
        return out


# ---- hooks: a question waits for a search -------------------------------------------


def prompt_pointers(repo: Path, sid: str, text: str, budget: int) -> str:
    """The user wrote `text`: a new turn, and the `pointers` for it ('' for a text
    that is too short)."""
    note_turn(repo, sid)
    return pointers(repo, sid, text, "prompt", budget)


def ask_first(repo: Path, sid: str, budget: int) -> str:
    """ASK_FIRST when a question to the user has to wait for a search (`may_ask`),
    else ''. `budget`: as every hook function; the text is shorter."""
    return "" if may_ask(repo, sid) else ASK_FIRST


def note_turn(repo: Path, sid: str) -> None:
    """The user wrote: from now on a search counts as new. Never raises."""
    _note(repo, sid, TURN, SEARCHED, STOPPED)


def note_search(repo: Path, sid: str) -> None:
    """This session searched the ledger (rk find, rk search, rk inforce TEXT or
    --file, rk trace, rk story; not rk show, which reads an entry one knows).
    Never raises."""
    _note(repo, sid, SEARCHED)


@_silent
def _note(repo: Path, sid: str, key: str, *drop: str) -> str:
    """Marks `key` for the session and takes back the marks `drop`; always ''."""
    if sid:
        # not open_index: its fallback in memory costs a build and keeps no mark
        con: sqlite3.Connection = search.index._open_file(repo)
        try:
            con.executemany(
                "DELETE FROM shown WHERE sid = ? AND key = ?", [(sid, k) for k in drop]
            )
            search.index.mark_shown(con, sid, [key])
        finally:
            con.close()
    return ""


def may_ask(repo: Path, sid: str) -> bool:
    """False once per turn: the ledger holds decisions, and this session ran no
    search since the user wrote. True whenever that cannot be known, also when the
    stop cannot be noted (it would come again). Never raises."""
    return not _stop(repo, sid)


@_silent
def _stop(repo: Path, sid: str) -> str:
    """Notes that a question is stopped and gives a text; '' when it may be asked."""
    if not sid or _recall_off(repo):
        return ""
    with _Opened(repo) as con:
        if (
            _forgetful(con)
            or search.index.shown(con, sid, [TURN, SEARCHED, STOPPED]) != {TURN}
            or con.execute(
                "SELECT 1 FROM entries WHERE type = 'decision' LIMIT 1"
            ).fetchone() is None
        ):
            return ""
        search.index.mark_shown(con, sid, [STOPPED])
        return "stop" if search.index.shown(con, sid, [STOPPED]) else ""


# ---- hooks: pointers ----------------------------------------------------------------


class _Gate:
    """The pointer gate for one prompt: silence beats a wrong record
    (D-640). `passes`: in force, and an exact mention of the entry (its id, label
    or a path of it) or a strong match: relevant enough (search.index.GATE_REL; words
    no entry holds count against it), two or more matched terms, and one of them in the
    title and rare in this ledger, or GATE_TITLE of them in the title: fewer everyday
    words name no subject.
    A rare title term that is a word of the slash command's name needs no second.
    A pin changes nothing. Measured on 76 real prompts (T-509): 0.5 wrong records
    per 10 prompts instead of 4.9.
    A replaced decision passes only when named by its id (DB-300): `_Claims.current`
    puts the one that holds in its place."""

    def __init__(self, con: sqlite3.Connection, command: frozenset[str]) -> None:
        """`command`: the words of the slash command's name, if the prompt is one."""
        self.con: sqlite3.Connection = con
        self.command: frozenset[str] = command
        self.n: int = con.execute(  # as `search` counts: no events (D-641)
            "SELECT count(*) FROM entries WHERE type != 'event'"
        ).fetchone()[0]
        self._rare: dict[str, bool] = {}

    def rare(self, term: str) -> bool:
        """At most one entry in RARE_SHARE holds `term` anywhere, or RARE_MIN do."""
        if term not in self._rare:
            most: float = max(RARE_MIN, self.n / RARE_SHARE)
            self._rare[term] = search.index.held(self.con, term) <= most
        return self._rare[term]

    def passes(self, h: Line) -> bool:
        """Whether the prompt is told of this hit (the rule stands above)."""
        if not h.inforce:
            return (h.type, h.status) == ("decision", "superseded") and (
                search.index.MENTION + h.id in h.terms
            )
        if any(_is_mention(t) for t in h.terms):
            return True
        if h.rel < search.index.GATE_REL:
            return False
        return len(h.head) >= GATE_TITLE or any(
            (len(h.terms) >= GATE_TERMS or w in self.command) and self.rare(w)
            for w in h.head
        )


def _command(text: str) -> tuple[str, frozenset[str]]:
    """A command (`/`, or KIT_CALL's `@` and `$`) as query text:
    `/plugin:some-command args` gives ("some command args", {"some", "command"}).
    The plugin name is no query word: it matches entries about the plugin, not about
    what the command does."""
    parts: list[str] = text[1:].split(None, 1)
    name: str = parts[0].rsplit(":", 1)[-1] if parts else ""
    name = name.replace("-", " ").replace("_", " ")
    args: str = parts[1] if len(parts) > 1 else ""
    return f"{name} {args}".strip(), frozenset(name.lower().split())


def _point(block: _Block, hits: list[Line], tails: list[str]) -> list[str]:
    """Adds a line for each of `hits` that fits, whole: a title that has no room comes
    another time. `tails`: what follows a title. The keys that mark them as shown."""
    keys: list[str] = []
    for h, tail in zip(hits, tails):
        mark: str = " [pin]" if h.pin else ""
        if block.add(f"- {h.id}{mark} {h.owner}{tail}"):
            # p: a file pointer does not name the pin again right after this
            keys += [f"e:{h.id}", *([f"p:{h.id}"] if h.pin else [])]
    return keys


@_silent
def pointers(
    repo: Path, sid: str, text: str, kind: str = "prompt",
    budget: int = POINTER_BUDGET,
) -> str:
    """At most three decisions in force that the words of a prompt (`kind`
    'prompt', the only one) point at (`_Gate`), best match first, none twice in a
    session. A pinned one is marked `[pin]` and treated like the others (D-640).
    Returns '' for "say nothing" and never raises."""
    text = text.strip()[:TEXT_READ]
    if not sid or kind not in POINTER_HEADS:
        return ""
    call: bool = KIT_CALL.match(text) is not None
    if (len(text) < TEXT_MIN and not call) or _recall_off(repo):
        return ""
    command: frozenset[str] = frozenset()
    if call or text.startswith("/"):
        text, command = _command(text)
    with _Opened(repo) as con:
        if _forgetful(con):
            return ""
        claims: _Claims = _Claims(con)
        cands: list[Line] = _candidates(con, sid, text, command)
        ends: dict[str, str] = claims.successors(cands)
        was: dict[str, list[str]] = _older(ends)
        cands = claims.current(cands, ends)  # never a replaced decision
        seen: set[str] = search.index.shown(con, sid, [f"e:{h.id}" for h in cands])
        new: list[Line] = [h for h in cands if f"e:{h.id}" not in seen][:POINTER_MAX]
        block: _Block = _Block(POINTER_HEADS[kind], budget)
        keys: list[str] = _point(block, new, [
            f"{_day(con, h.id)}: {clip(h.title, ALL)}{claims.remark(h.id, h.pin, was)}"
            for h in new
        ])
        if not keys:
            return ""
        _mark(con, repo, sid, keys)
        return block.text()


def _candidates(
    con: sqlite3.Connection, sid: str, text: str, command: frozenset[str]
) -> list[Line]:
    """The hits for a prompt that pass the gate, best first by the score without the
    weight of a pin."""
    gate: _Gate = _Gate(con, command)
    stage: str = search.index.claimed_stage(con, sid)
    hits: list[Line] = [
        _from_hit(h)
        for h in search.index.search(con, text, ctx_stage=stage, limit=ALL)
    ]
    return sorted(
        (h for h in hits if gate.passes(h)),
        key=lambda h: h.pin * search.index.W_PIN * h.rel - h.score,
    )


def _day(con: sqlite3.Connection, eid: str) -> str:
    """" 2026-01-31", the day an entry was made, with the blank before it."""
    row: sqlite3.Row | None = con.execute(
        "SELECT created FROM entries WHERE id = ?", (eid,)
    ).fetchone()
    return f" {row['created'][:10]}" if row is not None else ""


def _lately(con: sqlite3.Connection, sid: str, keys: list[str]) -> set[str]:
    """Those of `keys` marked as shown to `sid` within the last REPOINT_S (the
    `ts` of their `shown` rows; UTC text of one format, so text order = time)."""
    if not keys:
        return set()
    floor: str = (
        datetime.now(timezone.utc) - timedelta(seconds=REPOINT_S)
    ).isoformat(timespec="seconds")
    marks: str = ", ".join("?" * len(keys))
    try:
        return {
            r["key"] for r in con.execute(
                f"SELECT key FROM shown WHERE sid = ? AND ts >= ? AND key IN ({marks})",
                (sid, floor, *keys),
            )
        }
    except sqlite3.Error:
        return set()


def _of_the_file(hits: list[Line]) -> list[Line]:
    """`hits` of `_about` for a pointer: the decisions that name the file
    (`ref`) first, then the pinned ones an entry naming the file links (`via`).
    An unpinned `via` decision is left out: a task that changed many files
    links its stage's decisions, which says nothing about this file (on a real
    ledger: 27 such decisions for one hook file, none about it). `rk inforce
    --file` still lists them."""
    kept: list[Line] = [h for h in hits if h.why == "ref" or h.pin]
    return sorted(kept, key=lambda h: h.why != "ref")  # stable: ref first


def _untold(con: sqlite3.Connection, sid: str, hits: list[Line]) -> list[Line]:
    """Those of `hits` that a file pointer may name now: a pinned one again after
    REPOINT_S, any other never twice."""
    seen: set[str] = search.index.shown(con, sid, [f"e:{h.id}" for h in hits])
    told: set[str] = _lately(con, sid, [f"p:{h.id}" for h in hits if h.pin])
    return [
        h for h in hits
        if (f"p:{h.id}" not in told if h.pin else f"e:{h.id}" not in seen)
    ]


@_silent
def file_pointers(repo: Path, sid: str, path: str, budget: int = FILE_BUDGET) -> str:
    """The decisions in force about `path` (repo-relative, or absolute inside
    the repo), once per file and session, at most three: those that name the
    file, then pinned ones (marked `[pin]`) that an entry naming the file links
    (`_of_the_file`). Returns '' for "say nothing" and never raises."""
    if not sid or _recall_off(repo):
        return ""
    rel: str | None = _rel_path(repo, path)
    if rel is None:
        return ""
    with _Opened(repo) as con:
        key: str = f"f:{rel}"
        if _forgetful(con) or search.index.shown(con, sid, [key]):
            return ""
        name, hits = _about(con, repo, rel)
        claims: _Claims = _Claims(con)
        hits = claims.current(_of_the_file(hits))  # never a replaced one
        new: list[Line] = _untold(con, sid, hits)[:POINTER_MAX]
        block: _Block = _Block(FILE_HEAD.format(path=name), budget)
        keys: list[str] = _point(block, new, [
            f": {clip(h.title, ALL)}{claims.remark(h.id, h.pin)}" for h in new
        ])
        _mark(con, repo, sid, [key, *keys])
        return block.text() if keys else ""


# ---- search by meaning --------------------------------------------------------------


def _setup(repo: Path) -> str:
    """The setup of search by meaning that pm/config.json names; '' without the key or
    with an unreadable config (D-250: nothing loaded)."""
    try:
        setup: object = core.config.read_config(repo).get("semantic")
    except core.model.LedgerError:
        return ""
    return setup if isinstance(setup, str) else ""


def _semantic(
    repo: Path, con: sqlite3.Connection, quiet: bool = False
) -> tuple[Provider | None, str]:
    """(provider, model) when pm/config.json names a semantic setup that is
    ready and every entry has a vector (`_provider`); (None, the reason) when not,
    the reason also as one stderr line when the user can fix it: packages missing or
    broken, model folder, unknown setup (D-356: never on a machine that cannot run
    the runtime) and not `quiet`; (None, "") without a setup. rk find and the
    viewer's search use it (D-668), the hooks never do (D-303)."""
    setup: str = _setup(repo)
    if not setup:
        return None, ""
    try:
        folder, why = search.semantic.ready(setup)
        if folder is not None:
            return _provider(con, folder)
        fixable: bool = not why.startswith(search.semantic.UNSUPPORTED)
    except Exception as e:  # never costs the word answer
        # an installed runtime that breaks is fixable: say so
        why, fixable = _reason(e), True
    if fixable and not quiet:  # the word answer says why meaning is missing (DB-206)
        print(f"semantic: word results only ({why}); rk semantic status",
              file=sys.stderr)
    return None, why


def _provider(
    con: sqlite3.Connection, folder: Path
) -> tuple[Provider | None, str]:
    """(provider, model) of the model in `folder`, after embedding up to 64 missing
    entries; (None, the reason) while some still lack a fresh vector (D-349: a partial
    vector list would lift the oldest entries) or the index can keep none."""
    if search.index.is_memory(con):
        return None, IN_MEMORY
    embed: Callable[[list[str], bool], list[bytes]] = search.vectors.load(folder)
    docs: list[tuple[str, str]] = search.index.docs(con)
    left: int = search.vectors.embed(con, folder.name, embed, docs)[1]
    if left:
        return None, PARTIAL.format(fresh=len(docs) - left, n=len(docs))
    return search.vectors.provider(con, folder.name, embed), folder.name


# ---- what a search found ------------------------------------------------------------

# the frozen keys of a line in --json, in their order; `_Found.as_json` adds the others
JSON_KEYS: tuple[str, ...] = (
    "id", "type", "status", "inforce", "pin", "owner", "stage", "title"
)


@dataclass
class _Found:
    """The answer of find and inforce (frozen shapes, design 3.5).
    The number of a line (--json: `score`) is the value the list is ordered
    by, as a share of the first line's; a line moved down (a replaced
    decision) never shows more than the line above it. `rel` stays the plain
    match."""

    lines: list[Line]
    limit: int  # so many are shown, 0: all
    backend: str
    what: str = ""  # what was asked for
    # how many events match and are left out, a key of --json only when there are any
    events: int = 0
    semantic: str = ""  # why rk find did not blend; --explain ends with it
    # inforce only, in --json the keys "suspects" and "same_subject"
    suspects: list[tuple[str, str]] | None = None
    alike: list[list[str]] | None = None  # same-subject groups, the newest last

    def shown(self) -> list[tuple[Line, float]]:
        """The lines that are shown, each with its number."""
        top: float = self.lines[0].score if self.lines else 0.0
        out: list[tuple[Line, float]] = []
        last: float = 1.0
        for x in self.lines if self.limit <= 0 else self.lines[:self.limit]:
            last = min(last, x.score / top if top > 0 else 0.0)
            out.append((x, last))
        return out

    def as_json(self) -> dict[str, object]:
        """What `--json` prints."""
        out: dict[str, object] = {
            "hits": [self._hit(x, num) for x, num in self.shown()],
            "total": len(self.lines),
            "backend": self.backend,
        }
        if self.suspects is not None:
            out["suspects"] = [list(p) for p in self.suspects]
            out["same_subject"] = self.alike or []
        if self.events:
            out["events"] = self.events
        return out

    @staticmethod
    def _hit(x: Line, num: float) -> dict[str, object]:
        """One line for `--json`: the frozen keys, then those that it has."""
        d: dict[str, object] = {k: getattr(x, k) for k in JSON_KEYS}
        d.update(rel=round(x.rel, 4), score=round(num, 2), terms=list(x.terms))
        if x.why:
            d["why"] = x.why
        if x.meaning and x.cos is not None:
            d["cos"] = round(x.cos, 4)
        if x.newer:
            d["replaced_by"] = x.newer
        if x.alike:
            d["same_subject_as"] = x.alike
        return d

    def show(self, footer: str, explain: bool = False) -> None:
        """Prints it for people. `footer`: how to see the lines that the limit cut;
        `explain`: also what matched, and the backend, that one on no match too."""
        if not self.lines:
            print(NO_MATCH.format(what=self.what))
        shown: list[tuple[Line, float]] = self.shown()
        for x, num in shown:
            print(_hit_line(x, num))
            if explain:
                self._explain(x)
        if len(shown) < len(self.lines):
            print(f"{len(shown)} of {len(self.lines)} {footer}")
        if explain and (self.lines or self.semantic):
            why: str = f"; semantic: {self.semantic}" if self.semantic else ""
            print(f"backend: {self.backend}{why}")
        for old, new in self.suspects or []:
            print(SUSPECT.format(old=old, new=new))
        for group in self.alike or []:
            print(SAME_SUBJECT.format(ids=", ".join(group), new=group[-1]))

    def _explain(self, x: Line) -> None:
        """Prints what matched in a line, and its ranks when meaning was blended in."""
        print(f"  terms: {_tagged(x)}")
        if any(y.meaning for y in self.lines):
            cos: str = "-" if x.cos is None else f"{x.cos:.3f}"
            print(f"  ranks: word {x.word or '-'} meaning {x.meaning or '-'} cos {cos}")


# ---- rk find ------------------------------------------------------------------------


def find_lines(
    con: sqlite3.Connection, text: str, types: tuple[str, ...] = (),
    inforce: bool = False, stage: str = "", sid: str = "",
    semantic: Provider | None = None, events: bool = False,
) -> list[Line]:
    """The lines `rk find` and the viewer's search list, best first: the index
    search (`stage`: a stage reference or '', `sid`: the session whose claimed
    stage ranks first, `semantic`: the provider, only from `_blended`, `events`:
    list the type event too), a replaced decision moved below its newest. The one
    copy of these steps."""
    hits: list[search.index.Hit] = search.index.search(
        con, text,types=types, inforce=inforce,
        stage=_stage_ref(con, stage) if stage else "",
        ctx_stage=search.index.claimed_stage(con, sid), limit=ALL, semantic=semantic,
        events=events,
    )
    return _demote(con, [_from_hit(h) for h in hits])


def _events_left_out(con: sqlite3.Connection, text: str, stage: str = "") -> int:
    """How many events the words of `text` match (D-641: a search skips them)."""
    return len(search.index.search(
        con, text, types=("event",), stage=_stage_ref(con, stage) if stage else "",
        limit=ALL,
    ))


def _blended(
    repo: Path, con: sqlite3.Connection, text: str, types: tuple[str, ...] = (),
    inforce_only: bool = False, stage: str = "", sid: str = "", events: bool = False,
    quiet: bool = False,
) -> tuple[list[Line], str, str]:
    """(find_lines with the matches by meaning, the backend, why there are none:
    "" when they are in or nobody asked for them)."""
    provider, said = _semantic(repo, con, quiet)
    failed: list[str] = []

    def guarded(query: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
        """The provider; the index falls back to words when it raises, so why it did
        is kept here."""
        assert provider is not None
        try:
            return provider(query, docs)
        except Exception as e:
            failed.append(_reason(e))
            raise

    found: list[Line] = find_lines(
        con, text, types, inforce_only, stage, sid, guarded if provider else None,
        events,
    )
    backend: str = search.index.backend(con)
    if any(x.meaning for x in found):
        return found, f"{backend}+vec:{said}", ""
    return found, backend, failed[0] if failed else "" if provider else said


def find_data(repo: Path, text: str, limit: int) -> dict[str, object]:
    """What `rk find --json --limit <limit> -- <text>` prints, returned (the
    viewer's /api/find); no type, stage or in-force filter."""
    with _Opened(repo) as con:
        own: bool = bool(core.model.own_event(repo))
        found, backend, _why = _blended(
            repo, con, text, sid=core.model.session_id(), events=own, quiet=True
        )
        left: int = 0 if own else _events_left_out(con, text)
        return _Found(found, limit, backend, events=left).as_json()


def _find_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk find."""
    p: argparse.ArgumentParser = _add_command(
        commands, common, "find", "Ranked lookup over every entry; a line is "
        "<ID> <state> <0.00-1.00> <title> [pin,S-n]."
    )
    p.add_argument("text", nargs="+", metavar="TEXT")
    p.add_argument("--type", default="")
    p.add_argument("--in-force", action="store_true",
                   help="only decisions in force (status done)")
    p.add_argument("--stage", default="")
    p.add_argument("--limit", type=int, default=10, help="0: all")
    p.add_argument("--json", action="store_true")
    p.add_argument("--explain", action="store_true",
                   help="the matched terms per hit, and the backend")


def _cmd_find(a: argparse.Namespace) -> int:
    """rk find: the ranked list, and how many events it left out."""
    repo: Path = _repo(a)
    text: str = " ".join(a.text)
    with _Opened(repo) as con:
        own: bool = bool(core.model.own_event(repo))
        lines, backend, why = _blended(
            repo, con, text, (a.type,) if a.type else (), a.in_force,
            a.stage or "", _sid(a), own,
        )
        note_search(repo, _sid(a))
        left: int = (
            0 if own or a.type or a.in_force
            else _events_left_out(con, text, a.stage or "")
        )
    found: _Found = _Found(lines, a.limit, backend, text, left, why)
    if a.json:
        print(json.dumps(found.as_json()))
        return 0
    found.show("(--limit 0: all; --explain: matched terms)", a.explain)
    if left:
        what: str = "1 event also matches" if left == 1 else f"{left} events also match"
        stage: str = f" --stage {a.stage}" if a.stage else ""
        print(f"{what}: rk find {shlex.quote(text)} --type event{stage}")
    return 0


# ---- rk inforce ---------------------------------------------------------------------


def _inforce_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk inforce."""
    p: argparse.ArgumentParser = _add_command(
        commands, common, "inforce", "Decisions in force: all, those matching TEXT, "
        "or those that name a file (ref: directly; via <ID>: through a linked entry); "
        "then a suspect: line per decision another one says it replaces."
    )
    p.add_argument("text", nargs="*", metavar="TEXT")
    p.add_argument("--file", default=None, metavar="PATH")
    p.add_argument("--stage", default="")
    p.add_argument("--pinned", action="store_true")
    p.add_argument("--limit", type=int, default=20, help="0: all")
    p.add_argument("--json", action="store_true")


def _inforce_file(
    con: sqlite3.Connection, repo: Path, a: argparse.Namespace
) -> tuple[list[Line], str]:
    """The decisions about the file --file names, and what was asked for; says which
    file is meant when it is not the one of that name at the root."""
    typed: str = from_here(repo, a.file)
    rel: str | None = _rel_path(repo, typed)
    if rel is None:
        raise RecallError(f"--file {a.file}: not a path inside the repo")
    key, found = _about(con, repo, rel)
    if a.file not in (typed, key) and not a.json:
        print(f"file: {key}")  # one of that name may lie at the root too
    return found, f"--file {rel}"


def _inforce_lines(
    con: sqlite3.Connection, repo: Path, a: argparse.Namespace, stage: str
) -> tuple[list[Line], str]:
    """The decisions that --file or TEXT ask for, else all (pinned first, then the most
    cited, then the newest); and what was asked for."""
    if a.file is not None:
        return _inforce_file(con, repo, a)
    if a.text:
        what: str = " ".join(a.text)
        hits: list[search.index.Hit] =search.index.search(
            con, what, types=("decision",), inforce=True, stage=stage,
            ctx_stage=search.index.claimed_stage(con, _sid(a)), limit=ALL,
        )
        return [_from_hit(h) for h in hits], what
    rows: sqlite3.Cursor = con.execute(
        "SELECT * FROM entries WHERE inforce = 1 ORDER BY pin DESC, "
        "cited DESC, created DESC, rid DESC"
    )
    return [_from_row(r) for r in rows], "decisions in force"


def _cmd_inforce(a: argparse.Namespace) -> int:
    """rk inforce: the decisions in force (`_inforce_lines`); then one `suspect:`
    line per listed decision that another one says it replaces, and one `same
    subject?:` line per group of listed decisions whose titles start alike."""
    repo: Path = _repo(a)
    with _Opened(repo) as con:
        stage: str = _stage_ref(con, a.stage) if a.stage else ""
        lines, what = _inforce_lines(con, repo, a, stage)
        if a.text or a.file is not None:
            note_search(repo, _sid(a))
        lines = _demote(con, [
            x for x in lines
            if x.inforce and (not a.pinned or x.pin) and (not stage or x.stage == stage)
        ])
        found: _Found = _Found(lines, a.limit, search.index.backend(con), what)
        listed: set[str] = {x.id for x, _ in found.shown()}
        found.suspects = [p for p in search.index.suspects(con) if listed & {*p}]
        found.alike = [
            [*reversed(olds), new]  # the oldest first, the newest last
            for new, olds in _older(_same_subject(con)).items()
            if listed & {new, *olds}
        ]
    if a.json:
        print(json.dumps(found.as_json()))
    else:
        found.show("(--limit 0: all)")
    return 0


# ---- rk brief, rk focus -------------------------------------------------------------


def _brief_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk brief."""
    p: argparse.ArgumentParser = _add_command(
        commands, common, "brief",
        "The decisions in force as the session-start hook prints them.",
    )
    p.add_argument("--sid", default=None, help=f"default: {ledger.constants.SID_NAMES}")
    p.add_argument("--budget", type=int, default=BRIEF_BUDGET, help="characters")


def _cmd_brief(a: argparse.Namespace) -> int:
    """rk brief: prints it, or nothing when there is nothing in force."""
    with _Opened(_repo(a)) as con:
        text: str = brief(con, _sid(a), a.budget)[0]
    if text:
        print(text)
    return 0


def _focus_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk focus."""
    p: argparse.ArgumentParser = _add_command(
        commands, common, "focus",
        "Where a session stands: stage, running, staged, needs you, last.",
    )
    p.add_argument("--sid", default=None, help=f"default: {ledger.constants.SID_NAMES}")
    p.add_argument("--compact", action="store_true",
                   help="as printed after a compaction")


def _cmd_focus(a: argparse.Namespace) -> int:
    """rk focus: prints it; without a session id only a line on stderr."""
    if not _sid(a):  # nobody can be said to claim, run or log anything
        print(f"rk focus: no session id ({ledger.constants.SID_NAMES} is not set); "
              "give --sid SID", file=sys.stderr)
        return 0
    with _Opened(_repo(a)) as con:
        text: str = focus(con, _sid(a), compact=a.compact)
    if text:
        print(text)
    return 0


# ---- rk pin, rk unpin ---------------------------------------------------------------
# They change the ledger, the rest of this file reads it: one block, so that it can move
# to entry_ops (T-691). From above it uses _repo, _Opened, RecallError, Line, _from_row
# and _hit_line; from below _add_command.

# rk pin --suggest: a decision worded as a rule, or one that other entries link
RULE_WORDS: tuple[str, ...] = ("always", "never", "only", "every", "must", "default")
RULE_WEIGHT: int = 3  # one rule word in a title counts like three links
LINKS_CAP: int = 5  # links counted at most: a spec approval every task links is no rule
SUGGEST_MAX: int = 15
SUGGEST_HINT: str = 'rk pin <ID> --note "<why>"'
SUGGEST_NONE: str = (
    "no candidates: no unpinned decision in force is linked by another entry or "
    "worded as a rule"
)


def _pin_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk pin and rk unpin."""
    for name in ("pin", "unpin"):
        p: argparse.ArgumentParser = _add_command(
            commands, common, name, "A pinned decision in force leads every session "
            "brief; written as a set event with the boolean field pin."
        )
        p.add_argument("ids", nargs="*", metavar="ID")
        p.add_argument("--note", default=None, metavar="WHY")
        if name == "pin":
            p.add_argument(
                "--suggest", action="store_true",
                help="list candidates (decisions others link or worded as a "
                "rule); writes nothing",
            )


def _pin_score(r: sqlite3.Row) -> tuple[int, str]:
    """How much speaks for a pin, and what: the entries linking it (LINKS_CAP at most)
    + RULE_WEIGHT per rule word in its title. ponytail: a word list and a link count, no
    judgement; the user picks."""
    said: set[str] = {w.strip(".,;:!?()'\"") for w in r["title"].lower().split()}
    words: list[str] = [w for w in RULE_WORDS if w in said]
    cited: list[str] = [f"cited {r['cited']}"] if r["cited"] else []
    score: int = min(int(r["cited"]), LINKS_CAP) + RULE_WEIGHT * len(words)
    return score, ", ".join([*cited, *words])


def _suggest(repo: Path) -> int:
    """`rk pin --suggest`: read-only. The unpinned decisions in force that speak
    for a pin, best first, the newest first among equals; SUGGEST_MAX at most. Each
    in the find line shape (the number: its share of the best score), then why."""
    with _Opened(repo) as con:
        rows: list[sqlite3.Row] = con.execute(
            "SELECT * FROM entries WHERE inforce = 1 AND pin = 0 "
            "ORDER BY created DESC, rid DESC"
        ).fetchall()
    scored: list[tuple[int, Line]] = []
    for r in rows:
        score, why = _pin_score(r)
        if score:
            scored.append((score, replace(_from_row(r), why=why)))
    scored.sort(key=lambda p: -p[0])  # stable: the newest stays first among equals
    if not scored:
        print(SUGGEST_NONE)
        return 0
    for score, x in scored[:SUGGEST_MAX]:
        print(_hit_line(x, score / scored[0][0]))
    print(SUGGEST_HINT)
    return 0


def _named_once(state: core.model.State, refs: list[str]) -> list[str]:
    """The ids that `refs` name, each once; one unknown refuses them all, and the
    message names every unknown one."""
    ids: list[str] = []
    bad: list[str] = []
    for ref in refs:
        try:
            ids.append(core.model.resolve(state, ref))
        except core.model.LedgerError as e:
            bad.append(str(e))
    if bad:
        raise core.model.LedgerError("; ".join(bad) + "; nothing written")
    return list(dict.fromkeys(ids))


def _checked_who(a: argparse.Namespace) -> str:
    """Who pins or unpins; refuses a call without an ID, and a --note without text."""
    if not a.ids:
        raise RecallError(
            f"rk {a.cmd} needs an ID" + (
                "; rk pin --suggest lists candidates" if a.cmd == "pin" else "")
        )
    who: str = core.model._name(a.who, "--who")
    if a.note is not None and not a.note.strip():
        raise RecallError("--note needs text: why it is pinned or unpinned")
    return who


def _cmd_pin(a: argparse.Namespace) -> int:
    """pin / unpin: one `set` event {"pin": true|false} per entry that changes;
    an unknown id refuses the whole call, an entry already in that state writes
    nothing. `pin --suggest` lists candidates instead (`_suggest`)."""
    repo: Path = _repo(a)
    if getattr(a, "suggest", False):
        if a.ids:
            raise RecallError("--suggest takes no ID: it lists candidates to pin")
        return _suggest(repo)
    who: str = _checked_who(a)
    want: bool = a.cmd == "pin"
    said: list[str] = []

    def events(state: core.model.State) -> list[dict[str, object]]:
        """The events that pin or unpin what is not yet so; notes a line for each
        entry in `said`."""
        said.clear()
        made: list[dict[str, object]] = []
        for eid in _named_once(state, a.ids):
            e: core.model.Entry = state[eid]
            if bool(e.extra.get("pin")) == want:
                said.append(f"{eid} is {'already' if want else 'not'} pinned")
                continue
            f: dict[str, object] = {"pin": want}
            if a.note is not None:
                f["note"] = ledger.inputs._note_plus(e.note, a.note.strip())
            made.append(core.model.make_event(who, "set", eid, f))
            said.append(f"{'pinned' if want else 'unpinned'} {eid}: {e.title}")
        return made

    core.store.append(repo, events)
    for line in said:
        print(line)
    return 0


# ---- rk index -----------------------------------------------------------------------


def _index_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk index."""
    p: argparse.ArgumentParser = _add_command(
        commands, common, "index", "The derived index (pm/.index): status (default), "
        "rebuild, drop, path."
    )
    p.add_argument("action", nargs="?", default="status",
                   choices=("status", "rebuild", "drop", "path"))
    p.add_argument("--embed", action="store_true",
                   help="then embed every entry without a fresh vector (meaning-"
                   "based search: the `semantic` key of pm/config.json)")


def _drop_index(folder: Path) -> int:
    """rk index drop: deletes the index files; it is derived, the next read rebuilds
    it. Refuses when a file cannot be deleted."""
    files: list[Path] = sorted(folder.glob("index.sqlite*")) if folder.is_dir() else []
    for f in files:
        try:
            f.unlink()
        except OSError as e:
            raise RecallError(f"{f.name} in {folder} stays: {e.strerror}") from None
    if files:
        try:
            folder.rmdir()
        except OSError:
            pass  # something else lives there: leave it
    print("index: dropped" if files else "index: nothing to drop")
    return 0


def _refresh(con: sqlite3.Connection, repo: Path, anew: bool) -> str:
    """Brings the index up to the ledger, or builds it `anew`; what that took."""
    if anew:
        t0: float = time.monotonic()
        search.index.rebuild(con, repo)
        return f"{int((time.monotonic() - t0) * 1000)} ms"
    state: str = search.index.sync(con, repo)
    kb: int = round((repo / ledger.constants.LEDGER_REL).stat().st_size / 1024)
    return f"{state} (ledger {kb} KB)"


def _embed_index(con: sqlite3.Connection, setup: str) -> int:
    """rk index --embed: a vector for every entry without a fresh one. Prints the count
    or why there is none; 1 when some entry still lacks one."""
    if not setup:
        print('vectors: off (no "semantic" key in pm/config.json; rk semantic on)')
        return 1
    folder, why = search.semantic.ready(setup)
    if folder is not None and search.index.is_memory(con):
        folder, why = None, IN_MEMORY
    if folder is None:
        print(f"vectors: {why}")
        return 1
    docs: list[tuple[str, str]] = search.index.docs(con)
    try:
        emb: Callable[[list[str], bool], list[bytes]] = search.vectors.load(folder)
        written, left = search.vectors.embed(con, folder.name, emb, docs, cap=None)
    except Exception as e:  # a load or embedder error: one line (crit7 F4)
        print(f"vectors: {_reason(e)}")
        return 1
    fresh: int = search.vectors.count(con, folder.name, docs)
    print(f"vectors: {written} new, {fresh} of {len(docs)} entries ({folder.name})")
    return 1 if left else 0  # left: another session held the write lock


def _cmd_index(a: argparse.Namespace) -> int:
    """rk index: path and drop, or the index brought up to date and what it holds."""
    repo: Path = _repo(a)
    folder: Path = search.index.index_dir(repo)
    if a.embed and a.action not in ("status", "rebuild"):
        raise RecallError("--embed goes with status or rebuild")
    if a.action == "path":
        print(folder)
        return 0
    if a.action == "drop":
        return _drop_index(folder)
    damaged: bool = search.index.damaged(repo)  # asked first: to open it mends it
    with _Opened(repo, sync=False) as con:
        if damaged and search.index.is_memory(con):
            print(INDEX_HELD)
            return 1
        setup: str = _setup(repo)
        if damaged:
            print(INDEX_MENDED_EMBED if setup and not a.embed else INDEX_MENDED)
        took: str = _refresh(con, repo, a.action == "rebuild")
        n: int = con.execute("SELECT count(*) FROM entries").fetchone()[0]
        m: int = con.execute("SELECT count(*) FROM events").fetchone()[0]
        print(f"index: {n} entries, {m} events, {search.index.backend(con)}, {took}")
        # without --embed neither vectors.py nor semantic.py is loaded (D-303)
        return _embed_index(con, setup) if a.embed else 0


# ---- the commands -------------------------------------------------------------------


def _add_command(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser, name: str, text: str,
) -> argparse.ArgumentParser:
    """The parser of the command `name`; `text`: what its --help says."""
    return commands.add_parser(
        name, parents=[common], allow_abbrev=False, description=text
    )


def _parser() -> argparse.ArgumentParser:
    """The parser of all commands of this file."""
    common: argparse.ArgumentParser = argparse.ArgumentParser(
        add_help=False, allow_abbrev=False
    )
    common.add_argument("--repo", type=Path, default=None)
    common.add_argument("--who", default="lead")
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk", allow_abbrev=False
    )
    commands: argparse._SubParsersAction[argparse.ArgumentParser] = p.add_subparsers(
        dest="cmd", required=True
    )
    for options in (
        _find_options, _inforce_options, _brief_options, _focus_options, _pin_options,
        _index_options,
    ):
        options(commands, common)
    return p


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "find": _cmd_find, "inforce": _cmd_inforce, "brief": _cmd_brief,
    "focus": _cmd_focus, "pin": _cmd_pin, "unpin": _cmd_pin, "index": _cmd_index,
}


def main(argv: list[str]) -> int:
    """Runs the command in `argv`, prints what refuses it; the exit code."""
    a: argparse.Namespace = _parser().parse_args(argv)
    try:
        return HANDLERS[a.cmd](a)
    except (RecallError, core.model.LedgerError) as e:
        print(f"error: {e}")
        return 1
    except sqlite3.Error as e:  # `rk index` asks the file itself: busy, read-only
        print(f"error: the index: {e} (try again; `rk index drop` removes it, the "
              "next command builds a new one)")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
