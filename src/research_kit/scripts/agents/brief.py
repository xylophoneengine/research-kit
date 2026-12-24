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
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from research_kit.scripts import agents, constants, harness, ledger
from research_kit.scripts.hook import guard
from research_kit.scripts.ledger import core, stage_ops

COMMANDS: tuple[str, ...] = ("task-brief",)  # rk.py dispatches it
TEMPLATE: Path = Path(__file__).resolve().parents[2] / "template" / "task-brief.md"
ROLES: dict[str, str] = {  # name prefix -> role (the roster of `rk guide team`)
    "jr": "junior", "sr": "senior", "exp": "expert", "arch": "architect",
    "crit": "critic", "blind": "critic",
}
NAME_RE: re.Pattern[str] = re.compile(r"([a-z]+)\d+(?:-\d+)*")
KEY_RE: re.Pattern[str] = re.compile(r"(?:^|(?<=\s))(DELIVERABLE|NOT IN SCOPE|CHECK):")
SLOT_RE: re.Pattern[str] = re.compile(r"\[\[([a-z]+)\]\]")
WORKING: tuple[str, ...] = ("open", "staged", "running")  # what brief-check accepts

# (cli, model, effort) of a role in a repo for a harness; rk.py's `repo_tier`
Tier = Callable[[Path, str, str], tuple[str, str, str]]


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


def reports_dir(repo: Path, state: dict[str, Any], e: Any) -> Path:
    """The report folder of task `e`: its stage's notes/team/, else
    pm/logs/team/<date>-<token>/ (`rk guide brief`, Report folders)."""
    stage: Any = state.get(e.stage) if e.stage else None
    if stage is not None:
        return repo / core.model._stage_dir(stage).rstrip("/") / "notes" / "team"
    tok: str = stage_ops.sessions.token(state, core.model.session_id())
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


def _show(repo: Path, tid: str) -> str:
    """`rk show <tid>`: the task entry and one line per linked decision."""
    out: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc: int = ledger.cli.main(["show", tid, "--repo", str(repo)])
    if rc != 0:
        raise Refused(f"rk show {tid} failed")
    return out.getvalue().rstrip("\n")


def render(
    template: str, tool: str, setup: dict[str, str], values: dict[str, str]
) -> str:
    """`template` for the repo's `setup` (core.config.core_values, for its rk:when
    parts, and `sandbox`, on or off, for its rk:sandbox parts, D-692) and for `harness`
    (guide.py: its parts, the verb forms), then each [[key]] filled from `values` in
    one pass, so a value is never read as a token. A missing or
    unknown git policy is `user commits`, as core section 7 says: "" would keep the
    parts of every policy, and they contradict each other."""
    text: str = agents.guide.select_setup(
        template, {**setup, "git": setup["git"] or "user"}
    )
    text = agents.guide.select(
        text, "sandbox", ("on", "off"), lambda names: setup["sandbox"] in names
    )
    return SLOT_RE.sub(lambda m: values[m.group(1)], agents.guide.render(text, tool))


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
    try:
        return _run(a, tier)
    except (Refused, core.model.LedgerError) as e:
        print(f"refused: {e}")
        return 2
    except (ValueError, OSError) as e:  # a broken capability file or template
        print(f"rk task-brief: {e}", file=sys.stderr)
        return 1


