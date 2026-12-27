"""What rests on a decision, what to check again when that one no longer counts, and
which reason a task has.

A part of the ledger store: __init__.py lists all of them.

A decision or a task says with `rests_on` which decisions it is there for. When one of
them is replaced, dropped or shelved, `check_again` marks it until somebody answers. The
mark is worked out from the entries and never stored; the answers are (`ANSWERS`).
"""

from __future__ import annotations

import re

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types

CARRIERS: tuple[str, ...] = ("decision", "task")  # the types that can say it

WAYS: str = (  # of rk check-again
    '--still "<why>", --changed <new decision or task> "<why>" or --not-needed "<why>"'
)


# ---- what an entry says -------------------------------------------------------------
def rests_on(e: core.entry.Entry) -> list[str]:
    """The decisions that `e` says it rests on; [] for a type that cannot say it."""
    return core.entry.ids_of(e.extra.get("rests_on")) if e.type in CARRIERS else []


def linked(e: core.entry.Entry) -> list[str]:
    """What the trace links `e` with: its links, what it repairs and what it rests on. A
    link that only records a supersede is none: the trace shows the chain."""
    near: list[str] = [*e.links, *entry_types.status.fixes(e), *rests_on(e)]
    return [i for i in near if i not in (e.id, e.extra.get("supersedes"))]


def carries_out(task: core.entry.Entry, e: core.entry.Entry) -> bool:
    """Whether the ledger records that `task` does what `e` asks for: the task says that
    it repairs this debt, or this decision names in its `then` the task or a debt that
    the task repairs."""
    debts: list[str] = entry_types.status.fixes(task)
    return e.id in debts or (
        task.type == "task"
        and not {task.id, *debts}.isdisjoint(entry_types.status.then_ids(e)))


def is_above(n: core.entry.Entry, e: core.entry.Entry) -> bool:
    """Whether the trace shows `n` above `e`, which it is linked with: older ones, but a
    debt always above the task that repairs it, which often found it, and a decision
    above the task it names, which often was planned before, and above what says that it
    rests on it."""
    if carries_out(n, e) or e.id in rests_on(n):
        return False
    if carries_out(e, n) or n.id in rests_on(e):
        return True
    return n.lines[0] < e.lines[0]


def nothing_before(state: core.entry.State) -> list[core.entry.Entry]:
    """The decisions in force that have nothing above them in the trace and that
    replaced none."""
    below: set[str] = set()  # what has an entry above it
    for e in state.values():
        for n in (state[i] for i in linked(e) if i in state):
            below.update(x.id for x, y in ((e, n), (n, e)) if is_above(y, x))
    return [
        e for e in state.values() if (e.type, e.status) == ("decision", "done")
        and e.id not in below and e.extra.get("supersedes") not in state
    ]


def answers(e: core.entry.Entry) -> list[str]:
    """The answers stored on `e`, the later ones last."""
    return str(e.extra.get(ledger.constants.ANSWERS, "")).splitlines()


def answered(e: core.entry.Entry) -> dict[str, str]:
    """{decision that no longer counted: the answer of `e` about it that counts}, which
    is the last one."""
    return {core.numbers.head(x).partition(" ")[0]: x for x in answers(e)}


# ---- the mark -----------------------------------------------------------------------
def counts(state: core.entry.State, eid: str) -> bool:
    """Whether the decision `eid` still counts: also a replaced one that the new
    decision only carries on, as long as that one counts. One that is not there says
    nothing against it."""
    last: core.entry.Entry | None = state.get(_way(state, eid)[-1])
    return (
        last is None or last.type != "decision"
        or last.status not in ledger.constants.GIVEN_UP
    )


def _way(state: core.entry.State, eid: str) -> list[str]:
    """The decision `eid` and those that carry it on, each the one before it. Lines of
    two computers can close them to a ring: none stands in it twice."""
    out: list[str] = [eid]
    while (d := state.get(out[-1])) is not None and d.status == "superseded":
        new: core.entry.Entry | None = state.get(str(d.extra.get("superseded_by", "")))
        if new is None or not new.extra.get("carries_on") or new.id in out:
            break
        out.append(new.id)
    return out


def carried(state: core.entry.State, eid: str) -> list[str]:
    """The decision `eid` and those that it carries on, however many steps back."""
    out: list[str] = [eid]
    while state[out[-1]].extra.get("carries_on"):
        old: str = str(state[out[-1]].extra.get("supersedes", ""))
        if old not in state or old in out:
            break
        out.append(old)
    return out


def gone(state: core.entry.State, e: core.entry.Entry) -> list[str]:
    """The decisions `e` rests on that no longer count and that no answer is about."""
    # one that was dropped as not needed and is there again was not answered for that
    done: set[str] = {
        i
        for i, x in answered(e).items()
        if not core.numbers.head(x).endswith(" not needed")
    }
    return [i for i in rests_on(e) if i not in done and not counts(state, i)]


def is_live(e: core.entry.Entry) -> bool:
    """Whether `e` can be marked: a decision in force or a task not finished (D-763)."""
    if e.type == "decision":
        return e.status == "done"
    return e.type == "task" and e.status in ledger.constants.OPEN_STATUSES


