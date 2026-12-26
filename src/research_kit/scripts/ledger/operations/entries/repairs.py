"""Which debts a task repairs, and how they move with it.

A part of the ledger store: __init__.py lists all of them.

The options --fixes and --fixes-drop stand here, and `Debts`: every command that changes
the status of a task hands its events to `Debts.follow`, which adds those of the debts
that the task repairs. `ask_links` asks about debts that are only linked. What only
reads this relation stands in core/entry_types/status.py.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from typing import NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite

ASKED: int = 3  # links that one question names; a longer line is not read

# ---- --fixes and --fixes-drop -------------------------------------------------------


def named(state: core.entry.State, given: list[str], flag: str) -> list[str]:
    """The debts that the option `flag` names; refuses another entry, and a value that
    names none."""
    ids: list[str] = arguments.checks.real_links(state, given, flag)
    if given and not ids:
        raise ledger.errors.LedgerError(f"{flag} needs the id of a debt: {flag} DB-<n>")
    for i in ids:
        if state[i].type != "debt":
            raise ledger.errors.LedgerError(
                f"{flag} {i}: {i} is {entry_types.naming.with_article(state[i].type)}, "
                "and a "
                f"task repairs a debt; name another entry with --link {i}"
            )
    return ids


def new_fields(
    state: core.entry.State, given: list[str], links: list[str]
) -> core.entry.Fields:
    """The fields of a new task that --fixes sets; its `links` get the debts too."""
    ids: list[str] = named(state, given, "--fixes")
    if not ids:
        return {}
    return {"fixes": ", ".join(ids), "links": core.entry.union(links, ids)}


def set_fields(
    state: core.entry.State,
    e: core.entry.Entry,
    more: list[str],
    drop: list[str],
    links: list[str],
) -> core.entry.Fields:
    """What --fixes (`more`) and --fixes-drop change in `e`, {} when nothing does. A
    debt that comes is put into `links`, one that goes stays there. Refuses an entry
    that is no task."""
    if not more and not drop:
        return {}
    if e.type != "task":
        raise ledger.errors.LedgerError(
            f"{e.id} is {entry_types.naming.with_article(e.type)}: --fixes and "
            "--fixes-drop go "
            "on the task that repairs a debt: rk set T-<n> --fixes DB-<n>"
        )
    ids: list[str] = named(state, more, "--fixes")
    gone: list[str] = named(state, drop, "--fixes-drop")
    old: list[str] = entry_types.status.fixes(e)
    unknown: list[str] = [i for i in gone if i not in old]
    if unknown:
        raise ledger.errors.LedgerError(
            f"--fixes-drop {', '.join(unknown)}: {e.id} does not say that it repairs "
            f"it (fixes: {', '.join(old) or 'none'})"
        )
    now: list[str] = core.entry.union([i for i in old if i not in gone], ids)
    f: core.entry.Fields = {}
    if now != old:
        f["fixes"] = ", ".join(now)
    if not set(ids).issubset(links):
        f["links"] = core.entry.union(links, ids)
    return f


# ---- the debts follow their tasks ---------------------------------------------------


def _fields_of(ev: core.change.Event) -> core.entry.Fields:
    """The fields an event sets."""
    f: object = ev["f"]
    return f if isinstance(f, dict) else {}


def _after(
    state: core.entry.State, events: list[core.change.Event]
) -> core.entry.State:
    """The entries as they are once `events` are written; `state` stays as it is. Not
    the claims: they change no task and no debt."""
    now: core.entry.Folding = sqlite.book.layer(state)
    for ev in events:
        if ev["ev"] == "claim":
            continue
        eid: str = str(ev["id"])
        if eid in now:
            e: core.entry.Entry = now[eid]
            now[eid] = replace(e, extra=dict(e.extra), lines=list(e.lines))
        entry_types.fold.fold_as_given([(0, ev)], now)
    return now


def _least_far(tasks: list[core.entry.Entry]) -> str:
    """Which of `tasks`, all that repair one debt, keep it from being further."""
    if not tasks:
        return "no task repairs it now"
    least: int = min(map(entry_types.status.step, tasks))
    too: str = " too" if len(tasks) > 1 else ""
    return ", ".join(
        f"{t.id} repairs it{too} and is {t.status}"
        for t in tasks if entry_types.status.step(t) == least
    )


def _proof(e: core.entry.Entry, tasks: list[core.entry.Entry]) -> str:
    """How we know that debt `e` is repaired: the text it was staged with by hand, else
    its `tasks` when each of them has a proof."""
    own: str = entry_types.status.proof(e) if e.status == "staged" else ""
    if own and not core.entry.ids_of(own.removeprefix("see ")):
        return own
    none: tuple[str, ...] = (
        "", ledger.constants.NOT_CHECKED, ledger.constants.NOT_RECORDED
    )
    if any(entry_types.status.proof(t) in none for t in tasks):
        return ""
    return f"see {', '.join(t.id for t in tasks)}"


class Turn(NamedTuple):
    """A debt of a task that a write changes, and what its tasks say of it."""

    debt: core.entry.Entry
    was: str  # what they said before the write
    to: str  # what they say after it
    tasks: list[core.entry.Entry]  # those that repair it after the write
    by: core.entry.Entry  # the task behind whose line the receipt names the debt


def _turns(
    state: core.entry.State, now: core.entry.State, events: list[core.change.Event]
) -> list[Turn]:
    """The debts of the tasks that `events` change, each once; `now`: the entries after
    them. `by` is a task that repairs the debt, when the write changes one, else one
    that gave it up."""
    touched: dict[str, list[str]] = {
        eid: _touched(state.get(eid), now[eid])
        for eid in dict.fromkeys(str(ev["id"]) for ev in events)
    }
    debts: list[str] = list(dict.fromkeys(i for ids in touched.values() for i in ids))
    if not debts:
        return []
    before: dict[str, list[core.entry.Entry]] = entry_types.status.repairers(
        state, debts
    )
    after: dict[str, list[core.entry.Entry]] = entry_types.status.repairers(now, debts)
    by: dict[str, core.entry.Entry] = {}
    for eid, ids in touched.items():
        for i in ids:
            if i in now and (i not in by or now[eid] in after.get(i, [])):
                by[i] = now[eid]
    return [
        Turn(
            now[i], entry_types.status.repaired(before.get(i, [])),
            entry_types.status.repaired(after.get(i, [])), after.get(i, []), task,
        )
        for i, task in by.items()
    ]


def _hurdle(state: core.entry.State, turn: Turn) -> str:
    """Why the debt cannot go forward as its tasks say, and what to do; "" when it can.
    Giving a task up repairs nothing, and a debt that is not staged when its tasks are
    was taken back or never got there: then only a person moves it on."""
    e: core.entry.Entry = turn.debt
    command: str = entry_types.status.repair_command(e, turn.tasks)
    if turn.by not in turn.tasks:
        ids: str = ", ".join(t.id for t in turn.tasks)
        return f"only {ids} repaired it; if that is all: {command}"
    if turn.was == "staged" != e.status and turn.to == "done":
        return (
            f"it was not staged when {turn.by.id} ended; if it is repaired: {command}"
        )
    if turn.to == "staged":  # rk land and rk close look at no stage either
        try:
            entry_types.stage.check_open(
                state, e.stage, e.type, turn.to, f"rk set {e.id} --stage S-<n>"
            )
        except ledger.errors.LedgerError as err:
            return f"{err}; then {command}"
    return "" if e.desc else f"it has no desc; {command}"


def _why(turn: Turn) -> str:
    """Why the debt gets the status that its tasks say."""
    if turn.to == "open":
        return _least_far(turn.tasks)
    return entry_types.status.repaired_by(turn.tasks)


def _move(who: str, turn: Turn) -> core.change.Event:
    """The event of `who` that gives the debt the status its tasks say."""
    e: core.entry.Entry = turn.debt
    why: str = _why(turn)
    f: core.entry.Fields = {"status": turn.to, "reason": why}
    if e.note.splitlines()[-1:] != [why]:  # staged, then landed: said once
        f["note"] = arguments.checks.note_plus(e.note, why)
    if turn.to != "open":
        f["checked"] = _proof(e, turn.tasks)
    return project.session.make_event(who, "set", e.id, f)


def _moved(turn: Turn) -> str:
    """The line that says how the debt moved."""
    e: core.entry.Entry = turn.debt
    if turn.to == "open":
        return f"{e.id} back to open: {_why(turn)}"
    verb: str = turn.to
    if verb == "done":
        verb = "landed" if e.status == "staged" else "closed"
    along: str = " with it" if turn.by.status == turn.to else ""
    return f"{e.id} {verb}{along} ({_why(turn)})"


def waits(debt: core.entry.Entry, tasks: list[core.entry.Entry]) -> str:
    """The line that says for which of its `tasks` a debt waits."""
    return f"{debt.id} stays {debt.status}: {_least_far(tasks)}"


class Debts:
    """The debts that the tasks of one write repair: which of them move with it, and
    what the receipt says of them."""

    def __init__(self, who: str) -> None:
        """Nothing is written yet; `who` writes."""
        self.who: str = who
        self.moves: list[core.change.Event] = []
        self.said: dict[str, list[str]] = {}  # task: lines behind its own
        self.notes: list[str] = []

    def follow(
        self, state: core.entry.State, events: list[core.change.Event]
    ) -> list[core.change.Event]:
        """`events` and behind them the moves of the debts that their tasks repair. A
        debt moves only when its tasks say something else than before, so one that was
        staged by hand stays so, and only through a task that repairs it when it goes
        forward. One that gets its status from `events` keeps that. A debt that cannot
        move never refuses what the user asked for."""
        now: core.entry.State = _after(state, events)
        for turn in _turns(state, now, events):
            if turn.debt.status == "done":
                self._warn(turn)
            elif turn.debt.status in ledger.constants.OPEN_STATUSES:
                self._judge(now, turn)
        return [*events, *self.moves]

    def _warn(self, turn: Turn) -> None:
        """Notes that a done debt stays done though its tasks no longer say so."""
        if turn.was == "done" != turn.to:
            e: core.entry.Entry = turn.debt
            self.notes.append(
                f"note: {e.id} stays done, but {_least_far(turn.tasks)}; if it is not "
                f'repaired after all: rk reopen {e.id} --note "<why>"'
            )

    def _judge(self, state: core.entry.State, turn: Turn) -> None:
        """Moves an unfinished debt, or says why it stays."""
        e: core.entry.Entry = turn.debt
        step: int = entry_types.status.step(e)
        line: str = ""
        if turn.was == turn.to or entry_types.status.STEPS[step] == turn.to:
            if entry_types.status.STEPS.index(turn.to) > step:  # a person took it back
                line = (
                    f"{e.id} stays {e.status}: its tasks were {turn.to} before; if it "
                    f"is repaired: {entry_types.status.repair_command(e, turn.tasks)}"
                )
            elif turn.by in turn.tasks and entry_types.status.step(turn.by) > step:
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


def _touched(old: core.entry.Entry | None, new: core.entry.Entry) -> list[str]:
    """The debts of a task whose status or list of debts a write changes, those that it
    gave up too; `old`: the task before, None for a new one."""
    before: list[str] = entry_types.status.fixes(old) if old else []
    after: list[str] = entry_types.status.fixes(new)
    if old and (old.status, before) == (new.status, after):
        return []
    return core.entry.union(before, after)


# ---- the links that nobody spoke of -------------------------------------------------


def ended(state: core.entry.State, events: list[core.change.Event]) -> list[str]:
    """The entries that `events` stage or end; not one that was staged already, whose
    links were asked about then. `state`: the entries before."""
    out: list[str] = []
    for ev in events:
        eid: str = str(ev["id"])
        staged: bool = eid in state and state[eid].status == "staged"
        if _fields_of(ev).get("status") in ("staged", "done") and not staged:
            out.append(eid)
    return out


def ask_links(state: core.entry.State, ids: list[str]) -> None:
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


def _unsaid(state: core.entry.State, ids: list[str]) -> list[tuple[str, str]]:
    """The pairs of a task and a debt that are linked without --fixes, for each of
    `ids`: of a task its open debts, of a debt that no task repairs its finished
    tasks."""
    repaired: dict[str, list[core.entry.Entry]] = entry_types.status.repairers(
        state, ids
    )
    out: list[tuple[str, str]] = []
    for e in (state[i] for i in ids if i not in repaired):
        # leaves out entries without a link to or from `e`: they are no pair with it
        eid: str = sqlite.book.text(e.id)
        near: core.entry.State = sqlite.book.some(
            state,
            f"id IN (SELECT dst FROM links WHERE kind = 'link' AND src = {eid} "
            f"UNION SELECT src FROM links WHERE kind = 'link' AND dst = {eid})",
        )
        for x in near.values():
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


def _may_repair(task: core.entry.Entry, debt: core.entry.Entry) -> bool:
    """Whether `task` could repair `debt` and does not say so. A review repairs nothing,
    and a debt that is younger than the task was mostly only found by it."""
    return (
        (task.type, debt.type) == ("task", "debt")
        and not entry_types.status.is_review(task)
        and debt.lines[0] < task.lines[0]
        and debt.id not in entry_types.status.fixes(task)
    )
