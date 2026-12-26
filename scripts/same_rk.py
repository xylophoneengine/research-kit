#!/usr/bin/env python3
"""Proof that rk behaves as before (D-700): an old commit's rk against this one.

Run: python3 -I scripts/same_rk.py <old commit> [help|replay|hooks|time|moved]
Without a mode: all but `time`; `moved` then comes last under its own heading and does
not count for the exit code (a step that moves code has such lines; hold them against
the step's cuts). One entry per difference; exit 0 (none), 1 (some).

A step is proven by three things together, never by exit 0 alone: this script without
a mode at 0; its `moved` list, read by a person (a changed condition can stand there
and nowhere else); and `release_check.sh --rules` with ruff and pyrefly (a forgotten
module name in front reads the same here; ruff's F821 finds it).

A new program file is a part of the old module it came from: the one it is named after
(ledger_store.py), else the one whose names it holds. Loaded modules and names are
compared per old module, its parts together; `moved` lists the parts, which alone do
not make the exit code 1. ledger/store.py reads as ledger_store.py, ledger/cli.py as
ledger.py (FOLDERS): what is compared as text is a flat copy, what runs is the tree; a
loaded __init__.py is not told. Two files that would read as one name stop the run.

The old rk is `git archive` of <old commit>, the new one a copy of the tree this file
stands in (uncommitted changes count). Both run in a temp folder, with their own HOME,
caches and RK_INDEX_DIR, one after the other at the same path, started both as a file
(rk.py) and the way the installed command imports it. POSIX only.

help    `--help` of rk and of each command
replay  the commands of same_rk_commands.txt: output, error text and exit code of each,
        at the end every file they left
hooks   every input of the four fixture files (and a few made here), per harness:
        the answer, the rk modules loaded (by file name; not counted: files that hold
        only values, and harness.py, once caps.py, which every call loads since T-689),
        sys.path, and at the end the files left, those in its TMPDIR too. Then the
        answer to each line that the tests of the guard judge (GUARD_TABLES), by the
        lead and a teammate of Claude Code. A line is a text for the hook, never run
moved   the text of every function, class head, module value and other module-level
        statement, found by name wherever it lives now (a name that several modules
        have: within its module), every changed line; a module loaded by one of rk's
        loaders reads as the module's name, and `module.` in front of a name that only
        this module's file defines (and no other) or passes on is no difference; and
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
import difflib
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
TOPS: tuple[str, ...] = ("src", "adapters", "scripts", "tests")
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
# `rk hook ...` run through this, to say afterwards what the start left in the process
PROBE: str = """\
import atexit, json, os, runpy, sys
out, root, target = sys.argv[1:4]
sys.argv = [target, *sys.argv[4:]]


def report() -> None:
    files = (getattr(m, "__file__", None) for m in list(sys.modules.values()))
    top = os.path.join(root, "research_kit", "scripts")
    paths = [os.path.relpath(f, top)[:-3].split(os.sep)
             for f in files if f and f.startswith(root)]
    with open(out, "w", encoding="utf-8") as fh:
        silent = ("__init__", "constants", "caps", "harness")
        found = sorted({"/".join(p) for p in paths if p[-1] not in silent})
        json.dump({"rk modules": found, "sys.path": sys.path}, fh)


def leave(code: int, really=os._exit) -> None:
    report()
    really(code)


os._exit = leave
atexit.register(report)
runpy.run_path(target, run_name="__main__")
"""
# `rk hook pre-tool` for many inputs, in one process: one for each takes minutes
MANY: str = """\
import contextlib, io, json, os, runpy, sys, tempfile
given, out, target = sys.argv[1:4]
sys.argv = [target, "hook", "pre-tool"]
answers = []
with open(given, encoding="utf-8") as fh:
    inputs = json.load(fh)
for text in inputs:
    said, end = io.StringIO(), None
    with tempfile.TemporaryFile() as fh:  # the hook reads the descriptor
        fh.write(text.encode("utf-8"))
        fh.seek(0)
        os.dup2(fh.fileno(), 0)
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        try:
            runpy.run_path(target, run_name="__main__")
        except SystemExit as e:
            end = e.code
    answers.append(f"exit {end}\\n{said.getvalue()}")
with open(out, "w", encoding="utf-8") as fh:
    json.dump(answers, fh)
"""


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
    """The folders TOPS of `commit` in `dest`, through a file (T-608)."""
    tops: list[str] = subprocess.run(  # a commit before T-678 has no tests/
        ["git", "-C", str(ROOT), "ls-tree", "--name-only", commit, "--", *TOPS],
        check=True, capture_output=True, text=True,
    ).stdout.split()
    dest.mkdir(parents=True)
    tar: Path = dest.with_suffix(".tar")
    subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", "-o", str(tar), commit,
         "--", *tops],
        check=True,
    )
    with tarfile.open(tar) as t:
        if hasattr(tarfile, "data_filter"):  # 3.12, and patched older ones
            t.extractall(dest, filter="data")
        else:
            t.extractall(dest)
    tar.unlink()


SKIP: Callable[[str, list[str]], set[str]] = shutil.ignore_patterns(
    "__pycache__", "node_modules", "*.egg-info"
)


def copy_tree(dest: Path) -> None:
    """The new side's src/ and adapters/ as they stand, uncommitted changes in."""
    for name in ("src", "adapters"):
        shutil.copytree(ROOT / name, dest / name, ignore=SKIP)


