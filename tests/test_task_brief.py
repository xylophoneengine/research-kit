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
from typing import Any
from unittest import mock

HERE: Path = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I drops it
import test_stand_in as stand  # noqa: E402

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
SHOWN: str = "status: running"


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
    (r / "pm" / "ledger.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    if agents:
        (r / "AGENTS.md").write_text(agents, encoding="utf-8")
    return r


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


def test_golden_per_harness() -> None:
    for harness in ("claude-code", "codex", "none", "opencode", "vibe"):
        r: Path = repo(f"gold-{harness}")
        got: str = brief_text(r, harness)
        want: str = golden(harness).read_text(encoding="utf-8")
        assert got == want, f"{harness}: differs from {golden(harness).name}:\n{got}"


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


def test_the_brief_with_the_sandbox_switched_off() -> None:
    """D-692: with "sandbox": "off" in pm/config.json the brief sends no line to rk run
    and names no guard that refuses it; it says what decides now, what no longer holds
    a command back, and keeps how files are changed. Every other line stays."""
    policies: tuple[str, ...] = ("orchestrator commits", "user commits")
    for harness in ("claude-code", "codex", "none", "opencode", "vibe"):
        for n, policy in enumerate(policies):
            agents: str = AGENTS.format(policy)
            on: str = brief_text(repo(f"box-on-{harness}-{n}", agents=agents), harness)
            r: Path = repo(f"box-off-{harness}-{n}", agents=agents)
            (r / "pm" / "config.json").write_text('{"sandbox": "off"}\n')
            off: str = brief_text(r, harness)
            for gone in ("`rk run -", "In any rk run", "What rk run refuses",
                         "the guard lets you run directly only", "rk:sandbox"):
                assert gone not in off, (harness, policy, gone, off)
                assert gone in on or gone == "rk:sandbox", (harness, policy, gone)
            assert "enforces this" not in off, (harness, policy, off)
            for kept in ("sandbox off in this repo","`rk run` starts nothing",
                         "own permission check decides", "Never push, commit or install",
                         "rk itself no longer stops a `git push`, `git commit`, "
                         "`git rebase` or package install",
                         "nothing does where it runs such commands without asking",
                         "deletes and ledger files are refused as before",
                         "nothing stops a command that writes elsewhere"):
                assert kept in off and kept not in on, (harness, policy, kept, off)
            assert "the repo's own test and lint commands" in off, (harness, policy)
            shared: list[str] = [
                x for x in on.splitlines()
                if "rk run" not in x and "enforces this" not in x
            ]
            lines: list[str] = off.splitlines()
            assert [x for x in shared if x not in lines] == [], (harness, policy)
            if harness != "none":
                assert "never with a shell heredoc" in off, (harness, off)
            if harness in ("opencode", "vibe"):
                assert "`BLOCKED <that file's path>`" in off, (harness, off)


def test_codex_brief_names_the_codex_way() -> None:
    """The Claude Code lines of the template (the REPORT* name rule, the Edit/Write
    tools, the Agent subagent types) stay out of the Codex brief; its own lines name
    apply_patch, the 4000 character limit (which holds on Codex) and the final
    message."""
    template: list[str] = (PKG / "template" / "task-brief.md").read_text(
        encoding="utf-8"
    ).splitlines()
    rule: str = next(x for x in template if x.startswith("Never name a file an agent"))
    cc: str = brief_text(repo("codex-cc"), "claude-code")
    codex: str = brief_text(repo("codex-own"), "codex")
    assert rule in cc and rule not in codex
    for gone in ("Edit/Write", "research-kit:fetcher", "Reported to lead"):
        assert gone in cc and gone not in codex, gone
    assert "4000" in cc and "4000" in codex  # the length limit holds on Codex too
    for kept in ("wait_agent", "apply_patch", "`/root`"):
        assert kept in codex and kept not in cc, kept
    # the final-message form and the TO-WASTE addendum are stated once each
    assert codex.count("DONE <report path> or BLOCKED <reason>") == 1, codex
    assert codex.count("adds `TO-WASTE: <n>`") == 1, codex
    assert "followup_task" not in codex, "followup_task is the lead's tool"


def test_opencode_brief_names_the_opencode_way() -> None:
    """The Claude Code and Codex lines of the template stay out of the opencode brief;
    its own lines name the background result, no message to the lead, the write and
    edit tools and the teammate-line guard with its 4000 characters (R8, W4)."""
    template: list[str] = (PKG / "template" / "task-brief.md").read_text(
        encoding="utf-8"
    ).splitlines()
    rule: str = next(x for x in template if x.startswith("Never name a file an agent"))
    oc: str = brief_text(repo("oc-own"), "opencode")
    assert rule not in oc
    for gone in ("Edit/Write", "research-kit:fetcher", "Reported to lead", "/root",
                 "wait_agent", "apply_patch", "Send its path", "message to the lead",
                 "background-result"):
        assert gone not in oc, gone
    for kept in ("background result", "cannot message the lead", "write and edit tools",
                 "teammate-line guard", "4000", "then end with `BLOCKED <that file's path>`",
                 "resumes you with the output", "An ESCALATE block goes into the report"):
        assert kept in oc, kept
    assert oc.count("DONE <report path> or BLOCKED <reason>") == 1, oc
    assert oc.count("adds `TO-WASTE: <n>`") == 1, oc


def test_vibe_brief_names_the_vibe_way() -> None:
    """W7: the Claude Code and Codex lines stay out of the Vibe brief; its own lines
    name the final answer that reaches the lead, no message while it works, the
    write_file and edit tools and the teammate-line guard with its 4000 characters."""
    template: list[str] = (PKG / "template" / "task-brief.md").read_text(
        encoding="utf-8"
    ).splitlines()
    rule: str = next(x for x in template if x.startswith("Never name a file an agent"))
    vb: str = brief_text(repo("vb-own"), "vibe")
    assert rule not in vb
    for gone in ("Edit/Write", "research-kit:fetcher", "Reported to lead", "/root",
                 "wait_agent", "apply_patch", "Send its path", "message to the lead",
                 "background result", "sessionID", "opencode", "cannot message",
                 "Sub-lookups"):  # a Vibe worker cannot start workers
        assert gone not in vb, gone
    for kept in ("reaches the lead by itself", "Do not message the lead",
                 "write_file and edit tools", "teammate-line guard", "4000",
                 "then end with `BLOCKED <that file's path>`", "resumes you with the output",
                 "An ESCALATE block goes into the report"):
        assert kept in vb, kept
    assert vb.count("DONE <report path> or BLOCKED <reason>") == 1, vb
    assert vb.count("adds `TO-WASTE: <n>`") == 1, vb


def test_the_brief_tells_a_critic_how_to_run_the_checks() -> None:
    """DB-286: a critic has no task worktree: its brief names the one form that runs
    tests, ruff and mypy without one."""
    for harness in ("claude-code", "codex", "none", "opencode", "vibe"):
        r: Path = repo(f"critic-{harness}")
        p: subprocess.CompletedProcess[str] = run(
            ["task-brief", "T-1", "--to", "crit1"], r, harness
        )
        assert p.returncode == 0, p
        (f,) = team_dir(r).glob("crit1-brief-T-1-r1.md")
        text: str = f.read_text(encoding="utf-8")
        assert "No task worktree of your own (a critic)" in text, (harness, text)
        assert "rk run -- sh -c 'cd <folder under review> && <line>'" in text, text
        for tool in ("the repo's own test and lint commands (AGENTS.md appendix)",
                     "uv run pytest", "ruff", "mypy", "who takes it to the user"):
            assert tool in text, (harness, tool)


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


def test_a_fix_round_takes_the_debt_back() -> None:  # DB-358
    """A staged task that gets a new brief runs again, and the debt it repairs is open
    again with it."""
    r: Path = repo("fix-round", [event(3, "DB-1", "debt", "a fault", "open", "S-1")])
    for args in (
        ["set", "T-1", "--fixes", "DB-1"],
        ["staged", "T-1", "--note", "on t/T-1", "--checked", "ran it"],
    ):
        assert run([*args, "--repo", str(r)], TMP).returncode == 0, args
    assert status_of(r, "DB-1") == "staged"
    p: subprocess.CompletedProcess[str] = run(["task-brief", "T-1", "--to", "sr2"], r)
    assert p.stdout.splitlines()[:2] == [
        "started T-1: build the demo",
        "  DB-1 back to open: T-1 repairs it and is running",
    ], p
    assert (status_of(r, "T-1"), status_of(r, "DB-1")) == ("running", "open")


def test_the_brief_passes_rk_brief_check() -> None:
    for harness in ("claude-code", "codex", "none", "opencode", "vibe"):
        r: Path = repo(f"check-{harness}", [event(3, "T-2", "task", "other", "open")])
        run(["task-brief", "T-1", "--to", "sr2"], r, harness)
        (f,) = team_dir(r).glob("sr2-brief-T-1-r1.md")
        text: str = f.read_text(encoding="utf-8")
        p: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-I", str(RK), "brief-check", "--repo", str(r)],
            input=text, capture_output=True, text=True, check=False, timeout=60,
            env={**os.environ, "HOME": str(TMP), "RK_HARNESS": harness},
        )
        assert p.returncode == 0, (harness, p.stdout)
        assert text.count("\nTASK: ") == 1 and "T-2" not in text.split("NOT IN")[0]
        assert "\nnote: " not in f"\n{p.stdout}", (harness, p.stdout)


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
        # without backticks: the text up to where prose goes on
        "CHECK: curl -s https://example.org/a",
        "CHECK: cd sub && make, all green",
        "CHECK: curl -s u (twice)",
        "CHECK: curl -s u. The answer is there",
        "CHECK: curl -s u: the answer is there",
        # "lead" and "run" in one line do not say that the lead runs it
        "Run this and tell the lead what it prints:\n" + fence("curl -s u"),
        "Run these lines yourself, then message the lead:\n" + fence("curl -s u"),
        "The lead's last run was green; do the same:\n" + fence("curl -s u"),
        "CHECK: `curl -s u` passes; the lead runs the full gate.",
        "CHECK: `curl -s u; true` passes; the lead runs the rest",  # a `;` in code
    ):
        got: list[str] = noted(r, body)
        assert len(got) == 1 and got[0].startswith(NOTED), (body, got)
    long: str = "curl " + "u" * 300
    assert len(noted(r, fence(long))[0]) < 250


