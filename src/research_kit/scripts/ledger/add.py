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
from dataclasses import dataclass, field, fields, replace
from datetime import date
from pathlib import Path

from research_kit.scripts import ledger

# the subfolders of a stage, as in template/AGENTS.md 3.2
STAGE_DIRS: tuple[str, ...] = ("deliverables", "notes", "code", "chat")
NOTE_KEYS: str = (  # ready to paste once filled in
    '--note "DELIVERABLE: <artifact at exact path> NOT IN SCOPE: <what to leave '
    'alone> CHECK: <command or none>"'
)
TASK_NOTE: str = (
    "add task needs --note: the deliverable and its scope, one to three lines "
    "(what comes out and where, what is not in it); the title alone does not "
    f"explain the task later; add it as:\n  {NOTE_KEYS}"
)
NO_DESC: str = (
    "an entry needs --desc: full sentences for a human reader (what, why, which "
    "files in words); --note stays the agent trace"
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
    ("next",): "--next: only on add event, the next step for whoever goes on",
    ("before", "after"): (
        "--before/--after: only when a stage is planned (add stage "
        "<kind>-<topic>, without --open)"
    ),
    ("commit",): (
        "--commit: only on add event (work that needs no task); on another entry "
        "rk close, staged, land or set --commit records it"
    ),
}


# ---- what was asked for -------------------------------------------------------------


@dataclass
class NewEntry:
    """An entry that somebody wants to add, not checked yet."""

    type: str
    title: str
    owner: str | None = None
    stage: str | None = None
    note: str = ""
    desc: str = ""
    link: list[str] = field(default_factory=list)
    ref: list[str] = field(default_factory=list)
    status: str | None = None
    checked: str | None = None
    label: str | None = None
    pin: bool = False
    milestone: str | None = None
    # a stage
    open: bool = False
    follows: str | None = None
    before: str | None = None
    after: str | None = None
    why: str | None = None
    why_by: str | None = None
    from_: list[str] = field(default_factory=list)
    # a decision
    then: list[str] = field(default_factory=list)
    then_task: list[str] = field(default_factory=list)
    because: str | None = None
    rejected: str | None = None
    # an event
    commit: list[str] = field(default_factory=list)
    next: str | None = None
    # history that was written elsewhere: it is taken as it was
    imported: bool = False
    source: str | None = None
    legacy_id: str | None = None
    date: str | None = None

    @classmethod
    def from_args(cls, a: argparse.Namespace) -> NewEntry:
        return cls(**{f.name: getattr(a, f.name) for f in fields(cls)})

    def given(self, *options: str) -> bool:
        """Whether one of these options has another value than its default."""
        blank: NewEntry = NewEntry("", "")
        return any(getattr(self, o) != getattr(blank, o) for o in options)


# ---- the kinds of entries -----------------------------------------------------------


class Kind:
    """An entry like most, also one of a type that the project declares itself."""

    start_status: str = "open"
    # a desc when it is new, a note when it is history that has ended
    needs_text: bool = True
    provable: bool = True  # when it is done, --checked says how we know it worked

    def start(self, new: NewEntry) -> str:
        """The status it gets when none is given."""
        return self.start_status

    def takes(self, new: NewEntry) -> set[str]:
        """Which options of ONLY_SOME go with it."""
        return set()

    def check(self, new: NewEntry) -> None:
        """Refuses what this kind does not allow."""

    def title(self, new: NewEntry, state: ledger.model.State) -> str:
        return new.title

    def folder(self, new: NewEntry, eid: str, title: str) -> list[str]:
        """The folder it gets, as a ref."""
        return []

    def why(
        self, new: NewEntry, state: ledger.model.State, links: list[str]
    ) -> dict[str, object]:
        """The fields that say why it is there and what follows."""
        return {}

    def place(
        self, new: NewEntry, state: ledger.model.State, title: str
    ) -> dict[str, object]:
        """The fields that say where it stands among others of its kind."""
        return {}


class Task(Kind):
    def check(self, new: NewEntry) -> None:
        if not new.imported and not new.note.strip():
            raise ledger.model.LedgerError(TASK_NOTE)


class Decision(Kind):
    """In force once it is logged."""

    start_status = "done"
    provable = False

    def check(self, new: NewEntry) -> None:
        if new.owner is None:
            raise ledger.model.LedgerError(
                "a decision needs --owner (who decided: user, lead or a teammate name)"
            )
        if new.status in ledger.model.OPEN_STATUSES:
            raise ledger.model.LedgerError(
                "a decision is in force when logged (status done); an open question "
                'for the user is a deferred entry: add deferred "<question>" --owner '
                'user --desc "<text>"'
            )

    def why(
        self, new: NewEntry, state: ledger.model.State, links: list[str]
    ) -> dict[str, object]:
        return ledger.decisions._why_fields(new, "" if new.imported else "add decision")


