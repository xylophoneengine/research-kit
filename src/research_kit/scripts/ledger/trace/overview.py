"""The status page of the story: what happened since the user's last visit, and the
chapter of each stage (why, result, turning points).

The user's visits are trace/visits.py.
"""

from __future__ import annotations

import collections
import datetime

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, trace
from research_kit.scripts.ledger.core import entry_types

WORK: tuple[str, ...] = ("task", "debt", "deferred")  # what ends finished or dropped
IN_WORK: tuple[str, ...] = ("task", "debt")  # what one is on
STEPS_MAX: int = 3  # entries named as in work, and as coming next
VISIT_DAYS: int = 7  # what the strip shows while no earlier visit is known
ITEMS_MAX: int = 1000  # changes in the strip's data: a busy week, all of it
KINDS: tuple[tuple[str, str, str], ...] = (  # of the strip: what matters first
    ("release", "release", "releases"),  # kind, the words for one and for more
    ("stage", "stage opened or closed", "stages opened or closed"),
    ("decision", "decision", "decisions"), ("event", "event noted", "events noted"),
    ("dropped", "dropped or put aside", "dropped or put aside"),
    ("done", "finished", "finished"),
)

# ---- the status page: the strip (D-637) ---------------------------------------------


def happened(
    e: core.entry.Entry, now: str, ev: str, was: str, events: bool
) -> tuple[str, str]:
    """(kind, what) of a ledger line `ev`, which gives entry `e` the status `now`;
    `was`: the one before. `events`: rk's own events exist here (`own_event`)."""
    again: bool = was in trace.data.CLOSED
    what: str = {
        "open": "added" if ev == "add" else "reopened" if again
        else "back to open",
        "running": "started", "done": "finished", "shelved": "put aside",
    }.get(now, now)
    if e.type == "decision":
        own: dict[str, str] = {
            "superseded": trace.data.replacement(e), "done": "decided"
        }
        return "decision", own.get(now, what)
    if e.type == "stage" and now != "planned":
        own = {"open": what if again else "opened", "done": "closed"}
        return "stage", own.get(now, what)
    if e.type == "event" and events:
        return "event", "happened" if now == "done" else what
    if e.type in WORK and now in trace.data.CLOSED:
        return "done" if now == "done" else "dropped", what
    return "other", what


class Strip:
    """What happened since a visit: of each entry the newest change of each kind."""

    def __init__(
        self, led: trace.data.Ledger, visit: str, new: set[int] | None
    ) -> None:
        """Reads the events since `visit` (not known: since the start of the day seven
        days ago). `new`: the lines that were not here then (`visits.new_lines`); they
        count whatever their date, since those of a second computer come later. Without
        it the time decides, and a visit dated ahead of the clock is none."""
        now: datetime.datetime = datetime.datetime.now().astimezone()
        then: datetime.datetime | None = trace.data.when(visit)
        week: datetime.datetime = now - datetime.timedelta(days=VISIT_DAYS)
        self.led: trace.data.Ledger = led
        self.ahead: bool = then is not None and then > now
        self.known: bool = then is not None and not (self.ahead and new is None)
        self.new: set[int] | None = new if self.known else None
        self.since: str = visit if self.known else week.replace(
            hour=0, minute=0, second=0, microsecond=0
        ).isoformat()
        self.start: datetime.datetime = trace.data.when(self.since) or week
        # (id, kind): its moment, its line, the item
        self.found: dict[
            tuple[str, str], tuple[datetime.datetime, int, trace.shapes.Item]] = {}
        self._read()

    def _read(self) -> None:
        """Fills `found` from the events, in the order of the ledger."""
        was: dict[str, str] = {}
        for v in self.led.rows:
            e: core.entry.Entry = self.led.state[v["id"]]
            if not v["status"]:
                continue
            if not self.led.imports(v):
                for end in ("done", "dropped"):  # open again: it did not end
                    self.found.pop((e.id, end), None)
                kind, what = happened(
                    e, v["status"], v["ev"], was.get(e.id, ""), self.led.rk_events
                )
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
        self, e: core.entry.Entry, kind: str, what: str, v: trace.shapes.LogLine
    ) -> None:
        """Notes event `v` of `e`, unless it was there at the visit."""
        at: datetime.datetime | None = trace.data.when(v["ts"])
        if at is None:
            return
        older: bool = at < self.start
        if older if self.new is None else v["line"] not in self.new:
            return
        if older and not self.ahead:
            what += ", arrived since"
        self.found[e.id, kind] = (at, v["line"], {
            "ts": v["ts"], "kind": kind, "what": what, **trace.data.ref(e),
            "stage": e.stage,
            "shown": kind != "other" and (kind != "event" or trace.data.pinned(e)),
        })

    def items(self) -> list[trace.shapes.Item]:
        """All that was found, oldest first."""
        return [x for _, _, x in sorted(self.found.values(), key=lambda f: f[:2])]


