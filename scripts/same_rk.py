#!/usr/bin/env python3
"""Proof that rk behaves as before (D-700): an old commit's rk against this one.

Run: python3 -I scripts/same_rk.py <old commit> [help|replay|hooks|time|moved]
Without a mode: all but `time`. One line per difference; exit 0 (none), 1 (some).

The old rk is `git archive` of <old commit>, the new one a copy of the tree this file
stands in (uncommitted changes count). Both run in a temp folder, with their own HOME,
caches and RK_INDEX_DIR, one after the other at the same path, started both as a file
(rk.py) and the way the installed command imports it. POSIX only.

help    `--help` of rk and of each command
replay  the commands of same_rk_commands.txt: output, error text and exit code of each,
        at the end every file they left
hooks   every input of the four fixture files (and a few made here), per harness
moved   the text of every function, class head and module value, found by name
        wherever it lives now; `module.` in front of a name is no difference; and
        every string constant, counted over all files
time    the fastest of 30 runs of six hook calls, `rk list` and `rk find`; new may
        be 3 ms slower (by hand)

Replaced by a fixed word before two outputs are compared (each one is a blind spot;
"of the run" means a UTC day or minute between its start and its end):
  <NOW>    a timestamp on a day of the run (other dates are compared)
  <TODAY>  a day of the run, as 2026-01-31, 20260131 or "31 Jan"
  <CLOCK>  a HH:MM or HH:MM:SS that is a minute of the run
  <MS>     the milliseconds `rk index rebuild` took
  <AGE>    an age of 0 to 9 minutes, as `rk list` shows it before two blanks
  <ON>     8 hex digits made from a line with its timestamp: an entry's name in `on`,
           `result_key`, `check_key`; the replay reads a ledger with fixed `on` too
and the cache files wrote/<16 hex>.jsonl, named after a timestamp, are numbered instead.
Temp paths, commit hashes and session tokens are equal on both sides (same path, fixed
git dates and session ids, pm/ out of git), so they are compared as they are.
"""

from __future__ import annotations

import ast
import collections
import concurrent.futures
import copy
import datetime
import inspect
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tokenize
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

ROOT: Path = Path(__file__).resolve().parents[1]
COMMANDS: Path = Path(__file__).resolve().with_name("same_rk_commands.txt")
SCRIPTS: str = "src/research_kit/scripts"
WAYS: tuple[str, ...] = ("file", "installed")
SID: str = "5a3e0000-0000-4000-8000-000000000001"
STARTED: datetime.datetime = datetime.datetime.now(datetime.timezone.utc)
DATE: str = "2026-01-05T09:00:00+00:00"
# the last two parts of a line the "installed" way runs: as pip's console script does
INSTALLED: str = (
    "import sys\n"
    "sys.path.insert(0, {src!r})\n"
    "from research_kit.scripts.rk import main\n"
    "sys.exit(main())\n"
)


def varies() -> list[tuple[re.Pattern[str], str]]:
    """What differs between two runs for no reason of rk's (see the top). Only the
    days and the minutes (UTC, the runs' TZ) of this run are replaced."""
    end: datetime.datetime = datetime.datetime.now(datetime.timezone.utc)
    ran: list[datetime.datetime] = [
        STARTED + datetime.timedelta(minutes=m)
        for m in range(int((end - STARTED).total_seconds() // 60) + 2)
    ]
    day: str = "|".join(sorted({f"{t:%Y-%m-%d}" for t in ran}))
    short: str = "|".join(sorted({f"{t:%Y%m%d}" for t in ran}))
    month: str = "|".join(sorted({f"{t.day} {t:%b}" for t in ran}))
    clock: str = "|".join(sorted({f"{t:%H:%M}" for t in ran}))
    stamp: str = r"T\d\d:\d\d:\d\d([+-]\d\d:\d\d|Z)?|T\d\d:\d\d"
    return [
        (re.compile(rf"(?:{day})(?:{stamp})"), "<NOW>"),
        (re.compile(rf"(?:{short})T\d{{6}}Z"), "<NOW>"),
        (re.compile(rf"(?:{day}|{short})|\b(?:{month})\b"), "<TODAY>"),
        (re.compile(rf"(?<![\d:])(?:{clock})(?::\d\d)?(?![\d:])"), "<CLOCK>"),
        (re.compile(r"(?<=fts5, )\d+(?= ms)"), "<MS>"),
        (
            re.compile(r'("(?:[A-Z]+-\d+|result_key|check_key)": )"[0-9a-f]{8}"'),
            r'\1"<ON>"',
        ),
        (re.compile(r"\b\dm(?=  )"), "<AGE>"),
    ]


def export(commit: str, dest: Path) -> None:
    """src, adapters and scripts of `commit` in `dest`, through a file (T-608)."""
    dest.mkdir(parents=True)
    tar: Path = dest.with_suffix(".tar")
    subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "-o", str(tar), commit,
         "--", "src", "adapters", "scripts"],
        check=True,
    )
    with tarfile.open(tar) as t:
        if hasattr(tarfile, "data_filter"):  # 3.12, and patched older ones
            t.extractall(dest, filter="data")
        else:
            t.extractall(dest)
    tar.unlink()


