"""rk add: a new entry of the ledger.

A part of the ledger store: __init__.py lists all of them.

`NewEntry` is what was asked for, wherever it came from: the command line, a row of
rk import, an item of the inbox. The class of its kind (KINDS) knows what is special
about a task, a decision, a stage or an event; what holds for every entry stands in the
functions below. A new rule for one kind goes into its class and touches no other.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, entry_ops, git, stage_ops

# the subfolders of a stage, as in template/AGENTS.md 3.2
STAGE_DIRS: tuple[str, ...] = ("deliverables", "notes", "code", "chat")
TASK_NOTE: str = (
    "add task needs --note: the deliverable and its scope, one to three lines "
    "(what comes out and where, what is not in it); the title alone does not "
    f"explain the task later; add it as:\n  {ledger.constants.NOTE_KEYS}"
)
# options that not every entry takes (Kind.takes), and the refusal for the others
ONLY_SOME: dict[tuple[str, ...], str] = {
    ("open", "follows"): (
        "--open and --follows: only on a new stage, add stage <kind>-<topic> "
        "[--open] [--follows S-m]"
    ),
    ("why", "why_by", "from_"): (
        "--why, --why-by and --from: a stage takes them when it opens (stage-open "
        "S-n, or add stage <kind>-<topic> --open)"
    ),
    ("fixes",): (
        "--fixes: only on a task, which names the debts it repairs (add task ... "
        "--fixes DB-<n>)"
    ),
    ("next",): "--next: only on add event, the next step for whoever goes on",
    ("before", "after"): (
        "--before/--after: only when a stage is planned (add stage "
        "<kind>-<topic>, without --open)"
    ),
}
NO_COMMIT: str = (
    "--commit: only on add event (work that needs no task); on another entry "
    "rk close, staged, land or set --commit records it"
)


# ---- the kinds of entries -----------------------------------------------------------


class Kind:
    """An entry like most, also one of a type that the project declares itself."""

    start_status: str = "open"
    # a desc when it is new, a note when it is history that has ended
    needs_text: bool = True
    provable: bool = True  # when it is done, --checked says how we know it worked
    no_owner: str = ""  # the refusal without --owner, for a kind that needs one
    holds_commits: bool = False  # it takes --commit

    def start(self, new: ledger.request.NewEntry) -> str:
        """The status it gets when none is given."""
        return self.start_status

    def takes(self, new: ledger.request.NewEntry) -> set[str]:
        """Which options of ONLY_SOME go with it."""
        return set()

    def check_reasons(self, new: ledger.request.NewEntry) -> None:
        """Refuses --then, --because and the like: they go only on a decision."""
        entry_ops.decisions.check_decision(new, new.type, f"'{new.title}'")

    def check(self, new: ledger.request.NewEntry) -> None:
        """Refuses what this kind does not allow."""

    def check_name(self, new: ledger.request.NewEntry) -> None:
        """Refuses a title that is no name for this kind."""

    def title(self, new: ledger.request.NewEntry, state: core.model.State) -> str:
        """The title it is stored under."""
        return new.title

    def folder(self, new: ledger.request.NewEntry, eid: str, title: str) -> list[str]:
        """The folder it gets, as a ref."""
        return []

    def why(
        self, new: ledger.request.NewEntry, state: core.model.State, links: list[str]
    ) -> dict[str, object]:
        """The fields that say why it is there and what follows."""
        return {}

    def place(
        self, new: ledger.request.NewEntry, state: core.model.State, title: str
    ) -> dict[str, object]:
        """The fields that say where it stands among others of its kind."""
        return {}


class Task(Kind):
    """Work to be done; its note says what comes out of it."""

    def takes(self, new: ledger.request.NewEntry) -> set[str]:
        """The debts it repairs."""
        return {"fixes"}

    def check(self, new: ledger.request.NewEntry) -> None:
        """A task needs a note, unless it is history."""
        if not new.imported and not new.note.strip():
            raise core.model.LedgerError(TASK_NOTE)

    def why(
        self, new: ledger.request.NewEntry, state: core.model.State, links: list[str]
    ) -> dict[str, object]:
        """The debts it repairs, when some were named."""
        return entry_ops.repairs.new_fields(state, new.fixes, links)


class Decision(Kind):
    """In force once it is logged."""

    start_status = "done"
    provable = False
    no_owner = "a decision needs --owner (who decided: user, lead or a teammate name)"

    def check_reasons(self, new: ledger.request.NewEntry) -> None:
        """A decision of today says what follows from it and what led to it."""
        entry_ops.decisions.why_fields(new, "" if new.imported else "add decision")

    def check(self, new: ledger.request.NewEntry) -> None:
        """A decision is never open."""
        if new.status in ledger.constants.OPEN_STATUSES:
            raise core.model.LedgerError(
                "a decision is in force when logged (status done); an open question "
                'for the user is a deferred entry: add deferred "<question>" --owner '
                'user --desc "<text>"'
            )

    def why(
        self, new: ledger.request.NewEntry, state: core.model.State, links: list[str]
    ) -> dict[str, object]:
        """What led to it, and which options it turned down (`check_reasons`)."""
        return entry_ops.decisions.why_fields(new)


class Event(Kind):
    """Something that has happened; a title is enough."""

    start_status = "done"
    needs_text = False
    provable = False
    holds_commits = True  # those that belong to no task

    def takes(self, new: ledger.request.NewEntry) -> set[str]:
        """The next step."""
        return {"next"}

    def check(self, new: ledger.request.NewEntry) -> None:
        """What has happened cannot be open."""
        if new.status in ledger.constants.OPEN_STATUSES:
            raise core.model.LedgerError(
                f"--status {new.status}: an event has happened when it is logged; what "
                'is still to do is a task: add task "<title>" --note N --desc T'
            )

    def why(
        self, new: ledger.request.NewEntry, state: core.model.State, links: list[str]
    ) -> dict[str, object]:
        """The next step, when one was named."""
        if new.next is None:
            return {}
        return {"next": ledger.inputs.one_line(new.next, "--next")}


class OwnEvent(Kind):
    """The project declared a type of its own by the name event. It has no next step."""

    holds_commits = True  # as the built-in event


class Stage(Kind):
    """Planned, with a place in the queue, or opened at once, with the next number."""

    provable = False

    def start(self, new: ledger.request.NewEntry) -> str:
        """Open when it is opened at once or is history, else planned."""
        return "open" if new.open or new.imported else "planned"

    def takes(self, new: ledger.request.NewEntry) -> set[str]:
        """Its reasons when it opens, its place in the queue when it is planned."""
        if new.imported:
            return set()
        if new.open:
            return {"open", "follows", "why", "why_by", "from_"}
        return {"open", "follows", "before", "after"}

    def check(self, new: ledger.request.NewEntry) -> None:
        """A stage of today takes no status of its own."""
        if not new.imported and new.status not in (None, self.start(new)):
            raise core.model.LedgerError(
                f"--status {new.status}: a new stage is planned (add stage "
                "<kind>-<topic>) or opened with --open, and closed with stage-close; "
                "another status only with --imported"
            )

    def check_name(self, new: ledger.request.NewEntry) -> None:
        """Its title becomes the name of a folder; the one of history stays."""
        if not new.imported and not ledger.constants.PLAN_RE.match(new.title):
            raise core.model.LedgerError(self._bad_name(new))

    @staticmethod
    def _bad_name(new: ledger.request.NewEntry) -> str:
        """The refusal of a title that is no stage name, with the right form."""
        if new.open:
            return (
                f"stage title '{new.title}' with --open: want "
                f"{ledger.constants.PLAN_FORM}, the NN is computed (letters, digits, "
                "_ . - in the topic)"
            )
        if ledger.constants.STAGE_RE.match(new.title):
            return (
                f"stage title '{new.title}' has an NN: use <kind>-<topic>; the NN "
                "comes at stage-open; to open it now: rk add stage <kind>-<topic> "
                "--open --desc T"
            )
        return (
            f"stage title '{new.title}' is not a stage name; want "
            f"{ledger.constants.PLAN_FORM} (letters, digits, _ . - in the topic)"
        )

    def title(self, new: ledger.request.NewEntry, state: core.model.State) -> str:
        """With its number when it opens; a planned stage has none yet."""
        if not new.open:
            return new.title
        return core.model.valid_title(
            core.stage.open_title(state, new.title, new.follows)
        )

    def folder(self, new: ledger.request.NewEntry, eid: str, title: str) -> list[str]:
        """pm/stages/<title>/, with P-<n>- in front while it is planned."""
        if new.imported:
            return []
        planned: str = "" if new.open else f"P-{core.model.num(eid)}-"
        return [f"pm/stages/{planned}{title}/"]

    def why(
        self, new: ledger.request.NewEntry, state: core.model.State, links: list[str]
    ) -> dict[str, object]:
        """The reasons for opening it; a planned stage has none yet."""
        if not new.open:
            return {}
        return stage_ops.record.opening_fields(state, new, "add stage --open", links)

    def place(
        self, new: ledger.request.NewEntry, state: core.model.State, title: str
    ) -> dict[str, object]:
        """A planned stage: its place in the queue and the stage it follows."""
        if new.imported or new.open:
            return {}
        f: dict[str, object] = {
            "queue": core.status.queue_slot(state, new.before, new.after)
        }
        if new.follows is not None:  # stage-open falls back to it
            core.stage.open_title(state, title, new.follows)  # it needs an NN
            f["follows"] = core.model.resolve(state, new.follows, stage=True)
        return f


PLAIN: Kind = Kind()
KINDS: dict[str, Kind] = {
    "task": Task(),
    "decision": Decision(),
    "event": Event(),
    "stage": Stage(),
}


# ---- checks that hold for every entry -----------------------------------------------


def check(
    new: ledger.request.NewEntry, types: dict[str, str], own: str
) -> tuple[ledger.request.NewEntry, Kind]:
    """`new` as it will be stored, and its kind; refuses what can be refused without a
    look at the ledger. `types`: known_types of the repo; `own`: own_event of it.

    The order of the steps is the order in which rk names the faults of one call."""
    core.model.check_type(new.type, types)
    kind: Kind = KINDS.get(new.type, PLAIN)
    if new.type == "event" and own:
        kind = OwnEvent()
    title, full = _title(new)
    new = replace(new, title=title)
    if new.imported:
        _check_history(new, kind)
    else:
        _check_new(new, kind)
    kind.check_reasons(new)
    if new.imported:
        _check_origin(new)
    kind.check(new)
    _check_options(new, kind)
    kind.check_name(new)
    clean: ledger.request.NewEntry = replace(
        new,
        status=new.status or kind.start(new),
        note=ledger.inputs.full_note(full, new.note) if full else new.note,
        label=None if new.label is None
        else ledger.inputs.valid_label(new.label, "--label"),
        milestone=ledger.inputs.milestone(new.milestone),
        checked=_checked(new, kind),
        # last: no owner is made up for an entry that is refused
        owner=core.model.valid_name(new.owner or "lead", "--owner"),
    )
    if new.commit and not kind.holds_commits:
        raise core.model.LedgerError(NO_COMMIT)
    return clean, kind


def _title(new: ledger.request.NewEntry) -> tuple[str, str]:
    """(title, full text when the title was cut). The name of a stage names a folder
    and an imported title is history: too long, both are refused, not cut."""
    if new.imported or new.type == "stage":
        return core.model.valid_title(new.title), ""
    return ledger.inputs.cut_title(new.title)


def _check_history(new: ledger.request.NewEntry, kind: Kind) -> None:
    """An imported entry: who did it, and how it ended."""
    why: list[str] = []
    if not (new.owner or "").strip():
        why.append("owner is required (who did or decided it; there is no default)")
    end: str = new.status or kind.start(new)
    if end in ("done", "dropped") and not new.note.strip() and kind.needs_text:
        why.append(f"a {end} row needs a note: why it ended")
    if why:
        raise core.model.LedgerError("; ".join(why))
    _check_status(new)


def _check_origin(new: ledger.request.NewEntry) -> None:
    """An imported entry: where it was written, and when."""
    if not new.source:
        raise core.model.LedgerError("--imported needs --source FILE:LINE")
    if new.date is not None:
        try:
            date.fromisoformat(new.date)
        except ValueError:
            raise core.model.LedgerError(
                f"--date '{new.date}': want YYYY-MM-DD"
            ) from None


def _check_new(new: ledger.request.NewEntry, kind: Kind) -> None:
    """An entry of today: an owner where the kind needs one, nothing that only history
    has, and a text for people."""
    if kind.no_owner and new.owner is None:
        raise core.model.LedgerError(kind.no_owner)
    _check_status(new)
    past: list[str] = [
        f"--{o.replace('_', '-')}"
        for o in ("date", "legacy_id", "source")
        if new.given(o)
    ]
    if new.status in ("superseded", "shelved"):  # rk shelve asks for the reason
        past.append(f"--status {new.status}")
    if past:
        raise core.model.LedgerError(f"{', '.join(past)}: only with --imported")
    if kind.needs_text and not ledger.inputs.desc_of(new):
        raise core.model.LedgerError(ledger.constants.NO_DESC)


def _check_status(new: ledger.request.NewEntry) -> None:
    """Two statuses that only their own command gives."""
    if new.status == "planned":
        raise core.model.LedgerError(
            "--status planned: a stage is planned by add stage <kind>-<topic> "
            "without --status; no other add and no import row sets it"
        )
    if new.status == "staged":
        raise core.model.LedgerError(
            "--status staged: an entry is staged by rk staged ID --note TEXT --desc "
            "TEXT, no add sets it"
        )


def _check_options(new: ledger.request.NewEntry, kind: Kind) -> None:
    """Refuses an option that this kind of entry does not take."""
    for options, refusal in ONLY_SOME.items():
        if new.given(*options) and not kind.takes(new).issuperset(options):
            raise core.model.LedgerError(refusal)


def _checked(new: ledger.request.NewEntry, kind: Kind) -> str | None:
    """The text of --checked, None when it was not given; only finished work takes
    one."""
    text: str = ledger.inputs.checked_of(new)
    if new.checked is None:
        return None
    if new.status != "done" or not kind.provable:
        raise core.model.LedgerError(
            "--checked: only with --status done, and not on a decision, stage or event"
        )
    return text


# ---- the entry as the ledger holds it -----------------------------------------------


def build(
    new: ledger.request.NewEntry, kind: Kind, state: core.model.State, prefix: str
) -> tuple[str, dict[str, object]]:
    """The id and the fields of `new` (as `check` returned it) in this ledger; refuses
    what does not go with its entries."""
    title: str = kind.title(new, state)
    eid: str = core.model.next_id(state, prefix)
    links: list[str] = ledger.inputs.real_links(state, new.link)
    stage: str = _stage(new, state)
    if new.label is not None:
        ledger.inputs.check_label(state, new.label, eid)
    ledger.inputs.check_names(state, new.type, title, new)
    return eid, {
        "type": new.type,
        "title": title,
        "status": new.status,
        "owner": new.owner,
        "stage": stage,
        "note": new.note,
        "links": links,
        "refs": list(dict.fromkeys([*kind.folder(new, eid, title), *new.ref])),
        **kind.why(new, state, links),
        **_extras(new, kind),
        **kind.place(new, state, title),
        **_history(new),
    }


def _stage(new: ledger.request.NewEntry, state: core.model.State) -> str:
    """The stage it goes into: the one named, else the one that is worked on."""
    stage: str = (
        core.model.resolve(state, new.stage, stage=True)
        if new.stage
        else ledger.inputs.default_stage(state, new.type, new.imported)
    )
    core.stage.check_open(
        state,
        stage,
        new.type,
        str(new.status),
        "pass --stage with an open stage",
        new.imported,
    )
    return stage


def _extras(new: ledger.request.NewEntry, kind: Kind) -> dict[str, object]:
    """The fields an entry has only when they were given."""
    f: dict[str, object] = {}
    if new.status == "done" and kind.provable and (new.checked or not new.imported):
        f["checked"] = new.checked or ""  # empty: rk says that nobody checked it
    if new.pin:
        f["pin"] = True
    if new.milestone is not None:
        f["milestone"] = new.milestone
    if new.label is not None:
        f["legacy_id"] = new.label
    if desc := ledger.inputs.desc_of(new):  # refuses the placeholder of an event
        f["desc"] = desc
    return f


def _history(new: ledger.request.NewEntry) -> dict[str, object]:
    """Where an imported entry comes from."""
    if not new.imported:
        return {}
    f: dict[str, object] = {"imported": True, "source": new.source}
    if new.legacy_id is not None:
        f["legacy_id"] = new.legacy_id
    if new.date is not None:
        f["date"] = new.date
    return f


# ---- rk add -------------------------------------------------------------------------


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk add."""
    p: argparse.ArgumentParser = commands.add_parser("add", parents=[common])
    # every entry
    p.add_argument("type")
    p.add_argument("title")
    p.add_argument("--owner", default=None)
    p.add_argument("--stage", default=None)
    p.add_argument("--note", default="")
    p.add_argument("--desc", default="", help=ledger.options.DESC_REQUIRED)
    ledger.options.link(p)
    p.add_argument("--ref", action="append", default=[])
    p.add_argument("--status", choices=ledger.constants.STATUSES, default=None)
    p.add_argument(
        "--checked",
        default=None,
        metavar="TEXT",
        help="with --status done: how we know it worked (a test, a run, or the user "
        "looked at it); without it the entry shows as "
        f"`{ledger.constants.NOT_CHECKED}`",
    )
    # imported history
    p.add_argument("--imported", action="store_true")
    p.add_argument("--source", default=None)
    name = p.add_mutually_exclusive_group()
    name.add_argument("--legacy-id", default=None)
    name.add_argument("--label", default=None, help="unique; e.g. 03b/W4")
    p.add_argument("--date", default=None)
    # a stage
    p.add_argument("--open", action="store_true")
    p.add_argument("--follows", default=None)
    ledger.options.place(p)
    # every entry
    p.add_argument("--pin", action="store_true", help=ledger.options.PIN)
    p.add_argument(
        "--milestone", default=None, metavar="NAME", help=ledger.options.MILESTONE
    )
    # a task
    ledger.options.fixes(p)
    # an event
    p.add_argument(
        "--commit", action="append", default=[],
        help="on an event: a commit it stands for (repeatable); its files are stored",
    )
    p.add_argument(
        "--next", default=None, metavar="TEXT",
        help="on an event that says what we were on: the next step",
    )
    # a decision
    ledger.options.decision(p)
    # a stage that opens
    ledger.options.opening(p)