class Event(Kind):
    """Something that has happened; a title is enough."""

    start_status = "done"
    needs_text = False
    provable = False

    def takes(self, new: NewEntry) -> set[str]:
        return {"next", "commit"}

    def check(self, new: NewEntry) -> None:
        if new.status in ledger.model.OPEN_STATUSES:
            raise ledger.model.LedgerError(
                f"--status {new.status}: an event has happened when it is logged; what "
                'is still to do is a task: add task "<title>" --note N --desc T'
            )

    def why(
        self, new: NewEntry, state: ledger.model.State, links: list[str]
    ) -> dict[str, object]:
        if new.next is None:
            return {}
        return {"next": ledger.inputs._one_line(new.next, "--next")}


class OwnEvent(Kind):
    """The project declared a type of its own by the name event."""

    def takes(self, new: NewEntry) -> set[str]:
        return {"commit"}


class Stage(Kind):
    """Planned, with a place in the queue, or opened at once, with the next number."""

    provable = False

    def start(self, new: NewEntry) -> str:
        return "open" if new.open or new.imported else "planned"

    def takes(self, new: NewEntry) -> set[str]:
        if new.imported:
            return set()
        if new.open:
            return {"open", "follows", "why", "why_by", "from_"}
        return {"open", "follows", "before", "after"}

    def check(self, new: NewEntry) -> None:
        if new.imported:
            return
        if new.status not in (None, self.start(new)):
            raise ledger.model.LedgerError(
                f"--status {new.status}: a new stage is planned (add stage "
                "<kind>-<topic>) or opened with --open, and closed with stage-close; "
                "another status only with --imported"
            )
        if not ledger.model.PLAN_RE.match(new.title):
            raise ledger.model.LedgerError(self._bad_name(new))

    @staticmethod
    def _bad_name(new: NewEntry) -> str:
        if new.open:
            return (
                f"stage title '{new.title}' with --open: want "
                f"{ledger.stages.PLAN_FORM}, the NN is computed (letters, digits, "
                "_ . - in the topic)"
            )
        if ledger.model.STAGE_RE.match(new.title):
            return (
                f"stage title '{new.title}' has an NN: use <kind>-<topic>; the NN "
                "comes at stage-open; to open it now: rk add stage <kind>-<topic> "
                "--open --desc T"
            )
        return (
            f"stage title '{new.title}' is not a stage name; want "
            f"{ledger.stages.PLAN_FORM} (letters, digits, _ . - in the topic)"
        )

    def title(self, new: NewEntry, state: ledger.model.State) -> str:
        if not new.open:
            return new.title
        return ledger.model._title(
            ledger.stages._open_title(state, new.title, new.follows)
        )

    def folder(self, new: NewEntry, eid: str, title: str) -> list[str]:
        if new.imported:
            return []
        planned: str = "" if new.open else f"P-{ledger.model._num(eid)}-"
        return [f"pm/stages/{planned}{title}/"]

    def why(
        self, new: NewEntry, state: ledger.model.State, links: list[str]
    ) -> dict[str, object]:
        if not new.open:
            return {}
        return ledger.record._opening(state, new, "add stage --open", links)

    def place(
        self, new: NewEntry, state: ledger.model.State, title: str
    ) -> dict[str, object]:
        if new.imported or new.open:
            return {}
        f: dict[str, object] = {
            "queue": ledger.status._queue_slot(state, new.before, new.after)
        }
        if new.follows is not None:  # stage-open falls back to it
            ledger.stages._open_title(state, title, new.follows)  # it needs an NN
            f["follows"] = ledger.model.resolve(state, new.follows, stage=True)
        return f


PLAIN: Kind = Kind()
KINDS: dict[str, Kind] = {
    "task": Task(),
    "decision": Decision(),
    "event": Event(),
    "stage": Stage(),
}


# ---- checks that hold for every entry -----------------------------------------------


def check(new: NewEntry, types: dict[str, str], own: str) -> tuple[NewEntry, Kind]:
    """`new` as it will be stored, and its kind; refuses what can be refused without a
    look at the ledger. `types`: known_types of the repo; `own`: own_event of it."""
    ledger.model.check_type(new.type, types)
    kind: Kind = KINDS.get(new.type, PLAIN)
    if new.type == "event" and own:
        kind = OwnEvent()
    title, full = _title(new)
    new = replace(new, title=title)
    if new.imported:
        _check_history(new, kind)
    else:
        _check_new(new, kind)
    ledger.decisions._check_decision(new, new.type, f"'{title}'")
    kind.check(new)
    _check_options(new, kind)
    return replace(
        new,
        status=new.status or kind.start(new),
        note=ledger.inputs._full_note(full, new.note) if full else new.note,
        desc=ledger.inputs._desc_of(new),
        label=None if new.label is None else ledger.inputs._label(new.label, "--label"),
        milestone=ledger.inputs._milestone(new.milestone),
        checked=_checked(new, kind),
        # last: no owner is made up for an entry that is refused
        owner=ledger.model._name(new.owner or "lead", "--owner"),
    ), kind


