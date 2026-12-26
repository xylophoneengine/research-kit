"""rk task-brief T-n --to <name> [--round N]: the teammate brief of one task
(W8, D-417). rk brief-check, which every brief passes before it is sent, stands in
brief_check.py.

The lead in any agent tool gets the same brief without a hook: the task's note holds
`DELIVERABLE: ... NOT IN SCOPE: ...[ CHECK: ...]`, the brief template
(template/task-brief.md, the guide format of guide.py) holds everything else, and the
harness parts come from the detected tool. The brief is written to the report folder
of the task's stage (else pm/logs/team/<date>-<token>/) and the task is marked running
as `rk brief-check` marks it; the output passes `rk brief-check` (arch4 I4, R10).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from research_kit.scripts import agents, constants, harness, ledger
from research_kit.scripts.ledger import arguments, core, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries, stages

TEMPLATE: Path = Path(__file__).resolve().parents[2] / "template" / "task-brief.md"
ROLES: dict[str, str] = {  # name prefix -> role (the roster of `rk guide team`)
    "jr": "junior", "sr": "senior", "exp": "expert", "arch": "architect",
    "crit": "critic", "blind": "critic",
}
NAME_RE: re.Pattern[str] = re.compile(r"([a-z]+)\d+(?:-\d+)*")
KEY_RE: re.Pattern[str] = re.compile(r"(?:^|(?<=\s))(DELIVERABLE|NOT IN SCOPE|CHECK):")
SLOT_RE: re.Pattern[str] = re.compile(r"\[\[([a-z]+)\]\]")
# the questions for a critic in `rk guide team`: their first line and the list below it
QUESTIONS_RE: re.Pattern[str] = re.compile(r"^Every critic .*:\n(?:- .*\?\n)+", re.M)
WORKING: tuple[str, ...] = ("open", "staged", "running")  # what gets a brief

# (cli, model, effort) of a role in a repo for a harness; rk.py's `repo_tier`
Tier = Callable[[Path, str, str], tuple[str, str, str]]


# ---- the note of a task -------------------------------------------------------------


def note_template(tid: str, replace: bool) -> str:
    """T-422: the command that sets a task note right, ready to paste after the
    placeholders are filled; --note-replace when a note is there (--note would only
    add a line under the wrong one)."""
    flag: str = "--note-replace" if replace else "--note"
    return (
        f'rk set {tid} {flag} "DELIVERABLE: <artifact at exact path> NOT IN SCOPE: '
        '<what to leave alone> CHECK: <command or none>"'
    )


def parse_note(note: str, tid: str, title: str = "") -> dict[str, str]:
    """The slots `deliverable`, `scope` and `check` of a task note: the keys
    DELIVERABLE: and NOT IN SCOPE:, then CHECK: when there is one ('none' when not),
    each once, in this order, the note starting with the first. The full texts that cut
    titles left (D-549) are skipped, key words in them too (crit1 M1): the lines of rk
    set, and a first line that is longer than `title` and starts with it. Refused
    otherwise, with the command that fixes it on a line of its own (T-422)."""
    if not note.strip():
        raise ledger.errors.LedgerError(
            f"{tid} has no note, and the brief is built from it; set it with:\n"
            f"  {note_template(tid, False)}"
        )
    fix: str = f"; set it with:\n  {note_template(tid, True)}"
    note = "\n".join(
        x for x in note.split("\n") if not x.startswith(ledger.constants.TITLE_LINE)
    )
    first, sep, rest = note.partition("\n")
    if title and sep and len(first.strip()) > len(title) and first.startswith(title):
        note = rest  # the keys are read below the full title only
    hits: list[re.Match[str]] = list(KEY_RE.finditer(note))
    keys: list[str] = [m.group(1) for m in hits]
    if keys not in (
        ["DELIVERABLE", "NOT IN SCOPE"], ["DELIVERABLE", "NOT IN SCOPE", "CHECK"]
    ) or note[:hits[0].start()].strip():
        raise ledger.errors.LedgerError(
            f"{tid}: the task note needs the keys DELIVERABLE: and NOT IN SCOPE: "
            "(then CHECK: when there is one), in this order, each once, the note "
            f"starting with DELIVERABLE:{fix}"
        )
    ends: list[int] = [m.start() for m in hits[1:]] + [len(note)]
    parts: list[str] = [
        " ".join(note[m.end():end].split()) for m, end in zip(hits, ends)
    ]
    if not all(parts):
        raise ledger.errors.LedgerError(
            f"{tid}: a key of the task note has no text{fix}"
        )
    return {"check": "none", **dict(zip(("deliverable", "scope", "check"), parts))}


# ---- the teammate, the report folder and the round ----------------------------------


def role_of(name: str) -> str:
    """The role a teammate name stands for (its prefix: jr, sr, exp, arch, crit or
    blind, then a number; a reused name has -2 and so on)."""
    m: re.Match[str] | None = NAME_RE.fullmatch(name)
    if m is None or m.group(1) not in ROLES:
        raise ledger.errors.LedgerError(
            f"--to {name}: a teammate name is jr, sr, exp, arch, crit or blind and a "
            "number (jr1, sr2, exp1, arch1, crit1, blind3; a reused name gets -2)"
        )
    return ROLES[m.group(1)]


def reports_dir(repo: Path, state: core.entry.State, e: core.entry.Entry) -> Path:
    """The report folder of task `e`: its stage's notes/team/, else
    pm/logs/team/<date>-<token>/ (`rk guide brief`, Report folders)."""
    stage: core.entry.Entry | None = state.get(e.stage) if e.stage else None
    if stage is not None:
        return repo / entry_types.stage.stage_dir(stage).rstrip("/") / "notes" / "team"
    tok: str = stages.sessions.token(state, project.session.session_id())
    return repo / "pm" / "logs" / "team" / (
        time.strftime("%Y-%m-%d") + (f"-{tok}" if tok else "")
    )


def pick_round(reports: Path, name: str, given: int | None) -> int:
    """`given`, else the lowest N >= 1 with no `<name>-r<N>.md` and no
    `<name>-brief-*-r<N>.md` in `reports`; a given round whose files exist is
    refused (a file is never overwritten)."""

    def taken(n: int) -> bool:
        """Whether round `n` has a report or a brief."""
        return (reports / f"{name}-r{n}.md").exists() or any(
            reports.glob(f"{name}-brief-*-r{n}.md")
        )

    if given is None:
        n: int = 1
        while taken(n):
            n += 1
        return n
    if taken(given):
        raise ledger.errors.LedgerError(
            f"round {given} of {name} is taken in {reports}: a file is never "
            "overwritten; leave out --round for the next free one"
        )
    return given


# ---- the text of a brief ------------------------------------------------------------


def _show(repo: Path, tid: str) -> str:
    """`rk show <tid>`: the task entry and one line per linked decision."""
    out: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc: int = ledger.cli.main(["show", tid, "--repo", str(repo)])
    if rc != 0:
        why: str = out.getvalue().strip().removeprefix("error: ")
        raise ledger.errors.LedgerError(f"rk show {tid} failed: {why}")
    return out.getvalue().rstrip("\n")


def render(
    template: str, tool: str, setup: dict[str, str], values: dict[str, str]
) -> str:
    """`template` for the repo's `setup` (project.config.core_values, for its rk:when
    parts, and `sandbox`, on or off, for its rk:sandbox parts, D-692), for the role in
    `values` (its rk:role parts) and for `tool` (guide.py: its parts, the verb forms),
    then each [[key]] filled from `values` in one pass, so a value is never read as a
    token. A missing or
    unknown git policy is `user commits`, as core section 7 says: "" would keep the
    parts of every policy, and they contradict each other."""
    text: str = agents.guide.select_setup(
        template, {**setup, "git": setup["git"] or "user"}
    )
    text = agents.guide.select(
        text, "sandbox", ("on", "off"), lambda names: setup["sandbox"] in names
    )
    text = agents.guide.select(
        text, "role", ROLES.values(), lambda names: values["role"] in names
    )
    return SLOT_RE.sub(lambda m: values[m.group(1)], agents.guide.render(text, tool))


def critic_questions() -> str:
    """What every critic answers before bugs, as `rk guide team` says it (T-958)."""
    guide: Path = agents.guide.GUIDES / "team.md"
    m: re.Match[str] | None = QUESTIONS_RE.search(guide.read_text(encoding="utf-8"))
    if m is None:
        raise ValueError(f"{guide}: no questions for a critic")
    return m.group().rstrip("\n")


def read_append(file: str | None) -> str:
    """T-422 `--append FILE`: the lead's lines (Team, scratch folder, appends), read
    before anything is written; "" without the option, an empty file is refused."""
    if file is None:
        return ""
    text: str = agents.brief_check.read_text(file, "--append")
    if not text.strip():
        raise ledger.errors.LedgerError(f"--append {file}: the file is empty")
    return text


# ---- rk task-brief ------------------------------------------------------------------


def main(argv: list[str], tier: Tier) -> int:
    """`rk task-brief T-n --to NAME [--round N] [--append FILE]`; exit 0, 2 for a
    refusal (also when the brief with the appended text fails the brief check; the
    file is written then), 1 for a template or capability file that cannot be
    read. `tier(repo, role)` is rk.py's. The last line is the brief's path alone."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk task-brief", allow_abbrev=False,
        description="Write the teammate brief of one open task into its report "
        "folder and print its path.",
    )
    p.add_argument("task", help="the task: its id or label")
    p.add_argument("--to", required=True, metavar="NAME",
                   help="the teammate: jr1, sr2, exp1, arch1, crit1, blind3")
    p.add_argument("--round", type=int, default=None, metavar="N",
                   help="the report round (default: the next free one)")
    p.add_argument("--append", default=None, metavar="FILE",
                   help="add this file's text at the end of the brief (the Team "
                   "line, the scratch folder, the appends); the result is "
                   "checked as rk brief-check checks a brief")
    p.add_argument("--repo", type=Path, default=None)
    p.add_argument("--who", default="lead")
    a: argparse.Namespace = p.parse_args(argv)
    try:
        return _run(a, tier)
    except ledger.errors.LedgerError as e:
        print(f"refused: {e}")
        return 2
    except (ValueError, OSError) as e:  # a broken capability file or template
        print(f"rk task-brief: {e}", file=sys.stderr)
        return 1


