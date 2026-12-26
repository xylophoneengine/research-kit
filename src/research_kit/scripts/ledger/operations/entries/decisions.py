"""What follows from a decision, why it was made, and which one it replaces.

A part of the ledger store: __init__.py lists all of them.

The options --then, --then-task, --because and --rejected of rk add, set and supersede
stand here, and the reading of a decision's own words that it replaces another one.
"""

from __future__ import annotations

import argparse
import sys

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, project
from research_kit.scripts.ledger.core import entry_types

THEN_TYPES: tuple[str, ...] = ("task", "debt", "deferred", "stage")


def out_of_force(state: core.entry.State, e: core.entry.Entry) -> str:
    """That decision `e` is not in force and what to do instead, '' for one that is and
    for another entry."""
    if e.type != "decision" or e.status == "done":
        return ""
    new: str = entry_types.basis.chain_of(state, e.id)[-1]
    way: str = "rk add decision logs it again"
    if state[new].status == "done":
        way = f"{new} stands in its place"
    return f"{e.id} is {e.status}, not in force: {way}"


# ---- what follows from a decision, and why it was made (D-636) ----------------------
def check_decision(
    a: argparse.Namespace | arguments.request.NewEntry, typ: str, what: str
) -> bool:
    """Whether one of the four decision options is given; refused on another type."""
    given: bool = bool(
        a.then or a.then_task or a.because is not None or a.rejected is not None
    )
    if given and typ != "decision":
        raise ledger.errors.LedgerError(
            f"{what} is {entry_types.naming.with_article(typ)}: --then, --then-task, "
            "--because "
            "and --rejected go only on a decision"
        )
    return given


def why_fields(
    a: argparse.Namespace | arguments.request.NewEntry, need: str = ""
) -> dict[str, object]:
    """--because and --rejected as fields. `need`: what is refused without --then and
    --because (a decision, set --type decision), as the refusal names it."""
    f: dict[str, object] = {}
    errs: list[str] = []
    if need and not a.then and not a.then_task:
        errs.append(f"{need} needs --then: {ledger.constants.THEN_FORMS}")
    if need and a.because is None:
        errs.append(
            f"{need} needs --because: what triggered it, in the user's words where "
            "there are any"
        )
    for key in ("because", "rejected"):
        text: str | None = getattr(a, key)
        if text is None:
            continue
        if not text.strip():
            errs.append(f"--{key} needs text")
        f[key] = arguments.checks.no_placeholder(text.strip(), f"--{key}")
    if errs:
        raise arguments.checks.refuse(errs)
    return f


def then_fields(
    state: core.entry.State,
    who: str,
    a: argparse.Namespace | arguments.request.NewEntry,
    eid: str,
    f: dict[str, object],
) -> list[dict[str, object]]:
    """--then and --then-task of decision `eid`: puts `then` into `f`, its ids into
    the `links` of `f`, where a stage of the `then` it replaces leaves, and returns
    the add lines of the tasks that --then-task makes, for the same write. Nothing
    given: nothing done."""
    if not a.then and not a.then_task:
        return []
    ids, text = _follows(state, a)
    old: core.entry.Entry | None = state.get(eid)  # add and supersede: none
    tasks: list[dict[str, object]] = _tasks(
        state, who, a.then_task, eid, str(f.get("stage", old.stage if old else ""))
    )
    ids += [str(t["id"]) for t in tasks]
    f["then"] = text or ", ".join(dict.fromkeys(ids))
    links: object = f.get("links", old.links if old else [])
    have: list[str] = links if isinstance(links, list) else []
    # set: a stage of the old `then` leaves, else the decision could sign it off later
    # (not one that --link gives now); another id may be a link given by hand
    gone: set[str] = {
        i for i in (entry_types.status.then_ids(old) if old else [])
        if i in state and state[i].type == "stage"
    } - set(arguments.checks.real_links(state, a.link))
    now: list[str] = core.entry.union(
        [x for x in have if x not in gone or x in ids], ids
    )
    if ids or now != have:
        f["links"] = now
    return tasks