def _run(a: argparse.Namespace, tier: Tier) -> int:
    if a.round is not None and a.round < 1:
        raise Refused("--round starts at 1")
    role: str = role_of(a.to)
    who: str = core.model._name(a.who, "--who")
    repo: Path = (
        core.model.find_repo(a.repo, explicit=True) if a.repo
        else core.model.find_repo(Path.cwd())
    )
    state: dict[str, Any] = core.store.load(repo)
    e: Any = state[core.model.resolve(state, a.task)]
    if e.type != "task":
        raise Refused(f"{e.id} is a {e.type}: a brief is for a task")
    if e.status not in WORKING:
        raise Refused(
            f"{e.id} is {e.status}: only an open, staged or running task gets a "
            "brief (rk reopen it first)"
        )
    core.stage._check_stage_startable(
        state, e
    )  # a planned or shelved stage: refused
    deliverable, scope, check = parse_note(e.note, e.id, e.title)
    extra: str = read_append(a.append) if a.append is not None else ""
    reports: Path = reports_dir(repo, state, e)
    rnd: int = pick_round(reports, a.to, a.round)
    tool: str = harness.detect()
    setup: dict[str, str] = core.config.core_values(repo)
    setup["sandbox"] = "off" if core.config.sandbox_off(repo) else "on"
    text: str = render(TEMPLATE.read_text(encoding="utf-8"), tool, setup, {
        "name": a.to, "role": role, "deliverable": deliverable, "task": e.id,
        "show": _show(repo, e.id), "scope": scope, "check": check,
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
        return [core.model.make_event(who, "set", cur.id, {"status": "running"})]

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
    core.store.append(repo, build, undo=unwrite)  # undo: only before the start is in
    cli, model, effort = tier(repo, role, tool)
    for line in started:
        print(line)
    if model:
        print(f"tier {role}: {cli}, {model}, effort {effort}")
    else:  # Codex, opencode or Vibe with no tier line of their CLI for the role
        print(f"no {tool} tier line for {role}: {constants.NO_TIER[tool]}")
    rc: int = 0
    if extra:  # T-422: the appended text is checked as rk brief-check checks a brief
        rc = ledger.cli.main(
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


TOKEN_SEP_RE: re.Pattern[str] = re.compile(r"[\s,]+")
BRIEF_RE: re.Pattern[str] = re.compile(r"^[ \t]*DELIVERABLE:", re.M)
TASK_LINE_RE: re.Pattern[str] = re.compile(r"^[ \t]*TASK:(.*)$", re.M)
SHELL_FENCE_RE: re.Pattern[str] = re.compile(r"[ \t]*```[ \t]*([^`\s]*)")
# `<path>`, `...`: a line to fill in (`sort <in >out` is none: a space before `>`)
FILL_IN_RE: re.Pattern[str] = re.compile(r"<\w(?:[^<>]*[^<>\s])?>|\.\.\.|…")


def _leads_own(line: str) -> bool:
    """`line` says the lead runs it; "tell the lead what it prints" does not."""
    said: str = r"\blead (?:will |then )?runs?\b|\brun by the lead\b|\bto the lead as\b"
    return re.search(said, line, re.I) is not None


def _brief_commands(text: str) -> list[list[str]]:
    """What a brief orders to run, as blocks of lines: each shell block (or one
    without a mark) and, of each CHECK: line, the `inline code` of more than one
    word (a line without any: its words up to where prose goes on); not a block
    below a line, or a `;` clause of a CHECK: line, that says the lead runs it."""
    blocks: list[list[str]] = []
    fenced: bool = False
    judged: bool = False
    above: str = ""  # the last line with text outside a block
    for line in text.splitlines():
        m: re.Match[str] | None = SHELL_FENCE_RE.match(line)
        if fenced:
            if m and not m[1]:
                fenced = False
            elif judged:
                blocks[-1].append(line.strip().removeprefix("$ "))
        elif m:
            fenced = True
            marks: tuple[str, ...] = ("", "sh", "bash", "zsh", "shell", "console")
            judged = m[1].lower() in marks and not _leads_own(above)
            if judged:
                blocks.append([])
        elif line.strip():
            above = line
            if not line.startswith("CHECK:"):
                continue
            # clauses, cut at a `;` that is not inside code
            for n, clause in enumerate(re.findall(r"(?:`[^`]*`|[^;])+", line[6:])):
                if _leads_own(clause):
                    continue
                found: list[str] = re.findall(r"`([^`]+)`", clause)
                if not n and "`" not in line:
                    prose: str = r" \(|: |(?<![.\s])[.,](?: |$)"
                    found = re.split(prose, clause.strip())[:1]
                blocks.extend([c] for c in found if len(c.split()) > 1)
    return blocks


def _guard_notes(text: str, repo: Path) -> list[str]:
    """T-604: a note for each command of the brief that the teammate-line guard
    would refuse, judged by the guard's own function (guard.team._team_why); three at
    most, then their count. A warning only: whatever fails, there is none."""
    hits: dict[str, str] = {}
    try:
        if core.config.sandbox_off(repo):
            return []
        for block in _brief_commands(text):
            for line in block:
                words: list[str] = line.split()
                while words and constants.ASSIGN.match(words[0]):
                    del words[0]
                # prose, output, comments: no program (or cd) comes first
                if (
                    not words
                    or FILL_IN_RE.search(line)
                    or not (words[0] == "cd" or shutil.which(words[0]))
                ):
                    if "<<" in line or line.endswith("\\"):
                        break  # what follows belongs to this line
                    continue
                part: str = guard.team._team_why(line, str(repo), str(repo))
                if part == "a part the guard cannot read":
                    break  # an open quote or heredoc: what follows may be inside it
                if part:
                    hits[guard.team._team_cut(line.split())] = part
                if line.endswith("\\"):
                    break  # what follows belongs to this line
    except Exception:  # a warning never makes the brief check fail
        return []
    notes: list[str] = [
        "note: a teammate's guard will refuse this line of the brief: "
        f"{cut}{'' if part == cut else f' ({part})'}; see `rk guide helper`"
        for cut, part in list(hits.items())[:3]
    ]
    if len(hits) > 3:
        notes.append(f"note: +{len(hits) - 3} more")
    return notes


def _cmd_brief_check(a: argparse.Namespace) -> int:
    """Hook gate: rc 0 pass (open tasks named on TASK: lines -> running), 2 refuse.

    Only a brief (a line starting with DELIVERABLE:) is checked; no ledger = pass.
    --follow-up (a message to a worker, DB-242, D-499): the same refusals; an open
    task starts as usual, a staged or running one is checked and not moved.
    T-422: `rk brief-check FILE` reads the brief from FILE, else from stdin.
    T-601: a brief that passes gets the notes of _guard_notes.
    """
    if a.file is not None:
        try:
            text: str = Path(a.file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as err:
            why: str = getattr(err, "strerror", None) or str(err)
            raise core.model.LedgerError(f"brief-check {a.file}: {why}") from None
    else:
        text = sys.stdin.read()
    if not BRIEF_RE.search(text):
        return 0
    try:
        repo: Path = ledger.inputs._repo(a)
    except core.model.LedgerError:
        return 0
    who: str = core.model._name(a.who, "--who")
    lines: list[str] = [m.group(1) for m in TASK_LINE_RE.finditer(text)]
    ids: list[str] = []
    problems: list[str] = []
    out: list[str] = []
    starts: tuple[str, ...] = ("open",) if a.follow_up else ("open", "staged")

    def build(state: dict[str, core.model.Entry]) -> list[dict[str, object]]:
        labels: dict[
            str, list[core.model.Entry]
        ] = {}  # --label labels; legacy ids never
        for x in state.values():
            lab: str | bool | None = x.extra.get("legacy_id")
            if isinstance(lab, str) and not core.model._imported(x):
                labels.setdefault(lab, []).append(x)
        for line in lines:
            # ids by form anywhere, as before
            ids.extend(ledger.constants.ANY_ID_RE.findall(line))
            for w in TOKEN_SEP_RE.split(line.strip()):  # leading refs only: the
                w = w.strip("(),:;.")  # first token neither id nor label ends
                if ledger.constants.ANY_ID_RE.fullmatch(w):
                    continue
                hits: list[core.model.Entry] = labels.get(w, [])
                if not hits:
                    break
                if len(hits) > 1:  # only via hand edits: --label is unique
                    problems.append(str(core.model._ambiguous(w, hits)))
                else:
                    ids.append(hits[0].id)
        ids[:] = dict.fromkeys(ids)
        if not ids and not problems:
            problems.append("no TASK: line naming a task")
        for eid in ids:
            e: core.model.Entry | None = state.get(eid)
            if e is None:
                problems.append(f"{eid} unknown")
            elif e.type != "task":
                problems.append(f"{eid} is not a task")
            elif not core.model._is_open(e):
                problems.append(f"{eid} is {e.status}")
            elif e.status in starts:  # the one this call would start
                try:
                    core.stage._check_stage_startable(state, e)
                except core.model.LedgerError as err:
                    problems.append(f"{eid}: {err}")
        if problems:
            return []
        started: list[core.model.Entry] = [
            state[i] for i in ids if state[i].status in starts
        ]
        out.extend(f"started {e.id}: {e.title}" for e in started)
        return [
            core.model.make_event(who, "set", e.id, {"status": "running"})
            for e in started
        ]

    try:
        core.store.append(repo, build)
    except core.model.LedgerError as e:
        print(f"refused: {e}")
        return 2
    if problems:
        print(
            f"refused: {'; '.join(problems)}. A brief (a message with a "
            "DELIVERABLE: line) needs a TASK: line naming an open task by its id "
            "or by its label, first on the line (TASK: T-<n> or TASK: 03b/W2). "
            "A work item that already has a task is reused, not added again: "
            "rk set <label> --owner <teammate>. Else open one: "
            'rk add task "<work item>" --owner <teammate> '
            f'{ledger.constants.NOTE_KEYS} '
            '--desc "<text>" --label '
            "<stage code>/<item> [--stage S-n]. Messages without a DELIVERABLE: "
            "line are not checked."
        )
        return 2
    for line in out + _guard_notes(text, repo):
        print(line)
    return 0
