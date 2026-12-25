"""The status page of the story: what happened since the user's last visit, and the
chapter of each stage (why, result, turning points).

The viewer writes a file with the user's visits (viewer/answers.py); here it is read.
"""

from __future__ import annotations

import base64
import collections
import datetime
import hashlib
import json
import os
from pathlib import Path

from research_kit.scripts import constants, ledger
from research_kit.scripts.ledger import core, story

WORK: tuple[str, ...] = ("task", "debt", "deferred")  # what ends finished or dropped
IN_WORK: tuple[str, ...] = ("task", "debt")  # what one is on
STEPS_MAX: int = 3  # entries named as in work, and as coming next
VISIT_GAP: datetime.timedelta = datetime.timedelta(minutes=30)  # ends a visit
VISIT_DAYS: int = 7  # what the strip shows while no earlier visit is known
ITEMS_MAX: int = 1000  # changes in the strip's data: a busy week, all of it
KINDS: tuple[tuple[str, str, str], ...] = (  # of the strip: what matters first
    ("release", "release", "releases"),  # kind, the words for one and for more
    ("stage", "stage opened or closed", "stages opened or closed"),
    ("decision", "decision", "decisions"), ("event", "event noted", "events noted"),
    ("dropped", "dropped or put aside", "dropped or put aside"),
    ("done", "finished", "finished"),
)

# ---- the user's visits --------------------------------------------------------------


def visit_name(repo: Path) -> str:
    """The file in STATE_DIR with the user's visits to the status page of `repo`."""
    key: str = hashlib.sha256(os.fsencode(repo.resolve())).hexdigest()
    return f"visit-{key[:16]}.json"


def visit_over(d: story.shapes.Visits, now: datetime.datetime) -> bool:
    """Whether the newest visit (`last`) of the visit file `d` has ended: a reload or a
    page left open belongs to it. One in the future: the clock was wrong then, its
    lines (`had`) are right."""
    last: datetime.datetime | None = story.data.when(d["last"])
    return last is not None and (now - last > VISIT_GAP or (
        last - now > VISIT_GAP and d["last"] in d.get("had", {})))


def last_visit(repo: Path, folder: Path) -> str:
    """When the user last looked at the status page, from the file that the viewer
    writes into `folder`: the newest visit, or the one before it while that one goes on;
    "" when it is not known."""
    try:
        d: story.shapes.Visits = json.loads(
            (folder / visit_name(repo)).read_text(encoding="utf-8"))
        at: object = d["before"]
        if isinstance(d.get("last"), str) and visit_over(
            d, datetime.datetime.now().astimezone()
        ):
            at = d["last"]
    except (OSError, ValueError, RecursionError, KeyError, TypeError):
        return ""
    return at if isinstance(at, str) and story.data.when(at) else ""


def lines_then(repo: Path, folder: Path, visit: str) -> frozenset[str] | None:
    """The lines the ledger had at `visit`, as `line_keys` names them; None when the
    visit file does not say (an older file, a visit long ago). The file holds every
    line in the order in which it came here (`lines`) and how many there were at each
    visit (`had`)."""
    try:
        d: story.shapes.Visits = json.loads(
            (folder / visit_name(repo)).read_text(encoding="utf-8"))
        n, text = d["had"][visit], d["lines"]
    except (OSError, ValueError, RecursionError, KeyError, TypeError):
        return None
    size: int = constants.LINE_KEY
    if type(n) is not int or not isinstance(text, str) or not (
        0 <= n * size <= len(text)
    ):
        return None
    return frozenset(text[k : k + size] for k in range(0, n * size, size))


def _keyed(repo: Path) -> list[tuple[str, bytes]]:
    """Each line of the ledger with its short hash, in the order of the file."""
    raw: bytes = core.store.read_file(repo)[0]
    size: int = constants.LINE_KEY // 4 * 3  # base64: four characters for three bytes
    return [
        (base64.b64encode(hashlib.sha256(x).digest()[:size]).decode(), x)
        for x in map(bytes.strip, raw.removeprefix(b"\xef\xbb\xbf").split(b"\n"))
    ]