def test_brief_check_is_silent_about_other_lines() -> None:
    r: Path = repo("silent")
    temp: str = (Path(tempfile.gettempdir()) / "t601" / "x.py").as_posix()
    for body in (
        fence(f"python3 {temp}"),
        fence(f"python3 {temp} | head -5"),
        "CHECK: `rk find x`",
        fence("python3 <temp folder>/search.py"),
        fence("curl -s <url>"),
        fence("curl -s ... | head"),
        fence("# curl -s https://example.org/a"),
        "Never run `curl -s https://example.org/a` by hand.",  # prose, not CHECK:
        "CHECK: tests green\n\nThen `curl -s https://example.org/a`.",
        "CHECK: tests green\nReport (required) -> r.md: `curl -s https://example.org/a`",
        "CHECK: the answer is there:\n`curl -s u`",  # only the CHECK: line itself
        fence("curl -s https://example.org/a", "python"),
        fence("nosuchprogram-t601 --x"),
        fence("make sure it's green", ""),  # unreadable: a sentence, not a command
        fence("sh -c '\ncurl -s u\n'"),  # the inside of a quoted text is no line
        "The lead runs this:\n\n" + fence("curl -s https://example.org/a"),
        "CHECK: tests green; `curl -s u` is run by the lead after the commit.",
        "Hand these to the lead as plain lines:\n" + fence("curl -s u"),
        "The lead will run these:\n" + fence("curl -s u"),
        "Lines which the lead then runs:\n" + fence("curl -s u"),
        fence("cat > <folder>/x.txt <<'E'\ncurl -s u\nE"),  # below a skipped line
        fence("nosuchprogram-t601 \\\ncurl -s u"),
        "CHECK: curl -s u (the lead runs it)",
        "CHECK: tests green; make sure the docs agree",  # plain: the first clause
        "CHECK: the suites with `bash` and `curl`",  # one word orders nothing
        "CHECK: curl, as before",
    ):
        assert noted(r, body) == [], body
    (r / "pm" / "config.json").write_text('{"sandbox": "off"}\n')
    assert noted(r, fence("curl -s https://example.org/a")) == []


