"""rk start, close, drop, shelve, reopen, staged, land, set, supersede: change entries.

A part of the ledger store: __init__.py lists all of them.

Every command is a class (CHANGES) with the steps of `Change`: it checks its options
when it is made, `events` finds the entries and turns each into its events, or refuses
the whole call, and `receipt` prints what was done. What a command does with one entry
stands in its `change`, or in `check` and `fields` where the entry gets a status.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, entry_ops, git, stage_ops

Fields = dict[str, object]  # what an event sets, or the event itself


# ---- the steps of every command -----------------------------------------------------


class Change:
    """One call of a command that changes entries."""

    one_entry: tuple[str, ...] = ()  # options that set the own value of one entry

    def __init__(self, a: argparse.Namespace) -> None:
        """Checks the options, as far as that needs no look at the ledger."""
        self.a: argparse.Namespace = a
        self.repo: Path = ledger.inputs._repo(a)
        self.who: str = core.model._name(a.who, "--who")
        self.ids: list[str] = []  # the entries it changes
        self.said: list[str] = []  # lines for the receipt, found on the way

    def events(self, state: core.model.State) -> list[Fields]:
        """The events of all entries, in the order they were named. One refusal refuses
        the call, with every other one listed beside it."""
        self.ids, bad = ledger.inputs._ids(state, self.a.ids)
        if len(self.ids) + len(bad) > 1:
            bad += self.check_several(state)
        changed: list[list[Fields]] = ledger.inputs._all_or_none(
            self.ids, lambda i: self.change(state, state[i]), bad
        )
        return [event for events in changed for event in events]

    def given(self, option: str) -> bool:
        """Whether the command has this option and it was used."""
        return getattr(self.a, option, None) not in (None, [])

    def own_values(self) -> list[str]:
        """The options used that go with one entry only, as they are typed."""
        return [f"--{o.replace('_', '-')}" for o in self.one_entry if self.given(o)]

    def check_several(self, state: core.model.State) -> list[str]:
        """The refusals of a call with several ids that are about no single entry. The
        entries are then checked without the options that were refused."""
        bad: list[str] = ledger.inputs._one_id(self.own_values())
        if bad:
            blank: dict[str, object] = {
                o: [] if isinstance(getattr(self.a, o), list) else None
                for o in self.one_entry
            }
            self.a = argparse.Namespace(**{**vars(self.a), **blank})
        if self.given("link"):  # a bad --link: one line, not one per id
            bad += ledger.inputs._refusal(
                lambda: ledger.inputs._links(state, self.a.link)
            )
        return bad

    def change(self, state: core.model.State, e: core.model.Entry) -> list[Fields]:
        """The events that change `e`; refuses an entry the command is not for."""
        raise NotImplementedError

    def event(self, e: core.model.Entry, f: Fields) -> Fields:
        """The event that sets `f` on `e`."""
        return core.model.make_event(self.who, "set", e.id, f)

    def receipt(self, state: core.model.State) -> None:
        """Prints what was done; `state` is the ledger after the write."""
        raise NotImplementedError


# ---- rk start -----------------------------------------------------------------------


class Start(Change):
    """Work on an entry begins; one that runs already takes a new branch or desc."""

    one_entry = ("branch", "desc")

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses a name that is none for an owner or a branch, and an empty desc."""
        super().__init__(a)
        a.owner = core.model._name(a.owner, "--owner") if a.owner else None
        if a.branch is not None and not ledger.constants.GITNAME_RE.match(a.branch):
            raise core.model.LedgerError(f"--branch {a.branch}: not a branch name")
        _check_desc(a.desc)
        a.desc = ledger.inputs._desc_of(a) or None
        self.new: Fields = {
            o: getattr(a, o) for o in ("owner", "branch", "desc") if self.given(o)
        }

    def change(self, state: core.model.State, e: core.model.Entry) -> list[Fields]:
        """Refuses a stage, an ended entry and one whose stage is not open."""
        if e.type == "stage":
            raise core.model.LedgerError(
                f"{e.id} is a stage: stages are not started; it stays open "
                "until stage-close"
            )
        if e.status == "running":
            return self._again(e)
        if e.status not in ("open", "staged"):  # staged: more work, a fix round
            raise core.model.LedgerError(f"{e.id} is {e.status}: use reopen first")
        # first: its text names stage-open
        core.stage._check_stage_startable(state, e)
        core.stage._check_stage_open(
            state, e.stage, e.type, "running",
            f"re-stage it first: set {e.id} --stage S-<x>",
        )
        self.said.append(f"started {e.id}: {e.title}")
        return [self.event(e, {"status": "running", **self.new})]

    def _again(self, e: core.model.Entry) -> list[Fields]:
        """The events of an entry that runs already: its new branch and desc, but never
        another owner."""
        more: Fields = {
            o: self.new[o]
            for o in ("branch", "desc")
            if o in self.new and self.new[o] != getattr(e, o)
        }
        line: str = f"{e.id} already running"
        if "branch" in more:
            line += f"; branch {more['branch']} recorded"
        if "desc" in more:
            line += "; desc recorded"
        owner: object = self.new.get("owner", e.owner)
        if owner != e.owner:
            line += (
                f"; owner stays {e.owner} (rk set {e.id} --owner {owner} changes it)"
            )
        self.said.append(line)
        return [self.event(e, more)] if more else []

    def receipt(self, state: core.model.State) -> None:
        """One line per entry, and how its work ends."""
        print("\n".join(self.said))
        if any(x.startswith("started ") for x in self.said):
            print(  # stderr: the receipts stay pinned
                "note: running ends with rk staged, then rk land (work on a branch), "
                "or rk close (landed, or no branch); staged and close need --desc",
                file=sys.stderr,
            )


def _check_desc(desc: str | None) -> None:
    """Refuses a --desc that was given without text."""
    if desc is not None and not desc.strip():
        raise core.model.LedgerError(
            "--desc needs text: full sentences for a human reader"
        )


# ---- an entry gets a status, with a note that says why ------------------------------