def _title(new: NewEntry) -> tuple[str, str]:
    """(title, full text when the title was cut). The name of a stage names a folder
    and an imported title is history: too long, both are refused, not cut."""
    if new.imported or new.type == "stage":
        return ledger.model._title(new.title), ""
    return ledger.inputs._cut_title(new.title)


def _check_history(new: NewEntry, kind: Kind) -> None:
    """An imported entry: who did it, how it ended, where it was written."""
    why: list[str] = []
    if not (new.owner or "").strip():
        why.append("owner is required (who did or decided it; there is no default)")
    end: str = new.status or kind.start(new)
    if end in ("done", "dropped") and not new.note.strip() and kind.needs_text:
        why.append(f"a {end} row needs a note: why it ended")
    if why:
        raise ledger.model.LedgerError("; ".join(why))
    _check_status(new)
    if not new.source:
        raise ledger.model.LedgerError("--imported needs --source FILE:LINE")
    if new.date is not None:
        try:
            date.fromisoformat(new.date)
        except ValueError:
            raise ledger.model.LedgerError(
                f"--date '{new.date}': want YYYY-MM-DD"
            ) from None


def _check_new(new: NewEntry, kind: Kind) -> None:
    """An entry of today: nothing that only history has, and a text for people."""
    _check_status(new)
    past: list[str] = [
        f"--{o.replace('_', '-')}"
        for o in ("date", "legacy_id", "source")
        if new.given(o)
    ]
    if new.status in ("superseded", "shelved"):  # rk shelve asks for the reason
        past.append(f"--status {new.status}")
    if past:
        raise ledger.model.LedgerError(f"{', '.join(past)}: only with --imported")
    if kind.needs_text and not ledger.inputs._desc_of(new):
        raise ledger.model.LedgerError(NO_DESC)


def _check_status(new: NewEntry) -> None:
    """Two statuses that only their own command gives."""
    if new.status == "planned":
        raise ledger.model.LedgerError(
            "--status planned: a stage is planned by add stage <kind>-<topic> "
            "without --status; no other add and no import row sets it"
        )
    if new.status == "staged":
        raise ledger.model.LedgerError(
            "--status staged: an entry is staged by rk staged ID --note TEXT --desc "
            "TEXT, no add sets it"
        )


def _check_options(new: NewEntry, kind: Kind) -> None:
    for options, refusal in ONLY_SOME.items():
        if new.given(*options) and not kind.takes(new).issuperset(options):
            raise ledger.model.LedgerError(refusal)


def _checked(new: NewEntry, kind: Kind) -> str | None:
    text: str = ledger.status._checked_of(new)
    if new.checked is None:
        return None
    if new.status != "done" or not kind.provable:
        raise ledger.model.LedgerError(
            "--checked: only with --status done, and not on a decision, stage or event"
        )
    return text


# ---- the entry as the ledger holds it -----------------------------------------------


def build(
    new: NewEntry,
    kind: Kind,
    state: ledger.model.State,
    prefix: str,
    key_links: bool = False,
) -> tuple[str, dict[str, object]]:
    """The id and the fields of `new` (as `check` returned it) in this ledger; refuses
    what does not go with its entries. `key_links`: links "@KEY" stay as they are, rk
    import resolves them."""
    title: str = kind.title(new, state)
    eid: str = ledger.model.next_id(state, prefix)
    links: list[str] = _links(new, state, key_links)
    stage: str = _stage(new, state)
    if new.label is not None:
        ledger.inputs._check_label(state, new.label, eid)
    ledger.inputs._check_names(state, new.type, title, new)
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


def _links(new: NewEntry, state: ledger.model.State, key_links: bool) -> list[str]:
    ids: list[str] = []
    for x in new.link:
        if key_links and x.startswith("@"):
            ids.append(x)
        else:  # one value may list several ids: A,B,C
            ids += ledger.inputs._links(state, [x])
    return list(dict.fromkeys(ids))


def _stage(new: NewEntry, state: ledger.model.State) -> str:
    """The stage it goes into: the one named, else the one that is worked on."""
    stage: str = (
        ledger.model.resolve(state, new.stage, stage=True)
        if new.stage
        else ledger.inputs._default_stage(state, new.type, new.imported)
    )
    ledger.stages._check_stage_open(
        state,
        stage,
        new.type,
        str(new.status),
        "pass --stage with an open stage",
        new.imported,
    )
    return stage