def test_brief_check_names_three_lines_and_counts_the_rest() -> None:
    r: Path = repo("many")
    lines: str = "\n".join(f"curl -s u{n}" for n in (1, 2, 3, 3, 4, 5))
    got: list[str] = noted(r, fence(lines))
    assert len(got) == 4 and got[3] == "note: +2 more", got


def test_brief_check_does_not_judge_what_follows_a_heredoc() -> None:
    r: Path = repo("heredoc")
    assert noted(r, fence("curl -K - <<'E'\ncurl -s u\nE")) == []
    got: list[str] = noted(r, fence('curl -d "a<<b" u\ncurl -s u'))  # no heredoc
    assert len(got) == 2, got


def test_a_fault_in_the_warning_never_fails_the_check() -> None:

    def fail(_: Path) -> bool:
        raise ValueError("embedded null character in path")

    checks: Any = importlib.import_module("research_kit.scripts.agents.brief")
    rules: Any = importlib.import_module("research_kit.scripts.ledger.core.config")
    with mock.patch.object(rules, "sandbox_off", fail):
        assert checks._guard_notes(fence("curl -s u"), TMP) == []


def test_a_refused_brief_gets_no_warning_and_append_gets_one() -> None:
    r: Path = repo("warn-rc", [event(3, "T-2", "task", "done", "done", "S-1", NOTE)])
    p: subprocess.CompletedProcess[str] = check(r, fence("curl -s u"), "T-2")
    assert p.returncode == 2 and "note: " not in p.stdout, p.stdout
    extra: Path = TMP / "warn-append.txt"
    extra.write_text(fence("curl -s u") + "\n", encoding="utf-8")
    p = run(["task-brief", "T-1", "--to", "sr2", "--append", str(extra)], r)
    assert p.returncode == 0 and NOTED in p.stdout, p.stdout
    assert p.stdout.splitlines()[-1].endswith("sr2-brief-T-1-r1.md"), p.stdout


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