def run(a: argparse.Namespace) -> int:
    """rk add: logs the entry that the command line describes."""
    repo: Path = ledger.inputs.repo_of(a)
    log(repo, core.model.valid_name(a.who, "--who"), ledger.request.NewEntry.from_args(
        a
    ))
    return 0


def log(repo: Path, who: str, new: ledger.request.NewEntry) -> str:
    """Logs the entry, prints its receipt; its id."""
    if not new.imported:  # history: its files may be gone, light mode had no stages
        if new.type == "stage":
            ledger.inputs.check_stages_allowed(repo)
        new = replace(new, ref=git.files.check_refs(repo, new.ref))
    types: dict[str, str] = core.model.known_types(repo)
    clean, kind = check(new, types, core.model.own_event(repo))
    made: list[str] = []
    said: list[str] = []
    debts: entry_ops.repairs.Debts = entry_ops.repairs.Debts(who)

    def events(state: core.model.State) -> list[dict[str, object]]:
        """The events that add the entry to `state`: itself, the tasks that follow from
        a decision, the claim of a stage that opens, the debts it moves."""
        eid, f = build(clean, kind, state, types[new.type])
        made.append(eid)
        files, commits = git.reading.trace_commits(repo, new.commit)
        if commits:
            f.update(files=files, commits=commits)
            f.update(git.commits.changes(repo, commits))
        tasks: list[dict[str, object]] = entry_ops.decisions.then_fields(
            state, who, new, eid, f
        )
        event: dict[str, object] = core.model.make_event(who, "add", eid, f)
        if new.type != "stage" or new.imported:
            return debts.follow(state, [event, *tasks])
        event["rules"] = core.config.rule_stamps(repo)
        if not new.open:
            return [event]
        return [event, *core.model.claim_event(who, state, eid, said)]

    state: core.model.State = core.store.append(repo, events)
    e: core.model.Entry = state[made[0]]
    print(f"logged {e.id}: {e.title}{_where(e, state)}")
    debts.say(e.id)
    if not new.imported:  # history asks nothing
        debts.warn()
        if e.status in ("staged", "done"):
            entry_ops.repairs.ask_links(state, [e.id])
    _hints(e, state, new)
    if e.type == "stage" and not new.imported:
        _make_folders(repo, e, new)
    ledger.inputs.say(said)
    return e.id