def copy_tree(dest: Path) -> None:
    skip: Callable[[str, list[str]], set[str]] = shutil.ignore_patterns(
        "__pycache__", "node_modules", "*.egg-info"
    )
    for name in ("src", "adapters"):
        shutil.copytree(ROOT / name, dest / name, ignore=skip)


def first_diff(old: str, new: str) -> str:
    """Where two texts part: the line number and both lines, cut."""
    a: list[str] = old.split("\n")
    b: list[str] = new.split("\n")
    n: int = next(
        (i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b))
    )

    x: str = a[n] if n < len(a) else ""
    y: str = b[n] if n < len(b) else ""
    col: int = next(
        (i for i, (c, d) in enumerate(zip(x, y)) if c != d), min(len(x), len(y))
    )

    def at(lines: list[str]) -> str:
        line: str = lines[n] if n < len(lines) else "<no line>"
        return repr(line[max(0, col - 60):col + 100])

    return f"line {n + 1}: old {at(a)} new {at(b)}"


class Side:
    """One rk, installed in `base`/side with a HOME, caches and a project of its own."""

    def __init__(self, base: Path, code: Path, way: str) -> None:
        self.dir: Path = base / "side"
        self.code: Path = self.dir / "code"
        shutil.copytree(code, self.code)
        self.repo: Path = self.dir / "repo"
        self.home: Path = self.dir / "home"
        for d in (self.repo, self.home, self.dir / "bin"):
            d.mkdir(parents=True)
        self.target: Path = self.code / SCRIPTS / "rk.py"
        if way == "installed":
            self.target = self.dir / "bin" / "installed" / "rk"
            self.target.parent.mkdir()
            self.target.write_text(
                INSTALLED.format(src=str(self.code / "src")), encoding="utf-8"
            )
        self.bin: Path = self.dir / "bin" / "rk"
        self.bin.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" -I "{self.target}" "$@"\n',
            encoding="utf-8",
        )
        self.bin.chmod(0o755)

    def env(self, extra: dict[str, str]) -> dict[str, str]:
        """An environment with nothing of the caller's."""
        return {
            "PATH": os.pathsep.join([str(self.bin.parent), "/usr/bin", "/bin"]),
            "HOME": str(self.home), "XDG_CACHE_HOME": str(self.dir / "cache"),
            "RK_INDEX_DIR": str(self.dir / "index"), "RK_BIN": str(self.bin),
            "LANG": "en_US.UTF-8", "COLUMNS": "100", "NO_COLOR": "1", "TZ": "UTC0",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "GIT_AUTHOR_DATE": DATE, "GIT_COMMITTER_DATE": DATE,
            **extra,
        }

    def run(
        self, argv: list[str], extra: dict[str, str], stdin: str = "",
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            argv, cwd=self.repo, env=self.env(extra), input=stdin,
            capture_output=True, encoding="utf-8", errors="replace", timeout=120,
            check=False,
        )

    def rk(
        self, args: list[str], extra: dict[str, str], stdin: str = "",
    ) -> str:
        """Exit code, output and error text of `rk <args>` as one text."""
        p: subprocess.CompletedProcess[str] = self.run(
            [sys.executable, "-I", str(self.target), *args], extra, stdin
        )
        return f"exit {p.returncode}\n{p.stdout}\n--- stderr ---\n{p.stderr}"

    def files(self) -> dict[str, str]:
        """Every file of the project, HOME and the cache; of .git only what rk
        writes (the exclude block, the commit-msg hook)."""
        out: dict[str, str] = {}
        wrote: list[Path] = []  # named after a timestamp: numbered by last write
        for top in ("repo", "home", "cache"):
            for p in sorted((self.dir / top).rglob("*")):
                rel: str = p.relative_to(self.dir).as_posix()
                if ".git/" in rel and not rel.endswith(
                    ("/.git/info/exclude", "/.git/hooks/commit-msg")
                ):
                    continue
                if not p.is_file() or p.is_symlink():
                    continue
                if p.parent.name == "wrote":
                    wrote.append(p)
                else:
                    out[rel] = p.read_bytes().decode("utf-8", "backslashreplace")
        for n, p in enumerate(sorted(wrote, key=lambda f: f.stat().st_mtime_ns), 1):
            out[f"{p.parent.name}/file {n}"] = p.read_text(encoding="utf-8")
        return out