def line_keys(repo: Path) -> list[str]:
    """The hashes of the ledger's lines: they tell which lines were here at a visit,
    also after a merge moved them."""
    return [key for key, _ in _keyed(repo)]


def new_lines(
    rows: list[story.shapes.LogLine], repo: Path, had: frozenset[str]
) -> set[int]:
    """The `line` of those `rows` of the index that are not among the lines `had`. A
    line is found by its time and its entry, not by its number: the index may number
    lines otherwise than the file, and the entry may have another id by now (then all
    of that moment count)."""
    at: dict[tuple[object, object], list[story.shapes.LogLine]] = {}
    for v in rows:
        at.setdefault((v["ts"], v["ev"]), []).append(v)
    out: set[int] = set()
    for key, text in _keyed(repo):
        if key in had:
            continue
        try:
            new: core.model.Event = json.loads(text)
        except ValueError:  # an empty line, or one that is still being written
            continue
        same: list[story.shapes.LogLine] = at.get((new.get("ts"), new.get("ev")), [])
        out.update(
            v["line"] for v in [v for v in same if v["id"] == new.get("id")] or same)
    return out


# ---- the status page: the strip (D-637) ---------------------------------------------


def _happened(
    e: core.model.Entry, v: story.shapes.LogLine, was: str, events: bool
) -> tuple[str, str]:
    """(kind, what) of ledger line `v`, which gives entry `e` a status; `was`: the one
    before. `events`: rk's own events exist here (`own_event`)."""
    now: str = v["status"]
    again: bool = was in story.data.CLOSED
    what: str = {
        "open": "added" if v["ev"] == "add" else "reopened" if again
        else "back to open",
        "running": "started", "done": "finished", "shelved": "put aside",
    }.get(now, now)
    if e.type == "decision":
        own: dict[str, str] = {
            "superseded": story.data.replacement(e), "done": "decided"
        }
        return "decision", own.get(now, what)
    if e.type == "stage" and now != "planned":
        own = {"open": what if again else "opened", "done": "closed"}
        return "stage", own.get(now, what)
    if e.type == "event" and events:
        return "event", "happened" if now == "done" else what
    if e.type in WORK and now in story.data.CLOSED:
        return "done" if now == "done" else "dropped", what
    return "other", what


class Strip:
    """What happened since a visit: of each entry the newest change of each kind."""

    def __init__(
        self, led: story.data.Ledger, visit: str, new: set[int] | None
    ) -> None:
        """Reads the events since `visit` (not known: since the start of the day seven
        days ago). `new`: the lines that were not here then (`new_lines`); they count
        whatever their date, since those of a second computer come later. Without it the
        time decides, and a visit dated ahead of the clock is none."""
        now: datetime.datetime = datetime.datetime.now().astimezone()
        then: datetime.datetime | None = story.data.when(visit)
        week: datetime.datetime = now - datetime.timedelta(days=VISIT_DAYS)
        self.led: story.data.Ledger = led
        self.ahead: bool = then is not None and then > now
        self.known: bool = then is not None and not (self.ahead and new is None)
        self.new: set[int] | None = new if self.known else None
        self.since: str = visit if self.known else week.replace(
            hour=0, minute=0, second=0, microsecond=0
        ).isoformat()
        self.start: datetime.datetime = story.data.when(self.since) or week
        # (id, kind): its moment, its line, the item
        self.found: dict[
            tuple[str, str], tuple[datetime.datetime, int, story.shapes.Item]] = {}
        self._read()

    def _read(self) -> None:
        """Fills `found` from the events, in the order of the ledger."""
        was: dict[str, str] = {}
        for v in self.led.rows:
            e: core.model.Entry = self.led.state[v["id"]]
            if not v["status"]:
                continue
            if not self.led.imports(v):
                for end in ("done", "dropped"):  # open again: it did not end
                    self.found.pop((e.id, end), None)
                kind, what = _happened(e, v, was.get(e.id, ""), self.led.rk_events)
                self._put(e, kind, what, v)
            was[e.id] = v["status"]
        for eid, kind in list(self.found):
            if kind == "event" and self.led.state[eid].status == "dropped":
                del self.found[eid, kind]  # logged by mistake
        for r in self.led.releases:  # when it was marked, not when it was decided
            if not self.led.imports(r["mark"]):
                e = self.led.state[r["id"]]
                self._put(e, "release", f"released {r['name']}", r["mark"])

    def _put(
        self, e: core.model.Entry, kind: str, what: str, v: story.shapes.LogLine
    ) -> None:
        """Notes event `v` of `e`, unless it was there at the visit."""
        at: datetime.datetime | None = story.data.when(v["ts"])
        if at is None:
            return
        older: bool = at < self.start
        if older if self.new is None else v["line"] not in self.new:
            return
        if older and not self.ahead:
            what += ", arrived since"
        self.found[e.id, kind] = (at, v["line"], {
            "ts": v["ts"], "kind": kind, "what": what, **story.data.ref(e),
            "stage": e.stage,
            "shown": kind != "other" and (kind != "event" or story.data.pinned(e)),
        })

    def items(self) -> list[story.shapes.Item]:
        """All that was found, oldest first."""
        return [x for _, _, x in sorted(self.found.values(), key=lambda f: f[:2])]


