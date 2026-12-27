"""rk set: any field of an entry gets another value, and the commits an entry gives
up again.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, git, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries
from research_kit.scripts.ledger.persistence import sqlite

# ---- rk set -------------------------------------------------------------------------


class Set(entries.steps.Change):
    """Any field of an entry gets another value."""

    one_entry = (
        "label", "title", "note_replace", "status", "before", "after", "desc", "then",
        "then_task", "because", "rejected", "type", "correction", "ref_drop", "commit",
        "commit_drop", "fixes_drop", "rests_on_drop", "carries_on", "link_drop",
    )
    shared: tuple[str, ...] = (  # DB-92 Q2
        "note", "ref", "link", "owner", "stage", "pin", "milestone", "fixes",
        "rests_on",
    )

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses a call that sets nothing and a value that no entry can have."""
        super().__init__(a)
        self.full: str = ""  # D-549: the uncut title, a line at the end of the note
        self.keys: dict[str, list[str]] = {}  # entry: the fields that were set
        new: argparse.Namespace = self.values
        if a.title is not None:
            new.title, self.full = arguments.checks.cut_title(a.title)
        if a.owner is not None:
            new.owner = entry_types.naming.valid_name(a.owner, "--owner")
        if a.label is not None:
            new.label = arguments.checks.valid_label(a.label, "--label")
        new.milestone = arguments.checks.milestone(a.milestone)
        if not any(self.given(o) for o in (*self.one_entry, *self.shared)):
            raise ledger.errors.LedgerError(
                "nothing to set (give --title, --owner, --label, --stage, --status, "
                "--note, --note-replace, --desc, --link, --link-drop, --commit, "
                "--commit-drop, --ref, --ref-drop, --before, --after, --pin, --no-pin, "
                "--milestone, --type; on a decision or a task --rests-on or "
                "--rests-on-drop; on a decision --then, --then-task, --because, "
                "--rejected or --carries-on; on a task --fixes or --fixes-drop; on a "
                "stage --correction)"
            )
        if a.carries_on:  # '' takes it back, as --note-replace '' clears the note
            new.carries_on = arguments.checks.one_line(a.carries_on, "--carries-on")
        if a.correction is not None:
            new.correction = arguments.checks.one_line(a.correction, "--correction")
        self._check_type()
        self._check_texts()

    def _check_type(self) -> None:
        """Refuses --type in a project whose events are not those of rk."""
        own: str = project.config.own_event(self.repo) if self.given("type") else ""
        if own:
            raise ledger.errors.LedgerError(
                f"--type: {own}, a type of this project; rk's own events, which "
                "--type is for, do not exist here"
            )

    def _check_texts(self) -> None:
        """Refuses an empty text, a status without its reason and a ref to no file."""
        a: argparse.Namespace = self.a
        new: argparse.Namespace = self.values
        entries.steps.check_desc(a.desc)
        if a.desc is not None:
            new.desc = arguments.checks.no_placeholder(a.desc).strip()
        if a.status in ("shelved", "dropped") and a.note is None:  # Q4
            raise ledger.errors.LedgerError(
                f"--status {a.status} needs --note: why (it is stored as the reason)"
            )
        new.ref = arguments.refs.check_refs(self.repo, a.ref)
        new.ref_drop = arguments.refs.rel_refs(
            self.repo, a.ref_drop, "--ref-drop", strict=False
        )
        if a.note is not None and not a.note.strip():
            raise ledger.errors.LedgerError(
                "--note adds a line to the note and needs text; "
                "--note-replace '' clears the note"
            )

    def own_values(self) -> list[str]:
        """Making an event a decision needs its own reasons; many decisions can become
        events in one call."""
        named: dict[str, str] = {
            "--type": "--type decision" if self.a.type == "decision" else ""
        }
        return [x for o in super().own_values() if (x := named.get(o, o))]

    def check_several(self, state: core.entry.State) -> list[str]:
        """Also a bad --fixes, --rests-on and --stage: one line, not one per id."""
        bad: list[str] = super().check_several(state)
        bad += arguments.checks.refusal(
            lambda: entries.repairs.named(state, self.a.fixes, "--fixes")
        )
        bad += arguments.checks.refusal(
            lambda: entries.rests_on.named(state, self.a.rests_on)
        )
        if self.a.stage is not None:
            bad += arguments.checks.refusal(
                lambda: entry_types.naming.resolve(state, self.a.stage, stage=True)
            )
        return bad

    def change(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> list[core.entry.Fields]:
        """One event with all fields, and the tasks of --then-task; none when nothing
        changes."""
        f: core.entry.Fields = {}
        for step in (
            self._type, self._status, self._place, self._names, self._stage,
            self._note, self._marks, self._correction, self._carries, self._links,
        ):
            f.update(step(state, e))
        tasks: list[core.entry.Fields] = self._decision(state, e, f)
        f.update(self._repairs(state, e, f))
        self._basis(state, e, f)
        f.update(self._work(state, e))
        f.update(self._refs(e))
        others: list[core.entry.Fields] = self._unlink(state, e, f)
        # the reason goes with the status of this line, also in the words of an old one
        now: core.entry.Fields = {**e.extra, **vars(e)}
        whole: object = f.get("note")
        f = {k: v for k, v in f.items() if k == "reason" or v != now.get(k)}
        if not f:
            self.keys[e.id] = []
            return others
        if replaced := self.values.note_replace is not None:
            f["note"] = whole
        _check_correction(state, e, f)
        self.keys[e.id] = ["label" if k == "legacy_id" else k for k in f]
        event: core.entry.Fields = self.typed_event(state, e, f)
        if replaced:
            named: core.entry.Fields = core.change.fields(event[core.entry.TYPED])
            event[core.entry.TYPED] = {**named, "note": whole}
        return [event, *tasks, *others]

    # each step gives the fields its options set, {} when none was given

    def _type(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--type; refuses an entry that must keep its type (`_check_retype`)."""
        to: str | None = self.values.type
        if to is None:
            return {}
        _check_retype(state, e, to, self.ids)
        return {"type": to} if to != e.type else {}

    def _status(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--status, with --note as its reason."""
        if self.values.status is None:
            return {}
        f: core.entry.Fields = _stage_status(state, e, self.values.status)
        if self.values.note is not None:
            f["reason"] = self.values.note
        return f

    def _place(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--before and --after: another place in the queue, for a planned stage."""
        before: str | None = self.values.before
        after: str | None = self.values.after
        flag: str = "--before" if before is not None else "--after"
        ref: str | None = before if before is not None else after
        if ref is None:
            return {}
        if e.type != "stage" or e.status != "planned":
            what: str = (
                e.status
                if e.type == "stage"
                else entry_types.naming.with_article(e.type)
            )
            raise ledger.errors.LedgerError(
                f"{e.id} is {what}: --before/--after move a planned stage"
            )
        target: str = entry_types.naming.resolve(state, ref, stage=True)
        if target == e.id:
            raise ledger.errors.LedgerError(
                f"{flag} {ref}: a stage cannot move relative to itself"
            )
        # leaves out all but the queue and the target, which `queue_slot` asks about
        others: core.entry.State = {
            x.id: x for x in (*entry_types.stage.plan_queue(state), state[target])
            if x.id != e.id
        }
        return {"queue": entry_types.stage.queue_slot(others, before, after)}

    def _names(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--title, --owner and --label; a stage keeps the title that names its folder,
        an imported entry the label of its row."""
        new: argparse.Namespace = self.values
        f: core.entry.Fields = {}
        if new.title is not None:
            if e.type == "stage" and not core.entry.is_imported(e):
                raise ledger.errors.LedgerError(
                    f"{e.id} is a stage: its title is its folder name "
                    f"({entry_types.stage.stage_dir(e)}) and gives its code; rename it "
                    f"with rk stage-rename {e.id} <kind>-<topic>"
                )
            f["title"] = new.title
        if new.owner is not None:
            f["owner"] = new.owner
        if new.label is not None:
            old: object = e.extra.get("legacy_id")
            if core.entry.is_imported(e) and old not in (None, new.label):
                raise ledger.errors.LedgerError(
                    f"{e.id} is imported with legacy id '{old}', its label and the "
                    "key that stops a second import of its row; it keeps it"
                )
            arguments.checks.check_label(state, new.label, e.id)
            f["legacy_id"] = new.label
        return f

    def _stage(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--stage; {} for the stage it is in already."""
        if self.values.stage is None:
            return {}
        sid: str = entry_types.naming.resolve(state, self.values.stage, stage=True)
        if sid == e.id:
            raise ledger.errors.LedgerError(
                f"{e.id} cannot be in itself: --stage names {sid}"
            )
        if sid == e.stage:
            return {}
        entry_types.stage.check_open(state, sid, e.type, e.status, "pick an open stage")
        return {"stage": sid}

    def _note(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--note and --note-replace, and behind them the full text of a title that was
        cut (D-549), once. A title takes nothing out of the note: another computer may
        have added to it."""
        new: argparse.Namespace = self.values
        f: core.entry.Fields = {}
        if new.note is not None:
            f["note"] = arguments.checks.note_plus(e.note, new.note)
        elif new.note_replace is not None:
            f["note"] = new.note_replace
        body: str = str(f.get("note", e.note))
        line: str = f"{ledger.constants.TITLE_LINE}{self.full}"
        if self.full and not {self.full, line} & set(body.split("\n")):
            f["note"] = arguments.checks.note_plus(body, line)
        return f

    def _marks(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--desc, --milestone and --pin; refuses to pin a decision not in force."""
        new: argparse.Namespace = self.values
        f: core.entry.Fields = {}
        if new.desc is not None:
            f["desc"] = new.desc
        if new.pin and (why := entries.decisions.out_of_force(state, e)):
            raise ledger.errors.LedgerError(why)
        if new.pin is not None and e.extra.get("pin", False) is not new.pin:
            f["pin"] = new.pin
        if new.milestone is not None:
            f["milestone"] = new.milestone
        return f

    def _correction(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--correction: a line beside why and result, which never change; only for a
        stage."""
        if self.values.correction is None:
            return {}
        if e.type != "stage":
            raise ledger.errors.LedgerError(
                f"{e.id} is {entry_types.naming.with_article(e.type)}: --correction "
                "stands "
                "beside the why and the result of a stage"
            )
        old: str = str(e.extra.get("corrections", ""))
        return {"corrections": arguments.checks.note_plus(old, self.values.correction)}

    def _carries(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--carries-on: a reason that rk supersede was not given, '' for one that is
        wrong. It takes marks away, so it is no teammate's to add."""
        why: str | None = self.values.carries_on
        if why is None:
            return {}
        if e.type != "decision" or not e.extra.get("supersedes"):
            raise ledger.errors.LedgerError(
                f"{e.id} replaced no decision: --carries-on goes on the new one of rk "
                "supersede"
            )
        if why == e.extra.get("carries_on", ""):
            return {}
        if why:
            entries.rests_on.check_who(
                self.who, f"whether {e.id} only carries the old decision on"
            )
            if (new := _newest(state, e.id)) != e.id:
                raise ledger.errors.LedgerError(
                    f"{e.id} is replaced itself, so nobody would be asked what it "
                    f"brings along; the newest one is {new}: say there what it rests "
                    f"on (rk set {new} --rests-on D-n)"
                )
        return {"carries_on": why}

    def _basis(
        self, state: core.entry.State, e: core.entry.Entry, f: core.entry.Fields
    ) -> None:
        """--rests-on and --rests-on-drop, put into `f`; a teammate takes no mark away
        with them. A new --carries-on brings the open marks of the old decision along,
        as at rk supersede, but for what somebody took out of the basis."""
        more: list[str] = [*self.values.rests_on]
        if f.get("carries_on"):
            old: core.entry.Entry | None = state.get(str(e.extra.get("supersedes")))
            out: list[str] = core.entry.ids_of(e.extra.get(ledger.constants.DROPPED))
            if old is not None:
                more += [i for i in entry_types.basis.gone(state, old) if i not in out]
        entries.rests_on.put(state, more, f, e.links, e, self.values.rests_on_drop)
        kept: list[str] = core.entry.ids_of(f.get("rests_on"))
        if "rests_on" in f and not set(entry_types.basis.gone(state, e)).issubset(kept):
            entries.rests_on.check_who(self.who, f"whether {e.id} is still right")

    def _links(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--link: added to those it has."""
        links: list[str] = arguments.checks.real_links(state, self.values.link)
        return {"links": core.entry.union(e.links, links)} if links else {}

    def _unlink(
        self, state: core.entry.State, e: core.entry.Entry, f: core.entry.Fields
    ) -> list[core.entry.Fields]:
        """--link-drop: takes the links out of `f`, and gives the events that take them
        out of the entries at the other end. Refuses one that a field still needs."""
        drop: list[str] = arguments.checks.real_links(
            state, self.values.link_drop, "--link-drop"
        )
        if not drop:
            return []
        now: core.entry.Entry = replace(e, extra=dict(e.extra))
        core.entry.apply_fields(now, f, 0)
        self.keys[e.id] = []  # first in the receipt
        others: list[core.entry.Fields] = []
        for i in drop:
            _check_unlink(now, state[i])
            if e.id in state[i].links and i != e.id:
                kept: list[str] = [x for x in state[i].links if x != e.id]
                others.append(self.event(state[i], {"links": kept}))
                self.keys[i] = ["links"]
        f["links"] = [x for x in now.links if x not in drop]
        return others

    def _decision(
        self, state: core.entry.State, e: core.entry.Entry, f: core.entry.Fields
    ) -> list[core.entry.Fields]:
        """The options of a decision, which replace what is stored: puts them into `f`,
        gives back the events of the tasks it makes. An event that becomes a decision
        needs all that a new one needs."""
        new: argparse.Namespace = self.values
        made: bool = f.get("type") == "decision"  # an event so far
        tasks: list[core.entry.Fields] = []
        typ: str = str(f.get("type", e.type))
        if entries.decisions.check_decision(new, typ, e.id) or made:
            need: str = "set --type decision" if made else ""
            f.update(entries.decisions.why_fields(new, need))
            tasks = entries.decisions.then_fields(state, self.who, new, e.id, f)
        if made and not (e.desc or f.get("desc")):
            raise ledger.errors.LedgerError(ledger.constants.NO_DESC)
        if made and new.owner is None:  # an event has the default owner, or its logger
            raise ledger.errors.LedgerError(
                "set --type decision needs --owner: whose decision it is, the user's "
                f"or an agent's ({e.id} is an event of {e.owner} so far)"
            )
        return tasks

    def _repairs(
        self, state: core.entry.State, e: core.entry.Entry, f: core.entry.Fields
    ) -> core.entry.Fields:
        """--fixes and --fixes-drop, with the links that --link gives in `f`."""
        links: object = f.get("links", e.links)
        return entries.repairs.set_fields(
            state, e, self.values.fixes, self.values.fixes_drop,
            links if isinstance(links, list) else [],
        )

    def _work(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """--commit-drop and --commit: the commits of the entry and their files, on any
        status; a stage has none."""
        f: core.entry.Fields = {}
        commits: list[str] = self.values.commit
        drop: list[str] = self.values.commit_drop
        if drop:  # before --commit, so that old goes and new comes
            f = _drop_fields(self.repo, e, drop)
            e = replace(e, extra=dict(e.extra))
            core.entry.apply_fields(e, f, 0)
        if commits:
            if e.type == "stage":
                raise ledger.errors.LedgerError(
                    f"{e.id} is a stage: a stage records no files"
                )
            f.update(git.reading.trace_fields(self.repo, state, e, commits))
        return f

    def _refs(self, e: core.entry.Entry) -> core.entry.Fields:
        """--ref and --ref-drop; refuses to drop a ref the entry does not have."""
        more: list[str] = self.values.ref
        drop: list[str] = self.values.ref_drop
        if not more and not drop:
            return {}
        # compared normalised: an old ref may be stored as typed (L1)
        mine: dict[str, str] = {r: core.refs.norm_ref(r) for r in e.refs}
        unknown: list[str] = [r for r in drop if r not in mine.values()]
        if unknown:
            raise ledger.errors.LedgerError(
                f"--ref-drop {', '.join(unknown)}: not a ref of {e.id} "
                f"(refs: {', '.join(e.refs) or 'none'})"
            )
        kept: list[str] = [r for r in e.refs if mine[r] not in drop]
        return {"refs": core.entry.union(kept, more)}

    def receipt(self, state: core.entry.State) -> None:
        """One line per entry with the fields that were set."""
        for e in (state[i] for i in self.keys):
            keys: list[str] = self.keys[e.id]
            tail: str = entries.steps.in_stage(e)
            if "type" in keys:  # named, so that the user can object at once
                by: str = f" of {e.owner}" if e.type == "decision" else ""
                tail = f" ({e.type}{by}, {entry_types.stage.stage_word(e)})"
            print(
                f"updated {e.id}: {', '.join(keys)}{tail}" if keys
                else f"unchanged {e.id}{tail}"
            )
            if keys and entry_types.corrections.listed(e):
                print(
                    f"{e.id} is on the list of the user's corrections: another text "
                    "only with their yes"
                )
            if (
                e.type == "decision" and e.note
                and "note" in keys and "title" not in keys
                and not entries.decisions.out_of_force(state, e)
            ):
                print(
                    f"rk find shows only the title of {e.id}: if the note corrects it, "
                    f"rk set {e.id} --title TEXT, or rk supersede {e.id}"
                )
            self.debts.say(e.id)
            if e.id in self.ids:  # not the other end of a link
                entries.decisions.say_then(state, e, self.a)
            if "rests_on" in keys:
                entries.rests_on.say_new(state, e)
            if self.full and "title" in keys:
                print(ledger.constants.TITLE_CUT)
        if self.a.status == "dropped":  # only with one id
            folder: str = entry_types.stage.stage_dir(state[self.ids[0]])
            if "/P-" in folder and (self.repo / folder).is_dir():
                print(f"folder {folder} is left: move it to pm/waste")


def _check_correction(
    state: core.entry.State, e: core.entry.Entry, f: core.entry.Fields
) -> None:
    """Refuses fields that take `e` off the list of the user's corrections, or leave
    there what `rk pin --correction` refuses, for the entry or for the whole list. An
    entry that was unfit before (an older rk wrote it) still takes the fields that have
    nothing to do with that."""
    if not entry_types.corrections.listed(e):
        return
    after: core.entry.Entry = replace(e, extra=dict(e.extra))
    core.entry.apply_fields(after, f, 0)
    why: str = entry_types.corrections.unfit(after)
    if f.get("pin") is False:
        why = f"rk set does not unpin {e.id}"
    if why and why != entry_types.corrections.unfit(e):
        raise ledger.errors.LedgerError(
            f"{why}; it is on the list of the user's corrections, and only with their "
            f'yes does it leave: rk unpin {e.id} --note "<why>"'
        )
    full: str = entry_types.corrections.no_room(state, [after])
    if full:
        raise ledger.errors.LedgerError(full)


def _stage_status(
    state: core.entry.State, e: core.entry.Entry, status: str
) -> core.entry.Fields:
    """The fields of `set S-n --status`: planned -> shelved, shelved -> planned
    (at the queue end, the old reason cleared), planned or shelved -> dropped (no
    open entry left in the stage). Anything else is refused with the command that
    does it; the caller adds the note as `reason`."""
    if e.type != "stage":
        raise ledger.errors.LedgerError(
            f"--status {status}: set gives a status to a stage only; for {e.id} "
            "use start, staged, land, close, drop, shelve or reopen"
        )
    if status == "open":
        raise ledger.errors.LedgerError(
            f"--status open: only stage-open opens: rk stage-open {e.id}"
        )
    if status == "done":
        raise ledger.errors.LedgerError(
            f"--status done: a stage closes with its sign-off: use stage-close {e.id}"
        )
    if (e.status, status) not in (
        ("planned", "shelved"), ("shelved", "planned"),
        ("planned", "dropped"), ("shelved", "dropped"),
    ):
        raise ledger.errors.LedgerError(
            f"cannot set {e.id} from {e.status} to {status}: set --status takes "
            "planned -> shelved, shelved -> planned, planned or shelved -> dropped"
        )
    if status == "dropped":
        _check_stage_empty(state, e)
    if status != "planned":
        return {"status": status}
    if core.entry.is_imported(e):  # Q5: a legacy path, no P- folder
        raise ledger.errors.LedgerError(
            f"{e.id} is imported: it has no P- folder and is not planned again; "
            "drop it or plan a new stage"
        )
    return {"status": status, "queue": entry_types.stage.queue_end(state), "reason": ""}


def _check_stage_empty(state: core.entry.State, e: core.entry.Entry) -> None:
    """Refuses to drop stage `e` while an entry in it is open."""
    # leaves out finished entries: an open one is shown
    shown: core.entry.State = sqlite.book.some(state, sqlite.book.SHOWN)
    busy: list[core.entry.Entry] = sorted(
        (x for x in shown.values() if x.stage == e.id and core.entry.is_open(x)),
        key=lambda x: x.lines[0],
    )
    if busy:
        raise ledger.errors.LedgerError(
            f"cannot drop {e.id}: entries of it are not closed: "
            + ", ".join(x.id for x in busy)
            + "; close, drop or re-stage each (set ID --stage S-x) first"
        )


def _newest(state: core.entry.State, eid: str) -> str:
    """The decision that stands for `eid` now, however often it was replaced; lines of
    two computers can close the way to a ring."""
    seen: list[str] = [eid]
    while (new := str(state[seen[-1]].extra.get("superseded_by", ""))) in state:
        if new in seen:
            break
        seen.append(new)
    return seen[-1]


def _check_retype(
    state: core.entry.State, e: core.entry.Entry, to: str, ids: list[str]
) -> None:
    """Refuse `set --type` on an entry that is neither a decision nor an event, on a
    decision that rk itself or a reader looks for (`_roles`), on one that still has work
    to do, on the basis of other entries, but for `ids`, which the same call changes,
    and on one that waits for an answer. First what never goes away, and the work before
    the basis: nobody settles the one or cuts the other for nothing."""
    if e.type not in ("decision", "event"):
        raise ledger.errors.LedgerError(
            f"{e.id} is {entry_types.naming.with_article(e.type)}: --type makes a "
            "decision an "
            "event or an event a decision"
        )
    if e.type == to or to == "decision":
        return
    why: list[str] = _roles(state, e)
    if why:
        raise ledger.errors.LedgerError(f"{e.id} stays a decision: {'; '.join(why)}")
    # an event has no state: forgotten there
    if entry_types.status.decision_state(state, e) == "to do":
        now: dict[str, str] = {
            i: entry_types.status.shown_status(state, state[i])
            if i in state
            else "open"
            for i in entry_types.status.then_ids(e)
        }
        left: list[str] = [
            f"{i} {s}"
            for i, s in now.items()
            if s in (*ledger.constants.OPEN_STATUSES, "planned")
        ]
        raise ledger.errors.LedgerError(
            f"{e.id} has work to do: {', '.join(left) or e.extra['then']}; settle it "
            f"first (rk set {e.id} --then ...) or keep it a decision"
        )
    # leaves out what does not name the decision
    near: core.entry.State = sqlite.book.some(
        state, "id IN (SELECT src FROM links WHERE kind = 'rests_on' AND dst = "
        f"{sqlite.book.text(e.id)})")
    resting: str = ", ".join(
        x.id
        for x in near.values()
        if x.id not in ids
        and e.id in entry_types.basis.rests_on(x)
        and x.status not in ledger.constants.GIVEN_UP
    )
    if resting:
        raise ledger.errors.LedgerError(
            f"{e.id} stays a decision: it is the basis of {resting} (one that is "
            f"wrong: rk set ID --rests-on-drop {e.id})"
        )
    if mark := entry_types.basis.mark(
        state, e
    ):  # an event has none: the question would end
        raise ledger.errors.LedgerError(
            f"{e.id} waits for the user's answer first ({mark}): rk check-again "
            f"{e.id} with {entry_types.basis.WAYS}"
        )


def _roles(state: core.entry.State, e: core.entry.Entry) -> list[str]:
    """What rk or a reader looks for decision `e` as: a spec, a release, the sign-off
    or the origin of a stage, one end of a replacement."""
    label: str = str(e.extra.get("legacy_id", ""))
    stages: list[core.entry.Entry] = entry_types.stage.stages(state)
    signed: list[str] = [x.id for x in stages if entry_types.stage.signed_off(x, e)]
    opened: list[str] = [
        x.id for x in stages if e.id in str(x.extra.get("why_from", "")).split(", ")
    ]
    milestone, old, new = map(
        e.extra.get, ("milestone", "supersedes", "superseded_by")
    )
    roles: tuple[tuple[str, object], ...] = (
        (f"it has the label {label}", label.endswith("/SPEC")),
        (f"it marks milestone {milestone}", milestone),
        (f"it signed off {', '.join(signed)}", signed),
        (f"{', '.join(opened)} was opened from it", opened),
        (f"it supersedes {old}", old),
        (f"it was superseded by {new}", new),
    )
    return [text for text, holds in roles if holds]


def _basis_options(p: argparse.ArgumentParser) -> None:
    """Those of rk set for what rests on a decision."""
    arguments.options.rests_on(p)
    p.add_argument(
        "--rests-on-drop", action="append", default=[], metavar="D-n",
        help="on a decision or a task: it does not rest on this decision after all; "
        "the link stays",
    )
    p.add_argument(
        "--carries-on", default=None, metavar="WHY",
        help="on a decision that replaced another one: it only carries that one on "
        "(why); '' takes a wrong one back",
    )


def set_options(p: argparse.ArgumentParser) -> None:
    """The options of rk set."""
    p.add_argument("--title", default=None)
    p.add_argument("--owner", default=None)
    p.add_argument("--label", default=None, help="unique; e.g. 03b/W4")
    p.add_argument("--stage", default=None)
    p.add_argument("--status", choices=ledger.constants.STATUSES, default=None)
    notes = p.add_mutually_exclusive_group()
    notes.add_argument("--note", default=None, help="added as a new line of the note")
    notes.add_argument(
        "--note-replace", default=None, help="replaces the whole note ('' clears it)"
    )
    p.add_argument("--desc", default=None, help=arguments.options.DESC_REPLACES)
    arguments.options.link(p)
    p.add_argument(
        "--link-drop", action="append", default=[], metavar="ID[,ID...]",
        help="takes a wrong link to these entries back, at both ends (repeatable); the "
        "history keeps it",
    )
    p.add_argument(  # T-422: records the files of work that landed without them
        "--commit", action="append", default=[],
        help="a commit that holds the entry's work (repeatable): its files are "
        "stored, on any status (a done task closed without them too)",
    )
    p.add_argument(
        "--commit-drop", action="append", default=[], metavar="HASH",
        help="takes this commit and its files out of the entry (repeatable), e.g. the "
        "old one after a rebase, also when git no longer has it; the history keeps it",
    )
    p.add_argument("--ref", action="append", default=[])
    p.add_argument(
        "--ref-drop", action="append", default=[], metavar="PATH",
        help="removes this ref (exactly as shown by show); the history keeps it",
    )
    _basis_options(p)
    arguments.options.fixes(p)
    p.add_argument(
        "--fixes-drop", action="append", default=[], metavar="DB-n",
        help="on a task: it does not repair this debt after all; the link stays",
    )
    arguments.options.place(p)
    pins = p.add_mutually_exclusive_group()
    pins.add_argument(
        "--pin", dest="pin", action="store_const", const=True, default=None,
        help=arguments.options.PIN,
    )
    pins.add_argument(
        "--no-pin", dest="pin", action="store_const", const=False, help="unpin it"
    )
    p.add_argument(
        "--milestone", default=None, metavar="NAME", help=arguments.options.MILESTONE
    )
    p.add_argument(
        "--type", choices=("event", "decision"), default=None,
        help="make a decision an event or an event a decision (with --owner, --then "
        "and --because); the id stays; not for a decision that replaced another one "
        "or was replaced",
    )
    p.add_argument(
        "--correction", default=None, metavar="TEXT",
        help="on a stage: a line beside its why and result, which are never changed",
    )
    arguments.options.decision(p)


# ---- the links an entry gives up (rk set --link-drop) --------------------------------


def _check_unlink(e: core.entry.Entry, other: core.entry.Entry) -> None:
    """Refuses to unlink two entries that are not linked, or of which one names the
    other in a field of its own; says how that is taken back."""
    if other.id not in e.links and e.id not in other.links:
        raise ledger.errors.LedgerError(
            f"--link-drop {other.id}: {e.id} and {other.id} are not linked"
        )
    if why := _tie(e, other) or _tie(other, e):
        raise ledger.errors.LedgerError(f"--link-drop {other.id}: {why}")


def _tie(a: core.entry.Entry, b: core.entry.Entry) -> str:
    """Which field of `a` names `b`, and what takes that back; "" for none."""
    changed: list[str] = [
        core.numbers.head(x).rpartition(" changed by ")[2]
        for x in entry_types.basis.answered(a).values()
    ]
    first: str = f"{a.id} {{}} {b.id}; first rk {{}}"
    ties: tuple[tuple[bool, str], ...] = (
        (b.id in entry_types.status.fixes(a),
         first.format("repairs", f"set {a.id} --fixes-drop {b.id}")),
        (b.id in entry_types.basis.rests_on(a),
         first.format("rests on", f"set {a.id} --rests-on-drop {b.id}")),
        (a.type == "decision" and b.id in entry_types.status.then_ids(a),
         first.format("names in --then", f"set {a.id} --then WHAT, without {b.id}")),
        (b.id in changed,
         first.format("was changed by", f'check-again {a.id} --still "<why>"')),
        (a.extra.get("supersedes") == b.id, f"{a.id} replaced {b.id}, and that stays"),
        (entry_types.stage.signed_off(a, b),
         f"{b.id} signed {a.id} off, and that stays"),
        (b.id in core.entry.ids_of(a.extra.get("why_from")),
         f"{a.id} was opened from {b.id}, and that stays; rk set {a.id} --correction "
         "TEXT puts a line beside it"),
    )
    return next((text for holds, text in ties if holds), "")


# ---- the commits an entry gives up (rk set --commit-drop) ---------------------------


def _drop_fields(
    repo: Path, e: core.entry.Entry, given: list[str]
) -> core.entry.Fields:
    """Event fields that take the commits `given` (hashes or their starts) out of `e`,
    with their files and fingerprints (`changes`). Git need not have them any more.
    A later rk staged, land or close may find one again: on the branch, or on the
    base when it names `e`."""
    out: list[str] = _commits_named(e, given)
    f: core.entry.Fields = {
        "commits": [c for c in e.commits if c not in out],
        "files": _files_without(repo, e, out),
    }
    marks: list[str] = [x for x in str(e.extra.get("changes", "")).split(", ") if x]
    same: Callable[[str, str], bool] = core.change.same_commit
    left: list[str] = [
        x for x in marks if not any(same(x.partition(":")[0], c) for c in out)
    ]
    return {**f, "changes": ", ".join(left)} if left != marks else f


def _commits_named(e: core.entry.Entry, given: list[str]) -> list[str]:
    """The commits of `e` that `given` names; refuses what is no hash, names several of
    them or none."""
    out: list[str] = []
    unknown: list[str] = []
    for h in given:
        if not ledger.constants.HASH_RE.match(h):
            raise ledger.errors.LedgerError(
                f"--commit-drop {h}: want a commit hash (4 to 40 hex digits)"
            )
        hits: list[str] = [
            c for c in e.commits if core.change.same_commit(c, h.lower())
        ]
        if not all(core.change.same_commit(hits[0], c) for c in hits):
            raise ledger.errors.LedgerError(
                f"--commit-drop {h}: names several commits of {e.id} "
                f"({', '.join(hits)}), give more digits"
            )
        out += hits
        if not hits:
            unknown.append(h)
    if unknown:
        raise ledger.errors.LedgerError(
            f"--commit-drop {', '.join(unknown)}: not a commit of {e.id} "
            f"(commits: {', '.join(e.commits) or 'none'})"
        )
    return out


def _files_without(
    repo: Path, e: core.entry.Entry, out: list[str]
) -> list[core.entry.Fields]:
    """The files of `e` without what its commits `out` did. A row without a commit is of
    the whole branch (rk staged): then the files of all other commits are read again.
    When git no longer has one of these, the branch's rows stay, and stderr says so."""
    files: list[core.entry.Fields] = [x for x in e.files if x["commit"] not in out]
    own: set[object] = {x["commit"] for x in e.files}
    if "" not in own or own.issuperset(out):
        return files
    kept: list[str] = [c for c in e.commits if c not in out]
    here: list[str] = [c for c in kept if git.reading.short_hash(repo, c)]
    lost: list[str] = [c for c in kept if c not in here and c not in own]
    if lost:
        print(
            f"warning: git does not have {', '.join(lost)}: the files that {e.id} has "
            f"from its branch stay, with what {', '.join(out)} did in them",
            file=sys.stderr,
        )
        return files
    rows: list[core.entry.Fields] = git.reading.trace_commits(repo, here, here)[0]
    merges: set[str] = {c for c in here if git.reading.short_hash(repo, f"{c}^2")}
    # a merge brought in what the other commits did (no file twice), or the base with
    # the files of other tasks (in no row of the entry so far)
    single: set[object] = {x["path"] for x in rows if x["commit"] not in merges}
    merged: set[object] = {
        x["path"] for x in files if not x["commit"] or x["commit"] in merges
    } - single
    return [
        *(x for x in files if x["commit"] and x["commit"] not in here),
        *(x for x in rows if x["commit"] not in merges or x["path"] in merged),
    ]