# rk's folders of modules and the entry file of each. They were flat files before T-677
FOLDERS: dict[str, str] = {"ledger": "cli", "hook": "main"}
# a file that went on into another folder or name is read as the one it was
MOVED: dict[str, str] = {
    "harness": "caps",
    "agents/guide": "guide",
    "agents/sandbox": "sandbox",
    "agents/browser": "browser",
    "agents/brief": "taskbrief",
    "ledger/search/lookup": "recall",
    "ledger/search/index": "rkindex",
    "ledger/search/semantic": "semantic",
    "ledger/search/vectors": "vectors",
    "ledger/story/story": "story",
    "ledger/viewer/server": "ui",
    "ledger/viewer/notes": "notes",
    "ledger/git/commits": "trail",
    "ledger/git/trail": "ledger/trail",
    "hook/start_text": "session",
    "hook/guard/calls": "hook/files",
    "hook/guard/shell": "hook/shell",
    "hook/guard/delete": "hook/delete",
    "hook/guard/team": "hook/team",
    "ledger/core/model": "ledger/model",
    "ledger/core/store": "ledger/store",
    "ledger/core/status": "ledger/status",
    "ledger/core/config": "ledger/rules",
    "ledger/core/clashes": "ledger/numbers",
    "ledger/core/merge": "ledger/mend",
    "ledger/entry_ops/add": "ledger/add",
    "ledger/entry_ops/importing": "ledger/importing",
    "ledger/entry_ops/changes": "ledger/changes",
    "ledger/entry_ops/decisions": "ledger/decisions",
    "ledger/stage_ops/opening": "ledger/stages",
    "ledger/stage_ops/closing": "ledger/stage_close",
    "ledger/stage_ops/record": "ledger/record",
    "ledger/stage_ops/sessions": "ledger/sessions",
    "ledger/git/reading": "ledger/git",
    "ledger/git/files": "ledger/refs",
    "ledger/git/teardown": "ledger/teardown",
    "ledger/show/views": "ledger/views",
    "ledger/show/doctor": "ledger/checks",
    "ledger/core/stage": "stage",
    "ledger/story/trace": "trace",
    "ledger/core/entry_types/basis": "ledger/core/basis",
    "ledger/core/entry_types/stage": "stage",
    "ledger/project/config": "ledger/rules",
    "ledger/core/entry_types/corrections": "ledger/core/corrections",
    "ledger/core/entry_types/status": "ledger/status",
    "ledger/persistence/sqlite/book": "ledger/core/book",
    "ledger/operations/entries/decisions": "ledger/decisions",
    "ledger/trace/way": "trace",
    "ledger/operations/entries/again": "ledger/entry_ops/again",
    "ledger/operations/entries/changes": "ledger/changes",
    "ledger/operations/entries/steps": "ledger/entry_ops/steps",
    "ledger/operations/entries/add": "ledger/add",
    "ledger/operations/entries/importing": "ledger/importing",
    "ledger/operations/entries/pins": "ledger/entry_ops/pins",
    "ledger/operations/entries/repairs": "ledger/entry_ops/repairs",
    "ledger/operations/entries/setting": "ledger/entry_ops/setting",
    "ledger/reports/doctor": "ledger/checks",
    "ledger/reports/views": "ledger/views",
    "ledger/operations/stages/closing": "ledger/stage_close",
    "ledger/operations/stages/opening": "ledger/stages",
    "ledger/operations/stages/record": "ledger/record",
    "ledger/operations/stages/sessions": "ledger/sessions",
    "ledger/trace/data": "ledger/story/data",
    "ledger/trace/overview": "ledger/story/overview",
    "ledger/trace/page": "ledger/story/page",
    "ledger/trace/shapes": "ledger/story/shapes",
    "ledger/trace/story": "story",
    "ledger/trace/text": "ledger/story/text",
    "ledger/trace/thread": "ledger/story/thread",
    "ledger/arguments/checks": "ledger/inputs",
    "ledger/arguments/options": "ledger/options",
    "ledger/arguments/request": "ledger/request",
    "ledger/persistence/sqlite/vectors": "vectors",
    "kit/sync": "sync",
}


def flat_stem(path: str) -> str:
    """The flat name of a module given as folder/stem: "ledger/store" is ledger_store,
    "ledger/cli" is ledger, "rk" is rk; of deeper folders the last one counts, so
    "ledger/core/constants" is core_constants."""
    folder, _, stem = MOVED.get(path, path).rpartition("/")
    if not folder:
        return stem
    if stem == FOLDERS.get(folder):
        return folder
    return f"{folder.rpartition('/')[2]}_{stem}"


def flat_text(text: str, modules: set[str]) -> str:
    """`text` with each of `modules` ("ledger/core/store") named by its flat name:
    where it is imported, in research_kit.scripts.ledger.core.store,
    "ledger/core/store.py", "ledger" / "core" / "store.py" and "ledger.core.store". No
    line is added or goes."""
    folders: list[str] = sorted(
        {m.rpartition("/")[0] for m in modules if "/" in m}, key=len, reverse=True
    )

    def any_of(sep: str) -> str:
        """A group that matches one of the folders, written with `sep`."""
        return "(" + "|".join(re.escape(f.replace("/", sep)) for f in folders) + ")"

    def flat(folder: str, stem: str) -> str:
        """The flat name of folder/stem, "" when it is none of `modules`."""
        path: str = re.sub(r'\.|" / "', "/", folder) + f"/{stem}"
        return flat_stem(path) if path in modules else ""

    def imported(m: re.Match[str]) -> str:
        """An import of flat modules, each still bound to its old name."""
        return "from research_kit.scripts import " + re.sub(
            r"(\w+)( as \w+)?",
            lambda n: (flat(m[1], n[1]) + (n[2] or f" as {n[1]}"))
            if flat(m[1], n[1]) else n[0],
            m[2],
        )

    def named(m: re.Match[str]) -> str:
        """The match with its folder and stem as one flat name, or unchanged."""
        new: str = flat(m[2], m[3])
        return f"{m[1]}{new}{m[4]}" if new else m[0]

    dots: str = any_of(".")
    text = re.sub(
        rf"from research_kit\.scripts\.{dots} import (\([\w\s,]+\)|\w[\w, ]*)",
        imported, text,
    )
    for pattern in (
        rf"(research_kit\.scripts\.){dots}\.(\w+)()",
        rf"(\b){any_of('/')}/(\w+)(\.py\b)",
        rf'("){any_of(chr(34) + " / " + chr(34))}" / "(\w+)(\.py")',
        rf'("){dots}\.(\w+)(")',
    ):
        text = re.sub(pattern, named, text)
    return text