Results = list[tuple[str, str]]  # (what, its text), in the order it happened


def compare(tag: str, old: Results, new: Results) -> list[str]:
    """One line per label whose text differs or that one side alone has."""
    rules: list[tuple[re.Pattern[str], str]] = varies()

    def fixed(text: str) -> str:
        for pat, word in rules:
            text = pat.sub(word, text)
        return text

    def table(results: Results) -> dict[str, str]:
        """By label, the fixed words in; a label that is there already (two files
        that differ in their timestamp only) is numbered, none is lost."""
        out: dict[str, str] = {}
        for label, text in results:
            key: str = fixed(label)
            n: int = 2
            while key in out:
                key = f"{fixed(label)} #{n}"
                n += 1
            out[key] = fixed(text)
        return out

    a: dict[str, str] = table(old)
    b: dict[str, str] = table(new)
    out: list[str] = []
    for k in {**a, **b}:
        if k not in a or k not in b:
            out.append(f"{tag}: {k}: only the {'old' if k in a else 'new'} side has it")
        elif a[k] != b[k]:
            out.append(f"{tag}: {k}: {first_diff(a[k], b[k])}")
    return out


def both(
    tag: str, base: Path, codes: dict[str, Path], way: str,
    run: Callable[[Side], Results],
) -> list[str]:
    """`run` with the old rk and then, at the same path, with the new one."""
    got: list[Results] = []
    for which in ("old", "new"):
        side: Side = Side(base, codes[which], way)
        got.append(run(side))
        shutil.rmtree(side.dir)
    return compare(f"{tag} ({way})", got[0], got[1])


# ---- help -------------------------------------------------------------------------

CHOICES: re.Pattern[str] = re.compile(r"\{([a-z][a-z0-9_,-]*)\}")


def choices(text: str) -> list[str]:
    """The names of the first {a,b,c} of a help text's usage."""
    m: re.Match[str] | None = CHOICES.search(text)
    return m[1].split(",") if m else []


def help_texts(side: Side) -> Results:
    top: str = side.rk(["--help"], {})
    out: Results = [("rk --help", top)]
    for name in choices(top):
        text: str = side.rk([name, "--help"], {})
        out.append((f"rk {name} --help", text))
        for sub in choices(text):
            out.append(
                (f"rk {name} {sub} --help", side.rk([name, sub, "--help"], {}))
            )
    return out


# ---- replay -----------------------------------------------------------------------


class Line(NamedTuple):
    number: int
    env: dict[str, str]
    args: list[str]
    stdin: str
    shell: str  # a set-up line for /bin/sh; then the rest is empty


def command_list(text: str) -> list[Line]:
    """The lines of same_rk_commands.txt (its head says their form)."""
    out: list[Line] = []
    for n, raw in enumerate(text.split("\n"), 1):
        if raw.startswith("$ "):
            out.append(Line(n, {}, [], "", raw[2:]))
            continue
        words: list[str] = shlex.split(raw, comments=True)
        env: dict[str, str] = {}
        while words and re.match(r"[A-Z_][A-Z0-9_]*=", words[0]):
            key, _, value = words.pop(0).partition("=")
            env[key] = value
        stdin: str = ""
        if "<<<" in words:
            at: int = words.index("<<<")
            stdin = words[at + 1] + "\n"
            del words[at:at + 2]
        if words:
            out.append(Line(n, env, words, stdin, ""))
    return out


