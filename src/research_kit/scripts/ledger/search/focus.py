"""rk brief and rk focus: the decisions in force and where the session stands, as
the start of a session shows them, and the anchor after a compaction.

All of it is a record of the project with its owner, worded as such, never an
instruction.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, persistence, search
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite

# budgets in characters (design v2 3.7, frozen)
FOCUS_BUDGET: int = 1400
BRIEF_BUDGET: int = 3000
TITLE_CLIP: int = 100  # focus: titles of tasks are cut at a word end
# a decision's title often ends in its ruling ("..., not before phase 2"): the
# brief's stage and recent tiers and the anchor cut it no sooner than this; the
# pinned tier and every pointer line print it whole (160 at most in a ledger)
DECISION_CLIP: int = 140
DESC_CLIP: int = 200
ANCHOR_MAX: int = 10
LIST_MAX: int = 8  # lines per focus part
RECENT_MAX: int = 8  # the brief's third tier
BRIEF_NEWEST: int = 200  # decisions the brief reads beside the pinned and the stage's
LAST_EVENTS: int = 5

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
ANCHOR_MORE: str = "... {n} more of this session: rk inforce"
BRIEF_COLD: str = "no pinned decisions yet: rk pin --suggest"

# ---- brief --------------------------------------------------------------------------


def _listed(r: sqlite3.Row) -> bool:
    """Whether this decision stands on the list of the user's corrections, which the
    start of a session prints before all this: nothing here says it again."""
    return bool(r["pin"]) and entry_types.corrections.listed(
        core.entry.Entry(**json.loads(r["json"]))
    )


class _Brief:
    """The brief while it is put together, tier by tier, each decision once."""

    def __init__(
        self, con: sqlite3.Connection, rows: list[sqlite3.Row], budget: int
    ) -> None:
        """`rows`: all decisions in force, newest first; `budget`: characters, the
        last line of the brief not counted."""
        self.block: search.lookup.Block = search.lookup.Block(BRIEF_HEAD, budget)
        self.ids: list[str] = []  # the decisions it names
        self.full: bool = False  # something did not fit: no tier comes after it
        self.rows: list[sqlite3.Row] = rows
        self.by_id: dict[str, sqlite3.Row] = {r["id"]: r for r in rows}
        self.corrections: set[str] = {r["id"] for r in rows if _listed(r)}
        self.claims: search.lookup.Claims = search.lookup.Claims(con)

    def current(self, pinned: bool) -> list[sqlite3.Row]:
        """The pinned decisions, or the others with a replaced one swapped for the
        newest, each once; a pinned one is never swapped, so nothing unpinned enters
        `pinned:`. Corrections of the user are left out (`_listed`)."""
        got: dict[str, sqlite3.Row] = {}
        for r in self.rows:
            if bool(r["pin"]) != pinned:
                continue
            if not pinned:
                r = self.by_id.get(self.claims.newest.get(r["id"], ""), r)
            if r["id"] not in self.corrections:
                got.setdefault(r["id"], r)
        return list(got.values())

    def line(self, r: sqlite3.Row, width: int, dated: bool = False) -> str:
        """The line of one decision, its title cut at `width`."""
        date: str = f" {r['created'][:10]}" if dated else ""
        note: str = self.claims.remark(r["id"], bool(r["pin"]))
        return (
            f"- {r['id']} {r['owner']}{date}: {search.lookup.clip(r['title'], width)}"
            f"{note}"
        )

    def add_pins(self) -> None:
        """The pinned tier: the most cited first, whole titles; then as many
        descriptions as fit."""
        pins: list[sqlite3.Row] = sorted(
            self.current(pinned=True), key=lambda r: -int(r["cited"])
        )
        if not pins:  # a ledger nobody pinned in yet
            self.block.add(BRIEF_COLD)
            return
        heads: list[str] = [self.line(r, search.lookup.ALL) for r in pins]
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
            desc: str = search.lookup.clip(search.lookup.field(r, "desc"), DESC_CLIP)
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


def _brief_rows(
    con: sqlite3.Connection, stage: str, skip: Collection[str]
) -> list[sqlite3.Row]:
    """The decisions in force that the brief can name or count as named, newest first.
    Left out: an unpinned one that is older than the newest BRIEF_NEWEST, not of
    `stage`, in no `skip` and says of no other that it replaces it. So the stage tier
    has all of its stage, and a replaced decision finds the newer one; BRIEF_NEWEST is
    far more lines than any budget holds."""
    marks: str = ", ".join("?" * len(skip))
    return con.execute(
        "SELECT id, title, owner, stage, pin, created, json, cited FROM entries "
        "WHERE inforce = 1 AND (pin = 1 OR (? != '' AND stage = ?) "
        "OR rid IN (SELECT rid FROM entries WHERE inforce = 1 "
        "AND (? = '' OR stage != ?) "
        f"ORDER BY born DESC, rid DESC LIMIT {BRIEF_NEWEST}) "
        "OR id IN (SELECT src FROM links WHERE kind = 'says-replaces') "
        f"OR id IN ({marks})) ORDER BY instant(created) DESC, rid DESC",
        (stage, stage, stage, stage, *skip),
    ).fetchall()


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
    stage: str = search.query.claimed_stage(con, sid)
    rows: list[sqlite3.Row] = _brief_rows(con, stage, skip)
    total: int = con.execute(
        "SELECT count(*) FROM entries WHERE inforce = 1"
    ).fetchone()[0]
    room: int = budget - len(BRIEF_MORE.format(n=total)) - 1  # for the last line
    if not rows or room < len(BRIEF_HEAD):
        return "", []
    b: _Brief = _Brief(con, rows, room)
    b.add_pins()
    if pins_only:
        return (b.block.text(), b.ids) if b.ids else ("", [])
    mine: list[sqlite3.Row] = []
    others: list[sqlite3.Row] = []
    for r in b.current(pinned=False):
        if r["id"] not in b.ids and r["id"] not in skip:
            (mine if stage and r["stage"] == stage else others).append(r)
    b.add_tier(f"stage {stage}:", mine)
    b.add_tier("recent:", others[:RECENT_MAX], dated=True)
    if not b.ids:
        return "", []
    said: set[str] = set(b.ids) | b.corrections | (set(skip) & b.by_id.keys())
    left: int = total - len(said)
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
        "ORDER BY instant(updated) DESC, rid DESC",
        (status, stage, stage, sid, sid),
    ).fetchall()


def _focus_parts(
    con: sqlite3.Connection, stage: str, sid: str, now: datetime
) -> list[_Part]:
    """What runs, what is staged, what of the stage waits on the user, and what of any
    stage is to check again."""

    def line(r: sqlite3.Row, who: str) -> str:
        """One entry; `who`: whose it is, or where it is."""
        return f"- {r['id']} {who}: {search.lookup.clip(r['title'], TITLE_CLIP)}"

    running: list[str] = [
        line(
            r,
            f"{r['owner']} " + entry_types.status.age(
                search.lookup.field(r, "started") or r["updated"], now
            ),
        )
        for r in _mine(con, "running", stage, sid)
    ]
    staged: list[str] = []
    for r in _mine(con, "staged", stage, sid):
        branch: str = search.lookup.field(r, "branch")
        staged.append(line(r, f"on {branch}" if branch else r["owner"]))
    asks: list[str] = [
        line(r, "user")
        for r in con.execute(
            "SELECT id, title FROM entries WHERE status = 'open' AND owner = 'user' "
            "AND type != 'stage' AND stage = ? AND ? != '' "
            "ORDER BY instant(created) DESC, rid DESC", (stage, stage),
        )
    ]
    return [
        _Part("running", running, "rk list --status running"),
        _Part("staged", staged, "rk list --status staged"),
        _Part("needs you", asks, "rk list --owner user"),
        _Part("needs you, before it goes on", _marks(con), "rk check-again"),
    ]


def _marks(con: sqlite3.Connection) -> list[str]:
    """A line for each entry that rests on a decision which no longer counts."""
    state: core.entry.State = sqlite.book.Book(sqlite.book.Lent(con))
    return [
        f"- {i} {entry_types.basis.mark(state, state[i])}: "
        f"{search.lookup.clip(state[i].title, TITLE_CLIP)}"
        for i in entry_types.basis.check_again(state)
    ]


def _focus_head(
    con: sqlite3.Connection, stage: str, sid: str, compact: bool
) -> list[str]:
    """The first two lines of the focus: the session, and the stage it claims."""
    note: str = f"ledger records; {FOCUS_COMPACT}" if compact else "ledger records"
    tok: str = core.entry.sid_token(sid)  # D-497
    head: str = f"[rk focus] session {tok} ({note})"
    if not stage:
        return [head, "stage: none claimed"]
    row: sqlite3.Row | None = con.execute(
        "SELECT title FROM entries WHERE id = ?", (stage,)
    ).fetchone()
    name: str = search.lookup.clip(row["title"] if row is not None else "", TITLE_CLIP)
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
    stage: str = search.query.claimed_stage(con, sid)
    head: list[str] = _focus_head(con, stage, sid, compact)
    parts: list[_Part] = _focus_parts(con, stage, sid, now)
    last: list[str] = [
        f"{search.lookup.when(e['ts'], now)} "
        f"{search.lookup.verb(e['ev'], e['status'], e['keys'])} {e['id']}"
        for e in search.query.session_events(con, sid, LAST_EVENTS)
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


def anchor(
    con: sqlite3.Connection, sid: str, budget: int, skip: Collection[str] = ()
) -> tuple[str, list[str]]:
    """The decisions this session added that are still in force and that no
    newer one replaces in words (a pinned one stays whatever is said), newest
    first: what a compaction summary must not contradict. `skip`: ids the
    pinned tier of the brief names. The last line counts those that are not shown.
    ('', []) when there is none or no room."""
    claims: search.lookup.Claims = search.lookup.Claims(con)
    rows: list[sqlite3.Row] = [
        r for r in con.execute(
            "SELECT e.id, e.owner, e.title, e.pin, e.json FROM events v JOIN entries e "
            "ON e.id = v.id WHERE v.sid = ? AND v.ev = 'add' AND e.inforce = 1 "
            "ORDER BY v.line DESC", (sid,),
        ) if (r["pin"] or r["id"] not in claims.newest) and r["id"] not in skip
        and not _listed(r)
    ]
    lines: list[str] = [
        f"- {r['id']} {r['owner']}: {search.lookup.clip(r['title'], DECISION_CLIP)}"
        f"{claims.remark(r['id'], bool(r['pin']))}"
        for r in rows[:ANCHOR_MAX]
    ]
    while lines:
        left: int = len(rows) - len(lines)
        more: list[str] = [ANCHOR_MORE.format(n=left)] if left else []
        text: str = "\n".join([ANCHOR_HEAD, *lines, *more])
        if len(text) <= budget:
            return text, [r["id"] for r in rows[:len(lines)]]
        lines.pop()
    return "", []


# ---- rk brief, rk focus -------------------------------------------------------------


def brief_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk brief."""
    p: argparse.ArgumentParser = arguments.options.add_command(
        commands, common, "brief",
        "The decisions in force as the session-start hook prints them.",
    )
    p.add_argument("--sid", default=None, help=f"default: {ledger.constants.SID_NAMES}")
    p.add_argument("--budget", type=int, default=BRIEF_BUDGET, help="characters")


