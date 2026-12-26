"""rk brief-check, which every brief passes before it is sent: the tasks that its
TASK: lines name are judged and marked running, and it is warned of commands that
the teammate's guard would refuse.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path

from research_kit.scripts import constants, ledger
from research_kit.scripts.hook import guard
from research_kit.scripts.ledger import arguments, core, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries
from research_kit.scripts.ledger.persistence import sqlite


def read_text(file: str | None, what: str) -> str:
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
    raise ledger.errors.LedgerError(f"{what} {file or 'stdin'}: {why}")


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
    `inline code` of each CHECK: line."""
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
    """The `inline code` of more than one word in the text of a CHECK: line, but not of
    a `;` clause that says the lead runs it; plain words are never judged."""
    return [
        code
        # clauses, cut at a `;` that is not inside code
        for clause in re.findall(r"(?:`[^`]*`|[^;])+", line) if not _leads_own(clause)
        for code in re.findall(r"`([^`]+)`", clause) if len(code.split()) > 1
    ]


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
        if project.config.sandbox_off(repo):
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

    def events(self, state: core.entry.State) -> list[dict[str, object]]:
        """The events that start the tasks; none when there are `problems`."""
        ids: list[str] = self._ids(state)
        if not ids and not self.problems:
            self.problems.append("no TASK: line naming a task")
        self.problems += filter(None, (self._problem(state, i) for i in ids))
        if self.problems:
            return []
        new: list[core.entry.Entry] = [
            state[i] for i in ids if state[i].status in self.starts
        ]
        events, self.started = entries.changes.start(self.who, state, new)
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

    def _ids(self, state: core.entry.State) -> list[str]:
        """The ids of the tasks the lines are for, each once."""
        # --label labels; legacy ids never
        labels: dict[str, list[core.entry.Entry]] = {}
        # leaves out entries without a label: a line names them by id only
        for x in sqlite.book.some(state, "label != ''").values():
            lab: object = x.extra.get("legacy_id")
            if isinstance(lab, str) and not core.entry.is_imported(x):
                labels.setdefault(lab, []).append(x)
        ids: list[str] = []
        for line in self.lines:
            ids += (
                self._leading(line, labels)
                or ledger.constants.ANY_ID_RE.findall(line)[:1]
            )
        return list(dict.fromkeys(ids))

    def _leading(
        self, line: str, labels: dict[str, list[core.entry.Entry]]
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
            hits: list[core.entry.Entry] = labels.get(w, [])
            if not hits:
                break
            if len(hits) > 1:  # only via hand edits: --label is unique
                self.problems.append(str(entry_types.naming.ambiguous(w, hits)))
            else:
                ids.append(hits[0].id)
        return ids

    def _problem(self, state: core.entry.State, eid: str) -> str:
        """Why a brief cannot name `eid`, "" when it can."""
        e: core.entry.Entry | None = state.get(eid)
        if e is None:
            return f"{eid} unknown"
        if e.type != "task":
            return f"{eid} is not a task"
        if not core.entry.is_open(e):
            return f"{eid} is {e.status}"
        if e.status in self.starts:  # the one this call would start
            try:
                entry_types.stage.check_startable(state, e)
            except ledger.errors.LedgerError as err:
                return f"{eid}: {err}"
        return ""


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk brief-check."""
    p: argparse.ArgumentParser = commands.add_parser(
        "brief-check", parents=[common],
        description="Check a teammate brief. Exit 0: it passes, 2: it is refused.",
    )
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
    text: str = read_text(a.file, "brief-check")
    if not BRIEF_RE.search(text):
        return 0
    try:
        repo: Path = arguments.checks.repo_of(a)
    except ledger.errors.LedgerError:
        return 0
    tasks: NamedTasks = NamedTasks(
        text, entry_types.naming.valid_name(a.who, "--who"), a.follow_up
    )
    try:
        persistence.writing.append(repo, tasks.events)
    except ledger.errors.LedgerError as e:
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