def replay_run(lines: list[Line]) -> Callable[[Side], Results]:
    def run(side: Side) -> Results:
        out: Results = []
        for ln in lines:
            env: dict[str, str] = {"CLAUDE_CODE_SESSION_ID": SID, **ln.env}
            if ln.shell:
                p: subprocess.CompletedProcess[str] = side.run(
                    ["/bin/sh", "-c", ln.shell], env
                )
                text: str = f"exit {p.returncode}\n{p.stdout}\n{p.stderr}"
                out.append((f"line {ln.number} `$ {ln.shell[:60]}`", text))
                continue
            label: str = f"line {ln.number} `{' '.join(ln.args)[:60]}`"
            args: list[str] = ln.args
            if any("{" in a for a in args):
                head, prev = (
                    side.run(["git", "rev-parse", c], env).stdout.strip()
                    for c in ("HEAD", "HEAD~1")
                )
                args = [
                    a.replace("{HEAD}", head).replace("{PREV}", prev) for a in args
                ]
            out.append((label, side.rk(args, env, ln.stdin)))
        out += [(f"file {k}", v) for k, v in side.files().items()]
        return out

    return run


def missing_commands(
    base: Path, codes: dict[str, Path], lines: list[Line]
) -> list[str]:
    """A command of rk's own table (the names `rk --help` shows) not in the list."""
    used: set[str] = {ln.args[0] for ln in lines if ln.args}
    have: set[str] = set()
    for which in ("old", "new"):
        side: Side = Side(base, codes[which], "file")
        have |= set(choices(side.rk(["--help"], {})))
        shutil.rmtree(side.dir)
    assert have, "`rk --help` shows no command table"
    return [
        f"replay: `{name}` is a command of rk and {COMMANDS.name} does not run it"
        for name in sorted(have - used)
    ]


# ---- hooks ------------------------------------------------------------------------


class Call(NamedTuple):
    label: str
    harness: str
    event: str
    stdin: str  # with {cwd} and {store}


FIXTURE_FILES: dict[str, str] = {
    "codex": f"{SCRIPTS}/test_codex_fixtures-0.177.4.jsonl",
    "opencode": f"{SCRIPTS}/test_opencode_fixtures-2.5.1.jsonl",
    "vibe": f"{SCRIPTS}/test_vibe_fixtures-3.2.3.jsonl",
}
HEREDOC: str = "adapters/plugin/hooks/test-guard-heredoc.jsonl"
CODEX_EVENTS: dict[str, str] = {
    "SessionStart": "start", "UserPromptSubmit": "prompt", "PreToolUse": "pre-tool",
}
IDS: dict[str, dict[str, str]] = {  # the placeholders, as each suite resolves them
    "codex": {"id": "01a270a7-0000-7000-8000-{:012d}"},
    "opencode": {k: k + "_{:026d}" for k in ("ses", "msg", "call")},
    "vibe": {
        "ses": "01a270a7-0000-4000-8000-{:012d}", "child": "child-{:024d}",
        "turn": "turn-{:032d}", "call": "call{:05d}", "proc": "process-{:012d}",
    },
}
# per harness: the tool name of a shell call
SHELL_TOOL: dict[str, str] = {
    "claude-code": "Bash", "codex": "Bash", "opencode": "shell",
    "vibe": "file_system.bash",
}