def strip_data(
    led: trace.data.Ledger, strip: Strip, again: dict[str, list[str]]
) -> trace.shapes.Strip:
    """What happened since the visit, what we were on, what comes next, and what waits
    for the user."""
    items: list[trace.shapes.Item] = strip.items()
    on: core.entry.Entry | None = _noted(led, strip.start)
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
            and entry_types.status.shown_open(led.state, e)
            for e in led.state.values()),
    }


def _kept(items: list[trace.shapes.Item]) -> list[trace.shapes.Item]:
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
    led: trace.data.Ledger, start: datetime.datetime
) -> core.entry.Entry | None:
    """The newest event that names a next step, None once a task or a debt has changed
    after it: nobody writes one at an automatic compact, so an old one says nothing of
    now. `start` stands for a date that cannot be read."""
    note: core.entry.Entry | None = max(
        (e for e in led.state.values() if led.rk_events and e.type == "event"
         and e.status != "dropped" and e.extra.get("next")),
        key=lambda e: (trace.data.when(e.created) or start, e.lines[0]), default=None,
    )
    changed: int = max(  # the index numbers the lines by their time
        (v["line"] for v in led.rows
         if led.state[v["id"]].type in IN_WORK and not led.imports(v)), default=0)
    return note if note and note.lines[0] > changed else None


def _step(e: core.entry.Entry, ts: str) -> trace.shapes.Step:
    """`e` as a line of what is in work or comes next, with the time `ts`."""
    return {**trace.data.ref(e), "status": e.status, "stage": e.stage, "ts": ts}


def _in_work(led: trace.data.Ledger) -> trace.shapes.Steps:
    """The running tasks and debts, the one changed last first; while none runs, those
    finished last (they are no list to go through: none is counted as left out)."""
    mine: list[core.entry.Entry] = [
        e for e in led.state.values() if e.type in IN_WORK]
    running: list[core.entry.Entry] = sorted(
        (e for e in mine if e.status == "running"), key=lambda e: -e.lines[-1])
    if running:
        return {
            "items": [_step(e, e.updated) for e in running[:STEPS_MAX]],
            "total": len(running)}
    ends: list[trace.shapes.LogLine] = sorted(
        (led.ended[e.id] for e in mine if e.status == "done"),
        key=lambda v: -v["line"])
    items: list[trace.shapes.Step] = [
        _step(led.state[v["id"]], v["ts"]) for v in ends if not led.imports(v)
    ][:STEPS_MAX]
    return {"items": items, "total": len(items)}


def _coming(led: trace.data.Ledger) -> trace.shapes.Steps:
    """What is built and waits to land, then the open tasks; of both first those of the
    open stages (of none: those outside a stage), in the order of rk list. What is the
    user's stands in `_needs`. All of them: no filter of the list names the same
    entries, so the page shows the rest itself."""
    stages: set[str] = {s.id for s in led.stages if s.status == "open"} or {""}
    found: list[core.entry.Entry] = sorted(
        (
            e
            for e in led.state.values()
            if e.owner != "user"
            and (e.status == "staged" or e.type == "task" and e.status == "open")
        ),
        key=lambda e: (
            e.status != "staged",
            e.stage not in stages,
            entry_types.status.sort_key(e),
        ),
    )
    return {"items": [_step(e, e.updated) for e in found], "total": len(found)}


def _needs(
    led: trace.data.Ledger, again: dict[str, list[str]]
) -> list[trace.shapes.Need]:
    """What waits for the user: what rests on a decision that no longer counts; their
    open entries, but none put aside on purpose; then the open stages that only lack
    the sign-off."""
    marked: list[core.entry.Entry] = [
        led.state[i] for i in entry_types.basis.check_again(led.state)
    ]
    mine: list[tuple[core.entry.Entry, str]] = (
        [(e, entry_types.basis.mark(led.state, e)) for e in marked]
        + [
            (e, f"{e.type} for you, {e.status}")
            for e in led.state.values()
            if e.owner == "user"
            and e.type not in ("deferred", "stage")
            and entry_types.status.shown_open(led.state, e)
            and e not in marked
        ]
        + [
            (s, "its result is checked and waits for your sign-off")
            for s in led.stages
            if s.status == "open"
            and not entry_types.stage.result_gap(s)
            and not again[s.id]
        ]
    )
    return [{**trace.data.ref(e), "stage": e.stage, "why": why} for e, why in mine]


# ---- the status page: the chapters (D-637) ------------------------------------------