def test_other_entries_and_unknown_ids_are_refused() -> None:
    r: Path = repo("kinds")
    refused(r, ["D-1", "--to", "sr1"], "D-1 is of type decision: a brief is for a task")
    refused(r, ["T-99", "--to", "sr1"], "T-99")
    refused(r, ["S-1", "--to", "sr1"], "S-1 is of type stage: a brief is for a task")


def test_a_task_in_a_planned_or_shelved_stage_is_refused() -> None:
    for status, word in (("planned", "planned"), ("shelved", "shelved")):
        r: Path = repo(f"stage-{status}")
        rows: list[str] = (r / "pm" / "ledger.jsonl").read_text().splitlines()
        rows[0] = event(0, "S-1", "stage", "01-software-demo", status)
        (r / "pm" / "ledger.jsonl").write_text("\n".join(rows) + "\n")
        refused(r, ["T-1", "--to", "sr1"], f"stage S-1 is {word}")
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
        rows: list[str] = (r / "pm" / "ledger.jsonl").read_text().splitlines()
        rows[2] = event(2, "T-1", "task", "build the demo", "open", "S-1", note)
        (r / "pm" / "ledger.jsonl").write_text("\n".join(rows) + "\n")
        # T-422: the fix is a line of its own; a note that is there is replaced
        flag: str = "--note" if not note else "--note-replace"
        refused(r, ["T-1", "--to", "sr1"], f'\n  rk set T-1 {flag} "DELIVERABLE:')
        assert status_of(r, "T-1") == "open", name


def test_a_note_without_check_says_none() -> None:
    r: Path = repo("nocheck")
    rows: list[str] = (r / "pm" / "ledger.jsonl").read_text().splitlines()
    rows[2] = event(2, "T-1", "task", "x", "open", "S-1", "DELIVERABLE: a NOT IN SCOPE: b")
    (r / "pm" / "ledger.jsonl").write_text("\n".join(rows) + "\n")
    assert run(["task-brief", "T-1", "--to", "jr1"], r).returncode == 0
    text: str = next(team_dir(r).glob("jr1-brief-*")).read_text(encoding="utf-8")
    assert "\nCHECK: none\n" in text and "\nDELIVERABLE: a\n" in text, text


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


