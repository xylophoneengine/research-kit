"""rk add: a new entry of the ledger.

A part of the ledger store: __init__.py lists all of them.

`NewEntry` is what was asked for, wherever it came from: the command line, a row of
rk import, an item of the inbox. The class of its kind (KINDS) knows what is special
about a task, a decision, a stage or an event; what holds for every entry stands in the
functions below. A new rule for one kind goes into its class and touches no other.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, git, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries, stages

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
    ("rests_on",): (
        "--rests-on: only on a decision or a task, which names the decisions it is "
        "there for; another entry names one with --link"
    ),
    ("next",): "--next: only on add event, the next step for whoever goes on",
    ("before", "after"): (
        "--before/--after: only when a stage is planned (add stage "
        "<kind>-<topic>, without --open)"
    ),
}
# only rk's own prefixes: "UTF-8" is no id
LEAD_ID_RE: re.Pattern[str] = re.compile(
    rf"(?:{'|'.join(ledger.constants.BUILTIN_TYPES.values())})-[0-9]+(?![\w-])"
)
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

    def start(self, new: arguments.request.NewEntry) -> str:
        """The status it gets when none is given."""
        return self.start_status

    def takes(self, new: arguments.request.NewEntry) -> set[str]:
        """Which options of ONLY_SOME go with it."""
        return set()

    def check_reasons(self, new: arguments.request.NewEntry) -> None:
        """Refuses --then, --because and the like: they go only on a decision."""
        entries.decisions.check_decision(new, new.type, f"'{new.title}'")

    def check(self, new: arguments.request.NewEntry) -> None:
        """Refuses what this kind does not allow."""

    def check_name(self, new: arguments.request.NewEntry) -> None:
        """Refuses a title that is no name for this kind."""

    def title(self, new: arguments.request.NewEntry, state: core.entry.State) -> str:
        """The title it is stored under."""
        return new.title

    def folder(
        self, new: arguments.request.NewEntry, eid: str, title: str
    ) -> list[str]:
        """The folder it gets, as a ref."""
        return []

    def why(
        self, new: arguments.request.NewEntry, state: core.entry.State, links: list[str]
    ) -> dict[str, object]:
        """The fields that say why it is there and what follows."""
        return {}

    def place(
        self, new: arguments.request.NewEntry, state: core.entry.State, title: str
    ) -> dict[str, object]:
        """The fields that say where it stands among others of its kind."""
        return {}


class Task(Kind):
    """Work to be done; its note says what comes out of it."""

    def takes(self, new: arguments.request.NewEntry) -> set[str]:
        """The debts it repairs, the decisions it rests on."""
        return {"fixes", "rests_on"}

    def check(self, new: arguments.request.NewEntry) -> None:
        """A task needs a note, unless it is history."""
        if not new.imported and not new.note.strip():
            raise ledger.errors.LedgerError(TASK_NOTE)

    def why(
        self, new: arguments.request.NewEntry, state: core.entry.State, links: list[str]
    ) -> dict[str, object]:
        """The debts it repairs and the decisions it rests on, when some were named."""
        f: dict[str, object] = entries.repairs.new_fields(state, new.fixes, links)
        entries.rests_on.put(state, new.rests_on, f, links)
        if new.status == "running" and not new.imported:
            entries.rests_on.check_running(state, f)
        return f


class Decision(Kind):
    """In force once it is logged."""

    start_status = "done"
    provable = False
    no_owner = "a decision needs --owner (who decided: user, lead or a teammate name)"

    def takes(self, new: arguments.request.NewEntry) -> set[str]:
        """The decisions it rests on."""
        return {"rests_on"}

    def check_reasons(self, new: arguments.request.NewEntry) -> None:
        """A decision of today says what follows from it and what led to it."""
        entries.decisions.why_fields(new, "" if new.imported else "a decision")

    def check(self, new: arguments.request.NewEntry) -> None:
        """A decision is never open."""
        if new.status in ledger.constants.OPEN_STATUSES:
            raise ledger.errors.LedgerError(
                "a decision is in force when logged (status done); an open question "
                'for the user is a deferred entry: add deferred "<question>" --owner '
                'user --desc "<text>"'
            )

    def why(
        self, new: arguments.request.NewEntry, state: core.entry.State, links: list[str]
    ) -> dict[str, object]:
        """What led to it, which options it turned down (`check_reasons`), and the
        decisions it rests on."""
        f: dict[str, object] = entries.decisions.why_fields(new)
        entries.rests_on.put(state, new.rests_on, f, links)
        return f


class Event(Kind):
    """Something that has happened; a title is enough."""

    start_status = "done"
    needs_text = False
    provable = False
    holds_commits = True  # those that belong to no task

    def takes(self, new: arguments.request.NewEntry) -> set[str]:
        """The next step."""
        return {"next"}

    def check(self, new: arguments.request.NewEntry) -> None:
        """What has happened cannot be open."""
        if new.status in ledger.constants.OPEN_STATUSES:
            raise ledger.errors.LedgerError(
                f"--status {new.status}: an event has happened when it is logged; what "
                'is still to do is a task: add task "<title>" --note N --desc T'
            )

    def why(
        self, new: arguments.request.NewEntry, state: core.entry.State, links: list[str]
    ) -> dict[str, object]:
        """The next step, when one was named."""
        if new.next is None:
            return {}
        return {"next": arguments.checks.one_line(new.next, "--next")}


class OwnEvent(Kind):
    """The project declared a type of its own by the name event. It has no next step."""

    holds_commits = True  # as the built-in event


class Stage(Kind):
    """Planned, with a place in the queue, or opened at once, with the next number."""

    provable = False

    def start(self, new: arguments.request.NewEntry) -> str:
        """Open when it is opened at once or is history, else planned."""
        return "open" if new.open or new.imported else "planned"

    def takes(self, new: arguments.request.NewEntry) -> set[str]:
        """Its reasons when it opens, its place in the queue when it is planned."""
        if new.imported:
            return set()
        if new.open:
            return {"open", "follows", "why", "why_by", "from_"}
        return {"open", "follows", "before", "after"}

    def check(self, new: arguments.request.NewEntry) -> None:
        """A stage of today takes no status of its own."""
        if not new.imported and new.status not in (None, self.start(new)):
            raise ledger.errors.LedgerError(
                f"--status {new.status}: a new stage is planned (add stage "
                "<kind>-<topic>) or opened with --open, and closed with stage-close; "
                "another status only with --imported"
            )

    def check_name(self, new: arguments.request.NewEntry) -> None:
        """Its title becomes the name of a folder; the one of history stays."""
        if not new.imported and not ledger.constants.PLAN_RE.match(new.title):
            raise ledger.errors.LedgerError(self._bad_name(new))

    @staticmethod
    def _bad_name(new: arguments.request.NewEntry) -> str:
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

    def title(self, new: arguments.request.NewEntry, state: core.entry.State) -> str:
        """With its number when it opens; a planned stage has none yet."""
        if not new.open:
            return new.title
        return entry_types.naming.valid_title(
            entry_types.stage.open_title(state, new.title, new.follows)
        )

    def folder(
        self, new: arguments.request.NewEntry, eid: str, title: str
    ) -> list[str]:
        """pm/stages/<title>/, with P-<n>- in front while it is planned."""
        if new.imported:
            return []
        planned: str = "" if new.open else f"P-{core.change.num(eid)}-"
        return [f"pm/stages/{planned}{title}/"]

    def why(
        self, new: arguments.request.NewEntry, state: core.entry.State, links: list[str]
    ) -> dict[str, object]:
        """The reasons for opening it; a planned stage has none yet."""
        if not new.open:
            return {}
        return stages.record.opening_fields(state, new, "add stage --open", links)

    def place(
        self, new: arguments.request.NewEntry, state: core.entry.State, title: str
    ) -> dict[str, object]:
        """A planned stage: its place in the queue and the stage it follows."""
        if new.imported or new.open:
            return {}
        f: dict[str, object] = {
            "queue": entry_types.stage.queue_slot(state, new.before, new.after)
        }
        if new.follows is not None:  # stage-open falls back to it
            entry_types.stage.open_title(state, title, new.follows)  # it needs an NN
            f["follows"] = entry_types.naming.resolve(state, new.follows, stage=True)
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
    new: arguments.request.NewEntry, types: dict[str, str], own: str
) -> tuple[arguments.request.NewEntry, Kind]:
    """`new` as it will be stored, and its kind; refuses what can be refused without a
    look at the ledger. `types`: known_types of the repo; `own`: own_event of it.

    The order of the steps is the order in which rk names the faults of one call."""
    project.config.check_type(new.type, types)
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
    clean: arguments.request.NewEntry = replace(
        new,
        status=new.status or kind.start(new),
        note=arguments.checks.full_note(full, new.note) if full else new.note,
        label=None if new.label is None
        else arguments.checks.valid_label(new.label, "--label"),
        milestone=arguments.checks.milestone(new.milestone),
        checked=_checked(new, kind),
        # last: no owner is made up for an entry that is refused
        owner=entry_types.naming.valid_name(new.owner or "lead", "--owner"),
    )
    if new.commit and not kind.holds_commits:
        raise ledger.errors.LedgerError(NO_COMMIT)
    return clean, kind


def _title(new: arguments.request.NewEntry) -> tuple[str, str]:
    """(title, full text when the title was cut). The name of a stage names a folder
    and an imported title is history: too long, both are refused, not cut."""
    if new.imported or new.type == "stage":
        return entry_types.naming.valid_title(new.title), ""
    return arguments.checks.cut_title(new.title)


def _check_history(new: arguments.request.NewEntry, kind: Kind) -> None:
    """An imported entry: who did it, and how it ended."""
    why: list[str] = []
    if not (new.owner or "").strip():
        why.append("owner is required (who did or decided it; there is no default)")
    end: str = new.status or kind.start(new)
    if end in ("done", "dropped") and not new.note.strip() and kind.needs_text:
        why.append(f"a {end} row needs a note: why it ended")
    if why:
        raise ledger.errors.LedgerError("; ".join(why))
    _check_status(new)


def _check_origin(new: arguments.request.NewEntry) -> None:
    """An imported entry: where it was written, and when."""
    if not new.source:
        raise ledger.errors.LedgerError("--imported needs --source FILE:LINE")
    if new.date is not None:
        try:
            date.fromisoformat(new.date)
        except ValueError:
            raise ledger.errors.LedgerError(
                f"--date '{new.date}': want YYYY-MM-DD"
            ) from None


def _check_new(new: arguments.request.NewEntry, kind: Kind) -> None:
    """An entry of today: an owner where the kind needs one, nothing that only history
    has, and a text for people."""
    if kind.no_owner and new.owner is None:
        raise ledger.errors.LedgerError(kind.no_owner)
    _check_status(new)
    past: list[str] = [
        f"--{o.replace('_', '-')}"
        for o in ("date", "legacy_id", "source")
        if new.given(o)
    ]
    if new.status in ("superseded", "shelved"):  # rk shelve asks for the reason
        past.append(f"--status {new.status}")
    if past:
        raise ledger.errors.LedgerError(f"{', '.join(past)}: only with --imported")
    if kind.needs_text and not arguments.checks.desc_of(new):
        raise ledger.errors.LedgerError(ledger.constants.NO_DESC)


def _check_status(new: arguments.request.NewEntry) -> None:
    """Two statuses that only their own command gives."""
    if new.status == "planned":
        raise ledger.errors.LedgerError(
            "--status planned: a stage is planned by add stage <kind>-<topic> "
            "without --status; no other add and no import row sets it"
        )
    if new.status == "staged":
        raise ledger.errors.LedgerError(
            "--status staged: an entry is staged by rk staged ID --note TEXT --desc "
            "TEXT, no add sets it"
        )


def _check_options(new: arguments.request.NewEntry, kind: Kind) -> None:
    """Refuses an option that this kind of entry does not take."""
    for options, refusal in ONLY_SOME.items():
        if new.given(*options) and not kind.takes(new).issuperset(options):
            raise ledger.errors.LedgerError(refusal)


def _checked(new: arguments.request.NewEntry, kind: Kind) -> str | None:
    """The text of --checked, None when it was not given; only finished work takes
    one."""
    text: str = arguments.checks.checked_of(new)
    if new.checked is None:
        return None
    if new.status != "done" or not kind.provable:
        raise ledger.errors.LedgerError(
            "--checked: only with --status done, and not on a decision, stage or event"
        )
    return text


# ---- the entry as the ledger holds it -----------------------------------------------
def build(
    new: arguments.request.NewEntry, kind: Kind, state: core.entry.State, prefix: str
) -> tuple[str, dict[str, object]]:
    """The id and the fields of `new` (as `check` returned it) in this ledger; refuses
    what does not go with its entries."""
    title: str = kind.title(new, state)
    eid: str = entry_types.naming.next_id(state, prefix)
    links: list[str] = arguments.checks.real_links(state, new.link)
    stage: str = _stage(new, state)
    if new.label is not None:
        arguments.checks.check_label(state, new.label, eid)
    arguments.checks.check_names(state, new.type, title, new)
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


def _stage(new: arguments.request.NewEntry, state: core.entry.State) -> str:
    """The stage it goes into: the one named, else the one that is worked on."""
    stage: str = (
        entry_types.naming.resolve(state, new.stage, stage=True)
        if new.stage
        else arguments.checks.default_stage(state, new.type, new.imported)
    )
    entry_types.stage.check_open(
        state,
        stage,
        new.type,
        str(new.status),
        "pass --stage with an open stage",
        new.imported,
    )
    return stage


def _extras(new: arguments.request.NewEntry, kind: Kind) -> dict[str, object]:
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
    if desc := arguments.checks.desc_of(new):  # refuses the placeholder of an event
        f["desc"] = desc
    return f


def _history(new: arguments.request.NewEntry) -> dict[str, object]:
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
    p.add_argument("--desc", default="", help=arguments.options.DESC_REQUIRED)
    arguments.options.link(p)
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
    arguments.options.place(p)
    # every entry
    p.add_argument("--pin", action="store_true", help=arguments.options.PIN)
    p.add_argument(
        "--milestone", default=None, metavar="NAME", help=arguments.options.MILESTONE
    )
    # a task
    arguments.options.fixes(p)
    # a decision or a task
    arguments.options.rests_on(p)
    # an event
    p.add_argument(
        "--commit", action="append", default=[],
        help="on an event: a commit it stands for, its hash or HEAD (repeatable); its "
        "files are stored",
    )
    p.add_argument(
        "--next", default=None, metavar="TEXT",
        help="on an event that says what we were on: the next step",
    )
    # a decision
    arguments.options.decision(p)
    # a stage that opens
    arguments.options.opening(p)


def run(a: argparse.Namespace) -> int:
    """rk add: logs the entry that the command line describes."""
    repo: Path = arguments.checks.repo_of(a)
    log(
        repo,
        entry_types.naming.valid_name(a.who, "--who"),
        arguments.request.NewEntry.from_args(a),
    )
    return 0


def log(repo: Path, who: str, new: arguments.request.NewEntry) -> str:
    """Logs the entry, prints its receipt; its id."""
    if not new.imported:  # history: its files may be gone, light mode had no stages
        if new.type == "stage":
            arguments.checks.check_stages_allowed(repo)
        new = replace(new, ref=arguments.refs.check_refs(repo, new.ref))
    types: dict[str, str] = project.config.known_types(repo)
    clean, kind = check(new, types, project.config.own_event(repo))
    made: list[str] = []
    folders: list[str] = []
    said: list[str] = []
    debts: entries.repairs.Debts = entries.repairs.Debts(who)

    def events(state: core.entry.State) -> list[dict[str, object]]:
        """The events that add the entry to `state`: itself, the tasks that follow from
        a decision, the claim of a stage that opens, the debts it moves."""
        eid, f = build(clean, kind, state, types[new.type])
        made.append(eid)
        folders.extend(kind.folder(clean, eid, str(f["title"])))
        files, commits = git.reading.trace_commits(repo, new.commit)
        if commits:
            f.update(files=files, commits=commits)
            f.update(git.commits.changes(repo, commits))
        tasks: list[dict[str, object]] = entries.decisions.then_fields(
            state, who, new, eid, f
        )
        event: dict[str, object] = project.session.make_event(who, "add", eid, f)
        if new.type != "stage" or new.imported:
            return debts.follow(state, [event, *tasks])
        event["rules"] = project.config.rule_stamps(repo)
        if not new.open:
            return [event]
        return [event, *entries.steps.claim_event(who, state, eid, said)]

    try:
        state: core.entry.State = persistence.writing.append(repo, events)
        _receipt(state[made[0]], state, new, debts)
    except Exception as err:
        # a refusal says itself what is left to do; who read the output may be gone
        told: bool = isinstance(err, (ledger.errors.LedgerError, BrokenPipeError))
        if told or not persistence.repair.wrote():
            raise
        # a second run would log it twice: so the rest is done now, the folders of a
        # stage and the mark of rk inbox take
        persistence.writing.broke_off(err, "add")
    for name in folders:
        _make_folders(repo, made[0], name, new)
    arguments.checks.say(said)
    return made[0]


# ---- the receipt --------------------------------------------------------------------
def _receipt(
    e: core.entry.Entry, state: core.entry.State, new: arguments.request.NewEntry,
    debts: entries.repairs.Debts,
) -> None:
    """Prints the receipt of the new entry `e`."""
    print(f"logged {e.id}: {e.title}{_where(e, state)}")
    debts.say(e.id)
    if not new.imported:  # history asks nothing
        debts.warn()
        if e.status in ("staged", "done"):
            entries.repairs.ask_links(state, [e.id])
        entries.rests_on.say_new(state, e)
    hints(e, state, new)


def hints(
    e: core.entry.Entry, state: core.entry.State, new: arguments.request.NewEntry
) -> None:
    """What the receipt adds: a title to improve, what follows, what it replaces."""
    if first := LEAD_ID_RE.match(e.title):
        print(
            f"hint: the title starts with {first[0]}; begin with words and give the "
            "other entry with --link",
            file=sys.stderr,
        )
    entries.decisions.say_then(state, e, new)
    if new.imported:
        return
    if e.type != "stage" and len(new.title.strip()) > ledger.constants.TITLE_MAX:
        print(ledger.constants.TITLE_CUT)
    entries.decisions.note_replaces(state, e)


def _make_folders(
    repo: Path, eid: str, name: str, new: arguments.request.NewEntry
) -> None:
    """The folder `name` of the new stage `eid`; only now, so that a refused add makes
    none."""
    folder: Path = repo / name
    there: str = " (uses the existing folder)" if new.open and folder.is_dir() else ""
    try:
        for sub in STAGE_DIRS:
            (folder / sub).mkdir(parents=True, exist_ok=True)
    except OSError as err:
        raise ledger.errors.LedgerError(
            f"{eid} is logged, but the folder {folder} could not be made: "
            f"{err.strerror}; make it by hand"
        ) from None
    print(f"folder {name} ({' '.join(f'{s}/' for s in STAGE_DIRS)}){there}")


def _where(e: core.entry.Entry, state: core.entry.State) -> str:
    """End of the receipt of an add. A finished entry that links to a closed stage goes
    into no stage unless one is open: the receipt says why, else it looks forgotten."""
    if e.type == "stage" and e.status == "planned":
        return " (planned)"
    if e.type == "event":  # named, so that the user can object at once
        return f" (event, {entry_types.stage.stage_word(e)})"
    if (
        not e.stage
        and e.type != "stage"
        and e.status not in ledger.constants.OPEN_STATUSES
    ):
        for x in (state.get(i) for i in e.links):
            if x is not None and x.type == "stage" and x.status == "done":
                return f" (no stage: {x.id} is closed)"
    return entries.steps.in_stage(e)
