"""Add and import.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path

from research_kit.scripts import ledger

# the subfolders of template/AGENTS.md 3.2 (pinned by test_stage_dirs_match_agents)
STAGE_DIRS: tuple[str, ...] = ("deliverables", "notes", "code", "chat")
NOTE_KEYS: str = (  # T-422: the task note form, ready to paste once filled in
    '--note "DELIVERABLE: <artifact at exact path> NOT IN SCOPE: <what to leave '
    'alone> CHECK: <command or none>"'
)
TASK_NOTE: str = (
    "add task needs --note: the deliverable and its scope, one to three lines "
    "(what comes out and where, what is not in it); the title alone does not "
    f"explain the task later; add it as:\n  {NOTE_KEYS}"
)
NO_DESC: str = (  # DB-106, D-162: add and supersede, imports exempt
    "an entry needs --desc: full sentences for a human reader (what, why, which "
    "files in words); --note stays the agent trace"
)


# ---- commands ---------------------------------------------------------------


def _add_step(
    a: argparse.Namespace, types: dict[str, str], own: str, key_links: bool = False
) -> Callable[[dict[str, ledger.model.Entry]], tuple[str, dict[str, object]]]:
    """Validate an add (what needs no ledger state now); the returned step checks
    the rest against a state and gives (new id, event fields). Shared by add and
    import. `own`: `own_event` of the repo. `key_links`: links "@KEY" pass unchecked
    (import resolves them)."""
    typ: str = ledger.model.check_type(a.type, types)
    event: bool = typ == "event" and not own  # D-641: a title is enough
    born: str = "done" if typ == "decision" or event else "open"
    # D-549: a long title is cut (the full text heads the note); imported rows and
    # stage names (a folder name) are still refused
    title, full = (
        (ledger.model._title(a.title), "")
        if a.imported or typ == "stage"
        else ledger.inputs._cut_title(a.title)
    )
    if a.imported:  # DB-93, D-209: no silent `lead`, no ending without a reason
        why: list[str] = []
        if not (a.owner or "").strip():
            why.append(
                "owner is required (who did or decided it; there is no default)"
            )
        end: str = a.status or born
        if end in ("done", "dropped") and not (a.note or "").strip() and not event:
            why.append(f"a {end} row needs a note: why it ended")
        if why:
            raise ledger.model.LedgerError("; ".join(why))
    if typ == "decision" and a.owner is None:
        raise ledger.model.LedgerError(
            "a decision needs --owner (who decided: user, lead or a teammate name)"
        )
    import_only: list[str] = [
        flag
        for flag, val in (
            ("--date", a.date),
            ("--legacy-id", a.legacy_id),
            ("--source", a.source),
        )
        if val is not None
    ]
    if a.status == "planned":
        raise ledger.model.LedgerError(
            "--status planned: a stage is planned by add stage <kind>-<topic> "
            "without --status; no other add and no import row sets it"
        )
    if a.status == "staged":  # D-50: one way in
        raise ledger.model.LedgerError(
            "--status staged: an entry is staged by rk staged ID --note TEXT --desc "
            "TEXT, no add sets it"
        )
    if a.status in ("superseded", "shelved"):  # shelved needs a reason: rk shelve
        import_only.append(f"--status {a.status}")
    if import_only and not a.imported:
        raise ledger.model.LedgerError(
            f"{', '.join(import_only)}: only with --imported"
        )
    # DB-106, D-162: every add; imports and events (D-641) exempt
    if not a.imported and not event and not ledger.inputs._desc_of(a):
        raise ledger.model.LedgerError(NO_DESC)
    ledger.decisions._check_decision(a, typ, f"'{title}'")
    why_f: dict[str, object] = (  # D-636; imported history: as it was
        ledger.decisions._why_fields(a, "" if a.imported else "add decision")
        if typ == "decision"
        else {}
    )
    if a.imported and not a.source:
        raise ledger.model.LedgerError("--imported needs --source FILE:LINE")
    if a.date is not None:
        try:
            date.fromisoformat(a.date)
        except ValueError:
            raise ledger.model.LedgerError(
                f"--date '{a.date}': want YYYY-MM-DD"
            ) from None
    new_stage: bool = typ == "stage" and not a.imported
    plain: str = "planned" if new_stage and not a.open else born
    status: str = a.status or plain
    if event and status in ledger.model.OPEN_STATUSES:
        raise ledger.model.LedgerError(
            f"--status {status}: an event has happened when it is logged; what is "
            'still to do is a task: add task "<title>" --note N --desc T'
        )
    if typ == "decision" and status in ledger.model.OPEN_STATUSES:
        raise ledger.model.LedgerError(
            "a decision is in force when logged (status done); an open question "
            'for the user is a deferred entry: add deferred "<question>" --owner '
            'user --desc "<text>"'
        )
    if new_stage and status != plain:
        raise ledger.model.LedgerError(
            f"--status {status}: a new stage is planned (add stage <kind>-<topic>) "
            "or opened with --open, and closed with stage-close; another status "
            "only with --imported"
        )
    if typ == "task" and not a.imported and not a.note.strip():
        raise ledger.model.LedgerError(TASK_NOTE)
    if (a.open or a.follows is not None) and not new_stage:
        raise ledger.model.LedgerError(
            "--open and --follows: only on a new stage, add stage <kind>-<topic> "
            "[--open] [--follows S-m]"
        )
    if (a.why is not None or a.why_by is not None or a.from_) and not a.open:
        raise ledger.model.LedgerError(
            "--why, --why-by and --from: a stage takes them when it opens (stage-open "
            "S-n, or add stage <kind>-<topic> --open)"
        )
    if a.next is not None and not event:
        raise ledger.model.LedgerError(
            "--next: only on add event, the next step for whoever goes on"
        )
    if (a.before is not None or a.after is not None) and (not new_stage or a.open):
        raise ledger.model.LedgerError(
            "--before/--after: only when a stage is planned (add stage "
            "<kind>-<topic>, without --open)"
        )
    if a.open and not ledger.model.PLAN_RE.match(title):
        raise ledger.model.LedgerError(
            f"stage title '{title}' with --open: want {ledger.stages.PLAN_FORM}, the "
            "NN is computed (letters, digits, _ . - in the topic)"
        )
    if new_stage and not a.open and ledger.model.STAGE_RE.match(title):
        raise ledger.model.LedgerError(
            f"stage title '{title}' has an NN: use <kind>-<topic>; the NN comes at "
            "stage-open; to open it now: rk add stage <kind>-<topic> --open --desc T"
        )
    if new_stage and not ledger.model.PLAN_RE.match(title):
        raise ledger.model.LedgerError(
            f"stage title '{title}' is not a stage name; want "
            f"{ledger.stages.PLAN_FORM} (letters, digits, _ . - in the topic)"
        )
    label: str | None = (
        ledger.inputs._label(a.label, "--label") if a.label is not None else None
    )
    milestone: str | None = ledger.inputs._milestone(a.milestone)
    # as close stores it, on what close takes
    checked: str = ledger.status._checked_of(a)
    if a.checked is not None and (
        a.status != "done" or born != "open" or typ == "stage"
    ):
        raise ledger.model.LedgerError(
            "--checked: only with --status done, and not on a decision, stage or event"
        )
    # the stand-in owner (DB-120) only here, after every refusal above
    owner: str = ledger.model._name(a.owner or "lead", "--owner")

    def step(state: dict[str, ledger.model.Entry]) -> tuple[str, dict[str, object]]:
        name: str = (
            ledger.model._title(ledger.stages._open_title(state, title, a.follows))
            if a.open
            else title
        )
        eid: str = ledger.model.next_id(state, types[typ])
        folder: list[str] = []
        if new_stage:  # the P- form of `_stage_dir` while planned
            pre: str = f"P-{ledger.model._num(eid)}-" if status == "planned" else ""
            folder = [f"pm/stages/{pre}{name}/"]
        refs: list[str] = list(dict.fromkeys([*folder, *a.ref]))
        links: list[str] = []  # "@KEY" links stay as given; import resolves them
        for x in a.link:  # T-422: a value may list several ids (A,B,C)
            links += (
                [x]
                if key_links and x.startswith("@")
                else ledger.inputs._links(state, [x])
            )
        stage: str = (
            ledger.model.resolve(state, a.stage, stage=True)
            if a.stage
            else ledger.inputs._default_stage(state, typ, a.imported)
        )
        ledger.stages._check_stage_open(  # imported history: as it was
            state, stage, typ, status, "pass --stage with an open stage", a.imported
        )
        if label is not None:
            ledger.inputs._check_label(state, label, eid)
        ledger.inputs._check_names(state, typ, name, a)
        f: dict[str, object] = {
            "type": typ,
            "title": name,
            "status": status,
            "owner": owner,
            "stage": stage,
            "note": ledger.inputs._full_note(full, a.note) if full else a.note,
            "links": list(dict.fromkeys(links)),
            "refs": refs,
            **why_f,
        }
        if a.open:
            f.update(
                ledger.record._opening(
                    state, a, "add stage --open", list(dict.fromkeys(links))
                )
            )
        if a.next is not None:
            f["next"] = ledger.inputs._one_line(a.next, "--next")
        if status == "done" and typ != "stage" and born == "open" and (
            checked or not a.imported
        ):
            f["checked"] = checked  # empty too (`proof`)
        if a.pin:  # design v2 3.1: a boolean and a string field, no new event
            f["pin"] = True
        if milestone is not None:
            f["milestone"] = milestone
        if label is not None:
            f["legacy_id"] = label
        if ledger.inputs._desc_of(a):
            f["desc"] = ledger.inputs._desc_of(a)
        if status == "planned":
            f["queue"] = ledger.status._queue_slot(state, a.before, a.after)
            if a.follows is not None:  # stage-open falls back to it
                ledger.stages._open_title(
                    state, name, a.follows
                )  # the target must have an NN
                f["follows"] = ledger.model.resolve(state, a.follows, stage=True)
        if a.imported:
            f["imported"] = True
            f["source"] = a.source
            if a.legacy_id is not None:
                f["legacy_id"] = a.legacy_id
            if a.date is not None:
                f["date"] = a.date
        return eid, f

    return step


def _cmd_add(a: argparse.Namespace) -> int:
    add_entry(a)
    return 0


def add_entry(a: argparse.Namespace) -> str:
    """rk add: log the entry, print its receipt; the new id (rk inbox take)."""
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    if a.type == "stage" and not a.imported:  # imported history: as it was
        ledger.inputs._check_stages_allowed(repo)
    if not a.imported:  # imported history may name files that are gone
        a.ref = ledger.refs._check_refs(repo, a.ref)
    step: Callable[[dict[str, ledger.model.Entry]], tuple[str, dict[str, object]]] = (
        _add_step(a, ledger.model.known_types(repo), ledger.model.own_event(repo))
    )
    if a.commit and a.type != "event":
        raise ledger.model.LedgerError(
            "--commit: only on add event (work that needs no task); on another entry "
            "rk close, staged, land or set --commit records it"
        )
    made: list[str] = []
    said: list[str] = []

    def build(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        eid, f = step(state)
        made.append(eid)
        files, commits = ledger.git._trace_commits(repo, a.commit)
        if commits:
            f.update(files=files, commits=commits)
            from research_kit.scripts import trail

            f.update(trail.changes(repo, commits))
        tasks: list[dict[str, object]] = ledger.decisions._then_fields(
            state, who, a, eid, f
        )
        ev: dict[str, object] = ledger.model.make_event(who, "add", eid, f)
        if f["type"] == "stage" and not a.imported:
            ev["rules"] = ledger.rules.rule_stamps(repo)
        if f["type"] == "stage" and f["status"] == "open" and not a.imported:
            return [ev, *ledger.model._claim_event(who, state, eid, said)]  # R3
        return [ev, *tasks]

    state: dict[str, ledger.model.Entry] = ledger.store.append(repo, build)
    e: ledger.model.Entry = state[made[0]]
    print(f"logged {e.id}: {e.title}{_add_tail(e, state)}")
    if first := ledger.inputs.title_lead(e.title):  # T-563
        print(
            f"hint: the title starts with {first}; begin with words and give the "
            "other entry with --link",
            file=sys.stderr,
        )
    ledger.decisions._say_then(state, e, a)
    if (
        not a.imported
        and e.type != "stage"
        and len(a.title.strip()) > ledger.model.TITLE_MAX
    ):
        print(ledger.decisions.TITLE_CUT)  # D-549
    if not a.imported:
        ledger.decisions._note_replaces(state, e)
    if e.type == "stage" and not a.imported:  # after the write: a refused add
        folder: Path = repo / ledger.model._stage_dir(e)  # makes no folder
        # D-119: `add stage --open` uses an NN folder that is there; say so
        there: str = " (uses the existing folder)" if a.open and folder.is_dir() else ""
        try:
            for sub in STAGE_DIRS:
                (folder / sub).mkdir(parents=True, exist_ok=True)
        except OSError as err:
            raise ledger.model.LedgerError(
                f"{e.id} is logged, but the folder {folder} could not be made: "
                f"{err.strerror}; make it by hand"
            ) from None
        dirs: str = " ".join(f"{s}/" for s in STAGE_DIRS)
        print(f"folder {ledger.model._stage_dir(e)} ({dirs}){there}")
    ledger.inputs._say(said)
    return e.id


IMPORT_STR_KEYS: tuple[str, ...] = (
    "type", "title", "source", "owner", "stage", "note", "status", "legacy_id", "label",
    "date", "key",
)
IMPORT_LIST_KEYS: tuple[str, ...] = ("link", "ref")
IMPORT_DESCRIPTION: str = """\
Import history as imported entries, all or nothing: every row of every FILE is
checked first; one bad row and nothing is written. Errors print as
FILE:LINE: message. Each FILE is JSON Lines: one JSON object per line, blank
lines skipped. Several FILEs are one batch, read in the order given: a stage
row in an earlier file can be named by "stage" in a later one (--dry-run too).
"stage" takes a stage id, title or code, never @KEY; the stage row must come
before the row that names it in the batch (earlier in the same file, or in a
file given earlier), a stage row further down fails with "no stage".
"""
IMPORT_EPILOG: str = """\
row keys (required: type, title, source; every value a string, link and ref a
list of strings):
  type       entry type: task, decision, stage, ... or a type declared in
             pm/kinds/
  title      one line, at most 160 characters
  source     where the row came from, e.g. "pm/living/TASKS.md:44"
  status     open (default; a decision: done), running, done, dropped,
             superseded or shelved (known, not planned now)
  owner      name, required (who did or decided it; no default)
  stage      a stage id, the exact title of one stage, its code (03b) or
             its label; default: no stage. A done (closed) stage refuses
             only a task or stage row that is open or running (such a row
             fails the whole batch); every other row may name it
             (backfill)
  note       free text; required for a done or dropped row, a decision
             without a status included (it is done): why it ended. The
             same two rules hold for rk add --imported
  legacy_id  the row's id in the old system; it is the entry's label
  label      same as legacy_id (give one of them): letters, digits, _ . - /,
             at most 40 characters; not checked for uniqueness
  date       YYYY-MM-DD, the original date (becomes the entry's created)
  link       entry ids or labels; "@KEY" names the row with that key in this
             batch (it may come later in the batch)
  ref        paths
  key        name for "@KEY" links: letters, digits, _ . - only; unique in
             the batch; not stored in the entry

A row already imported (same source and legacy_id, or same source and title
when it has no legacy_id), in the ledger or earlier in the batch, is refused.
Example FILE, one row per line (the task links the fetch by its key):
  {"type": "stage", "title": "01-pilot", "source": "A.md:3", "status": "done", "owner": "ann", "note": "ok"}
  {"type": "task", "title": "port", "source": "A.md:5", "owner": "ann", "link": ["@s20"]}
  {"type": "fetch", "title": "smith2020", "source": "A.md:9", "owner": "ann", "key": "s20"}
"""  # noqa: E501 (example rows stay one per line)


def _import_row(obj: object, who: str) -> argparse.Namespace:
    """A JSONL row as the namespace `add --imported` would have parsed."""
    if not isinstance(obj, dict):
        raise ledger.model.LedgerError("not a JSON object")
    unknown: list[str] = [k for k in obj if k not in IMPORT_STR_KEYS + IMPORT_LIST_KEYS]
    if unknown:
        raise ledger.model.LedgerError(f"unknown key {', '.join(map(repr, unknown))}")
    for key in ("type", "title", "source"):
        if key not in obj:
            raise ledger.model.LedgerError(f"missing key {key!r}")
    for key in IMPORT_STR_KEYS:
        if key in obj and not isinstance(obj[key], str):
            raise ledger.model.LedgerError(f"{key} must be a string")
    for key in IMPORT_LIST_KEYS:
        val: object = obj.get(key, [])
        if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
            raise ledger.model.LedgerError(f"{key} must be a list of strings")
    if obj.get("status", "open") not in ledger.model.STATUSES:
        raise ledger.model.LedgerError(
            f"status '{obj['status']}': one of {', '.join(ledger.model.STATUSES)}"
        )
    if "key" in obj:
        ledger.model._name(obj["key"], "key")
    row: dict[str, object] = dict(obj)
    if "label" in row:
        if "legacy_id" in row:
            raise ledger.model.LedgerError("give label or legacy_id, not both")
        row["legacy_id"] = ledger.inputs._label(str(row.pop("label")), "label")
    fields: dict[str, object] = {
        "who": who, "imported": True, "owner": None, "stage": None, "note": "",
        "link": [], "ref": [], "status": None, "legacy_id": None, "label": None,
        "date": None, "key": None, "open": False, "follows": None, "before": None,
        "after": None, "pin": False, "milestone": None,  # add's flags, no row keys
        "then": [], "then_task": [], "because": None, "rejected": None,  # same
        "why": None, "why_by": None, "from_": [], "next": None,  # same
        "checked": None,  # same
    }
    return argparse.Namespace(**{**fields, **row})


def _import_key(source: object, legacy: object, title: object) -> tuple[str, str, str]:
    """What the re-run guard compares: source plus legacy id, else title."""
    return str(source), "id" if legacy else "title", str(legacy or title)


def _import_summary(made: list[tuple[str, str, str]], dry: bool) -> list[str]:
    """One line per type (status counts, id range), then the total."""
    out: list[str] = []
    for typ in dict.fromkeys(t for t, _, _ in made):
        rows: list[tuple[str, str, str]] = [m for m in made if m[0] == typ]
        counts: str = ", ".join(
            f"{s} {sum(1 for r in rows if r[1] == s)}"
            for s in ledger.model.STATUSES
            if any(r[1] == s for r in rows)
        )
        out.append(f"{typ}: {len(rows)} ({counts}) {rows[0][2]}..{rows[-1][2]}")
    verb: str = "would be imported (dry run, nothing written)" if dry else "imported"
    return [*out, f"total {len(made)} {verb}"]


def _cmd_import(a: argparse.Namespace) -> int:
    repo: Path = ledger.inputs._repo(a)
    who: str = ledger.model._name(a.who, "--who")
    types: dict[str, str] = ledger.model.known_types(repo)
    own: str = ledger.model.own_event(repo)
    rows: list[tuple[str, bytes]] = []  # (FILE:LINE, line) over the whole batch
    errs: list[tuple[int, str]] = []  # (index into rows, message): sorted on print
    for file in a.files:
        try:
            raw: bytes = Path(file).read_bytes().removeprefix(b"\xef\xbb\xbf")  # BOM
        except OSError as e:
            raise ledger.model.LedgerError(f"{file}: {e.strerror}") from None
        lines: list[tuple[str, bytes]] = [
            (f"{file}:{n}", b) for n, b in enumerate(raw.split(b"\n"), 1) if b.strip()
        ]
        if not lines:
            errs.append((len(rows), f"{file}: no rows"))
        rows.extend(lines)
    made: list[tuple[str, str, str]] = []
    titles: list[str] = []  # DB-97: `<ID> <status> <title>` per entry, for --dry-run

    def plan(state: dict[str, ledger.model.Entry]) -> list[dict[str, object]]:
        events: list[dict[str, object]] = []
        seen: dict[tuple[str, str, str], str] = {
            _import_key(e.extra.get("source"), e.extra.get("legacy_id"), e.title): e.id
            for e in state.values()
            if e.extra.get("imported")
        }
        keys: dict[str, str] = {}  # row key -> FILE:LINE of its row
        ids: dict[str, str] = {}  # row key -> id given to its row
        linked: list[tuple[int, dict[str, object], list[str]]] = []
        for i, (where, bline) in enumerate(rows):
            try:
                try:
                    obj: object = json.loads(bline.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise ledger.model.LedgerError("not a JSON line") from None
                ns: argparse.Namespace = _import_row(obj, who)
                rkey: str | None = ns.key
                if rkey is not None:
                    if rkey in keys:
                        raise ledger.model.LedgerError(
                            f"duplicate key '{rkey}' (first at {keys[rkey]})"
                        )
                    keys[rkey] = where
                eid, f = _add_step(ns, types, own, key_links=True)(state)
                key: tuple[str, str, str] = _import_key(
                    f["source"], f.get("legacy_id"), f["title"]
                )
                if key in seen:
                    raise ledger.model.LedgerError(f"already imported as {seen[key]}")
                seen[key] = eid
                if rkey is not None:
                    ids[rkey] = eid
                ev: dict[str, object] = ledger.model.make_event(who, "add", eid, f)
                ledger.model._refuse_half(
                    ev
                )  # here too: the message then names the row
                ledger.model.fold([(i + 1, ev)], state)
                events.append(ev)
                made.append((str(f["type"]), str(f["status"]), eid))
                titles.append(f"{eid} {f['status']} {f['title']}")
                linked.append((i, f, ns.link))
            except ledger.model.LedgerError as e:
                errs.append((i, f"{where}: {e}"))
        for i, f, links in linked:  # "@KEY" -> id, now that every row has one
            out: list[str] = []
            for link in links:
                if link.startswith("@") and link[1:] not in keys:
                    errs.append((i, f"{rows[i][0]}: link {link}: no row with that key"))
                # a key whose row failed stays unresolved: the batch is refused
                out.append(ids.get(link[1:], link) if link.startswith("@") else link)
            f["links"] = list(dict.fromkeys(out))
        if errs:
            raise ledger.model.LedgerError("import refused")
        return events

    try:
        if a.dry_run:
            plan(ledger.store.load(repo))
        else:
            ledger.store.append(repo, plan)
    except ledger.model.LedgerError:
        if not errs:
            raise
        print("\n".join(m for _, m in sorted(errs, key=lambda x: x[0])))
        return 1
    if a.dry_run:
        print("\n".join(titles))
    print("\n".join(_import_summary(made, a.dry_run)))
    return 0


def _in_stage(e: ledger.model.Entry) -> str:
    """Receipt tail: the stage an entry went into; none for a stage itself."""
    return "" if e.type == "stage" else f" ({ledger.model._stage_word(e)})"


def _add_tail(e: ledger.model.Entry, state: dict[str, ledger.model.Entry]) -> str:
    """Receipt tail of an add. A closed entry linked to a closed stage gets no
    stage (the default is the open stage); say why. No `set --stage` hint: for
    an entry that is done a late fact belongs to the stage now open, and the
    closed stage's LEDGER.md is frozen. An open entry gets the plain tail (its
    stage is the default one, or none; it may be set into a closed stage)."""
    if e.type == "stage" and e.status == "planned":
        return " (planned)"
    if e.type == "event":  # D-641: named, so that the user can object at once
        return f" (event, {ledger.model._stage_word(e)})"
    if e.stage or e.type == "stage" or e.status in ledger.model.OPEN_STATUSES:
        return _in_stage(e)
    for x in (state.get(i) for i in e.links):
        if x is not None and x.type == "stage" and x.status == "done":
            return f" (no stage: {x.id} is closed)"
    return _in_stage(e)