def refuse_same_names(modules: list[str]) -> None:
    """Ends the run when two of `modules` have one flat name: one would overwrite the
    other, and an old file left beside its new folder would not be seen."""
    read_as: dict[str, str] = {}
    for m in modules:
        first: str = read_as.setdefault(flat_stem(m), m)
        if first != m:
            sys.exit(
                f"{SCRIPTS}/{first}.py and {SCRIPTS}/{m}.py both read as "
                f"{flat_stem(m)}.py: one is left over, or needs a name of its own in "
                "MOVED (scripts/same_rk.py)"
            )


def flat_copy(tree: Path, dest: Path) -> Path:
    """A copy of `tree` in `dest` to be read, not run: the modules in folders (and
    those of MOVED) are flat files under their old names, and every program and test
    names them so. A tree without such folders is returned as it is; one where two
    files get the same name is refused."""
    top: Path = tree / SCRIPTS
    every: list[str] = sorted(
        p.relative_to(top).with_suffix("").as_posix() for p in top.rglob("*.py")
        if p.stem != "__init__"
    )
    modules: set[str] = {m for m in every if "/" in m or m in MOVED}
    if not any("/" in m for m in modules):
        return tree
    refuse_same_names(every)
    for d in TOPS:
        if (tree / d).is_dir():
            shutil.copytree(tree / d, dest / d, ignore=SKIP)
    for m in modules:
        (dest / SCRIPTS / f"{m}.py").rename(dest / SCRIPTS / f"{flat_stem(m)}.py")
    for p in dest.rglob("*"):
        if p.suffix in (".py", ".sh") and p.is_file():
            p.write_text(flat_text(p.read_text("utf-8"), modules), encoding="utf-8")
    return dest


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
        """The differing line around the first differing column."""
        line: str = lines[n] if n < len(lines) else "<no line>"
        return repr(line[max(0, col - 60):col + 100])

    return f"line {n + 1}: old {at(a)} new {at(b)}"


class Side:
    """One rk, installed in `base`/side with a HOME, caches and a project of its own."""

    def __init__(self, base: Path, code: Path, way: str) -> None:
        """Copies `code` under `base`/side; `way` is one of WAYS."""
        self.dir: Path = base / "side"
        self.code: Path = self.dir / "code"
        shutil.copytree(code, self.code)
        self.repo: Path = self.dir / "repo"
        self.home: Path = self.dir / "home"
        for d in (self.repo, self.home, self.dir / "bin", self.dir / "tmp"):
            d.mkdir(parents=True)
        self.probe: Path = self.dir / "bin" / "probe.py"
        self.probe.write_text(PROBE, encoding="utf-8")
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
            "TMPDIR": str(self.dir / "tmp"),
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
        """Runs `argv` in the side's project with its environment; a failure is the
        caller's to judge."""
        return subprocess.run(
            argv, cwd=self.repo, env=self.env(extra), input=stdin,
            capture_output=True, encoding="utf-8", errors="replace", timeout=120,
            check=False,
        )

    def rk(
        self, args: list[str], extra: dict[str, str], stdin: str = "",
        probed: dict[str, str] | None = None,
    ) -> str:
        """Exit code, output and error text of `rk <args>` as one text; `probed`
        (new file -> the old module it is a part of): and what PROBE says the run
        had loaded at its end, a part counted as its module."""
        argv: list[str] = [sys.executable, "-I", str(self.target), *args]
        said: Path = self.dir / "probe.json"
        if probed is not None:
            argv[2:3] = [
                str(self.probe), str(said), str(self.code / "src"), str(self.target)
            ]
        p: subprocess.CompletedProcess[str] = self.run(argv, extra, stdin)
        out: str = f"exit {p.returncode}\n{p.stdout}\n--- stderr ---\n{p.stderr}"
        if probed is not None:
            loaded: str = "no report"
            if said.is_file():
                got: dict[str, list[str]] = json.loads(said.read_text("utf-8"))
                stems: list[str] = [flat_stem(m) for m in got["rk modules"]]
                got["rk modules"] = sorted({probed.get(m, m) for m in stems})
                loaded = "\n".join(f"{k}: {v}" for k, v in got.items())
                said.unlink()
            out += f"\n--- loaded ---\n{loaded}"
        return out

    def judged(self, inputs: list[str], extra: dict[str, str]) -> list[str]:
        """The exit code and answer of `rk hook pre-tool` to each of `inputs`."""
        given: Path = self.dir / "given.json"
        said: Path = self.dir / "said.json"
        given.write_text(json.dumps(inputs), encoding="utf-8")
        p: subprocess.CompletedProcess[str] = self.run(
            [sys.executable, "-I", "-c", MANY, str(given), str(said), str(self.target)],
            extra,
        )
        assert p.returncode == 0, p.stderr
        answers: list[str] = json.loads(said.read_text("utf-8"))
        return answers

    def files(self) -> dict[str, str]:
        """Every file of the project, HOME, the cache and TMPDIR; of .git only what
        rk writes (the exclude block, the commit-msg hook)."""
        out: dict[str, str] = {}
        wrote: list[Path] = []  # named after a timestamp: numbered by last write
        for top in ("repo", "home", "cache", "tmp"):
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
                    out[rel] = f"mode {p.stat().st_mode & 0o777:o}\n" + (
                        p.read_bytes().decode("utf-8", "backslashreplace")
                    )
        for n, p in enumerate(sorted(wrote, key=lambda f: f.stat().st_mtime_ns), 1):
            out[f"{p.parent.name}/file {n}"] = (
                f"mode {p.stat().st_mode & 0o777:o}\n" + p.read_text(encoding="utf-8")
            )
        return out


Results = list[tuple[str, str]]  # (what, its text), in the order it happened


def compare(tag: str, old: Results, new: Results) -> list[str]:
    """One line per label whose text differs or that one side alone has."""
    rules: list[tuple[re.Pattern[str], str]] = varies()

    def fixed(text: str) -> str:
        """`text` with what differs between two runs replaced."""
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


# one line of `rk --help`: the group or blanks, the command, what it does
NAMED: re.Pattern[str] = re.compile(r"^[a-z ]{8}([a-z][a-z-]*) {2,}", re.M)


def commands(top: str) -> list[str]:
    """The commands that `rk --help` shows; an older rk has them in braces."""
    return choices(top) or NAMED.findall(top)


