"""The project's story as data: its stages and its releases.

`build` reads the derived index (persistence/sqlite: tables entries, events) and gives
one
dict (shapes.Story): the strip (what happened since the user's last visit), one digest
per stage with its chapter (why, result, turning points), and the releases.
`rk story --format json` and GET /api/story print it as it is, text.py and page.py draw
it. Nothing here folds the ledger or writes a file.
"""

from __future__ import annotations

import collections
import datetime
import json
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import cast

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, project, trace

CLOSED: tuple[str, ...] = ("done", "dropped", "superseded", "shelved")
DAY_RE: re.Pattern[str] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SPEC_WORD_RE: re.Pattern[str] = re.compile(r"\bspec(s|ification)?\b", re.I)
APPROVED_RE: re.Pattern[str] = re.compile(r"approv", re.I)
TITLE_MAX: int = 100  # clip of a title in the story (concepts 5: 100, not 80)
CUT_MIN: int = 110  # a shortened title keeps at least this many characters
CUT_MAX: int = 140  # and is cut at a word end before this
FILE_LINES: int = 300  # a file shows only with added and removed lines below this
LIST_MAX: int = 5  # entries per list kept in the data; text shows TEXT_MAX
TEXT_MAX: int = 3


# ---- days, titles and counts --------------------------------------------------------
def when(ts: str) -> datetime.datetime | None:
    """The moment `ts` names, in local time; None for what is none."""
    return git.commits.when(ts)


def day_of(ts: str) -> str:
    """`YYYY-MM-DD` of a timestamp or date; '' when it has none."""
    d: str = ts[:10]
    return d if DAY_RE.match(d) else ""


def minute(ts: str) -> str:
    """`YYYY-MM-DD HH:MM` in local time; the day alone of what has no time."""
    at: datetime.datetime | None = when(ts) if len(ts) > 10 else None
    return at.astimezone().strftime("%Y-%m-%d %H:%M") if at else day_of(ts)


def clip(text: str, width: int = TITLE_MAX) -> str:
    """`text` on one line of at most `width` characters."""
    one: str = " ".join(text.split())
    return one if len(one) <= width else one[: width - 3].rstrip() + "..."


def cut(text: str, keep: int = CUT_MIN, hard: int = CUT_MAX) -> str:
    """`text` as is when short; else cut at the first word end at `keep` or more
    characters (no later than `hard`) and closed with `...`."""
    one: str = " ".join(text.split())
    if len(one) <= keep:
        return one
    at: int = one.find(" ", keep)
    return one[: at if 0 < at <= hard else hard].rstrip() + "..."


def _sentence(text: str) -> str:
    """First sentence of a description, on one line."""
    one: str = " ".join(text.split())
    m: re.Match[str] | None = re.match(r"(.+?[.!?])(\s|$)", one)
    return clip(m.group(1) if m else one, 160)


def count(n: int, word: str, many: str = "") -> str:
    """`1 task`, `3 tasks`; `many`: the word for more than one when an s is not it."""
    return f"{n} {word if n == 1 else many or word + 's'}"


def brief(e: core.entry.Entry) -> trace.shapes.Brief:
    """The few fields of an entry that a story line needs."""
    return {
        "id": e.id, "type": e.type, "status": e.status, "owner": e.owner,
        "title": clip(e.title),
    }


def ref(e: core.entry.Entry) -> trace.shapes.Ref:
    """Id and title of an entry."""
    return {"id": e.id, "title": clip(e.title, 160)}


def changes(e: core.entry.Entry) -> list[trace.shapes.FileChange]:
    """The files that `e` changed; fold has refused any that lack a field."""
    return cast("list[trace.shapes.FileChange]", e.files)


def pinned(e: core.entry.Entry) -> bool:
    """Whether the ledger itself holds `e` as pinned."""
    return e.extra.get("pin") is True


def replacement(e: core.entry.Entry) -> str:
    """What became of a superseded decision."""
    return f"superseded by {e.extra.get('superseded_by', '?')}"