class Move(Change):
    """The commands that give one certain status and need --note."""

    status: str = ""  # the one it gives
    verb: str = ""  # how the receipt says it

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses a missing note, a ref to no file and a text that is a placeholder."""
        super().__init__(a)
        self.note: str = ledger.inputs._need_note(a)
        self.refs: list[str] = git.files._check_refs(self.repo, a.ref)
        self.desc: str = ledger.inputs._desc_of(a)
        a.desc = self.desc or None
        self.checked: str = ledger.inputs._checked_of(a)

    def change(self, state: core.model.State, e: core.model.Entry) -> list[Fields]:
        """One event, when `check` lets the entry pass."""
        self.check(state, e)
        return [self.event(e, self.fields(state, e))]

    def check(self, state: core.model.State, e: core.model.Entry) -> None:
        """Refuses an entry that cannot get this status."""
        raise NotImplementedError

    def fields(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """The status and why the entry has it."""
        return {
            "status": self.status,
            "note": ledger.inputs._note_plus(e.note, self.note),
            "reason": self.note,  # of this status; the next one replaces it
        }

    def proof(self, e: core.model.Entry) -> str:
        """How we know that it worked, stored also when it is empty (`proof` in
        core/status.py); a staged entry keeps what staged stored."""
        return self.checked or (
            core.status.proof(e) if e.status == "staged" else ""
        )

    def receipt(self, state: core.model.State) -> None:
        """One line per entry."""
        for e in (state[i] for i in self.ids):
            print(
                f"{self.verb} {e.id}: {core.model._cut(self.note)}"
                f"{entry_ops.add.in_stage(e)}{core.status._unproved(e)}"
            )


def _say_keeps_desc(eid: str) -> None:
    """The note that a shared --desc did not replace the one of this entry."""
    print(f"note: {eid} keeps its desc; rk set {eid} --desc replaces it",
          file=sys.stderr)


# ---- rk close, drop, shelve, reopen -------------------------------------------------


class Settle(Move):
    """An entry ends, or an ended one comes back."""

    refused: tuple[str, ...] = ("stage", "decision", "event")  # types it is not for

    def check(self, state: core.model.State, e: core.model.Entry) -> None:
        """Refuses a type and a status the command is not for, and an entry that would
        end without a text for people."""
        if e.type in self.refused:
            self._refuse_type(e)
        if e.status not in self.allowed(e):
            raise core.model.LedgerError(
                f"cannot {self.a.cmd} {e.id}: it is {e.status}{self.way_out(e)}"
            )
        if self.needs_desc(e):
            ledger.inputs._need_desc(self.a.cmd, e, self.desc)

    def _refuse_type(self, e: core.model.Entry) -> None:
        """Refuses `e` for its type, with the command that is for it; an event passes in
        a project that declares a type of that name."""
        if e.type == "stage":
            raise core.model.LedgerError(_stage_ends_with(e))
        if e.type == "decision":
            raise core.model.LedgerError(
                f"{e.id} is a decision; decisions are in force when logged: "
                "supersede or drop"
            )
        if not core.model.own_event(self.repo):
            raise core.model.LedgerError(
                f"{e.id} is an event: it has happened, there is nothing to "
                f"{self.a.cmd}; rk drop {e.id} takes back one that was logged by "
                "mistake"
            )

    def allowed(self, e: core.model.Entry) -> tuple[str, ...]:
        """The statuses it takes `e` out of."""
        return ledger.constants.OPEN_STATUSES

    def way_out(self, e: core.model.Entry) -> str:
        """What else helps an entry with another status; the end of the refusal."""
        return ""

    def needs_desc(self, e: core.model.Entry) -> bool:
        """Whether `e` must have a text for people afterwards."""
        return True

    def fields(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """Also the desc, refs and links that were given. A desc for several entries
        fills the empty ones and replaces none."""
        f: Fields = super().fields(state, e)
        if self.desc and (len(self.ids) == 1 or not e.desc):
            f["desc"] = self.desc
        f.update(self.work(state, e))
        if self.refs:
            f["refs"] = core.model._union(e.refs, self.refs)
        links: list[str] = (
            ledger.inputs._links(state, self.a.link) if self.given("link") else []
        )
        if links:
            f["links"] = core.model._union(e.links, links)
        return f

    def work(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """What is recorded of the work that was done."""
        return {}

    def receipt(self, state: core.model.State) -> None:
        """Also the claim of a reopened stage, and who kept its own desc."""
        super().receipt(state)
        ledger.inputs._say(self.said)
        for i in self.ids:
            if self.desc and state[i].desc != self.desc:
                _say_keeps_desc(i)


def _stage_ends_with(e: core.model.Entry) -> str:
    """The refusal to end stage `e` like another entry: the command that does it."""
    if e.status == "planned":
        return (
            f"{e.id} is a planned stage: use rk set {e.id} --status "
            "shelved|dropped --note ..."
        )
    if e.status == "shelved":
        back: str = "" if core.model._imported(e) else " (or --status planned)"
        return (
            f"{e.id} is a shelved stage: use rk set {e.id} --status dropped "
            f"--note ...{back}"
        )
    return f"{e.id} is a stage: use stage-close"


class Close(Settle):
    """The work is done and needs no landing."""

    status = "done"
    verb = "closed"
    one_entry = ("desc", "commit")

    def work(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """How we know it worked, and the files of its commits."""
        return {
            "checked": self.proof(e),
            **git.reading.trace_fields(self.repo, state, e, self.a),
        }

    def receipt(self, state: core.model.State) -> None:
        """Also a warning for work that is on no base or not committed."""
        super().receipt(state)
        for i in self.ids:
            if not self.a.commit:  # close reads no branch: say so when one has work
                git.reading._warn_unmerged(self.repo, state, state[i])
            git.reading._warn_uncommitted(self.repo, state[i])


class Drop(Settle):
    """It will not be done, or it was logged by mistake."""

    status = "dropped"
    verb = "dropped"
    refused = ("stage",)

    def _has_happened(self, e: core.model.Entry) -> bool:
        """Whether `e` is an event of rk's own, not of a type the project declares."""
        return e.type == "event" and not core.model.own_event(self.repo)

    def allowed(self, e: core.model.Entry) -> tuple[str, ...]:
        """Also a shelved entry, and a decision or an event, which are never open."""
        ended: bool = e.type == "decision" or self._has_happened(e)
        return (
            *ledger.constants.OPEN_STATUSES, "shelved", *(("done",) if ended else ())
        )

    def needs_desc(self, e: core.model.Entry) -> bool:
        """An event is logged without one."""
        return not self._has_happened(e)