def help_texts(side: Side) -> Results:
    """--help of rk, of each command and of each of their subcommands."""
    top: str = side.rk(["--help"], {})
    out: Results = [("rk --help", top)]
    for name in commands(top):
        text: str = side.rk([name, "--help"], {})
        out.append((f"rk {name} --help", text))
        for sub in choices(text):
            out.append(
                (f"rk {name} {sub} --help", side.rk([name, sub, "--help"], {}))
            )
    return out


# ---- replay -----------------------------------------------------------------------


class Line(NamedTuple):
    """One line of the command list: an rk call or a shell line."""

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
    """A run of `lines` on a side, ending with the files it left."""

    def run(side: Side) -> Results:
        """Output of each line, then each file."""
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
        have |= set(commands(side.rk(["--help"], {})))
        shutil.rmtree(side.dir)
    assert have, "`rk --help` shows no command table"
    return [
        f"replay: `{name}` is a command of rk and {COMMANDS.name} does not run it"
        for name in sorted(have - used)
    ]


# ---- hooks ------------------------------------------------------------------------


class Call(NamedTuple):
    """One hook call: who hands what to which event."""

    label: str
    harness: str
    event: str
    stdin: str  # with {cwd} and {store}


FIXTURE_FILES: dict[str, str] = {
    "codex": "tests/test_codex_fixtures-0.177.4.jsonl",
    "opencode": "tests/test_opencode_fixtures-2.5.1.jsonl",
    "vibe": "tests/test_vibe_fixtures-3.2.3.jsonl",
}
HEREDOC: str = "tests/hooks/test-guard-heredoc.jsonl"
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
    """The objects of a JSON-lines file; blank lines are skipped."""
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
    """The pre-tool call of `harness` for one shell command; `child`: by a
    teammate."""
    stdin: dict[str, Any] = {
        "session_id": SID, "cwd": "{cwd}", "tool_name": SHELL_TOOL[harness],
        "hook_event_name": "pre_tool" if harness == "vibe" else "PreToolUse",
        "tool_input": {"command": command, **more},
    }
    if child:
        stdin["agent_id"] = "child-1"
        stdin["agent_type"] = "general-purpose"
    return Call(label, harness, "pre-tool", json.dumps(stdin))


def _fixture_calls() -> list[Call]:
    """The inputs of the fixture files; Codex rows also as Claude Code's."""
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
    return out


def _heredoc_calls() -> list[Call]:
    """Each heredoc line per harness, and once as a teammate's."""
    out: list[Call] = []
    for row in rows(ROOT / HEREDOC):
        for harness in SHELL_TOOL:
            out.append(
                shell_call(harness, row["cmd"], f"{harness} heredoc {row['name']}")
            )
        out.append(shell_call(
            "claude-code", row["cmd"], f"claude-code teammate heredoc {row['name']}",
            child=True,
        ))
    return out


def _delete_calls() -> list[Call]:
    """A delete, a commit and a push per harness, by the lead and a teammate."""
    out: list[Call] = []
    for harness in SHELL_TOOL:  # one delete per harness, lead and teammate
        for command in ("rm notes.txt", "git commit -m x", "git push"):
            for child in (False, True):
                out.append(shell_call(
                    harness, command, f"{harness} child={child} {command}", child
                ))
    return out


# the tables of shell lines in GUARD_TESTS: what passes, and what deletes
GUARD_TESTS: str = "tests/test_rk.py"
GUARD_TABLES: tuple[str, ...] = (
    "SMALL_FAULTS", "CASE_PATTERNS", "DRY_RUNS", "REAL_DELETES"
)


def _strings(table: object) -> list[str]:
    """The texts in a table of tuples, or in the values of a dict of them."""
    if isinstance(table, str):
        return [table]
    if isinstance(table, dict):
        return _strings(tuple(table.values()))
    return [x for t in table for x in _strings(t)] if isinstance(table, tuple) else []


def guard_lines() -> list[str]:
    """The lines of GUARD_TABLES. Of the test file only these tables and what they are
    made of (`NOTE`, `_py`) are evaluated: to import it would load rk."""
    made: dict[str, ast.stmt] = {}
    for s in ast.parse((ROOT / GUARD_TESTS).read_text(encoding="utf-8")).body:
        if isinstance(s, ast.FunctionDef):
            made[s.name] = s
        if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name):
            made[s.target.id] = s
    needed: list[str] = list(GUARD_TABLES)
    for name in needed:  # grows while it is walked
        needed += [
            n.id for n in ast.walk(made[name])
            if isinstance(n, ast.Name) and n.id in made and n.id not in needed
        ]
    code: ast.Module = ast.Module(
        body=[s for name, s in made.items() if name in needed], type_ignores=[]
    )
    values: dict[str, object] = {}
    exec(compile(code, GUARD_TESTS, "exec"), values)
    return list(dict.fromkeys(x for t in GUARD_TABLES for x in _strings(values[t])))


def guard_calls() -> list[Call]:
    """Each of `guard_lines` by the lead and by a teammate, under Claude Code: how the
    others word an answer is in the calls above."""
    return [
        shell_call("claude-code", line, f"guard child={child} {line!r}", child)
        for line in guard_lines() for child in (False, True)
    ]


def _made_calls() -> list[Call]:
    """Events and tools that no fixture file has, then two bad inputs."""
    out: list[Call] = []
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
            ("Edit", {
                "file_path": "{cwd}/pm/ledger/2026/12-W52-ledger.jsonl",
                "old_string": "a",
            }),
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


def hook_calls() -> list[Call]:
    """Every hook input of the run, in the order both sides get them."""
    return [*_fixture_calls(), *_heredoc_calls(), *_delete_calls(), *_made_calls()]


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


