#!/usr/bin/env python3
"""Tests for agents/brief.py (rk task-brief, W8) and the brief texts. Run: python3 -I
test_task_brief.py (PASS/FAIL per test).

Each run of rk gets a clean environment: no session ids, HOME and the cache folders in
a temp dir, RK_HARNESS set by the test. The goldens
(test_task_brief_golden.<harness>.txt) hold the brief of the fixture task for each
harness with the repo path replaced by <repo>; a wanted change of the template
updates them in the same commit."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

HERE: Path = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I drops it
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402

PROJECT: str = "0123456789abcdef"  # the ledger of a test is in weekly files

PKG: Path = stand.PKG
RK: Path = stand.SCRIPTS / "rk.py"
# loaded by path, rk.py makes the package research_kit known
_spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk", RK)
assert _spec is not None and _spec.loader is not None
_spec.loader.exec_module(importlib.util.module_from_spec(_spec))
TMP: Path = Path(tempfile.mkdtemp(prefix="test_task_brief-"))
DENY_ENV: tuple[str, ...] = (
    "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "OPENCODE_SESSION_ID",
    "VIBE_SESSION", "RK_VIBE_PID", "RK_SESSION_ID", "RK_HARNESS",
)
NOTE: str = (
    "DELIVERABLE: the demo module at src/demo.py NOT IN SCOPE: the other modules "
    "CHECK: python3 -m unittest"
)
def run(
    args: list[str], cwd: Path, harness: str = "claude-code", **extra: str
) -> subprocess.CompletedProcess[str]:
    env: dict[str, str] = {
        k: v for k, v in os.environ.items() if k not in DENY_ENV
    }
    env.update(
        HOME=str(TMP), XDG_CACHE_HOME=str(TMP / "c"), RK_INDEX_DIR=str(TMP / "i"),
        RK_HARNESS=harness, **extra,
    )
    return subprocess.run(
        [sys.executable, "-I", str(RK), *args], cwd=cwd, env=env, check=False,
        capture_output=True, text=True, timeout=120,
    )


def event(
    n: int, id_: str, typ: str, title: str, status: str = "open", stage: str = "",
    note: str = "", links: list[str] | None = None,
) -> str:
    row: dict[str, Any] = {
        "ts": f"2026-01-05T09:{n:02d}:00+00:00", "who": "lead", "ev": "add",
        "id": id_, "f": {
            "type": typ, "title": title, "status": status, "owner": "lead",
            "stage": stage, "note": note, "desc": f"{title}, for a human",
            "links": links or [], "refs": [],
        },
    }
    return json.dumps(row)


AGENTS: str = "# Rules\n\n## Project appendix\n\nMode: full\nGit policy: {}\n"


def repo(
    name: str, tasks: list[str] | None = None,
    agents: str = AGENTS.format("orchestrator commits"),
) -> Path:
    """A ledger repo: stage S-1 (open), decision D-1, task T-1 (the fixture task),
    plus the lines in `tasks`; `agents`: the text of its AGENTS.md ("": none)."""
    r: Path = TMP / name
    (r / "pm" / "stages" / "01-software-demo").mkdir(parents=True)
    rows: list[str] = [
        event(0, "S-1", "stage", "01-software-demo"),
        event(1, "D-1", "decision", "keep the demo small", "done", "S-1"),
        event(2, "T-1", "task", "build the demo", "open", "S-1", NOTE, ["D-1"]),
        *(tasks or []),
    ]
    ledger_lines.write(r, ledger_lines.in_weeks(rows), PROJECT)
    if agents:
        (r / "AGENTS.md").write_text(agents, encoding="utf-8")
    return r


def rewrite(r: Path, rows: list[str]) -> None:
    """Puts `rows`, as many as ledger_lines.read gives, in the place of the lines of
    the weekly files; a row without ids keeps those of the line it replaces."""
    new: list[str] = []
    was: list[str] = ledger_lines.read(r)
    assert len(was) == len(rows)
    for old, row in zip(was, rows):
        line: dict[str, Any] = json.loads(row)
        line.setdefault("ids", json.loads(old)["ids"])
        new.append(row if row == old else json.dumps(line))
    left = iter(new)
    for week in sorted((r / "pm" / "ledger").rglob("*.jsonl")):
        held: list[str] = week.read_text(encoding="utf-8").splitlines()
        out: list[str] = [next(left) if '"ev"' in x else x for x in held]
        week.write_text("\n".join(out) + "\n", encoding="utf-8")


def team_dir(r: Path) -> Path:
    return r / "pm" / "stages" / "01-software-demo" / "notes" / "team"


def status_of(r: Path, tid: str) -> str:
    p: subprocess.CompletedProcess[str] = run(["show", tid, "--repo", str(r)], TMP)
    m: re.Match[str] | None = re.search(r"^status: (\S+)", p.stdout, re.M)
    assert m is not None, p.stdout
    return m.group(1)


def golden(harness: str) -> Path:
    return HERE / f"test_task_brief_golden.{harness}.txt"


# ---- the output: golden per harness, and it passes rk brief-check -----------------


def brief_text(r: Path, harness: str) -> str:
    p: subprocess.CompletedProcess[str] = run(
        ["task-brief", "T-1", "--to", "sr2"], r, harness
    )
    assert p.returncode == 0 and p.stderr == "", (p.returncode, p.stdout, p.stderr)
    (f,) = team_dir(r).glob("sr2-brief-T-1-r1.md")
    text: str = f.read_text(encoding="utf-8")
    if os.name == "nt":  # its paths are the computer's own; no golden holds a \
        text = text.replace("\\", "/")
    text = text.replace(r.resolve().as_posix(), "<repo>")  # the brief names it with /
    # the `rk show` lines of the running task carry the time of the start and the kit
    text = re.sub(r"\d{4}-\d\d-\d\dT[\d:]{8}[+-]\d\d:\d\d", "<ts>", text)
    text = re.sub(r"kit=\S+", "kit=<kit>", text)
    return re.sub(r"[ \t]+$", "", text, flags=re.M)  # `rk show` pads empty fields


def test_the_brief_follows_the_git_policy() -> None:
    """Under `user commits` teammates share the working tree and the user commits: no
    task worktree, no commit by the lead, rk run in its temp-only form. A policy that
    is missing or unknown means the same (core section 7). The two other policies
    give the text of the goldens."""
    for harness in ("claude-code", "codex", "none", "opencode", "vibe"):
        plain: str = golden(harness).read_text(encoding="utf-8")
        r: Path = repo(f"pol-{harness}", agents=AGENTS.format("integrator commits"))
        assert brief_text(r, harness) == plain, harness
        got: str = brief_text(
            repo(f"pol-{harness}-user", agents=AGENTS.format("user commits")), harness
        )
        for n, agents in enumerate(("", AGENTS.format("User commits"))):
            r = repo(f"pol-{harness}-{n}", agents=agents)
            assert brief_text(r, harness) == got, (harness, agents)
        for gone in ("worktree", "rk run -C", "the lead commits", "rk:when"):
            assert gone in plain or gone == "rk:when", gone
            assert gone not in got, (harness, gone, got)
        for kept in ("the user commits", "rk run -- sh -c 'cd <folder> && <line>'",
                     "the repo's own test and lint commands (AGENTS.md appendix)",
                     "uv run pytest", "ruff", "mypy", "writes only to the temp folders",
                     "go to the lead, who takes it to the user"):
            assert kept in got, (harness, kept, got)
        if harness == "claude-code":
            want: str = golden("claude-code.user").read_text(encoding="utf-8")
            assert got == want, f"differs from the golden:\n{got}"


def test_stdout_lines_and_the_task_is_marked_running() -> None:
    r: Path = repo("stdout")
    p: subprocess.CompletedProcess[str] = run(["task-brief", "T-1", "--to", "sr2"], r)
    lines: list[str] = p.stdout.splitlines()
    assert lines[0] == "started T-1: build the demo", lines
    assert lines[1] == "tier senior: claude, opus, effort medium", lines
    # T-422: the path alone is the last line (no `brief: ` to cut off)
    assert lines[2] == str(team_dir(r).resolve() / "sr2-brief-T-1-r1.md"), lines
    assert len(lines) == 3 and status_of(r, "T-1") == "running"
    p = run(["task-brief", "T-1", "--to", "sr2"], r)  # already running: no started
    assert p.returncode == 0 and not p.stdout.startswith("started"), p.stdout
    assert "sr2-brief-T-1-r2.md" in p.stdout, p.stdout


# ---- the warning about commands the guard would refuse (T-604) ----------------------


NOTED: str = "note: a teammate's guard will refuse this line of the brief: "


def check(r: Path, body: str, task: str = "T-1") -> subprocess.CompletedProcess[str]:
    """rk brief-check of a brief naming `task`, with `body` below."""
    return subprocess.run(
        [sys.executable, "-I", str(RK), "brief-check", "--repo", str(r)],
        input=f"DELIVERABLE: x\nTASK: {task}\n\n{body}\n", capture_output=True,
        text=True, check=False, timeout=60,
        env={**os.environ, "HOME": str(TMP), "RK_HARNESS": "claude-code"},
    )


def noted(r: Path, body: str) -> list[str]:
    p: subprocess.CompletedProcess[str] = check(r, body)
    assert p.returncode == 0 and p.stderr == "", (p.returncode, p.stdout, p.stderr)
    return [x for x in p.stdout.splitlines() if x.startswith("note: ")]


def fence(line: str, mark: str = "sh") -> str:
    return f"```{mark}\n{line}\n```"


def test_brief_check_warns_of_a_refused_command() -> None:
    r: Path = repo("warns")
    p: subprocess.CompletedProcess[str] = check(r, fence("cd x && python3 y.py"))
    started, note = p.stdout.splitlines()  # rc and the started line as ever
    assert (p.returncode, started) == (0, "started T-1: build the demo"), p.stdout
    assert note.startswith(NOTED + "`cd x && python3 y.py` ("), note
    assert note.endswith("); see `rk guide helper`"), note
    assert status_of(r, "T-1") == "running"
    # a reason that only repeats the line is left out
    short: str = f"{NOTED}`curl -s u`; see `rk guide helper`"
    assert noted(r, fence("curl -s u")) == [short]
    for body in (
        fence("curl -s https://example.org/a"),
        fence("python3 scripts/search.py"),  # a script in the project folder
        fence("curl -s https://example.org/a", ""),  # no mark
        fence("$ curl -s https://example.org/a", "console"),
        fence("X=1 curl -s https://example.org/a", "bash"),
        fence("cd sub && make", "shell"),
        fence("curl -s https://example.org/a", "zsh"),
        "  " + fence("curl -s u").replace("\n", "\n  "),  # indented, as in a list
        "CHECK: `curl -s https://example.org/a` answers",
        # "lead" and "run" in one line do not say that the lead runs it
        "Run this and tell the lead what it prints:\n" + fence("curl -s u"),
        "Run these lines yourself, then message the lead:\n" + fence("curl -s u"),
        "The lead's last run was green; do the same:\n" + fence("curl -s u"),
        "CHECK: `curl -s u` passes; the lead runs the full gate.",
        "CHECK: `curl -s u; true` passes; the lead runs the rest",  # a `;` in code
    ):
        got: list[str] = noted(r, body)
        assert len(got) == 1 and got[0].startswith(NOTED), (body, got)
    for body in (
        fence("cd x && y", "python"), "The lead runs:\n" + fence("curl u"),
        "CHECK: as in round 1", "CHECK: curl -s u",  # plain words are not judged
    ):
        assert noted(r, body) == [], body
    long: str = "curl " + "u" * 300
    assert len(noted(r, fence(long))[0]) < 250


# ---- refusals ----------------------------------------------------------------------


def refused(r: Path, args: list[str], needle: str) -> None:
    before: set[Path] = set(team_dir(r).glob("*")) if team_dir(r).exists() else set()
    p: subprocess.CompletedProcess[str] = run(["task-brief", *args], r)
    assert p.returncode == 2 and p.stdout.startswith("refused: "), (args, p.stdout)
    assert needle in p.stdout, (needle, p.stdout)
    after: set[Path] = set(team_dir(r).glob("*")) if team_dir(r).exists() else set()
    assert before == after, "a refused call wrote a file"


def test_a_closed_task_is_refused() -> None:
    r: Path = repo("closed", [event(3, "T-2", "task", "done work", "done", "S-1", NOTE)])
    refused(r, ["T-2", "--to", "sr1"], "T-2 is done")
    assert status_of(r, "T-2") == "done"
    rows: list[str] = ledger_lines.read(r)  # a parked stage starts no work
    rows[0] = event(0, "S-1", "stage", "01-software-demo", "shelved")
    rewrite(r, rows)
    refused(r, ["T-1", "--to", "sr1"], "stage S-1 is shelved")
    assert status_of(r, "T-1") == "open"
    rows[0] = event(0, "S-1", "stage", "01-software-demo", "done")  # nor a closed one
    rewrite(r, rows)
    refused(r, ["T-1", "--to", "sr1"], "S-1 is closed")
    p: subprocess.CompletedProcess[str] = check(r, "")
    assert p.returncode == 2 and "S-1 is closed" in p.stdout, p.stdout
    p = run(["start", "T-1"], r)
    assert p.returncode != 0 and "S-1 is closed" in p.stdout + p.stderr, p.stdout
    assert status_of(r, "T-1") == "open"


def test_a_note_without_the_keys_is_refused_naming_the_fix() -> None:
    bad: dict[str, str] = {
        "empty": "",
        "no keys": "just some words",
        "no scope": "DELIVERABLE: x at y.py",
        "wrong order": "NOT IN SCOPE: a DELIVERABLE: b",
        "text first": "hello DELIVERABLE: x NOT IN SCOPE: y",
        "twice": "DELIVERABLE: x NOT IN SCOPE: y NOT IN SCOPE: z",
        "check before scope": "DELIVERABLE: x CHECK: c NOT IN SCOPE: y",
        "empty key": "DELIVERABLE: NOT IN SCOPE: y",
    }
    for name, note in bad.items():
        r: Path = repo(f"note-{name.replace(' ', '-')}")
        rows: list[str] = ledger_lines.read(r)
        rows[2] = event(2, "T-1", "task", "build the demo", "open", "S-1", note)
        rewrite(r, rows)
        # T-422: the fix is a line of its own; a note that is there is replaced
        flag: str = "--note" if not note else "--note-replace"
        refused(r, ["T-1", "--to", "sr1"], f'\n  rk set T-1 {flag} "DELIVERABLE:')
        assert status_of(r, "T-1") == "open", name
    # the full text of a cut title, a line at the end of the note, is no part of it
    r = repo("note-title")
    long: str = "build CHECK: the demo " * 10
    assert run(["set", "T-1", "--title", long], r).returncode == 0
    p: subprocess.CompletedProcess[str] = run(["task-brief", "T-1", "--to", "sr1"], r)
    assert p.returncode == 0, p.stdout + p.stderr
    brief: str = next(team_dir(r).glob("sr1-brief-*")).read_text()
    assert long.strip() not in brief, brief


def test_teammate_names() -> None:
    r: Path = repo("names")
    for bad in ("worker", "sr", "sr1x", "lead", "SR1", "bob2"):
        refused(r, ["T-1", "--to", bad], f"--to {bad}")
    for name, role in (("jr1", "junior"), ("exp3", "expert"), ("arch1", "architect"),
                       ("crit1", "critic"), ("blind3", "critic"),
                       ("sr1-2", "senior")):
        p: subprocess.CompletedProcess[str] = run(["task-brief", "T-1", "--to", name], r)
        assert p.returncode == 0 and f"tier {role}: " in p.stdout, (name, p.stdout)
        head: str = next(team_dir(r).glob(f"{name}-brief-*")).read_text().split("\n")[0]
        assert head == f"You are {name}, {role} on a team. Lead = main session.", head


# ---- rounds and files ------------------------------------------------------------


def test_rounds_never_overwrite() -> None:
    r: Path = repo("rounds")
    out: list[str] = []
    for _ in range(2):
        p: subprocess.CompletedProcess[str] = run(["task-brief", "T-1", "--to", "sr2"], r)
        out.append(p.stdout)
    names: list[str] = sorted(f.name for f in team_dir(r).glob("*"))
    assert names == ["sr2-brief-T-1-r1.md", "sr2-brief-T-1-r2.md"], names
    (team_dir(r) / "sr2-r3.md").write_text("report\n")  # a report holds round 3 too
    p = run(["task-brief", "T-1", "--to", "sr2"], r)
    assert "sr2-brief-T-1-r4.md" in p.stdout, p.stdout
    refused(r, ["T-1", "--to", "sr2", "--round", "1"], "round 1 of sr2 is taken")
    refused(r, ["T-1", "--to", "sr2", "--round", "3"], "round 3 of sr2 is taken")
    refused(r, ["T-1", "--to", "sr2", "--round", "0"], "--round starts at 1")
    p = run(["task-brief", "T-1", "--to", "sr2", "--round", "7"], r)
    assert p.returncode == 0 and "sr2-brief-T-1-r7.md" in p.stdout, p.stdout
    other: subprocess.CompletedProcess[str] = run(["task-brief", "T-1", "--to", "jr1"], r)
    assert "jr1-brief-T-1-r1.md" in other.stdout, other.stdout  # rounds are per name


def test_append_adds_the_file_and_the_result_is_checked() -> None:
    """T-422: --append FILE puts the file's text at the end of the brief, the brief
    check runs on the result and the path is the last line; a missing or empty file
    is refused before anything is written."""
    r: Path = repo("append", [event(3, "T-2", "task", "done work", "done", "S-1", NOTE)])
    lines: str = "Team: lead = main session; sr2 T-1\nScratch folder: /x/sr2/\n"
    extra: Path = TMP / "append-team.txt"
    extra.write_text(lines, encoding="utf-8")
    p: subprocess.CompletedProcess[str] = run(
        ["task-brief", "T-1", "--to", "sr2", "--append", str(extra)], r
    )
    assert p.returncode == 0 and p.stderr == "", (p.stdout, p.stderr)
    path: Path = Path(p.stdout.splitlines()[-1])
    assert path == (team_dir(r) / "sr2-brief-T-1-r1.md").resolve(), p.stdout
    text: str = path.read_text(encoding="utf-8")
    assert text.endswith("\n" + lines) and "Lead adds below" in text, text[-300:]
    assert status_of(r, "T-1") == "running"
    r2: Path = repo("append-missing")
    refused(r2, ["T-1", "--to", "sr2", "--append", str(TMP / "no-such.txt")],
            f"--append {TMP / 'no-such.txt'}: ")
    empty: Path = TMP / "append-empty.txt"
    empty.write_text("\n", encoding="utf-8")
    refused(r2, ["T-1", "--to", "sr2", "--append", str(empty)], "the file is empty")
    assert status_of(r2, "T-1") == "open"
    bad: Path = TMP / "append-bad.txt"  # a TASK: line naming a closed task
    bad.write_text("TASK: T-2\n", encoding="utf-8")
    p = run(["task-brief", "T-1", "--to", "jr1", "--append", str(bad)], r)
    assert p.returncode == 2 and "refused: T-2 is done" in p.stdout, p.stdout
    assert p.stdout.splitlines()[-1].endswith("jr1-brief-T-1-r1.md"), p.stdout
    # crit1 C (M2): the refusal names the way out
    assert "fix the appended lines in the file below" in p.stdout, p.stdout


# ---- the tier line -----------------------------------------------------------------


APPENDIX: str = "# Rules\n\n## Project appendix\n\nMode: full\nGit policy: user commits\n"


def test_the_tier_comes_from_the_appendix_else_the_default() -> None:
    # the line is the one of the harness's CLI (spec deviation 3); Codex without a
    # codex line for the role lets Codex pick the model
    r: Path = repo(
        "tier", agents=APPENDIX + "Tier senior: codex, gpt-5.1, effort xhigh\n"
        "Tier senior: claude, sonnet, effort high\n"
    )
    p: subprocess.CompletedProcess[str] = run(["task-brief", "T-1", "--to", "sr1"], r)
    # T-422: the tier line is the one before the last (the path is last)
    assert p.stdout.splitlines()[-2] == "tier senior: claude, sonnet, effort high"
    p = run(["task-brief", "T-1", "--to", "sr1"], r, "codex")
    assert p.stdout.splitlines()[-2] == "tier senior: codex, gpt-5.1, effort xhigh"
    p = run(["task-brief", "T-1", "--to", "exp1"], r)  # no expert line: the default
    assert p.stdout.splitlines()[-2] == "tier expert: claude, opus, effort high"
    p = run(["task-brief", "T-1", "--to", "exp1"], r, "codex")
    assert p.stdout.splitlines()[-2] == (
        "no codex tier line for expert: Codex picks the model"
    )
    r2: Path = repo("tier-bad", agents=APPENDIX + "Tier senior: claude sonnet high\n")
    p = run(["task-brief", "T-1", "--to", "sr1"], r2)
    assert p.returncode == 0, p.stdout
    assert p.stdout.splitlines()[-2] == "tier senior: claude, opus, effort medium"
    assert p.stderr.count("\n") == 1 and "Tier senior" in p.stderr, p.stderr
    # opencode (I7): provider/model is printed as written; no line: the session's model
    r3: Path = repo(
        "tier-oc", agents=APPENDIX + "Tier senior: opencode, "
        "opencode/deepseek-v4.1-flash-free, effort high\nTier senior: claude, opus, "
        "effort high\n"
    )
    p = run(["task-brief", "T-1", "--to", "sr1"], r3, "opencode")
    assert p.stdout.splitlines()[-2] == (
        "tier senior: opencode, opencode/deepseek-v4.1-flash-free, effort high")
    p = run(["task-brief", "T-1", "--to", "exp1"], r3, "opencode")
    assert p.stdout.splitlines()[-2] == (
        "no opencode tier line for expert: the subagent runs on the session's model")
    p = run(["task-brief", "T-1", "--to", "exp1"], r3, "codex")  # unchanged
    assert p.stdout.splitlines()[-2] == (
        "no codex tier line for expert: Codex picks the model")
    # vibe (W7): the second field is the agent file's name; no line: the session's model
    r5: Path = repo(
        "tier-vibe", agents=APPENDIX + "Tier senior: vibe, rk-senior, effort high\n"
        "Tier senior: claude, opus, effort high\n"
    )
    p = run(["task-brief", "T-1", "--to", "sr1"], r5, "vibe")
    assert p.stdout.splitlines()[-2] == "tier senior: vibe, rk-senior, effort high"
    p = run(["task-brief", "T-1", "--to", "exp1"], r5, "vibe")
    assert p.stdout.splitlines()[-2] == (
        "no vibe tier line for expert: the worker runs on the session's model")
    p = run(["task-brief", "T-1", "--to", "sr1"], r5, "opencode")  # vibe line: skipped
    assert p.stdout.splitlines()[-2].startswith("no opencode tier line for senior"), p.stdout
    # DB-243: an unknown CLI warns once on stderr; the default line is still printed
    r4: Path = repo(
        "tier-unk", agents=APPENDIX + "Tier senior: claudee, x, effort low\n")
    p = run(["task-brief", "T-1", "--to", "sr1"], r4)
    assert p.stdout.splitlines()[-2] == "tier senior: claude, opus, effort medium"
    assert p.stderr.count("\n") == 1 and '"claudee"' in p.stderr, p.stderr


# ---- R8: the brief text exists once -------------------------------------------------


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # SystemExit from argparse too
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=3, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    rc: int = 1
    try:
        rc = main()
    finally:  # a green run removes its one folder, any other keeps it (DB-297)
        if rc:
            print(f"test folder kept: {TMP}")
        else:
            # Windows does not delete git's read-only object files
            shutil.rmtree(TMP, ignore_errors=os.name == "nt")
    sys.exit(rc)