def _extras(new: NewEntry, kind: Kind) -> dict[str, object]:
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
    if new.desc:
        f["desc"] = new.desc
    return f


def _history(new: NewEntry) -> dict[str, object]:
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
    p.add_argument("--status", choices=ledger.model.STATUSES, default=None)
    p.add_argument(
        "--checked", default=None, metavar="TEXT",
        help="with --status done: how we know it worked (a test, a run, or the user "
        f"looked at it); without it the entry shows as `{ledger.status.NOT_CHECKED}`",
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
    repo: Path = ledger.inputs._repo(a)
    log(repo, ledger.model._name(a.who, "--who"), NewEntry.from_args(a))
    return 0


def log(repo: Path, who: str, new: NewEntry) -> str:
    """Logs the entry, prints its receipt; its id."""
    if not new.imported:  # history: its files may be gone, light mode had no stages
        if new.type == "stage":
            ledger.inputs._check_stages_allowed(repo)
        new = replace(new, ref=ledger.refs._check_refs(repo, new.ref))
    types: dict[str, str] = ledger.model.known_types(repo)
    clean, kind = check(new, types, ledger.model.own_event(repo))
    made: list[str] = []
    said: list[str] = []

    def events(state: ledger.model.State) -> list[dict[str, object]]:
        eid, f = build(clean, kind, state, types[new.type])
        made.append(eid)
        files, commits = ledger.git._trace_commits(repo, new.commit)
        if commits:
            from research_kit.scripts import trail  # every rk call loads this file

            f.update(files=files, commits=commits)
            f.update(trail.changes(repo, commits))
        tasks: list[dict[str, object]] = ledger.decisions._then_fields(
            state, who, new, eid, f
        )
        event: dict[str, object] = ledger.model.make_event(who, "add", eid, f)
        if new.type != "stage" or new.imported:
            return [event, *tasks]
        event["rules"] = ledger.rules.rule_stamps(repo)
        if not new.open:
            return [event]
        return [event, *ledger.model._claim_event(who, state, eid, said)]

    state: ledger.model.State = ledger.store.append(repo, events)
    e: ledger.model.Entry = state[made[0]]
    print(f"logged {e.id}: {e.title}{_where(e, state)}")
    _hints(e, state, new)
    if e.type == "stage" and not new.imported:
        _make_folders(repo, e, new)
    ledger.inputs._say(said)
    return e.id


# ---- the receipt --------------------------------------------------------------------


def _hints(e: ledger.model.Entry, state: ledger.model.State, new: NewEntry) -> None:
    if first := ledger.inputs.title_lead(e.title):
        print(
            f"hint: the title starts with {first}; begin with words and give the "
            "other entry with --link",
            file=sys.stderr,
        )
    ledger.decisions._say_then(state, e, new)
    if new.imported:
        return
    if e.type != "stage" and len(new.title.strip()) > ledger.model.TITLE_MAX:
        print(ledger.decisions.TITLE_CUT)
    ledger.decisions._note_replaces(state, e)


def _make_folders(repo: Path, e: ledger.model.Entry, new: NewEntry) -> None:
    """The folder of a new stage; only now, so that a refused add makes none."""
    name: str = ledger.model._stage_dir(e)
    folder: Path = repo / name
    there: str = " (uses the existing folder)" if new.open and folder.is_dir() else ""
    try:
        for sub in STAGE_DIRS:
            (folder / sub).mkdir(parents=True, exist_ok=True)
    except OSError as err:
        raise ledger.model.LedgerError(
            f"{e.id} is logged, but the folder {folder} could not be made: "
            f"{err.strerror}; make it by hand"
        ) from None
    print(f"folder {name} ({' '.join(f'{s}/' for s in STAGE_DIRS)}){there}")


def in_stage(e: ledger.model.Entry) -> str:
    """End of a receipt: the stage an entry went into; none for a stage itself."""
    return "" if e.type == "stage" else f" ({ledger.model._stage_word(e)})"


def _where(e: ledger.model.Entry, state: ledger.model.State) -> str:
    """End of the receipt of an add. A finished entry that links to a closed stage goes
    into no stage unless one is open: the receipt says why, else it looks forgotten."""
    if e.type == "stage" and e.status == "planned":
        return " (planned)"
    if e.type == "event":  # named, so that the user can object at once
        return f" (event, {ledger.model._stage_word(e)})"
    if not e.stage and e.type != "stage" and e.status not in ledger.model.OPEN_STATUSES:
        for x in (state.get(i) for i in e.links):
            if x is not None and x.type == "stage" and x.status == "done":
                return f" (no stage: {x.id} is closed)"
    return in_stage(e)