def strip_data(
    led: story.data.Ledger, strip: Strip, again: dict[str, list[str]]
) -> story.shapes.Strip:
    """What happened since the visit, what we were on, what comes next, and what waits
    for the user."""
    items: list[story.shapes.Item] = strip.items()
    on: core.model.Entry | None = _noted(led, strip.start)
    return {
        "since": strip.since, "known": strip.known,
        "on": {} if on is None else {
            "id": on.id, "title": on.title, "stage": on.stage, "ts": on.created},
        "next": "" if on is None else str(on.extra["next"]),
        "work": _in_work(led), "coming": _coming(led),
        "items": _kept(items), "items_total": len(items),
        "counts": dict(collections.Counter(x["kind"] for x in items)),
        "needs": _needs(led, again),
        "put_off": sum(  # the user's questions for later: no need now, but there
            e.owner == "user" and e.type == "deferred"
            and core.status.shown_open(led.state, e)
            for e in led.state.values()),
    }


def _kept(items: list[story.shapes.Item]) -> list[story.shapes.Item]:
    """At most ITEMS_MAX of `items`, in their order. The places go to what is shown by
    default, by kind, then to the newest: starts push out no release, and events nobody
    marked no finished work."""
    order: list[str] = [*(kind for kind, _, _ in KINDS), "other"]
    first: list[int] = sorted(
        range(len(items)),
        key=lambda k: (not items[k]["shown"], order.index(items[k]["kind"]), -k),
    )
    return [items[k] for k in sorted(first[:ITEMS_MAX])]


def _noted(
    led: story.data.Ledger, start: datetime.datetime
) -> core.model.Entry | None:
    """The newest event that names a next step, None once a task or a debt has changed
    after it: nobody writes one at an automatic compact, so an old one says nothing of
    now. `start` stands for a date that cannot be read."""
    note: core.model.Entry | None = max(
        (e for e in led.state.values() if led.rk_events and e.type == "event"
         and e.status != "dropped" and e.extra.get("next")),
        key=lambda e: (story.data.when(e.created) or start, e.lines[0]), default=None,
    )
    changed: int = max(  # the index numbers the lines by their time
        (v["line"] for v in led.rows
         if led.state[v["id"]].type in IN_WORK and not led.imports(v)), default=0)
    return note if note and note.lines[0] > changed else None


def _step(e: core.model.Entry, ts: str) -> story.shapes.Step:
    """`e` as a line of what is in work or comes next, with the time `ts`."""
    return {**story.data.ref(e), "status": e.status, "stage": e.stage, "ts": ts}


