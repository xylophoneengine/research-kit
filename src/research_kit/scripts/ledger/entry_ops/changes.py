"""rk start, close, drop, shelve, reopen, staged, land, set, supersede: change entries.

A part of the ledger store: __init__.py lists all of them.

Every command is a class (CHANGES) with the steps of `Change` (steps.py; rk set is in
setting.py): it checks its options when it is made, `events` finds the entries and turns
each into its events, or refuses the whole call, and `receipt` prints what was done.
What a command does with one entry stands in its `change`, or in `check` and `fields`
where the entry gets a status.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, entry_ops, git, stage_ops

# ---- rk start -----------------------------------------------------------------------


class Start(entry_ops.steps.Change):
    """Work on an entry begins; one that runs already takes a new branch or desc."""

    one_entry = ("branch", "desc")

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses a name that is none for an owner or a branch, and an empty desc."""
        super().__init__(a)
        self.new: entry_ops.steps.Fields = {}  # what the entry gets
        if a.owner is not None:
            self.new["owner"] = core.model.valid_name(a.owner, "--owner")
        if a.branch is not None:
            if not ledger.constants.GITNAME_RE.match(a.branch):
                raise core.model.LedgerError(f"--branch {a.branch}: not a branch name")
            self.new["branch"] = a.branch
        if a.desc is not None:
            entry_ops.steps.check_desc(a.desc)
            self.new["desc"] = ledger.inputs.desc_of(a)

    def change(
        self, state: core.model.State, e: core.model.Entry
    ) -> list[entry_ops.steps.Fields]:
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
        core.stage.check_startable(state, e)
        core.stage.check_open(
            state, e.stage, e.type, "running",
            f"re-stage it first: set {e.id} --stage S-<x>",
        )
        self.said.append(f"started {e.id}: {e.title}")
        return [self.event(e, {"status": "running", **self.new})]

    def _again(self, e: core.model.Entry) -> list[entry_ops.steps.Fields]:
        """The events of an entry that runs already: its new branch and desc, but never
        another owner."""
        more: entry_ops.steps.Fields = {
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


class Move(entry_ops.steps.Change):
    """The commands that give one certain status and need --note."""

    status: str = ""  # the one it gives
    verb: str = ""  # how the receipt says it

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses a missing note, a ref to no file and a text that is a placeholder."""
        super().__init__(a)
        self.note: str = ledger.inputs.need_note(a)
        self.refs: list[str] = git.files.check_refs(self.repo, a.ref)
        self.desc: str = ledger.inputs.desc_of(a)
        self.checked: str = ledger.inputs.checked_of(a)

    def change(
        self, state: core.model.State, e: core.model.Entry
    ) -> list[entry_ops.steps.Fields]:
        """One event, when `check` lets the entry pass."""
        self.check(state, e)
        return [self.event(e, self.fields(state, e))]

    def check(self, state: core.model.State, e: core.model.Entry) -> None:
        """Refuses an entry that cannot get this status."""
        raise NotImplementedError

    def fields(
        self, state: core.model.State, e: core.model.Entry
    ) -> entry_ops.steps.Fields:
        """The status and why the entry has it."""
        return {
            "status": self.status,
            "note": ledger.inputs.note_plus(e.note, self.note),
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
                f"{self.verb} {e.id}: {core.model.cut_note(self.note)}"
                f"{entry_ops.add.in_stage(e)}{core.status.unproved(e)}"
            )
            self.debts.say(e.id)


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
            ledger.inputs.need_desc(self.a.cmd, e, self.desc)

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

    def fields(
        self, state: core.model.State, e: core.model.Entry
    ) -> entry_ops.steps.Fields:
        """Also the desc, refs and links that were given. A desc for several entries
        fills the empty ones and replaces none."""
        f: entry_ops.steps.Fields = super().fields(state, e)
        if self.desc and (len(self.ids) == 1 or not e.desc):
            f["desc"] = self.desc
        f.update(self.work(state, e))
        if self.refs:
            f["refs"] = core.model.union(e.refs, self.refs)
        links: list[str] = (
            ledger.inputs.real_links(state, self.a.link) if self.given("link") else []
        )
        if links:
            f["links"] = core.model.union(e.links, links)
        return f

    def work(
        self, state: core.model.State, e: core.model.Entry
    ) -> entry_ops.steps.Fields:
        """What is recorded of the work that was done."""
        return {}

    def receipt(self, state: core.model.State) -> None:
        """Also the claim of a reopened stage, and who kept its own desc."""
        super().receipt(state)
        ledger.inputs.say(self.said)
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
        back: str = "" if core.model.is_imported(e) else " (or --status planned)"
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

    def own_values(self) -> list[str]:
        """A --desc without text counts as none."""
        return [x for x in super().own_values() if x != "--desc" or self.desc]

    def work(
        self, state: core.model.State, e: core.model.Entry
    ) -> entry_ops.steps.Fields:
        """How we know it worked, and the files of its commits."""
        return {
            "checked": self.proof(e),
            **git.reading.trace_fields(self.repo, state, e, self.values.commit),
        }

    def receipt(self, state: core.model.State) -> None:
        """Also a warning for work that is on no base or not committed."""
        super().receipt(state)
        for i in self.ids:
            if not self.a.commit:  # close reads no branch: say so when one has work
                git.reading.warn_unmerged(self.repo, state, state[i])
            git.reading.warn_uncommitted(self.repo, state[i])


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

    def receipt(self, state: core.model.State) -> None:
        """Also that a correction of the user left their list."""
        super().receipt(state)
        for e in filter(core.corrections.marked, (state[i] for i in self.ids)):
            print(core.corrections.taken_off(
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
    refused = ("decision", "event")

    def events(self, state: core.model.State) -> list[entry_ops.steps.Fields]:
        """Also the claim of a reopened stage; of several, the last one named."""
        events: list[entry_ops.steps.Fields] = super().events(state)
        stages: list[str] = [i for i in self.ids if state[i].type == "stage"]
        if stages:
            events += core.model.claim_event(self.who, state, stages[-1], self.said)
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
        if e.type != "stage" or core.model.is_imported(e):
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
        core.stage.check_open(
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
        folder: Path | None = stage_ops.record.folder_of(self.repo, e)
        if folder is None or not folder.is_dir():
            raise core.model.LedgerError(
                f"cannot reopen {e.id}: no folder {core.model.stage_dir(e)} (an "
                "imported or folderless stage); restore it or add a new stage"
            )

    def fields(
        self, state: core.model.State, e: core.model.Entry
    ) -> entry_ops.steps.Fields:
        """A stage loses the check of its result: it needs a new one to close."""
        f: entry_ops.steps.Fields = super().fields(state, e)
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

    def events(self, state: core.model.State) -> list[entry_ops.steps.Fields]:
        """One event per entry; refuses also options that go with one entry only."""
        self.ids, bad = self.find(state)
        ledger.inputs.all_or_none(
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
        return ledger.inputs.real_ids(state, self.a.ids)

    def fields(
        self, state: core.model.State, e: core.model.Entry
    ) -> entry_ops.steps.Fields:
        """Also how we know it worked, the files, the refs, and the desc of an entry
        that has none (rk set --desc replaces one)."""
        f: entry_ops.steps.Fields = {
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
            f["refs"] = core.model.union(e.refs, self.refs)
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
        core.stage.check_open(
            state, e.stage, e.type, "staged", "pick an open stage"
        )
        ledger.inputs.need_desc(self.a.cmd, e, self.desc)

    def _check_home(self, state: core.model.State, e: core.model.Entry) -> None:
        """Refuses work in a planned or shelved stage, with the way to open it."""
        home: core.model.Entry | None = state.get(e.stage) if e.stage else None
        if home is None or home.status not in ("planned", "shelved"):
            return
        way: str = f"rk set {home.id} --status planned, then rk stage-open {home.id}"
        if home.status == "planned":
            way = f"rk stage-open {home.id}"
        elif core.model.is_imported(home):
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
    left: tuple[str, ...] = ()  # the debts that a bare land leaves out

    def find(self, state: core.model.State) -> tuple[list[str], list[str]]:
        """Without a name every staged entry of the stage (`_bare_land`)."""
        if self.a.stage:
            self.stage = core.model.resolve(state, self.a.stage, stage=True)
        ids, bad = super().find(state)
        if not ids and not bad:
            ids, left = _bare_land(state, self.stage)
            self.left = tuple(left)
        return ids, bad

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
        ledger.inputs.need_desc(self.a.cmd, e, self.desc)

    def receipt(self, state: core.model.State) -> None:
        """Says so when there was nothing to land, and for which tasks a debt that was
        left out waits, unless the line behind a task said it."""
        super().receipt(state)
        if not self.ids:
            print("landed 0")
        theirs: dict[str, list[core.model.Entry]] = core.status.repairers(state)
        for i in self.left:
            if not any(t.id in self.ids for t in theirs[i]):
                print(entry_ops.repairs.waits(state[i], theirs[i]))


def _bare_land(state: core.model.State, sid: str) -> tuple[list[str], list[str]]:
    """The staged entries a `land` without ids lands (D-240): those of stage
    `sid` (--stage), else of the stage the calling session claims, else of the
    single open stage. Without such a stage it refuses and lists every staged
    id per stage, unless nothing is staged (landed 0). A debt that waits for its
    tasks is left out: it lands with the last of them, here or later. The second list
    has those debts, without a stage all of them."""
    theirs: dict[str, list[core.model.Entry]] = core.status.repairers(state)
    waiting: set[str] = {
        i for i, tasks in theirs.items() if core.status.repaired(tasks) != "done"
    }
    every: list[core.model.Entry] = sorted(
        (e for e in state.values() if e.status == "staged"), key=lambda x: x.lines[0]
    )
    staged: list[core.model.Entry] = [e for e in every if e.id not in waiting]
    scope: str = sid or ledger.inputs.default_stage(state, "task", False)
    if scope or not staged:
        left: list[str] = [
            e.id for e in every if e.id in waiting and scope in ("", e.stage)
        ]
        return [e.id for e in staged if e.stage == scope], left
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


# ---- rk supersede -------------------------------------------------------------------


class Supersede(entry_ops.steps.Change):
    """A new decision takes the place of one in force."""

    def __init__(self, a: argparse.Namespace) -> None:
        """Refuses what rk add refuses of a decision: no owner, desc or reasons."""
        super().__init__(a)
        self.title, self.full = ledger.inputs.cut_title(a.title)  # D-549
        if a.owner is None:
            raise core.model.LedgerError(
                "supersede needs --owner (who decided: user, lead or a teammate name)"
            )
        self.owner: str = core.model.valid_name(a.owner, "--owner")
        self.desc: str = ledger.inputs.desc_of(a)
        if not self.desc:
            raise core.model.LedgerError(ledger.constants.NO_DESC)
        self.why: entry_ops.steps.Fields = entry_ops.decisions.why_fields(
            a, "supersede"
        )
        self.refs: list[str] = git.files.check_refs(self.repo, a.ref)

    def events(self, state: core.model.State) -> list[entry_ops.steps.Fields]:
        """The new decision, the end of the old one, the tasks that follow; refuses an
        entry that is no decision in force."""
        old: core.model.Entry = ledger.inputs.entry_of(state, self.a.id)
        if old.type != "decision":
            raise core.model.LedgerError(
                f"{old.id} is {core.model.with_article(old.type)}, not a decision"
            )
        if old.status != "done":
            raise core.model.LedgerError(f"{old.id} is {old.status}, not in force")
        f: entry_ops.steps.Fields = self._fields(state, old)
        eid: str = core.model.next_id(
            state, ledger.constants.BUILTIN_TYPES["decision"]
        )
        tasks: list[entry_ops.steps.Fields] = entry_ops.decisions.then_fields(
            state, self.who, self.a, eid, f
        )
        self.ids = [eid, old.id]
        return [
            core.model.make_event(self.who, "add", eid, f),
            self.event(old, {"status": "superseded", "superseded_by": eid}),
            *tasks,
        ]

    def _fields(
        self, state: core.model.State, old: core.model.Entry
    ) -> entry_ops.steps.Fields:
        """The new decision; it inherits the pin of `old`."""
        note: str = self.a.note or ""
        f: entry_ops.steps.Fields = {
            "type": "decision",
            "title": self.title,
            "status": "done",
            "owner": self.owner,
            "stage": ledger.inputs.default_stage(state, "decision", False),
            "note": ledger.inputs.full_note(self.full, note) if self.full else note,
            "desc": self.desc,
            "links": core.model.union(
                [old.id], ledger.inputs.real_links(state, self.a.link)
            ),
            "refs": core.model.union([], self.refs),
            "supersedes": old.id,
            **self.why,
        }
        if self.a.pin or old.extra.get("pin") is True:
            f["pin"] = True
        return f

    def receipt(self, state: core.model.State) -> None:
        """The new decision, which one it replaces, and what follows; the new one is not
        on the list of the user's corrections when the old one was."""
        new, old = (state[i] for i in self.ids)
        print(
            f"logged {new.id}: {self.title} (supersedes {old.id}; "
            f"{core.model.stage_word(new)})"
        )
        if core.corrections.marked(old):
            print(core.corrections.taken_off(old, f"rk pin {new.id} --correction"))
        entry_ops.decisions.say_then(state, new, self.a)
        if self.full:
            print(ledger.constants.TITLE_CUT)
        entry_ops.decisions.note_replaces(state, new)


# ---- the commands -------------------------------------------------------------------

CHANGES: dict[str, type[entry_ops.steps.Change]] = {
    "start": Start,
    "close": Close,
    "drop": Drop,
    "shelve": Shelve,
    "reopen": Reopen,
    "staged": Staged,
    "land": Land,
    "set": entry_ops.setting.Set,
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
            entry_ops.setting.set_options(p)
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
    """The command `a.cmd`: changes all its entries in one write, or none; the debts
    that its tasks repair go with them."""
    change: entry_ops.steps.Change = CHANGES[a.cmd](a)
    ended: list[str] = []

    def events(state: core.model.State) -> list[entry_ops.steps.Fields]:
        """What the command writes into `state`, and the moves of the debts."""
        own: list[entry_ops.steps.Fields] = change.events(state)
        ended.extend(entry_ops.repairs.ended(state, own))
        return change.debts.follow(state, own)

    state: core.model.State = core.store.append(change.repo, events)
    change.receipt(state)
    change.debts.warn()
    entry_ops.repairs.ask_links(state, ended)
    return 0
