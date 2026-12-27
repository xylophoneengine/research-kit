"""The steps of every command that changes entries: `Change`.

The commands stand in changes.py, rk set in setting.py.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, git, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries


def claim_event(
    who: str, state: core.entry.State, stage: str, said: list[str]
) -> list[core.change.Event]:
    """The claim line of open stage `stage` for the calling session (R3), its
    receipt line in `said`; without a session id [] and a `note: ` line (`say`
    prints it on stderr)."""
    sess: str = project.session.session_id()
    if not sess:
        said.append(
            f"note: {stage} not claimed: {project.session.no_sid()}; a "
            f"session takes it with rk stage-claim {stage} (parallel plain shells: "
            "export RK_SESSION_ID=<a name of your own> in each first)"
        )
        return []
    old: str = state[stage].claim if stage in state else ""  # add stage --open
    line: str = f"claimed {stage} for session {core.entry.sid_token(sess)}"
    if old and old != sess:
        line += f" (taken over from {core.entry.sid_token(old)})"
    held: core.entry.Entry | None = entry_types.stage.claimed_stage(state, sess)
    if held is not None and held.id != stage:
        line += f"; {held.id} is no longer claimed by this session"
    said.append(line)
    return [project.session.make_event(who, "claim", stage, {"session": sess})]


def in_stage(e: core.entry.Entry) -> str:
    """End of a receipt: the stage an entry went into; none for a stage itself."""
    return "" if e.type == "stage" else f" ({entry_types.stage.stage_word(e)})"


# ---- the steps of every command -----------------------------------------------------
class Change:
    """One call of a command that changes entries."""

    one_entry: tuple[str, ...] = ()  # options that set the own value of one entry

    def __init__(self, a: argparse.Namespace) -> None:
        """Checks the options, as far as that needs no look at the ledger."""
        self.a: argparse.Namespace = a  # as typed, never changed
        # what the entries get: the value a check gave back in place of the typed one,
        # and none for an option that was refused
        self.values: argparse.Namespace = argparse.Namespace(**vars(a))
        self.repo: Path = arguments.checks.repo_of(a)
        self.who: str = entry_types.naming.valid_name(a.who, "--who")
        self.bad: list[str] = []  # what the options alone lack
        self.ids: list[str] = []  # the entries it changes
        self.said: list[str] = []  # lines for the receipt, found on the way
        # those that its tasks repair; the receipt names them behind each task
        self.debts: entries.repairs.Debts = entries.repairs.Debts(self.who)

    def events(self, state: core.entry.State) -> list[core.entry.Fields]:
        """The events of all entries, in the order they were named. One refusal refuses
        the call, with every other one listed beside it."""
        self.ids, unknown = arguments.checks.real_ids(state, self.a.ids)
        bad: list[str] = [*self.bad, *unknown]
        if len(self.ids) + len(unknown) > 1:
            bad += self.check_several(state)
        changed: list[list[core.entry.Fields]] = arguments.checks.all_or_none(
            self.ids, lambda i: self.change(state, state[i]), bad
        )
        return [event for events in changed for event in events]

    def given(self, option: str) -> bool:
        """Whether the command has this option and it was used."""
        return getattr(self.a, option, None) not in (None, [])

    def own_values(self) -> list[str]:
        """The options used that go with one entry only, as they are typed."""
        return [f"--{o.replace('_', '-')}" for o in self.one_entry if self.given(o)]

    def check_several(self, state: core.entry.State) -> list[str]:
        """The refusals of a call with several ids that are about no single entry. The
        entries are then checked without the options that were refused."""
        bad: list[str] = arguments.checks.one_id(self.own_values())
        if bad:
            for o in self.one_entry:
                several: bool = isinstance(getattr(self.a, o), list)
                setattr(self.values, o, [] if several else None)
        if self.given("link"):  # a bad --link: one line, not one per id
            bad += arguments.checks.refusal(
                lambda: arguments.checks.real_links(state, self.a.link)
            )
        return bad

    def change(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> list[core.entry.Fields]:
        """The events that change `e`; refuses an entry the command is not for."""
        raise NotImplementedError

    def event(self, e: core.entry.Entry, f: core.entry.Fields) -> core.entry.Fields:
        """The event that sets `f` on `e`."""
        return project.session.make_event(self.who, "set", e.id, f)

    def typed_event(
        self, state: core.entry.State, e: core.entry.Entry, f: core.entry.Fields
    ) -> core.entry.Fields:
        """As `event`, with all items that the options --link, --ref, --fixes,
        --rests-on and --commit name (`core.entry.TYPED`)."""
        given: dict[str, list[str]] = {
            o: getattr(self.values, o, None) or []
            for o in ("link", "ref", "fixes", "rests_on", "commit")
        }
        commits: list[str] = [
            git.reading.stored_hash(self.repo, h) for h in given["commit"]
        ]
        files: object = f.get("files", e.files)  # not in `f`: as the entry has them
        marks: list[object] = core.change.items(
            f.get("changes", e.extra.get("changes"))
        )
        typed: core.entry.Fields = {
            "links": arguments.checks.real_links(state, given["link"]),
            "refs": given["ref"],
            "commits": commits,
            "files": [
                x for x in (files if isinstance(files, list) else [])
                if x["commit"] in commits
            ],
            "changes": [x for x in marks if str(x).partition(":")[0] in commits],
            "fixes": arguments.checks.real_links(state, given["fixes"]),
            "rests_on": arguments.checks.real_links(state, given["rests_on"]),
        }
        return {
            **self.event(e, f), core.entry.TYPED: {k: v for k, v in typed.items() if v}
        }

    def receipt(self, state: core.entry.State) -> None:
        """Prints what was done; `state` is the ledger after the write."""
        raise NotImplementedError


def check_desc(desc: str | None) -> None:
    """Refuses a --desc that was given without text."""
    if desc is not None and not desc.strip():
        raise ledger.errors.LedgerError(
            "--desc needs text: full sentences for a human reader"
        )