def _in_work(led: story.data.Ledger) -> story.shapes.Steps:
    """The running tasks and debts, the one changed last first; while none runs, those
    finished last (they are no list to go through: none is counted as left out)."""
    mine: list[core.model.Entry] = [
        e for e in led.state.values() if e.type in IN_WORK]
    running: list[core.model.Entry] = sorted(
        (e for e in mine if e.status == "running"), key=lambda e: -e.lines[-1])
    if running:
        return {
            "items": [_step(e, e.updated) for e in running[:STEPS_MAX]],
            "total": len(running)}
    ends: list[story.shapes.LogLine] = sorted(
        (led.ended[e.id] for e in mine if e.status == "done"),
        key=lambda v: -v["line"])
    items: list[story.shapes.Step] = [
        _step(led.state[v["id"]], v["ts"]) for v in ends if not led.imports(v)
    ][:STEPS_MAX]
    return {"items": items, "total": len(items)}


def _coming(led: story.data.Ledger) -> story.shapes.Steps:
    """What is built and waits to land, then the open tasks; of both first those of the
    open stages (of none: those outside a stage), in the order of rk list. What is the
    user's stands in `_needs`. All of them: no filter of the list names the same
    entries, so text and page cut it and show the rest themselves."""
    stages: set[str] = {s.id for s in led.stages if s.status == "open"} or {""}
    found: list[core.model.Entry] = sorted(
        (e for e in led.state.values() if e.owner != "user" and (
            e.status == "staged" or e.type == "task" and e.status == "open")),
        key=lambda e: (
            e.status != "staged", e.stage not in stages, core.status.sort_key(e)))
    return {"items": [_step(e, e.updated) for e in found], "total": len(found)}


def _needs(
    led: story.data.Ledger, again: dict[str, list[str]]
) -> list[story.shapes.Need]:
    """What waits for the user: their open entries, but none put aside on purpose;
    then the open stages that only lack the sign-off."""
    mine: list[tuple[core.model.Entry, str]] = [
        (e, f"{e.type} for you, {e.status}") for e in led.state.values()
        if e.owner == "user" and e.type not in ("deferred", "stage")
        and core.status.shown_open(led.state, e)
    ] + [
        (s, "its result is checked and waits for your sign-off") for s in led.stages
        if s.status == "open" and not core.stage.result_gap(s) and not again[s.id]
    ]
    return [{**story.data.ref(e), "stage": e.stage, "why": why} for e, why in mine]


# ---- the status page: the chapters (D-637) ------------------------------------------


def chapter(
    led: story.data.Ledger, b: story.shapes.Digest, again: list[str]
) -> story.shapes.Chapter:
    """Why stage `b` was opened, its result, its turning points and what is
    left; `again`: what of the result to check again."""
    s: core.model.Entry = led.state[b["id"]]
    mem: list[core.model.Entry] = led.members.get(s.id, [])
    f: dict[str, str] = core.stage.stage_texts(s)
    result, checked = _result(s, f.get("result", ""))
    turns: _Turns = _Turns(led, s)
    picked: list[core.model.Entry] = [
        led.state[i] for i in f.get("turns", "").split(", ") if i in led.state]
    proofs: list[str] = [
        core.status.proof(e) for e in mem if e.type == "task" and e.status == "done"]
    old: int = proofs.count(ledger.constants.NOT_RECORDED)
    unchecked: int = proofs.count(ledger.constants.NOT_CHECKED)
    return {
        "why": f.get("why", ""), "why_by": f.get("why_by", ""),
        "why_from": [i for i in f.get("why_from", "").split(", ") if i],
        "result": result, "checked": checked, "unchecked": f.get("unchecked", ""),
        "again": again,
        "turns": [{
            **story.data.ref(e), "how": turns.how(e)
        } for e in picked or turns.among(mem)],
        "turns_picked": bool(picked),
        "dropped": [
            story.data.ref(e) for e in mem
            if e.type in WORK and e.status in ("dropped", "shelved", "superseded")
        ],
        "open": b["left_open_total"],
        "to_do": sum(
            e.type == "decision" and e.status == "done"
            and core.status.decision_state(led.state, e) == "to do" for e in mem),
        "proof": [len(proofs) - old - unchecked, len(proofs)],
        "unrecorded": old,
        "finished": dict(collections.Counter(  # beside the tasks, by type
            e.type for e in mem if e.type != "task" and is_finished(e, led.rk_events))),
        "corrections": f.get("corrections", "").splitlines(),
    }


