"""--rests-on, and rk check-again: what rests on a decision that no longer counts.

A part of the ledger store: __init__.py lists all of them.

The options of rk add, set and supersede stand here (`put`), the question about a bare
link (`ask`), what the receipts say of a new mark (`say_new`, `say_marks`), and the
command that lists the marks and takes the answers. What only reads the relation stands
in core/entry_types/basis.py.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, persistence
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries

# ---- rk check-again: an answer ------------------------------------------------------


# behind an answer in the words of an earlier one that no longer counts: two computers
# join the answers, and a line that is there keeps its place
AGAIN: str = " (again)"


class CheckAgain(entries.steps.Change):
    """The answer whether a marked entry is still right."""

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses an answer without its reason, and one of a teammate."""
        super().__init__(a)
        entries.rests_on.check_who(self.who, f"whether {a.id} is still right")
        self.new: str = ""  # the id behind --changed
        self.lines: list[str] = []
        self.before: list[str] = []  # the earlier answers that these replace
        self.extra: list[str] = []  # the decisions that `e` rests on for one of them
        # --not-needed drops the entry as rk drop does
        self.drop: entries.changes.Drop | None = None
        flag, why = "--still", a.still
        if a.changed is not None:
            flag, (self.new, why) = "--changed", a.changed
        elif a.not_needed is not None:
            flag, why = "--not-needed", a.not_needed
        self.why: str = arguments.checks.one_line(why, flag)

    def events(self, state: core.entry.State) -> list[core.entry.Fields]:
        """One event with an answer for each decision it is about; those that were
        there before stand in it too."""
        e: core.entry.Entry = arguments.checks.entry_of(state, self.a.id)
        self.ids = [e.id]
        f: core.entry.Fields = {}
        what: str = "still right"
        if self.new:
            new: str = self._changed_by(state, e)
            what = f"changed by {new}"
            if state[new].type == "decision":
                entries.rests_on.put(state, [new], f, e.links, e)
            else:
                f["links"] = core.entry.union(e.links, [new])
        elif self.a.not_needed is not None:
            what = "not needed"
        about: list[str] = self._about(state, e)
        waiting: list[str] = entry_types.basis.gone(state, e)
        self.lines = [
            self._line(e, i, f"{i} {what} ({self.a.by or 'user'}): {self.why}",
                       i in waiting)
            for i in about
        ]
        self._replaces(e, about)
        f[ledger.constants.ANSWERS] = "\n".join(
            [*entry_types.basis.answers(e), *self.lines]
        )
        if self.a.not_needed is None:
            return [self.event(e, f)]
        self.drop = entries.changes.Drop(argparse.Namespace(**{
            **vars(self.a), "cmd": "drop", "ids": [e.id], "note": self.why,
            "desc": None if e.desc else self.why, "ref": [], "link": [],
        }))
        self.drop.debts = self.debts  # those of this write
        [event] = self.drop.events(state)
        own: object = event["f"]
        return [{**event, "f": {**(own if isinstance(own, dict) else {}), **f}}]

    def _line(self, e: core.entry.Entry, i: str, line: str, waits: bool) -> str:
        """The answer `line` of `e` about the decision `i` as it is stored; refuses the
        one that counts now, unless `i` waits for an answer all the same."""
        now: str = entry_types.basis.answered(e).get(i, "")
        if not waits and now.replace(AGAIN, "") == line:
            raise ledger.errors.LedgerError(
                f"{e.id} has this answer already, word for word: {now}"
            )
        while line in entry_types.basis.answers(e):
            line += AGAIN
        return line

    def _replaces(self, e: core.entry.Entry, about: list[str]) -> None:
        """Keeps for the receipt the answers of `e` about `about` until now, and the
        decisions that it rests on since one of them said "changed by"."""
        old: dict[str, str] = entry_types.basis.answered(e)
        self.before = [old[i] for i in about if i in old]
        named: list[str] = [
            core.numbers.head(x).rpartition(" changed by ")[2] for x in self.before
        ]
        now: list[str] = [core.numbers.head(x) for x in self.lines]
        self.extra = [
            i for i in entry_types.basis.rests_on(e)
            if i in named and not any(x.endswith(f" changed by {i}") for x in now)
        ]

    def _changed_by(self, state: core.entry.State, e: core.entry.Entry) -> str:
        """The decision or task that --changed names; refuses a decision that no longer
        counts itself."""
        new: str = entry_types.naming.resolve(state, self.new)
        if state[new].type not in entry_types.basis.CARRIERS or new == e.id:
            raise ledger.errors.LedgerError(
                f"--changed {self.new}: name the new decision or task that has what "
                f"changes in {e.id}"
            )
        if not entry_types.basis.counts(state, new):
            raise ledger.errors.LedgerError(
                f"--changed {self.new}: {entry_types.basis.became(state, new)}; name "
                "one that "
                "counts"
            )
        return new

    def _about(self, state: core.entry.State, e: core.entry.Entry) -> list[str]:
        """The decisions the answer is about: that of --about, else all that wait for
        one, else the one that was answered, which gets a new answer."""
        fallen: list[str] = [
            i
            for i in entry_types.basis.rests_on(e)
            if not entry_types.basis.counts(state, i)
        ]
        if not fallen:
            raise ledger.errors.LedgerError(
                f"{e.id} has nothing to check again: what it rests on still counts "
                "(rk check-again lists all marks)"
            )
        if not entry_types.basis.is_live(e) and e.status != "done":
            raise ledger.errors.LedgerError(
                f"{e.id} is {e.status}: " + (
                    f'rk reopen {e.id} --note "<why>" first, then answer'
                    if e.type == "task" else "there is nothing to check again"
                )
            )
        if self.a.about is not None:
            about: str = entry_types.naming.resolve(state, self.a.about)
            if about not in fallen:
                raise ledger.errors.LedgerError(
                    f"--about {self.a.about}: {e.id} is to check again for "
                    f"{', '.join(fallen)}"
                )
            return [about]
        waiting: list[str] = entry_types.basis.gone(state, e)
        if not waiting and len(fallen) > 1:
            raise ledger.errors.LedgerError(
                f"{e.id} is answered for {', '.join(fallen)}: --about D-n says which "
                "answer the new one replaces"
            )
        return waiting or fallen

    def receipt(self, state: core.entry.State) -> None:
        """The answers as they are stored, whose word they are, and what they
        replace."""
        eid: str = self.ids[0]
        users: list[str] = [
            x for x in self.before
            if self.a.by == "lead" and x.startswith(f"{core.numbers.head(x)} (user): ")
        ]
        for line in users:  # first, for the lead may undo what the user wanted
            print(f"this replaces an answer of the user, tell them: {line}")
        if self.drop is not None:
            self.drop.receipt(state)
        for line in self.lines:
            print(f"answered {eid}: {line}")
        if self.a.by is None:
            again: str = f" (wrong? answer again: rk check-again {eid})"
            print(  # a dropped entry takes no other answer
                "  stored as the user's word; --by lead is for an answer that the user "
                f"handed over to you{again if self.drop is None else ''}"
            )
        for line in (x for x in self.before if x not in users):
            print(f"  replaces the earlier answer, which stays in rk show: {line}")
        if self.extra:
            print(
                f"  it still rests on {', '.join(self.extra)} from the earlier answer "
                f"(wrong? rk set {eid} --rests-on-drop {self.extra[0]})"
            )


