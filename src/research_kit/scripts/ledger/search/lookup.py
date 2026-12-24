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
import json
import os
import posixpath
import re
import shlex
import sqlite3
import sys
import time
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, search

COMMANDS: tuple[str, ...] = (
    "find", "inforce", "brief", "focus", "index", "pin", "unpin"
)
LEDGER_REL: str = "pm/ledger.jsonl"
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
GATE_REL: float = 0.34  # the pointer gate's floor; search.index.GATE_REL wins when set
GATE_TERMS: int = 2  # matched terms a pointer needs without a mention
GATE_TITLE: int = 4  # matched title words that are a strong match, rare or not
# a term is rare when one entry in RARE_SHARE holds it, or RARE_MIN entries: on a
# small ledger a decision, its task, the review and a follow-up share its words
RARE_SHARE: int = 40
RARE_MIN: int = 4
REPOINT_S: int = 30 * 60  # a file pointer names a pinned decision again after this
MENTION: str = "="  # rkindex: prefix in Hit.terms of an exact mention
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


# ---- modules, repo, small helpers ---------------------------------------------


def _repo(a: argparse.Namespace) -> Path:
    found: Path = (
        core.model.find_repo(a.repo, explicit=True) if a.repo
        else core.model.find_repo(Path.cwd())
    )
    return found


def _sid(a: argparse.Namespace) -> str:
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


def _words(x: Line) -> list[str]:
    """The matched query terms of a hit, without its exact mentions."""
    return [t for t in x.terms if not t.startswith(MENTION)]


def _from_hit(h: Any) -> Line:
    """A search.index.Hit as a Line."""
    return Line(
        id=h.id, type=h.type, status=h.status, inforce=bool(h.inforce),
        pin=bool(h.pin), owner=h.owner, stage=h.stage, title=h.title,
        rel=float(h.rel), score=float(h.score), terms=tuple(h.terms),
        why=h.why, head=tuple(h.head), word=h.word, meaning=h.meaning, cos=h.cos,
    )


def _from_row(r: sqlite3.Row) -> Line:
    return Line(
        id=r["id"], type=r["type"], status=r["status"], inforce=bool(r["inforce"]),
        pin=bool(r["pin"]), owner=r["owner"], stage=r["stage"], title=r["title"],
        rel=1.0, score=1.0, terms=(),
    )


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
        f"{t}(t)" if t.startswith(MENTION) or t in x.head else f"{t}(n)"
        for t in x.terms
    ]
    return " ".join(out) or "-"