def rows(path: Path) -> Iterator[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8").split("\n"):
        if line.strip():
            yield json.loads(line)


def with_ids(text: str, forms: dict[str, str]) -> str:
    """{ses1} and the like of a fixture row as ids of the form its suite gives them."""
    return re.sub(
        r"\{(" + "|".join(forms) + r")(\d+)\}",
        lambda m: forms[m[1]].format(int(m[2])), text,
    )


def shell_call(
    harness: str, command: str, label: str, child: bool = False, **more: str
) -> Call:
    stdin: dict[str, Any] = {
        "session_id": SID, "cwd": "{cwd}", "tool_name": SHELL_TOOL[harness],
        "hook_event_name": "pre_tool" if harness == "vibe" else "PreToolUse",
        "tool_input": {"command": command, **more},
    }
    if child:
        stdin["agent_id"] = "child-1"
        stdin["agent_type"] = "general-purpose"
    return Call(label, harness, "pre-tool", json.dumps(stdin))


def hook_calls() -> list[Call]:
    out: list[Call] = []
    for harness, rel in FIXTURE_FILES.items():
        for row in rows(ROOT / rel):
            if not row.get("stdin"):  # opencode: rows the launcher is not called for
                continue
            event: str = (
                CODEX_EVENTS[row["event"]] if harness == "codex" else row["event"]
            )
            text: str = with_ids(json.dumps(row["stdin"]), IDS[harness])
            out.append(Call(f"{harness} {row['name']}", harness, event, text))
            if harness == "codex":  # Claude Code hands the same shapes
                out.append(
                    Call(f"claude-code {row['name']}", "claude-code", event, text)
                )
    for row in rows(ROOT / HEREDOC):
        for harness in SHELL_TOOL:
            out.append(
                shell_call(harness, row["cmd"], f"{harness} heredoc {row['name']}")
            )
        out.append(shell_call(
            "claude-code", row["cmd"], f"claude-code teammate heredoc {row['name']}",
            child=True,
        ))
    for harness in SHELL_TOOL:  # one delete per harness, lead and teammate
        for command in ("rm notes.txt", "git commit -m x", "git push"):
            for child in (False, True):
                out.append(shell_call(
                    harness, command, f"{harness} child={child} {command}", child
                ))
    for harness, sid in (  # events no fixture file has; two ids, two handoff files
        ("claude-code", SID), ("codex", "c0de0000-0000-4000-8000-000000000002"),
    ):
        for event, extra in (
            ("pre-compact", {"trigger": "auto"}),
            ("post-compact", {"source": "compact"}),
            ("start", {"source": "resume"}),
            ("subagent-start", {"agent_id": "child-1", "agent_type": "Explore"}),
            ("subagent-stop", {"agent_id": "child-1", "agent_type": "Explore"}),
        ):
            stdin: str = json.dumps({"session_id": sid, "cwd": "{cwd}", **extra})
            out.append(Call(f"{harness} {event} made", harness, event, stdin))
        for tool, inp in (
            ("Edit", {"file_path": "{cwd}/pm/ledger.jsonl", "old_string": "a"}),
            ("Write", {"file_path": "{cwd}/pm/STATUS.md", "content": "x"}),
            ("Write", {"file_path": "{cwd}/a.txt", "content": "x"}),
            ("Agent", {"prompt": "do it", "name": "jr1"}),
            ("Agent", {"prompt": "DELIVERABLE: x\nTASK: T-999", "name": "jr1"}),
            ("Agent", {"prompt": "DELIVERABLE: x\nTASK: T-1", "name": "jr1"}),
        ):
            stdin = json.dumps({
                "session_id": sid, "cwd": "{cwd}", "hook_event_name": "PreToolUse",
                "tool_name": tool, "tool_input": inp,
            })
            out.append(Call(
                f"{harness} {tool} {json.dumps(inp)[:50]}", harness, "pre-tool", stdin
            ))
    out.append(Call("claude-code broken input", "claude-code", "pre-tool", "not json"))
    out.append(Call("claude-code unknown event", "claude-code", "nonsense", "{}"))
    return out


def hook_env(side: Side, harness: str) -> dict[str, str]:
    """What the plugin of `harness` hands its hooks."""
    plugin: str = str(side.code / "adapters" / "plugin")
    if harness == "claude-code":
        return {
            "CLAUDE_PLUGIN_ROOT": plugin, "CLAUDE_PROJECT_DIR": str(side.repo),
            "CLAUDE_CODE_SESSION_ID": SID,
        }
    if harness == "vibe":
        return {"PLUGIN_ROOT": plugin}
    root: str = "RK_PLUGIN_ROOT" if harness == "opencode" else "PLUGIN_ROOT"
    return {"RK_HARNESS": harness, root: plugin}


HOOK_REPO: tuple[list[str], ...] = (
    ["init", ".", "--kinds", "software", "--mode", "full"],
    ["add", "decision", "Plain text", "--owner", "user", "--desc",
     "Files are plain text.", "--because", "to read them", "--then",
     "nothing: so already"],
    ["add", "stage", "software-hooks", "--desc", "A stage for the hooks.", "--open",
     "--why", "to try them", "--why-by", "user", "--from", "D-1"],
    ["add", "task", "Write a.txt", "--desc", "The task a brief may name.",
     "--note", "DELIVERABLE: a.txt NOT IN SCOPE: the rest"],
)


def hooks_run(calls: list[Call]) -> Callable[[Side], Results]:
    def run(side: Side) -> Results:
        sid: dict[str, str] = {"CLAUDE_CODE_SESSION_ID": SID}
        side.run(["git", "init", "-q", "-b", "main"], {})
        out: Results = [
            (f"set-up {' '.join(args[:3])}", side.rk(args, sid)) for args in HOOK_REPO
        ]
        for name in ("a.txt", "notes.txt"):
            (side.repo / name).write_text("line one\nbeta\n", encoding="utf-8")
        side.run(["git", "add", "-A"], {})
        side.run(["git", "commit", "-qm", "base"], {})
        store: str = str(side.dir / "store")
        for c in calls:
            stdin: str = c.stdin.replace("{cwd}", str(side.repo)).replace(
                "{store}", store).replace("{transcript}", store)
            args: list[str] = ["hook", c.event]
            if c.harness == "vibe":
                args.append("vibe")
            label: str = f"{c.label} [{c.event}]"
            out.append((label, side.rk(args, hook_env(side, c.harness), stdin)))
        out += [(f"file {k}", v) for k, v in side.files().items()]
        return out

    return run


# ---- time -------------------------------------------------------------------------

RUNS: int = 30
SLOWER_S: float = 0.003


def time_mode(base: Path, codes: dict[str, Path]) -> list[str]:
    """R2: six hook calls and two commands, old and new by turns, the fastest of
    RUNS each."""
    brief: str = "DELIVERABLE: x\nTASK: T-1"
    cases: list[Call] = [
        shell_call("claude-code", "echo hi", "a plain shell line"),
        shell_call("claude-code", "rm notes.txt", "a delete"),
        Call("an edit", "claude-code", "pre-tool", json.dumps({
            "cwd": "{cwd}", "tool_name": "Edit",
            "tool_input": {"file_path": "{cwd}/a.txt", "old_string": "beta"},
        })),
        Call("a brief", "claude-code", "pre-tool", json.dumps({
            "cwd": "{cwd}", "tool_name": "Agent",
            "tool_input": {"prompt": brief, "name": "jr1"},
        })),
        Call("a prompt", "claude-code", "prompt", json.dumps(
            {"cwd": "{cwd}", "session_id": SID, "prompt": "what about plain text?"})),
        Call("a session start", "claude-code", "start", json.dumps(
            {"cwd": "{cwd}", "session_id": SID, "source": "startup"})),
    ]
    sides: dict[str, Side] = {
        w: Side(base / w, codes[w], "installed") for w in ("old", "new")
    }
    for each in sides.values():
        hooks_run([])(each)
    # two commands the user waits for, beside the hooks
    commands: tuple[list[str], ...] = (["list"], ["find", "plain text"])
    out: list[str] = []
    for c in [*cases, *commands]:
        label: str = c.label if isinstance(c, Call) else f"rk {c[0]}"
        best: dict[str, float] = {w: float("inf") for w in sides}
        for i in range(RUNS + 1):  # the first one writes the .pyc files
            for w in ("old", "new") if i % 2 else ("new", "old"):  # who is first
                side: Side = sides[w]
                args: list[str]
                env: dict[str, str] = {"CLAUDE_CODE_SESSION_ID": SID}
                stdin: str = ""
                if isinstance(c, Call):
                    args, env = ["hook", c.event], hook_env(side, c.harness)
                    stdin = c.stdin.replace("{cwd}", str(side.repo))
                else:
                    args = c
                t0: float = time.perf_counter()
                side.rk(args, env, stdin)
                if i:
                    best[w] = min(best[w], time.perf_counter() - t0)
        figures: str = (
            f"{label}: old {best['old'] * 1000:.1f} ms, "
            f"new {best['new'] * 1000:.1f} ms"
        )
        print(f"time: {figures}", file=sys.stderr)
        if best["new"] > best["old"] + SLOWER_S:
            out.append(f"time: slower: {figures}")
    return out


# ---- moved ------------------------------------------------------------------------


class Item(NamedTuple):
    kind: str  # function, class, value
    name: str
    file: str
    text: str


def program_files(tree: Path) -> list[Path]:
    """The program modules under `tree`/src/research_kit: every .py but the tests."""
    return sorted(
        p for p in (tree / "src" / "research_kit").rglob("*.py")
        if not p.name.startswith(("test_", "test-")) and "node_modules" not in p.parts
    )


def module_aliases(trees: list[Path]) -> dict[str, str]:
    """Each name an rk module goes by -> its file's stem, over all of `trees`."""
    out: dict[str, str] = {}
    for tree in trees:
        files: list[Path] = program_files(tree)
        out.update({p.stem: p.stem for p in files})
        for p in files:
            for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                    "research_kit"
                ):
                    out.update({
                        a.asname: a.name for a in node.names
                        if a.asname and node.module == "research_kit.scripts"
                    })
    return out


