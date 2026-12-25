"""Which debts a task repairs, and how they move with it.

A part of the ledger store: __init__.py lists all of them.

The options --fixes and --fixes-drop stand here, and `Debts`: every command that changes
the status of a task hands its events to `Debts.follow`, which adds those of the debts
that the task repairs. `ask_links` asks about debts that are only linked. What only
reads this relation stands in core/status.py.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from typing import NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, entry_ops

ASKED: int = 3  # links that one question names; a longer line is not read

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
    now: core.model.Folding = core.book.layer(state)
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


class Turn(NamedTuple):
    """A debt of a task that a write changes, and what its tasks say of it."""

    debt: core.model.Entry
    was: str  # what they said before the write
    to: str  # what they say after it
    tasks: list[core.model.Entry]  # those that repair it after the write
    by: core.model.Entry  # the task behind whose line the receipt names the debt


def _turns(
    state: core.model.State, now: core.model.State, events: list[core.model.Event]
) -> list[Turn]:
    """The debts of the tasks that `events` change, each once; `now`: the entries after
    them. `by` is a task that repairs the debt, when the write changes one, else one
    that gave it up."""
    before: dict[str, list[core.model.Entry]] = core.status.repairers(state)
    after: dict[str, list[core.model.Entry]] = core.status.repairers(now)
    by: dict[str, core.model.Entry] = {}
    for eid in dict.fromkeys(str(ev["id"]) for ev in events):
        for i in _touched(state.get(eid), now[eid]):
            if i in now and (i not in by or now[eid] in after.get(i, [])):
                by[i] = now[eid]
    return [
        Turn(
            now[i], core.status.repaired(before.get(i, [])),
            core.status.repaired(after.get(i, [])), after.get(i, []), task,
        )
        for i, task in by.items()
    ]


def _hurdle(state: core.model.State, turn: Turn) -> str:
    """Why the debt cannot go forward as its tasks say, and what to do; "" when it can.
    Giving a task up repairs nothing, and a debt that is not staged when its tasks are
    was taken back or never got there: then only a person moves it on."""
    e: core.model.Entry = turn.debt
    command: str = core.status.repair_command(e, turn.tasks)
    if turn.by not in turn.tasks:
        ids: str = ", ".join(t.id for t in turn.tasks)
        return f"only {ids} repaired it; if that is all: {command}"
    if turn.was == "staged" != e.status and turn.to == "done":
        return (
            f"it was not staged when {turn.by.id} ended; if it is repaired: {command}"
        )
    if turn.to == "staged":  # rk land and rk close look at no stage either
        try:
            core.stage.check_open(
                state, e.stage, e.type, turn.to, f"rk set {e.id} --stage S-<n>"
            )
        except core.model.LedgerError as err:
            return f"{err}; then {command}"
    return "" if e.desc else f"it has no desc; {command}"


def _why(turn: Turn) -> str:
    """Why the debt gets the status that its tasks say."""
    if turn.to == "open":
        return _least_far(turn.tasks)
    return core.status.repaired_by(turn.tasks)


def _move(who: str, turn: Turn) -> core.model.Event:
    """The event of `who` that gives the debt the status its tasks say."""
    e: core.model.Entry = turn.debt
    why: str = _why(turn)
    f: entry_ops.steps.Fields = {"status": turn.to, "reason": why}
    if e.note.splitlines()[-1:] != [why]:  # staged, then landed: said once
        f["note"] = ledger.inputs.note_plus(e.note, why)
    if turn.to != "open":
        f["checked"] = _proof(e, turn.tasks)
    return core.model.make_event(who, "set", e.id, f)


def _moved(turn: Turn) -> str:
    """The line that says how the debt moved."""
    e: core.model.Entry = turn.debt
    if turn.to == "open":
        return f"{e.id} back to open: {_why(turn)}"
    verb: str = turn.to
    if verb == "done":
        verb = "landed" if e.status == "staged" else "closed"
    along: str = " with it" if turn.by.status == turn.to else ""
    return f"{e.id} {verb}{along} ({_why(turn)})"


def waits(debt: core.model.Entry, tasks: list[core.model.Entry]) -> str:
    """The line that says for which of its `tasks` a debt waits."""
    return f"{debt.id} stays {debt.status}: {_least_far(tasks)}"


class Debts:
    """The debts that the tasks of one write repair: which of them move with it, and
    what the receipt says of them."""

    def __init__(self, who: str) -> None:
        """Nothing is written yet; `who` writes."""
        self.who: str = who
        self.moves: list[core.model.Event] = []
        self.said: dict[str, list[str]] = {}  # task: lines behind its own
        self.notes: list[str] = []

    def follow(
        self, state: core.model.State, events: list[core.model.Event]
    ) -> list[core.model.Event]:
        """`events` and behind them the moves of the debts that their tasks repair. A
        debt moves only when its tasks say something else than before, so one that was
        staged by hand stays so, and only through a task that repairs it when it goes
        forward. One that gets its status from `events` keeps that. A debt that cannot
        move never refuses what the user asked for."""
        now: core.model.State = _after(state, events)
        for turn in _turns(state, now, events):
            if turn.debt.status == "done":
                self._warn(turn)
            elif turn.debt.status in ledger.constants.OPEN_STATUSES:
                self._judge(now, turn)
        return [*events, *self.moves]

    def _warn(self, turn: Turn) -> None:
        """Notes that a done debt stays done though its tasks no longer say so."""
        if turn.was == "done" != turn.to:
            e: core.model.Entry = turn.debt
            self.notes.append(
                f"note: {e.id} stays done, but {_least_far(turn.tasks)}; if it is not "
                f'repaired after all: rk reopen {e.id} --note "<why>"'
            )

    def _judge(self, state: core.model.State, turn: Turn) -> None:
        """Moves an unfinished debt, or says why it stays."""
        e: core.model.Entry = turn.debt
        step: int = core.status.step(e)
        line: str = ""
        if turn.was == turn.to or core.status.STEPS[step] == turn.to:
            if core.status.STEPS.index(turn.to) > step:  # a person took it back
                line = (
                    f"{e.id} stays {e.status}: its tasks were {turn.to} before; if it "
                    f"is repaired: {core.status.repair_command(e, turn.tasks)}"
                )
            elif turn.by in turn.tasks and core.status.step(turn.by) > step:
                line = waits(e, turn.tasks)
        elif turn.to != "open" and (hurdle := _hurdle(state, turn)):
            line = f"{e.id} stays {e.status}: {hurdle}"
        else:
            self.moves.append(_move(self.who, turn))
            line = _moved(turn)
        if line:
            self.said.setdefault(turn.by.id, []).append(f"  {line}")

    def lines(self, eid: str) -> list[str]:
        """What the receipt says of the debts behind the line of task `eid`."""
        return self.said.get(eid, [])

    def say(self, eid: str) -> None:
        """Prints `lines`."""
        for line in self.lines(eid):
            print(line)

    def warn(self) -> None:
        """On stderr, once the lines are written: the debts that stay done though their
        task goes on."""
        for note in self.notes:
            print(note, file=sys.stderr)


def _touched(old: core.model.Entry | None, new: core.model.Entry) -> list[str]:
    """The debts of a task whose status or list of debts a write changes, those that it
    gave up too; `old`: the task before, None for a new one."""
    before: list[str] = core.status.fixes(old) if old else []
    after: list[str] = core.status.fixes(new)
    if old and (old.status, before) == (new.status, after):
        return []
    return core.model.union(before, after)


# ---- the links that nobody spoke of -------------------------------------------------


def ended(state: core.model.State, events: list[core.model.Event]) -> list[str]:
    """The entries that `events` stage or end; not one that was staged already, whose
    links were asked about then. `state`: the entries before."""
    out: list[str] = []
    for ev in events:
        eid: str = str(ev["id"])
        staged: bool = eid in state and state[eid].status == "staged"
        if _fields_of(ev).get("status") in ("staged", "done") and not staged:
            out.append(eid)
    return out


def ask_links(state: core.model.State, ids: list[str]) -> None:
    """On stderr one question about the links of the `ended` entries `ids`: whether they
    are repairs. It names at most ASKED pairs."""
    pairs: list[tuple[str, str]] = _unsaid(state, ids)
    if not pairs:
        return
    named: dict[str, list[str]] = {}
    for task, debt in pairs[:ASKED]:
        named.setdefault(task, []).append(debt)
    asked: str = "; does ".join(
        f"{t} repair {', '.join(debts)}" for t, debts in named.items()
    )
    commands: str = "; ".join(
        f"rk set {t} --fixes {','.join(debts)}" for t, debts in named.items()
    )
    more: str = f"; +{len(pairs) - ASKED} more" if len(pairs) > ASKED else ""
    print(
        f"note: only linked: does {asked}? If so: {commands}{more}", file=sys.stderr
    )


def _unsaid(state: core.model.State, ids: list[str]) -> list[tuple[str, str]]:
    """The pairs of a task and a debt that are linked without --fixes, for each of
    `ids`: of a task its open debts, of a debt that no task repairs its finished
    tasks."""
    repaired: dict[str, list[core.model.Entry]] = core.status.repairers(state)
    out: list[tuple[str, str]] = []
    for e in (state[i] for i in ids if i not in repaired):
        for x in state.values():
            if x.id not in e.links and e.id not in x.links:
                continue
            task, debt = (e, x) if e.type == "task" else (x, e)
            fits: bool = (
                debt.status in ledger.constants.OPEN_STATUSES if e is task
                else task.status in ("staged", "done")
            )
            if fits and _may_repair(task, debt):
                out.append((task.id, debt.id))
    return list(dict.fromkeys(out))


def _may_repair(task: core.model.Entry, debt: core.model.Entry) -> bool:
    """Whether `task` could repair `debt` and does not say so. A review repairs nothing,
    and a debt that is younger than the task was mostly only found by it."""
    return (
        (task.type, debt.type) == ("task", "debt")
        and not core.status.is_review(task)
        and debt.lines[0] < task.lines[0]
        and debt.id not in core.status.fixes(task)
    )