def test_a_task_without_a_stage_goes_to_the_logs_folder() -> None:
    r: Path = repo("nostage", [event(3, "T-2", "task", "loose", "open", "", NOTE)])
    p: subprocess.CompletedProcess[str] = run(
        ["task-brief", "T-2", "--to", "jr1"], r, RK_SESSION_ID="abcdefgh-test-session"
    )
    assert p.returncode == 0, p.stdout
    path: Path = Path(p.stdout.splitlines()[-1])  # T-422: the last line, alone
    assert path.parent.parent == (r / "pm" / "logs" / "team").resolve(), path
    assert re.fullmatch(r"\d{4}-\d\d-\d\d-abcdefgh", path.parent.name), path
    assert path.name == "jr1-brief-T-2-r1.md"
    # with / on Windows too: Git's bash drops the \ of an unquoted path
    assert f"{path.parent.as_posix()}/jr1-r1.md" in path.read_text(encoding="utf-8")


def test_a_label_names_the_task() -> None:
    r: Path = repo("label")
    rows: list[str] = (r / "pm" / "ledger.jsonl").read_text().splitlines()
    row: dict[str, Any] = json.loads(rows[2])
    row["f"]["legacy_id"] = "01/W1"
    rows[2] = json.dumps(row)
    (r / "pm" / "ledger.jsonl").write_text("\n".join(rows) + "\n")
    p: subprocess.CompletedProcess[str] = run(["task-brief", "01/W1", "--to", "sr1"], r)
    assert p.returncode == 0 and "started T-1:" in p.stdout, (p.stdout, p.stderr)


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


def test_a_text_that_is_not_utf8_is_refused_in_one_line() -> None:
    """A brief on stdin or in a file, and the lines for --append, in another encoding:
    one line names where the text came from and says so, and no task starts. Stdin
    under the C locale too, where Python itself lets such a byte pass."""
    r: Path = repo("latin")
    raw: bytes = "DELIVERABLE: café\nTASK: T-1\n".encode("latin-1")
    file: Path = TMP / "latin.txt"
    file.write_bytes(raw)
    for args, code, name in (
        (["brief-check"], 1, "stdin"), (["brief-check", str(file)], 1, str(file)),
        (["task-brief", "T-1", "--to", "sr2", "--append", str(file)], 2, str(file)),
    ):
        for locale in ("C", "en_US.UTF-8"):
            p: subprocess.CompletedProcess[bytes] = subprocess.run(
                [sys.executable, "-I", str(RK), *args], cwd=r, input=raw,
                capture_output=True, check=False, timeout=120,
                env={**{k: v for k, v in os.environ.items() if k not in DENY_ENV},
                     "HOME": str(TMP), "RK_INDEX_DIR": str(TMP / "i"),
                     "LC_ALL": locale},
            )
            out: str = p.stdout.decode("utf-8")
            assert p.returncode == code and p.stderr == b"", (args, locale, p)
            assert out.count("\n") == 1 and f"{name}: not UTF-8 text" in out, out
    assert status_of(r, "T-1") == "open" and not team_dir(r).exists()


def test_crit1_cases_a_b_d_e() -> None:
    """crit1 T-424: (A) a cut title, then a short --title; (B) then another long
    --title: task-brief builds the brief, the note keeps one full-title line at
    most; (D) --who reaches the brief check; (E) a key word in a long title."""
    r: Path = repo("crit1-cases")
    long_a: str = "fix the brief parser so that a long title " + "and its parts " * 9
    long_b: str = "rename the brief parser task " + "with long words " * 9
    for title in (long_a, long_a):  # T-2 (A), T-3 (B)
        p: subprocess.CompletedProcess[str] = run(
            ["add", "task", title, "--note", NOTE, "--desc", "d", "--stage", "S-1"], r
        )
        assert p.returncode == 0 and "title cut" in p.stdout, p.stdout
    assert run(["set", "T-2", "--title", "short title"], r).returncode == 0
    assert run(["set", "T-3", "--title", long_b], r).returncode == 0

    def note(tid: str) -> str:
        return run(["show", tid, "--field", "note"], r).stdout

    assert note("T-2") == NOTE + "\n", note("T-2")  # A: the old full title is gone
    assert note("T-3") == long_b.strip() + "\n" + NOTE + "\n", note("T-3")  # B: one
    for tid, name in (("T-2", "sr1"), ("T-3", "sr2")):
        p = run(["task-brief", tid, "--to", name], r)
        assert p.returncode == 0, (tid, p.stdout)
    # D: a task the appended TASK: line starts is logged under --who too
    run(["add", "task", "other", "--note", NOTE, "--desc", "d", "--stage", "S-1"], r)
    other: Path = TMP / "crit1-other.txt"
    other.write_text("Team: lead\nTASK: T-4\n", encoding="utf-8")
    p = run(["task-brief", "T-1", "--to", "sr3", "--who", "exp3", "--append",
             str(other)], r)
    assert p.returncode == 0 and "started T-4: other" in p.stdout, p.stdout
    rows: list[dict[str, Any]] = [
        json.loads(x) for x in (r / "pm" / "ledger.jsonl").read_text().splitlines()
    ]
    runs: dict[str, str] = {
        x["id"]: x["who"] for x in rows if x["f"].get("status") == "running"
    }
    assert runs["T-1"] == runs["T-4"] == "exp3", runs
    # E: " CHECK:" in a long title is no key of the note
    key_title: str = "make brief-check refuse a CHECK: line naming no command " * 3
    p = run(["add", "task", key_title, "--note", NOTE, "--desc", "d", "--stage",
             "S-1"], r)
    assert p.returncode == 0 and "title cut" in p.stdout, p.stdout
    p = run(["task-brief", "T-5", "--to", "sr4"], r)
    assert p.returncode == 0, p.stdout
    text: str = Path(p.stdout.splitlines()[-1]).read_text(encoding="utf-8")
    assert "\nCHECK: python3 -m unittest\n" in text, text