# ---- what the index holds -----------------------------------------------------------
def log(con: sqlite3.Connection, eid: str = "") -> list[trace.shapes.LogLine]:
    """The events of entry `eid`, of all entries for "", in the order they count."""
    return [
        {
            "line": line, "ts": ts, "ev": ev, "id": i, "sid": sid, "status": status,
            "keys": keys,
        }
        for line, ts, ev, i, sid, status, keys in con.execute(
            # as they count: a change older than its entry's add right after that
            "SELECT line, ts, ev, events.id, sid, events.status, keys "
            "FROM events JOIN entries ON entries.id = events.id "
            "WHERE ? IN ('', events.id) "
            "ORDER BY max(line, first_line), line != first_line, line", (eid,))
    ]


def all_rows(con: sqlite3.Connection, sql: str) -> list[sqlite3.Row]:
    """What `sql` finds in the index."""
    return con.execute(sql).fetchall()


def entries(con: sqlite3.Connection) -> core.entry.State:
    """The entries as the ledger's own functions want them, in ledger order."""
    return {
        r["id"]: core.entry.Entry(**json.loads(r["json"]))
        for r in all_rows(con, "SELECT id, json FROM entries ORDER BY first_line")
    }


def _home(con: sqlite3.Connection) -> Path:
    """The repo whose ledger the index `con` holds."""
    (path,) = all_rows(con, "SELECT value FROM meta WHERE key = 'ledger_path'")
    return Path(path["value"]).parents[1]


def _prefixes(repo: Path) -> dict[str, str]:
    """{type: id prefix} of the project, pm/kinds included; rk's own types when a
    file there cannot be read."""
    try:
        return project.config.known_types(repo)
    except (OSError, ValueError, ledger.errors.LedgerError):
        return ledger.constants.BUILTIN_TYPES


class Ledger:
    """The ledger of one story: its entries, its events, and who belongs to what."""

    def __init__(self, con: sqlite3.Connection) -> None:
        """Reads the index once; everything else is worked out from that."""
        self.state: core.entry.State = entries(con)
        self.rows: list[trace.shapes.LogLine] = log(con)
        self.home: Path = _home(con)
        self.prefixes: dict[str, str] = _prefixes(self.home)
        # rk's own events exist here, the project has no type of that name
        self.rk_events: bool = not project.config.own_event(self.home)
        self.stages: list[core.entry.Entry] = []
        self.members: dict[str, list[core.entry.Entry]] = {}  # by stage, "": none
        self.cites: collections.Counter[str] = collections.Counter()
        for e in self.state.values():
            if e.type == "stage":
                self.stages.append(e)
            else:
                self.members.setdefault(e.stage, []).append(e)
            # a replacement is no vote
            self.cites.update(set(e.links) - {str(e.extra.get("supersedes"))})
        self.of: dict[str, list[trace.shapes.LogLine]] = {}  # the events of each entry
        for v in self.rows:
            self.of.setdefault(v["id"], []).append(v)
        # the event that gave an entry its present status
        self.ended: dict[str, trace.shapes.LogLine] = {
            v["id"]: v for v in self.rows if v["status"]}
        self.releases: list[trace.shapes.MarkedRelease] = _releases(self)

    def imports(self, v: trace.shapes.LogLine) -> bool:
        """Whether event `v` brought in an entry of an older system: it carries the day
        of the import, on which nothing happened."""
        return v["ev"] == "add" and bool(self.state[v["id"]].extra.get("imported"))

    def counts(self, ents: list[core.entry.Entry]) -> dict[str, int]:
        """Entries per type, named by its id prefix (T, D, DB ...): most first, then by
        prefix. Not by the id: `rk set --type` keeps the one of the old type."""
        n: collections.Counter[str] = collections.Counter(
            self.prefixes.get(e.type) or e.id.rsplit("-", 1)[0] for e in ents)
        return dict(sorted(n.items(), key=lambda kv: (-kv[1], kv[0])))


# ---- releases -----------------------------------------------------------------------
def _releases(led: Ledger) -> list[trace.shapes.MarkedRelease]:
    """Releases, newest first, with the `line` and `ts` of their moment and the event
    that marked them (`mark`).

    A release is an entry whose `extra` holds a string `milestone` (its name; set
    with `rk add|set --milestone`). Its date is its `date` field, else the day of
    the event that set the milestone. One record per name, the earliest entry."""
    found: dict[str, trace.shapes.MarkedRelease] = {}
    for e in led.state.values():
        r: trace.shapes.MarkedRelease | None = release(led, e)
        if r and (r["name"] not in found or r["first"] < found[r["name"]]["first"]):
            found[r["name"]] = r
    return sorted(found.values(), key=lambda r: (r["date"], r["line"]), reverse=True)