def hooks_run(
    calls: list[Call], parts: dict[str, str], guarded: list[Call]
) -> Callable[[Side], Results]:
    """A run of `calls` on a side with a ledger repo, then of the shell calls `guarded`
    in one process (their answers only); `parts`: see `part_of`."""

    def run(side: Side) -> Results:
        """Set-up outputs, the answer of each call, then each file."""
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
            out.append(
                (label, side.rk(args, hook_env(side, c.harness), stdin, probed=parts))
            )
        inputs: list[str] = [
            c.stdin.replace("{cwd}", str(side.repo)) for c in guarded
        ]
        answers: list[str] = side.judged(inputs, hook_env(side, "claude-code"))
        out += [(c.label, text) for c, text in zip(guarded, answers)]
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
        hooks_run([], {}, [])(each)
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
    """One piece of a program file that `moved` compares."""

    kind: str  # function, class, value
    name: str
    file: str
    text: str
    strings: tuple[str, ...]  # its string constants


def program_files(tree: Path) -> list[Path]:
    """The program modules under `tree`/src/research_kit: every .py but the tests and,
    in a commit before T-678, the scenarios (same_tests.py compares both)."""
    return sorted(
        p for p in (tree / "src" / "research_kit").rglob("*.py")
        if not p.name.startswith(("test_", "test-"))
        and not {"node_modules", "scenarios"} & set(p.parts)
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
        out.update({
            p.parent.name: p.parent.name for p in files
            if p.name == "__init__.py" and p.parent.name != "scripts"
        })
    return out


class Unprefix(ast.NodeTransformer):
    """`module.name` -> `name`; an import of an rk module goes."""

    def __init__(self, modules: set[str]) -> None:
        """`modules`: the names that stand for an rk module."""
        self.modules: set[str] = modules

    def visit_Attribute(self, node: ast.Attribute) -> ast.expr:
        """Drops the module in front of a name."""
        self.generic_visit(node)
        if isinstance(node.value, ast.Name) and node.value.id in self.modules:
            return ast.Name(id=node.attr, ctx=node.ctx)
        return node

    def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.stmt:
        """An import of rk becomes `pass`, which `normal` takes out."""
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
        for field in ("body", "orelse", "finalbody"):  # where an import stood
            body: object = getattr(n, field, None)
            if isinstance(body, list) and len(body) > 1:
                body[:] = [s for s in body if not isinstance(s, ast.Pass)] or body[:1]
    return ast.unparse(ast.fix_missing_locations(new))


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def own(scope: ast.AST) -> list[ast.AST]:
    """The nodes of `scope` but those of the functions inside it."""
    out: list[ast.AST] = []
    todo: list[ast.AST] = list(ast.iter_child_nodes(scope))
    while todo:
        n: ast.AST = todo.pop()
        out.append(n)
        if not isinstance(n, FUNCTIONS):
            todo += ast.iter_child_nodes(n)
    return out


def defined(tree: ast.Module) -> set[str]:
    """The names a module's own file makes: def, class, assignment (at module level,
    or through `global`). A name it imports, or takes over from another module
    (`fold = model.fold`), is not one of them."""
    out: set[str] = {"__file__", "__name__", "__doc__"}  # Python makes these
    todo: list[ast.stmt] = list(tree.body)
    while todo:
        s: ast.stmt = todo.pop()
        if isinstance(s, (*FUNCTIONS, ast.ClassDef)):
            out.add(s.name)
            continue
        if isinstance(s, (ast.Assign, ast.AnnAssign)):
            value: ast.expr | None = s.value
            targets: list[ast.expr] = (
                s.targets if isinstance(s, ast.Assign) else [s.target]
            )
            for n in (n for t in targets for n in ast.walk(t)):
                if isinstance(n, ast.Name) and not (
                    isinstance(value, ast.Attribute) and value.attr == n.id
                ):
                    out.add(n.id)
        for field in ("body", "orelse", "finalbody", "handlers"):
            todo += getattr(s, field, [])
    for n in ast.walk(tree):
        if isinstance(n, ast.Global):
            out.update(n.names)
    return out


# rk's ways of loading a file next to it, gone once modules import each other
LOADERS: tuple[str, ...] = ("_sibling", "_load_sibling", "_load_ledger", "LOAD[0]")


def loaded(node: ast.AST, wrappers: dict[str, str]) -> str:
    """The module `node` loads: a call of one of rk's loaders or of a function of
    `wrappers`, or sys.modules["rk_x"]; "" when it is none of these."""
    if isinstance(node, ast.Subscript) and ast.unparse(node.value) == "sys.modules":
        key: ast.AST = node.slice
        if isinstance(key, ast.Constant) and str(key.value).startswith("rk_"):
            return str(key.value)[3:]
    if not isinstance(node, ast.Call):
        return ""
    called: str = ast.unparse(node.func)
    if called in LOADERS:
        files: list[str] = [
            a.value for a in node.args if isinstance(a, ast.Constant)
            and isinstance(a.value, str) and a.value.endswith(".py")
        ]
        if files:
            return files[-1][:-3]
        return "ledger" if called == "_load_ledger" and not node.args else ""
    return "" if node.args or node.keywords else wrappers.get(called, "")


def loader_wrappers(parsed: ast.Module) -> dict[str, str]:
    """The functions of a module that only hand out one loaded module (`_ledger()`)."""
    out: dict[str, str] = {}
    for f in parsed.body:
        if not isinstance(f, ast.FunctionDef) or f.args.args or f.args.kwonlyargs:
            continue
        got: set[str] = {
            loaded(r.value, {}) for r in ast.walk(f)
            if isinstance(r, ast.Return) and r.value is not None
        }
        if len(got) == 1 and "" not in got:
            out[f.name] = got.pop()
    return out


def module_locals(nodes: list[ast.AST], wrappers: dict[str, str]) -> dict[str, str]:
    """The names that `nodes` make stand for one rk module and nothing else."""
    found: dict[str, set[str]] = {}
    for n in nodes:
        if isinstance(n, ast.ImportFrom) and n.module == "research_kit.scripts":
            for a in n.names:
                found.setdefault(a.asname or a.name, set()).add(a.name)
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            targets: list[ast.expr] = (
                n.targets if isinstance(n, ast.Assign) else [n.target]
            )
            if len(targets) == 1 and isinstance(targets[0], ast.Name):
                found.setdefault(targets[0].id, set()).add(loaded(n.value, wrappers))
    return {k: next(iter(v)) for k, v in found.items() if len(v) == 1 and "" not in v}


class Look(NamedTuple):
    """What one side's names are read by."""

    has: dict[str, set[str]]  # module -> what it defines or passes on (`exports`)
    twice: set[str]  # names that two files define
    parts: dict[str, str]  # new file -> the old module it is a part of


class Canon(ast.NodeTransformer):
    """One form for `_sibling("rk_x", "x.py")`, a local name of it and an import of x:
    `x`. Where x has f, `x.f` reads as `f`: moving f is then no difference, and `x.f`
    that became `y.f` without y having it is one. A name that two files define keeps
    its module in front (a part counted as its old module), but in that module."""

    def __init__(
        self, names: dict[str, str], wrappers: dict[str, str], bound: set[str],
        look: Look, home: str,
    ) -> None:
        """The names of one scope; `home`: the old module of the file."""
        self.names: dict[str, str] = names  # local name -> module
        self.wrappers: dict[str, str] = wrappers
        self.bound: set[str] = bound  # names that are something else here
        self.look: Look = look
        self.home: str = home  # the old module of the file that is read

    def taking(self, node: ast.stmt, target: ast.expr, value: ast.expr) -> ast.AST:
        """`x: ModuleType = <load x>` says no more than the import: it goes."""
        if isinstance(target, ast.Name) and target.id in self.names:
            if loaded(value, self.wrappers) == self.names[target.id]:
                return ast.Pass()
        return self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> ast.AST:
        """A plain `x = <load x>` goes."""
        if len(node.targets) != 1:
            return self.generic_visit(node)
        return self.taking(node, node.targets[0], node.value)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        """A typed `x: T = <load x>` goes."""
        if node.value is None:
            return self.generic_visit(node)
        return self.taking(node, node.target, node.value)

    def visit_Call(self, node: ast.Call) -> ast.AST:
        """A loader call reads as the module's name."""
        name: str = loaded(node, self.wrappers)
        return ast.Name(id=name, ctx=ast.Load()) if name else self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
        """sys.modules["rk_x"] reads as `x`."""
        name: str = loaded(node, self.wrappers)
        return ast.Name(id=name, ctx=node.ctx) if name else self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> ast.Name:
        """A local name of a module reads as the module."""
        return ast.Name(id=self.names.get(node.id, node.id), ctx=node.ctx)

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        """Drops the module in front of a name it has, or names its old module."""
        value: ast.expr = node.value
        module: str = loaded(value, self.wrappers)
        if isinstance(value, ast.Name):
            module = self.names.get(value.id, "") or (
                "" if value.id in self.bound else value.id
            )
        self.generic_visit(node)
        if module and node.attr in self.look.has.get(module, ()):
            home: str = self.look.parts.get(module, module)
            if node.attr not in self.look.twice or home == self.home:
                return ast.Name(id=node.attr, ctx=node.ctx)
            node.value = ast.Name(id=home, ctx=ast.Load())
        return node


def comment_lines(source: str) -> dict[int, str]:
    """Line number -> the text of the comment on it, without #."""
    return {
        t.start[0]: t.string.lstrip("#")
        for t in tokenize.generate_tokens(io.StringIO(source).readline)
        if t.type == tokenize.COMMENT
    }


def constants(tree: ast.AST, loaders: set[str]) -> list[str]:
    """The string constants of `tree`, but docstrings (a function's is in its text,
    a module's is not compared), what a loader is called with and the loaders' own."""
    skip: set[int] = set()
    for node in ast.walk(tree):
        if loaded(node, {}) or (
            isinstance(node, FUNCTIONS) and node.name in loaders
        ):
            skip.update(id(n) for n in ast.walk(node))
        if isinstance(node, (ast.Module, ast.ClassDef, *FUNCTIONS)) and node.body:
            first: ast.stmt = node.body[0]
            if isinstance(first, ast.Expr):
                skip.add(id(first.value))
    return [
        n.value for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
        and id(n) not in skip
    ]


def file_items(path: Path, look: Look) -> list[Item]:
    """The functions, classes, values and statements of one program file."""
    source: str = path.read_text(encoding="utf-8")
    notes: dict[int, str] = comment_lines(source)
    parsed: ast.Module = ast.parse(source)
    wrappers: dict[str, str] = loader_wrappers(parsed)
    here: str = look.parts.get(path.stem, path.stem)
    out: list[Item] = []

    def item(
        kind: str, name: str, node: ast.stmt, shown: ast.AST,
        names: dict[str, str], bound: set[str],
    ) -> None:
        """Adds one piece: its text in one form, plus the comments inside it."""
        lines: range = range(node.lineno, (node.end_lineno or node.lineno) + 1)
        said: str = "".join(
            f"\n# {' '.join(notes[i].split())}" for i in lines
            if i in notes and kind != "class"
        )
        canon: Canon = Canon(names, wrappers, bound, look, here)
        text: str = normal(canon.visit(copy.deepcopy(shown)), set())
        out.append(Item(
            kind, name, path.name, text + said,
            tuple(constants(shown, {*LOADERS, *wrappers})),
        ))

    def visit(
        node: ast.AST, names: dict[str, str], bound: set[str], within: str
    ) -> None:
        """Adds the functions and classes below `node`, named with their parents."""
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNCTIONS):
                inside: list[ast.AST] = list(ast.walk(child))
                taken: set[str] = {
                    n.id for n in inside
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
                } | {n.arg for n in inside if isinstance(n, ast.arg)}
                known: dict[str, str] = {
                    **{k: v for k, v in names.items() if k not in taken},
                    **module_locals(inside, wrappers),
                }
                name: str = within + child.name
                item("function", name, child, child, known, bound | taken)
                visit(child, known, bound | taken, f"{name}.")
                continue
            if isinstance(child, ast.ClassDef):
                head: ast.ClassDef = copy.copy(child)
                head.body = [
                    s for s in child.body if not isinstance(s, FUNCTIONS)
                ] or [ast.Pass()]
                item("class", within + child.name, child, head, names, bound)
                visit(child, names, bound, f"{within}{child.name}.")
                continue
            visit(child, names, bound, within)

    top: dict[str, str] = module_locals(own(parsed), wrappers)
    visit(parsed, top, set(), "")
    for stmt in parsed.body:
        if not isinstance(
            stmt,
            (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign, ast.ClassDef,
             *FUNCTIONS),
        ) and not (  # not a docstring
            isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
        ):  # it runs at every start: `os.umask(...)`, `if __name__ == ...`
            canon: Canon = Canon(top, wrappers, set(), look, here)
            first: str = normal(canon.visit(copy.deepcopy(stmt)), set()).split("\n")[0]
            item("statement", first, stmt, stmt, top, set())
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            if stmt.value is not None and loaded(stmt.value, wrappers):
                continue  # `ledger: ModuleType = _load_ledger()`: an import now
            targets: list[ast.expr] = (
                stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            )
            label: str = ", ".join(ast.unparse(t) for t in targets)
            item("value", label, stmt, stmt, top, set())
    return out