# ---- the receipt --------------------------------------------------------------------


def _hints(
    e: core.model.Entry, state: core.model.State, new: ledger.request.NewEntry
) -> None:
    """What the receipt adds: a title to improve, what follows, what it replaces."""
    if first := ledger.inputs.title_lead(e.title):
        print(
            f"hint: the title starts with {first}; begin with words and give the "
            "other entry with --link",
            file=sys.stderr,
        )
    entry_ops.decisions.say_then(state, e, new)
    if new.imported:
        return
    if e.type != "stage" and len(new.title.strip()) > ledger.constants.TITLE_MAX:
        print(ledger.constants.TITLE_CUT)
    entry_ops.decisions.note_replaces(state, e)


def _make_folders(
    repo: Path, e: core.model.Entry, new: ledger.request.NewEntry
) -> None:
    """The folder of a new stage; only now, so that a refused add makes none."""
    name: str = core.model.stage_dir(e)
    folder: Path = repo / name
    there: str = " (uses the existing folder)" if new.open and folder.is_dir() else ""
    try:
        for sub in STAGE_DIRS:
            (folder / sub).mkdir(parents=True, exist_ok=True)
    except OSError as err:
        raise core.model.LedgerError(
            f"{e.id} is logged, but the folder {folder} could not be made: "
            f"{err.strerror}; make it by hand"
        ) from None
    print(f"folder {name} ({' '.join(f'{s}/' for s in STAGE_DIRS)}){there}")


def in_stage(e: core.model.Entry) -> str:
    """End of a receipt: the stage an entry went into; none for a stage itself."""
    return "" if e.type == "stage" else f" ({core.model.stage_word(e)})"


def _where(e: core.model.Entry, state: core.model.State) -> str:
    """End of the receipt of an add. A finished entry that links to a closed stage goes
    into no stage unless one is open: the receipt says why, else it looks forgotten."""
    if e.type == "stage" and e.status == "planned":
        return " (planned)"
    if e.type == "event":  # named, so that the user can object at once
        return f" (event, {core.model.stage_word(e)})"
    if (
        not e.stage
        and e.type != "stage"
        and e.status not in ledger.constants.OPEN_STATUSES
    ):
        for x in (state.get(i) for i in e.links):
            if x is not None and x.type == "stage" and x.status == "done":
                return f" (no stage: {x.id} is closed)"
    return in_stage(e)