def _resting(state: core.entry.State, finished: bool) -> list[core.entry.Entry]:
    """The entries that may rest on a decision which no longer counts."""
    if isinstance(state, entry_types.questions.Answers):
        state = state.resting_on_given_up(finished)
    return list(state.values())


def check_again(state: core.entry.State) -> dict[str, list[str]]:
    """{entry to check again: the decisions it rests on that no longer count}. One step
    only (D-756): what rests on a marked entry is not marked."""
    return {
        e.id: ids for e in _resting(state, finished=False)
        if is_live(e) and (ids := gone(state, e))
    }


def finished(state: core.entry.State) -> dict[str, list[str]]:
    """As `check_again`, for the finished tasks, which get no mark; newest first."""
    done: list[core.entry.Entry] = [
        e for e in _resting(state, finished=True)
        if e.type == "task" and e.status == "done"
    ]
    return {e.id: ids for e in reversed(done) if (ids := gone(state, e))}


# ---- the reason of a task -----------------------------------------------------------
class Reasons:
    """Finds the reason of a piece of work: a decision, a debt or an event of rk that
    was not dropped."""

    def __init__(self, state: core.entry.State, events: dict[str, bool]) -> None:
        """`events`: rk's events and whether they stand (`git.commits.rk_events`)."""
        self.state: core.entry.State = state
        self.rank: dict[str, int] = {i: k for k, i in enumerate(state)}
        self.stands: set[str] = {
            e.id for e in state.values() if events.get(e.id)
            or (e.type in ("decision", "debt") and e.status != "dropped")
        }
        self.named: dict[str, str] = {}  # work -> the decision that says it follows
        self.linked: dict[str, str] = {}  # work -> the debt or event that links it
        for e in state.values():
            if e.id not in self.stands:
                continue
            if e.type == "decision":  # its links do not say that it follows
                for i in entry_types.status.then_ids(e):
                    self.named.setdefault(i, e.id)
            else:
                for i in e.links:
                    self.linked.setdefault(i, e.id)

    def _links(self, i: str) -> list[str]:
        """The entries that `i` links, in ledger order."""
        links: list[str] = [x for x in self.state[i].links if x in self.rank]
        return sorted(links, key=lambda x: self.rank[x])

    def _own(self, i: str) -> str:
        """The reason that `i` has itself, "" for none: a decision that names it or that
        it links, else a debt or an event at either end of a link."""
        mine: list[str] = [x for x in self._links(i) if x in self.stands]
        return (
            self.named.get(i)
            or next((x for x in mine if self.state[x].type == "decision"), "")
            or next(iter(mine), "")
            or self.linked.get(i, "")
        )

    def of(self, eid: str) -> tuple[str, str]:
        """(the reason of `eid`, the linked task it comes through or ""): its own, else
        that of a task it links; ("", "") for none."""
        seen: set[str] = set()
        todo: list[tuple[str, str]] = [(eid, "")]
        for i, via in todo:  # grows while it is walked: the nearest reason first
            if i in seen:
                continue
            seen.add(i)
            if own := self._own(i):
                return own, via
            todo += [
                (x, via or x) for x in self._links(i) if self.state[x].type == "task"]
        return "", ""


# ---- in words -----------------------------------------------------------------------
def became(state: core.entry.State, eid: str) -> str:
    """What became of a decision that no longer counts, step by step where others
    carried it on."""
    way: list[str] = _way(state, eid)
    said: list[str] = [f"{a} was carried on by {b}" for a, b in zip(way, way[1:])]
    d: core.entry.Entry = state[way[-1]]
    new: object = d.extra.get("superseded_by")
    end: str = f"replaced by {new}" if new else "replaced"
    if d.status != "superseded":
        end = d.status
    return ", and ".join([*said, f"{d.id} was {end}"])


def mark(state: core.entry.State, e: core.entry.Entry) -> str:
    """The mark of `e` in words, the quiet ones for a finished task; "" without one."""
    said: list[str] = [became(state, i) for i in gone(state, e)]
    if said and is_live(e):
        return f"check again: {'; '.join(said)}"
    if said and e.type == "task" and e.status == "done":
        # quiet: not what replaced it
        return f"its basis {'; '.join(re.sub(r' by D-[0-9]+$', '', x) for x in said)}"
    return ""


def check_startable(state: core.entry.State, e: core.entry.Entry) -> None:
    """Refuses to start `e` while it is marked (D-760); one that runs goes on."""
    if not is_live(e) or e.status == "running" or not (ids := gone(state, e)):
        return
    raise ledger.errors.LedgerError(
        f"{e.id} rests on {' and '.join(ids)}, and "
        f"{'; '.join(became(state, i) for i in ids)}: the user says first whether it "
        f"is still right: rk check-again {e.id} with {WAYS}. Other work goes on"
    )


def chain_of(ents: core.entry.State, root: str) -> list[str]:
    """The supersede chain through `root`, oldest first: [D-1, D-3, D-8]."""
    out: list[str] = [root]
    for field, at in (("supersedes", 0), ("superseded_by", -1)):
        cur: object = ents[root].extra.get(field)
        while isinstance(cur, str) and cur in ents and cur not in out:
            out = [cur, *out] if at == 0 else [*out, cur]
            cur = ents[cur].extra.get(field)
    return out