class Unprefix(ast.NodeTransformer):
    """`module.name` -> `name`; an import of an rk module goes."""

    def __init__(self, modules: set[str]) -> None:
        self.modules: set[str] = modules

    def visit_Attribute(self, node: ast.Attribute) -> ast.expr:
        self.generic_visit(node)
        if isinstance(node.value, ast.Name) and node.value.id in self.modules:
            return ast.Name(id=node.attr, ctx=node.ctx)
        return node

    def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.stmt:
        if (node.module or "").startswith("research_kit"):
            return ast.Pass()
        return node


def normal(node: ast.AST, modules: set[str]) -> str:
    """The text of `node` without module names in front; a local variable that happens
    to be called like a module keeps its attributes."""
    bound: set[str] = {
        n.id for n in ast.walk(node)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    } | {n.arg for n in ast.walk(node) if isinstance(n, ast.arg)}
    new: ast.AST = Unprefix(modules - bound).visit(copy.deepcopy(node))
    for n in ast.walk(new):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first: ast.stmt | None = n.body[0] if n.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                if isinstance(first.value.value, str):  # a move may indent it anew
                    first.value.value = inspect.cleandoc(first.value.value)
        body: object = getattr(n, "body", None)
        if isinstance(body, list) and len(body) > 1:  # where an import stood
            body[:] = [s for s in body if not isinstance(s, ast.Pass)] or body[:1]
    return ast.unparse(ast.fix_missing_locations(new))