def _run(a: argparse.Namespace, tier: Tier) -> int:
    """Checks, writes the brief, starts its task, prints the receipt; the exit code."""
    if a.round is not None and a.round < 1:
        raise ledger.errors.LedgerError("--round starts at 1")
    role: str = role_of(a.to)
    who: str = entry_types.naming.valid_name(a.who, "--who")
    repo: Path = arguments.checks.repo_of(a)
    state: core.entry.State = persistence.reading.load(repo)
    e: core.entry.Entry = _task(state, a.task)
    slots: dict[str, str] = parse_note(e.note, e.id, e.title)
    extra: str = read_append(a.append)
    reports: Path = reports_dir(repo, state, e)
    rnd: int = pick_round(reports, a.to, a.round)
    tool: str = harness.detect()
    setup: dict[str, str] = project.config.core_values(repo)
    setup["sandbox"] = "off" if project.config.sandbox_off(repo) else "on"
    text: str = render(TEMPLATE.read_text(encoding="utf-8"), tool, setup, {
        **slots, "name": a.to, "role": role, "task": e.id, "show": _show(repo, e.id),
        "reports": reports.as_posix(), "round": str(rnd),
        "questions": critic_questions(),
    })
    if extra:
        text = text.rstrip("\n") + "\n" + extra.rstrip("\n") + "\n"
    path: Path = reports / f"{a.to}-brief-{e.id}-r{rnd}.md"
    started: list[str] = _write_and_start(repo, who, e.id, path, text)
    _say_tier(role, tool, tier(repo, role, tool), started)
    rc: int = _check_appended(repo, who, e.id, path) if extra else 0
    print(path.resolve())  # T-422: the path alone, last: no parsing needed
    return rc