def _follows(
    state: core.entry.State, a: argparse.Namespace | arguments.request.NewEntry
) -> tuple[list[str], str]:
    """What --then names: the ids of entries, or the one text "later: ..." or
    "nothing: ...". Refuses both at once, and an entry that carries out nothing."""
    ids: list[str] = []
    said: list[str] = []
    for value in a.then:
        word, _, text = value.partition(":")
        word = word.strip().lower()
        if word in ("later", "nothing"):
            said.append(f"{word}: {_then_text(word, text)}")
            continue
        try:
            ids += arguments.checks.real_links(state, [value], "--then")
        except ledger.errors.LedgerError as err:
            raise ledger.errors.LedgerError(
                f"{err}; --then takes {ledger.constants.THEN_FORMS}"
            ) from None
    for i in ids:
        if state[i].type not in THEN_TYPES:
            raise ledger.errors.LedgerError(
                f"--then {i}: {i} is {entry_types.naming.with_article(state[i].type)}; "
                "a "
                f"decision is carried out by a {', '.join(THEN_TYPES[:-1])} or "
                f"{THEN_TYPES[-1]}"
            )
    if said and (ids or a.then_task or len(said) > 1):
        raise ledger.errors.LedgerError(
            f'--then "{said[0]}" stands alone: no entries, no --then-task and no '
            "second text beside it"
        )
    if not (ids or said or a.then_task):
        raise ledger.errors.LedgerError(f"--then needs {ledger.constants.THEN_FORMS}")
    return ids, "".join(said)


def _then_text(word: str, text: str) -> str:
    """The text behind "later:" or "nothing:" on one line; refuses an empty one."""
    line: str = " ".join(arguments.checks.no_placeholder(text, "--then").split())
    if not line:
        what: str = "where it goes on" if word == "later" else "why"
        raise ledger.errors.LedgerError(f'--then {word}: say {what}, "{word}:<{what}>"')
    return line


def _tasks(
    state: core.entry.State, who: str, titles: list[str], eid: str, home: str
) -> list[dict[str, object]]:
    """The events that add a task for each of `titles`, from decision `eid`: into its
    stage `home`, unless no work can go into that."""
    st: core.entry.Entry | None = state.get(home)
    stage: str = (
        st.id if st is not None and st.status in ("open", "planned")
        else arguments.checks.default_stage(state, "task", False)
    )
    prefix: str = ledger.constants.BUILTIN_TYPES["task"]
    first: int = core.change.num(entry_types.naming.next_id(state, prefix))
    events: list[dict[str, object]] = []
    for n, given in enumerate(titles, first):
        title, full = arguments.checks.cut_title(
            arguments.checks.no_placeholder(given, "--then-task")
        )
        note: str = f"from {eid}"
        events.append(project.session.make_event(who, "add", f"{prefix}-{n}", {
            "type": "task", "title": title, "status": "open", "owner": "lead",
            "stage": stage,
            "note": arguments.checks.full_note(full, note) if full else note,
            "links": [eid], "refs": [], "rests_on": eid,
        }))  # fmt: skip
    return events


def say_then(
    state: core.entry.State,
    e: core.entry.Entry,
    a: argparse.Namespace | arguments.request.NewEntry,
) -> None:
    """Receipt of --then and --then-task: what follows, entries with their status."""
    if not a.then and not a.then_task:
        return
    now: list[str] = [
        f"{i} {entry_types.status.shown_status(state, state[i])}"
        for i in entry_types.status.then_ids(e)
    ]
    print(f"  then: {', '.join(now) or e.extra['then']}")
    if any(len(t.strip()) > ledger.constants.TITLE_MAX for t in a.then_task):
        print(ledger.constants.TITLE_CUT)  # D-549


def note_replaces(state: core.entry.State, e: core.entry.Entry) -> None:
    """T-222 stretch (CORE-L 2, QW-1): decision `e` whose title, note or desc
    says it supersedes, replaces or overrides a decision still in force gets one
    stderr `note:` line naming rk supersede. Information only, never refused."""
    if e.type != "decision":
        return
    named: list[str] = sorted(
        {
            x
            for text in (e.title, e.note, e.desc)
            for x in entry_types.wording.says_replaces(text)
        },
        key=core.change.num,
    )
    live: list[str] = [
        i for i in named
        if i != e.id and (x := state.get(i)) is not None
        and x.type == "decision" and x.status == "done"
    ]
    if live:
        print(
            f"note: {e.id} says it replaces {', '.join(live)}, still in force: rk "
            'supersede D-<n> "<title>" --owner NAME --desc TEXT --then WHAT '
            "--because TEXT replaces one and marks it superseded",
            file=sys.stderr,
        )