def _suspects(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """(decision still in force, decision that says it replaces it) pairs."""
    found: list[tuple[str, str]] = search.index.suspects(con)
    return found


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
    pairs: list[tuple[str, str]] = getattr(search.index, "chains", lambda con: [])(con)
    return {old: new for old, new in pairs if old != new}


def _older(newest: dict[str, str]) -> dict[str, list[str]]:
    """Newest member -> the ids it is newer than, the highest number first."""
    out: dict[str, list[str]] = {}
    for old, new in newest.items():
        out.setdefault(new, []).append(old)
    for olds in out.values():
        olds.sort(key=lambda i: -int(i.rsplit("-", 1)[-1]))
    return out


def _remark(
    newest: dict[str, str], older: dict[str, list[str]], eid: str, pinned: bool,
    was: dict[str, list[str]] | None = None,
) -> str:
    """What a pointer or brief line adds about a replacement in words: the
    newest decision names what it says it replaces; a pinned decision that a
    newer one says it replaces (printed all the same) names that one. `was`:
    as `older`, for the replaced decisions the prompt named by their id."""
    out: str = NEWER_NOTE.format(olds=", ".join(older[eid])) if eid in older else ""
    if pinned and eid in newest:
        out += OLDER_HINT.format(new=newest[eid])
    if was and eid in was:
        out += REPLACES_NOTE.format(olds=", ".join(was[eid]))
    return out


def _successors(
    con: sqlite3.Connection, lines: list[Line], newest: dict[str, str]
) -> dict[str, str]:
    """Each replaced decision among `lines` (`rk supersede`; the gate lets one
    through only when named by its id) -> the decision to show for it: the end
    of its chain, as `rk trace` follows it, or the one that says it replaces
    that end. A pinned end is shown itself."""
    olds: list[str] = [x.id for x in lines if not x.inforce]
    if not olds:
        return {}
    from research_kit.scripts.ledger import story  # here: it imports this module

    ents: dict[str, dict[str, Any]] = {
        r["id"]: json.loads(r["json"])
        for r in con.execute(
            "SELECT id, json FROM entries WHERE type = 'decision'"
        )
    }
    out: dict[str, str] = {}
    for old in olds:
        end: str = story.trace._chain(ents, old)[-1]
        pinned: bool = ents[end]["extra"].get("pin") is True
        out[old] = end if pinned else newest.get(end, end)
    return out


def _current(
    con: sqlite3.Connection, lines: list[Line], newest: dict[str, str],
    ends: dict[str, str] | None = None,
) -> list[Line]:
    """`lines` with every replaced decision swapped for the newest member (at
    its place, with its match), each entry once. A pinned decision is never
    swapped: the user pinned that rule, so it is printed itself (with a hint,
    `_remark`), whatever a newer decision says. `ends` (`_successors`): the
    formally replaced ones, pinned or not; left out when what would take its
    place is not in force."""
    out: list[Line] = []
    for x in lines:
        new: str | None = (ends or {}).get(x.id) or (
            None if x.pin else newest.get(x.id)
        )
        if new:
            row: sqlite3.Row | None = con.execute(
                "SELECT * FROM entries WHERE id = ?", (new,)
            ).fetchone()
            if row is None or not row["inforce"]:
                continue
            y: Line = _from_row(row)
            y.rel, y.score, y.terms, y.head, y.why = (
                x.rel, x.score, x.terms, x.head, x.why
            )
            x = y
        if all(x.id != o.id for o in out):
            out.append(x)
    return out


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
        mine: int = place[x.id]
        return (max(mine, place.get(x.newer, -1)), 1 if x.newer else 0, mine)

    return sorted(found, key=key)


def _stage_ref(con: sqlite3.Connection, ref: str) -> str:
    """S-n for `ref`: a stage id, its title, or its code (`07` of `07-kind-topic`)."""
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
        key = next((t[len(MENTION):] for t in x.terms if t.startswith(MENTION)), key)
        x.why = x.why or "ref"
        if x.inforce:
            found.append(x)
    return key, found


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


# ---- brief, focus, anchor -------------------------------------------------------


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
    if not rows:
        return "", []
    stage: str = search.index.claimed_stage(con, sid) if sid else ""
    newest: dict[str, str] = _newest(con)
    older: dict[str, list[str]] = _older(newest)
    by_id: dict[str, sqlite3.Row] = {r["id"]: r for r in rows}
    reserve: int = len(BRIEF_MORE.format(n=len(rows))) + 1
    room: int = budget - len(BRIEF_HEAD) - reserve
    if room < 0:
        return "", []

    def current(seq: list[sqlite3.Row]) -> list[sqlite3.Row]:
        """`seq` with a replaced decision swapped for the newest, each once; a
        pinned one is never swapped, so nothing unpinned enters `pinned:`."""
        got: dict[str, sqlite3.Row] = {}
        for r in seq:
            if not r["pin"]:
                r = by_id.get(newest.get(r["id"], ""), r)
            got.setdefault(r["id"], r)
        return list(got.values())

    def line(r: sqlite3.Row, pinned: bool = False, dated: bool = False) -> str:
        date: str = f" {r['created'][:10]}" if dated else ""
        title: str = clip(r["title"], ALL if pinned else DECISION_CLIP)
        note: str = _remark(newest, older, r["id"], bool(r["pin"]))
        return f"- {r['id']} {r['owner']}{date}: {title}{note}"

    pins: list[sqlite3.Row] = sorted(
        current([r for r in rows if r["pin"]]), key=lambda r: -int(r["cited"])
    )
    out: list[str] = []
    ids: list[str] = []
    if not pins and len(BRIEF_COLD) + 1 <= room:  # a ledger nobody pinned in yet
        out.append(BRIEF_COLD)
        room -= len(BRIEF_COLD) + 1
    heads: list[str] = [line(r, pinned=True) for r in pins]
    while heads and len("pinned:") + 1 + sum(len(x) + 1 for x in heads) > room:
        heads.pop()  # a tiny budget: the least cited pinned ones are counted only
    if heads:
        room -= len("pinned:") + 1 + sum(len(x) + 1 for x in heads)
        out.append("pinned:")
        for r, head in zip(pins, heads):
            out.append(head)
            ids.append(r["id"])
            desc: str = clip(str(json.loads(r["json"]).get("desc") or ""), DESC_CLIP)
            more: str = f"    {r['id']}: {desc}"  # ledger text: framed by its id
            if desc and len(more) + 1 <= room:
                out.append(more)
                room -= len(more) + 1
    if pins_only:
        return ("\n".join([BRIEF_HEAD, *out]), ids) if ids else ("", [])
    rest: list[sqlite3.Row] = [
        r for r in current([r for r in rows if not r["pin"]])
        if r["id"] not in ids and r["id"] not in skip
    ]
    mine: list[sqlite3.Row] = [r for r in rest if stage and r["stage"] == stage]
    tiers: list[tuple[str, list[str], list[str]]] = [
        (f"stage {stage}:", [line(r) for r in mine], [r["id"] for r in mine]),
    ]
    late: list[sqlite3.Row] = [
        r for r in rest if not (stage and r["stage"] == stage)
    ][:RECENT_MAX]
    tiers.append(
        ("recent:", [line(r, dated=True) for r in late], [r["id"] for r in late])
    )
    full: bool = len(heads) < len(pins)
    for name, texts, names in tiers:
        for k, text in enumerate(texts):
            need: int = len(text) + 1 + (len(name) + 1 if k == 0 else 0)
            if full or need > room:
                full = True
                break
            out += [name, text] if k == 0 else [text]
            ids.append(names[k])
            room -= need
    left: int = len(rows) - len(set(ids) | (set(skip) & by_id.keys()))
    if not ids:
        return "", []
    tail: list[str] = [BRIEF_MORE.format(n=left)] if left else []
    return "\n".join([BRIEF_HEAD, *out, *tail]), ids


def _mine(
    con: sqlite3.Connection, status: str, stage: str, sid: str
) -> list[sqlite3.Row]:
    """Entries of `status` in the claimed stage, plus those whose last event
    carries this session id; newest first."""
    found: list[sqlite3.Row] = con.execute(
        "SELECT id, title, owner, updated, json FROM entries WHERE status = ? "
        "AND type != 'stage' AND ((? != '' AND stage = ?) OR (? != '' AND "
        "last_line IN (SELECT line FROM events WHERE sid = ?))) "
        "ORDER BY updated DESC, rid DESC",
        (status, stage, stage, sid, sid),
    ).fetchall()
    return found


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
    note: str = f"ledger records; {FOCUS_COMPACT}" if compact else "ledger records"
    tok: str = core.model.sid_token(sid)  # D-497
    head: list[str] = [f"[rk focus] session {tok} ({note})"]
    if stage:
        row: sqlite3.Row | None = con.execute(
            "SELECT title FROM entries WHERE id = ?", (stage,)
        ).fetchone()
        name: str = clip(row["title"] if row is not None else "", TITLE_CLIP)
        head.append(f"stage: {stage} {name} (claimed by {tok})")
    else:
        head.append("stage: none claimed")

    def title(r: sqlite3.Row) -> str:
        return clip(r["title"], TITLE_CLIP)

    running: list[str] = []
    for r in _mine(con, "running", stage, sid):
        since: str = str(json.loads(r["json"]).get("started") or r["updated"])
        running.append(f"- {r['id']} {r['owner']} {_age(since, now)}: {title(r)}")
    staged: list[str] = []
    for r in _mine(con, "staged", stage, sid):
        branch: str = str(json.loads(r["json"]).get("branch") or "")
        where: str = f"on {branch}" if branch else r["owner"]
        staged.append(f"- {r['id']} {where}: {title(r)}")
    asks: list[str] = [
        f"- {r['id']} user: {title(r)}"
        for r in con.execute(
            "SELECT id, title FROM entries WHERE status = 'open' AND owner = 'user' "
            "AND type != 'stage' AND stage = ? AND ? != '' "
            "ORDER BY created DESC, rid DESC", (stage, stage),
        )
    ]
    last: list[str] = [
        f"{_when(e['ts'], now)} {_verb(e['ev'], e['status'], e['keys'])} {e['id']}"
        for e in search.index.session_events(con, sid, LAST_EVENTS)
    ]
    parts: list[tuple[str, list[str], str]] = [
        ("running", running, "rk list --status running"),
        ("staged", staged, "rk list --status staged"),
        ("needs you", asks, "rk list --owner user"),
    ]
    caps: list[int] = [min(len(lines), LIST_MAX) for _, lines, _ in parts]

    def render() -> str:
        out: list[str] = list(head)
        for (name, lines, more), cap in zip(parts, caps):
            if not lines:
                continue
            out.append(f"{name} ({len(lines)}):")
            out += lines[:cap]
            if cap < len(lines):
                out.append(f"+{len(lines) - cap}: {more}")
        if last:
            out.append("last: " + " | ".join(last))
        return "\n".join(out)

    text: str = render()
    while len(text) > budget and max(caps, default=0) > 0:
        k: int = max(range(len(caps)), key=lambda i: (caps[i], i))  # longest part
        caps[k] -= 1
        text = render()
    return text if len(text) <= budget else ""


def _anchor(
    con: sqlite3.Connection, sid: str, budget: int, skip: Collection[str] = ()
) -> tuple[str, list[str]]:
    """The decisions this session added that are still in force and that no
    newer one replaces in words (a pinned one stays whatever is said), newest
    first: what a compaction summary must not contradict. `skip`: ids the
    pinned tier of the brief names. ('', []) when there is none or no room."""
    newest: dict[str, str] = _newest(con)
    older: dict[str, list[str]] = _older(newest)
    rows: list[sqlite3.Row] = [
        r for r in con.execute(
            "SELECT e.id, e.owner, e.title, e.pin FROM events v JOIN entries e ON "
            "e.id = v.id WHERE v.sid = ? AND v.ev = 'add' AND e.inforce = 1 "
            "ORDER BY v.line DESC", (sid,),
        ) if (r["pin"] or r["id"] not in newest) and r["id"] not in skip
    ][:ANCHOR_MAX]
    lines: list[str] = [ANCHOR_HEAD]
    ids: list[str] = []
    used: int = len(ANCHOR_HEAD)
    for r in rows:
        line: str = (
            f"- {r['id']} {r['owner']}: {clip(r['title'], DECISION_CLIP)}"
            f"{_remark(newest, older, r['id'], bool(r['pin']))}"
        )
        if used + 1 + len(line) > budget:
            break
        lines.append(line)
        ids.append(r["id"])
        used += 1 + len(line)
    return ("\n".join(lines), ids) if ids else ("", [])


# ---- the functions the hooks call ----------------------------------------------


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
            con: sqlite3.Connection = search.index.open_index(repo, sync=False)
            try:
                search.index.mark_shown(con, sid, keys)
            finally:
                con.close()
        except Exception:  # noqa: BLE001 - a lost mark only repeats a pointer
            pass


def _quiet(fn: Callable[[], str]) -> str:
    """fn(), or '' when it raises: a hook never fails for the recall part."""
    try:
        return fn()
    except Exception:  # noqa: BLE001 - by contract (design 4.4)
        return ""


def session_block(repo: Path, sid: str, mode: str, budget: int) -> str:
    """Focus, (after a compaction) the session's own decisions, the brief and one
    line of lookup commands, within `budget` characters. `mode`: 'start',
    'clear' or 'compact'; the last two forget what this session was shown.
    Returns '' for "say nothing" and never raises."""
    return _quiet(lambda: _session_block(repo, sid, mode, budget))


def _session_block(repo: Path, sid: str, mode: str, budget: int) -> str:
    if budget < MIN_BLOCK:
        return ""
    con: sqlite3.Connection = search.index.open_index(repo)
    try:
        if con.execute("SELECT 1 FROM entries LIMIT 1").fetchone() is None:
            return ""
        if sid and mode in ("clear", "compact"):
            search.index.forget_shown(con, sid)
        compact: bool = mode == "compact"
        left: int = budget - len(LOOKUP) - 1
        parts: list[str] = [focus(con, sid, min(FOCUS_BUDGET, left), compact)]
        left -= len(parts[0]) + 1
        ids: list[str] = []
        if compact and sid:
            # the pinned tier with its descriptions comes first: the anchor gets
            # what is left of the budget after it, and the brief leaves out what
            # the anchor names
            pinned, pin_ids = brief(con, sid, min(BRIEF_BUDGET, left), pins_only=True)
            hold: int = len(BRIEF_MORE.format(n=ALL)) + 2  # its last line, a gap
            text, ids = _anchor(
                con, sid, left - (len(pinned) + hold if pinned else 0), pin_ids
            )
            if text:
                parts.append(text)
                left -= len(text) + 1
        text, named = brief(con, sid, min(BRIEF_BUDGET, left), skip=ids)
        parts += [text, LOOKUP]
        out: str = "\n".join(p for p in parts if p)
        if len(out) > budget:
            return ""
        if sid:
            keys: list[str] = [f"e:{i}" for i in dict.fromkeys([*ids, *named])]
            _mark(con, repo, sid, [*keys, "focus"])
        return out
    finally:
        con.close()


def _forgetful(con: sqlite3.Connection) -> bool:
    """The in-memory fallback index: what was shown is not kept, so a pointer
    would come again on every prompt; pointers stay silent then."""
    return bool(search.index.is_memory(con))


class _Gate:
    """The pointer gate for one prompt: silence beats a wrong record
    (D-640). `passes`: in force, and an exact mention of the entry (its id, label
    or a path of it) or a strong match: relevant enough (`min_rel`; words no entry
    holds count against it), two or more matched terms, and one of them in the
    title and rare in this ledger, or GATE_TITLE of them in the title: fewer everyday
    words name no subject.
    A rare title term that is a word of the slash command's name needs no second.
    A pin changes nothing. Measured on 76 real prompts (T-509): 0.5 wrong records
    per 10 prompts instead of 4.9.
    A replaced decision passes only when named by its id (DB-300): `_current`
    puts the one that holds in its place."""

    def __init__(
        self, con: sqlite3.Connection, min_rel: float, command: frozenset[str]
    ) -> None:
        self.con: sqlite3.Connection = con
        self.min_rel: float = min_rel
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
        if not h.inforce:
            return (h.type, h.status) == ("decision", "superseded") and (
                MENTION + h.id in h.terms
            )
        words: list[str] = _words(h)
        if len(words) < len(h.terms):  # an exact mention
            return True
        if h.rel < self.min_rel:
            return False
        return len(h.head) >= GATE_TITLE or any(
            (len(words) >= GATE_TERMS or w in self.command) and self.rare(w)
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


def pointers(
    repo: Path, sid: str, text: str, kind: str = "prompt",
    budget: int = POINTER_BUDGET,
) -> str:
    """At most three decisions in force that the words of a prompt (`kind`
    'prompt', the only one) point at (`_Gate`), best match first, none twice in a
    session. A pinned one is marked `[pin]` and treated like the others (D-640).
    Returns '' for "say nothing" and never raises."""
    return _quiet(lambda: _pointers(repo, sid, text, kind, budget))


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
    _quiet(lambda: _note(repo, sid, TURN, SEARCHED, STOPPED))


def note_search(repo: Path, sid: str) -> None:
    """This session searched the ledger (rk find, rk search, rk inforce TEXT or
    --file, rk trace, rk story; not rk show, which reads an entry one knows).
    Never raises."""
    _quiet(lambda: _note(repo, sid, SEARCHED))


def _note(repo: Path, sid: str, key: str, *drop: str) -> str:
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
    return not _quiet(lambda: _stop(repo, sid))


def _stop(repo: Path, sid: str) -> str:
    if not sid or _recall_off(repo):
        return ""
    con: sqlite3.Connection = search.index.open_index(repo)
    try:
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
    finally:
        con.close()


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


def _pointers(repo: Path, sid: str, text: str, kind: str, budget: int) -> str:
    text = text.strip()[:TEXT_READ]
    call: bool = kind == "prompt" and KIT_CALL.match(text) is not None
    if not sid or kind not in POINTER_HEADS or (len(text) < TEXT_MIN and not call):
        return ""
    if _recall_off(repo):
        return ""
    min_rel: float = float(getattr(search.index, "GATE_REL", GATE_REL))
    command: frozenset[str] = frozenset()
    if call or (kind == "prompt" and text.startswith("/")):
        text, command = _command(text)
    con: sqlite3.Connection = search.index.open_index(repo)
    try:
        if _forgetful(con):
            return ""
        gate: _Gate = _Gate(con, min_rel, command)
        hits: list[Line] = [
            _from_hit(h) for h in search.index.search(
                con, text, ctx_stage=search.index.claimed_stage(con, sid), limit=ALL
            )
        ]
        cands: list[Line] = sorted(  # by the score without the weight of a pin
            (h for h in hits if gate.passes(h)),
            key=lambda h: h.pin * search.index.W_PIN * h.rel - h.score,
        )
        newest: dict[str, str] = _newest(con)
        older: dict[str, list[str]] = _older(newest)
        ends: dict[str, str] = _successors(con, cands, newest)
        was: dict[str, list[str]] = _older(ends)
        cands = _current(con, cands, newest, ends)  # never a replaced decision
        seen: set[str] = search.index.shown(con, sid, [f"e:{h.id}" for h in cands])
        lines: list[str] = [POINTER_HEADS[kind]]
        keys: list[str] = []
        used: int = len(lines[0])
        for h in [h for h in cands if f"e:{h.id}" not in seen][:POINTER_MAX]:
            row: sqlite3.Row | None = con.execute(
                "SELECT created FROM entries WHERE id = ?", (h.id,)
            ).fetchone()
            date: str = f" {row['created'][:10]}" if row is not None else ""
            mark: str = " [pin]" if h.pin else ""
            line: str = (
                f"- {h.id}{mark} {h.owner}{date}: {clip(h.title, ALL)}"
                f"{_remark(newest, older, h.id, h.pin, was)}"
            )
            if used + 1 + len(line) > budget:
                continue  # never a cut title: it comes with a later prompt
            lines.append(line)
            # p: a file pointer does not name the pin again right after this
            keys += [f"e:{h.id}", *([f"p:{h.id}"] if h.pin else [])]
            used += 1 + len(line)
        if not keys:
            return ""
        _mark(con, repo, sid, keys)
        return "\n".join(lines)
    finally:
        con.close()


def file_pointers(repo: Path, sid: str, path: str, budget: int = FILE_BUDGET) -> str:
    """The decisions in force about `path` (repo-relative, or absolute inside
    the repo), once per file and session, at most three: those that name the
    file, then pinned ones (marked `[pin]`) that an entry naming the file links
    (`_of_the_file`). Returns '' for "say nothing" and never raises."""
    return _quiet(lambda: _file_pointers(repo, sid, path, budget))


def _of_the_file(hits: list[Line]) -> list[Line]:
    """`hits` of `_about` for a pointer: the decisions that name the file
    (`ref`) first, then the pinned ones an entry naming the file links (`via`).
    An unpinned `via` decision is left out: a task that changed many files
    links its stage's decisions, which says nothing about this file (on a real
    ledger: 27 such decisions for one hook file, none about it). `rk inforce
    --file` still lists them."""
    kept: list[Line] = [h for h in hits if h.why == "ref" or h.pin]
    return sorted(kept, key=lambda h: h.why != "ref")  # stable: ref first


def _file_pointers(repo: Path, sid: str, path: str, budget: int) -> str:
    if not sid or _recall_off(repo):
        return ""
    rel: str | None = _rel_path(repo, path)
    if rel is None:
        return ""
    con: sqlite3.Connection = search.index.open_index(repo)
    try:
        key: str = f"f:{rel}"
        if _forgetful(con) or search.index.shown(con, sid, [key]):
            return ""
        name, hits = _about(con, repo, rel)
        newest: dict[str, str] = _newest(con)
        older: dict[str, list[str]] = _older(newest)
        hits = _current(con, _of_the_file(hits), newest)  # never a replaced one
        seen: set[str] = search.index.shown(con, sid, [f"e:{h.id}" for h in hits])
        told: set[str] = _lately(con, sid, [f"p:{h.id}" for h in hits if h.pin])
        lines: list[str] = [FILE_HEAD.format(path=name)]
        keys: list[str] = [key]
        used: int = len(lines[0])
        for h in [  # a pinned one: again after REPOINT_S; others: never twice
            h for h in hits
            if (f"p:{h.id}" not in told if h.pin else f"e:{h.id}" not in seen)
        ][:POINTER_MAX]:
            mark: str = " [pin]" if h.pin else ""
            line: str = (
                f"- {h.id}{mark} {h.owner}: {clip(h.title, ALL)}"
                f"{_remark(newest, older, h.id, h.pin)}"
            )
            if used + 1 + len(line) > budget:
                continue  # never a cut title
            lines.append(line)
            keys += [f"e:{h.id}", *([f"p:{h.id}"] if h.pin else [])]
            used += 1 + len(line)
        _mark(con, repo, sid, keys)
        return "\n".join(lines) if len(lines) > 1 else ""
    finally:
        con.close()


# ---- commands -------------------------------------------------------------------


def _numbers(found: list[Line]) -> dict[str, float]:
    """The number of each line: its score as a share of the first line's, never
    more than the line above it."""
    top: float = found[0].score if found else 0.0
    nums: dict[str, float] = {}
    last: float = 1.0
    for x in found:
        last = min(last, x.score / top if top > 0 else 0.0)
        nums[x.id] = last
    return nums


def _json_block(
    found: list[Line], limit: int, backend: str,
    suspects: list[tuple[str, str]] | None = None,
    alike: list[list[str]] | None = None, events: int = 0,
) -> dict[str, object]:
    """What `--json` prints: the first `limit` lines (0: all) as dicts. `events`:
    how many events match and are left out, a key only when there are any."""
    nums: dict[str, float] = _numbers(found)
    hits: list[dict[str, object]] = []
    for x in found if limit <= 0 else found[:limit]:
        d: dict[str, Any] = asdict(x)
        d["rel"], d["score"] = round(x.rel, 4), round(nums[x.id], 2)
        d["terms"] = list(x.terms)
        # frozen keys, then optional ones
        del d["head"], d["newer"], d["alike"], d["word"], d["meaning"], d["cos"]
        if not x.why:
            del d["why"]
        if x.meaning and x.cos is not None:
            d["cos"] = round(x.cos, 4)
        if x.newer:
            d["replaced_by"] = x.newer
        if x.alike:
            d["same_subject_as"] = x.alike
        hits.append(d)
    out: dict[str, object] = {"hits": hits, "total": len(found), "backend": backend}
    if suspects is not None:
        out["suspects"] = [list(p) for p in suspects]
        out["same_subject"] = alike or []
    if events:
        out["events"] = events
    return out


def find_lines(
    con: sqlite3.Connection, text: str, types: tuple[str, ...] = (),
    inforce: bool = False, stage: str = "", sid: str = "",
    semantic: Provider | None = None, events: bool = False,
) -> list[Line]:
    """The lines `rk find` and the viewer's search list, best first: the index
    search (`stage`: a stage reference or '', `sid`: the session whose claimed
    stage ranks first, `semantic`: the provider, only from `_cmd_find`, `events`:
    list the type event too), a replaced decision moved below its newest. The one
    copy of these steps."""
    hits: list[Any] = search.index.search(
        con, text, types=types, inforce=inforce,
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


def _semantic(
    repo: Path, con: sqlite3.Connection, quiet: bool = False
) -> tuple[Provider | None, str]:
    """(provider, model) when pm/config.json names a semantic setup that is
    ready and, after embedding up to 64 missing entries, every entry has a
    fresh vector (D-349: a partial vector list would lift the oldest entries);
    (None, the reason) when not, the reason also as one stderr line when the
    user can fix it: packages missing or broken, model folder, unknown setup
    (D-356: never on a machine that cannot run the runtime) and not `quiet`;
    (None, "") without the key or with an unreadable config (D-250: nothing
    loaded). rk find and the viewer's search use it (D-668), the hooks never
    do (D-303)."""
    try:
        setup: object = core.config.read_config(repo).get("semantic")
    except core.model.LedgerError:
        return None, ""
    if not isinstance(setup, str) or not setup:
        return None, ""

    def hint(why: str) -> None:  # the word answer says why meaning is missing (DB-206)
        if not quiet:
            print(f"semantic: word results only ({why}); rk semantic status",
                  file=sys.stderr)

    try:
        folder: Path | None
        folder, why = search.semantic.ready(setup)
        if folder is None:
            if not why.startswith(
                search.semantic.UNSUPPORTED
            ):  # nothing to fix there (D-356)
                hint(why)
            return None, why
        if search.index.is_memory(con):
            return None, IN_MEMORY
        embed: Callable[[list[str], bool], list[bytes]] = search.vectors.load(folder)
        docs: list[tuple[str, str]] = search.index.docs(con)
        left: int = search.vectors.embed(con, folder.name, embed, docs)[1]
        if left:
            return None, PARTIAL.format(fresh=len(docs) - left, n=len(docs))
        return search.vectors.provider(con, folder.name, embed), folder.name
    except Exception as e:  # never costs the word answer
        why = clip(str(e) or type(e).__name__, 200)
        hint(why)  # an installed runtime that breaks is fixable: say so
        return None, why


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
        assert provider is not None
        try:
            return provider(query, docs)
        except Exception as e:  # rkindex falls back to words; say why
            failed.append(clip(str(e) or type(e).__name__, 200))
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
    con: sqlite3.Connection = search.index.open_index(repo)
    try:
        own: bool = bool(core.model.own_event(repo))
        found, backend, _why = _blended(
            repo, con, text, sid=core.model.session_id(), events=own, quiet=True
        )
        left: int = 0 if own else _events_left_out(con, text)
        return _json_block(found, limit, backend, events=left)
    finally:
        con.close()


def _print_lines(
    found: list[Line], limit: int, backend: str, as_json: bool, what: str,
    explain: bool = False, footer: str = "(--limit 0: all)",
    suspects: list[tuple[str, str]] | None = None,
    alike: list[list[str]] | None = None, semantic: str = "", events: int = 0,
) -> int:
    """The result block of find and inforce (frozen shapes, design 3.5).
    `suspects` and `alike` (same-subject groups, the newest last): inforce
    only; in --json the extra keys "suspects" and "same_subject". `semantic`:
    why rk find did not blend; --explain ends with it, also on no match.
    The number of a line (--json: `score`) is the value the list is ordered
    by, as a share of the first line's; a line moved down (a replaced
    decision) never shows more than the line above it. `rel` stays the plain
    match."""
    shown: list[Line] = found if limit <= 0 else found[:limit]
    nums: dict[str, float] = _numbers(found)
    if as_json:
        print(json.dumps(_json_block(found, limit, backend, suspects, alike, events)))
        return 0
    if not found:
        print(NO_MATCH.format(what=what))
    fused: bool = any(x.meaning for x in found)
    for x in shown:
        print(_hit_line(x, nums[x.id]))
        if explain:
            print(f"  terms: {_tagged(x)}")
        if explain and fused:
            cos: str = "-" if x.cos is None else f"{x.cos:.3f}"
            print(f"  ranks: word {x.word or '-'} meaning {x.meaning or '-'} cos {cos}")
    if len(shown) < len(found):
        print(f"{len(shown)} of {len(found)} {footer}")
    if explain and (found or semantic):
        print(f"backend: {backend}" + (f"; semantic: {semantic}" if semantic else ""))
    for old, new in suspects or []:
        print(SUSPECT.format(old=old, new=new))
    for group in alike or []:
        print(SAME_SUBJECT.format(ids=", ".join(group), new=group[-1]))
    return 0


def _cmd_find(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    con: sqlite3.Connection = search.index.open_index(repo)
    try:
        text: str = " ".join(a.text)
        own: bool = bool(core.model.own_event(repo))
        found, backend, why = _blended(
            repo, con, text, (a.type,) if a.type else (), a.in_force,
            a.stage or "", _sid(a), own,
        )
        note_search(repo, _sid(a))
        left: int = (
            0 if own or a.type or a.in_force
            else _events_left_out(con, text, a.stage or "")
        )
        _print_lines(
            found, a.limit, backend, a.json, text, a.explain,
            "(--limit 0: all; --explain: matched terms)", semantic=why, events=left,
        )
        if left and not a.json:
            what: str = "1 event also matches" if left == 1 else (
                f"{left} events also match"
            )
            stage: str = f" --stage {a.stage}" if a.stage else ""
            print(f"{what}: rk find {shlex.quote(text)} --type event{stage}")
        return 0
    finally:
        con.close()


def _cmd_inforce(a: argparse.Namespace) -> int:
    """Decisions in force: all (pinned first, then the most cited, then the
    newest), those matching TEXT, or those about a file; then one `suspect:`
    line per listed decision that another one says it replaces, and one `same
    subject?:` line per group of listed decisions whose titles start alike."""
    repo: Path = _repo(a)
    con: sqlite3.Connection = search.index.open_index(repo)
    try:
        stage: str = _stage_ref(con, a.stage) if a.stage else ""
        found: list[Line]
        what: str = " ".join(a.text)
        if a.file is not None:
            typed: str = from_here(repo, a.file)
            rel: str | None = _rel_path(repo, typed)
            if rel is None:
                raise RecallError(f"--file {a.file}: not a path inside the repo")
            key, found = _about(con, repo, rel)
            if a.file not in (typed, key) and not a.json:
                print(f"file: {key}")  # one of that name may lie at the root too
            what = f"--file {rel}"
        elif a.text:
            found = [
                _from_hit(h)
                for h in search.index.search(
                    con,
                    what,
                    types=("decision",),
                    inforce=True,
                    stage=stage,
                    ctx_stage=search.index.claimed_stage(con, _sid(a)),
                    limit=ALL,
                )
            ]
        else:
            found = [
                _from_row(r) for r in con.execute(
                    "SELECT * FROM entries WHERE inforce = 1 ORDER BY pin DESC, "
                    "cited DESC, created DESC, rid DESC"
                )
            ]
            what = "decisions in force"
        if a.text or a.file is not None:
            note_search(repo, _sid(a))
        found = _demote(con, [
            x for x in found
            if x.inforce and (not a.pinned or x.pin) and (not stage or x.stage == stage)
        ])
        listed: set[str] = {x.id for x in (found if a.limit <= 0 else found[:a.limit])}
        pairs: list[tuple[str, str]] = [
            p for p in _suspects(con) if p[0] in listed or p[1] in listed
        ]
        groups: list[list[str]] = [
            [*reversed(olds), new]  # the oldest first, the newest last
            for new, olds in _older(_same_subject(con)).items()
            if listed & {new, *olds}
        ]
        return _print_lines(
            found, a.limit, search.index.backend(con), a.json, what, suspects=pairs,
            alike=groups,
        )
    finally:
        con.close()


def _cmd_brief(a: argparse.Namespace) -> int:
    con: sqlite3.Connection = search.index.open_index(_repo(a))
    try:
        text: str = brief(con, _sid(a), a.budget)[0]
    finally:
        con.close()
    if text:
        print(text)
    return 0


def _cmd_focus(a: argparse.Namespace) -> int:
    if not _sid(a):  # nobody can be said to claim, run or log anything
        print(f"rk focus: no session id ({ledger.constants.SID_NAMES} is not set); "
              "give --sid SID", file=sys.stderr)
        return 0
    con: sqlite3.Connection = search.index.open_index(_repo(a))
    try:
        text: str = focus(con, _sid(a), compact=a.compact)
    finally:
        con.close()
    if text:
        print(text)
    return 0


def _suggest(repo: Path) -> int:
    """`rk pin --suggest`: read-only. The unpinned decisions in force that speak
    for a pin, best first: score = entries linking it (LINKS_CAP at most) +
    RULE_WEIGHT per rule word in its title; the newest first among equals;
    SUGGEST_MAX at most. Each
    in the find line shape (rel = its share of the best score), then why.
    ponytail: a word list and a link count, no judgement; the user picks."""
    con: sqlite3.Connection = search.index.open_index(repo)
    try:
        rows: list[sqlite3.Row] = con.execute(
            "SELECT * FROM entries WHERE inforce = 1 AND pin = 0 "
            "ORDER BY created DESC, rid DESC"
        ).fetchall()
    finally:
        con.close()
    scored: list[tuple[int, Line]] = []
    for r in rows:
        said: set[str] = {w.strip(".,;:!?()'\"") for w in r["title"].lower().split()}
        words: list[str] = [w for w in RULE_WORDS if w in said]
        score: int = min(int(r["cited"]), LINKS_CAP) + RULE_WEIGHT * len(words)
        if score:
            x: Line = _from_row(r)
            x.why = ", ".join(
                [*([f"cited {r['cited']}"] if r["cited"] else []), *words]
            )
            scored.append((score, x))
    scored.sort(key=lambda p: -p[0])  # stable: the newest stays first among equals
    if not scored:
        print(SUGGEST_NONE)
        return 0
    for score, x in scored[:SUGGEST_MAX]:
        print(_hit_line(x, score / scored[0][0]))
    print(SUGGEST_HINT)
    return 0


def _cmd_pin(a: argparse.Namespace) -> int:
    """pin / unpin: one `set` event {"pin": true|false} per entry that changes;
    an unknown id refuses the whole call, an entry already in that state writes
    nothing. `pin --suggest` lists candidates instead (`_suggest`)."""
    repo: Path = _repo(a)
    if getattr(a, "suggest", False):
        if a.ids:
            raise RecallError("--suggest takes no ID: it lists candidates to pin")
        return _suggest(repo)
    if not a.ids:
        raise RecallError(
            f"rk {a.cmd} needs an ID" + (
                "; rk pin --suggest lists candidates" if a.cmd == "pin" else "")
        )
    who: str = core.model._name(a.who, "--who")
    want: bool = a.cmd == "pin"
    if a.note is not None and not a.note.strip():
        raise RecallError("--note needs text: why it is pinned or unpinned")
    said: list[str] = []

    def build(state: dict[str, Any]) -> list[dict[str, object]]:
        said.clear()
        ids: list[str] = []
        bad: list[str] = []
        for ref in a.ids:
            try:
                eid: str = core.model.resolve(state, ref)
            except core.model.LedgerError as e:
                bad.append(str(e))
                continue
            if eid not in ids:
                ids.append(eid)
        if bad:
            raise core.model.LedgerError("; ".join(bad) + "; nothing written")
        events: list[dict[str, object]] = []
        for eid in ids:
            e: Any = state[eid]
            if bool(e.extra.get("pin")) == want:
                said.append(f"{eid} is {'already' if want else 'not'} pinned")
                continue
            f: dict[str, object] = {"pin": want}
            if a.note is not None:
                f["note"] = ledger.inputs._note_plus(e.note, a.note.strip())
            events.append(core.model.make_event(who, "set", eid, f))
            said.append(f"{'pinned' if want else 'unpinned'} {eid}: {e.title}")
        return events

    core.store.append(repo, build)
    for line in said:
        print(line)
    return 0


def _cmd_index(a: argparse.Namespace) -> int:
    repo: Path = _repo(a)
    folder: Path = search.index.index_dir(repo)
    if a.embed and a.action not in ("status", "rebuild"):
        raise RecallError("--embed goes with status or rebuild")
    if a.action == "path":
        print(folder)
        return 0
    if a.action == "drop":  # the index is derived: the next read rebuilds it
        gone: int = 0
        for f in sorted(folder.glob("index.sqlite*")) if folder.is_dir() else []:
            try:
                f.unlink()
            except OSError as e:
                raise RecallError(f"{f.name} in {folder} stays: {e.strerror}") from None
            gone += 1
        if gone:
            try:
                folder.rmdir()
            except OSError:
                pass  # something else lives there: leave it
        print("index: dropped" if gone else "index: nothing to drop")
        return 0
    damaged: bool = search.index.damaged(
        repo
    )  # asked first: opening the index mends it
    con: sqlite3.Connection = search.index.open_index(repo, sync=False)
    try:
        if damaged and search.index.is_memory(con):
            print(INDEX_HELD)
            return 1
        try:
            setup: object = core.config.read_config(repo).get("semantic")
        except core.model.LedgerError:
            setup = None
        meaning: bool = isinstance(setup, str) and bool(setup)
        if damaged:
            print(INDEX_MENDED_EMBED if meaning and not a.embed else INDEX_MENDED)
        t0: float = time.monotonic()
        if a.action == "rebuild":
            search.index.rebuild(con, repo)
            last: str = f"{int((time.monotonic() - t0) * 1000)} ms"
        else:
            state: str = search.index.sync(con, repo)
            kb: int = round((repo / LEDGER_REL).stat().st_size / 1024)
            last = f"{state} (ledger {kb} KB)"
        n: int = con.execute("SELECT count(*) FROM entries").fetchone()[0]
        m: int = con.execute("SELECT count(*) FROM events").fetchone()[0]
        print(f"index: {n} entries, {m} events, {search.index.backend(con)}, {last}")
        if not a.embed:  # loads neither vectors.py nor semantic.py (D-303)
            return 0
        if not isinstance(setup, str) or not setup:
            print('vectors: off (no "semantic" key in pm/config.json; rk semantic on)')
            return 1
        found: Path | None
        why: str
        found, why = search.semantic.ready(setup)
        if found is None:
            print(f"vectors: {why}")
            return 1
        if search.index.is_memory(con):
            print(f"vectors: {IN_MEMORY}")
            return 1
        docs: list[tuple[str, str]] = search.index.docs(con)
        try:
            emb: Callable[[list[str], bool], list[bytes]] = search.vectors.load(found)
            written, left = search.vectors.embed(con, found.name, emb, docs, cap=None)
        except Exception as e:  # a load or embedder error: one line (crit7 F4)
            print(f"vectors: {clip(str(e) or type(e).__name__, 200)}")
            return 1
        fresh: int = search.vectors.count(con, found.name, docs)
        print(f"vectors: {written} new, {fresh} of {len(docs)} entries ({found.name})")
        return 1 if left else 0  # left: another session held the write lock
    finally:
        con.close()


def _parser() -> argparse.ArgumentParser:
    common: argparse.ArgumentParser = argparse.ArgumentParser(
        add_help=False, allow_abbrev=False
    )
    common.add_argument("--repo", type=Path, default=None)
    common.add_argument("--who", default="lead")
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk", allow_abbrev=False
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def cmd(name: str, text: str) -> argparse.ArgumentParser:
        made: argparse.ArgumentParser = sub.add_parser(
            name, parents=[common], allow_abbrev=False, description=text
        )
        return made

    f: argparse.ArgumentParser = cmd(
        "find", "Ranked lookup over every entry; a line is "
        "<ID> <state> <0.00-1.00> <title> [pin,S-n]."
    )
    f.add_argument("text", nargs="+", metavar="TEXT")
    f.add_argument("--type", default="")
    f.add_argument("--in-force", action="store_true",
                   help="only decisions in force (status done)")
    f.add_argument("--stage", default="")
    f.add_argument("--limit", type=int, default=10, help="0: all")
    f.add_argument("--json", action="store_true")
    f.add_argument("--explain", action="store_true",
                   help="the matched terms per hit, and the backend")
    i: argparse.ArgumentParser = cmd(
        "inforce", "Decisions in force: all, those matching TEXT, or those "
        "that name a file (ref: directly; via <ID>: through a linked entry); "
        "then a suspect: line per decision another one says it replaces."
    )
    i.add_argument("text", nargs="*", metavar="TEXT")
    i.add_argument("--file", default=None, metavar="PATH")
    i.add_argument("--stage", default="")
    i.add_argument("--pinned", action="store_true")
    i.add_argument("--limit", type=int, default=20, help="0: all")
    i.add_argument("--json", action="store_true")
    b: argparse.ArgumentParser = cmd(
        "brief", "The decisions in force as the session-start hook prints them."
    )
    b.add_argument("--sid", default=None, help=f"default: {ledger.constants.SID_NAMES}")
    b.add_argument("--budget", type=int, default=BRIEF_BUDGET, help="characters")
    fo: argparse.ArgumentParser = cmd(
        "focus", "Where a session stands: stage, running, staged, needs you, last."
    )
    fo.add_argument(
        "--sid", default=None, help=f"default: {ledger.constants.SID_NAMES}"
    )
    fo.add_argument("--compact", action="store_true",
                    help="as printed after a compaction")
    for name in ("pin", "unpin"):
        pn: argparse.ArgumentParser = cmd(
            name, "A pinned decision in force leads every session brief; "
            "written as a set event with the boolean field pin."
        )
        pn.add_argument("ids", nargs="*", metavar="ID")
        pn.add_argument("--note", default=None, metavar="WHY")
        if name == "pin":
            pn.add_argument(
                "--suggest", action="store_true",
                help="list candidates (decisions others link or worded as a "
                "rule); writes nothing",
            )
    x: argparse.ArgumentParser = cmd(
        "index", "The derived index (pm/.index): status (default), rebuild, drop, "
        "path."
    )
    x.add_argument("action", nargs="?", default="status",
                   choices=("status", "rebuild", "drop", "path"))
    x.add_argument("--embed", action="store_true",
                   help="then embed every entry without a fresh vector (meaning-"
                   "based search: the `semantic` key of pm/config.json)")
    return p


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "find": _cmd_find, "inforce": _cmd_inforce, "brief": _cmd_brief,
    "focus": _cmd_focus, "pin": _cmd_pin, "unpin": _cmd_pin, "index": _cmd_index,
}


def main(argv: list[str]) -> int:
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
