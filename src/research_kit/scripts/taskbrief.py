"""rk task-brief T-n --to <name> [--round N]: the teammate brief of one task
(W8, D-417).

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
from types import ModuleType
from typing import Any, TextIO

COMMANDS: tuple[str, ...] = ("task-brief",)  # rk.py dispatches it
TEMPLATE: Path = Path(__file__).resolve().parents[1] / "template" / "task-brief.md"
ROLES: dict[str, str] = {  # name prefix -> role (the roster of `rk guide team`)
    "jr": "junior", "sr": "senior", "exp": "expert", "arch": "architect",
    "crit": "critic", "blind": "critic",
}
NAME_RE: re.Pattern[str] = re.compile(r"([a-z]+)\d+(?:-\d+)*")
KEY_RE: re.Pattern[str] = re.compile(r"(?:^|(?<=\s))(DELIVERABLE|NOT IN SCOPE|CHECK):")
SLOT_RE: re.Pattern[str] = re.compile(r"\[\[([a-z]+)\]\]")
WORKING: tuple[str, ...] = ("open", "staged", "running")  # what brief-check accepts

# what a harness does with no tier line of its CLI for the role (the one source:
# rk.py's tier_of reads it too)
NO_TIER: dict[str, str] = {
    "codex": "Codex picks the model",
    "opencode": "the subagent runs on the session's model",
    "vibe": "the worker runs on the session's model",
}

# rk.py's loader of a file next to it (`_load_sibling`), put here when rk.py loads
# this file (DB-172: one copy of the load-by-path code)
LOAD: list[Callable[[str, str], ModuleType]] = []

# (cli, model, effort) of a role in a repo for a harness; rk.py's `repo_tier`
Tier = Callable[[Path, str, str], tuple[str, str, str]]


def _sibling(name: str, file: str) -> ModuleType:
    if not LOAD:
        raise ImportError(f"taskbrief.py needs rk.py's loader for {file}")
    return LOAD[0](name, file)


class Refused(Exception):
    """A call rk task-brief refuses: its message, exit 2."""


def note_template(tid: str, replace: bool) -> str:
    """T-422: the command that sets a task note right, ready to paste after the
    placeholders are filled; --note-replace when a note is there (--note would only
    add a line under the wrong one)."""
    flag: str = "--note-replace" if replace else "--note"
    return (
        f'rk set {tid} {flag} "DELIVERABLE: <artifact at exact path> NOT IN SCOPE: '
        '<what to leave alone> CHECK: <command or none>"'
    )


def parse_note(note: str, tid: str, title: str = "") -> tuple[str, str, str]:
    """(deliverable, not in scope, check) of a task note: the keys DELIVERABLE: and
    NOT IN SCOPE:, then CHECK: when there is one ('none' when not), each once, in
    this order, the note starting with the first. The full text a cut title left
    as the first line (D-549: longer than `title`, starting with it) is skipped,
    key words in it too (crit1 M1). Refused otherwise, with the command that fixes
    it on a line of its own (T-422)."""
    if not note.strip():
        raise Refused(
            f"{tid} has no note, and the brief is built from it; set it with:\n"
            f"  {note_template(tid, False)}"
        )
    fix: str = f"; set it with:\n  {note_template(tid, True)}"
    first, sep, rest = note.partition("\n")
    if title and sep and len(first.strip()) > len(title) and first.startswith(title):
        note = rest  # the keys are read below the full title only
    hits: list[re.Match[str]] = list(KEY_RE.finditer(note))
    keys: list[str] = [m.group(1) for m in hits]
    if keys not in (
        ["DELIVERABLE", "NOT IN SCOPE"], ["DELIVERABLE", "NOT IN SCOPE", "CHECK"]
    ) or note[:hits[0].start()].strip():
        raise Refused(
            f"{tid}: the task note needs the keys DELIVERABLE: and NOT IN SCOPE: "
            "(then CHECK: when there is one), in this order, each once, the note "
            f"starting with DELIVERABLE:{fix}"
        )
    ends: list[int] = [m.start() for m in hits[1:]] + [len(note)]
    parts: list[str] = [
        " ".join(note[m.end():end].split()) for m, end in zip(hits, ends)
    ]
    if not all(parts):
        raise Refused(f"{tid}: a key of the task note has no text{fix}")
    return parts[0], parts[1], parts[2] if len(parts) > 2 else "none"


def role_of(name: str) -> str:
    """The role a teammate name stands for (its prefix: jr, sr, exp, arch, crit or
    blind, then a number; a reused name has -2 and so on)."""
    m: re.Match[str] | None = NAME_RE.fullmatch(name)
    if m is None or m.group(1) not in ROLES:
        raise Refused(
            f"--to {name}: a teammate name is jr, sr, exp, arch, crit or blind and a "
            "number (jr1, sr2, exp1, arch1, crit1, blind3; a reused name gets -2)"
        )
    return ROLES[m.group(1)]


def reports_dir(ledger: ModuleType, repo: Path, state: dict[str, Any], e: Any) -> Path:
    """The report folder of task `e`: its stage's notes/team/, else
    pm/logs/team/<date>-<token>/ (`rk guide brief`, Report folders)."""
    stage: Any = state.get(e.stage) if e.stage else None
    if stage is not None:
        return repo / ledger._stage_dir(stage).rstrip("/") / "notes" / "team"
    tok: str = ledger.token(state, ledger.session_id())
    return repo / "pm" / "logs" / "team" / (
        time.strftime("%Y-%m-%d") + (f"-{tok}" if tok else "")
    )


def pick_round(reports: Path, name: str, given: int | None) -> int:
    """`given`, else the lowest N >= 1 with no `<name>-r<N>.md` and no
    `<name>-brief-*-r<N>.md` in `reports`; a given round whose files exist is
    refused (a file is never overwritten)."""

    def taken(n: int) -> bool:
        return (reports / f"{name}-r{n}.md").exists() or any(
            reports.glob(f"{name}-brief-*-r{n}.md")
        )

    if given is None:
        n: int = 1
        while taken(n):
            n += 1
        return n
    if taken(given):
        raise Refused(
            f"round {given} of {name} is taken in {reports}: a file is never "
            "overwritten; leave out --round for the next free one"
        )
    return given


def _show(ledger: ModuleType, repo: Path, tid: str) -> str:
    """`rk show <tid>`: the task entry and one line per linked decision."""
    out: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc: int = ledger.main(["show", tid, "--repo", str(repo)])
    if rc != 0:
        raise Refused(f"rk show {tid} failed")
    return out.getvalue().rstrip("\n")


def render(
    template: str, harness: str, setup: dict[str, str], values: dict[str, str]
) -> str:
    """`template` for the repo's `setup` (ledger.core_values, for its rk:when parts,
    and `sandbox`, on or off, for its rk:sandbox parts, D-692) and for `harness`
    (guide.py: its parts, the verb forms), then each [[key]] filled from `values` in
    one pass, so a value is never read as a token. A missing or
    unknown git policy is `user commits`, as core section 7 says: "" would keep the
    parts of every policy, and they contradict each other."""
    guide: ModuleType = _sibling("rk_guide", "guide.py")
    text: str = guide.select_setup(template, {**setup, "git": setup["git"] or "user"})
    text = guide.select(
        text, "sandbox", ("on", "off"), lambda names: setup["sandbox"] in names
    )
    return SLOT_RE.sub(lambda m: values[m.group(1)], guide.render(text, harness))


def read_append(file: str) -> str:
    """T-422 `--append FILE`: the file's text, read before anything is written; a
    missing, unreadable or empty file is refused."""
    try:
        text: str = Path(file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        why: str = getattr(err, "strerror", None) or str(err)
        raise Refused(f"--append {file}: {why}") from None
    if not text.strip():
        raise Refused(f"--append {file}: the file is empty")
    return text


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
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    try:
        return _run(ledger, a, tier)
    except (Refused, ledger.LedgerError) as e:
        print(f"refused: {e}")
        return 2
    except (ValueError, OSError) as e:  # a broken capability file or template
        print(f"rk task-brief: {e}", file=sys.stderr)
        return 1


def _run(ledger: ModuleType, a: argparse.Namespace, tier: Tier) -> int:
    if a.round is not None and a.round < 1:
        raise Refused("--round starts at 1")
    role: str = role_of(a.to)
    who: str = ledger._name(a.who, "--who")
    repo: Path = (
        ledger.find_repo(a.repo, explicit=True) if a.repo
        else ledger.find_repo(Path.cwd())
    )
    state: dict[str, Any] = ledger.load(repo)
    e: Any = state[ledger.resolve(state, a.task)]
    if e.type != "task":
        raise Refused(f"{e.id} is a {e.type}: a brief is for a task")
    if e.status not in WORKING:
        raise Refused(
            f"{e.id} is {e.status}: only an open, staged or running task gets a "
            "brief (rk reopen it first)"
        )
    ledger._check_stage_startable(state, e)  # a planned or shelved stage: refused
    deliverable, scope, check = parse_note(e.note, e.id, e.title)
    extra: str = read_append(a.append) if a.append is not None else ""
    reports: Path = reports_dir(ledger, repo, state, e)
    rnd: int = pick_round(reports, a.to, a.round)
    caps: ModuleType = _sibling("rk_caps", "caps.py")
    harness: str = caps.detect()
    setup: dict[str, str] = ledger.core_values(repo)
    setup["sandbox"] = "off" if ledger.sandbox_off(repo) else "on"
    text: str = render(TEMPLATE.read_text(encoding="utf-8"), harness, setup, {
        "name": a.to, "role": role, "deliverable": deliverable, "task": e.id,
        "show": _show(ledger, repo, e.id), "scope": scope, "check": check,
        "reports": reports.as_posix(), "round": str(rnd),
    })
    if extra:  # T-422: the lead's lines (Team, scratch folder, appends) at the end
        text = text.rstrip("\n") + "\n" + extra.rstrip("\n") + "\n"
    reports.mkdir(parents=True, exist_ok=True)
    path: Path = reports / f"{a.to}-brief-{e.id}-r{rnd}.md"
    started: list[str] = []

    def unwrite() -> None:
        """DB-269: no brief without its start. The file is this call's own ("x"
        never opens one that exists), so removing it restores the state before
        the call, and a rerun gets the same round."""
        path.unlink(missing_ok=True)

    def build(st: dict[str, Any]) -> list[dict[str, object]]:
        cur: Any = st[e.id]
        if cur.status == "running":
            return []
        started.append(f"started {cur.id}: {cur.title}")
        return [ledger.make_event(who, "set", cur.id, {"status": "running"})]

    # the file first, the start last: a failed render or write leaves the task as
    # it was (the brief's `rk show` lines show it before the start; brief-check
    # marks it running anyway); a failed write or start takes the file away again
    fh: TextIO = path.open("x", encoding="utf-8", newline="\n")  # never overwrites
    try:
        with fh:
            fh.write(text)
    except BaseException:
        unwrite()
        raise
    ledger.append(repo, build, undo=unwrite)  # undo: only before the start is in
    cli, model, effort = tier(repo, role, harness)
    for line in started:
        print(line)
    if model:
        print(f"tier {role}: {cli}, {model}, effort {effort}")
    else:  # Codex, opencode or Vibe with no tier line of their CLI for the role
        print(f"no {harness} tier line for {role}: {NO_TIER[harness]}")
    rc: int = 0
    if extra:  # T-422: the appended text is checked as rk brief-check checks a brief
        rc = ledger.main(
            ["brief-check", str(path), "--repo", str(repo), "--who", who]
        )
    if rc:  # crit1 M2: the file is written and the task runs; name the way out
        print(
            f"the brief is written and {e.id} is running: fix the appended lines "
            "in the file below with your file tool, then send it (a rerun "
            "writes the next round)"
        )
    print(path.resolve())  # T-422: the path alone, last: no parsing needed
    return 2 if rc else 0