def cmd_brief(a: argparse.Namespace) -> int:
    """rk brief: the list of the user's corrections, whole and beside the budget, then
    the brief; nothing when there is nothing in force."""
    repo: Path = arguments.checks.repo_of(a)
    with search.lookup.Opened(repo) as con:
        text: str = brief(con, search.lookup.sid_of(a), a.budget)[0]
    for x in (persistence.reading.read(repo), text):
        if x:
            print(x)
    return 0


def focus_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk focus."""
    p: argparse.ArgumentParser = arguments.options.add_command(
        commands, common, "focus",
        "Where a session stands: stage, running, staged, needs you, last.",
    )
    p.add_argument("--sid", default=None, help=f"default: {ledger.constants.SID_NAMES}")
    p.add_argument("--compact", action="store_true",
                   help="as printed after a compaction")


def cmd_focus(a: argparse.Namespace) -> int:
    """rk focus: prints it; without a session id only a line on stderr."""
    if not search.lookup.sid_of(a):  # nobody can be said to claim, run or log anything
        print(f"rk focus: no session id ({ledger.constants.SID_NAMES} is not set); "
              "give --sid SID", file=sys.stderr)
        return 0
    with search.lookup.Opened(arguments.checks.repo_of(a)) as con:
        text: str = focus(con, search.lookup.sid_of(a), compact=a.compact)
    if text:
        print(text)
    return 0
