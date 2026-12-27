"""rk trail: what the trail from decision to commit lacks: commits without a task,
decisions still to carry out, tasks without a reason, repaired debts without a task, old
decisions with nothing before them.

--settle stores the task of such a commit in the ledger; the git history stays.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, git, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries

# ---- what the trail lacks -----------------------------------------------------------

SHOWN: int = 20  # lines per block of the text; --json has them all


def _left(state: core.entry.State, e: core.entry.Entry) -> str:
    """What decision `e` still waits for: its unfinished entries, or `later: ...`."""
    now: list[tuple[str, str]] = [
        (i, entry_types.status.shown_status(state, state[i]) if i in state else "open")
        for i in entry_types.status.then_ids(e)
    ]
    return ", ".join(
        f"{i} {s}" for i, s in now if s in (*ledger.constants.OPEN_STATUSES, "planned")
    ) or str(e.extra["then"])


def _on_trail(at: str, since: datetime | None, older: bool) -> bool:
    """Whether the time `at` counts: since the trail started, or any with `older`."""
    then: datetime | None = git.commits.when(at)
    return older or (since is not None and then is not None and then >= since)


def _needs_reason(e: core.entry.Entry, since: datetime | None, older: bool) -> bool:
    """Whether `e` is a task that should have a reason: one logged since the trail
    started, or any with `older`; not a dropped or an imported one."""
    if e.type != "task" or e.status == "dropped" or core.entry.is_imported(e):
        return False
    return _on_trail(e.created, since, older)


def _closed(events: list[core.change.Line]) -> dict[str, str]:
    """{entry: when it last became done here}, from the lines of the ledger in the order
    of their times; none for an entry that rk import brought in as done."""
    out: dict[str, str] = {}
    for _, ev in events:
        f: object = ev["f"]
        if not isinstance(f, dict) or f.get("status") != "done":
            continue
        if ev["ev"] != "add" or f.get("imported") is not True:
            out[str(ev["id"])] = str(ev["ts"])
    return out


class Named(TypedDict):
    """An entry by its id and title."""

    id: str
    title: str


class ToDo(Named):
    """A decision in force that is not carried out."""

    left: str  # what it still waits for


class Gap(TypedDict):
    """A commit without a task: the fields of `git.commits.Commit`."""

    hash: str
    short: str
    date: str
    subject: str
    tasks: list[str]
    source: str
    why: str


class Counts(TypedDict):
    """How many commits were judged, and how."""

    commits: int
    task: int  # with a task, those of `text` too
    text: int
    none: int
    gap: int


class Gaps(TypedDict):
    """What the trail lacks, from the entries and git alone."""

    since: str  # when the trail started, "" for never
    base: str  # the base branch
    older: bool
    why: str  # why no commits were judged, "" when they were
    counts: Counts
    gaps: list[Gap]
    to_do: list[ToDo]
    no_reason: list[Named]
    nothing: int  # decisions with nothing to do
    decisions: int  # those of which this is recorded


class Trail(Gaps):
    """`Gaps` and what needs the lines of the ledger too: what `rk trail --json`
    prints."""

    no_repair: list[Named]
    nothing_before: list[Named]  # stays last: `rk guide migrate-links` cuts it out


def gaps(
    repo: Path, state: core.entry.State, older: bool = False, stage: str = ""
) -> Gaps:
    """What the trail lacks: `gaps` (commits without a task), `to_do` (decisions in
    force that are not carried out), `no_reason` (tasks without a decision, debt or
    event of their own or of a task they link, since the trail started unless
    `older`), and the counts. `stage`: only its decisions and tasks; a commit without
    a task has no stage."""
    found, why = git.commits.judged_commits(repo, state, older)
    since: datetime | None = git.commits.trail_since(repo)
    mine: list[core.entry.Entry] = [
        e for e in state.values() if not stage or e.stage == stage
    ]
    decided: list[tuple[core.entry.Entry, str]] = [
        (e, entry_types.status.decision_state(state, e)) for e in mine
        if e.type == "decision" and e.status == "done"
    ]
    reasons: entry_types.basis.Reasons = entry_types.basis.Reasons(
        state, git.commits.rk_events(repo, state))
    how: list[str] = [c.source for c in found]
    states: list[str] = [s for _, s in decided]
    return {
        "since": since.isoformat() if since else "",
        "base": git.commits.base_branch(repo),
        "older": older,
        "why": why,  # no commits were judged, and why
        "counts": {
            "commits": len(found),
            "task": len(found) - how.count("none") - how.count("gap"),
            "text": how.count("text"),  # part of `task`
            "none": how.count("none"),
            "gap": how.count("gap"),
        },
        "gaps": [dataclasses.asdict(c) for c in found if c.source == "gap"],
        "to_do": [
            {"id": e.id, "title": e.title, "left": _left(state, e)}
            for e, s in decided if s == "to do"
        ],
        "no_reason": [
            {"id": e.id, "title": e.title} for e in reversed(mine)  # newest first
            if _needs_reason(e, since, older) and not reasons.of(e.id)[0]
        ],
        "nothing": states.count("nothing to do"),
        "decisions": len(states) - states.count(ledger.constants.NOT_RECORDED),
    }


def _no_repair(
    repo: Path, events: list[core.change.Line], state: core.entry.State, older: bool,
    stage: str,
) -> list[Named]:
    """The debts that are done and that no task says it repairs, newest first: closed
    since the trail started, or any with `older`; of `stage` only, when given."""
    since: datetime | None = git.commits.trail_since(repo)
    closed: dict[str, str] = _closed(events)
    repaired: dict[str, list[core.entry.Entry]] = entry_types.status.repairers(state)
    return [
        {"id": e.id, "title": e.title} for e in reversed([*state.values()])
        if (e.type, e.status) == ("debt", "done") and stage in ("", e.stage)
        and e.id not in repaired
        and e.id in closed and _on_trail(closed[e.id], since, older)
    ]


def _nothing_before(state: core.entry.State, stage: str) -> list[Named]:
    """The decisions in force with nothing above them in the trace, newest first; of
    `stage` only, when given."""
    return [
        {"id": e.id, "title": e.title}
        for e in reversed(entry_types.basis.nothing_before(state))
        if stage in ("", e.stage)
    ]


def _block(head: str, lines: list[str]) -> list[str]:
    """`head` and the first SHOWN of `lines` below it; nothing when there are none."""
    more: int = len(lines) - SHOWN
    return [
        head, *(f"  {x}" for x in lines[:SHOWN]),
        *([f"  {more} more: --json lists them all"] if more > 0 else []),
    ] if lines else []  # fmt: skip


def render(d: Trail) -> str:
    """The trail as text: the counts, then a block for each list that is not empty."""
    clip: Callable[[str], str] = entry_types.status.clip
    n: Counts = d["counts"]
    text: str = f" ({n['text']} only named in the text)" if n["text"] else ""
    head: str = (
        f"trail on {d['base']}, older commits too" if d["older"]
        else f"trail since {d['since'][:10]} on {d['base']}"
    )
    out: list[str] = [
        f"trail: {d['why']}" if d["why"] else
        f"{head}: {git.commits.count(n['commits'], 'commit')}, {n['task']} with a task"
        f"{text}, {n['none']} {'needs' if n['none'] == 1 else 'need'} none, "
        f"{git.commits.count(n['gap'], 'gap')}",
        *_block(
            "commits without a task (settle: rk trail --settle <hash>=T-<n>|none)",
            [f"{c['short']} {c['date'][:10]} {clip(c['subject'])}: {c['why']}"
             for c in d["gaps"]],
        ),
        *_block(
            "decisions still to carry out",
            [f"{e['id']} {e['left']}: {clip(e['title'])}" for e in d["to_do"]],
        ),
        *_block(
            "tasks without a decision or debt",
            [f"{e['id']} {clip(e['title'])}" for e in d["no_reason"]],
        ),
        *_block(
            "repaired debts without a task (name it: rk set T-<n> --fixes DB-<n>)",
            [f"{e['id']} {clip(e['title'])}" for e in d["no_repair"]],
        ),
        *_block(
            f"decisions with nothing before them: {len(d['nothing_before'])} "
            "(name what came before: rk set D-<n> --link <ID>)",
            [f"{e['id']} {clip(e['title'])}" for e in d["nothing_before"]],
        ),
    ]  # fmt: skip
    if d["decisions"]:
        of: str = git.commits.count(d["decisions"], "decision")
        out.append(f'"nothing to do": {d["nothing"]} of {of}')
    return "\n".join(out) + "\n"


# ---- rk trail -----------------------------------------------------------------------


def _gap(reader: git.commits.Reader, h: str, eid: str) -> str:
    """The short hash of commit `h`; refused unless it is a gap, has its task only
    from its text, or has the id of another entry whose number `eid` had too."""
    if not ledger.constants.HASH_RE.match(h):
        raise ledger.errors.LedgerError("want a commit hash (4 to 40 hex digits)")
    raws: list[git.commits.Raw] = git.commits.read_log(
        reader.repo, "--no-walk", h
    ) or []
    if not raws:
        raise ledger.errors.LedgerError(git.reading.no_commit(reader.repo, h))
    c: git.commits.Commit = reader.judge(raws[0], False)
    if c.source not in ("gap", "text") and (
        eid in c.tasks or not reader.may_be_of(raws[0], eid)
    ):
        raise ledger.errors.LedgerError(
            f"settled already ({', '.join(c.tasks) or 'none'}); one more task: "
            f"rk set T-<n> --commit {c.short}"
        )
    return c.short


def _tasks_of(
    repo: Path, state: core.entry.State, pairs: list[tuple[str, str]], own: str
) -> dict[str, str]:
    """The entry id, or "none", of each short hash in `pairs`; refuses them all, each
    with its reason, when one cannot be settled so. `own`: `own_event` of the repo."""
    reader: git.commits.Reader = git.commits.Reader(repo, state)
    out: dict[str, str] = {}
    errs: list[str] = []
    for h, to in pairs:
        try:
            eid: str = to if to == "none" else entry_types.naming.resolve(state, to)
            short: str = _gap(reader, h, eid)
            if eid == "none" and own:
                raise ledger.errors.LedgerError(
                    f"{own}, so rk has no event here to hold it; name a task"
                )
            if eid != "none" and state[eid].type == "stage":
                raise ledger.errors.LedgerError("a stage records no commits")
            if short in out:
                raise ledger.errors.LedgerError("this commit is given twice")
            out[short] = eid
        except ledger.errors.LedgerError as e:
            errs.append(f"--settle {h}={to}: {e}")
    if errs:
        raise arguments.checks.refuse(errs)
    return out


def _no_task(
    repo: Path, state: core.entry.State, shorts: list[str], own: str
) -> tuple[str, dict[str, object]]:
    """The id and fields of an event that holds commits which need no task, as rk add
    event --commit logs it."""
    title: str = f"no task needed: {git.commits.count(len(shorts), 'commit')}"
    types: dict[str, str] = project.config.known_types(repo)
    new, kind = entries.add.check(
        arguments.request.NewEntry("event", title), types, own
    )
    eid, f = entries.add.build(new, kind, state, types["event"])
    files, commits = git.reading.trace_commits(repo, shorts)
    f.update(files=files, commits=commits, **git.commits.changes(repo, commits))
    return eid, f


def settle(repo: Path, who: str, pairs: list[tuple[str, str]]) -> list[str]:
    """Store the task of commits that name none, as `rk set T-5 --commit` does:
    (hash, "T-5"), or (hash, "none") for one that needs no task. One write, any
    refusal refuses all; the receipts."""
    own: str = project.config.own_event(repo)
    said: list[str] = []

    def build(state: core.entry.State) -> list[dict[str, object]]:
        """One event for each entry that gets commits; fills `said`."""
        by: dict[str, list[str]] = {}
        for short, eid in _tasks_of(repo, state, pairs, own).items():
            by.setdefault(eid, []).append(short)
            if eid != "none":
                said.append(f"settled {short}: {eid} {state[eid].title}")
        free: list[str] = by.pop("none", [])
        out: list[dict[str, object]] = [
            project.session.make_event(
                who, "set", i, git.reading.trace_fields(repo, state, state[i], shorts)
            )
            for i, shorts in by.items()
        ]
        if free:
            new, f = _no_task(repo, state, free, own)
            out.append(project.session.make_event(who, "add", new, f))
            said.append(f"settled {', '.join(free)}: none ({new} {f['title']})")
        return out

    persistence.writing.append(repo, build)
    return said


def _pair(value: str) -> tuple[str, str]:
    """A value of --settle as (hash, task or "none"); refuses one without both."""
    h, _, to = value.partition("=")
    if not h or not to:
        raise ledger.errors.LedgerError(f"--settle {value}: want HASH=T-5 or HASH=none")
    return h, to


def main(argv: list[str]) -> int:
    """`rk trail ...`"""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk trail",
        description="What the trail lacks: commits without a task, decisions still to "
        "carry out, tasks without a decision or debt, repaired debts without a task; "
        "with --older also decisions with nothing before them.",
    )
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    p.add_argument("--older", action="store_true",
                   help="also what is older than the commit hook; there an id "
                   "anywhere in the message counts")
    p.add_argument("--stage", metavar="S-n", help="only its decisions, tasks and debts")
    p.add_argument("--json", action="store_true", help="all of it as one JSON line")
    p.add_argument("--settle", nargs="+", metavar="HASH=T-n|none",
                   help="store the task of these commits, or that they need none")
    p.add_argument("--who", default="lead", help="who settles")
    a: argparse.Namespace = p.parse_args(argv)
    if a.settle and (a.older or a.stage or a.json):
        p.error("--settle goes without --older, --stage and --json")
    try:
        repo: Path = arguments.checks.repo_of(a)
        if a.settle:
            who: str = entry_types.naming.valid_name(a.who, "--who")
            print("\n".join(settle(repo, who, [_pair(x) for x in a.settle])))
            return 0
        events: list[core.change.Line] = persistence.reading.read_events(repo)
        state: core.entry.State = entry_types.fold.fold(events)
        stage: str = (
            entry_types.naming.resolve(state, a.stage, stage=True) if a.stage else ""
        )
        data: Trail = {
            **gaps(repo, state, a.older, stage),
            "no_repair": _no_repair(repo, events, state, a.older, stage),
            "nothing_before": _nothing_before(state, stage) if a.older else [],
        }
    except ledger.errors.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(data) + "\n" if a.json else render(data))
    return 0