def comment_lines(source: str) -> dict[int, str]:
    return {
        t.start[0]: t.string.lstrip("#")
        for t in tokenize.generate_tokens(io.StringIO(source).readline)
        if t.type == tokenize.COMMENT
    }


def file_items(path: Path, modules: set[str]) -> list[Item]:
    source: str = path.read_text(encoding="utf-8")
    notes: dict[int, str] = comment_lines(source)
    parsed: ast.Module = ast.parse(source)

    def item(kind: str, name: str, node: ast.stmt, shown: ast.AST) -> Item:
        lines: range = range(node.lineno, (node.end_lineno or node.lineno) + 1)
        said: str = " ".join(
            " ".join(notes[i] for i in lines if i in notes).split()
        ) if kind != "class" else ""
        text: str = normal(shown, modules) + (f"\n# {said}" if said else "")
        return Item(kind, name, path.name, text)

    out: list[Item] = []
    for node in ast.walk(parsed):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(item("function", node.name, node, node))
        elif isinstance(node, ast.ClassDef):
            head: ast.ClassDef = copy.copy(node)
            head.body = [
                s for s in node.body
                if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))
            ] or [ast.Pass()]
            out.append(item("class", node.name, node, head))
    for stmt in parsed.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets: list[ast.expr] = (
                stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            )
            name: str = ", ".join(normal(t, modules) for t in targets)
            out.append(item("value", name, stmt, stmt))
    return out


def items(tree: Path, modules: set[str]) -> list[Item]:
    return [i for p in program_files(tree) for i in file_items(p, modules)]


