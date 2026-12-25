"""Which debts a task repairs, and how they move with it.

A part of the ledger store: __init__.py lists all of them.

The options --fixes and --fixes-drop stand here, and `Debts`: every command that changes
the status of a task hands its events to `Debts.follow`, which adds those of the debts
that the task repairs. What only reads this relation stands in core/status.py.
"""

from __future__ import annotations

import sys
from dataclasses import replace

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, entry_ops

# ---- --fixes and --fixes-drop -------------------------------------------------------


def named(state: core.model.State, given: list[str], flag: str) -> list[str]:
    """The debts that the option `flag` names; refuses another entry, and a value that
    names none."""
    ids: list[str] = ledger.inputs.real_links(state, given, flag)
    if given and not ids:
        raise core.model.LedgerError(f"{flag} needs the id of a debt: {flag} DB-<n>")
    for i in ids:
        if state[i].type != "debt":
            raise core.model.LedgerError(
                f"{flag} {i}: {i} is {core.model.with_article(state[i].type)}, and a "
                f"task repairs a debt; name another entry with --link {i}"
            )
    return ids


def new_fields(
    state: core.model.State, given: list[str], links: list[str]
) -> entry_ops.steps.Fields:
    """The fields of a new task that --fixes sets; its `links` get the debts too."""
    ids: list[str] = named(state, given, "--fixes")
    if not ids:
        return {}
    return {"fixes": ", ".join(ids), "links": core.model.union(links, ids)}


def set_fields(
    state: core.model.State,
    e: core.model.Entry,
    more: list[str],
    drop: list[str],
    links: list[str],
) -> entry_ops.steps.Fields:
    """What --fixes (`more`) and --fixes-drop change in `e`, {} when nothing does. A
    debt that comes is put into `links`, one that goes stays there. Refuses an entry
    that is no task."""
    if not more and not drop:
        return {}
    if e.type != "task":
        raise core.model.LedgerError(
            f"{e.id} is {core.model.with_article(e.type)}: --fixes and --fixes-drop go "
            "on the task that repairs a debt: rk set T-<n> --fixes DB-<n>"
        )
    ids: list[str] = named(state, more, "--fixes")
    gone: list[str] = named(state, drop, "--fixes-drop")
    old: list[str] = core.status.fixes(e)
    unknown: list[str] = [i for i in gone if i not in old]
    if unknown:
        raise core.model.LedgerError(
            f"--fixes-drop {', '.join(unknown)}: {e.id} does not say that it repairs "
            f"it (fixes: {', '.join(old) or 'none'})"
        )
    now: list[str] = core.model.union([i for i in old if i not in gone], ids)
    f: entry_ops.steps.Fields = {}
    if now != old:
        f["fixes"] = ", ".join(now)
    if not set(ids).issubset(links):
        f["links"] = core.model.union(links, ids)
    return f


# ---- the debts follow their tasks ---------------------------------------------------


def _fields_of(ev: core.model.Event) -> entry_ops.steps.Fields:
    """The fields an event sets."""
    f: object = ev["f"]
    return f if isinstance(f, dict) else {}


def _after(
    state: core.model.State, events: list[core.model.Event]
) -> core.model.State:
    """The entries as they are once `events` are written; `state` stays as it is. Not
    the claims: they change no task and no debt."""
    now: core.model.State = dict(state)
    for ev in events:
        if ev["ev"] == "claim":
            continue
        eid: str = str(ev["id"])
        if eid in now:
            e: core.model.Entry = now[eid]
            now[eid] = replace(e, extra=dict(e.extra), lines=list(e.lines))
        core.model.fold_as_given([(0, ev)], now)
    return now


def _least_far(tasks: list[core.model.Entry]) -> str:
    """Which of `tasks`, all that repair one debt, keep it from being further."""
    if not tasks:
        return "no task repairs it now"
    least: int = min(map(core.status.step, tasks))
    too: str = " too" if len(tasks) > 1 else ""
    return ", ".join(
        f"{t.id} repairs it{too} and is {t.status}"
        for t in tasks if core.status.step(t) == least
    )