def items(tree: Path, look: Look) -> list[Item]:
    """`file_items` of every program file under `tree`."""
    return [i for p in program_files(tree) for i in file_items(p, look)]


def definitions(tree: Path) -> dict[str, set[str]]:
    """Module (file stem) -> what its file defines."""
    out: dict[str, set[str]] = {}
    for p in program_files(tree):
        out.setdefault(p.stem, set()).update(
            defined(ast.parse(p.read_text(encoding="utf-8")))
        )
    return out


def exports(tree: Path) -> dict[str, set[str]]:
    """Module -> the names it has: what its file defines and what it passes on from
    another of rk's modules (the old front door of a split one)."""
    out: dict[str, set[str]] = definitions(tree)
    links: list[tuple[str, str, str]] = []  # (module, where from, name)
    for p in program_files(tree):
        parsed: ast.Module = ast.parse(p.read_text(encoding="utf-8"))
        nodes: list[ast.AST] = own(parsed)
        modules: dict[str, str] = module_locals(nodes, loader_wrappers(parsed))
        for n in nodes:
            if isinstance(n, ast.ImportFrom) and (n.module or "").startswith(
                "research_kit.scripts."
            ):
                source: str = (n.module or "").rsplit(".", 1)[1]
                links += [
                    (p.stem, source, a.name) for a in n.names
                    if a.asname in (None, a.name)
                ]
            if (
                isinstance(n, ast.Assign) and isinstance(n.value, ast.Attribute)
                and isinstance(n.value.value, ast.Name)
            ):  # x = store.x
                source = modules.get(n.value.value.id, n.value.value.id)
                links += [
                    (p.stem, source, t.id) for t in n.targets
                    if isinstance(t, ast.Name) and t.id == n.value.attr
                ]
    grown: bool = True
    while grown:
        grown = False
        for module, source, name in links:
            if name in out.get(source, ()) and name not in out[module]:
                out[module].add(name)
                grown = True
    return out


