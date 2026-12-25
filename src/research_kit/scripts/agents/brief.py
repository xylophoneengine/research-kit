"""rk task-brief T-n --to <name> [--round N]: the teammate brief of one task
(W8, D-417); and rk brief-check, which every brief passes before it is sent.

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
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TextIO

from research_kit.scripts import agents, constants, harness, ledger
from research_kit.scripts.hook import guard
from research_kit.scripts.ledger import core, entry_ops, stage_ops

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


def _read_text(file: str | None, what: str) -> str:
    """The text of `file`, None: of stdin. One that cannot be read or is not UTF-8 is
    refused, in a line that begins with `what`."""
    try:
        if file is not None:
            return Path(file).read_text(encoding="utf-8")
        text: str = sys.stdin.read()
        text.encode("utf-8")  # under the C locale stdin lets a wrong byte pass
        return text
    except UnicodeError:
        why: str = "not UTF-8 text; save it as UTF-8"
    except OSError as err:
        why = err.strerror or str(err)
    raise core.model.LedgerError(f"{what} {file or 'stdin'}: {why}")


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
    each once, in this order, the note starting with the first. The full text a cut
    title left as the first line (D-549: longer than `title`, starting with it) is
    skipped, key words in it too (crit1 M1). Refused otherwise, with the command that
    fixes it on a line of its own (T-422)."""
    if not note.strip():
        raise core.model.LedgerError(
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
        raise core.model.LedgerError(
            f"{tid}: the task note needs the keys DELIVERABLE: and NOT IN SCOPE: "
            "(then CHECK: when there is one), in this order, each once, the note "
            f"starting with DELIVERABLE:{fix}"
        )
    ends: list[int] = [m.start() for m in hits[1:]] + [len(note)]
    parts: list[str] = [
        " ".join(note[m.end():end].split()) for m, end in zip(hits, ends)
    ]
    if not all(parts):
        raise core.model.LedgerError(f"{tid}: a key of the task note has no text{fix}")
    return {"check": "none", **dict(zip(("deliverable", "scope", "check"), parts))}


# ---- the teammate, the report folder and the round ----------------------------------


def role_of(name: str) -> str:
    """The role a teammate name stands for (its prefix: jr, sr, exp, arch, crit or
    blind, then a number; a reused name has -2 and so on)."""
    m: re.Match[str] | None = NAME_RE.fullmatch(name)
    if m is None or m.group(1) not in ROLES:
        raise core.model.LedgerError(
            f"--to {name}: a teammate name is jr, sr, exp, arch, crit or blind and a "
            "number (jr1, sr2, exp1, arch1, crit1, blind3; a reused name gets -2)"
        )
    return ROLES[m.group(1)]


def reports_dir(repo: Path, state: core.model.State, e: core.model.Entry) -> Path:
    """The report folder of task `e`: its stage's notes/team/, else
    pm/logs/team/<date>-<token>/ (`rk guide brief`, Report folders)."""
    stage: core.model.Entry | None = state.get(e.stage) if e.stage else None
    if stage is not None:
        return repo / core.model.stage_dir(stage).rstrip("/") / "notes" / "team"
    tok: str = stage_ops.sessions.token(state, core.model.session_id())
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
        raise core.model.LedgerError(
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
        raise core.model.LedgerError(f"rk show {tid} failed: {why}")
    return out.getvalue().rstrip("\n")


def render(
    template: str, tool: str, setup: dict[str, str], values: dict[str, str]
) -> str:
    """`template` for the repo's `setup` (core.config.core_values, for its rk:when
    parts, and `sandbox`, on or off, for its rk:sandbox parts, D-692) and for `tool`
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


def read_append(file: str | None) -> str:
    """T-422 `--append FILE`: the lead's lines (Team, scratch folder, appends), read
    before anything is written; "" without the option, an empty file is refused."""
    if file is None:
        return ""
    text: str = _read_text(file, "--append")
    if not text.strip():
        raise core.model.LedgerError(f"--append {file}: the file is empty")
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
    except core.model.LedgerError as e:
        print(f"refused: {e}")
        return 2
    except (ValueError, OSError) as e:  # a broken capability file or template
        print(f"rk task-brief: {e}", file=sys.stderr)
        return 1


def _run(a: argparse.Namespace, tier: Tier) -> int:
    """Checks, writes the brief, starts its task, prints the receipt; the exit code."""
    if a.round is not None and a.round < 1:
        raise core.model.LedgerError("--round starts at 1")
    role: str = role_of(a.to)
    who: str = core.model.valid_name(a.who, "--who")
    repo: Path = (
        core.model.find_repo(a.repo, explicit=True) if a.repo
        else core.model.find_repo(Path.cwd())
    )
    state: core.model.State = core.store.load(repo)
    e: core.model.Entry = _task(state, a.task)
    slots: dict[str, str] = parse_note(e.note, e.id, e.title)
    extra: str = read_append(a.append)
    reports: Path = reports_dir(repo, state, e)
    rnd: int = pick_round(reports, a.to, a.round)
    tool: str = harness.detect()
    setup: dict[str, str] = core.config.core_values(repo)
    setup["sandbox"] = "off" if core.config.sandbox_off(repo) else "on"
    text: str = render(TEMPLATE.read_text(encoding="utf-8"), tool, setup, {
        **slots, "name": a.to, "role": role, "task": e.id, "show": _show(repo, e.id),
        "reports": reports.as_posix(), "round": str(rnd),
    })
    if extra:
        text = text.rstrip("\n") + "\n" + extra.rstrip("\n") + "\n"
    path: Path = reports / f"{a.to}-brief-{e.id}-r{rnd}.md"
    started: list[str] = _write_and_start(repo, who, e.id, path, text)
    _say_tier(role, tool, tier(repo, role, tool), started)
    rc: int = _check_appended(repo, who, e.id, path) if extra else 0
    print(path.resolve())  # T-422: the path alone, last: no parsing needed
    return rc


def _task(state: core.model.State, ref: str) -> core.model.Entry:
    """The task that `ref` names; refuses another entry, a finished task and one of a
    planned or shelved stage."""
    e: core.model.Entry = state[core.model.resolve(state, ref)]
    if e.type != "task":
        raise core.model.LedgerError(
            f"{e.id} is of type {e.type}: a brief is for a task"
        )
    if e.status not in WORKING:
        raise core.model.LedgerError(
            f"{e.id} is {e.status}: only an open, staged or running task gets a "
            "brief (rk reopen it first)"
        )
    core.stage.check_startable(state, e)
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
    debts: entry_ops.repairs.Debts = entry_ops.repairs.Debts(who)

    def unwrite() -> None:
        """DB-269: no brief without its start. The file is this call's own ("x"
        never opens one that exists), so removing it restores the state before
        the call, and a rerun gets the same round."""
        path.unlink(missing_ok=True)

    def start(state: core.model.State) -> list[dict[str, object]]:
        """The event that starts the task, none when it runs; a staged one is taken up
        again, and the debts it repairs with it."""
        e: core.model.Entry = state[tid]
        if e.status == "running":
            return []
        events: list[dict[str, object]] = debts.follow(
            state, [core.model.make_event(who, "set", e.id, {"status": "running"})]
        )
        started.extend([f"started {e.id}: {e.title}", *debts.lines(e.id)])
        return events

    path.parent.mkdir(parents=True, exist_ok=True)
    fh: TextIO = path.open("x", encoding="utf-8", newline="\n")  # never overwrites
    try:
        with fh:
            fh.write(text)
    except BaseException:
        unwrite()
        raise
    core.store.append(repo, start, undo=unwrite)  # undo: only before the start is in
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


# ---- the commands a brief orders ----------------------------------------------------

SHELL_FENCE_RE: re.Pattern[str] = re.compile(r"[ \t]*```[ \t]*([^`\s]*)")
SHELLS: tuple[str, ...] = ("", "sh", "bash", "zsh", "shell", "console")
# `<path>`, `...`: a line to fill in (`sort <in >out` is none: a space before `>`)
FILL_IN_RE: re.Pattern[str] = re.compile(r"<\w(?:[^<>]*[^<>\s])?>|\.\.\.|…")


def _leads_own(line: str) -> bool:
    """`line` says the lead runs it; "tell the lead what it prints" does not."""
    said: str = r"\blead (?:will |then )?runs?\b|\brun by the lead\b|\bto the lead as\b"
    return re.search(said, line, re.I) is not None


def _brief_commands(text: str) -> list[list[str]]:
    """What a brief orders to run, as blocks of lines: each shell block (or one
    without a mark) that is not below a line that says the lead runs it, and the
    commands of each CHECK: line."""
    blocks: list[list[str]] = []
    block: list[str] | None = None  # the open one; None: outside a block
    above: str = ""  # the last line with text outside a block
    for line in text.splitlines():
        m: re.Match[str] | None = SHELL_FENCE_RE.match(line)
        if block is not None:
            if m and not m[1]:
                block = None
            else:
                block.append(line.strip().removeprefix("$ "))
        elif m:
            block = []
            if m[1].lower() in SHELLS and not _leads_own(above):
                blocks.append(block)
        elif line.strip():
            above = line
            if line.startswith("CHECK:"):
                blocks += [[c] for c in _check_commands(line[6:])]
    return blocks


def _check_commands(line: str) -> list[str]:
    """The commands of more than one word in the text of a CHECK: line: its `inline
    code` (without any: its words up to where prose goes on), but not of a `;` clause
    that says the lead runs it."""
    found: list[str] = []
    # clauses, cut at a `;` that is not inside code
    for n, clause in enumerate(re.findall(r"(?:`[^`]*`|[^;])+", line)):
        if _leads_own(clause):
            continue
        if n or "`" in line:
            found += re.findall(r"`([^`]+)`", clause)
        else:
            prose: str = r" \(|: |(?<![.\s])[.,](?: |$)"
            found += re.split(prose, clause.strip())[:1]
    return [c for c in found if len(c.split()) > 1]


def _is_command(line: str) -> bool:
    """Whether a program (or cd) comes first in `line`, after assignments: prose,
    output, comments and a line to fill in are none."""
    words: list[str] = line.split()
    while words and constants.ASSIGN.match(words[0]):
        del words[0]
    if not words or FILL_IN_RE.search(line):
        return False
    return words[0] == "cd" or shutil.which(words[0]) is not None


def _refused_lines(block: list[str], repo: Path) -> Iterator[tuple[str, str]]:
    """(the line cut short, the part refused) for each command of `block` that the
    teammate-line guard would refuse; ends where a line goes on in the next one."""
    for line in block:
        command: bool = _is_command(line)
        part: str = guard.team.why(line, str(repo), str(repo)) if command else ""
        if part == "a part the guard cannot read":
            return  # an open quote or heredoc: what follows may be inside it
        if part:
            yield guard.team.quoted(line.split()), part
        if line.endswith("\\") or ("<<" in line and not command):
            return  # what follows belongs to this line


def _guard_notes(text: str, repo: Path) -> list[str]:
    """T-604: a note for each command of the brief that the teammate-line guard
    would refuse, judged by the guard's own function (guard.team.why); three at
    most, then their count. A warning only: whatever fails, there is none."""
    hits: dict[str, str] = {}
    try:
        if core.config.sandbox_off(repo):
            return []
        for block in _brief_commands(text):
            hits.update(_refused_lines(block, repo))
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


# ---- rk brief-check -----------------------------------------------------------------

# what joins the ids of a list; a `/` only before an id, for a label has one inside
TOKEN_SEP_RE: re.Pattern[str] = re.compile(
    r"(?:[\s,+&]|(?<![^\s,])and(?=\s)|/(?=[A-Z]{1,3}-[1-9]))+"
)
BRIEF_RE: re.Pattern[str] = re.compile(r"^[ \t]*DELIVERABLE:", re.M)
TASK_LINE_RE: re.Pattern[str] = re.compile(r"^[ \t]*TASK:(.*)$", re.M)


class NamedTasks:
    """The tasks that the TASK: lines of one brief name: found, judged and started."""

    def __init__(self, text: str, who: str, follow_up: bool) -> None:
        """`who` starts them. `follow_up`: a message to a worker, whose staged task
        stays as it is."""
        self.lines: list[str] = [m.group(1) for m in TASK_LINE_RE.finditer(text)]
        self.who: str = who
        self.starts: tuple[str, ...] = ("open",) if follow_up else ("open", "staged")
        self.problems: list[str] = []
        self.started: list[str] = []  # a line for each

    def events(self, state: core.model.State) -> list[dict[str, object]]:
        """The events that start the tasks; none when there are `problems`."""
        ids: list[str] = self._ids(state)
        if not ids and not self.problems:
            self.problems.append("no TASK: line naming a task")
        self.problems += filter(None, (self._problem(state, i) for i in ids))
        if self.problems:
            return []
        new: list[core.model.Entry] = [
            state[i] for i in ids if state[i].status in self.starts
        ]
        debts: entry_ops.repairs.Debts = entry_ops.repairs.Debts(self.who)
        events: list[dict[str, object]] = debts.follow(state, [
            core.model.make_event(self.who, "set", e.id, {"status": "running"})
            for e in new
        ])
        for e in new:
            self.started += [f"started {e.id}: {e.title}", *debts.lines(e.id)]
        # the hook hands the lead only the lines with `note: `
        now: str = (
            "is running again" if "staged" in self.starts
            else "stays so; is there more work on it, run rk start {0}"
        )
        self.started += [
            f"note: {i} was staged and {now.format(i)}"
            for i in ids if state[i].status == "staged"
        ]
        return events

    def _ids(self, state: core.model.State) -> list[str]:
        """The ids of the tasks the lines are for, each once."""
        # --label labels; legacy ids never
        labels: dict[str, list[core.model.Entry]] = {}
        for x in state.values():
            lab: object = x.extra.get("legacy_id")
            if isinstance(lab, str) and not core.model.is_imported(x):
                labels.setdefault(lab, []).append(x)
        ids: list[str] = []
        for line in self.lines:
            ids += (
                self._leading(line, labels)
                or ledger.constants.ANY_ID_RE.findall(line)[:1]
            )
        return list(dict.fromkeys(ids))

    def _leading(
        self, line: str, labels: dict[str, list[core.model.Entry]]
    ) -> list[str]:
        """The ids and the ids of the labels that `line` starts with, up to the first
        other word, `:` or `(`: an id in the text after it (`T-1, round 2: T-2 after
        your no`) is not what the message is for (DB-365)."""
        ids: list[str] = []
        front: str = re.split(r"[:(]", line.strip().lstrip("(: "), maxsplit=1)[0]
        for w in TOKEN_SEP_RE.split(front.strip()):
            w = w.strip("(),:;.")
            if ledger.constants.ANY_ID_RE.fullmatch(w):
                ids.append(w)
                continue
            hits: list[core.model.Entry] = labels.get(w, [])
            if not hits:
                break
            if len(hits) > 1:  # only via hand edits: --label is unique
                self.problems.append(str(core.model.ambiguous(w, hits)))
            else:
                ids.append(hits[0].id)
        return ids

    def _problem(self, state: core.model.State, eid: str) -> str:
        """Why a brief cannot name `eid`, "" when it can."""
        e: core.model.Entry | None = state.get(eid)
        if e is None:
            return f"{eid} unknown"
        if e.type != "task":
            return f"{eid} is not a task"
        if not core.model.is_open(e):
            return f"{eid} is {e.status}"
        if e.status in self.starts:  # the one this call would start
            try:
                core.stage.check_startable(state, e)
            except core.model.LedgerError as err:
                return f"{eid}: {err}"
        return ""


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk brief-check."""
    p: argparse.ArgumentParser = commands.add_parser("brief-check", parents=[common])
    p.add_argument(  # T-422: a path, so the check needs no `< file` redirect
        "file", nargs="?", default=None,
        help="the brief file (default: the brief on stdin)",
    )
    p.add_argument(
        "--follow-up", action="store_true",
        help="a message to a worker: a staged or running task is not moved",
    )


def cmd_brief_check(a: argparse.Namespace) -> int:
    """Hook gate: rc 0 pass (open tasks named on TASK: lines -> running), 2 refuse.

    Only a brief (a line starting with DELIVERABLE:) is checked; no ledger = pass.
    --follow-up (a message to a worker, DB-242, D-499): the same refusals; an open
    task starts as usual, a staged or running one is checked and not moved.
    T-422: `rk brief-check FILE` reads the brief from FILE, else from stdin.
    T-601: a brief that passes gets the notes of _guard_notes.
    """
    text: str = _read_text(a.file, "brief-check")
    if not BRIEF_RE.search(text):
        return 0
    try:
        repo: Path = ledger.inputs.repo_of(a)
    except core.model.LedgerError:
        return 0
    tasks: NamedTasks = NamedTasks(
        text, core.model.valid_name(a.who, "--who"), a.follow_up
    )
    try:
        core.store.append(repo, tasks.events)
    except core.model.LedgerError as e:
        print(f"refused: {e}")
        return 2
    if tasks.problems:
        print(
            f"refused: {'; '.join(tasks.problems)}. A brief (a message with a "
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
    for line in tasks.started + _guard_notes(text, repo):
        print(line)
    return 0