def release(
    led: Ledger, e: core.entry.Entry
) -> trace.shapes.MarkedRelease | None:
    """The release that `e` marks; None when it marks none."""
    name: object = e.extra.get("milestone")
    if not isinstance(name, str) or not name:
        return None
    own: list[trace.shapes.LogLine] = led.of.get(e.id, [])
    marks: list[trace.shapes.LogLine] = [
        v for v in own if "milestone" in v["keys"].split(",")]
    if not marks:
        return None
    # a milestone is marked after the fact: the entry's own moment is its last
    # status event up to the mark (done; a decision added done: its add)
    settled: list[trace.shapes.LogLine] = [
        v for v in own[:own.index(marks[-1]) + 1] if v["status"]]
    moment: trace.shapes.LogLine = (settled or marks)[-1]
    day: object = e.extra.get("date")
    return {
        "name": name, "id": e.id, "line": moment["line"], "ts": moment["ts"],
        "date": day if isinstance(day, str) and DAY_RE.match(day)
        else day_of(moment["ts"]),
        "stage": e.id if e.type == "stage" else e.stage,
        "mark": marks[-1], "first": marks[0]["line"],
    }


def since_release(led: Ledger) -> trace.shapes.SinceRelease:
    """What happened since the newest release: tasks that went done and decisions added
    on ledger lines that count after its moment; {} without one."""
    if not led.releases:
        return {}
    newest: trace.shapes.MarkedRelease = led.releases[0]
    at: int = [v["line"] for v in led.rows].index(newest["line"])
    after: list[trace.shapes.LogLine] = led.rows[at + 1:]
    return {
        "name": newest["name"],
        "done": sum(
            v["status"] == "done" and led.state[v["id"]].type == "task" for v in after),
        "decisions": sum(
            v["ev"] == "add" and led.state[v["id"]].type == "decision" for v in after),
    }


def project_numbers(led: Ledger) -> trace.shapes.Project:
    """The whole ledger in numbers."""
    days: set[str] = {day_of(v["ts"]) for v in led.rows if not led.imports(v)} - {""}
    created: set[str] = {day_of(e.created) for e in led.state.values()} - {""}
    return {
        "entries": len(led.state), "events": len(led.rows),
        "stages": len(led.stages),
        "first": min(created, default=""),
        "last": max(days, default=""),
        "active_days": len(days),
        "sessions": len({v["sid"] for v in led.rows if v["sid"]}),
    }


def unstaged(led: Ledger) -> trace.shapes.Unstaged:
    """What stands outside a stage: open entries first, newest first."""
    mem: list[core.entry.Entry] = sorted(
        led.members.get("", []),
        key=lambda e: (not core.entry.is_open(e), -core.change.num(e.id)),
    )
    return {
        "entries": len(mem),
        "by_type": led.counts(mem),
        "items": [brief(e) for e in mem[:LIST_MAX]],
    }


# ---- the digest of a stage ----------------------------------------------------------
def digest(led: Ledger, s: core.entry.Entry) -> trace.shapes.Digest:
    """The digest of one stage: window, counts, goal, files."""
    mem: list[core.entry.Entry] = led.members.get(s.id, [])
    start, to = span(s, led.of.get(s.id, []), mem)
    # a later change to a closed stage's entry (a replaced decision) is the later
    # stage's activity, not this one's
    window: list[trace.shapes.LogLine] = [
        v for i in (s.id, *(m.id for m in mem)) for v in led.of.get(i, [])
        if not led.imports(v) and (not to or day_of(v["ts"]) <= to)
    ]
    days: set[str] = {day_of(v["ts"]) for v in window} - {""}
    tok: Callable[[str], str] = core.entry.sid_token  # D-497
    goal, spec = _goal(s, mem)
    return {
        "id": s.id, "title": s.title, "status": s.status,
        "open": s.status == "open",
        "from": start, "to": to,
        "entries": len(mem),
        "by_type": led.counts(mem),
        "active_days": len(days),
        "sessions": sorted({tok(v["sid"]) for v in window if v["sid"]}),
        "reopened": _reopened(led.of.get(s.id, [])),
        "goal": goal, "spec": spec,
        "releases": [r["name"] for r in led.releases if r["stage"] == s.id],
        "made": _made(mem),
        **_files(mem),
    }