def new_parts(
    old: dict[str, set[str]], new: dict[str, set[str]]
) -> dict[str, set[str]]:
    """Old module -> the new program files that hold a part of it: named after it, or
    defining a name its own file no longer has. `old`, `new`: see `definitions`."""
    out: dict[str, set[str]] = {}
    for m, names in old.items():
        left: set[str] = names - new.get(m, set()) - {
            "__file__", "__name__", "__doc__"
        }
        out[m] = {
            n for n in new.keys() - old.keys()
            if n.startswith(f"{m}_") or new[n] & left
        }
    return out


def part_of(
    old: dict[str, set[str]], new: dict[str, set[str]]
) -> dict[str, str]:
    """New file -> the one old module it is a part of: the one it is named after,
    else the one whose names it holds most of. Loaded modules and names are compared
    per old module, its parts taken together."""
    out: dict[str, str] = {}
    held: dict[str, set[str]] = new_parts(old, new)
    for n in sorted(new.keys() - old.keys()):
        of: list[str] = [m for m, files in held.items() if n in files]
        if of:
            out[n] = max(
                of, key=lambda m: (n.startswith(f"{m}_"), len(new[n] & old[m]), m)
            )
    return out


def strings(tree: Path) -> collections.Counter[str]:
    """Every string constant of the program (see `constants`)."""
    out: collections.Counter[str] = collections.Counter()
    for path in program_files(tree):
        parsed: ast.Module = ast.parse(path.read_text(encoding="utf-8"))
        out.update(constants(parsed, {*LOADERS, *loader_wrappers(parsed)}))
    return out


def changed(old: str, new: str) -> str:
    """Every line that differs, `-` the old one and `+` the new one."""
    lines: Iterator[str] = difflib.unified_diff(
        old.split("\n"), new.split("\n"), lineterm="", n=0
    )
    return "".join(
        f"\n    {x[0]} {x[1:].strip()}" for x in list(lines)[2:]
        if not x.startswith("@@")
    )


NEW_PART: str = "moved: new part: "


Key = tuple[str, str, str]  # (kind, name, module or ""), see `_keys`


def _keys(
    old: list[Item], new: list[Item], parts: dict[str, str]
) -> Callable[[Item], Key]:
    """What an item of either side is paired by."""

    def home(i: Item) -> str:
        """The old module of the file `i` stands in."""
        return parts.get(i.file[:-3], i.file[:-3])

    spread: set[tuple[str, str]] = set()  # names that more than one module has
    for side in (old, new):
        homes: dict[tuple[str, str], set[str]] = {}
        for i in side:
            homes.setdefault((i.kind, i.name), set()).add(home(i))
        spread |= {k for k, v in homes.items() if len(v) > 1}

    def key(i: Item) -> Key:
        """What `i` is paired by: with its module where the name alone does not tell
        (and for a statement, which has none), so that two cannot change places."""
        here: bool = i.kind == "statement" or (i.kind, i.name) in spread
        return i.kind, i.name, home(i) if here else ""

    return key


def _rest(
    mine: list[Item], theirs: list[Item], key: Callable[[Item], Key]
) -> list[Item]:
    """`mine` without those `theirs` has with the same key and text."""
    left: collections.Counter[tuple[Key, str]] = collections.Counter(
        (key(i), i.text) for i in theirs
    )
    out: list[Item] = []
    for i in mine:
        if left[(key(i), i.text)]:
            left[(key(i), i.text)] -= 1
        else:
            out.append(i)
    return out


