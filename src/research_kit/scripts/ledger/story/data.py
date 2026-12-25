"""The project's story as data: its stages, its releases, where it is now.

`build` reads the derived index (search/index.py: tables entries, events) and gives one
dict (shapes.Story): the strip (what happened since the user's last visit), one digest
per stage with its chapter (why, result, turning points), and where the project is now.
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
from research_kit.scripts.ledger import core, git, story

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
RUNNING_MAX: int = 10  # running entries named in the now block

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


def brief(e: core.model.Entry) -> story.shapes.Brief:
    """The few fields of an entry that a story line needs."""
    return {
        "id": e.id, "type": e.type, "status": e.status, "owner": e.owner,
        "title": clip(e.title),
    }


def ref(e: core.model.Entry) -> story.shapes.Ref:
    """Id and title of an entry."""
    return {"id": e.id, "title": clip(e.title, 160)}


def changes(e: core.model.Entry) -> list[story.shapes.FileChange]:
    """The files that `e` changed; fold has refused any that lack a field."""
    return cast("list[story.shapes.FileChange]", e.files)


def pinned(e: core.model.Entry) -> bool:
    """Whether the ledger itself holds `e` as pinned."""
    return e.extra.get("pin") is True


def replacement(e: core.model.Entry) -> str:
    """What became of a superseded decision."""
    return f"replaced by {e.extra.get('superseded_by', '?')}"


# ---- what the index holds -----------------------------------------------------------


def all_rows(con: sqlite3.Connection, sql: str) -> list[sqlite3.Row]:
    """What `sql` finds in the index."""
    return con.execute(sql).fetchall()


def entries(con: sqlite3.Connection) -> core.model.State:
    """The entries as the ledger's own functions want them, in ledger order."""
    return {
        r["id"]: core.model.Entry(**json.loads(r["json"]))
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
        return core.model.known_types(repo)
    except (OSError, ValueError, core.model.LedgerError):
        return ledger.constants.BUILTIN_TYPES


class Ledger:
    """The ledger of one story: its entries, its events, and who belongs to what."""

    def __init__(self, con: sqlite3.Connection) -> None:
        """Reads the index once; everything else is worked out from that."""
        self.state: core.model.State = entries(con)
        self.rows: list[story.shapes.LogLine] = [
            {
                "line": line, "ts": ts, "ev": ev, "id": eid, "sid": sid,
                "status": status, "keys": keys,
            }
            for line, ts, ev, eid, sid, status, keys in all_rows(
                con,
                "SELECT line, ts, ev, id, sid, status, keys FROM events ORDER BY line")
        ]
        self.home: Path = _home(con)
        self.prefixes: dict[str, str] = _prefixes(self.home)
        # rk's own events exist here, the project has no type of that name
        self.rk_events: bool = not core.model.own_event(self.home)
        self.stages: list[core.model.Entry] = []
        self.members: dict[str, list[core.model.Entry]] = {}  # by stage, "": none
        self.cites: collections.Counter[str] = collections.Counter()
        for e in self.state.values():
            if e.type == "stage":
                self.stages.append(e)
            else:
                self.members.setdefault(e.stage, []).append(e)
            # a replacement is no vote
            self.cites.update(set(e.links) - {str(e.extra.get("supersedes"))})
        self.of: dict[str, list[story.shapes.LogLine]] = {}  # the events of each entry
        for v in self.rows:
            self.of.setdefault(v["id"], []).append(v)
        # the event that gave an entry its present status
        self.ended: dict[str, story.shapes.LogLine] = {
            v["id"]: v for v in self.rows if v["status"]}
        self.releases: list[story.shapes.MarkedRelease] = _releases(self)

    def imports(self, v: story.shapes.LogLine) -> bool:
        """Whether event `v` brought in an entry of an older system: it carries the day
        of the import, on which nothing happened."""
        return v["ev"] == "add" and bool(self.state[v["id"]].extra.get("imported"))

    def counts(self, ents: list[core.model.Entry]) -> dict[str, int]:
        """Entries per type, named by its id prefix (T, D, DB ...): most first, then by
        prefix. Not by the id: `rk set --type` keeps the one of the old type."""
        n: collections.Counter[str] = collections.Counter(
            self.prefixes.get(e.type) or e.id.rsplit("-", 1)[0] for e in ents)
        return dict(sorted(n.items(), key=lambda kv: (-kv[1], kv[0])))


# ---- releases -----------------------------------------------------------------------


def _releases(led: Ledger) -> list[story.shapes.MarkedRelease]:
    """Releases, newest first, with the `line` and `ts` of their moment and the event
    that marked them (`mark`).

    A release is an entry whose `extra` holds a string `milestone` (its name; set
    with `rk add|set --milestone`). Its date is its `date` field, else the day of
    the event that set the milestone. One record per name, the earliest entry."""
    found: dict[str, story.shapes.MarkedRelease] = {}
    for e in led.state.values():
        r: story.shapes.MarkedRelease | None = _release(led, e)
        if r and (r["name"] not in found or r["first"] < found[r["name"]]["first"]):
            found[r["name"]] = r
    return sorted(found.values(), key=lambda r: (r["date"], r["line"]), reverse=True)


def _release(
    led: Ledger, e: core.model.Entry
) -> story.shapes.MarkedRelease | None:
    """The release that `e` marks; None when it marks none."""
    name: object = e.extra.get("milestone")
    if not isinstance(name, str) or not name:
        return None
    own: list[story.shapes.LogLine] = led.of.get(e.id, [])
    marks: list[story.shapes.LogLine] = [
        v for v in own if "milestone" in v["keys"].split(",")]
    if not marks:
        return None
    # a milestone is marked after the fact: the entry's own moment is its last
    # status event up to the mark (done; a decision added done: its add)
    settled: list[story.shapes.LogLine] = [
        v for v in own if v["status"] and v["line"] <= marks[-1]["line"]]
    moment: story.shapes.LogLine = (settled or marks)[-1]
    day: object = e.extra.get("date")
    return {
        "name": name, "id": e.id, "line": moment["line"], "ts": moment["ts"],
        "date": day if isinstance(day, str) and DAY_RE.match(day)
        else day_of(moment["ts"]),
        "stage": e.id if e.type == "stage" else e.stage,
        "mark": marks[-1], "first": marks[0]["line"],
    }


def _since_release(led: Ledger) -> story.shapes.SinceRelease:
    """What happened since the newest release: tasks that went done and decisions added
    on ledger lines after its moment; {} without one."""
    if not led.releases:
        return {}
    newest: story.shapes.MarkedRelease = led.releases[0]
    after: list[story.shapes.LogLine] = [
        v for v in led.rows if v["line"] > newest["line"]]
    return {
        "name": newest["name"],
        "done": sum(
            v["status"] == "done" and led.state[v["id"]].type == "task" for v in after),
        "decisions": sum(
            v["ev"] == "add" and led.state[v["id"]].type == "decision" for v in after),
    }


# ---- the story as data --------------------------------------------------------------


def build(
    con: sqlite3.Connection, stage: str = "", since: str = "",
    repo: Path | None = None, visit: str = "", had: frozenset[str] | None = None,
) -> story.shapes.Story:
    """The story as JSON-ready data, from an open index (search.index.open_index).

    `stage`: only that stage's block (`stages` is empty for an unknown id).
    `since`: only stages that are open or planned, or have an event on or after
    that day. `releases`, `now`, `project`, `strip` and `unstaged` always describe
    the whole ledger. Stages are in ledger order (oldest first); a renderer may
    reverse them. `visit`: when the user looked last (`last_visit`), the strip
    starts there; `had`: the ledger's lines at that visit (`lines_then`), None when
    they are not known. `repo`: where the ledger is, for what changed since a result
    was checked. Runs no git."""
    if not con.in_transaction:
        # another session may log an entry between two of the queries below: in one
        # read transaction they all see the same state of the index
        con.execute("BEGIN")
        try:
            return build(con, stage, since, repo, visit, had)
        finally:
            con.execute("ROLLBACK")
    led: Ledger = Ledger(con)
    digests: dict[str, story.shapes.Digest] = {
        s.id: _digest(led, s) for s in led.stages}
    again: dict[str, list[str]] = _again(led, repo)
    new: set[int] | None = None if had is None else story.overview.new_lines(
        led.rows, led.home, had
    )
    return {
        "version": 3,
        "query": {"stage": stage, "since": since},
        "project": _project(led),
        "releases": [
            {"name": r["name"], "date": r["date"], "id": r["id"], "stage": r["stage"]}
            for r in led.releases
        ],
        "since_release": _since_release(led),
        "strip": story.overview.strip_data(
            led, story.overview.Strip(led, visit, new), again
        ),
        "now": _now(led, digests),
        "stages": [
            {**b, "chapter": story.overview.chapter(led, b, again[b["id"]])}
            for b in digests.values() if _asked_for(b, stage, since)
        ],
        "unstaged": _unstaged(led),
    }


def _asked_for(b: story.shapes.Digest, stage: str, since: str) -> bool:
    """Whether stage `b` belongs to a story of `stage` or `since` a day; a stage asked
    for by its id is there, however old."""
    if stage:
        return b["id"] == stage
    return not since or b["status"] == "planned" or b["open"] or b["last"] >= since


def _again(led: Ledger, repo: Path | None) -> dict[str, list[str]]:
    """What of each stage's result to check again; reads the ledger only when a result
    was checked, and nothing without `repo`."""
    log: list[tuple[int, dict[str, object]]] = []
    if repo is not None and any(s.extra.get("result_check") for s in led.stages):
        log = core.store.read_events(repo)
    return {s.id: core.stage.changed_since_check(log, s) for s in led.stages}


def _project(led: Ledger) -> story.shapes.Project:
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


def _unstaged(led: Ledger) -> story.shapes.Unstaged:
    """What stands outside a stage: open entries first, newest first."""
    mem: list[core.model.Entry] = sorted(
        led.members.get("", []),
        key=lambda e: (not core.model.is_open(e), -core.model.num(e.id)),
    )
    return {
        "entries": len(mem),
        "by_type": led.counts(mem),
        "items": [brief(e) for e in mem[:LIST_MAX]],
    }


# ---- the digest of a stage ----------------------------------------------------------


def _digest(led: Ledger, s: core.model.Entry) -> story.shapes.Digest:
    """The digest of one stage: window, counts, decisions, what is left."""
    mem: list[core.model.Entry] = led.members.get(s.id, [])
    start, to = _span(led, s, mem)
    # a later change to a closed stage's entry (a replaced decision) is the later
    # stage's activity, not this one's
    window: list[story.shapes.LogLine] = [
        v for i in (s.id, *(m.id for m in mem)) for v in led.of.get(i, [])
        if not led.imports(v) and (not to or day_of(v["ts"]) <= to)
    ]
    days: set[str] = {day_of(v["ts"]) for v in window} - {""}
    tok: Callable[[str], str] = core.model.sid_token  # D-497
    goal, spec, first_decision = _goal(s, mem)
    return {
        "id": s.id, "title": s.title, "status": s.status,
        "open": s.status == "open",
        "from": start, "to": to,
        "last": max(days, default=to or start),
        "claim": s.claim, "claim8": tok(s.claim),
        "entries": len(mem),
        "by_type": led.counts(mem),
        "active_days": len(days),
        "sessions": sorted({tok(v["sid"]) for v in window if v["sid"]}),
        "reopened": _reopened(led.of.get(s.id, [])),
        "goal": goal, "spec": spec, "first_decision": first_decision,
        "reason": clip(str(s.extra.get("reason", ""))),
        "releases": [r["name"] for r in led.releases if r["stage"] == s.id],
        "made": _made(mem),
        **_decided(led, mem),
        **_left_open(mem),
        **_files(mem),
    }


def _span(
    led: Ledger, s: core.model.Entry, mem: list[core.model.Entry]
) -> tuple[str, str]:
    """The first and the last day of stage `s`, "" for what it does not have: a planned
    stage has none, one that goes on no last."""
    if s.status == "planned":
        return "", ""
    own: list[story.shapes.LogLine] = led.of.get(s.id, [])
    start: str = day_of(s.created)
    if not s.extra.get("imported"):
        opened: list[str] = [
            day_of(v["ts"]) for v in own if v["status"] in ("open", "running")]
        start = (opened[0] if opened else "") or start
    if s.status not in CLOSED:
        return start, ""
    ends: list[str] = [
        day_of(v["ts"]) for v in own if v["status"] in CLOSED and not led.imports(v)]
    if ends and ends[-1]:
        return start, ends[-1]
    return start, max({day_of(m.created) for m in mem} - {""}, default=start)


def _reopened(own: list[story.shapes.LogLine]) -> int:
    """How often a stage with the events `own` was opened after it had ended."""
    over: list[bool] = [
        v["status"] in CLOSED for v in own if v["status"] in (*CLOSED, "open")]
    return sum(was and not now for was, now in zip(over, over[1:]))


def _goal(
    s: core.model.Entry, mem: list[core.model.Entry]
) -> tuple[str, story.shapes.MaybeRef, story.shapes.MaybeRef]:
    """(goal, spec, first decision). The goal is only ever the stage entry's own
    description, and only when it says something (not `Stage after S-6.`). The
    spec is the stage's first user decision that approves a spec; the first
    decision is its first user decision: data for a reader, not a goal. Each of
    the two is {id, title}, or {} when there is none."""
    desc: str = _sentence(s.desc)
    thin: bool = len(desc.split()) < 5 or len(desc) < 25
    user: list[core.model.Entry] = [
        m for m in mem if m.type == "decision" and m.owner == "user"]
    spec: list[core.model.Entry] = [
        m for m in user
        if SPEC_WORD_RE.search(m.title) and APPROVED_RE.search(m.title)
    ]
    return (
        "" if thin else desc,
        {**ref(spec[0])} if spec else {}, {**ref(user[0])} if user else {},
    )


def _made(mem: list[core.model.Entry]) -> story.shapes.Made:
    """How many tasks are done, ended otherwise (dropped, superseded, shelved), or
    open."""
    tasks: list[core.model.Entry] = [m for m in mem if m.type == "task"]
    done: int = sum(t.status == "done" for t in tasks)
    left: int = sum(map(core.model.is_open, tasks))
    return {"done": done, "dropped": len(tasks) - done - left, "open": left}


def _decided(led: Ledger, mem: list[core.model.Entry]) -> story.shapes.AllDecisions:
    """The decisions, pinned ones first, then the most cited, then the newest; and
    which replaced which."""
    decisions: list[core.model.Entry] = sorted(
        (m for m in mem if m.type == "decision"),
        key=lambda m: (not pinned(m), -led.cites[m.id], -core.model.num(m.id)),
    )
    replaced: list[story.shapes.Replaced] = [
        {"old": old, "new": m.id}
        for m in mem if isinstance(old := m.extra.get("supersedes"), str)
    ]
    return {
        "decided": [
            {
                **brief(m), "title": clip(m.title, 160),  # the whole title
                "cites": led.cites[m.id], "pin": pinned(m),
                "replaced_by": str(m.extra.get("superseded_by", "")),
            }
            for m in decisions[:LIST_MAX]
        ],
        "decided_total": len(decisions),
        "replaced": replaced[:LIST_MAX],
        "replaced_total": len(replaced),
    }


def _left_open(mem: list[core.model.Entry]) -> story.shapes.LeftOpen:
    """What is not finished: the user's entries first, then the newest."""
    left: list[core.model.Entry] = sorted(
        filter(core.model.is_open, mem),
        key=lambda m: (m.owner != "user", -core.model.num(m.id)),
    )
    return {
        "left_open": [brief(m) for m in left[:LIST_MAX]],
        "left_open_total": len(left),
    }


def _files(mem: list[core.model.Entry]) -> story.shapes.ChangedFiles:
    """The files that changed most, and how many of the done tasks say which they
    changed."""
    changed: dict[str, story.shapes.Size] = {}
    for m in mem:
        for f in changes(m):
            c: story.shapes.Size = changed.setdefault(f["path"], {"add": 0, "del": 0})
            c["add"] += max(f["add"], 0)  # -1 is a binary file: no lines
            c["del"] += max(f["del"], 0)
    # only a file that gained and lost lines, both under FILE_LINES, tells a human
    # something: a new file of thousands of lines does not
    top: list[story.shapes.ChangedFile] = [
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


# ---- where the project is now -------------------------------------------------------


def _now(
    led: Ledger, digests: dict[str, story.shapes.Digest]
) -> story.shapes.Now:
    """Open stages with who claims them, what runs, what waits for the user and
    their decisions (pinned first); planned stages; running entries that belong
    to no open stage."""
    open_ids: list[str] = [s.id for s in led.stages if s.status == "open"]
    loose: list[story.shapes.LooseRunning] = [
        {**brief(m), "stage": k}
        for k, ms in led.members.items() if k not in open_ids
        for m in ms if m.status == "running"
    ]
    return {
        "stages": [_now_stage(led, led.state[i], digests[i]) for i in open_ids],
        "planned": [
            {"id": s.id, "title": s.title}
            for s in led.stages if s.status == "planned"
        ],
        "other_running": loose[:RUNNING_MAX],
        "other_running_total": len(loose),
    }


def _now_stage(
    led: Ledger, s: core.model.Entry, b: story.shapes.Digest
) -> story.shapes.NowStage:
    """What goes on in open stage `s`, whose digest is `b`."""
    mem: list[core.model.Entry] = led.members.get(s.id, [])
    running: list[story.shapes.Running] = [
        {**brief(m), "started": day_of(m.started)}
        for m in mem if m.status == "running"
    ]
    waits: list[story.shapes.Brief] = [
        brief(m) for m in mem
        if m.status in ("open", "staged") and m.owner == "user"
        and m.type != "decision"
    ]
    claims: list[str] = [v["ts"] for v in led.of.get(s.id, []) if v["ev"] == "claim"]
    return {
        "id": s.id, "title": s.title, "claim": s.claim,
        "claim8": core.model.sid_token(s.claim),  # D-497
        "since": day_of(claims[-1]) if s.claim and claims else "",
        "running": running[:RUNNING_MAX], "running_total": len(running),
        "needs_you": waits[:LIST_MAX], "needs_you_total": len(waits),
        "goal": b["goal"], "spec": b["spec"],
        "decided": b["decided"][:TEXT_MAX],
        "decided_total": b["decided_total"],
    }