def _result(
    s: core.model.Entry, said: str
) -> tuple[list[story.shapes.Sentence], str]:
    """The sentences of the result of `s` and whether it was checked ("yes", "not
    checked", NOT_RECORDED, "" for no result). `said`: the result as rk show has it."""
    if s.status in ("dropped", "shelved"):  # it has a reason instead of a result
        why: str = str(s.extra.get("reason", ""))
        return [{"text": why, "ids": [], "verdict": ""}] if why else [], ""
    result: list[story.shapes.Sentence] = [
        {"text": text, "ids": ids, "verdict": v}
        for text, ids, v in core.stage.sentences(s)
    ]
    if said == ledger.constants.NOT_RECORDED:
        return result, said
    if not result and s.status != "done":
        return result, ""
    return result, "not checked" if core.stage.result_gap(s) else "yes"


def is_finished(e: core.model.Entry, events: bool) -> bool:
    """`e` is work that ended finished: no decision, no stage and none of rk's own
    events (`events`: they exist here), which are `done` from the start."""
    return e.status == "done" and e.type not in ("decision", "stage") and not (
        events and e.type == "event")


class _Turns:
    """Finds the turning points of a stage: releases, and decisions and tasks that were
    replaced, dropped, put aside or pinned."""

    def __init__(self, led: story.data.Ledger, s: core.model.Entry) -> None:
        """For stage `s`."""
        self.led: story.data.Ledger = led
        self.s: core.model.Entry = s
        self.names: dict[str, str] = {
            r["id"]: r["name"] for r in led.releases if r["stage"] == s.id}

    def how(self, e: core.model.Entry) -> str:
        """What made `e` a turning point, "" for nothing."""
        if e.id in self.names:
            return f"released {self.names[e.id]}"
        if e.type == "decision" and e.status == "superseded":
            return story.data.replacement(e)
        if e.status in ("dropped", "superseded", "shelved"):
            return "put aside" if e.status == "shelved" else "dropped"
        return "pinned" if story.data.pinned(e) else ""

    def among(self, mem: list[core.model.Entry]) -> list[core.model.Entry]:
        """The last TURNS_MAX turning points in the stage with the entries `mem`."""
        turns: list[core.model.Entry] = [e for e in (self.s, *mem) if self._is_turn(e)]
        return sorted(turns, key=self._at)[-ledger.constants.TURNS_MAX :]

    def _at(self, e: core.model.Entry) -> tuple[datetime.datetime, int]:
        """When `e` got its present status; the time counts, not the place in the
        file: the lines of a second computer come later."""
        never: datetime.datetime = datetime.datetime.min.replace(
            tzinfo=datetime.timezone.utc)
        v: story.shapes.LogLine | None = self.led.ended.get(e.id)
        return (story.data.when(v["ts"]) or never, v["line"]) if v else (never, 0)

    def _is_turn(self, e: core.model.Entry) -> bool:
        """Whether `e` is a turning point of the stage, not of a later one."""
        if e.id in self.names:
            return True
        if e.type != "task" and (e.type != "decision" or e.status == "dropped"):
            return False
        if not self.how(e):
            return False
        end: story.shapes.LogLine | None = self.led.ended.get(e.id)
        late: bool = (  # it ended after its stage did: no turn of that stage
            self.s.status in story.data.CLOSED and e.status in story.data.CLOSED
            and e.status != "done"
            and (end is None or end["ev"] != "add")
            and self._at(e) > self._at(self.s)
        )
        return not late
