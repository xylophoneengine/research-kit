"""rk start, close, drop, shelve, reopen, staged, land, set, supersede, check-again.

A part of the ledger store: __init__.py lists all of them.

Every command is a class (CHANGES) with the steps of `Change` (steps.py; rk set is in
setting.py, rk check-again in again.py): it checks its options when it is made, `events`
finds the entries and turns each into its events, or refuses the whole call, and
`receipt` prints what was done.
What a command does with one entry stands in its `change`, or in `check` and `fields`
where the entry gets a status.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, git, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries, stages
from research_kit.scripts.ledger.persistence import sqlite

# ---- which command goes with which type ----------------------------------------------
NOT_FOR: dict[str, tuple[str, ...]] = {  # command: the types it refuses
    "start": ("stage", "decision", "event"),
    "staged": ("stage", "decision", "event"),
    "close": ("stage", "decision", "event"),
    "shelve": ("stage", "decision", "event"),
    "drop": ("stage",),
    "reopen": ("decision", "event"),
}
NEW_STAGE: str = "rk add stage plans a new one"


def _check_type(
    repo: Path, state: core.entry.State, e: core.entry.Entry, cmd: str
) -> None:
    """Refuses `e` when `cmd` is not for its type, with the command that is; an event
    passes in a project that declares a type of that name."""
    if e.type not in NOT_FOR[cmd]:
        return
    if e.type == "stage":
        raise ledger.errors.LedgerError(_instead_for_stage(e, cmd))
    if e.type == "decision":
        raise ledger.errors.LedgerError(
            entries.decisions.out_of_force(state, e)
            or f"{e.id} is a decision; decisions are in force when logged: "
            "supersede or drop"
        )
    if not project.config.own_event(repo):
        way: str = (
            f"rk drop {e.id} takes back one that was logged by mistake"
            if e.status == "done"
            else f"it is {e.status}, rk add event logs it again"
        )
        raise ledger.errors.LedgerError(
            f"{e.id} is an event: it has happened, there is nothing to {cmd}; {way}"
        )


def _instead_for_stage(e: core.entry.Entry, cmd: str) -> str:
    """The refusal of `cmd` for stage `e`: the command that does it for a stage."""
    if e.status == "open":
        way: str = (
            "it stays open until stage-close" if cmd == "start" else "use stage-close"
        )
        return f"{e.id} is a stage: {way}"
    if e.status == "done":
        way = f"rk reopen {e.id} --note ... opens it again"
    elif e.status == "dropped":
        way = NEW_STAGE
    elif cmd in ("start", "staged"):
        way = _opens_with(e) or NEW_STAGE
    elif e.status == "planned":
        way = f"use rk set {e.id} --status shelved|dropped --note ..."
    else:
        back: str = "" if core.entry.is_imported(e) else " (or --status planned)"
        way = f"use rk set {e.id} --status dropped --note ...{back}"
    return f"{e.id} is a {e.status} stage: {way}"


def _opens_with(e: core.entry.Entry) -> str:
    """The commands that open the planned or shelved stage `e`, '' when none does: an
    imported one is not planned again."""
    if core.entry.is_imported(e):
        return ""
    return {
        "planned": f"rk stage-open {e.id}",
        "shelved": f"rk set {e.id} --status planned, then rk stage-open {e.id}",
    }.get(e.status, "")


# ---- rk start, and the start that a brief makes --------------------------------------
def begun(
    who: str, e: core.entry.Entry, new: core.entry.Fields
) -> tuple[core.change.Event, str]:
    """The event that starts `e` and gives it `new`, and the line that says so."""
    f: core.entry.Fields = {"status": "running", **new}
    event: core.change.Event = project.session.make_event(who, "set", e.id, f)
    return event, f"started {e.id}: {e.title}"


def start(
    who: str, state: core.entry.State, tasks: list[core.entry.Entry]
) -> tuple[list[core.change.Event], list[str]]:
    """The events that start `tasks` and move the debts they repair, and the lines of
    the receipt. Whether they may start is check_startable's to say, before."""
    debts: entries.repairs.Debts = entries.repairs.Debts(who)
    begins: list[tuple[core.change.Event, str]] = [begun(who, e, {}) for e in tasks]
    events: list[core.change.Event] = debts.follow(state, [ev for ev, _ in begins])
    lines: list[str] = [
        x for e, (_, line) in zip(tasks, begins) for x in (line, *debts.lines(e.id))
    ]
    return events, lines