def chapter(
    led: trace.data.Ledger, b: trace.shapes.Digest, again: list[str]
) -> trace.shapes.Chapter:
    """Why stage `b` was opened, its result, its turning points and what is
    left; `again`: what of the result to check again."""
    s: core.entry.Entry = led.state[b["id"]]
    mem: list[core.entry.Entry] = led.members.get(s.id, [])
    f: dict[str, str] = entry_types.stage.stage_texts(s)
    result, checked = _result(s, f.get("result", ""))
    turns: _Turns = _Turns(led, s)
    picked: list[core.entry.Entry] = [
        led.state[i] for i in f.get("turns", "").split(", ") if i in led.state]
    proofs: list[str] = [
        entry_types.status.proof(e)
        for e in mem
        if e.type == "task" and e.status == "done"
    ]
    old: int = proofs.count(ledger.constants.NOT_RECORDED)
    unchecked: int = proofs.count(ledger.constants.NOT_CHECKED)
    return {
        "why": f.get("why", ""),
        "why_by": f.get("why_by", ""),
        "why_from": [i for i in f.get("why_from", "").split(", ") if i],
        "result": result,
        "checked": checked,
        "unchecked": f.get("unchecked", ""),
        "again": again,
        "turns": [
            {**trace.data.ref(e), "how": turns.how(e)}
            for e in picked or turns.among(mem)
        ],
        "dropped": [
            trace.data.ref(e)
            for e in mem
            if e.type in WORK and e.status in ("dropped", "shelved", "superseded")
        ],
        "open": sum(map(core.entry.is_open, mem)),
        "to_do": sum(
            e.type == "decision"
            and e.status == "done"
            and entry_types.status.decision_state(led.state, e) == "to do"
            for e in mem
        ),
        "proof": [len(proofs) - old - unchecked, len(proofs)],
        "unrecorded": old,
        "finished": dict(
            collections.Counter(  # beside the tasks, by type
                e.type
                for e in mem
                if e.type != "task" and is_finished(e, led.rk_events)
            )
        ),
        "corrections": f.get("corrections", "").splitlines(),
    }


def _result(
    s: core.entry.Entry, said: str
) -> tuple[list[trace.shapes.Sentence], str]:
    """The sentences of the result of `s` and whether it was checked ("yes", "not
    checked", NOT_RECORDED, "" for no result). `said`: the result as rk show has it."""
    if s.status in ("dropped", "shelved"):  # it has a reason instead of a result
        why: str = str(s.extra.get("reason", ""))
        return [{"text": why, "ids": [], "verdict": ""}] if why else [], ""
    result: list[trace.shapes.Sentence] = [
        {"text": text, "ids": ids, "verdict": v}
        for text, ids, v in entry_types.stage.sentences(s)
    ]
    if said == ledger.constants.NOT_RECORDED:
        return result, said
    if not result and s.status != "done":
        return result, ""
    return result, "not checked" if entry_types.stage.result_gap(s) else "yes"


def is_finished(e: core.entry.Entry, events: bool) -> bool:
    """`e` is work that ended finished: no decision, no stage and none of rk's own
    events (`events`: they exist here), which are `done` from the start."""
    return e.status == "done" and e.type not in ("decision", "stage") and not (
        events and e.type == "event")


class _Turns:
    """Finds the turning points of a stage: releases, and decisions and tasks that were
    replaced, dropped, put aside or pinned."""

    def __init__(self, led: trace.data.Ledger, s: core.entry.Entry) -> None:
        """For stage `s`."""
        self.led: trace.data.Ledger = led
        self.s: core.entry.Entry = s
        self.names: dict[str, str] = {
            r["id"]: r["name"] for r in led.releases if r["stage"] == s.id}

    def how(self, e: core.entry.Entry) -> str:
        """What made `e` a turning point, "" for nothing."""
        if e.id in self.names:
            return f"released {self.names[e.id]}"
        if e.type == "decision" and e.status == "superseded":
            return trace.data.replacement(e)
        if e.status in ("dropped", "superseded", "shelved"):
            return "put aside" if e.status == "shelved" else "dropped"
        return "pinned" if trace.data.pinned(e) else ""

    def among(self, mem: list[core.entry.Entry]) -> list[core.entry.Entry]:
        """The last TURNS_MAX turning points in the stage with the entries `mem`."""
        turns: list[core.entry.Entry] = [e for e in (self.s, *mem) if self._is_turn(e)]
        return sorted(turns, key=self._at)[-ledger.constants.TURNS_MAX :]

    def _at(self, e: core.entry.Entry) -> tuple[datetime.datetime, int]:
        """When `e` got its present status; the time counts, not the place in the
        file: the lines of a second computer come later."""
        never: datetime.datetime = datetime.datetime.min.replace(
            tzinfo=datetime.timezone.utc)
        v: trace.shapes.LogLine | None = self.led.ended.get(e.id)
        return (trace.data.when(v["ts"]) or never, v["line"]) if v else (never, 0)

    def _is_turn(self, e: core.entry.Entry) -> bool:
        """Whether `e` is a turning point of the stage, not of a later one."""
        if e.id in self.names:
            return True
        if e.type != "task" and (e.type != "decision" or e.status == "dropped"):
            return False
        if not self.how(e):
            return False
        end: trace.shapes.LogLine | None = self.led.ended.get(e.id)
        late: bool = (  # it ended after its stage did: no turn of that stage
            self.s.status in trace.data.CLOSED and e.status in trace.data.CLOSED
            and e.status != "done"
            and (end is None or end["ev"] != "add")
            and self._at(e) > self._at(self.s)
        )
        return not late