def _task(state: core.entry.State, ref: str) -> core.entry.Entry:
    """The task that `ref` names; refuses another entry, a finished task and one of a
    planned or shelved stage."""
    e: core.entry.Entry = state[entry_types.naming.resolve(state, ref)]
    if e.type != "task":
        raise ledger.errors.LedgerError(
            f"{e.id} is of type {e.type}: a brief is for a task"
        )
    if e.status not in WORKING:
        raise ledger.errors.LedgerError(
            f"{e.id} is {e.status}: only an open, staged or running task gets a "
            "brief (rk reopen it first)"
        )
    entry_types.stage.check_startable(state, e)
    return e


def _write_and_start(
    repo: Path, who: str, tid: str, path: Path, text: str
) -> list[str]:
    """Writes the brief and marks its task running; the line that says so, none when it
    ran already.

    The file first, the start last: a failed render or write leaves the task as it was
    (the brief's `rk show` lines show it before the start; brief-check marks it running
    anyway); a failed write or start takes the file away again."""
    started: list[str] = []

    def unwrite() -> None:
        """DB-269: no brief without its start. The file is this call's own ("x"
        never opens one that exists), so removing it restores the state before
        the call, and a rerun gets the same round."""
        path.unlink(missing_ok=True)

    def start(state: core.entry.State) -> list[dict[str, object]]:
        """The event that starts the task, none when it runs; a staged one is taken up
        again, and the debts it repairs with it."""
        e: core.entry.Entry = state[tid]
        if e.status == "running":
            return []
        events, lines = entries.changes.start(who, state, [e])
        started.extend(lines)
        return events

    path.parent.mkdir(parents=True, exist_ok=True)
    fh: TextIO = path.open("x", encoding="utf-8", newline="\n")  # never overwrites
    try:
        with fh:
            fh.write(text)
    except BaseException:
        unwrite()
        raise
    persistence.writing.append(
        repo, start, undo=unwrite
    )  # undo: only before the start is in
    return started


def _say_tier(
    role: str, tool: str, tier: tuple[str, str, str], started: list[str]
) -> None:
    """The receipt: the task that started, and the model the teammate gets."""
    cli, model, effort = tier
    for line in started:
        print(line)
    if model:
        print(f"tier {role}: {cli}, {model}, effort {effort}")
    else:  # Codex, opencode or Vibe with no tier line of their CLI for the role
        print(f"no {tool} tier line for {role}: {constants.NO_TIER[tool]}")


def _check_appended(repo: Path, who: str, tid: str, path: Path) -> int:
    """T-422: the brief with the lead's lines goes through rk brief-check; exit code 2
    when it does not pass."""
    if not ledger.cli.main(
        ["brief-check", str(path), "--repo", str(repo), "--who", who]
    ):
        return 0
    # crit1 M2: the file is written and the task runs; name the way out
    print(
        f"the brief is written and {tid} is running: fix the appended lines "
        "in the file below with your file tool, then send it (a rerun "
        "writes the next round)"
    )
    return 2