def span(
    s: core.entry.Entry, own: list[trace.shapes.LogLine], mem: list[core.entry.Entry]
) -> tuple[str, str]:
    """The first and the last day of stage `s` with the events `own` and the members
    `mem`, "" for what it does not have: a planned stage has none, one that goes on no
    last."""
    if s.status == "planned":
        return "", ""
    start: str = day_of(s.created)
    if not s.extra.get("imported"):
        opened: list[str] = [
            day_of(v["ts"]) for v in own if v["status"] in ("open", "running")]
        start = (opened[0] if opened else "") or start
    if s.status not in CLOSED:
        return start, ""
    ends: list[str] = [
        day_of(v["ts"]) for v in own
        # the add of an import carries the day of the import, not of the end
        if v["status"] in CLOSED
        and not (v["ev"] == "add" and s.extra.get("imported"))]
    if ends and ends[-1]:
        return start, ends[-1]
    return start, max({day_of(m.created) for m in mem} - {""}, default=start)


def _reopened(own: list[trace.shapes.LogLine]) -> int:
    """How often a stage with the events `own` was opened after it had ended."""
    over: list[bool] = [
        v["status"] in CLOSED for v in own if v["status"] in (*CLOSED, "open")]
    return sum(was and not now for was, now in zip(over, over[1:]))


def _goal(
    s: core.entry.Entry, mem: list[core.entry.Entry]
) -> tuple[str, trace.shapes.MaybeRef]:
    """(goal, spec). The goal is only ever the stage entry's own description, and only
    when it says something (not `Stage after S-6.`). The spec is the stage's first user
    decision that approves a spec: {id, title}, or {} when there is none."""
    desc: str = _sentence(s.desc)
    thin: bool = len(desc.split()) < 5 or len(desc) < 25
    spec: list[core.entry.Entry] = [
        m for m in mem if m.type == "decision" and m.owner == "user"
        and SPEC_WORD_RE.search(m.title) and APPROVED_RE.search(m.title)
    ]
    return "" if thin else desc, {**ref(spec[0])} if spec else {}


def _made(mem: list[core.entry.Entry]) -> trace.shapes.Made:
    """How many tasks are done, ended otherwise (dropped, superseded, shelved), or
    open."""
    tasks: list[core.entry.Entry] = [m for m in mem if m.type == "task"]
    done: int = sum(t.status == "done" for t in tasks)
    left: int = sum(map(core.entry.is_open, tasks))
    return {"done": done, "dropped": len(tasks) - done - left, "open": left}


def _files(mem: list[core.entry.Entry]) -> trace.shapes.ChangedFiles:
    """The files that changed most, and how many of the done tasks say which they
    changed."""
    changed: dict[str, trace.shapes.Size] = {}
    for m in mem:
        for f in changes(m):
            c: trace.shapes.Size = changed.setdefault(f["path"], {"add": 0, "del": 0})
            c["add"] += max(f["add"], 0)  # -1 is a binary file: no lines
            c["del"] += max(f["del"], 0)
    # only a file that gained and lost lines, both under FILE_LINES, tells a human
    # something: a new file of thousands of lines does not
    top: list[trace.shapes.ChangedFile] = [
        {"path": p, **c}
        for p, c in sorted(
            changed.items(), key=lambda kv: (-(kv[1]["add"] + kv[1]["del"]), kv[0]))
        if 0 < c["add"] < FILE_LINES and 0 < c["del"] < FILE_LINES
    ]
    done: list[bool] = [
        bool(m.files) for m in mem if m.type == "task" and m.status == "done"]
    return {
        "files": top[:LIST_MAX],
        "files_more": max(len(top) - LIST_MAX, 0),
        "files_coverage": [sum(done), len(done)],
    }