class Start(entries.steps.Change):
    """Work on an entry begins; one that runs already takes a new branch or desc."""

    one_entry = ("branch", "desc")

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses a name that is none for an owner or a branch, and an empty desc."""
        super().__init__(a)
        self.new: core.entry.Fields = {}  # what the entry gets
        if a.owner is not None:
            self.new["owner"] = entry_types.naming.valid_name(a.owner, "--owner")
        if a.branch is not None:
            if not ledger.constants.GITNAME_RE.match(a.branch):
                raise ledger.errors.LedgerError(
                    f"--branch {a.branch}: not a branch name"
                )
            self.new["branch"] = a.branch
        if a.desc is not None:
            entries.steps.check_desc(a.desc)
            self.new["desc"] = arguments.checks.desc_of(a)

    def change(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> list[core.entry.Fields]:
        """Refuses a type that is not started, an ended entry and one whose stage is
        not open."""
        _check_type(self.repo, state, e, self.a.cmd)
        if e.status == "running":
            return self._again(e)
        if e.status not in ("open", "staged"):  # staged: more work, a fix round
            raise ledger.errors.LedgerError(f"{e.id} is {e.status}: use reopen first")
        # first: its text names stage-open
        entry_types.stage.check_startable(state, e)
        event, line = begun(self.who, e, self.new)
        self.said.append(line)
        return [event]

    def _again(self, e: core.entry.Entry) -> list[core.entry.Fields]:
        """The events of an entry that runs already: its new branch and desc, but never
        another owner."""
        more: core.entry.Fields = {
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

    def receipt(self, state: core.entry.State) -> None:
        """One line per entry, and how its work ends."""
        for i, line in zip(self.ids, self.said):  # `change` said one of each
            print(line)
            self.debts.say(i)
        if any(x.startswith("started ") for x in self.said):
            print(  # stderr: the receipts stay pinned
                "note: running ends with rk staged, then rk land (work on a branch), "
                "or rk close (landed, or no branch); staged and close need --desc",
                file=sys.stderr,
            )


# ---- an entry gets a status, with a note that says why ------------------------------
class Move(entries.steps.Change):
    """The commands that give one certain status and need --note."""

    status: str = ""  # the one it gives
    verb: str = ""  # how the receipt says it

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses a ref to no file and a text that is a placeholder. A missing note is
        refused later, together with what the entries lack."""
        super().__init__(a)
        self.bad += arguments.checks.refusal(lambda: arguments.checks.need_note(a))
        self.note: str = (a.note or "").strip()
        self.refs: list[str] = arguments.refs.check_refs(self.repo, a.ref)
        self.values.ref = self.refs
        self.desc: str = arguments.checks.desc_of(a)
        self.checked: str = arguments.checks.checked_of(a)

    def change(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> list[core.entry.Fields]:
        """One event, when `check` lets the entry pass."""
        self.check(state, e)
        return [self.typed_event(state, e, self.fields(state, e))]

    def check(self, state: core.entry.State, e: core.entry.Entry) -> None:
        """Refuses an entry that cannot get this status."""
        raise NotImplementedError

    def fields(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """The status and why the entry has it."""
        return {
            "status": self.status,
            "note": arguments.checks.note_plus(e.note, self.note),
            "reason": self.note,  # of this status; the next one replaces it
        }

    def proof(self, e: core.entry.Entry) -> str:
        """How we know that it worked, stored also when it is empty (`proof` in
        core/entry_types/status.py); a staged entry keeps what staged stored."""
        return self.checked or (
            entry_types.status.proof(e) if e.status == "staged" else ""
        )

    def receipt(self, state: core.entry.State) -> None:
        """One line per entry."""
        for e in (state[i] for i in self.ids):
            print(
                f"{self.verb} {e.id}: {core.entry.cut_note(self.note)}"
                f"{entries.steps.in_stage(e)}{entry_types.status.unproved(e)}"
            )
            self.debts.say(e.id)


def _say_keeps_desc(eid: str) -> None:
    """The note that a shared --desc did not replace the one of this entry."""
    print(f"note: {eid} keeps its desc; rk set {eid} --desc replaces it",
          file=sys.stderr)


# ---- rk close, drop, shelve, reopen -------------------------------------------------
class Settle(Move):
    """An entry ends, or an ended one comes back."""

    def check(self, state: core.entry.State, e: core.entry.Entry) -> None:
        """Refuses a type and a status the command is not for, and an entry that would
        end without a text for people."""
        _check_type(self.repo, state, e, self.a.cmd)
        if e.status not in self.allowed(e):
            raise ledger.errors.LedgerError(
                f"cannot {self.a.cmd} {e.id}: it is {e.status}{self.way_out(e)}"
            )
        if self.needs_desc(e):
            arguments.checks.need_desc(self.a.cmd, e, self.desc)

    def allowed(self, e: core.entry.Entry) -> tuple[str, ...]:
        """The statuses it takes `e` out of."""
        return ledger.constants.OPEN_STATUSES

    def way_out(self, e: core.entry.Entry) -> str:
        """What else helps an entry with another status; the end of the refusal."""
        return ""

    def needs_desc(self, e: core.entry.Entry) -> bool:
        """Whether `e` must have a text for people afterwards."""
        return True

    def fields(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """Also the desc, refs and links that were given. A desc for several entries
        fills the empty ones and replaces none."""
        f: core.entry.Fields = super().fields(state, e)
        if self.desc and (len(self.ids) == 1 or not e.desc):
            f["desc"] = self.desc
        f.update(self.work(state, e))
        if self.refs:
            f["refs"] = core.entry.union(e.refs, self.refs)
        links: list[str] = (
            arguments.checks.real_links(state, self.a.link)
            if self.given("link")
            else []
        )
        if links:
            f["links"] = core.entry.union(e.links, links)
        return f

    def work(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """What is recorded of the work that was done."""
        return {}

    def receipt(self, state: core.entry.State) -> None:
        """Also the claim of a reopened stage, and who kept its own desc."""
        super().receipt(state)
        arguments.checks.say(self.said)
        for i in self.ids:
            if self.desc and state[i].desc != self.desc:
                _say_keeps_desc(i)


class Close(Settle):
    """The work is done and needs no landing."""

    status = "done"
    verb = "closed"
    one_entry = ("desc", "commit")

    def own_values(self) -> list[str]:
        """A --desc without text counts as none."""
        return [x for x in super().own_values() if x != "--desc" or self.desc]

    def work(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """How we know it worked, and the files of its commits."""
        return {
            "checked": self.proof(e),
            **git.reading.trace_fields(self.repo, state, e, self.values.commit),
        }

    def receipt(self, state: core.entry.State) -> None:
        """Also what is left to do with the file of a handoff, and a warning for work
        that is on no base or not committed."""
        super().receipt(state)
        for i in self.ids:
            self._say_file(state[i])
            if not self.a.commit:  # close reads no branch: say so when one has work
                git.reading.warn_unmerged(self.repo, state, state[i])
            git.reading.warn_uncommitted(self.repo, state[i])

    def _say_file(self, e: core.entry.Entry) -> None:
        """Names each file of handoff `e` that still lies among the open ones, and the
        next step."""
        for ref in e.refs if e.type == "handoff" else ():
            name: str = ref.removeprefix("pm/handoffs/open/")
            if name != ref and arguments.refs.exists(self.repo / ref):
                new: str = f"pm/handoffs/done/{name}"
                print(f"  its file still lies among the open ones; next: move {ref} to "
                      f"{new}, then rk reref {ref} {new}")


class Drop(Settle):
    """It will not be done, or it was logged by mistake."""

    status = "dropped"
    verb = "dropped"

    def _has_happened(self, e: core.entry.Entry) -> bool:
        """Whether `e` is an event of rk's own, not of a type the project declares."""
        return e.type == "event" and not project.config.own_event(self.repo)

    def allowed(self, e: core.entry.Entry) -> tuple[str, ...]:
        """Also a shelved entry, and a decision or an event, which are never open."""
        ended: bool = e.type == "decision" or self._has_happened(e)
        return (
            *ledger.constants.OPEN_STATUSES, "shelved", *(("done",) if ended else ())
        )

    def needs_desc(self, e: core.entry.Entry) -> bool:
        """An event is logged without one."""
        return not self._has_happened(e)

    def receipt(self, state: core.entry.State) -> None:
        """Also that a correction of the user left their list."""
        super().receipt(state)
        for e in filter(entry_types.corrections.marked, (state[i] for i in self.ids)):
            print(entry_types.corrections.taken_off(
                e, "rk add decision again, then rk pin D-<n> --correction"
            ))


class Shelve(Settle):
    """Known, but not planned now."""

    status = "shelved"
    verb = "shelved"


class Reopen(Settle):
    """An ended or running entry is open again; the session claims a stage."""

    status = "open"
    verb = "reopened"

    def events(self, state: core.entry.State) -> list[core.entry.Fields]:
        """Also the claim of a reopened stage; of several, the last one named."""
        events: list[core.entry.Fields] = super().events(state)
        found_stages: list[str] = [i for i in self.ids if state[i].type == "stage"]
        if found_stages:
            events += entries.steps.claim_event(
                self.who, state, found_stages[-1], self.said
            )
        return events

    def check(self, state: core.entry.State, e: core.entry.Entry) -> None:
        """Refuses also what would be open in a closed stage, and a stage that has no
        folder for its record."""
        super().check(state, e)
        self._check_home(state, e)
        if e.type == "stage":
            self._check_folder(e)

    def allowed(self, e: core.entry.Entry) -> tuple[str, ...]:
        """A stage only when it is closed; any other entry unless it is open."""
        if e.type == "stage":
            return ("done",)
        return ("done", "dropped", "shelved", "staged", "running")  # DB-127

    def way_out(self, e: core.entry.Entry) -> str:
        """The commands that open a planned or shelved stage."""
        way: str = _opens_with(e) if e.type == "stage" else ""
        return f": {way}" if way else ""

    def needs_desc(self, e: core.entry.Entry) -> bool:
        """It does not end."""
        return False

    def _check_home(self, state: core.entry.State, e: core.entry.Entry) -> None:
        """Refuses `e` when its stage is closed and does not reopen in this call."""
        home: core.entry.Entry | None = state.get(e.stage) if e.stage else None
        closed: bool = home is not None and home.status == "done"
        if closed and e.stage in self.ids:  # DB-103 m4: it reopens here too
            return
        both: str = (  # D-207: a closed stage reopens in the same call
            f", or reopen its stage with it: rk reopen {e.stage} {e.id}"
            if closed and home is not None and home.type == "stage"
            else ""
        )
        entry_types.stage.check_open(
            state, e.stage, e.type, "open",
            f"re-stage it first: set {e.id} --stage S-<x>{both}",
        )

    def _check_folder(self, e: core.entry.Entry) -> None:
        """Refuses stage `e` when it has no folder, or a title that can be none."""
        if e.title in (".", "..") or not ledger.constants.NAME_RE.match(e.title):
            raise ledger.errors.LedgerError(
                f"cannot reopen {e.id}: its title '{e.title}' is no folder "
                "name, so it can have no stage record (an imported stage); add "
                "a new stage"
            )
        folder: Path | None = stages.record.folder_of(self.repo, e)
        if folder is None or not folder.is_dir():
            raise ledger.errors.LedgerError(
                f"cannot reopen {e.id}: no folder {entry_types.stage.stage_dir(e)} (an "
                "imported or folderless stage); restore it or add a new stage"
            )

    def fields(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """A stage loses the check of its result: it needs a new one to close."""
        f: core.entry.Fields = super().fields(state, e)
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

    def events(self, state: core.entry.State) -> list[core.entry.Fields]:
        """One event per entry; refuses also options that go with one entry only."""
        self.ids, bad = self.find(state)
        arguments.checks.all_or_none(
            self.ids, lambda i: self.check(state, state[i]), [*self.bad, *bad]
        )
        listed: list[core.entry.Entry] = [state[i] for i in self.ids]
        if (self.a.branch or self.a.commit) and len(listed) != 1:
            raise ledger.errors.LedgerError(
                "--branch and --commit name the work of one entry: "
                f"{ledger.constants.ONCE}"
            )
        if self.desc and len(listed) > 1 and any(not e.desc for e in listed):
            # one text, not on several entries
            raise ledger.errors.LedgerError(ledger.constants.ONE_ID["--desc"])
        for e in listed:
            if self.desc and e.desc and self.desc != e.desc:
                _say_keeps_desc(e.id)
        return [self.typed_event(state, e, self.fields(state, e)) for e in listed]

    def find(self, state: core.entry.State) -> tuple[list[str], list[str]]:
        """The ids of the entries, and a refusal for every name that is none."""
        return arguments.checks.real_ids(state, self.a.ids)

    def fields(
        self, state: core.entry.State, e: core.entry.Entry
    ) -> core.entry.Fields:
        """Also how we know it worked, the files, the refs, and the desc of an entry
        that has none (rk set --desc replaces one)."""
        f: core.entry.Fields = {
            **super().fields(state, e), "checked": self.proof(e)
        }
        if self.desc and not e.desc:
            f["desc"] = self.desc
        f.update(
            git.reading.trace_fields(self.repo, state, e, self.a.commit)
            if self.a.commit
            else git.reading.branch_fields(
                self.repo, state, e, self.a.branch, self.a.base,
                staging=self.status == "staged",
            )
        )
        if self.refs:
            f["refs"] = core.entry.union(e.refs, self.refs)
        return f


class Staged(Deliver):
    """Open or running -> staged: the work is done, not landed (D-49, D-50)."""

    status = "staged"
    verb = "staged"

    def check(self, state: core.entry.State, e: core.entry.Entry) -> None:
        """Refuses a type that is not delivered, an ended entry, one whose stage is not
        open and one without a text for people."""
        _check_type(self.repo, state, e, self.a.cmd)
        if e.status not in ("open", "running"):
            raise ledger.errors.LedgerError(f"cannot stage {e.id}: it is {e.status}")
        self._check_home(state, e)
        entry_types.stage.check_open(
            state, e.stage, e.type, "staged", "pick an open stage"
        )
        arguments.checks.need_desc(self.a.cmd, e, self.desc)

    def _check_home(self, state: core.entry.State, e: core.entry.Entry) -> None:
        """Refuses work in a planned or shelved stage, with the way to open it."""
        home: core.entry.Entry | None = state.get(e.stage) if e.stage else None
        if home is None or home.status not in ("planned", "shelved"):
            return
        way: str = f"rk set {home.id} --status planned, then rk stage-open {home.id}"
        if home.status == "planned":
            way = f"rk stage-open {home.id}"
        elif core.entry.is_imported(home):
            way = f"re-stage it: rk set {e.id} --stage S-<x>"
        raise ledger.errors.LedgerError(
            f"cannot stage {e.id}: its stage {home.id} is {home.status} (work "
            f"runs only in an open stage): {way}"
        )


class Land(Deliver):
    """Staged -> done: the entries named, or all of one stage (D-51)."""

    status = "done"
    verb = "landed"
    stage: str = ""  # only entries of this stage
    left: tuple[str, ...] = ()  # the debts that a bare land leaves out

    def find(self, state: core.entry.State) -> tuple[list[str], list[str]]:
        """Without a name every staged entry of the stage (`_bare_land`)."""
        if self.a.stage:
            self.stage = entry_types.naming.resolve(state, self.a.stage, stage=True)
        ids, bad = super().find(state)
        if not ids and not bad:
            ids, left = _bare_land(state, self.stage)
            self.left = tuple(left)
        return ids, bad

    def check(self, state: core.entry.State, e: core.entry.Entry) -> None:
        """Refuses what is not staged, is in another stage or has no text for people."""
        if e.status != "staged":
            raise ledger.errors.LedgerError(
                f"cannot land {e.id}: it is {e.status}, not staged"
            )
        if self.stage and e.stage != self.stage:
            raise ledger.errors.LedgerError(
                f"cannot land {e.id}: it is in {e.stage or 'no stage'}, not "
                f"{self.stage}"
            )
        arguments.checks.need_desc(self.a.cmd, e, self.desc)

    def receipt(self, state: core.entry.State) -> None:
        """Says so when there was nothing to land, and for which tasks a debt that was
        left out waits, unless the line behind a task said it."""
        super().receipt(state)
        if not self.ids:
            print("landed 0")
        theirs: dict[str, list[core.entry.Entry]] = entry_types.status.repairers(
            state, list(self.left)
        )
        for i in self.left:
            if not any(t.id in self.ids for t in theirs[i]):
                print(entries.repairs.waits(state[i], theirs[i]))


def _bare_land(state: core.entry.State, sid: str) -> tuple[list[str], list[str]]:
    """The staged entries a `land` without ids lands (D-240): those of stage
    `sid` (--stage), else of the stage the calling session claims, else of the
    single open stage. Without such a stage it refuses and lists every staged
    id per stage, unless nothing is staged (landed 0). A debt that waits for its
    tasks is left out: it lands with the last of them, here or later. The second list
    has those debts, without a stage all of them."""
    # leaves out finished entries: a staged one is shown
    every: list[core.entry.Entry] = sorted(
        (
            e for e in sqlite.book.some(state, sqlite.book.SHOWN).values()
            if e.status == "staged"
        ),
        key=lambda x: x.lines[0],
    )
    theirs: dict[str, list[core.entry.Entry]] = entry_types.status.repairers(
        state, [e.id for e in every]
    )
    waiting: set[str] = {
        i for i, tasks in theirs.items() if entry_types.status.repaired(tasks) != "done"
    }
    staged: list[core.entry.Entry] = [e for e in every if e.id not in waiting]
    scope: str = sid or arguments.checks.default_stage(state, "task", False)
    if scope or not staged:
        left: list[str] = [
            e.id for e in every if e.id in waiting and scope in ("", e.stage)
        ]
        return [e.id for e in staged if e.stage == scope], left
    who: str = (
        "this session claims no stage" if project.session.session_id()
        else f"no session id ({ledger.constants.SID_NAMES} unset)"
    )
    k: int = len(entry_types.stage.stages(state, "open"))
    opens: str = "no stage is open" if not k else f"{k} stages are open"
    by: dict[str, list[str]] = {}
    for e in staged:
        by.setdefault(e.stage, []).append(e.id)
    parts: str = "; ".join(
        f"{s or 'no stage'}: {', '.join(ids)}" for s, ids in by.items()
    )
    raise ledger.errors.LedgerError(
        "a bare land lands the staged entries of this session's stage only: "
        f"{who} and {opens}; staged: {parts}; name them (rk land ID... --note T) "
        "or pass --stage S-<n>"
    )


# ---- rk supersede -------------------------------------------------------------------
class Supersede(entries.steps.Change):
    """A new decision takes the place of one in force."""

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses what rk add refuses of a decision."""
        super().__init__(a)
        self.new: arguments.request.NewEntry = arguments.request.NewEntry(
            "decision", a.title, owner=a.owner, note=a.note, desc=a.desc, link=a.link,
            ref=arguments.refs.check_refs(self.repo, a.ref), pin=a.pin, then=a.then,
            then_task=a.then_task, because=a.because, rejected=a.rejected,
            rests_on=a.rests_on,
        )
        self.clean, self.kind = entries.add.check(
            self.new, ledger.constants.BUILTIN_TYPES, ""
        )
        if a.carries_on is not None:
            entries.rests_on.check_who(
                self.who, f"whether the new decision only carries {a.id} on"
            )
            self.values.carries_on = arguments.checks.one_line(
                a.carries_on, "--carries-on"
            )
        self.taken: list[str] = []  # of the old basis: what the new one rests on too
        self.left: list[str] = []  # and what it does not

    def events(self, state: core.entry.State) -> list[core.entry.Fields]:
        """The new decision, the end of the old one, the tasks that follow; refuses an
        entry that is no decision in force."""
        old: core.entry.Entry = arguments.checks.entry_of(state, self.a.id)
        if old.type != "decision":
            raise ledger.errors.LedgerError(
                f"{old.id} is {entry_types.naming.with_article(old.type)}, not a "
                "decision"
            )
        if why := entries.decisions.out_of_force(state, old):
            raise ledger.errors.LedgerError(why)
        given: list[str] = entries.rests_on.named(state, self.a.rests_on)
        if old.id in given:
            raise ledger.errors.LedgerError(
                f"--rests-on {old.id}: the new decision replaces it; what only carries "
                "it on says --carries-on"
            )
        new: arguments.request.NewEntry = replace(
            self.clean, link=[old.id, *self.clean.link]
        )
        eid, f = entries.add.build(
            new, self.kind, state, ledger.constants.BUILTIN_TYPES["decision"]
        )
        f["supersedes"] = old.id
        if self.values.carries_on is not None:
            f["carries_on"] = self.values.carries_on
        if old.extra.get("pin") is True:
            f["pin"] = True
        self._basis(state, old, given, f)
        tasks: list[core.entry.Fields] = entries.decisions.then_fields(
            state, self.who, self.new, eid, f
        )
        self.ids = [eid, old.id]
        return [
            project.session.make_event(self.who, "add", eid, f),
            self.event(old, {"status": "superseded", "superseded_by": eid}),
            *tasks,
        ]

    def _basis(
        self, state: core.entry.State, old: core.entry.Entry, given: list[str],
        f: core.entry.Fields,
    ) -> None:
        """Puts into `f` what the new decision rests on: what --rests-on names
        (`given`), else what `old` rests on and still counts. What only carries `old` on
        carries its open marks on too: the question stays until the user answers it."""
        waiting: list[str] = (
            [] if self.a.carries_on is None else entry_types.basis.gone(state, old)
        )
        for i in entry_types.basis.rests_on(old):
            if i in given or i not in state or state[i].type != "decision":
                continue
            takes: bool = i in waiting or (
                not given and entry_types.basis.counts(state, i)
            )
            (self.taken if takes else self.left).append(i)
        entries.rests_on.put(state, [*given, *self.taken], f, [])

    def receipt(self, state: core.entry.State) -> None:
        """The new decision, which one it replaces, and what follows; the new one is not
        on the list of the user's corrections when the old one was."""
        new, old = (state[i] for i in self.ids)
        print(
            f"logged {new.id}: {new.title} (supersedes {old.id}; "
            f"{entry_types.stage.stage_word(new)})"
        )
        if entry_types.corrections.marked(old):
            print(
                entry_types.corrections.taken_off(old, f"rk pin {new.id} --correction")
            )
        self._say_basis(old)
        entries.rests_on.say_new(state, new)
        entries.add.hints(new, state, self.new)

    def _say_basis(self, old: core.entry.Entry) -> None:
        """One line on what the new decision took over of the basis of `old`, and what
        it did not, each with the command that corrects it."""
        said: list[str] = []
        fix: str = f"(wrong? rk set {self.ids[0]}"
        if self.taken:
            said.append(
                f"rests on {', '.join(self.taken)}, as {old.id} did {fix} "
                "--rests-on-drop D-n)"
            )
        if self.left:
            ids: str = ",".join(self.left)
            said.append(f"not on {ids}, as {old.id} did {fix} --rests-on {ids})")
        if said:
            print(f"  {'; '.join(said)}")