class Pairs(NamedTuple):
    """What pairing the pieces that differ gave."""

    lines: list[str]
    # strings that the lines of a `differs` entry show already
    seen_gone: collections.Counter[str]
    seen_new: collections.Counter[str]


def _pair(gone: list[Item], added: list[Item], key: Callable[[Item], Key]) -> Pairs:
    """A `differs` line for each gone piece that has a new one, else one line per
    name that is gone or new. Takes the paired ones out of `added`."""
    out: list[str] = []
    lone: dict[tuple[str, str, str], list[str]] = {}
    seen_gone: collections.Counter[str] = collections.Counter()
    seen_new: collections.Counter[str] = collections.Counter()
    for a in gone:
        match: list[Item] = sorted(
            (b for b in added if key(b) == key(a)),
            key=lambda b: b.file != a.file,
        )
        if match:
            added.remove(match[0])
            files: str = " -> ".join(dict.fromkeys((a.file, match[0].file)))
            out.append(
                f"moved: differs: {a.kind} {a.name} ({files})"
                + changed(a.text, match[0].text)
            )
            seen_gone += collections.Counter(a.strings) - collections.Counter(
                match[0].strings
            )
            seen_new += collections.Counter(match[0].strings) - collections.Counter(
                a.strings
            )
        else:
            lone.setdefault(("gone", a.kind, a.name), []).append(a.file)
    for b in added:
        lone.setdefault(("new", b.kind, b.name), []).append(b.file)
    out += [  # one line per name, however many files had it (the loaders)
        f"moved: {what}: {kind} {name} ({', '.join(files)})"
        for (what, kind, name), files in lone.items()
    ]
    return Pairs(out, seen_gone, seen_new)


def _string_lines(codes: dict[str, Path], pairs: Pairs) -> list[str]:
    """The string constants gone or new over all files, not shown already."""
    was: collections.Counter[str] = strings(codes["old"])
    now: collections.Counter[str] = strings(codes["new"])
    out: list[str] = []
    for word, left in (
        ("gone", was - now - pairs.seen_gone), ("new", now - was - pairs.seen_new)
    ):
        out += [
            f"moved: string {word} ({n}x): {text[:120]!r}" for text, n in left.items()
        ]
    return out


def moved(codes: dict[str, Path]) -> list[str]:
    """One entry per difference in the program text of `codes` old and new."""
    defs: dict[str, dict[str, set[str]]] = {
        w: definitions(tree) for w, tree in codes.items()
    }
    parts: dict[str, str] = part_of(defs["old"], defs["new"])
    twice: set[str] = {  # a name two files define keeps its module in front
        name for side in defs.values()
        for name, n in collections.Counter(
            x for names in side.values() for x in names
        ).items() if n > 1
    }
    old, new = (
        items(codes[w], Look(exports(codes[w]), twice, parts)) for w in ("old", "new")
    )

    key: Callable[[Item], Key] = _keys(old, new, parts)
    pairs: Pairs = _pair(_rest(old, new, key), _rest(new, old, key), key)
    return [
        *(f"{NEW_PART}{n}.py, of {m}.py" for n, m in sorted(parts.items())),
        *pairs.lines,
        *_string_lines(codes, pairs),
    ]


# ---- main -------------------------------------------------------------------------

MODES: tuple[str, ...] = ("help", "replay", "hooks", "time", "moved")


def jobs(
    mode: str, base: Path, codes: dict[str, Path], flat: dict[str, Path],
    parts: dict[str, str],
) -> list[Callable[[], list[str]]]:
    """The parts of `mode` that may run side by side."""
    if mode == "moved":
        return [lambda: moved(flat)]
    if mode == "time":
        return [lambda: time_mode(base / "time", codes)]
    run: Callable[[Side], Results] = help_texts
    out: list[Callable[[], list[str]]] = []
    if mode == "replay":
        lines: list[Line] = command_list(COMMANDS.read_text(encoding="utf-8"))
        out.append(lambda: missing_commands(base / "table", codes, lines))
        run = replay_run(lines)
    if mode == "hooks":
        run = hooks_run(hook_calls(), parts, guard_calls())
    for way in WAYS:
        out.append(
            lambda w=way: both(mode, base / f"{mode}-{w}", codes, w, run)  # type: ignore[misc]
        )
    return out


def main(argv: list[str]) -> int:
    """Exit 0 without a difference, 1 with some, 2 on a wrong call."""
    if not argv or len(argv) > 2 or argv[0].startswith("-") or (
        argv[1:] and argv[1] not in MODES
    ):
        print(__doc__, file=sys.stderr)
        return 2
    modes: list[str] = argv[1:] or ["help", "replay", "hooks"]
    aside: bool = not argv[1:]  # `moved` too, but it does not count
    base: Path = Path(tempfile.mkdtemp(prefix="samerk-")).resolve()
    try:
        codes: dict[str, Path] = {w: base / "code" / w for w in ("old", "new")}
        export(argv[0], codes["old"])
        copy_tree(codes["new"])
        flat: dict[str, Path] = {
            w: flat_copy(tree, base / "flat" / w) for w, tree in codes.items()
        }
        of: dict[str, str] = part_of(
            definitions(flat["old"]), definitions(flat["new"])
        )
        todo: list[Callable[[], list[str]]] = [
            j for m in modes for j in jobs(m, base, codes, flat, of)
        ]
        if aside:
            todo.append(lambda: moved(flat))
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            parts: list[list[str]] = list(pool.map(lambda j: j(), todo))
    finally:
        shutil.rmtree(base)
    listed: list[str] = parts.pop() if aside else []
    found: list[str] = [line for part in parts for line in part]
    for line in found:
        print(line)
    if aside:
        print(f"---- moved, not counted for the exit code: {len(listed)} ----")
        for line in listed:
            print(line)
    n: int = sum(not x.startswith(NEW_PART) for x in found)  # a part is no difference
    print(
        f"{n} differences against {argv[0]} ({', '.join(modes)})", file=sys.stderr
    )
    return 1 if n else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