def strings(tree: Path) -> collections.Counter[str]:
    """Every string constant of the program, but a module's own docstring (rk.py's
    is compared by `help`)."""
    out: collections.Counter[str] = collections.Counter()
    for path in program_files(tree):
        parsed: ast.Module = ast.parse(path.read_text(encoding="utf-8"))
        skip: set[int] = set()
        for node in ast.walk(parsed):
            if not isinstance(
                node,
                (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
            ) or not node.body:
                continue
            first: ast.stmt = node.body[0]
            if not (isinstance(first, ast.Expr)
                    and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                continue
            if isinstance(node, ast.Module):
                skip.add(id(first.value))
            else:
                first.value.value = inspect.cleandoc(first.value.value)
        out.update(
            n.value for n in ast.walk(parsed)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in skip
        )
    return out


def moved(codes: dict[str, Path]) -> list[str]:
    modules: set[str] = set(module_aliases(list(codes.values())))
    old: list[Item] = items(codes["old"], modules)
    new: list[Item] = items(codes["new"], modules)

    def rest(mine: list[Item], theirs: list[Item]) -> list[Item]:
        """`mine` without those `theirs` has with the same name and text."""
        left: collections.Counter[tuple[str, str, str]] = collections.Counter(
            (i.kind, i.name, i.text) for i in theirs
        )
        out: list[Item] = []
        for i in mine:
            if left[(i.kind, i.name, i.text)]:
                left[(i.kind, i.name, i.text)] -= 1
            else:
                out.append(i)
        return out

    gone: list[Item] = rest(old, new)
    added: list[Item] = rest(new, old)
    out: list[str] = []
    for a in gone:
        match: list[Item] = sorted(
            (b for b in added if (b.kind, b.name) == (a.kind, a.name)),
            key=lambda b: b.file != a.file,
        )
        if match:
            added.remove(match[0])
            out.append(
                f"moved: differs: {a.kind} {a.name} ({a.file} -> {match[0].file}): "
                f"{first_diff(a.text, match[0].text)}"
            )
        else:
            out.append(f"moved: gone: {a.kind} {a.name} ({a.file})")
    out += [f"moved: new: {b.kind} {b.name} ({b.file})" for b in added]
    was: collections.Counter[str] = strings(codes["old"])
    now: collections.Counter[str] = strings(codes["new"])
    for word, left in (("gone", was - now), ("new", now - was)):
        out += [
            f"moved: string {word} ({n}x): {text[:120]!r}" for text, n in left.items()
        ]
    return out


# ---- main -------------------------------------------------------------------------

MODES: tuple[str, ...] = ("help", "replay", "hooks", "time", "moved")


def jobs(
    mode: str, base: Path, codes: dict[str, Path]
) -> list[Callable[[], list[str]]]:
    """The parts of `mode` that may run side by side."""
    if mode == "moved":
        return [lambda: moved(codes)]
    if mode == "time":
        return [lambda: time_mode(base / "time", codes)]
    run: Callable[[Side], Results] = help_texts
    out: list[Callable[[], list[str]]] = []
    if mode == "replay":
        lines: list[Line] = command_list(COMMANDS.read_text(encoding="utf-8"))
        out.append(lambda: missing_commands(base / "table", codes, lines))
        run = replay_run(lines)
    if mode == "hooks":
        run = hooks_run(hook_calls())
    for way in WAYS:
        out.append(
            lambda w=way: both(mode, base / f"{mode}-{w}", codes, w, run)  # type: ignore[misc]
        )
    return out


def main(argv: list[str]) -> int:
    if not argv or len(argv) > 2 or argv[0].startswith("-") or (
        argv[1:] and argv[1] not in MODES
    ):
        print(__doc__, file=sys.stderr)
        return 2
    modes: list[str] = argv[1:] or [m for m in MODES if m != "time"]
    base: Path = Path(tempfile.mkdtemp(prefix="samerk-")).resolve()
    try:
        codes: dict[str, Path] = {w: base / "code" / w for w in ("old", "new")}
        export(argv[0], codes["old"])
        copy_tree(codes["new"])
        todo: list[Callable[[], list[str]]] = [
            j for m in modes for j in jobs(m, base, codes)
        ]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            found: list[str] = [
                line for part in pool.map(lambda j: j(), todo) for line in part
            ]
    finally:
        shutil.rmtree(base)
    for line in found:
        print(line)
    print(
        f"{len(found)} differences against {argv[0]} ({', '.join(modes)})",
        file=sys.stderr,
    )
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