def test_a_cut_title_above_the_keys_is_accepted() -> None:
    """D-549: rk add cuts a long title and puts the full text on the note's first
    line; the brief is still built from that note. Other text there is refused."""
    r: Path = repo("cut-title")
    long: str = "build the demo " + "and its many parts " * 10
    p: subprocess.CompletedProcess[str] = run(
        ["add", "task", long, "--note", NOTE, "--desc", "d", "--stage", "S-1"], r
    )
    assert p.returncode == 0 and "title cut to 160 chars" in p.stdout, p.stdout
    p = run(["task-brief", "T-2", "--to", "sr1"], r)
    assert p.returncode == 0, (p.stdout, p.stderr)
    text: str = Path(p.stdout.splitlines()[-1]).read_text(encoding="utf-8")
    assert "\nDELIVERABLE: the demo module at src/demo.py\n" in text, text
    rows: list[str] = (r / "pm" / "ledger.jsonl").read_text().splitlines()
    rows[2] = event(2, "T-1", "task", "build the demo", "open", "S-1",
                    "something else first\n" + NOTE)
    (r / "pm" / "ledger.jsonl").write_text("\n".join(rows) + "\n")
    refused(r, ["T-1", "--to", "jr1"], "rk set T-1 --note-replace")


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


def test_the_brief_text_lives_in_the_template_only() -> None:
    template: str = (PKG / "template" / "task-brief.md").read_text(encoding="utf-8")
    marks: tuple[str, ...] = (
        "You are [[name]]", "Lead adds below", "A final text alone arrives cut",
        "Never delete or waste files yourself",
    )
    for m in marks:
        assert m in template, m
        for g in (PKG / "guides").glob("*.md"):
            assert m not in g.read_text(encoding="utf-8"), (m, g.name)
    assert "{{" in template and not re.search(r"\[\[(?!name|role|deliverable|task|show|"
                                              r"scope|check|reports|round)", template)


def test_a_failed_render_leaves_the_task_open_and_writes_no_file() -> None:
    """crit14 B m1: the task is marked running only after the brief is written; a
    template that cannot be read exits 1 with the task open and no file."""
    tb: Any = importlib.import_module("research_kit.scripts.agents.brief")
    good: Path = tb.TEMPLATE
    r: Path = repo("failpath")
    tb.TEMPLATE = TMP / "no-such-template.md"
    try:
        rc: int = tb.main(
            ["T-1", "--to", "sr2", "--repo", str(r)], lambda *_: ("c", "m", "high")
        )
    finally:
        tb.TEMPLATE = good
    assert rc == 1, rc
    assert status_of(r, "T-1") == "open"
    assert not team_dir(r).exists() or not list(team_dir(r).glob("*")), "wrote a file"