def _proof(e: core.model.Entry, tasks: list[core.model.Entry]) -> str:
    """How we know that debt `e` is repaired: the text it was staged with by hand, else
    its `tasks` when each of them has a proof."""
    own: str = core.status.proof(e) if e.status == "staged" else ""
    if own and not core.model.ids_of(own.removeprefix("see ")):
        return own
    none: tuple[str, ...] = (
        "", ledger.constants.NOT_CHECKED, ledger.constants.NOT_RECORDED
    )
    if any(core.status.proof(t) in none for t in tasks):
        return ""
    return f"see {', '.join(t.id for t in tasks)}"


def _hurdle(state: core.model.State, e: core.model.Entry, to: str) -> str:
    """Why debt `e` cannot get the status `to` (staged or done), as the start of what to
    do; "" when it can."""
    if to == "staged":  # rk land and rk close look at no stage either
        try:
            core.stage.check_open(
                state, e.stage, e.type, to, f"rk set {e.id} --stage S-<n>"
            )
        except core.model.LedgerError as err:
            return f"{err}; then "
    return "" if e.desc else "it has no desc; "


class Debts:
    """The debts that the tasks of one write repair: which of them move with it, and
    what the receipt says of them."""

    def __init__(self, who: str) -> None:
        """Nothing is written yet; `who` writes."""
        self.who: str = who
        self.given: list[core.model.Event] = []  # what the command itself writes
        self.moves: list[core.model.Event] = []
        self.said: dict[str, list[str]] = {}  # task: lines behind its own
        self.notes: list[str] = []

    def follow(
        self, state: core.model.State, events: list[core.model.Event]
    ) -> list[core.model.Event]:
        """`events` and behind them the moves of the debts that their tasks repair. A
        debt moves only when its tasks say something else than before, so one that was
        staged by hand stays so; one that gets its status from `events` keeps that."""
        self.given = events
        now: core.model.State = _after(state, events)
        by: dict[str, str] = {}  # debt: the last task here that says something new
        for eid in dict.fromkeys(str(ev["id"]) for ev in events):
            by.update(dict.fromkeys(_touched(state.get(eid), now[eid]), eid))
        own: set[str] = {str(ev["id"]) for ev in events if "status" in _fields_of(ev)}
        before: dict[str, list[core.model.Entry]] = core.status.repairers(state)
        after: dict[str, list[core.model.Entry]] = core.status.repairers(now)
        for i, task in by.items():
            if i in now and i not in own:
                was: str = core.status.repaired(before.get(i, []))
                self._judge(now, now[i], was, after.get(i, []), now[task])
        return [*events, *self.moves]

    def _judge(
        self,
        state: core.model.State,
        e: core.model.Entry,
        was: str,
        tasks: list[core.model.Entry],
        by: core.model.Entry,
    ) -> None:
        """Moves debt `e`, or says why it stays. `was`: what its tasks said before this
        write; `tasks`: those that repair it now; `by`: the one whose line it gets."""
        to: str = core.status.repaired(tasks)
        if e.status == "done":
            if was == "done" != to:
                self.notes.append(
                    f"note: {e.id} stays done, but {_least_far(tasks)}; if it is not "
                    f'repaired after all: rk reopen {e.id} --note "<why>"'
                )
            return
        if e.status not in ledger.constants.OPEN_STATUSES:
            return
        line: str = ""
        if was != to and core.status.step(e) != core.status.STEPS.index(to):
            line = self._move(state, e, to, tasks, by)
        elif core.status.step(by) > core.status.step(e) and by in tasks:
            line = f"{e.id} stays {e.status}: {_least_far(tasks)}"
        if line:
            self.said.setdefault(by.id, []).append(f"  {line}")

    def _move(
        self,
        state: core.model.State,
        e: core.model.Entry,
        to: str,
        tasks: list[core.model.Entry],
        by: core.model.Entry,
    ) -> str:
        """Gives debt `e` the status `to`; the line that says so, or why it cannot get
        it: that never refuses what the user asked for."""
        back: bool = to == "open"
        if not back and (hurdle := _hurdle(state, e, to)):
            command: str = core.status.repair_command(e, tasks)
            return f"{e.id} stays {e.status}: {hurdle}{command}"
        why: str = _least_far(tasks) if back else core.status.repaired_by(tasks)
        f: entry_ops.steps.Fields = {"status": to, "reason": why}
        if e.note.splitlines()[-1:] != [why]:  # staged, then landed: said once
            f["note"] = ledger.inputs.note_plus(e.note, why)
        if not back:
            f["checked"] = _proof(e, tasks)
        self.moves.append(core.model.make_event(self.who, "set", e.id, f))
        if back:
            return f"{e.id} back to open: {why}"
        verb: str = to
        if to == "done":
            verb = "landed" if e.status == "staged" else "closed"
        along: str = " with it" if by in tasks and by.status == to else ""
        return f"{e.id} {verb}{along} ({why})"

    def lines(self, eid: str) -> list[str]:
        """What the receipt says of the debts behind the line of task `eid`."""
        return self.said.get(eid, [])

    def say(self, eid: str) -> None:
        """Prints `lines`."""
        for line in self.lines(eid):
            print(line)

    def ask(self, state: core.model.State) -> None:
        """On stderr, once the lines are written: the debts that stay done though their
        task goes on, and one question about those that nobody spoke of."""
        for note in self.notes:
            print(note, file=sys.stderr)
        pairs: dict[str, list[str]] = self._unsaid(state)
        if not pairs:
            return
        asked: str = "; does ".join(
            f"{t} repair {', '.join(debts)}" for t, debts in pairs.items()
        )
        commands: str = "; ".join(
            f"rk set {t} --fixes {','.join(debts)}" for t, debts in pairs.items()
        )
        print(
            f"note: only linked: does {asked}? If so: {commands}", file=sys.stderr
        )

    def _unsaid(self, state: core.model.State) -> dict[str, list[str]]:
        """{task: debts} that are linked without --fixes, for each entry that the
        command staged or ended: of a task its open debts, of a debt that no task
        repairs its finished tasks. A review repairs nothing."""
        ended: list[core.model.Entry] = [
            state[str(ev["id"])]
            for ev in self.given
            if _fields_of(ev).get("status") in ("staged", "done")
        ]
        repaired: dict[str, list[core.model.Entry]] = core.status.repairers(state)
        out: dict[str, list[str]] = {}
        for e in ended:
            if e.type not in ("task", "debt") or e.id in repaired:
                continue
            for x in _linked(state, e):
                task, debt = (e, x) if e.type == "task" else (x, e)
                if (
                    _may_repair(task, debt, e)
                    and debt.id not in out.setdefault(task.id, [])
                ):
                    out[task.id].append(debt.id)
        return {t: debts for t, debts in out.items() if debts}


def _touched(old: core.model.Entry | None, new: core.model.Entry) -> list[str]:
    """The debts of a task whose status or list of debts a write changes, those that it
    gave up too; `old`: the task before, None for a new one."""
    before: list[str] = core.status.fixes(old) if old else []
    after: list[str] = core.status.fixes(new)
    if old and (old.status, before) == (new.status, after):
        return []
    return core.model.union(before, after)


def _linked(state: core.model.State, e: core.model.Entry) -> list[core.model.Entry]:
    """The entries that `e` links and those that link it."""
    return [x for x in state.values() if x.id in e.links or e.id in x.links]


def _may_repair(
    task: core.model.Entry, debt: core.model.Entry, ended: core.model.Entry
) -> bool:
    """Whether to ask if `task` repairs `debt`, one of which has just `ended`: it does
    not say so, and the other one is an open debt or a finished task."""
    if (task.type, debt.type) != ("task", "debt") or core.status.is_review(task):
        return False
    fits: bool = (
        debt.status in ledger.constants.OPEN_STATUSES if ended is task
        else task.status in ("staged", "done")
    )
    return fits and debt.id not in core.status.fixes(task)