# ---- rk check-again: the lists, and the command -------------------------------------
def options(p: argparse.ArgumentParser) -> None:
    """The options of rk check-again."""
    p.description = "A second answer replaces the first; rk show keeps both."
    p.add_argument("id", nargs="?", default=None, metavar="ID")
    one = p.add_mutually_exclusive_group()
    one.add_argument(
        "--still", default=None, metavar="WHY", help="the entry is still right: why"
    )
    one.add_argument(
        "--changed", nargs=2, default=None, metavar=("ID", "WHY"),
        help="something changes: the new decision or task that says what, and why",
    )
    one.add_argument(
        "--not-needed", default=None, metavar="WHY",
        help="the entry is not needed any more: it is dropped, as by rk drop",
    )
    one.add_argument(
        "--finished", action="store_true",
        help="list the finished tasks that rest on a decision which no longer counts",
    )
    p.add_argument(
        "--about", default=None, metavar="D-n",
        help="the answer is about this decision only (default: all that the entry "
        "rests on and that no longer count)",
    )
    p.add_argument(
        "--by", choices=("user", "lead"), default=None,
        help="whose answer it is (default: user): the lead's only when the user handed "
        "it over",
    )


def _list(repo: Path, finished: bool) -> None:
    """Prints the marks, or the finished tasks that have none for being finished."""
    state: core.entry.State = persistence.reading.load(repo)
    found: dict[str, list[str]] = (
        entry_types.basis.finished(state)
        if finished
        else entry_types.basis.check_again(state)
    )
    if not found:
        print("no finished task rests on a decision that no longer counts" if finished
              else "nothing to check again")
        return
    print(
        f"finished {len(found)}, their basis no longer counts:" if finished
        else f"check again {len(found)}:"
    )
    for eid, ids in found.items():
        became: str = "; ".join(entry_types.basis.became(state, i) for i in ids)
        print(f"{eid} {state[eid].status}: {state[eid].title}\n  {became}")
    if not finished:
        print(f"the user's answer: rk check-again ID with {entry_types.basis.WAYS}")


def run(a: argparse.Namespace) -> int:
    """rk check-again: takes an answer, or lists what waits for one."""
    answered: bool = (a.still, a.changed, a.not_needed) != (None,) * 3
    if answered and a.id is None:
        raise ledger.errors.LedgerError(
            f"an answer needs the ID: check-again ID with {entry_types.basis.WAYS}"
        )
    if a.id is not None and not answered:
        what: str = "--finished lists all: leave the ID out" if a.finished else (
            f"check-again {a.id} needs an answer: {entry_types.basis.WAYS}"
        )
        raise ledger.errors.LedgerError(what)
    if answered:
        return entries.commands.run(a)
    _list(arguments.checks.repo_of(a), a.finished)
    return 0