def test_a_failed_start_leaves_no_brief_behind() -> None:
    """DB-269: when marking the task running fails after the brief is written, the
    brief is removed again (refused, exit 2, task open, no file); a rerun writes
    round 1."""
    tb: Any = importlib.import_module("research_kit.scripts.agents.brief")
    model: Any = importlib.import_module("research_kit.scripts.ledger.core.model")

    def fail(*_: object) -> dict[str, object]:
        raise model.LedgerError("simulated failure of the start")

    r: Path = repo("failstart")
    # the start fails inside ledger.store.append's build
    with mock.patch.object(model, "make_event", fail):
        rc: int = tb.main(
            ["T-1", "--to", "sr2", "--repo", str(r)], lambda *_: ("c", "m", "high")
        )
    assert rc == 2, rc
    assert status_of(r, "T-1") == "open"
    assert not list(team_dir(r).glob("*")), list(team_dir(r).glob("*"))
    p: subprocess.CompletedProcess[str] = run(["task-brief", "T-1", "--to", "sr2"], r)
    assert p.returncode == 0, p.stdout
    assert p.stdout.splitlines()[-1].endswith("sr2-brief-T-1-r1.md"), p.stdout


def test_a_ledger_that_cannot_be_opened_leaves_no_brief() -> None:
    """crit1 T-427 M1: a read-only ledger fails the start before append's lock;
    the brief is removed then too (refused, task open, no file). Root can write a
    read-only file, so the case does not exist there."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return
    r: Path = repo("readonly")
    led: Path = r / "pm" / "ledger.jsonl"
    led.chmod(0o444)
    try:
        p: subprocess.CompletedProcess[str] = run(
            ["task-brief", "T-1", "--to", "sr2"], r
        )
    finally:
        led.chmod(0o644)
    assert p.returncode == 2 and p.stdout.startswith("refused: "), (p.stdout, p.stderr)
    assert "nothing was written" in p.stdout, p.stdout
    assert status_of(r, "T-1") == "open"
    assert not list(team_dir(r).glob("*")), list(team_dir(r).glob("*"))


def test_zero_denylist_hits_under_none() -> None:
    """R10: the brief under `none` names no Claude Code tool (exp23's scan_text, the
    one denylist the gate uses; no copy here)."""
    spec = importlib.util.spec_from_file_location(
        "plainshell", stand.REPO / "scripts" / "plainshell.py"
    )
    assert spec is not None and spec.loader is not None
    ps: Any = importlib.util.module_from_spec(spec)
    sys.modules["plainshell"] = ps
    spec.loader.exec_module(ps)
    text: str = golden("none").read_text(encoding="utf-8")
    assert ps.scan_text(text) == [], ps.scan_text(text)
    assert ps.scan_text(brief_text(repo("deny-none"), "none")) == []
    assert ps.scan_text(golden("codex").read_text(encoding="utf-8")) == []  # G4
    assert ps.scan_text(brief_text(repo("deny-codex"), "codex")) == []
    oc: str = golden("opencode").read_text(encoding="utf-8")
    assert ps.scan_text(oc) == [], ps.scan_text(oc)
    assert ps.scan_text(brief_text(repo("deny-opencode"), "opencode")) == []
    assert not [w for w in ("send_message", "wait_agent", "apply_patch") if w in oc]
    assert not re.search(r"\b(?:Claude|Codex)\b", oc), "no other tool's name"
    vb: str = golden("vibe").read_text(encoding="utf-8")  # G5
    assert ps.scan_text(vb, "vibe") == [], ps.scan_text(vb, "vibe")
    assert ps.scan_text(brief_text(repo("deny-vibe"), "vibe"), "vibe") == []
    assert not re.search(r"\b(?:Claude|Codex)\b", vb), "no other tool's name"
    assert ps.scan_text(golden("claude-code").read_text(encoding="utf-8")) != []  # sane


def test_the_team_and_brief_guides_point_at_the_command_and_name_no_model() -> None:
    for h in ("claude-code", "codex", "none", "opencode", "vibe"):
        for topic in ("team", "brief"):
            p: subprocess.CompletedProcess[str] = run(["guide", topic, "--for", h], TMP, h)
            assert p.returncode == 0, p.stderr
            assert "rk task-brief T-<n> --to" in p.stdout, (topic, h)
            assert "--append <file>" in p.stdout, (topic, h)  # T-422: one call
            assert not re.search(r"haiku|sonnet|opus|fable", p.stdout, re.I), (topic, h)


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