class Shelve(Settle):
    """Known, but not planned now."""

    status = "shelved"
    verb = "shelved"


class Reopen(Settle):
    """An ended or running entry is open again; the session claims a stage."""

    status = "open"
    verb = "reopened"
    refused = ("decision", "event")

    def events(self, state: core.model.State) -> list[Fields]:
        """Also the claim of a reopened stage; of several, the last one named."""
        events: list[Fields] = super().events(state)
        stages: list[str] = [i for i in self.ids if state[i].type == "stage"]
        if stages:
            events += core.model._claim_event(self.who, state, stages[-1], self.said)
        return events

    def check(self, state: core.model.State, e: core.model.Entry) -> None:
        """Refuses also what would be open in a closed stage, and a stage that has no
        folder for its record."""
        super().check(state, e)
        self._check_home(state, e)
        if e.type == "stage":
            self._check_folder(e)

    def allowed(self, e: core.model.Entry) -> tuple[str, ...]:
        """A stage only when it is closed; any other entry unless it is open."""
        if e.type == "stage":
            return ("done",)
        return ("done", "dropped", "shelved", "staged", "running")  # DB-127

    def way_out(self, e: core.model.Entry) -> str:
        """The commands that open a planned or shelved stage."""
        if e.type != "stage" or core.model._imported(e):
            return ""
        return {
            "planned": f": rk stage-open {e.id}",
            "shelved": f": rk set {e.id} --status planned, then rk stage-open {e.id}",
        }.get(e.status, "")

    def needs_desc(self, e: core.model.Entry) -> bool:
        """It does not end."""
        return False

    def _check_home(self, state: core.model.State, e: core.model.Entry) -> None:
        """Refuses `e` when its stage is closed and does not reopen in this call."""
        home: core.model.Entry | None = state.get(e.stage) if e.stage else None
        closed: bool = home is not None and home.status == "done"
        if closed and e.stage in self.ids:  # DB-103 m4: it reopens here too
            return
        both: str = (  # D-207: a closed stage reopens in the same call
            f", or reopen its stage with it: rk reopen {e.stage} {e.id}"
            if closed and home is not None and home.type == "stage"
            else ""
        )
        core.stage._check_stage_open(
            state, e.stage, e.type, "open",
            f"re-stage it first: set {e.id} --stage S-<x>{both}",
        )

    def _check_folder(self, e: core.model.Entry) -> None:
        """Refuses stage `e` when it has no folder, or a title that can be none."""
        if e.title in (".", "..") or not ledger.constants.NAME_RE.match(e.title):
            raise core.model.LedgerError(
                f"cannot reopen {e.id}: its title '{e.title}' is no folder "
                "name, so it can have no stage record (an imported stage); add "
                "a new stage"
            )
        folder: Path | None = stage_ops.record._record_folder(self.repo, e)
        if folder is None or not folder.is_dir():
            raise core.model.LedgerError(
                f"cannot reopen {e.id}: no folder {core.model._stage_dir(e)} (an "
                "imported or folderless stage); restore it or add a new stage"
            )

    def fields(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """A stage loses the check of its result: it needs a new one to close."""
        f: Fields = super().fields(state, e)
        if e.type == "stage":
            f.update(
                (k, "")
                for k in ("result_check", "check_by", "unchecked")
                if e.extra.get(k)
            )
        return f


# ---- rk staged, land ----------------------------------------------------------------


class Deliver(Move):
    """Finished work on a branch: it waits there, or it landed. All entries are checked
    before the files of the first are read."""

    def events(self, state: core.model.State) -> list[Fields]:
        """One event per entry; refuses also options that go with one entry only."""
        self.ids, bad = self.find(state)
        ledger.inputs._all_or_none(
            self.ids, lambda i: self.check(state, state[i]), bad
        )
        entries: list[core.model.Entry] = [state[i] for i in self.ids]
        if (self.a.branch or self.a.commit) and len(entries) != 1:
            raise core.model.LedgerError(
                "--branch and --commit name the work of one entry: "
                f"{ledger.constants.ONCE}"
            )
        if self.desc and len(entries) > 1 and any(not e.desc for e in entries):
            # one text, not on several entries
            raise core.model.LedgerError(ledger.constants.ONE_ID["--desc"])
        for e in entries:
            if self.desc and e.desc and self.desc != e.desc:
                _say_keeps_desc(e.id)
        return [self.event(e, self.fields(state, e)) for e in entries]

    def find(self, state: core.model.State) -> tuple[list[str], list[str]]:
        """The ids of the entries, and a refusal for every name that is none."""
        return ledger.inputs._ids(state, self.a.ids)

    def fields(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """Also how we know it worked, the files, the refs, and the desc of an entry
        that has none (rk set --desc replaces one)."""
        f: Fields = {**super().fields(state, e), "checked": self.proof(e)}
        if self.desc and not e.desc:
            f["desc"] = self.desc
        f.update(git.reading.trace_fields(self.repo, state, e, self.a))
        if self.refs:
            f["refs"] = core.model._union(e.refs, self.refs)
        return f


class Staged(Deliver):
    """Open or running -> staged: the work is done, not landed (D-49, D-50)."""

    status = "staged"
    verb = "staged"

    def check(self, state: core.model.State, e: core.model.Entry) -> None:
        """Refuses a stage, a decision, an ended entry, one whose stage is not open and
        one without a text for people."""
        if e.type == "stage":
            raise core.model.LedgerError(
                f"{e.id} is a stage: a stage closes with stage-close"
            )
        if e.type == "decision":
            raise core.model.LedgerError(
                f"{e.id} is a decision: decisions are in force when logged"
            )
        if e.status not in ("open", "running"):
            raise core.model.LedgerError(f"cannot stage {e.id}: it is {e.status}")
        self._check_home(state, e)
        core.stage._check_stage_open(
            state, e.stage, e.type, "staged", "pick an open stage"
        )
        ledger.inputs._need_desc(self.a.cmd, e, self.desc)

    def _check_home(self, state: core.model.State, e: core.model.Entry) -> None:
        """Refuses work in a planned or shelved stage, with the way to open it."""
        home: core.model.Entry | None = state.get(e.stage) if e.stage else None
        if home is None or home.status not in ("planned", "shelved"):
            return
        way: str = f"rk set {home.id} --status planned, then rk stage-open {home.id}"
        if home.status == "planned":
            way = f"rk stage-open {home.id}"
        elif core.model._imported(home):
            way = f"re-stage it: rk set {e.id} --stage S-<x>"
        raise core.model.LedgerError(
            f"cannot stage {e.id}: its stage {home.id} is {home.status} (work "
            f"runs only in an open stage): {way}"
        )


class Land(Deliver):
    """Staged -> done: the entries named, or all of one stage (D-51)."""

    status = "done"
    verb = "landed"
    stage: str = ""  # only entries of this stage

    def find(self, state: core.model.State) -> tuple[list[str], list[str]]:
        """Without a name every staged entry of the stage (`_bare_land`)."""
        if self.a.stage:
            self.stage = core.model.resolve(state, self.a.stage, stage=True)
        ids, bad = super().find(state)
        return ids if ids or bad else _bare_land(state, self.stage), bad

    def check(self, state: core.model.State, e: core.model.Entry) -> None:
        """Refuses what is not staged, is in another stage or has no text for people."""
        if e.status != "staged":
            raise core.model.LedgerError(
                f"cannot land {e.id}: it is {e.status}, not staged"
            )
        if self.stage and e.stage != self.stage:
            raise core.model.LedgerError(
                f"cannot land {e.id}: it is in {e.stage or 'no stage'}, not "
                f"{self.stage}"
            )
        ledger.inputs._need_desc(self.a.cmd, e, self.desc)

    def receipt(self, state: core.model.State) -> None:
        """Says so when there was nothing to land."""
        super().receipt(state)
        if not self.ids:
            print("landed 0")


def _bare_land(state: core.model.State, sid: str) -> list[str]:
    """The staged entries a `land` without ids lands (D-240): those of stage
    `sid` (--stage), else of the stage the calling session claims, else of the
    single open stage. Without such a stage it refuses and lists every staged
    id per stage, unless nothing is staged (landed 0)."""
    staged: list[core.model.Entry] = sorted(
        (e for e in state.values() if e.status == "staged"), key=lambda x: x.lines[0]
    )
    scope: str = sid or ledger.inputs._default_stage(state, "task", False)
    if scope or not staged:
        return [e.id for e in staged if e.stage == scope]
    who: str = (
        "this session claims no stage" if core.model.session_id()
        else f"no session id ({ledger.constants.SID_NAMES} unset)"
    )
    k: int = sum(1 for e in state.values() if e.type == "stage" and e.status == "open")
    opens: str = "no stage is open" if not k else f"{k} stages are open"
    by: dict[str, list[str]] = {}
    for e in staged:
        by.setdefault(e.stage, []).append(e.id)
    parts: str = "; ".join(
        f"{s or 'no stage'}: {', '.join(ids)}" for s, ids in by.items()
    )
    raise core.model.LedgerError(
        "a bare land lands the staged entries of this session's stage only: "
        f"{who} and {opens}; staged: {parts}; name them (rk land ID... --note T) "
        "or pass --stage S-<n>"
    )


# ---- rk set -------------------------------------------------------------------------


class Set(Change):
    """Any field of an entry gets another value."""

    one_entry = (
        "label", "title", "note_replace", "status", "before", "after", "desc", "then",
        "then_task", "because", "rejected", "type", "correction", "ref_drop", "commit",
        "commit_drop",
    )
    shared: tuple[str, ...] = (  # DB-92 Q2
        "note", "ref", "link", "owner", "stage", "pin", "milestone",
    )

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses a call that sets nothing and a value that no entry can have."""
        super().__init__(a)
        self.full: str = ""  # D-549: the uncut title, put at the top of the note
        self.keys: dict[str, list[str]] = {}  # entry: the fields that were set
        if a.title is not None:
            a.title, self.full = ledger.inputs._cut_title(a.title)
        if a.owner is not None:
            a.owner = core.model._name(a.owner, "--owner")
        if a.label is not None:
            a.label = ledger.inputs._label(a.label, "--label")
        a.milestone = ledger.inputs._milestone(a.milestone)
        if not any(self.given(o) for o in (*self.one_entry, *self.shared)):
            raise core.model.LedgerError(
                "nothing to set (give --title, --owner, --label, --stage, --status, "
                "--note, --note-replace, --desc, --link, --commit, --commit-drop, "
                "--ref, --ref-drop, --before, --after, --pin, --no-pin, --milestone, "
                "--type; on a decision --then, --then-task, --because or --rejected; "
                "on a stage --correction)"
            )
        if a.correction is not None:
            a.correction = ledger.inputs._one_line(a.correction, "--correction")
        self._check_type()
        self._check_texts()

    def _check_type(self) -> None:
        """Refuses --type in a project whose events are not those of rk."""
        own: str = core.model.own_event(self.repo) if self.given("type") else ""
        if own:
            raise core.model.LedgerError(
                f"--type: {own}, a type of this project; rk's own events, which "
                "--type is for, do not exist here"
            )

    def _check_texts(self) -> None:
        """Refuses an empty text, a status without its reason and a ref to no file."""
        a: argparse.Namespace = self.a
        _check_desc(a.desc)
        if a.desc is not None:
            a.desc = ledger.inputs.no_placeholder(a.desc).strip()
        if a.status in ("shelved", "dropped") and a.note is None:  # Q4
            raise core.model.LedgerError(
                f"--status {a.status} needs --note: why (it is stored as the reason)"
            )
        a.ref = git.files._check_refs(self.repo, a.ref)
        a.ref_drop = git.files._rel_refs(
            self.repo, a.ref_drop, "--ref-drop", strict=False
        )
        if a.note is not None and not a.note.strip():
            raise core.model.LedgerError(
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

    def check_several(self, state: core.model.State) -> list[str]:
        """Also a bad --stage: one line, not one per id."""
        bad: list[str] = super().check_several(state)
        if self.a.stage is not None:
            bad += ledger.inputs._refusal(
                lambda: core.model.resolve(state, self.a.stage, stage=True)
            )
        return bad

    def change(self, state: core.model.State, e: core.model.Entry) -> list[Fields]:
        """One event with all fields, and the tasks of --then-task; none when nothing
        changes."""
        f: Fields = {}
        for step in (
            self._type, self._status, self._place, self._names, self._stage,
            self._note, self._marks, self._correction, self._links,
        ):
            f.update(step(state, e))
        tasks: list[Fields] = self._decision(state, e, f)
        f.update(self._work(state, e))
        f.update(self._refs(e))
        self.keys[e.id] = ["label" if k == "legacy_id" else k for k in f]
        return [self.event(e, f), *tasks] if f else []

    # each step gives the fields its options set, {} when none was given

    def _type(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--type; refuses an entry that must keep its type (`_check_retype`)."""
        if self.a.type is None:
            return {}
        _check_retype(state, e, self.a.type)
        return {"type": self.a.type} if self.a.type != e.type else {}

    def _status(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--status, with --note as its reason."""
        if self.a.status is None:
            return {}
        f: Fields = _stage_status(state, e, self.a.status)
        if self.a.note is not None:
            f["reason"] = self.a.note
        return f

    def _place(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--before and --after: another place in the queue, for a planned stage."""
        flag: str = "--before" if self.a.before is not None else "--after"
        ref: str | None = self.a.before if flag == "--before" else self.a.after
        if ref is None:
            return {}
        if e.type != "stage" or e.status != "planned":
            what: str = e.status if e.type == "stage" else core.model._a(e.type)
            raise core.model.LedgerError(
                f"{e.id} is {what}: --before/--after move a planned stage"
            )
        if core.model.resolve(state, ref, stage=True) == e.id:
            raise core.model.LedgerError(
                f"{flag} {ref}: a stage cannot move relative to itself"
            )
        others: core.model.State = {k: v for k, v in state.items() if k != e.id}
        return {"queue": core.status._queue_slot(others, self.a.before, self.a.after)}

    def _names(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--title, --owner and --label; a stage keeps the title that names its folder,
        an imported entry the label of its row."""
        a: argparse.Namespace = self.a
        f: Fields = {}
        if a.title is not None:
            if e.type == "stage" and not core.model._imported(e):
                raise core.model.LedgerError(
                    f"{e.id} is a stage: its title is its folder name "
                    f"({core.model._stage_dir(e)}) and gives its code; rename it "
                    f"with rk stage-rename {e.id} <kind>-<topic>"
                )
            f["title"] = a.title
        if a.owner is not None:
            f["owner"] = a.owner
        if a.label is not None:
            old: object = e.extra.get("legacy_id")
            if core.model._imported(e) and old not in (None, a.label):
                raise core.model.LedgerError(
                    f"{e.id} is imported with legacy id '{old}', its label and the "
                    "key that stops a second import of its row; it keeps it"
                )
            ledger.inputs._check_label(state, a.label, e.id)
            f["legacy_id"] = a.label
        return f

    def _stage(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--stage; {} for the stage it is in already."""
        if self.a.stage is None:
            return {}
        sid: str = core.model.resolve(state, self.a.stage, stage=True)
        if sid == e.id:
            raise core.model.LedgerError(
                f"{e.id} cannot be in itself: --stage names {sid}"
            )
        if sid == e.stage:
            return {}
        core.stage._check_stage_open(state, sid, e.type, e.status, "pick an open stage")
        return {"stage": sid}

    def _note(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--note and --note-replace, and the full text of a title that was cut; the one
        of the old title goes with it (D-549)."""
        a: argparse.Namespace = self.a
        f: Fields = {}
        if a.note is not None:
            f["note"] = ledger.inputs._note_plus(e.note, a.note)
        elif a.note_replace is not None:
            f["note"] = a.note_replace
        if a.title is None or (a.title == e.title and not self.full):
            return f
        body: str = str(f.get("note", e.note))
        if a.note_replace is None:
            body = ledger.inputs._drop_head(body, e.title)
        if self.full:
            body = ledger.inputs._full_note(self.full, body)
        if body != e.note:  # (the same long title again: unchanged)
            f["note"] = body
        return f

    def _marks(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--desc, and --pin and --milestone where they change the entry."""
        a: argparse.Namespace = self.a
        f: Fields = {}
        if a.desc is not None:
            f["desc"] = a.desc
        if a.pin is not None and e.extra.get("pin", False) is not a.pin:
            f["pin"] = a.pin
        if a.milestone is not None and e.extra.get("milestone") != a.milestone:
            f["milestone"] = a.milestone
        return f

    def _correction(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--correction: a line beside why and result, which never change; only for a
        stage."""
        if self.a.correction is None:
            return {}
        if e.type != "stage":
            raise core.model.LedgerError(
                f"{e.id} is {core.model._a(e.type)}: --correction stands beside "
                "the why and the result of a stage"
            )
        old: str = str(e.extra.get("corrections", ""))
        return {"corrections": ledger.inputs._note_plus(old, self.a.correction)}

    def _links(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--link: added to those it has."""
        links: list[str] = ledger.inputs._links(state, self.a.link)
        return {"links": core.model._union(e.links, links)} if links else {}

    def _decision(
        self, state: core.model.State, e: core.model.Entry, f: Fields
    ) -> list[Fields]:
        """The options of a decision, which replace what is stored: puts them into `f`,
        gives back the events of the tasks it makes. An event that becomes a decision
        needs all that a new one needs."""
        a: argparse.Namespace = self.a
        made: bool = f.get("type") == "decision"  # an event so far
        tasks: list[Fields] = []
        typ: str = str(f.get("type", e.type))
        if entry_ops.decisions._check_decision(a, typ, e.id) or made:
            need: str = "set --type decision" if made else ""
            f.update(entry_ops.decisions._why_fields(a, need))
            tasks = entry_ops.decisions._then_fields(state, self.who, a, e.id, f)
        if made and not (e.desc or f.get("desc")):
            raise core.model.LedgerError(ledger.constants.NO_DESC)
        if made and a.owner is None:  # an event has the default owner, or its logger
            raise core.model.LedgerError(
                "set --type decision needs --owner: whose decision it is, the user's "
                f"or an agent's ({e.id} is an event of {e.owner} so far)"
            )
        return tasks

    def _work(self, state: core.model.State, e: core.model.Entry) -> Fields:
        """--commit-drop and --commit: the commits of the entry and their files, on any
        status; a stage has none."""
        f: Fields = {}
        if self.a.commit_drop:  # before --commit, so that old goes and new comes
            f = _drop_fields(self.repo, e, self.a.commit_drop)
            e = replace(e, extra=dict(e.extra))
            core.model._apply(e, f, 0)
        if self.a.commit:
            if e.type == "stage":
                raise core.model.LedgerError(
                    f"{e.id} is a stage: a stage records no files"
                )
            f.update(git.reading.trace_fields(self.repo, state, e, self.a))
        return f

    def _refs(self, e: core.model.Entry) -> Fields:
        """--ref and --ref-drop; refuses to drop a ref the entry does not have."""
        drop: list[str] = self.a.ref_drop
        if not self.a.ref and not drop:
            return {}
        # compared normalised: an old ref may be stored as typed (L1)
        mine: dict[str, str] = {r: git.files._norm_ref(r) for r in e.refs}
        unknown: list[str] = [r for r in drop if r not in mine.values()]
        if unknown:
            raise core.model.LedgerError(
                f"--ref-drop {', '.join(unknown)}: not a ref of {e.id} "
                f"(refs: {', '.join(e.refs) or 'none'})"
            )
        kept: list[str] = [r for r in e.refs if mine[r] not in drop]
        return {"refs": core.model._union(kept, self.a.ref)}

    def receipt(self, state: core.model.State) -> None:
        """One line per entry with the fields that were set."""
        for e in (state[i] for i in self.ids):
            keys: list[str] = self.keys[e.id]
            tail: str = entry_ops.add.in_stage(e)
            if "type" in keys:  # named, so that the user can object at once
                by: str = f" of {e.owner}" if e.type == "decision" else ""
                tail = f" ({e.type}{by}, {core.model._stage_word(e)})"
            print(
                f"updated {e.id}: {', '.join(keys)}{tail}" if keys
                else f"unchanged {e.id}{tail}"
            )
            entry_ops.decisions._say_then(state, e, self.a)
            if self.full and "title" in keys:
                print(ledger.constants.TITLE_CUT)
        if self.a.status == "dropped":  # only with one id
            folder: str = core.model._stage_dir(state[self.ids[0]])
            if "/P-" in folder and (self.repo / folder).is_dir():
                print(f"folder {folder} is left: move it to pm/waste")


def _stage_status(state: core.model.State, e: core.model.Entry, status: str) -> Fields:
    """The fields of `set S-n --status`: planned -> shelved, shelved -> planned
    (at the queue end, the old reason cleared), planned or shelved -> dropped (no
    open entry left in the stage). Anything else is refused with the command that
    does it; the caller adds the note as `reason`."""
    if e.type != "stage":
        raise core.model.LedgerError(
            f"--status {status}: set gives a status to a stage only; for {e.id} "
            "use start, staged, land, close, drop, shelve or reopen"
        )
    if status == "open":
        raise core.model.LedgerError(
            f"--status open: only stage-open opens: rk stage-open {e.id}"
        )
    if status == "done":
        raise core.model.LedgerError(
            f"--status done: a stage closes with its sign-off: use stage-close {e.id}"
        )
    if (e.status, status) not in (
        ("planned", "shelved"), ("shelved", "planned"),
        ("planned", "dropped"), ("shelved", "dropped"),
    ):
        raise core.model.LedgerError(
            f"cannot set {e.id} from {e.status} to {status}: set --status takes "
            "planned -> shelved, shelved -> planned, planned or shelved -> dropped"
        )
    if status == "dropped":
        _check_stage_empty(state, e)
    if status != "planned":
        return {"status": status}
    if core.model._imported(e):  # Q5: a legacy path, no P- folder
        raise core.model.LedgerError(
            f"{e.id} is imported: it has no P- folder and is not planned again; "
            "drop it or plan a new stage"
        )
    return {"status": status, "queue": core.status._queue_end(state), "reason": ""}


def _check_stage_empty(state: core.model.State, e: core.model.Entry) -> None:
    """Refuses to drop stage `e` while an entry in it is open."""
    busy: list[core.model.Entry] = sorted(
        (x for x in state.values() if x.stage == e.id and core.model._is_open(x)),
        key=lambda x: x.lines[0],
    )
    if busy:
        raise core.model.LedgerError(
            f"cannot drop {e.id}: entries of it are not closed: "
            + ", ".join(x.id for x in busy)
            + "; close, drop or re-stage each (set ID --stage S-x) first"
        )


def _check_retype(state: core.model.State, e: core.model.Entry, to: str) -> None:
    """Refuse `set --type` on an entry that is neither a decision nor an event, on a
    decision that rk itself or a reader looks for (`_roles`), and on one that still has
    work to do."""
    if e.type not in ("decision", "event"):
        raise core.model.LedgerError(
            f"{e.id} is {core.model._a(e.type)}: --type makes a decision an event or "
            "an event a decision"
        )
    if e.type == to or to == "decision":
        return
    why: list[str] = _roles(state, e)
    if why:
        raise core.model.LedgerError(f"{e.id} stays a decision: {'; '.join(why)}")
    # an event has no state: forgotten there
    if core.status.decision_state(state, e) == "to do":
        now: dict[str, str] = {
            i: core.status.shown_status(state, state[i]) if i in state else "open"
            for i in core.model.then_ids(e)
        }
        left: list[str] = [
            f"{i} {s}"
            for i, s in now.items()
            if s in (*ledger.constants.OPEN_STATUSES, "planned")
        ]
        raise core.model.LedgerError(
            f"{e.id} has work to do: {', '.join(left) or e.extra['then']}; settle it "
            f"first (rk set {e.id} --then ...) or keep it a decision"
        )


def _roles(state: core.model.State, e: core.model.Entry) -> list[str]:
    """What rk or a reader looks for decision `e` as: a spec, a release, the sign-off
    or the origin of a stage, one end of a replacement."""
    label: str = str(e.extra.get("legacy_id", ""))
    stages: list[core.model.Entry] = [x for x in state.values() if x.type == "stage"]
    signed: list[str] = [x.id for x in stages if core.stage._signed_off(x, e)]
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


# ---- the commits an entry gives up (rk set --commit-drop) ---------------------------


def _same_commit(a: str, b: str) -> bool:
    """Two short forms of one hash: git shows more digits as a repo grows."""
    return a.startswith(b) or b.startswith(a)


def _drop_fields(repo: Path, e: core.model.Entry, given: list[str]) -> Fields:
    """Event fields that take the commits `given` (hashes or their starts) out of `e`,
    with their files and fingerprints (`changes`). Git need not have them any more.
    A later rk staged, land or close may find one again: on the branch, or by a Task:
    line on the base."""
    out: list[str] = _commits_named(e, given)
    f: Fields = {
        "commits": [c for c in e.commits if c not in out],
        "files": _files_without(repo, e, out),
    }
    marks: list[str] = [x for x in str(e.extra.get("changes", "")).split(", ") if x]
    left: list[str] = [
        x for x in marks if not any(_same_commit(x.partition(":")[0], c) for c in out)
    ]
    return {**f, "changes": ", ".join(left)} if left != marks else f


def _commits_named(e: core.model.Entry, given: list[str]) -> list[str]:
    """The commits of `e` that `given` names; refuses what is no hash, names several of
    them or none."""
    out: list[str] = []
    unknown: list[str] = []
    for h in given:
        if not ledger.constants.HASH_RE.match(h):
            raise core.model.LedgerError(
                f"--commit-drop {h}: want a commit hash (4 to 40 hex digits)"
            )
        hits: list[str] = [c for c in e.commits if _same_commit(c, h.lower())]
        if not all(_same_commit(hits[0], c) for c in hits):
            raise core.model.LedgerError(
                f"--commit-drop {h}: names several commits of {e.id} "
                f"({', '.join(hits)}), give more digits"
            )
        out += hits
        if not hits:
            unknown.append(h)
    if unknown:
        raise core.model.LedgerError(
            f"--commit-drop {', '.join(unknown)}: not a commit of {e.id} "
            f"(commits: {', '.join(e.commits) or 'none'})"
        )
    return out


def _files_without(repo: Path, e: core.model.Entry, out: list[str]) -> list[Fields]:
    """The files of `e` without what its commits `out` did. A row without a commit is of
    the whole branch (rk staged): then the files of all other commits are read again.
    When git no longer has one of these, the branch's rows stay, and stderr says so."""
    files: list[Fields] = [x for x in e.files if x["commit"] not in out]
    own: set[object] = {x["commit"] for x in e.files}
    if "" not in own or own.issuperset(out):
        return files
    kept: list[str] = [c for c in e.commits if c not in out]
    here: list[str] = [c for c in kept if git.reading._short(repo, c)]
    lost: list[str] = [c for c in kept if c not in here and c not in own]
    if lost:
        print(
            f"warning: git does not have {', '.join(lost)}: the files that {e.id} has "
            f"from its branch stay, with what {', '.join(out)} did in them",
            file=sys.stderr,
        )
        return files
    rows: list[Fields] = git.reading._trace_commits(repo, here, here)[0]
    merges: set[str] = {c for c in here if git.reading._short(repo, f"{c}^2")}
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


# ---- rk supersede -------------------------------------------------------------------


class Supersede(Change):
    """A new decision takes the place of one in force."""

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses what rk add refuses of a decision: no owner, desc or reasons."""
        super().__init__(a)
        self.title, self.full = ledger.inputs._cut_title(a.title)  # D-549
        if a.owner is None:
            raise core.model.LedgerError(
                "supersede needs --owner (who decided: user, lead or a teammate name)"
            )
        self.owner: str = core.model._name(a.owner, "--owner")
        self.desc: str = ledger.inputs._desc_of(a)
        if not self.desc:
            raise core.model.LedgerError(ledger.constants.NO_DESC)
        self.why: Fields = entry_ops.decisions._why_fields(a, "supersede")
        self.refs: list[str] = git.files._check_refs(self.repo, a.ref)

    def events(self, state: core.model.State) -> list[Fields]:
        """The new decision, the end of the old one, the tasks that follow; refuses an
        entry that is no decision in force."""
        old: core.model.Entry = ledger.inputs._entry(state, self.a.id)
        if old.type != "decision":
            raise core.model.LedgerError(
                f"{old.id} is {core.model._a(old.type)}, not a decision"
            )
        if old.status != "done":
            raise core.model.LedgerError(f"{old.id} is {old.status}, not in force")
        f: Fields = self._fields(state, old)
        eid: str = core.model.next_id(
            state, ledger.constants.BUILTIN_TYPES["decision"]
        )
        tasks: list[Fields] = entry_ops.decisions._then_fields(
            state, self.who, self.a, eid, f
        )
        self.ids = [eid, old.id]
        return [
            core.model.make_event(self.who, "add", eid, f),
            self.event(old, {"status": "superseded", "superseded_by": eid}),
            *tasks,
        ]

    def _fields(self, state: core.model.State, old: core.model.Entry) -> Fields:
        """The new decision; it inherits the pin of `old`."""
        note: str = self.a.note or ""
        f: Fields = {
            "type": "decision",
            "title": self.title,
            "status": "done",
            "owner": self.owner,
            "stage": ledger.inputs._default_stage(state, "decision", False),
            "note": ledger.inputs._full_note(self.full, note) if self.full else note,
            "desc": self.desc,
            "links": core.model._union(
                [old.id], ledger.inputs._links(state, self.a.link)
            ),
            "refs": core.model._union([], self.refs),
            "supersedes": old.id,
            **self.why,
        }
        if self.a.pin or old.extra.get("pin") is True:
            f["pin"] = True
        return f

    def receipt(self, state: core.model.State) -> None:
        """The new decision, which one it replaces, and what follows."""
        new: core.model.Entry = state[self.ids[0]]
        print(
            f"logged {new.id}: {self.title} (supersedes {self.ids[1]}; "
            f"{core.model._stage_word(new)})"
        )
        entry_ops.decisions._say_then(state, new, self.a)
        if self.full:
            print(ledger.constants.TITLE_CUT)
        entry_ops.decisions._note_replaces(state, new)


# ---- the commands -------------------------------------------------------------------

CHANGES: dict[str, type[Change]] = {
    "start": Start,
    "close": Close,
    "drop": Drop,
    "shelve": Shelve,
    "reopen": Reopen,
    "staged": Staged,
    "land": Land,
    "set": Set,
    "supersede": Supersede,
}


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of all these commands."""
    for name in CHANGES:
        p: argparse.ArgumentParser = commands.add_parser(name, parents=[common])
        if name == "supersede":
            _supersede_options(p)
            continue
        p.add_argument("ids", nargs="*" if name == "land" else "+", metavar="ID")
        if name == "start":
            _start_options(p)
        elif name in ("staged", "land"):
            _deliver_options(p, name)
        elif name == "set":
            _set_options(p)
        else:
            _settle_options(p, name)


def _start_options(p: argparse.ArgumentParser) -> None:
    """The options of rk start."""
    p.add_argument("--owner", default=None)
    p.add_argument(
        "--branch", default=None,
        help="the task branch, when it is not t/<ID>; staged and land read it",
    )
    p.add_argument("--desc", default=None, help=ledger.options.DESC_REPLACES)


def _settle_options(p: argparse.ArgumentParser, name: str) -> None:
    """The options of rk close, drop, shelve and reopen."""
    p.add_argument("--note", default=None, help=ledger.options.NOTE_REASON)
    p.add_argument("--ref", action="append", default=[])
    if name == "reopen":  # nothing ends: a --desc replaces the old one
        p.add_argument("--desc", default=None, help=ledger.options.DESC_REPLACES)
        return
    ledger.options.link(p)
    p.add_argument("--desc", default=None, help=ledger.options.DESC_NEEDED)
    if name == "close":
        _work_options(p)


def _work_options(p: argparse.ArgumentParser) -> None:
    """Which commits hold the work, and how we know it worked."""
    p.add_argument("--commit", action="append", default=[], help=ledger.options.COMMIT)
    p.add_argument(
        "--checked", default=None, metavar="TEXT", help=ledger.options.CHECKED
    )


def _deliver_options(p: argparse.ArgumentParser, name: str) -> None:
    """The options of rk staged and land."""
    p.add_argument(
        "--note", default=None,
        help="required: where the work sits (staged) or landed (land); "
        "added to the note and stored as `reason`",
    )
    p.add_argument(
        "--desc", default=None,
        help=ledger.options.DESC_NEEDED + "; stored only on an entry that has none",
    )
    p.add_argument(
        "--branch", default=None,
        help="read the files from this branch, not the recorded one or t/<ID>",
    )
    p.add_argument(
        "--base", default=None,
        help="diff against this branch (default: pm/config.json `base`, else main)",
    )
    _work_options(p)
    p.add_argument("--ref", action="append", default=[])
    if name == "land":
        p.add_argument("--stage", default=None, help="only this stage's")


def _set_options(p: argparse.ArgumentParser) -> None:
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
    p.add_argument("--desc", default=None, help=ledger.options.DESC_REPLACES)
    ledger.options.link(p)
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
    ledger.options.place(p)
    pins = p.add_mutually_exclusive_group()
    pins.add_argument(
        "--pin", dest="pin", action="store_const", const=True, default=None,
        help=ledger.options.PIN,
    )
    pins.add_argument(
        "--no-pin", dest="pin", action="store_const", const=False, help="unpin it"
    )
    p.add_argument(
        "--milestone", default=None, metavar="NAME", help=ledger.options.MILESTONE
    )
    p.add_argument(
        "--type", choices=("event", "decision"), default=None,
        help="make a decision an event or an event a decision (with --owner, --then "
        "and --because); the id stays",
    )
    p.add_argument(
        "--correction", default=None, metavar="TEXT",
        help="on a stage: a line beside its why and result, which are never changed",
    )
    ledger.options.decision(p)


def _supersede_options(p: argparse.ArgumentParser) -> None:
    """The options of rk supersede."""
    p.add_argument("id")
    p.add_argument("title")
    p.add_argument("--owner", default=None)
    p.add_argument("--note", default="")
    p.add_argument("--desc", default="", help=ledger.options.DESC_REQUIRED)
    ledger.options.link(p)
    p.add_argument("--ref", action="append", default=[])
    p.add_argument(
        "--pin",
        action="store_true",
        help=ledger.options.PIN + " (inherited from the old one)",
    )
    ledger.options.decision(p)


def run(a: argparse.Namespace) -> int:
    """The command `a.cmd`: changes all its entries in one write, or none."""
    change: Change = CHANGES[a.cmd](a)
    change.receipt(core.store.append(change.repo, change.events))
    return 0
