#!/usr/bin/env python3
"""Tests for the ledger store, ledger/. Run: python3 -I test_ledger.py"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import errno
import importlib.util
import io
import itertools
import json
import os
import random
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime, timedelta
from importlib.machinery import ModuleSpec
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from types import ModuleType
from typing import Any, BinaryIO
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import test_stand_in as stand  # noqa: E402
from ledger_lines import (  # noqa: E402
    append, files, in_weeks, place, put as put_lines, read, write,
)

RK_PY: Path = stand.SCRIPTS / "rk.py"
KIT_PY: list[Path] = sorted((stand.SCRIPTS / "kit").glob("*.py"))
_spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk", RK_PY)
assert _spec is not None and _spec.loader is not None
rk: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rk)
kit_files: ModuleType = importlib.import_module("research_kit.scripts.kit.files")
L: ModuleType = rk.ledger.cli
# the parts of the ledger store: a test replaces a name in the file that defines it
MODEL_ENTRY: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry"
)
MODEL_PLACE: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.place"
)
change_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.change"
)
config_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.config"
)
errors_mod: ModuleType = importlib.import_module("research_kit.scripts.ledger.errors")
fold_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.fold"
)
naming_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.naming"
)
place_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.place"
)
session_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.session"
)
stage_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.stage"
)
status_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.status"
)
STATUS: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.status"
)
status_file_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.status_file"
)
STORE: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.jsonl.lock"
)
old_ledger_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.migrations.v0_3_9_to_v0_3_10.old_ledger"
)
reading_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.reading"
)
repair_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.repair"
)
writing_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.writing"
)
GIT: ModuleType = importlib.import_module("research_kit.scripts.ledger.git.reading")
git_call_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.git_call"
)
CHECKS: ModuleType = importlib.import_module("research_kit.scripts.ledger.reports.doctor")
MEND: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.importing.copies"
)
RECORD: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.operations.stages.record"
)
core_stage: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.stage"
)
core_refs: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.refs"
)
wording_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.wording"
)
ADD: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.operations.entries.add"
)
INPUTS: ModuleType = importlib.import_module("research_kit.scripts.ledger.arguments.checks")
REFS: ModuleType = importlib.import_module("research_kit.scripts.ledger.arguments.refs")
RULES: ModuleType = importlib.import_module("research_kit.scripts.ledger.project.config")
STAGE_CLOSE: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.operations.stages.closing"
)
VIEWS: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.reports.views"
)
CONST: ModuleType = importlib.import_module("research_kit.scripts.ledger.constants")
KIT_CONST: ModuleType = importlib.import_module("research_kit.scripts.constants")
Entry = MODEL_ENTRY.Entry
# no session id unless a test sets one (env(...)): claims, the default stage and
# the session start lines depend on it, and the gate may run inside a session
os.environ.pop(KIT_CONST.SID_ENV, None)
os.environ.pop("RK_SESSION_ID", None)
os.environ.pop("CODEX_THREAD_ID", None)
os.environ.pop("OPENCODE_SESSION_ID", None)
os.environ.pop("VIBE_SESSION", None)  # a Vibe shell sets it; same
os.environ.pop("RK_VIBE_PID", None)
os.environ["RK_HARNESS"] = "claude-code"  # the pinned texts are Claude Code's; rows for
# another harness set it with env(...)
# the hooks build a lookup index: in a temp dir, never under the user's home cache
_INDEX_TMP: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
os.environ["RK_INDEX_DIR"] = _INDEX_TMP.name
os.environ["XDG_CACHE_HOME"] = str(Path(_INDEX_TMP.name) / "cache")  # what was told
CLOSED_D1: str = "closed S-1: sign-off D-1\nwrote pm/stages/"  # stage-close receipt


PROJECT: str = "0123456789abcdef"  # the ledger of a test is in weekly files


def new_repo(root: Path) -> Path:
    """Repo dir with an empty ledger and pm/kinds/."""
    repo: Path = root / "repo"
    (repo / "pm" / "kinds").mkdir(parents=True)
    write(repo, [], PROJECT)
    return repo


def put(repo: Path, text: str) -> None:
    """Adds lines written by hand at the end of the ledger."""
    append(repo, *in_weeks(text.splitlines(), read(repo)))


def line_of(repo: Path, n: int) -> str:
    """As the message of a line written by a newer kit calls the n-th line."""
    return place(repo, n).replace(":", " line ")

def ledger_files(repo: Path) -> dict[str, bytes]:
    """Every file of the ledger with what stands in it."""
    return files(repo)


ENDING_CMDS: tuple[str, ...] = ("close", "drop", "shelve", "staged", "land")
# D-636: what add decision and supersede need, for commands run as given
FOLLOW: tuple[str, ...] = ("--then", "nothing:d", "--because", "d")


def lrun_raw(repo: Path, *argv: str) -> tuple[int, str]:
    """The command as given (DB-89 tests: an ending command without --desc)."""
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code: int = L.main([*argv, "--repo", str(repo)])
    return code, buf.getvalue()


def lrun(repo: Path, *argv: str) -> tuple[int, str]:
    """lrun_raw; an ending command (close, drop, shelve, staged, land), add and
    supersede (not an import add) get `--desc d` unless they have one, so tests of
    other rules need not repeat it. So do add decision and supersede with what
    follows (`--then nothing:d`) and why (`--because d`), D-636, and close and
    land with the proof (`--checked c`), D-639. A stage opens as an older kit opened
    it, without a why (it would take a decision, and so a number), and closes with
    `--unchecked d`, T-508."""
    if argv[:1] == ("stage-close",) and "--unchecked" not in argv:
        argv = (*argv, "--unchecked", "d")
    if "--why" not in argv and (
        argv[:1] == ("stage-open",)
        or (argv[:2] == ("add", "stage") and "--open" in argv)
    ):
        asked: Callable[..., dict[str, object]] = RECORD.opening_fields
        RECORD.opening_fields = lambda *_: {}
        try:
            return lrun(repo, *argv, "--why", "d")
        finally:
            RECORD.opening_fields = asked
    ended_add: bool = (  # DB-106: add and supersede need --desc, imports do not
        argv[:1] in (("add",), ("supersede",)) and "--imported" not in argv
    )
    if ended_add and (argv[0] == "supersede" or argv[1:2] == ("decision",)):
        if "--then" not in argv and "--then-task" not in argv:
            argv = (*argv, "--then", "nothing:d")
        if "--because" not in argv:
            argv = (*argv, "--because", "d")
    if argv[:1] in (("close",), ("land",)) and "--checked" not in argv:
        argv = (*argv, "--checked", "c")
    if argv[:1] == ("add",) and "--imported" in argv:  # D-209: an import row needs
        if "--owner" not in argv:  # an owner and, done or dropped, a note
            argv = (*argv, "--owner", "lead")
        end: str = argv[argv.index("--status") + 1] if "--status" in argv else (
            "done" if argv[1:2] == ("decision",) else "")
        if end in ("done", "dropped") and "--note" not in argv:
            argv = (*argv, "--note", "n")
    if argv and (argv[0] in ENDING_CMDS or ended_add) and "--desc" not in argv:
        ids: list[str] = list(itertools.takewhile(lambda x: x[0] != "-", argv[1:]))
        if argv[0] == "staged" and len(ids) > 1:  # one --desc cannot go to several
            for i in ids:  # only an entry without one; a bad id: staged refuses it
                try:
                    bare: bool = not reading_mod.load(repo)[i].desc
                except (KeyError, errors_mod.LedgerError):
                    bare = False
                if bare:
                    lrun_raw(repo, "set", i, "--desc", "d")
        else:
            argv = (*argv, "--desc", "d")
    return lrun_raw(repo, *argv)


def add_bare(
    repo: Path, typ: str, title: str, stage: str = "S-1", note: str = "n",
    status: str = "open",
) -> str:
    """An open entry without a desc (an old ledger's), written as the add event
    itself: `rk add` needs --desc since DB-106. Returns the new id."""
    made: list[str] = []

    def build(state: dict[str, Entry]) -> list[dict[str, object]]:
        eid: str = naming_mod.next_id(state, CONST.BUILTIN_TYPES[typ])
        made.append(eid)
        f: dict[str, object] = {
            "type": typ, "title": title, "status": status, "owner": "lead",
            "stage": stage, "note": note, "links": [], "refs": [],
        }
        return [session_mod.make_event("lead", "add", eid, f)]

    writing_mod.append(repo, build)
    return made[0]


def jl(repo: Path) -> list[dict[str, Any]]:
    return [json.loads(ln) for ln in read(repo) if ln.strip()]


def snapshot(root: Path) -> dict[str, bytes | None]:
    return {
        str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None)
        for p in sorted(root.rglob("*"))
    }


def ev_line(
    eid: str, title: str, typ: str = "task", status: str = "open", owner: str = "lead"
) -> str:
    f: dict[str, object] = {
        "type": typ, "title": title, "status": status, "owner": owner,
        "stage": "", "note": "", "links": [], "refs": [],
    }
    return json.dumps(session_mod.make_event("lead", "add", eid, f)) + "\n"


def test_unknown_type_fails() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out = lrun(repo, "add", "tsak", "x")
        assert code == 1 and "did you mean 'task'" in out, out
        kind: Path = repo / "pm/kinds/k.md"
        kind.write_text("# Kind k\n<!-- rk:type sample SM -->\n")
        assert lrun(repo, "add", "sample", "x")[1] == "logged SM-1: x (no stage)\n"
        kind.write_text("<!-- rk:type Bad -->\n")
        code, out = lrun(repo, "add", "task", "x", "--note", "n")
        assert code == 1 and "k.md:1" in out, out
        kind.write_text("<!-- rk:type foo T -->\n")
        code, out = lrun(repo, "add", "task", "x", "--note", "n")
        assert code == 1 and "k.md:1" in out, out
        assert len(jl(repo)) == 1


def test_concurrent_appends() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        procs: list[subprocess.Popen[bytes]] = [
            subprocess.Popen(
                [sys.executable, "-I", str(RK_PY), "add", "task", f"p{i}",
                 "--note", "n", "--desc", "d", "--repo", str(repo)],
                stdout=subprocess.DEVNULL,
            )
            for i in range(20)
        ]
        assert lrun_raw(repo, "list")[0] == 0  # reads beside the writers
        rcs: list[int] = [p.wait() for p in procs]
        assert all(rc == 0 for rc in rcs), rcs
        ids: list[str] = sorted(e["id"] for e in jl(repo))
        assert ids == sorted(f"T-{i}" for i in range(1, 21)), ids
        # another program holds the index, which lacks the newest line
        lrun_raw(repo, "list")
        sql: ModuleType = importlib.import_module(
            "research_kit.scripts.ledger.persistence.sqlite")
        other: sqlite3.Connection = sqlite3.connect(
            sql.database.index_dir(repo) / sql.database.INDEX_FILE,
            isolation_level=None)
        put(repo, json.dumps(session_mod.make_event("lead", "add", "T-21", {
            "type": "task", "title": "elsewhere", "status": "open"})))
        other.execute("BEGIN IMMEDIATE")
        with mock.patch.object(sql.current, "WAIT_MAX_S", 0.1):
            out: str = lrun(repo, "add", "task", "busy", "--note", "n")[1]
        other.close()
        assert "T-22" in out, out


# ---- Windows, simulated (DB-81): no Windows here, so L.WINDOWS is switched on
# and a fake msvcrt is put where `import msvcrt` finds it.

MSVCRT_SIM: str = '''\
"""rk.py on the Windows lock path: argv[1] = rk.py, the rest its arguments.
msvcrt.locking is simulated by flock, which belongs to the open file as the real
lock does: a POSIX record lock ends when rk closes another handle of that file."""
import errno, fcntl, importlib.util, os, sys, types
import subprocess  # before the fake msvcrt, which it would take for the real one

def locking(fd: int, mode: int, n: int) -> None:
    if mode == 0:  # LK_UNLCK
        fcntl.flock(fd, fcntl.LOCK_UN)
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise OSError(errno.EACCES, "locked") from None

spec = importlib.util.spec_from_file_location("rk", sys.argv[1])
rk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rk)
m = types.ModuleType("msvcrt")
m.LK_UNLCK, m.LK_LOCK, m.LK_NBLCK, m.locking = 0, 1, 2, locking
sys.modules["msvcrt"] = m
rk.ledger.constants.WINDOWS = True
sys.argv = sys.argv[1:]
sys.exit(rk.main())
'''


def fake_msvcrt(
    busy: int = 0, fail: int | None = None
) -> tuple[ModuleType, list[tuple[int, int, int]]]:
    """A recording msvcrt: (mode, fd position, bytes) per locking() call. The
    first `busy` LK_NBLCK tries find the lock taken; `fail`: every call raises
    that errno."""
    calls: list[tuple[int, int, int]] = []

    def locking(fd: int, mode: int, n: int) -> None:
        calls.append((mode, os.lseek(fd, 0, os.SEEK_CUR), n))
        if fail is not None:
            raise OSError(fail, os.strerror(fail))
        if mode == 2 and sum(1 for c in calls if c[0] == 2) <= busy:
            raise OSError(errno.EACCES, "locked")

    m: ModuleType = ModuleType("msvcrt")
    consts: dict[str, object] = {"LK_UNLCK": 0, "LK_LOCK": 1, "LK_NBLCK": 2}
    for k, v in {**consts, "locking": locking}.items():
        setattr(m, k, v)
    return m, calls


@contextlib.contextmanager
def as_windows(msvcrt: ModuleType | None = None) -> Iterator[None]:
    """The ledger's Windows paths for the block, with no wait between tries."""
    old: tuple[bool, float] = (CONST.WINDOWS, CONST.WIN_POLL_S)
    saved: ModuleType | None = sys.modules.get("msvcrt")
    CONST.WINDOWS, CONST.WIN_POLL_S = True, 0.0
    if msvcrt is not None:
        sys.modules["msvcrt"] = msvcrt
    try:
        yield
    finally:
        CONST.WINDOWS, CONST.WIN_POLL_S = old
        if saved is None:
            sys.modules.pop("msvcrt", None)
        else:
            sys.modules["msvcrt"] = saved


def test_windows_lock_concurrent_appends() -> None:
    """test_concurrent_appends on the Windows lock path, msvcrt simulated by a
    lock of the open file, as Windows has it (MSVCRT_SIM): 20 writers, no line
    lost."""
    if stand.WINDOWS:  # test_concurrent_appends takes the real msvcrt lock there
        print("SKIP test_windows_lock_concurrent_appends: no fcntl to simulate it with")
        return
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        sim: Path = Path(d) / "msvcrt_sim.py"
        sim.write_text(MSVCRT_SIM, encoding="utf-8")
        procs: list[subprocess.Popen[bytes]] = [
            subprocess.Popen(
                [sys.executable, "-I", str(sim), str(RK_PY), "add", "task", f"p{i}",
                 "--note", "n", "--desc", "d", "--repo", str(repo)],
                stdout=subprocess.DEVNULL,
            )
            for i in range(20)
        ]
        rcs: list[int] = [p.wait() for p in procs]
        assert all(rc == 0 for rc in rcs), rcs
        ids: list[str] = sorted(e["id"] for e in jl(repo))
        assert ids == sorted(f"T-{i}" for i in range(1, 21)), ids


def test_windows_replace_retries() -> None:
    """Windows refuses os.replace onto a file another process holds open:
    retried. Held for good after a ledger write: a warning on stderr, the
    receipt, exit 0, no .tmp left (D-130); `rk render` then catches up; off Windows
    the same. Held for `rk render` itself (nothing written): still an error."""
    real: Callable[[Any, Any], None] = os.replace
    refusals: list[int] = [2]

    def held(src: str | Path, dst: str | Path) -> None:
        if refusals[0] > 0:
            refusals[0] -= 1
            raise PermissionError(13, "in use")
        real(src, dst)

    def raises(*argv: str) -> bool:
        code, out = lrun(repo, *argv)
        return code == 1 and "in use" in out

    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        status: Path = repo / CONST.STATUS_REL
        tmp: Path = repo / "pm" / "STATUS.md.tmp"
        setattr(os, "replace", held)
        try:
            with as_windows(fake_msvcrt()[0]):
                assert lrun(repo, "add", "task", "a", "--note", "n")[0] == 0
                text: str = status.read_text(encoding="utf-8")
                assert refusals == [0] and "T-1" in text, text
                refusals[0] = place_mod.WIN_REPLACE_TRIES + 1
                err: io.StringIO = io.StringIO()
                with contextlib.redirect_stderr(err):
                    code, out = lrun(repo, "add", "task", "b", "--note", "n")
                assert code == 0 and out.startswith("logged T-2: b"), out
                assert "STATUS.md is locked" in err.getvalue(), err.getvalue()
                assert "rk render" in err.getvalue() and not tmp.exists()
                assert "T-2" not in status.read_text(encoding="utf-8")
                refusals[0] = place_mod.WIN_REPLACE_TRIES + 1
                assert raises("render")  # nothing written: the error stays
                assert lrun(repo, "render")[0] == 0  # released: catches up
                assert "T-2" in status.read_text(encoding="utf-8")
            refusals[0] = 1
            with contextlib.redirect_stderr(err):
                code, out = lrun(repo, "add", "task", "c", "--note", "n")
            assert code == 0 and out.startswith("logged T-3: c"), out
            assert ("could not be written (in use)" in err.getvalue()) is not (
                stand.WINDOWS  # there the second try works
            ), err.getvalue()
        finally:
            setattr(os, "replace", real)
        assert [e["f"]["title"] for e in jl(repo)] == ["a", "b", "c"]


def test_windows_refs_stored_with_slashes() -> None:
    """On Windows a ref given with \\ is stored with /, ..\\ and rooted or drive
    paths are outside the repo; elsewhere a backslash stays a name byte."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "pm" / "notes").mkdir()
        (repo / "pm" / "notes" / "a.md").write_text("a", encoding="utf-8")
        (repo / "pm" / "b.md").write_text("b", encoding="utf-8")
        with as_windows(fake_msvcrt()[0]):
            code, out = lrun(repo, "add", "task", "t", "--note", "n",
                             "--ref", "pm\\notes\\a.md")
            assert code == 0, out
            assert reading_mod.load(repo)["T-1"].refs == ["pm/notes/a.md"]
            code, out = lrun(repo, "reref", "pm\\notes\\a.md", "pm\\b.md")
            assert code == 0, out
            assert reading_mod.load(repo)["T-1"].refs == ["pm/b.md"]
            for bad in ("..\\x.md", "/x.md", "C:x.md", "C:/x.md", "c:\\x.md"):
                code, out = lrun(repo, "set", "T-1", "--ref", bad)
                assert code == 1 and "outside the repo" in out, (bad, out)
            assert REFS.rel_refs(repo, ["doi:10.1\\x"]) == ["doi:10.1\\x"]
        if stand.WINDOWS:
            print("left out: a \\ or C: inside a file name (no Windows name holds one)")
        else:
            assert REFS._posix_ref("a\\b") == "a\\b" and not core_refs.is_outside("C:x.md")
        assert core_refs.is_outside("../x.md") and not core_refs.is_outside("pm/../pm/x.md")


def test_no_git_call() -> None:
    """Only doctor, stage-close, close (the unmerged-branch look, --ref files,
    --commit), staged and land (file tracing; DB-78, DB-89) and commit run git, only
    read-only subcommands, all through ledger.git.run_git (rk commit's few others:
    git_commit); every other command never runs git, but for the question of doctor
    --start whether git has weekly files."""
    store: Path = stand.SCRIPTS / "ledger"
    parts: list[Path] = sorted(
        p for d in ("", "core", "core/entry_types", "operations/entries",
                     "operations/stages", "arguments", "persistence", "persistence/jsonl",
                     "persistence/sqlite", "project",
                     "../migrations/v0_3_9_to_v0_3_10")
        for p in (store / d).glob("*.py")
    ) + [store / f"{m}.py" for m in (
        "git/reading", "git/teardown", "reports/views", "reports/doctor"
    )]
    brief: Path = stand.SCRIPTS / "agents/brief.py"
    check: Path = brief.with_name("brief_check.py")  # rk brief-check
    for src in (RK_PY, *KIT_PY, brief, check, *parts):
        text: str = src.read_text()
        bad: tuple[str, ...] = ("os.system", "os.exec", "os.popen", "import pty")
        assert not any(w in text for w in bad), src
    assert not any("subprocess" in p.read_text() for p in (RK_PY, *KIT_PY))
    briefs: str = brief.read_text() + check.read_text()
    assert "subprocess" not in briefs and "run_git(" not in briefs
    # one text of all parts; those that may ask git come last, below the heading
    asks: list[Path] = [store / f"{m}.py" for m in (
        "project/git_call", "git/reading", "git/teardown", "reports/doctor",
        "operations/entries/commit",
    )]
    assert set(asks) < set(parts), parts
    text = "".join(p.read_text() for p in parts if p not in asks)
    text += "# ---- doctor ---" + "".join(p.read_text() for p in asks)
    assert text.count("subprocess.run(") == 1, "git only through run_git"
    doc_start: int = text.index("# ---- doctor ---")
    doc_end: int = len(text)
    calls: list[int] = [i for i in range(len(text)) if text.startswith("run_git(", i)]
    assert calls and all(doc_start < i < doc_end for i in calls), "git outside doctor"
    run_at: int = text.index("subprocess.run(")
    assert doc_start < run_at < doc_end and text.index("def run_git(") < run_at
    assert git_call_mod.GIT_READ == {
        "status", "diff", "ls-files", "check-ignore", "show", "rev-parse",
        "log", "patch-id",  # T-500: git/commits.py reads commits
        "grep",  # T-829: and the weekly files in them
        "check-attr",  # DB-415: rk doctor asks for the join rule
    }  # design D2: rev-parse joins (git_exclude_file)
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        fakebin: Path = Path(d) / "bin"
        fakebin.mkdir()
        log: Path = Path(d) / "git-calls"
        git: Path = fakebin / "git"
        envlog: Path = Path(d) / "git-env"
        alllog: Path = Path(d) / "git-args"  # every word after -C DIR (teardown)
        stand.stand_in(
            git,
            f'#!/bin/sh\necho "$3" >> "{log}"\nshift 2; echo "$*" >> "{alllog}"\n'
            f'echo "${{GIT_OPTIONAL_LOCKS:-unset}} ${{GIT_DIR:-nodir}}" >> "{envlog}"\n'
            "exit 0\n",
        )
        env: dict[str, str] = {
            **os.environ, "PATH": f"{fakebin}{os.pathsep}{os.environ['PATH']}"
        }

        def tool(*argv: str) -> list[str]:
            """git subcommands (after -C DIR) that one tool call ran."""
            log.write_text("")
            r: subprocess.CompletedProcess[bytes] = subprocess.run(
                [sys.executable, "-I", str(RK_PY), *argv, "--repo", str(repo)],
                env=env, capture_output=True,
            )
            assert r.returncode == 0, (argv, r)
            return log.read_text().split()

        for argv in (
            ("add", "decision", "go", "--owner", "user", "--desc", "d", *FOLLOW),
            ("add", "stage", "software-x", "--open", "--desc", "d", *WHY),
            ("add", "task", "x", "--note", "n", "--desc", "d"),
            ("start", "T-1", "--branch", "t/x"),  # records a name, reads no git
            ("set", "T-1", "--owner", "sr1", "--desc", "d"),
            ("list", "--all"),
            ("show", "T-1"),
            ("add", "decision", "ok", "--owner", "user", "--link", "S-1",
             "--desc", "d", *FOLLOW),
        ):
            assert (got := tool(*argv)) == [], (argv, got, alllog.read_text())
        # close looks for an unmerged branch (DB-89 B2): no branch in the fake git
        assert tool("close", "T-1", "--note", "ok", "--desc", "d") == [
            "ls-files", "rev-parse"
        ]
        (repo / "w.py").write_text("x")
        assert tool("add", "task", "y", "--note", "n", "--desc", "d") == []
        assert tool("close", "T-2", "--note", "ok", "--desc", "d",
                    "--ref", "w.py") == [
            "ls-files", "rev-parse",  # the unmerged-branch look
            "status",  # DB-78: the uncommitted-ref check; the fake git prints
        ]  # nothing, so no names and no warning
        assert tool("add", "task", "z", "--note", "n", "--desc", "d") == []
        # DB-89: staged reads the branch (the fake git has none: no files)
        assert tool("staged", "T-3", "--note", "b", "--desc", "d") == [
            "ls-files", "rev-parse"
        ]
        assert tool("land", "T-3", "--note", "m") == ["ls-files", "rev-parse"]
        # R6 (T-303): the teardown plan runs GIT_READ and `worktree list
        # --porcelain -z` only (the fake git has no branch: nothing to remove)
        alllog.write_text("")
        td_calls: list[str] = tool("teardown")
        assert "worktree" in td_calls and set(td_calls) <= git_call_mod.GIT_READ | {
            "worktree"
        }, td_calls
        words: list[str] = alllog.read_text().splitlines()
        assert [w for w in words if w.startswith("worktree")] == [
            "worktree list --porcelain -z"
        ], words
        assert tool("stage-result", "S-1", "--turns", "D-1") == []
        for argv in (
            ("doctor",),
            ("stage-close", "S-1", "--sign-off", "D-2", "--unchecked", "d"),
        ):
            envlog.write_text("")
            env["GIT_DIR"] = str(Path(d) / "other.git")  # must not reach git
            calls: list[str] = tool(*argv)
            assert calls and set(calls) <= git_call_mod.GIT_READ, (argv, calls)
            seen: set[str] = set(envlog.read_text().splitlines())
            assert seen == {"0 nodir"}, seen  # no index write; no inherited GIT_DIR
        try:
            git_call_mod.run_git(repo, ["commit", "-m", "x"])
        except ValueError:
            pass
        else:
            raise AssertionError("run_git ran a write command")


def test_worktree_uses_main_ledger() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        main: Path = new_repo(root)
        (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
        wt: Path = new_repo(root / "wt")
        (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n")
        assert place_mod.find_repo(wt / "pm" / "kinds") == main
        assert place_mod.find_repo(wt, explicit=True) == wt  # --repo is taken as given
        rel: Path = new_repo(root / "rel")  # relative gitdir
        (rel / ".git").write_text("gitdir: ../../repo/.git/worktrees/wt\n")
        assert place_mod.find_repo(rel) == main
        sub: Path = new_repo(root / "sub")  # submodule: .git file, not a worktree
        (sub / ".git").write_text(f"gitdir: {main}/.git/modules/sub\n")
        decoy: Path = main / ".git" / "modules" / "sub" / "pm"  # ledger at the gitdir
        decoy.mkdir(parents=True)
        (decoy / "ledger.jsonl").write_text("")
        assert place_mod.find_repo(sub) == sub  # pins the /.git/worktrees/ check
        wsub: Path = new_repo(wt / "wsub")  # submodule inside a worktree
        (main / ".git" / "worktrees" / "wt" / "modules" / "wsub").mkdir(parents=True)
        (wsub / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt/modules/wsub\n")
        assert place_mod.find_repo(wsub) == wsub
        lone: Path = root / "lone"  # main checkout without a ledger
        (lone / ".git" / "worktrees" / "w").mkdir(parents=True)
        w: Path = new_repo(lone / "w")
        (w / ".git").write_text(f"gitdir: {lone}/.git/worktrees/w\n")
        assert place_mod.find_repo(w) == w
        r: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-I", str(RK_PY), "add", "task", "from wt", "--note", "n",
             "--desc", "d"],
            cwd=wt / "pm", capture_output=True, text=True,
        )
        assert r.returncode == 0 and r.stdout == "logged T-1: from wt (no stage)\n", r
        assert len(jl(main)) == 1 and jl(wt) == [], (jl(main), jl(wt))
        bare: Path = root / "bare"  # a worktree without pm/ takes main's config
        bare.mkdir()
        (bare / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n")
        (main / "pm/config.json").write_text('{"pm": "local"}\n')
        assert config_mod.read_config(bare)["pm"] == "local"


def test_long_title_is_cut_and_kept_in_the_note() -> None:
    """D-549: add, supersede and set --title cut a title over TITLE_MAX at the last
    word that fits, put the full text into the note and say so; one word
    longer than TITLE_MAX is cut inside it; an import is still refused."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        words: str = "fix the parser " * 12  # 180 chars, spaces every few
        code, out = lrun(repo, "add", "task", words, "--note", "DELIVERABLE: x")
        assert code == 0 and CONST.TITLE_CUT in out, out
        e: MODEL_ENTRY.Entry = reading_mod.load(repo)["T-1"]
        assert len(e.title) <= CONST.TITLE_MAX and words.startswith(e.title), e.title
        assert e.title.endswith(" fix the"), e.title  # 160 falls inside "parser"
        assert e.note == words.strip() + "\nDELIVERABLE: x", e.note
        # a new title takes nothing out of the note, and a full text stands there once
        code, out = lrun(repo, "set", "T-1", "--title", "short")
        assert code == 0 and reading_mod.load(repo)["T-1"].note == e.note, out
        code, out = lrun(repo, "set", "T-1", "--title", words)
        assert reading_mod.load(repo)["T-1"].note == e.note, out
        other: str = "rename it " * 20
        lrun(repo, "set", "T-1", "--title", other, "--note", "more")
        lines: list[str] = reading_mod.load(repo)["T-1"].note.split("\n")
        assert lines[:3] == [words.strip(), "DELIVERABLE: x", "more"], lines
        assert len(lines) == 4 and lines[3].endswith(other.strip()), lines
        lrun(repo, "set", "T-1", "--title", "short", "--note-replace", "keep me")
        assert reading_mod.load(repo)["T-1"].note == "keep me"
        for _ in range(2):
            lrun(repo, "set", "T-1", "--title", words)
        lines = reading_mod.load(repo)["T-1"].note.split("\n")
        assert len(lines) == 2 and lines[1].endswith(words.strip()), lines
        code, out = lrun(
            repo, "add", "task", "w" * (CONST.TITLE_MAX + 5), "--note", "n"
        )
        assert (
            code == 0 and reading_mod.load(repo)["T-2"].title == "w" * CONST.TITLE_MAX
        ), out
        code, out = lrun(repo, "set", "T-2", "--title", "short " * 30)
        assert code == 0 and CONST.TITLE_CUT in out, out
        e = reading_mod.load(repo)["T-2"]
        assert e.title.endswith("short") and len(e.title) <= CONST.TITLE_MAX, e.title
        assert e.note.endswith(("short " * 30).strip()), e.note
        lrun(repo, "set", "T-2", "--title", "short " * 30)  # again: kept once
        assert reading_mod.load(repo)["T-2"].note == e.note
        lrun(repo, "add", "decision", "keep it", "--owner", "user", "--desc", "d")
        code, out = lrun(repo, "supersede", "D-1", "keep " * 40, "--owner", "user")
        assert code == 0 and CONST.TITLE_CUT in out, out
        e = reading_mod.load(repo)["D-2"]
        assert len(e.title) <= CONST.TITLE_MAX and e.note.startswith("keep keep"), e
        code, out = lrun(repo, "add", "task", "plain", "--note", "n")
        assert code == 0 and CONST.TITLE_CUT not in out, out
        # crit1 R2-1 (case H): a long first line no cut wrote stays on a retitle
        plan: str = "Parser rewrite plan: " + "step " * 35
        code, out = lrun(repo, "add", "task", "Parser", "--note",
                         plan + "\nDELIVERABLE: x")
        tid: str = out.split()[1].rstrip(":")  # "logged T-n: Parser ..."
        kept: str = reading_mod.load(repo)[tid].note
        assert len(kept.splitlines()[0]) > CONST.TITLE_MAX, kept
        code, out = lrun(repo, "set", tid, "--title", "Parser v2")
        assert code == 0 and "title, note" not in out, out
        assert reading_mod.load(repo)[tid].note == kept, reading_mod.load(repo)[
            tid
        ].note


def test_status_cycle() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "Loader", "--note", "n", "--owner", "sr1")
        assert lrun(repo, "start", "T-1")[1] == "started T-1: Loader\n"
        n: int = len(jl(repo))
        code, out = lrun(repo, "start", "T-1")
        assert code == 0 and "already running" in out, out
        assert len(jl(repo)) == n
        assert lrun(repo, "close", "T-1")[0] == 1  # needs --note
        (repo / "a.md").write_text("a")
        (repo / "b.md").write_text("b")
        code, out = lrun(
            repo, "close", "T-1", "--note", "loader works",
            "--ref", "a.md", "--ref", "b.md",
        )
        e: Any = reading_mod.load(repo)["T-1"]
        assert out == "closed T-1: loader works (no stage)\n", out
        assert e.status == "done" and e.refs == ["a.md", "b.md"], e
        assert lrun(repo, "close", "T-1", "--note", "again")[0] == 1
        assert lrun(repo, "start", "T-1")[0] == 1  # use reopen
        lrun(repo, "add", "task", "B", "--note", "n")
        lrun(repo, "drop", "T-2", "--note", "not needed")
        assert reading_mod.load(repo)["T-2"].status == "dropped"
        lrun(repo, "reopen", "T-2", "--note", "needed after all")
        e = reading_mod.load(repo)["T-2"]
        assert e.status == "open" and e.note == "n\nnot needed\nneeded after all", e
        assert lrun(repo, "reopen", "T-2", "--note", "x")[0] == 1  # already open
        code, out = lrun(repo, "start", "T-2", "--owner", "sr2")
        assert code == 0 and reading_mod.load(repo)["T-2"].owner == "sr2", out
        long: str = "x" * 70 + "\nsecond line"
        out = lrun(repo, "close", "T-2", "--note", long)[1]
        assert out == f"closed T-2: {'x' * 60} (no stage)\n", out
        assert lrun(repo, "close", "T-9", "--note", "x")[0] == 1  # unknown id


def test_non_task_open_entry_into_closed_stage() -> None:  # 0.2.2 R1-R5
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")  # S-1
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        rec: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
        frozen: str = rec.read_text()
        lrun(repo, "add", "stage", "paper-y", "--open")  # S-2, the default stage now
        for typ in ("debt", "deferred", "fetch", "handoff"):
            lrun(repo, "add", typ, f"a {typ}")  # DB-1, DF-1, F-1, H-1 in S-2
        # R1: open non-task entries can be set into the done stage; the receipt names it
        for eid in ("DB-1", "DF-1", "F-1", "H-1"):
            code, out = lrun(repo, "set", eid, "--stage", "S-1")
            assert code == 0 and out == f"updated {eid}: stage (stage S-1)\n", out
            e: Any = reading_mod.load(repo)[eid]
            assert e.stage == "S-1" and e.status == "open", e
        code, out = lrun(repo, "add", "debt", "found later", "--stage", "S-1")
        assert code == 0 and out == "logged DB-2: found later (stage S-1)\n", out
        rows: Path = write_rows(
            Path(d),
            [{"type": "fetch", "title": "old", "source": "B:1", "stage": "S-1"}],
        )
        assert lrun(repo, "import", str(rows))[0] == 0  # the backfill case
        assert reading_mod.load(repo)["F-2"].stage == "S-1"
        # R2: an open or running task still cannot, same text
        lrun(repo, "add", "task", "t", "--note", "n")  # T-1 in S-2
        want: str = "error: S-1 is closed (done); an open task cannot go into it: "
        code, out = lrun(repo, "set", "T-1", "--stage", "S-1")
        assert code == 1 and out == want + "pick an open stage\n", out
        code, out = lrun(repo, "add", "task", "u", "--note", "n", "--stage", "S-1")
        assert code == 1 and out == want + "pass --stage with an open stage\n", out
        # type stage keeps the old rule: no open stage inside a done one
        code, out = lrun(repo, "add", "stage", "paper-z", "--open", "--stage", "S-1")
        assert code == 1 and "an open stage cannot go into it" in out, out
        lrun(repo, "start", "T-1")
        code, out = lrun(repo, "set", "T-1", "--stage", "S-1")
        assert code == 1 and out == (
            "error: S-1 is closed (done); a running task cannot go into it: "
            "pick an open stage\n"
        ), out
        assert reading_mod.load(repo)["T-1"].stage == "S-2"
        # R3: a done or shelved non-task reopens in the done stage; a task does not
        lrun(repo, "close", "DB-1", "--note", "fixed")
        code, out = lrun(repo, "reopen", "DB-1", "--note", "back")
        assert code == 0 and out == "reopened DB-1: back (stage S-1)\n", out
        lrun(repo, "shelve", "F-1", "--note", "later")
        code, out = lrun(repo, "reopen", "F-1", "--note", "now")
        assert code == 0 and out == "reopened F-1: now (stage S-1)\n", out
        lrun(repo, "close", "T-1", "--note", "ok")
        assert lrun(repo, "set", "T-1", "--stage", "S-1")[0] == 0  # done: allowed
        code, out = lrun(repo, "reopen", "T-1", "--note", "again")
        assert code == 1 and "re-stage it first: set T-1 --stage S-<x>" in out, out
        lrun(repo, "add", "task", "v", "--note", "n")  # T-2 in S-2
        lrun(repo, "shelve", "T-2", "--note", "later")
        assert lrun(repo, "set", "T-2", "--stage", "S-1")[0] == 0  # shelved: allowed
        assert lrun(repo, "reopen", "T-2", "--note", "again")[0] == 1
        # start: the same check, so an open non-task in the done stage can start
        assert lrun(repo, "start", "DF-1")[1] == "started DF-1: a deferred\n"
        # R4, R5: the views; the frozen record is not rewritten
        out = lrun(repo, "list", "--stage", "S-1")[1]
        for eid in ("DB-1", "DB-2", "DF-1", "F-1", "F-2", "H-1"):
            assert eid in out, out
        assert "DB-1" in lrun(repo, "list", "--stage", "S-1", "--all")[1]
        assert "DB-1" in sections(
            (repo / CONST.STATUS_REL).read_text()
        )["## Open debt"]
        assert rec.read_text() == frozen and "DB-1" not in frozen
        # a task that a decision of the closed stage makes goes into the open one
        assert lrun(repo, "set", "D-1", "--then-task", "more")[0] == 0
        assert reading_mod.load(repo)["T-3"].stage == "S-2"
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 1  # done


def test_supersede() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "decision", "metric dE76", "--owner", "user")
        n: int = len(jl(repo))
        code, out = lrun(repo, "supersede", "D-1", "metric dE00", "--owner", "user")
        s: dict[str, Any] = reading_mod.load(repo)
        assert out == (
            "logged D-2: metric dE00 (supersedes D-1; no stage)\n  then: nothing: d\n"
        ), out
        assert len(jl(repo)) == n + 2
        assert s["D-1"].status == "superseded"
        assert s["D-1"].extra["superseded_by"] == "D-2"
        assert s["D-2"].extra["supersedes"] == "D-1" and "D-1" in s["D-2"].links
        assert s["D-2"].status == "done"
        assert lrun(repo, "reopen", "D-1", "--note", "x")[0] == 1  # superseded
        assert lrun(repo, "supersede", "D-1", "again", "--owner", "user")[0] == 1
        lrun(repo, "add", "task", "t", "--note", "n")
        assert lrun(repo, "supersede", "T-1", "x", "--owner", "user")[0] == 1
        assert lrun(repo, "supersede", "D-2", "x")[0] == 1  # --owner required
        assert len(jl(repo)) == n + 3


# ---- D-636: a decision says what follows and what caused it; D-639: the proof


THEN_FORMS: str = (
    "needs --then: the entries that carry it out (T-5,DB-3), \"later:<where it goes "
    "on>\" or \"nothing:<why>\"; --then-task \"<title>\" makes a task"
)


def dec(
    repo: Path, title: str, *argv: str, because: str = "said so"
) -> tuple[int, str]:
    """add decision with nothing filled in but the owner, the desc and `because`."""
    return lrun_raw(
        repo, "add", "decision", title, "--owner", "user", "--desc", "d",
        *(("--because", because) if because else ()), *argv,
    )


def test_decision_needs_then_and_because() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert dec(repo, "first", "--then", "nothing:it is so")[0] == 0
        for cmd in (("add", "decision", "x"), ("supersede", "D-1", "x")):
            what: str = "a decision"
            full: tuple[str, ...] = (*cmd, "--owner", "user", "--desc", "d")
            out: str = raw_refused(repo, *full, "--because", "b")
            assert out == f"error: {what} {THEN_FORMS}\n", out
            out = raw_refused(repo, *full, "--then", "nothing:n")
            assert out.startswith(f"error: {what} needs --because: "), out
            assert out.count("error: ") == 1, out
            out = raw_refused(repo, *full)  # both are named at once
            assert THEN_FORMS in out and "needs --because" in out, out
            for bad in ("", "  ", "<the user's words>"):  # no text, a copied example
                out = raw_refused(repo, *full, "--then", "nothing:n", "--because", bad)
                assert "--because" in out, (bad, out)
            out = raw_refused(
                repo, *full, "--then", "nothing:n", "--because", "b", "--rejected", ""
            )
            assert "--rejected needs text" in out, out
        # imported history needs neither, and says that it was not recorded
        code, out = lrun_raw(
            repo, "add", "decision", "old", "--imported", "--source", "A:1",
            "--owner", "user", "--note", "n",
        )
        assert (code, out) == (0, "logged D-2: old (no stage)\n"), out
        assert not {"then", "because"} & set(reading_mod.load(repo)["D-2"].extra)
        rows: Path = write_rows(Path(d), [
            {"type": "decision", "title": "older", "source": "A:2", "owner": "user",
             "note": "n"},
        ])
        assert lrun_raw(repo, "import", str(rows))[0] == 0
        assert STATUS.decision_state(
            reading_mod.load(repo), reading_mod.load(repo)["D-3"]
        ) == ("not recorded then")
        # nothing carries itself out by a decision or an event; one answer, not two
        lrun(repo, "add", "task", "t", "--note", "n")
        for then in (("D-1",), ("nothing:n", "--then", "T-1"), ("later:l", "--then",
                     "nothing:n"), ("nothing:n", "--then-task", "t")):
            raw_refused(repo, "add", "decision", "x", "--owner", "user", "--desc", "d",
                        "--because", "b", "--then", *then)
        # no other type takes them
        for typ in ("task", "debt", "stage"):
            for opt in (("--then", "D-1"), ("--then-task", "t"), ("--because", "b"),
                        ("--rejected", "r")):
                out = raw_refused(
                    repo, "add", typ, "software-x", "--note", "n", "--desc", "d", *opt
                )
                assert "only on a decision" in out, (typ, opt, out)


def test_then_task_makes_the_task() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        n: int = len(jl(repo))
        code, out = dec(
            repo, "two things", "--then-task", "fix the line", "--then-task",
            "tell the team", "--who", "exp1",
        )
        assert (code, out) == (
            0, "logged D-1: two things (stage S-1)\n  then: T-1 open, T-2 open\n"
        ), out
        s: dict[str, Any] = reading_mod.load(repo)
        assert [(x["id"], x["ev"], x["who"]) for x in jl(repo)[n:]] == [
            ("D-1", "add", "exp1"), ("T-1", "add", "exp1"), ("T-2", "add", "exp1")
        ]
        assert s["D-1"].extra["then"] == "T-1, T-2", s["D-1"]
        assert s["D-1"].links == ["T-1", "T-2"], s["D-1"]
        for tid, title in (("T-1", "fix the line"), ("T-2", "tell the team")):
            t: Any = s[tid]
            assert (t.title, t.status, t.owner, t.stage, t.links, t.note) == (
                title, "open", "lead", "S-1", ["D-1"], "from D-1"
            ), t
        # with an entry that is there: that one first; a long title is cut (D-549)
        long: str = "word " * 40
        assert dec(repo, "more", "--then-task", long, "--then", "T-1")[0] == 0
        s = reading_mod.load(repo)
        assert s["D-2"].extra["then"] == "T-1, T-3", s["D-2"]
        assert len(s["T-3"].title) <= CONST.TITLE_MAX
        assert s["T-3"].note == f"{long.strip()}\nfrom D-2", s["T-3"].note
        # all or nothing: a bad title or a bad id leaves neither decision nor task
        base: tuple[str, ...] = (
            "add", "decision", "no", "--owner", "user", "--desc", "d", "--because", "b"
        )
        raw_refused(repo, *base, "--then-task", "good", "--then-task", " ")
        for copied in ("<title>", " <what is to do> "):  # as every other option
            out = raw_refused(repo, *base, "--then-task", "good", "--then-task", copied)
            assert "--then-task" in out and "placeholder" in out, out
        raw_refused(repo, *base, "--then-task", "good", "--then", "T-99")
        raw_refused(repo, *base, "--then-task", "good", "--stage", "S-9")
        code, out = lrun_raw(  # supersede: the old decision's line stays beside it
            repo, "supersede", "D-2", "less", "--owner", "user", "--desc", "d",
            "--because", "b", "--then-task", "undo it",
        )
        s = reading_mod.load(repo)
        assert code == 0 and s["D-2"].status == "superseded", out
        assert s["D-3"].extra["then"] == "T-4" and s["T-4"].links == ["D-3"], s


# ---- D-641: events: something happened or was said, and that is all


def test_event_needs_only_a_title() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        code, out = lrun_raw(repo, "add", "event", "compact first")
        assert (code, out) == (0, "logged E-1: compact first (event, stage S-1)\n"), out
        e: Entry = reading_mod.load(repo)["E-1"]
        assert (e.type, e.status, e.stage, e.desc) == ("event", "done", "S-1", ""), e
        assert "checked" not in e.extra and STATUS.proof(e) == "", e
        assert "checked" not in lrun_raw(repo, "show", "E-1")[1]
        # what it may carry: an owner, a link, the pin, a desc
        out = lrun_raw(repo, "add", "event", "we ship on friday", "--owner", "user",
                       "--link", "E-1", "--pin", "--desc", "Said in the call.")[1]
        assert out == "logged E-2: we ship on friday (event, stage S-1)\n", out
        e = reading_mod.load(repo)["E-2"]
        assert e.owner == "user" and e.links == ["E-1"] and e.extra["pin"] is True, e
        # it is over when it is logged: no open status, no decision option
        for st in ("open", "running"):
            out = raw_refused(repo, "add", "event", "x", "--status", st)
            assert "an event has happened" in out and "add task" in out, out
        out = raw_refused(repo, "add", "event", "x", "--then", "nothing:n")
        assert "'x' is an event: " in out and "only on a decision" in out, out
        for cmd in ("close", "reopen", "shelve", "staged", "start"):
            note: tuple[str, ...] = ("--note", "n") if cmd != "start" else ()
            out = raw_refused(repo, cmd, "E-1", *note, "--desc", "d")
            assert "E-1 is an event" in out and "rk drop E-1" in out, (cmd, out)
        # logged by mistake: drop, without a desc
        assert lrun_raw(repo, "drop", "E-1", "--note", "never said")[0] == 0
        assert reading_mod.load(repo)["E-1"].status == "dropped"
        assert "rk add event" in raw_refused(repo, "reopen", "E-1", "--note", "n")


def test_set_type() -> None:
    back: tuple[str, ...] = ("--then", "nothing:n", "--because", "b")
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        for t in ("start now", "short break", "use tabs"):
            lrun(repo, "add", "decision", t, "--owner", "user")
        lrun(repo, "add", "task", "a", "--note", "n")
        code, out = lrun_raw(repo, "set", "D-1", "D-2", "--type", "event")
        assert (code, out) == (0, "updated D-1: type (event, stage S-1)\n"
                               "updated D-2: type (event, stage S-1)\n"), out
        state: dict[str, Entry] = reading_mod.load(repo)
        assert state["D-1"].type == state["D-2"].type == "event", state
        listed: str = lrun_raw(repo, "list", "--type", "decision", "--all")[1]
        assert "D-3" in listed and "D-1" not in listed and "D-2" not in listed, listed
        assert "D-1" in lrun_raw(repo, "list", "--type", "event", "--all")[1]
        assert lrun(repo, "add", "decision", "next", "--owner", "lead")[1].startswith(
            "logged D-4")  # the numbers of the events stay taken
        # the same type again changes nothing
        assert lrun_raw(repo, "set", "D-1", "--type", "event")[1] == (
            "unchanged D-1 (stage S-1)\n")
        # so does any other value that is there: one line for the two calls
        for opt in (("--title", "b"), ("--owner", "jr1"), ("--desc", "Why."),
                    ("--label", "01/W1"), ("--link", "D-3"), ("--ref", "doi:10.1/x"),
                    ("--milestone", "v1"), ("--note-replace", "m"), ("--pin",)):
            assert "updated T-1" in lrun_raw(repo, "set", "T-1", *opt)[1], opt
            lines: int = len(jl(repo))
            assert "unchanged T-1" in lrun_raw(repo, "set", "T-1", *opt)[1], opt
            assert len(jl(repo)) == lines, opt
        # back: what every decision needs, given now
        out = raw_refused(repo, "set", "D-1", "--type", "decision")
        assert "needs --then" in out and "needs --because" in out, out
        for opt in (back[:2], back[2:]):
            out = raw_refused(repo, "set", "D-1", "--type", "decision", *opt)
            assert out.count("needs --") == 1, (opt, out)
        out = raw_refused(repo, "set", "D-1", "D-2", "--type", "decision")
        assert "--type decision sets one entry" in out and "needs" not in out, out
        # whose decision it is, is said each time: an event's owner is only a default
        out = raw_refused(repo, "set", "D-1", "--type", "decision", *back)
        assert "needs --owner" in out and "whose decision it is" in out, out
        assert lrun_raw(repo, "set", "D-3", "--type", "decision")[0] == 0  # is one
        code, out = lrun_raw(
            repo, "set", "D-1", "--type", "decision", "--owner", "user", *back)
        assert code == 0 and out.splitlines()[0].endswith(
            "(decision of user, stage S-1)"), out
        e: Entry = reading_mod.load(repo)["D-1"]
        assert (e.type, e.extra["because"]) == ("decision", "b"), e
        # an event has no desc: asked for, unless given now
        lrun_raw(repo, "add", "event", "never push")
        out = raw_refused(repo, "set", "E-1", "--type", "decision", *back)
        assert "needs --desc" in out, out
        code, out = lrun_raw(repo, "set", "E-1", "--type", "decision", "--owner",
                             "user", "--desc", "Nobody pushes but me.", *back)
        assert code == 0 and reading_mod.load(repo)["E-1"].type == "decision", out
        assert "--then" in raw_refused(repo, "set", "D-2", "--then", "T-1")
        # only between these two
        for i, what in (("T-1", "a task"), ("S-1", "a stage")):
            for to in ("event", "decision"):
                out = raw_refused(repo, "set", i, "--type", to)
                assert f"{i} is {what}" in out, (i, to, out)
        # one refused entry refuses the whole call
        raw_refused(repo, "set", "D-3", "T-1", "--type", "event")
        assert reading_mod.load(repo)["D-3"].type == "decision"
        lrun(repo, "add", "task", "on it", "--note", "n", "--rests-on", "D-3")
        out = raw_refused(repo, "set", "D-3", "--type", "event")
        assert "T-2" in out, out
        lrun(repo, "add", "decision", "do it", "--owner", "user", "--then", "T-1")
        lrun(repo, "add", "decision", "so too", "--owner", "user", "--rests-on", "D-4")
        lrun(repo, "supersede", "D-4", "new", "--owner", "user")
        # open work, a question to the user, both ends of a replacement
        for i in ("D-5", "D-6", "D-4", "D-7"):
            raw_refused(repo, "set", i, "--type", "event")


def test_stage_close_lists_candidates() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        for t in ("Always run the tests first", "compact now", "let us use tabs",
                  "the commonly used one", "never mind"):
            lrun_raw(repo, "add", "event", t)
        lrun(repo, "add", "task", "tabs", "--note", "n", "--link", "E-3")
        lrun_raw(repo, "drop", "E-5", "--note", "n")
        lrun_raw(repo, "add", "event", "only outside of the stage")
        writing_mod.append(
            repo,
            lambda s: [session_mod.make_event("lead", "set", "E-6", {"stage": ""})],
        )
        found: list[Entry] = STAGE_CLOSE.event_candidates(reading_mod.load(repo), "S-1")
        assert [e.id for e in found] == ["E-1", "E-3"], found
        lrun(repo, "close", "T-1", "--note", "n")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        lines: list[str] = out.splitlines()
        assert code == 0 and "2 events may be decisions" in lines[-3], out
        assert "rk set ID --type decision" in lines[-3], out
        assert lines[-2:] == ["- E-1 Always run the tests first",
                              "- E-3 let us use tabs (named by T-1)"], out
        # none: no line
        lrun(repo, "add", "stage", "software-y", "--open")
        lrun_raw(repo, "add", "event", "compact")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-2")
        out = lrun(repo, "stage-close", "S-2", "--sign-off", "D-2")[1]
        assert "may be" not in out, out


# ---- T-508, D-637, D-644: why a stage was opened, and its checked result

WHY: tuple[str, ...] = ("--why", "Loading is slow.", "--why-by", "user",
                        "--from", "D-1")


def why_stage(repo: Path) -> None:
    """D-1, and the open stage S-1 that comes from it."""
    assert dec(repo, "start it", "--then", "nothing:n")[0] == 0
    code, out = lrun_raw(
        repo, "add", "stage", "software-x", "--open", "--desc", "d", *WHY)
    assert code == 0, out


def text_file(repo: Path, *lines: str) -> str:
    """A file beside the repo with these lines; its path."""
    path: Path = repo.parent / "text.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def result(repo: Path, *argv: str) -> tuple[int, str]:
    return lrun_raw(repo, "stage-result", "S-1", *argv)


def test_stage_open_needs_why() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in ("start it", "a mistake"):
            dec(repo, t, "--then", "nothing:n")
        lrun(repo, "drop", "D-2", "--note", "n")
        lrun(repo, "add", "task", "a", "--note", "n")
        lrun_raw(repo, "add", "event", "said so")
        lrun(repo, "add", "stage", "software-x")
        folders: dict[str, bytes | None] = snapshot(repo / "pm/stages")
        add: tuple[str, ...] = ("add", "stage", "software-y", "--open", "--desc", "d")
        for cmd in (("stage-open", "S-1"), add):
            for k in range(0, len(WHY), 2):  # one of the three is missing
                out: str = raw_refused(repo, *cmd, *WHY[:k], *WHY[k + 2:])
                for opt in ("--why TEXT", "--why-by user|agent", "--from D-n"):
                    assert opt in out, (cmd, k, out)
            assert out == raw_refused(repo, *cmd), out  # all three
            for ref, want in (
                ("D-9", "--from D-9: no such entry"), ("T-1", "T-1 is a task"),
                ("E-1", "E-1 is an event"), ("D-1,D-2", "D-2 is dropped"),
                ("S-1", "S-1 is a stage"), (",", "--from D-n"),
            ):
                out = raw_refused(repo, *cmd, *WHY[:4], "--from", ref)
                assert want in out, (cmd, ref, out)
            for text, want in ((" ", "--why needs text"), ("<why>", "placeholder")):
                out = raw_refused(repo, *cmd, "--why", text, *WHY[2:])
                assert want in out, (cmd, text, out)
        assert snapshot(repo / "pm/stages") == folders
        # a decision that was replaced later counts, a label or list too
        lrun(repo, "supersede", "D-1", "start it now", "--owner", "user")
        code, out = lrun_raw(repo, "stage-open", "S-1", "--why", " Loading\nis slow. ",
                             "--why-by", "agent", "--from", "D-1", "--from", "D-3,D-1")
        e: Entry = reading_mod.load(repo)["S-1"]
        assert code == 0 and e.status == "open", out
        assert (e.extra["why"], e.extra["why_by"], e.extra["why_from"]) == (
            "Loading is slow.", "agent", "D-1, D-3"), e
        assert e.links == ["D-1", "D-3"], e
        code, out = lrun_raw(repo, *add, *WHY)
        e = reading_mod.load(repo)["S-2"]
        assert code == 0 and e.extra["why_by"] == "user" and e.links == ["D-1"], out
        shown: str = lrun_raw(repo, "show", "S-2")[1]
        for line in ("why: Loading is slow.", "why_by: user", "why_from: D-1"):
            assert f"\n{line}\n" in shown, shown
        # only when a stage opens; an imported stage is taken as it was
        for argv in (("stage", "software-z"), ("task", "x", "--note", "n")):
            out = raw_refused(repo, "add", *argv, "--desc", "d", *WHY)
            assert "when it opens" in out, out
        assert lrun(repo, "add", "stage", "old", "--imported", "--source", "a:1",
                    "--status", "open")[0] == 0


def test_why_is_frozen() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)

        def why() -> tuple[object, ...]:
            x: dict[str, Any] = reading_mod.load(repo)["S-1"].extra
            return x["why"], x["why_by"], x["why_from"]

        want: tuple[object, ...] = ("Loading is slow.", "user", "D-1")
        assert why() == want
        raw_refused(repo, "stage-open", "S-1", *WHY)
        for opt in (("--why", "new"), ("--from", "D-1")):
            out: str = raw_refused(repo, "stage-result", "S-1", *opt)
            assert "--afterwards" in out, out
            out = raw_refused(repo, "stage-result", "S-1", "--afterwards", *opt)
            assert "has this already" in out and "--correction" in out, out
        lrun(repo, "stage-rename", "S-1", "software-z")
        # a correction stands beside it, one line each, never replaced
        assert lrun_raw(repo, "set", "S-1", "--correction", "it was\n memory") == (
            0, "updated S-1: corrections\n")
        lrun_raw(repo, "set", "S-1", "--correction", "and the disk")
        e: Entry = reading_mod.load(repo)["S-1"]
        assert e.extra["corrections"] == "it was memory\nand the disk", e
        lrun(repo, "add", "task", "a", "--note", "n")
        for argv, text in (
            (("T-1", "--correction", "x"), "T-1 is a task"),
            (("S-1", "T-1", "--correction", "x"), "--correction sets one entry"),
            (("S-1", "--correction", " "), "--correction needs text"),
            (("S-1", "--correction", "<text>"), "placeholder"),
        ):
            out = raw_refused(repo, "set", *argv)
            assert text in out, (argv, out)
        # closed, reopened, closed: still the same, also with --afterwards
        lrun(repo, "drop", "T-1", "--note", "n")
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")
        for opt in (("--why", "new"), ("--from", "D-2")):
            out = raw_refused(repo, "stage-result", "S-1", "--afterwards", *opt)
            assert "--correction" in out, out
        draft: str = text_file(repo, "It is fast (D-1)")
        assert result(repo, "--afterwards", "--file", draft)[0] == 0
        lrun(repo, "reopen", "S-1", "--note", "n")
        assert why() == want


def test_verdicts_by_another() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        good: str = text_file(repo, "supported")
        out: str = raw_refused(
            repo, "stage-result", "S-1", "--who", "crit1", "--verdicts", good)
        assert "no result" in out, out
        result(repo, "--who", "exp1", "--file", text_file(repo, "a (D-1)", "b (D-1)"))

        def refused_with(who: str, *lines: str) -> str:
            return raw_refused(repo, "stage-result", "S-1", "--who", who,
                               "--verdicts", text_file(repo, *lines))

        for name in ("exp1", "Exp1"):
            assert name in refused_with(name, "supported", "supported")
        assert "1 line" in refused_with("crit1", "supported")
        assert "3 lines" in refused_with("crit1", *("supported",) * 3)
        for bad in ("ok", "Supported", "wrong", "wrong: ", "too strong", "supported x"):
            assert "line 2" in refused_with("crit1", "supported", bad), bad
        code, out = result(repo, "--who", "crit1", "--verdicts", text_file(
            repo, "supported", "", "too strong: only once"))
        assert code == 0 and "1 of 2 sentences supported" in out, out
        assert "2. b: too strong: only once" in out, out
        e: Entry = reading_mod.load(repo)["S-1"]
        assert e.extra["check_by"] == "crit1", e
        assert core_stage.sentences(e) == [
            ("a", ["D-1"], "supported"), ("b", ["D-1"], "too strong: only once")], e
        # a new draft starts again, its author included
        result(repo, "--who", "crit1", "--file", text_file(repo, "c (D-1)"))
        e = reading_mod.load(repo)["S-1"]
        assert (e.extra["result_check"], e.extra["check_by"]) == ("", ""), e
        assert "crit1" in refused_with("crit1", "supported")


def test_close_needs_checked_result() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        close: tuple[str, ...] = ("stage-close", "S-1", "--sign-off", "D-2")

        def verdict(*lines: str) -> None:
            assert result(repo, "--who", "crit1", "--verdicts",
                          text_file(repo, *lines))[0] == 0

        out: str = raw_refused(repo, *close)
        assert "has no result" in out and "--unchecked" in out, out
        result(repo, "--file", text_file(repo, "a (D-1)", "b (D-1)"))
        assert "not checked" in raw_refused(repo, *close)
        for bad in ("too strong: only once", "wrong: D-1 says no"):
            verdict("supported", bad)
            assert f"2. {bad}" in raw_refused(repo, *close), bad
        for text, want in ((" ", "--unchecked needs text"), ("<why>", "placeholder")):
            assert want in raw_refused(repo, *close, "--unchecked", text), text
        verdict("supported", "supported")
        out = raw_refused(repo, *close, "--unchecked", "no time")
        assert "--unchecked" in out and "is checked" in out, out
        # a missing sign-off is named with it
        assert "needs --sign-off" in raw_refused(repo, "stage-close", "S-1")
        code, out = lrun_raw(repo, *close)
        assert code == 0 and out.startswith(CLOSED_D1.replace("D-1", "D-2")), out
        assert "unchecked" not in reading_mod.load(repo)["S-1"].extra
        # reopened: what was checked no longer covers the stage
        lrun(repo, "reopen", "S-1", "--note", "n")
        dec(repo, "ok again", "--then", "nothing:n", "--link", "S-1")
        close = ("stage-close", "S-1", "--sign-off", "D-3")
        assert "not checked" in raw_refused(repo, *close)
        assert lrun_raw(repo, *close, "--unchecked", "no\ntime")[0] == 0
        e: Entry = reading_mod.load(repo)["S-1"]
        assert (e.status, e.extra["unchecked"]) == ("done", "no time"), e
        shown: str = lrun_raw(repo, "show", "S-1")[1]
        assert "\nunchecked: no time\n" in shown, shown
        assert "\nresult_check: not checked\n" in shown, shown
        lrun(repo, "reopen", "S-1", "--note", "n")
        assert "\nunchecked: " not in lrun_raw(repo, "show", "S-1")[1]


def test_sentence_without_a_record_is_never_supported() -> None:  # spec 4.4, point 2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        out: str = result(repo, "--file", text_file(
            repo, "Loading is fast (D-1).", "Users like it.", "It sells (D-1, T-99)."))[1]
        assert out.count("no verdict makes it supported") == 2, out

        def verdict(*lines: str) -> tuple[str, ...]:
            return ("stage-result", "S-1", "--who", "crit1", "--verdicts",
                    text_file(repo, *lines))

        out = raw_refused(repo, *verdict(*("supported",) * 3))
        assert "2. Users like it." in out and "3. It sells." in out, out
        assert "1. Loading" not in out, out
        out = raw_refused(repo, *verdict("supported", "wrong: who?", "supported"))
        assert "3. It sells." in out and "2. Users" not in out, out
        close: tuple[str, ...] = ("stage-close", "S-1", "--sign-off", "D-2")
        assert "not checked" in raw_refused(repo, *close)  # nothing was stored
        assert lrun_raw(repo, *verdict("supported", "wrong: who?", "wrong: no"))[0] == 0
        assert "2. wrong: who?" in raw_refused(repo, *close)
        assert lrun_raw(repo, *close, "--unchecked", "no time")[0] == 0


def test_result_afterwards() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")  # as an older kit
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        writing_mod.append(
            repo,
            lambda s: [  # an older kit closed it without a word on this
                session_mod.make_event("lead", "set", "S-1", {"unchecked": ""})
            ],
        )
        shown: str = lrun_raw(repo, "show", "S-1")[1]
        assert "\nwhy: not recorded then\n" in shown, shown
        assert "\nresult: not recorded then\n" in shown, shown
        assert lrun_raw(repo, "show", "S-1", "--field", "why") == (
            0, "not recorded then\n")
        before: dict[str, bytes | None] = snapshot(repo / "pm/stages")
        draft: str = text_file(repo, "a (D-1)")
        out: str = raw_refused(repo, "stage-result", "S-1", "--file", draft)
        assert "S-1 is closed" in out and "--afterwards" in out, out
        # a draft, a better one after `wrong`, then nothing more
        dec(repo, "start it", "--then", "nothing:n")
        after: tuple[str, ...] = ("--afterwards", "--file")
        code, out = result(repo, *after, draft, "--why", "It was slow.", "--from",
                           "D-2", "--turns", "D-1")
        assert code == 0 and "stage-result S-1 --afterwards --verdicts" in out, out
        x: dict[str, Any] = reading_mod.load(repo)["S-1"].extra
        assert (x["why"], x["why_by"], x["why_from"], x["turns"]) == (
            "It was slow.", "afterwards", "D-2", "D-1"), x
        check: tuple[str, ...] = ("--who", "crit1", "--afterwards", "--verdicts")
        code, out = result(repo, *check, text_file(repo, "wrong: no"))
        assert code == 0 and "stage-result S-1 --afterwards --file DRAFT" in out, out
        better: str = text_file(repo, "b (D-1)")
        out = raw_refused(  # the why is there: it stays, and the call stores nothing
            repo, "stage-result", "S-1", *after, better, "--why", "Too slow.")
        assert "--why: S-1 has" in out and "--correction" in out, out
        assert result(repo, *after, better)[0] == 0
        assert result(repo, *check, text_file(repo, "supported"))[0] == 0
        e: Entry = reading_mod.load(repo)["S-1"]
        assert core_stage.sentences(e) == [("b", ["D-1"], "supported")], e
        assert e.extra["why"] == "It was slow." and e.status == "done", e
        out = raw_refused(repo, "stage-result", "S-1", *after, draft)
        assert "--correction" in out, out
        assert snapshot(repo / "pm/stages") == before
        assert "already closed" not in refused(repo, "stage-close", "S-1")  # record: ok
        code, out = lrun_raw(repo, "doctor")
        assert code == 0, out
        # an imported stage without a folder takes them as well
        lrun(repo, "add", "stage", "old", "--imported", "--source", "a:1", "--status",
             "done")
        assert lrun_raw(repo, "stage-result", "S-2", *after, draft)[0] == 0
        x = reading_mod.load(repo)["S-2"].extra
        assert "why_by" not in x and "why" not in x, x  # nobody wrote one
        assert "\nwhy: not recorded then\n" in lrun_raw(repo, "show", "S-2")[1]
        assert not (repo / "pm/stages/old").exists()
        # S-3 closes with a draft; a later change does not free it
        lrun(repo, "add", "stage", "software-y", "--open")
        assert lrun_raw(repo, "stage-result", "S-3", "--file", draft)[0] == 0
        dec(repo, "ok3", "--then", "nothing:n", "--link", "S-3")
        assert lrun(repo, "stage-close", "S-3", "--sign-off", "D-3")[0] == 0
        lrun(repo, "set", "S-3", "--note", "later")
        out = raw_refused(repo, "stage-result", "S-3", *after, better)
        assert "before the close" in out, out


def checked_stage(repo: Path, *lines: str) -> None:
    """S-1 of `why_stage` with this result, every sentence `supported`."""
    result(repo, "--file", text_file(repo, *lines))
    code, out = result(repo, "--who", "crit1", "--verdicts",
                       text_file(repo, *("supported",) * len(lines)))
    assert code == 0, out


def test_close_sees_what_changed_since_the_check() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        for t in ("use A", "use B", "use C", "use D"):  # D-2 to D-5
            dec(repo, t, "--then", "nothing:n")
        for t in ("built", "not asked"):
            lrun(repo, "add", "task", t, "--note", "n")
        lrun(repo, "close", "T-1", "--note", "n")
        lrun(repo, "supersede", "D-5", "use E", "--owner", "user")  # D-6, before it
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        close: tuple[str, ...] = ("stage-close", "S-1", "--sign-off", "D-7")
        lines: tuple[str, ...] = (
            "A (D-2).", "B (D-1, D-3).", "C (D-4).", "Built (T-1).", "D is out (D-5).",
        )
        checked_stage(repo, *lines)
        # steps forward and other records change no sentence
        lrun(repo, "drop", "T-2", "--note", "n")
        lrun(repo, "set", "D-2", "T-1", "--note", "more")
        lrun(repo, "supersede", "D-2", "use A2", "--owner", "user")  # D-8
        lrun(repo, "drop", "D-3", "--note", "n")
        lrun_raw(repo, "set", "D-4", "--type", "event")
        lrun(repo, "reopen", "T-1", "--note", "n")
        lrun(repo, "close", "T-1", "--note", "n")  # finished again, in another way
        out: str = raw_refused(repo, *close)
        for want in (
            "changed since the check", "1. A. (D-2 superseded by D-8)",
            "2. B. (D-3 dropped)", "3. C. (D-4 an event now)",
            "4. Built. (T-1 reopened)",
            "rk stage-result S-1 --verdicts FILE --who NAME", "--unchecked WHY",
        ):
            assert want in out, (want, out)
        assert "5. D" not in out and "D-1" not in out and "T-2" not in out, out
        # a new check of the same draft is the way on
        good: str = text_file(repo, *("supported",) * len(lines))
        assert result(repo, "--who", "crit2", "--verdicts", good)[0] == 0
        # a pull brings a change that is older than the check: it stands below it
        one: Path = new_repo(Path(d) / "one")
        why_stage(one)
        checked_stage(one, "A (D-1).")
        put(one, json.dumps({"ts": "2026-01-05T09:00:00+00:00", "who": "lead",
                             "ev": "set", "id": "D-1", "f": {"status": "dropped"}}))
        dec(one, "ok", "--then", "nothing:n", "--link", "S-1")
        assert lrun_raw(one, "stage-close", "S-1", "--sign-off", "D-2")[0] == 0


def test_close_checked() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in ("a", "b", "c", "e"):
            lrun(repo, "add", "task", t, "--note", "n")

        def proof(eid: str) -> str:
            return str(STATUS.proof(reading_mod.load(repo)[eid]))

        def shown(eid: str) -> list[str]:
            return lrun(repo, "show", eid)[1].partition("\nhistory:")[0].splitlines()

        assert proof("T-1") == "" and not any("checked" in x for x in shown("T-1"))
        code, out = lrun_raw(
            repo, "close", "T-1", "--note", "ok", "--desc", "d", "--checked",
            " test_x passes ",
        )
        assert (code, out) == (0, "closed T-1: ok (no stage)\n"), out
        assert proof("T-1") == "test_x passes"
        assert "checked: test_x passes" in shown("T-1")
        code, out = lrun_raw(repo, "close", "T-2", "--note", "ok", "--desc", "d")
        assert (code, out) == (
            0, "closed T-2: ok (no stage) (done, not checked)\n"
        ), out
        assert proof("T-2") == "done, not checked"
        assert shown("T-2").count("checked: done, not checked") == 1
        # closed again without a proof: the old one no longer counts
        lrun(repo, "reopen", "T-1", "--note", "again")
        assert proof("T-1") == "" and not any("checked" in x for x in shown("T-1"))
        assert lrun_raw(repo, "close", "T-1", "--note", "ok")[1].endswith(
            "(done, not checked)\n"
        )
        assert proof("T-1") == "done, not checked"
        # land and add --status done finish a task as well
        lrun(repo, "staged", "T-3", "--note", "n")
        assert lrun_raw(repo, "land", "T-3", "--note", "n") == (
            0, "landed T-3: n (no stage) (done, not checked)\n"
        )
        assert proof("T-3") == "done, not checked"
        lrun(repo, "add", "task", "at once", "--note", "n", "--status", "done")
        assert proof("T-5") == "done, not checked"
        # one proof for several entries, a copied example is refused
        lrun(repo, "add", "debt", "f")
        assert "placeholder" in raw_refused(
            repo, "close", "T-4", "--note", "n", "--desc", "d", "--checked", "<how>"
        )
        lrun(repo, "set", "T-4", "--desc", "d")
        code, out = lrun_raw(
            repo, "close", "T-4", "DB-1", "--note", "n", "--checked", "the user saw it"
        )
        assert code == 0 and "not checked" not in out, out
        assert proof("T-4") == proof("DB-1") == "the user saw it"
        # closed by an older kit, or imported: rk cannot know
        put(repo, ev_line("T-9", "old style", status="done"))
        lrun(repo, "add", "task", "i", "--imported", "--source", "A:1", "--status",
             "done")
        for eid in ("T-9", "T-10"):
            assert proof(eid) == "not recorded then", eid
            assert "checked: not recorded then" in shown(eid), eid
        # show of a decision: what follows, why, and the state worked out
        dec(repo, "x", "--then", "T-1", "--rejected", "leave it")
        lines: list[str] = shown("D-1")
        for want in ("then: T-1", "because: said so", "rejected: leave it",
                     "state: carried out"):
            assert lines.count(want) == 1, (want, lines)
        assert not any("checked" in x for x in lines), lines
        put(repo, ev_line("D-2", "old style", "decision", "done"))
        lines = shown("D-2")
        for key in ("then", "because", "state"):
            assert lines.count(f"{key}: not recorded then") == 1, (key, lines)
        assert not any(x.startswith("rejected") for x in lines), lines
        assert lrun_raw(repo, "show", "D-1", "--field", "then")[1] == "T-1\n"
        for key in ("then", "because", "rejected"):  # known, not set here
            want: str = "" if key == "rejected" else "not recorded then\n"
            assert lrun_raw(repo, "show", "D-2", "--field", key) == (0, want), key


def test_append_only() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        steps: list[tuple[str, ...]] = [
            ("add", "task", "a", "--note", "n"),
            ("start", "T-1"),
            ("set", "T-1", "--note", "n"),
            ("close", "T-1", "--note", "done"),
            ("reopen", "T-1", "--note", "again"),
            ("drop", "T-1", "--note", "no"),
            ("add", "decision", "x", "--owner", "user"),
            ("supersede", "D-1", "y", "--owner", "user"),
        ]
        for cmd in steps:
            old: dict[str, bytes] = ledger_files(repo)
            code, out = lrun(repo, *cmd)
            assert code == 0, (cmd, out)
            now: dict[str, bytes] = ledger_files(repo)
            assert all(now[k].startswith(v) for k, v in old.items()), cmd
    with tempfile.TemporaryDirectory() as d:  # the last line without \n
        repo = new_repo(Path(d))
        assert lrun(repo, "add", "task", "a", "--note", "n")[0] == 0
        week: Path = next(
            x for x in (repo / "pm" / "ledger").rglob("*-ledger.jsonl")
            if b'"T-1"' in x.read_bytes()
        )
        week.write_bytes(week.read_bytes().rstrip(b"\n"))
        assert lrun(repo, "add", "task", "b", "--note", "n")[0] == 0
        assert [x["id"] for x in jl(repo)] == ["T-1", "T-2"]


def seed_views(repo: Path) -> None:
    """Stage S-1, tasks T-1..T-4, D-1 superseded by D-2, F-1, DB-1, H-1, DF-1."""
    lrun(repo, "add", "stage", "software-x", "--open")
    lrun(repo, "add", "task", "Loader", "--note", "n", "--owner", "sr1")
    lrun(repo, "start", "T-1")
    lrun(repo, "add", "task", "Parser", "--note", "n")
    lrun(repo, "add", "task", "Ask the user", "--note", "n", "--owner", "user")
    lrun(repo, "add", "task", "Old", "--note", "n")
    lrun(repo, "close", "T-4", "--note", "done long ago")
    lrun(repo, "add", "decision", "metric dE76", "--owner", "user")
    lrun(repo, "supersede", "D-1", "metric dE00", "--owner", "user")
    lrun(repo, "add", "fetch", "smith2020: A paper")
    lrun(repo, "add", "debt", "hardcoded path")
    lrun(repo, "add", "handoff", "continue in a new session")
    lrun(repo, "add", "deferred", "plot later")


def sections(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    head: str | None = None
    for ln in text.splitlines():
        if ln.startswith("## "):
            head = ln
            out[head] = ""
        elif head is not None:
            out[head] += ln + "\n"
    return out


def test_status_md_sections() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        seed_views(repo)
        st: str = (repo / CONST.STATUS_REL).read_text()  # no render call: automatic
        assert st.startswith("# Status (generated)\n"), st
        assert "Generated from pm/ledger.jsonl by rk.py at" in st.splitlines()[2]
        sec: dict[str, str] = sections(st)
        assert "T-1" in sec["## Running"] and "sr1" in sec["## Running"]
        assert "T-3" in sec["## Needs you"]
        assert "T-3" not in sec["## Open tasks"] and "T-2" in sec["## Open tasks"]
        assert "T-4" not in st and "D-1" not in st
        assert "D-2" in sec["## Recent decisions"]
        assert "F-1" in sec["## Open fetches"] and "DB-1" in sec["## Open debt"]
        assert "H-1" in sec["## Open handoffs"] and "DF-1" in sec["## Deferred"]
        assert "tasks: 1 running, 2 open" in sec["## Stages"], sec["## Stages"]
        lrun(repo, "close", "T-1", "--note", "ok")
        assert "## Running" not in (repo / CONST.STATUS_REL).read_text()


def test_status_md_staged_title_first() -> None:
    """DB-392: a staged line over LINE_MAX keeps the title readable and cuts the
    note first; a title that fills the line alone leaves the note out."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "the title stays readable", "--note", "n")
        lrun(repo, "staged", "T-1", "--note", "n" * 100)
        lrun(repo, "add", "task", "t" * 100, "--note", "n")
        lrun(repo, "staged", "T-2", "--note", "where it waits")
        lrun(repo, "render")  # STATUS.md anew; the automatic write is not trusted here
        lines: dict[str, str] = {
            ln.split()[1]: ln
            for ln in (repo / CONST.STATUS_REL).read_text().splitlines()
            if ln.startswith("- T-")
        }
        short: str = lines["T-1"]
        assert "the title stays readable" in short, short  # the title whole
        assert len(short) <= CONST.LINE_MAX and short.endswith("..."), short
        note: str = short.split(" -- ", 1)[1]
        assert 0 < len(note) < 60, short  # the note cut below cut_note's cap
        long: str = lines["T-2"]
        assert len(long) <= CONST.LINE_MAX and long.endswith("..."), long
        assert "where it waits" not in long, long  # no room: the note is out
        assert long.count("t") > 50, long  # the title still fills the line


LIST_MAX_BYTES: int = 2600  # what rk list may print at most (spec 9)


def test_list_size_bound() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        title: str = "t" * 120
        rows: list[str] = []
        for i in range(1, 51):
            status: str = "running" if i <= 10 else "open"
            rows.append(ev_line(f"T-{i}", title, "task", status))
        for i in range(51, 151):
            rows.append(ev_line(f"T-{i}", title, "task", "done"))
        for i in range(1, 11):
            rows.append(ev_line(f"DB-{i}", title, "debt"))
        for i in range(1, 41):
            rows.append(ev_line(f"D-{i}", title, "decision", "done"))
        put(repo, "".join(rows))
        out: str = lrun(repo, "list")[1]
        assert len(out.encode()) <= LIST_MAX_BYTES, len(out.encode())
        assert all(len(ln) <= CONST.LINE_MAX for ln in out.splitlines())
        assert out.splitlines()[-1].startswith("+30 more"), out.splitlines()[-1]
        full: list[str] = lrun(repo, "list", "--limit", "0")[1].splitlines()
        assert len(full) == 61, len(full)
    with tempfile.TemporaryDirectory() as d:  # many long type and owner names
        repo = new_repo(Path(d))
        types: list[str] = [f"{c * 30}-{i}" for i, c in enumerate("abcdefgh")]
        rows = [
            ev_line(f"X-{i}", "t" * 160, typ, "running" if i % 3 else "open",
                    "o" * 60)
            for i, typ in enumerate(types * 25, 1)
        ]  # fmt: skip
        put(repo, "".join(rows))
        out = lrun(repo, "list")[1]
        assert len(out.encode()) <= LIST_MAX_BYTES, len(out.encode())
        assert all(len(ln) <= CONST.LINE_MAX for ln in out.splitlines()), out
        head: str = out.splitlines()[0]
        assert head.startswith("open 200 (running 134): "), head
        shown: list[str] = head.split(": ", 1)[1].removesuffix(", ...").split(", ")
        assert shown and all(x == f"{t} 25" for x, t in zip(shown, types)), head
        assert head.endswith(", ...") and len(shown) < len(types), head


def bcheck(repo: Path, text: str, *opts: str) -> tuple[int, str]:
    """brief-check with `text` on stdin, as the hook runs it (`opts` appended)."""
    old: Any = sys.stdin
    sys.stdin = io.StringIO(text)
    buf: io.StringIO = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code: int = L.main(
                ["brief-check", "--repo", str(repo), "--who", "hook", *opts]
            )
    finally:
        sys.stdin = old
    return code, buf.getvalue()


def test_stage_close_refusals() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        lrun(repo, "add", "task", "a", "--note", "n", "--owner", "sr1")
        lrun(repo, "start", "T-1")
        lrun(repo, "add", "task", "b", "--note", "n")
        lrun(repo, "add", "decision", "sign-off", "--owner", "user", "--link", "S-1")
        n: int = len(jl(repo))
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "T-1 running" in out and "T-2 open" in out, out
        assert len(jl(repo)) == n
        lrun(repo, "close", "T-1", "--note", "ok")
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "set", "T-2", "--stage", "S-2")
        lrun(repo, "add", "decision", "lead ok", "--owner", "lead", "--link", "S-1")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")
        assert code == 1 and "owner user" in out, out
        lrun(repo, "add", "decision", "unlinked", "--owner", "user")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-3")
        assert code == 1 and "--link S-1" in out, out
        assert "ask the user" in out and "only after" in out, out
        code, out = lrun(repo, "stage-close", "S-1")
        assert code == 1 and "--sign-off" in out, out
        lrun(repo, "add", "decision", "old ok", "--owner", "user", "--link", "S-1")
        lrun(repo, "supersede", "D-4", "new ok", "--owner", "user")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-4")
        assert code == 1 and "superseded" in out, out
        # a task, the decision the stage was opened from, one that the stage carries out
        lrun(repo, "set", "T-1", "--owner", "user", "--link", "S-1")
        lrun(repo, "set", "D-5", "--link", "S-1")
        put(repo, json.dumps(
            session_mod.make_event("lead", "set", "S-1", {"why_from": "D-5"})) + "\n")
        lrun(repo, "add", "decision", "start it", "--owner", "user", "--then", "S-1")
        for no in ("T-1", "D-5", "D-6"):
            assert lrun(repo, "stage-close", "S-1", "--sign-off", no)[0] == 1, no
        assert lrun(repo, "set", "D-6", "--then", "nothing:n")[0] == 0
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-6")[0] == 1
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and CLOSED_D1 in out, out
        # D-2 was made while S-1 and S-2 were open: one hint names both (opened
        # last first), at S-1's close as in 0.2.3, and the same line in doctor
        assert "SOFT entry without stage" in out and "D-2 (S-2, S-1) lead ok" in out
        assert "D-2 (S-2, S-1) lead ok" in doctor(repo, "--stage", "S-2")[1]
        s: Any = reading_mod.load(repo)["S-1"]
        assert s.status == "done" and "D-1" in s.links, s
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 1
        assert lrun(repo, "stage-close", "T-1", "--sign-off", "D-1")[0] == 1


def test_brief_check() -> None:
    """Only a brief that names an open task passes; a bad line is left out."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "old", "--note", "n")
        lrun(repo, "close", "T-1", "--note", "done")
        lrun(repo, "add", "task", "work", "--note", "n", "--label", "03b/W4")
        lrun(repo, "add", "decision", "x", "--owner", "user")
        n: int = len(jl(repo))
        assert bcheck(repo, "hi lead, DONE, report at x") == (0, "")
        assert bcheck(repo, "quoting: the DELIVERABLE: line was clear")[0] == 0
        assert len(jl(repo)) == n
        code, out = bcheck(repo, "You are sr1\nDELIVERABLE: x at y\n")
        assert code == 2 and out.startswith("refused:"), out
        assert "rk set <label>" in out and "rk.py" not in out, out  # R3
        code, out = bcheck(repo, "  DELIVERABLE: x\nTASK: T-9\n")
        assert code == 2 and "T-9 unknown" in out, out
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-1\n")
        assert code == 2 and "T-1 is done" in out, out
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: D-1\n")
        assert code == 2 and "D-1 is not a task" in out, out
        assert bcheck(repo, "DELIVERABLE: x\nTASK: T-2, T-9\n")[0] == 2
        assert len(jl(repo)) == n
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-2\n")
        assert code == 0 and out == "started T-2: work\n", out
        e: Any = reading_mod.load(repo)["T-2"]
        assert e.status == "running" and jl(repo)[-1]["who"] == "hook", e
        m: int = len(jl(repo))
        assert bcheck(repo, "DELIVERABLE: x\nTASK: T-2\n")[0] == 0
        assert bcheck(repo, "DELIVERABLE: x\nTASK: 03b/W4\n")[0] == 0
        assert len(jl(repo)) == m
        lrun(repo, "add", "task", "next", "--note", "n")  # T-3 is only spoken of
        for line in ("T-2 before T-3", "T-2: T-3 waits"):
            assert bcheck(repo, f"DELIVERABLE: x\nTASK: {line}\n")[0] == 0
            assert words(repo, "T-2", "T-3") == "running open", line
        bare: Path = Path(d) / "bare"
        bare.mkdir()
        assert bcheck(bare, "DELIVERABLE: x\n") == (0, "")
        put(repo, "{bad\n")
        assert bcheck(repo, "DELIVERABLE: x\nTASK: T-2\n")[0] == 0


def row_numbers(lines: list[str]) -> list[str]:
    """The line numbers of error lines `<path>rows.jsonl:<number>: ...`."""
    return [ln.split("rows.jsonl:")[1].split(":")[0] for ln in lines]


def write_rows(
    root: Path, rows: list[dict[str, object] | str], strict: bool = False
) -> Path:
    """A JSONL file of import rows. DB-93: an import row needs an owner and, done
    or dropped, a note; unless `strict`, a dict row without them gets `lead` and
    `n`, so tests of other rules need not repeat them."""

    def fill(r: dict[str, object] | str) -> dict[str, object] | str:
        if strict or isinstance(r, str):
            return r
        status: object = r.get("status", "done" if r.get("type") == "decision" else "")
        ended: bool = status in ("done", "dropped")  # D-209: decision: done default
        return {"owner": "lead", **({"note": "n"} if ended else {}), **r}

    path: Path = root / "rows.jsonl"
    path.write_text("".join(
        (r if isinstance(r, str) else json.dumps(r)) + "\n" for r in map(fill, rows)
    ))
    return path


def no_ts(repo: Path) -> list[dict[str, Any]]:
    """The ledger's lines without their time; of `on` and `ids` only the ids, since
    their fingerprints are made from the time too, and `sum` covers it."""
    return [
        {
            k: sorted(v) if k in ("on", "ids") else v
            for k, v in e.items() if k not in ("ts", "sum")
        }
        for e in jl(repo)
    ]


IMPORT_ROWS: list[dict[str, object] | str] = [
    {"type": "stage", "title": "Old stage", "source": "P.md:1", "status": "done",
     "owner": "lead", "note": "n"},
    "",
    {"type": "task", "title": "t1", "source": "P.md:2", "stage": "S-1",
     "status": "done", "legacy_id": "07-1", "date": "2025-03-04", "note": "n",
     "link": ["S-1"], "ref": ["a.md"], "owner": "ann"},
    {"type": "task", "title": "t2", "source": "P.md:3", "stage": "Old stage",
     "status": "dropped", "owner": "lead", "note": "n"},
    {"type": "decision", "title": "d1", "source": "P.md:4", "owner": "user",
     "note": "n"},
]


def test_import_happy_and_equals_add() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, IMPORT_ROWS)
        assert lrun(repo, "import", str(rows), "--dry-run")[0] == 0 and not jl(repo)
        code, out = lrun(repo, "import", str(rows))
        assert code == 0, out
        assert out.splitlines() == [
            "stage: 1 (done 1) S-1..S-1",
            "task: 2 (done 1, dropped 1) T-1..T-2",
            "decision: 1 (done 1) D-1..D-1",
            "total 4 imported",
        ], out
        st: dict[str, Any] = reading_mod.load(repo)
        assert st["T-1"].stage == "S-1" and st["T-2"].stage == "S-1"
        assert st["D-1"].extra["imported"] is True and "S-1" in st["T-1"].links
        assert st["T-1"].created.startswith("2025-03-04"), st["T-1"]
        assert (repo / CONST.STATUS_REL).is_file()
        other: Path = new_repo(root / "o")
        for argv in (
            ("stage", "Old stage", "--status", "done", "--source", "P.md:1",
             "--owner", "lead", "--note", "n"),
            ("task", "t1", "--stage", "S-1", "--status", "done", "--legacy-id",
             "07-1", "--date", "2025-03-04", "--note", "n", "--link", "S-1",
             "--ref", "a.md", "--owner", "ann", "--source", "P.md:2"),
            ("task", "t2", "--stage", "Old stage", "--status", "dropped",
             "--source", "P.md:3", "--owner", "lead", "--note", "n"),
            ("decision", "d1", "--owner", "user", "--source", "P.md:4",
             "--note", "n"),
        ):
            assert lrun(other, "add", *argv, "--imported")[0] == 0
        assert no_ts(repo) == no_ts(other)
        keyed: Path = write_rows(root, [
            {"type": "task", "title": "a", "source": "K:1", "key": "a", "link": ["@b"]},
            {"type": "decision", "title": "b", "source": "K:2", "key": "b"},
        ])
        more: Path = write_rows(
            other.parent, [{"type": "debt", "title": "c", "source": "L:1"}])
        assert lrun(repo, "import", str(keyed), str(more))[0] == 0
        st = reading_mod.load(repo)
        assert st["T-3"].links == ["D-2"] and st["DB-1"].title == "c"
        n: int = len(jl(repo))
        for key, link in (("k", ["@nope"]), ("k", ["@k"])):  # no such key; two of them
            bad: Path = write_rows(root, [
                {"type": "task", "title": "c", "source": "K:3", "key": key, "link": link},
                {"type": "task", "title": "d", "source": "K:4",
                 **({"key": key} if link == ["@k"] else {})},
            ])
            assert lrun(repo, "import", str(bad))[0] == 1 and len(jl(repo)) == n, link
        for lack in ("owner", "note"):  # who did it, and how it ended
            row: dict[str, object] = {"type": "task", "title": "e", "status": "done",
                                      "source": "K:5", "owner": "ann", "note": "n"}
            del row[lack]
            bad = write_rows(root, [row], strict=True)
            assert lrun(repo, "import", str(bad))[0] == 1, lack


def test_import_failure_writes_nothing() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        lrun(repo, "add", "task", "pre", "--note", "n")
        rows: Path = write_rows(root, [
            {"type": "task", "title": "ok", "source": "P.md:1"},
            {"type": "task", "title": "x" * 161, "source": "P.md:2"},
            "{not json",
            {"type": "task", "title": "k", "source": "P.md:3", "bogus": 1},
            {"type": "task", "title": "m", "source": "P.md:3", "link": ["T-9"]},
            {"type": "task", "title": "s", "source": "P.md:3", "status": "bad"},
            {"type": "task", "title": "ok2", "source": "P.md:4"},
        ])
        before: dict[str, bytes | None] = snapshot(root)
        code, out = lrun(repo, "import", str(rows))
        lines: list[str] = out.splitlines()
        assert code == 1 and len(lines) == 5, out
        assert row_numbers(lines) == ["2", "3", "4", "5", "6"], out
        assert "at most 160" in lines[0] and "not a JSON line" in lines[1], out
        assert "unknown key 'bogus'" in lines[2] and "T-9" in lines[3], out
        assert snapshot(root) == before


def test_import_rerun_guard() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, IMPORT_ROWS)
        assert lrun(repo, "import", str(rows))[0] == 0
        before: dict[str, bytes] = ledger_files(repo)
        code, out = lrun(repo, "import", str(rows))
        lines: list[str] = out.splitlines()
        assert code == 1 and len(lines) == 4, out
        assert lines[0].endswith(":1: already imported as S-1"), out
        assert ledger_files(repo) == before
        # same source: legacy id decides when given, else the title
        one: Path = write_rows(root, [
            {"type": "task", "title": "o", "source": "P.md:2", "legacy_id": "07-1"},
            {"type": "task", "title": "o", "source": "P.md:2", "legacy_id": "07-2"},
            {"type": "task", "title": "o", "source": "P.md:2", "legacy_id": "07-2"},
            {"type": "task", "title": "t", "source": "P.md:9"},
            {"type": "task", "title": "t", "source": "P.md:9"},
        ])
        code, out = lrun(repo, "import", str(one))
        lines = out.splitlines()
        assert code == 1 and row_numbers(lines) == ["1", "3", "5"], out
        assert "already imported as T-1" in lines[0], out
        assert "already imported as T-3" in lines[1], out
        # a large one: its lines are looked for in one reading, not in one for each
        many: Path = write_rows(root, [
            {"type": "task", "title": f"m{n}", "source": f"P.md:{n}"}
            for n in range(100, 160)
        ])
        with mock.patch.object(
            Path, "read_bytes", autospec=True, side_effect=Path.read_bytes
        ) as read:
            assert lrun(repo, "import", str(many))[0] == 0
        assert read.call_count < 60, read.call_count


def test_notes_append() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "a", "--note", "orig\ntext")
        for cmd in (("close", "T-1"), ("reopen", "T-1"), ("drop", "T-1")):
            assert lrun(repo, *cmd, "--note", cmd[0])[0] == 0
        assert lrun(repo, "set", "T-1", "--note", "set")[0] == 0
        note: str = reading_mod.load(repo)["T-1"].note
        assert note == "orig\ntext\nclose\nreopen\ndrop\nset", note
        lrun(repo, "add", "debt", "b")  # empty note: just the text
        lrun(repo, "set", "DB-1", "--note", "first")
        assert reading_mod.load(repo)["DB-1"].note == "first"
        n: int = len(jl(repo))
        code, out = lrun(repo, "set", "T-1", "--note", "  ")
        assert code == 1 and "--note-replace" in out, out
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                lrun(repo, "set", "T-1", "--note", "x", "--note-replace", "y")
            raise AssertionError("--note with --note-replace accepted")
        except SystemExit:
            pass
        assert len(jl(repo)) == n
        code, out = lrun(repo, "set", "T-1", "--note-replace", "new")
        assert code == 0 and out == "updated T-1: note (no stage)\n", out
        assert reading_mod.load(repo)["T-1"].note == "new"
        assert lrun(repo, "set", "T-1", "--note-replace", "")[0] == 0
        assert reading_mod.load(repo)["T-1"].note == ""


def test_resolver_labels_and_stage_codes() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "03-paper-old", "--imported", "--source", "a:0",
             "--status", "done")  # S-1: gives the NN 03 for --follows
        lrun(repo, "add", "stage", "paper-scan", "--open", "--follows", "S-1")  # S-2
        lrun(repo, "add", "task", "a", "--note", "n", "--label", "03b/W4")
        assert lrun(repo, "show", "03b")[1].startswith("id: S-2\n")
        assert lrun(repo, "show", "03b-paper-scan")[1].startswith("id: S-2\n")
        assert lrun(repo, "start", "03b/W4")[1] == "started T-1: a\n"
        code, out = lrun(
            repo, "add", "task", "b", "--note", "n", "--stage", "03b",
            "--link", "03b/W4", "--label", "03b/W7",
        )
        assert code == 0, out
        e: Any = reading_mod.load(repo)["T-2"]
        assert e.stage == "S-2" and e.links == ["T-1"], e
        assert lrun(repo, "set", "03b/W7", "--link", "03b/W4", "--stage", "03b")[
            1
        ] == "unchanged T-2 (stage S-2)\n"  # it has both already
        assert lrun(repo, "close", "03b/W4", "--note", "ok")[1] == (
            "closed T-1: ok (stage S-2)\n"
        )
        assert lrun(repo, "reopen", "03b/W4", "--note", "x")[1] == (
            "reopened T-1: x (stage S-2)\n"
        )
        out = lrun(repo, "drop", "03b/W4", "--note", "y", "--link", "03b/W7")[1]
        assert out == "dropped T-1: y (stage S-2)\n"
        assert reading_mod.load(repo)["T-1"].links == ["T-2"]
        assert "T-2" in lrun(repo, "list", "--stage", "03b")[1]
        lrun(repo, "close", "T-2", "--note", "ok")
        lrun(repo, "add", "decision", "m", "--owner", "user", "--label", "03b/D1")
        out = lrun(repo, "supersede", "03b/D1", "m2", "--owner", "user")[1]
        assert out == (
            "logged D-2: m2 (supersedes D-1; stage S-2)\n  then: nothing: d\n"
        ), out
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "03b",
             "--label", "03b/signoff")
        assert reading_mod.load(repo)["D-3"].links == ["S-2"]
        code, out = lrun(repo, "stage-close", "03b", "--sign-off", "03b/signoff")
        assert code == 0 and out.startswith("closed S-2: sign-off D-3\n"), out
        assert "D-3" in reading_mod.load(repo)["S-2"].links
        # real ids win; a non-stage is no stage; more than one match is refused
        lrun(repo, "add", "task", "z", "--imported", "--source", "a:1",
             "--legacy-id", "T-2")
        assert lrun(repo, "show", "T-2")[1].startswith("id: T-2\n")
        code, out = lrun(repo, "add", "task", "c", "--note", "n", "--stage", "03b/W7")
        assert code == 1 and "03b/W7 (T-2) is of type task, not a stage" in out, out
        lrun(repo, "add", "stage", "03b-old", "--imported", "--source", "a:2")
        n: int = len(jl(repo))
        code, out = lrun(repo, "show", "03b")
        assert code == 1 and "S-2 03b-paper-scan" in out and "S-3 03b-old" in out
        assert "pass the id" in out, out
        code, out = lrun(repo, "add", "task", "c", "--note", "n", "--link", "03b")
        assert code == 1 and "--link 03b:" in out, out
        code, out = lrun(repo, "show", "W4")
        assert code == 1 and "no such entry W4" in out, out
        assert len(jl(repo)) == n


def test_names_unique_both_ways() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        for bad in ("03b/T-1", "AB-12/x", "x/S-3"):  # an id inside: refused
            code, out = lrun(repo, "add", "task", "a", "--note", "n", "--label", bad)
            assert code == 1 and "contains one" in out, (bad, out)
        for i, legacy in ((1, "08"), (2, "09-paper-q")):  # T-1, T-2: legacy ids
            lrun(repo, "add", "task", f"o{i}", "--imported", "--source", f"a:{i}",
                 "--legacy-id", legacy)
        lrun(repo, "add", "task", "c", "--note", "n", "--label", "03b/W1")  # T-3
        lrun(repo, "add", "stage", "03-paper-old", "--imported", "--source", "a:0",
             "--status", "done")  # S-1: gives the NN 03 for --follows
        lrun(repo, "add", "stage", "paper-scan", "--open", "--follows", "S-1")  # S-2
        lrun(repo, "add", "stage", "old", "--imported", "--source", "a:9")  # S-3
        n: int = len(jl(repo))
        # the CLI cannot reach these (the NN is computed, Q12 skips a taken code);
        # the guard itself stays (stage-rename uses it): called directly
        new: argparse.Namespace = argparse.Namespace(imported=False, legacy_id=None)
        for title, name, owner in (
            ("08-paper-z", "08", "T-1"),
            ("09-paper-q", "09-paper-q", "T-2"),
            ("03b-paper-other", "03b", "S-2"),
        ):
            try:
                INPUTS.check_names(reading_mod.load(repo), "stage", title, new)
                raise AssertionError(f"{title}: no clash")
            except errors_mod.LedgerError as err:
                assert f"'{name}' already names {owner}" in str(err), err
        assert len(jl(repo)) == n and not (repo / "pm/stages/08-paper-z").exists()
        rows: Path = write_rows(root, [
            {"type": "task", "title": "x", "source": "P:1", "label": "03b/W1"},
            {"type": "task", "title": "y", "source": "P:2", "legacy_id": "03b"},
        ])
        code, out = lrun(repo, "import", str(rows))
        lines: list[str] = out.splitlines()
        assert code == 1 and len(lines) == 2, out
        assert "legacy id '03b/W1': '03b/W1' already names T-3" in lines[0], out
        assert "already names S-2" in lines[1], out
        code, out = lrun(repo, "add", "task", "z", "--imported", "--source", "P:3",
                         "--legacy-id", "03b/W1")
        assert code == 1 and "already names T-3" in out, out
        code, out = lrun(repo, "add", "stage", "03b/W1-old", "--imported",
                         "--source", "a:8")  # imported stage code = a --label
        assert code == 1 and "'03b/W1' already names T-3" in out, out
        # a stage keeps its title: it is the folder name and gives the code
        for ref in ("S-2", "03b"):
            code, out = lrun(repo, "set", ref, "--title", "13-paper-x")
            assert code == 1 and "S-2 is a stage" in out, out
            assert "pm/stages/03b-paper-scan/" in out, out
        # its old id stops a second import of its row
        assert lrun(repo, "set", "T-1", "--label", "03b/W9")[0] == 1
        assert len(jl(repo)) == n
        assert lrun(repo, "set", "S-3", "--title", "older")[0] == 0  # imported
        ok: Path = write_rows(root, [  # imported duplicates: still tolerated
            {"type": "task", "title": "x", "source": "Q:1", "label": "08"},
            {"type": "task", "title": "y", "source": "Q:2", "legacy_id": "old-1"},
            {"type": "task", "title": "w", "source": "Q:3", "legacy_id": "old-1"},
        ])
        assert lrun(repo, "import", str(ok))[0] == 0  # T-4 to T-6
        # through the CLI: a planned title that names a legacy id is refused
        lrun(repo, "add", "task", "o3", "--imported", "--source", "a:3",
             "--legacy-id", "paper-q")  # T-7
        n = len(jl(repo))
        code, out = lrun(repo, "add", "stage", "paper-q")
        assert code == 1 and "'paper-q' already names T-7" in out, out
        assert len(jl(repo)) == n and not (repo / "pm/stages/P-4-paper-q").exists()
        # ... and a computed NN skips the code `08` that T-1 names (Q12)
        lrun(repo, "add", "stage", "07-paper-old", "--imported", "--source", "a:7",
             "--status", "done")  # S-4, NN 7
        out = lrun(repo, "add", "stage", "software-z", "--open")[1]
        assert out.startswith("logged S-5: 09-software-z\n"), out


# ---- kit / sid / rules on events (P2) ---------------------------------------


@contextlib.contextmanager
def env(**kv: str | None) -> Iterator[None]:
    """os.environ with `kv` set (None = unset), restored afterwards."""
    old: dict[str, str | None] = {k: os.environ.get(k) for k in kv}
    try:
        for k, v in kv.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_session_id_lookup() -> None:  # arch1-r6 R12, I6
    """The one lookup: RK_SESSION_ID, else OPENCODE_SESSION_ID, else CODEX_THREAD_ID,
    else CLAUDE_CODE_SESSION_ID, stripped, else ''."""
    cases: list[tuple[dict[str, str | None], str]] = [
        ({"RK_SESSION_ID": "rk-1", "CLAUDE_CODE_SESSION_ID": None}, "rk-1"),
        ({"RK_SESSION_ID": None, "CLAUDE_CODE_SESSION_ID": "cc-1"}, "cc-1"),
        ({"RK_SESSION_ID": "rk-1", "CLAUDE_CODE_SESSION_ID": "cc-1"}, "rk-1"),
        ({"RK_SESSION_ID": " \n", "CLAUDE_CODE_SESSION_ID": " cc-1 "}, "cc-1"),
        ({"RK_SESSION_ID": None, "CLAUDE_CODE_SESSION_ID": None}, ""),
        ({"RK_SESSION_ID": "", "CLAUDE_CODE_SESSION_ID": ""}, ""),
        ({"RK_SESSION_ID": None, "CODEX_THREAD_ID": "cx",
          "CLAUDE_CODE_SESSION_ID": "cc"}, "cx"),
        ({"RK_SESSION_ID": "rk", "CODEX_THREAD_ID": "cx",
          "CLAUDE_CODE_SESSION_ID": "cc"}, "rk"),
        ({"RK_SESSION_ID": None, "CODEX_THREAD_ID": " \n",
          "CLAUDE_CODE_SESSION_ID": "cc"}, "cc"),
        ({"RK_SESSION_ID": None, "OPENCODE_SESSION_ID": "oc",
          "CODEX_THREAD_ID": "cx", "CLAUDE_CODE_SESSION_ID": "cc"}, "oc"),
        ({"RK_SESSION_ID": "rk", "OPENCODE_SESSION_ID": "oc"}, "rk"),
        ({"RK_SESSION_ID": None, "OPENCODE_SESSION_ID": " ",
          "CODEX_THREAD_ID": "cx"}, "cx"),
        ({"RK_SESSION_ID": None, "OPENCODE_SESSION_ID": None,
          "CODEX_THREAD_ID": None, "CLAUDE_CODE_SESSION_ID": None}, ""),  # plain shell
    ]
    for kv, want in cases:
        with env(**kv):
            assert session_mod.session_id() == want, (kv, session_mod.session_id())
    hook_base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
    for kv, want in cases:  # and its lookup agrees
        with env(**kv):
            assert hook_base.env_sid() == want, (kv, hook_base.env_sid())
    with tempfile.TemporaryDirectory() as d:  # events carry it, RK_SESSION_ID wins
        repo: Path = new_repo(Path(d))
        with env(RK_SESSION_ID="rk-sess", CLAUDE_CODE_SESSION_ID="cc-sess"):
            lrun(repo, "add", "task", "a", "--note", "n")
        with env(RK_SESSION_ID=None, CLAUDE_CODE_SESSION_ID="cc-sess"):
            lrun(repo, "start", "T-1")
        assert [e.get("sid") for e in jl(repo)] == ["rk-sess", "cc-sess"]


def _vibe_file(cache: Path, pid: int, text: str) -> None:
    folder: Path = cache / "research-kit" / "vibe"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{pid}.json").write_text(text, encoding="utf-8")


def _rk_token(repo: Path, cache: Path, **extra: str) -> str:
    """`rk token` as a child of this runner, VIBE_SESSION set, a clean environment. It
    waits long for a slow ps (stand.PATIENT)."""
    e: dict[str, str] = stand.bare_env(**{
        "HOME": str(cache), "XDG_CACHE_HOME": str(cache),
        "RK_INDEX_DIR": str(cache / "i"), "VIBE_SESSION": "1", **extra,
    })
    r: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(stand.PATIENT), str(RK_PY),
         "token", "--repo", str(repo)],
        env=e, capture_output=True, text=True, timeout=120, check=False,
    )
    assert r.returncode == 0, r
    return r.stdout


def no_ps(name: str) -> bool:
    """True, with a printed reason, when the OS refuses to start ps: the test is
    skipped (DB-284: macOS starts no setuid program inside a sandbox, as rk run's).
    On Windows rk needs none."""
    try:
        subprocess.run(["/bin/ps"], capture_output=True, check=False)
    except PermissionError:
        print(f"SKIP {name}: ps cannot start here (inside a macOS sandbox)")
        return True
    except OSError:  # no /bin/ps: the test says what is wrong
        pass
    return False


def test_vibe_session_lookup() -> None:  # 0.3.5 T1, W3, K1
    """A child rk walks up its parents to the nearest pid with a vibe/<pid>.json and
    uses its id; broken JSON, a missing folder, an id that is no string: ''."""
    if no_ps("test_vibe_session_lookup"):
        return
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        cache: Path = Path(d) / "cache"
        me: int = os.getpid()  # rk's parent
        up: int = os.getppid()  # rk's grandparent
        assert _rk_token(repo, cache) == ""  # no vibe folder at all
        _vibe_file(cache, up, json.dumps({"session": "grandpa-1111"}))
        assert _rk_token(repo, cache) == "grandpa-\n"  # the grandparent's file
        _vibe_file(cache, me, json.dumps({"session": "nearest00-2222"}))
        assert _rk_token(repo, cache) == "nearest0\n"  # the nearest wins
        _vibe_file(cache, me, "{")  # broken: skipped, the next one up answers
        assert _rk_token(repo, cache) == "grandpa-\n"
        for bad in ('{"session": 5}', '{"session": ""}', '{"session": "  "}',
                    "[]", '"x"', "{}"):
            _vibe_file(cache, me, bad)
            _vibe_file(cache, up, bad)
            assert _rk_token(repo, cache) == "", bad
        # a relative XDG_CACHE_HOME is ignored (XDG spec): ~/.cache under HOME
        _vibe_file(cache / ".cache", me, json.dumps({"session": "viahome0-3333"}))
        assert _rk_token(repo, cache, XDG_CACHE_HOME="rel") == "viahome0\n"
        if stand.WINDOWS:
            print("left out: no ps on PATH (rk starts none on Windows)")
        else:
            assert _rk_token(repo, cache, PATH=str(Path(d) / "nobin")) == ""


def test_kit_and_sid_on_events() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        with env(CLAUDE_CODE_SESSION_ID="sess-1"):
            lrun(repo, "add", "task", "a", "--note", "n")
            rows: Path = write_rows(
                root, [{"type": "task", "title": "i", "source": "x:1"}]
            )
            assert lrun(repo, "import", str(rows))[0] == 0
        with env(CLAUDE_CODE_SESSION_ID=None):
            lrun(repo, "start", "T-1")
        with env(CLAUDE_CODE_SESSION_ID=""):
            lrun(repo, "close", "T-1", "--note", "ok")
        evs: list[dict[str, Any]] = jl(repo)
        version: str = errors_mod.KIT_VERSION.read_text().strip()
        assert all(e["kit"] == version for e in evs), evs
        assert [e.get("sid") for e in evs] == ["sess-1", "sess-1", None, None], evs
        assert "sid" not in evs[2] and "sid" not in evs[3], evs
        out: str = lrun(repo, "show", "T-1")[1]
        assert f"    kit={version} sid=sess-1\n" in out, out
        assert out.count(f"    kit={version}\n") == 2, out


# ---- refs that hold (P3) ----------------------------------------------------


def test_ref_must_exist() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        (repo / "ok.md").write_text("x")
        absf: Path = root / "abs.md"
        absf.write_text("x")
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "add", "task", "a", "--note", "n")
        lrun(repo, "add", "decision", "d", "--owner", "user", "--link", "S-1")
        n: int = len(jl(repo))
        for argv in (
            ("add", "task", "b", "--note", "n", "--ref", "ok.md", "--ref", "no.md"),
            ("set", "T-1", "--ref", "no.md"),
            ("close", "T-1", "--note", "x", "--ref", "no.md"),
            ("drop", "T-1", "--note", "x", "--ref", "no.md"),
            ("supersede", "D-1", "d2", "--owner", "user", "--ref", "no.md"),
            ("stage-close", "S-1", "--sign-off", "D-1", "--ref", "no.md"),
        ):
            code, out = lrun(repo, *argv)
            assert code == 1 and "--ref no.md: no such file" in out, (argv, out)
        assert len(jl(repo)) == n
        for ref in ("https://x.org/a", "doi:10.1000/xyz", "ok.md",
                    "pm/stages/01-paper-x/notes"):
            assert lrun(repo, "set", "T-1", "--ref", ref)[0] == 0, ref
        code, out = lrun(repo, "set", "T-1", "--ref", str(absf))  # outside the repo
        assert code == 1 and "outside the repo" in out, out
        inside: Path = (repo / "pm/stages/01-paper-x/notes/r.md").resolve()
        inside.write_text("x")
        assert lrun(repo, "set", "T-1", "--ref", str(inside))[0] == 0
        assert (
            reading_mod.load(repo)["T-1"].refs[-1] == "pm/stages/01-paper-x/notes/r.md"
        )
        code, out = lrun(repo, "set", "T-1", "--ref-drop", str(inside))
        assert code == 0 and "pm/stages/01-paper-x/notes/r.md" not in (
            reading_mod.load(repo)["T-1"].refs
        ), out
        refs: list[str] = [r for e in jl(repo) for r in e["f"].get("refs", [])]
        assert not any(r.startswith("/") for r in refs), refs
        lrun(repo, "drop", "T-1", "--note", "x")
        code, out = lrun(repo, "reopen", "T-1", "--note", "y", "--ref", "no.md")
        assert code == 1 and "no such file" in out, out
        code, out = lrun(repo, "reopen", "T-1", "--note", "y", "--ref", "ok.md")
        assert code == 0, out
        code, out = lrun(repo, "add", "task", "old", "--imported", "--source",
                         "A:1", "--ref", "gone.md")  # imported: exempt
        assert code == 0, out
        rows: Path = write_rows(root, [{"type": "task", "title": "i",
                                        "source": "B:1", "ref": ["gone2.md"]}])
        assert lrun(repo, "import", str(rows))[0] == 0


# ---- doctor (P1) and doctor --start (P5) ------------------------------------

GIT_ENV: dict[str, str | None] = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"
}


def git(repo: Path, *args: str) -> None:
    """A real git command in `repo`, without the user's config, and without the
    clean-up that `git commit` starts and that goes on in .git after it."""
    exe: str | None = shutil.which("git")
    assert exe is not None, "git not found"
    r: subprocess.CompletedProcess[str] = subprocess.run(
        [exe, "-C", str(repo), "-c", "user.name=t",
         "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
         "-c", "maintenance.auto=false", *args],
        env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": "/dev/null"},
        capture_output=True, text=True,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr


def commit_all(repo: Path) -> None:
    if not (repo / ".git").exists():
        git(repo, "init", "-q")
        with (repo / ".gitattributes").open("a", encoding="utf-8") as fh:
            fh.write(f"{CHECKS.JOIN_RULE}\n")  # as rk init, and the commit hook (T-498)
        t: ModuleType = importlib.import_module(
            "research_kit.scripts.ledger.git.commit_hook"
        )
        for rel, text in ((t.COPY, t.HOOK), ("hooks/commit-msg", t.SHIM)):
            path: Path = repo / ".git" / rel
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
            path.chmod(0o755)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c", "--allow-empty")


def doctor(repo: Path, *argv: str) -> tuple[int, str]:
    with env(**GIT_ENV):
        return lrun(repo, "doctor", *argv)


def group(out: str, name: str) -> list[str]:
    """The finding lines under the HARD or SOFT header of group `name`."""
    lines: list[str] = out.splitlines()
    for i, ln in enumerate(lines):
        if ln.rsplit(" (", 1)[0] in (f"HARD {name}", f"SOFT {name}"):
            rest: list[str] = lines[i + 1:]
            k: int = next(
                (j for j, x in enumerate(rest) if not x.startswith("  ")), len(rest)
            )
            return [x.strip() for x in rest[:k]]
    return []


def staged_repo(root: Path) -> Path:
    """Stage S-1 with task T-1 and a user sign-off D-1."""
    repo: Path = new_repo(root)
    lrun(repo, "add", "stage", "paper-x", "--open")
    add_bare(repo, "task", "t")  # DB-106: add needs --desc; T-1 has none
    lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
    return repo


def test_doctor_clean_and_read_only() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        old: str = "2026-01-05T09:00:00+00:00"
        put(repo, "".join(json.dumps({"ts": old, "who": "lead", "ev": ev, "id": "T-9",
                                      "f": f}) + "\n" for ev, f in (
            ("add", {"type": "task", "title": "long ago", "status": "running",
                     "owner": "lead", "stage": "S-1", "started": old}),
            ("set", {"status": "done", "desc": "d", "checked": "c"}))))
        commit_all(repo)
        before: dict[str, bytes | None] = snapshot(Path(d))
        stamps: list[tuple[int, int]] = [  # a rewrite in the same second: new inode
            ((repo / f).stat().st_ino, (repo / f).stat().st_mtime_ns)
            for f in (*ledger_files(repo), CONST.STATUS_REL)
        ]
        code, out = doctor(repo)
        assert code == 0 and out == "doctor: no findings\n", out
        code, out = doctor(repo, "--stage", "S-1")
        assert code == 0 and out == "doctor S-1: no findings\n", out
        after: dict[str, bytes | None] = snapshot(Path(d))
        changed: list[str] = [
            f for f in sorted({*before, *after})
            if f not in before or f not in after or before[f] != after[f]
        ]
        assert not changed, changed
        now: list[tuple[int, int]] = [
            ((repo / f).stat().st_ino, (repo / f).stat().st_mtime_ns)
            for f in (*ledger_files(repo), CONST.STATUS_REL)
        ]
        assert now == stamps, (stamps, now)
    with tempfile.TemporaryDirectory() as d:  # new lines wait for a commit: one hint
        repo = staged_repo(Path(d))
        commit_all(repo)
        lrun(repo, "close", "T-1", "--note", "ok")
        code, out = doctor(repo)
        said: list[str] = [x for x in out.splitlines() if "git add" in x]
        assert code == 0 and len(said) == 1 and "0 hard, 1 soft" in out, out
        line: str = said[0].split("git add ", 1)[1].split(", then")[0]
        git(repo, "add", *shlex.split(line))  # it takes all of them
        git(repo, "commit", "-q", "-m", "c")
        assert doctor(repo) == (0, "doctor: no findings\n")
        lrun(repo, "add", "debt", "x")
        (repo / "pm/config.json").write_text('{"pm": "local"}')
        assert "git add" not in doctor(repo)[1]


def test_doctor_missing_ref() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        (repo / "r.md").write_text("x")
        lrun(repo, "set", "T-1", "--ref", "r.md", "--ref", "https://x.org")
        (repo / "r.md").rename(Path(d) / "moved.md")
        code, out = doctor(repo)
        assert code == 1 and group(out, "missing ref") == ["T-1 r.md"], out
        assert out.endswith("doctor: 1 hard, 0 soft\n"), out
        code, out = doctor(repo, "--stage", "01")
        assert code == 1 and group(out, "missing ref") == ["T-1 r.md"], out
        # a closed handoff names its file among the open ones, and what to do with it
        was, new = "pm/handoffs/open/H.md", "pm/handoffs/done/H.md"
        for rel in (was, new):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / was).write_text("x")
        lrun(repo, "add", "handoff", "h", "--ref", was)
        out = lrun(repo, "close", "H-1", "--note", "ok")[1]
        assert f"rk reref {was} {new}" in out, out
        (repo / was).rename(repo / new)
        assert lrun(repo, "reref", was, new)[0] == 0
        lrun(repo, "reopen", "H-1", "--note", "again")
        assert "reref" not in lrun(repo, "close", "H-1", "--note", "ok")[1]


def test_doctor_ref_in_waste_or_ignored() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        for rel in ("pm/waste/team/r1.md", "build/out.md", "notes.md"):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text("x")
        (repo / ".gitignore").write_text("build/\npm/waste/\n")
        commit_all(repo)
        lrun(repo, "set", "T-1", "--ref", "pm/waste/team/r1.md", "--ref",
             "build/out.md", "--ref", "notes.md")
        code, out = doctor(repo)
        assert code == 0, out
        assert group(out, CHECKS.G_IGNORED) == [
            "T-1 pm/waste/team/r1.md (waste)", "T-1 build/out.md (ignored)"
        ], out


# ---- DB-89: desc, files traced from a task branch ---------------------------


def raw_err(repo: Path, *argv: str) -> tuple[int, str, str]:
    """(code, stdout, stderr) of the command exactly as given, git available."""
    err: io.StringIO = io.StringIO()
    with contextlib.redirect_stderr(err), env(**GIT_ENV):
        code, out = lrun_raw(repo, *argv)
    return code, out, err.getvalue()


def raw_refused(repo: Path, *argv: str) -> str:
    """Output of a command run as given that must be refused and write nothing."""
    before: dict[str, bytes] = ledger_files(repo)
    code, out = lrun_raw(repo, *argv)
    assert code == 1 and ledger_files(repo) == before, (argv, out)
    return out


def head_of(repo: Path, rev: str = "HEAD") -> str:
    """Full hash of `rev` in `repo`."""
    r: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", rev],
        capture_output=True, text=True, env={**os.environ, **{
            k: v for k, v in GIT_ENV.items() if v is not None}},
    )
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def traced_repo(root: Path) -> Path:
    """staged_repo on branch main with T-1 (open) and a branch t/T-1 of two
    commits: a rename with an edit (r.txt -> q.txt), a deleted file, a new file,
    a changed binary file. Checked out again: main."""
    repo: Path = staged_repo(root)
    (repo / "r.txt").write_text("".join(f"line {i}\n" for i in range(10)))
    (repo / "d.txt").write_text("x\n")
    (repo / "bin.dat").write_bytes(bytes(range(256)))
    commit_all(repo)
    git(repo, "branch", "-M", "main")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    git(repo, "mv", "r.txt", "q.txt")
    (repo / "q.txt").write_text("".join(f"line {i}\n" for i in range(11)))
    (repo / "new.txt").write_text("n\n")
    (repo / "bin.dat").write_bytes(bytes(reversed(range(256))))
    git(repo, "rm", "-q", "d.txt")
    commit_all(repo)
    (repo / "new.txt").write_text("n\nm\n")
    commit_all(repo)
    git(repo, "checkout", "-q", "main")
    return repo


TRACED: dict[str, tuple[str, str, int, int]] = {  # path -> (status, old, add, del)
    "q.txt": ("R", "r.txt", 1, 0),
    "d.txt": ("D", "", 0, 1),
    "new.txt": ("A", "", 2, 0),
    "bin.dat": ("M", "", -1, -1),
}


def test_staged_records_files_branch_commits() -> None:  # D2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        code, out, err = raw_err(
            repo, "staged", "T-1", "--note", "on t/T-1", "--desc", "Did it."
        )
        assert code == 0 and err == "", (code, out, err)
        e: Entry = reading_mod.load(repo)["T-1"]
        assert e.status == "staged" and e.desc == "Did it.", e
        assert e.branch == "t/T-1" and len(e.commits) == 2, (e.branch, e.commits)
        got: dict[str, tuple[str, str, int, int]] = {
            str(x["path"]): (
                str(x["status"]), str(x["old"]), int(str(x["add"])), int(str(x["del"]))
            )
            for x in e.files
        }
        assert got == TRACED, got
        assert all(
            x["commit"] == "" and set(x) == set(MODEL_ENTRY.FILE_KEYS) for x in e.files
        )
        # show: desc after the title, a files block like git diff --stat
        shown: list[str] = lrun(repo, "show", "T-1")[1].splitlines()
        assert shown[shown.index("title: t") + 1] == "desc: Did it.", shown
        i: int = shown.index(f"files: (branch t/T-1; commits {', '.join(e.commits)})")
        assert shown[i + 1:i + 5] == [
            "  M bin.dat  binary", "  D d.txt  +0 -1", "  A new.txt  +2 -0",
            "  R r.txt -> q.txt  +1 -0",
        ], shown[i:i + 6]
        # search --file: by path, by old name of a rename, by ref; none otherwise
        for p in ("q.txt", "r.txt", "./new.txt"):
            assert lrun(repo, "search", "--file", p)[1].startswith("T-1 "), p
        assert lrun(repo, "search", "--file", "nope.txt")[1] == ""
        assert lrun(repo, "search", "line", "--file", "q.txt")[1] == ""  # text too
        # no files: said, whether the work is not committed or git cannot tell
        lrun(repo, "add", "task", "u", "--note", "n")
        git(repo, "branch", "t/T-2")
        more: tuple[str, ...] = ("--note", "n", "--desc", "x")
        err = raw_err(repo, "staged", "T-2", *more)[2]
        assert "beyond main" in err, err
        with git_spy(fail="show --name-status"):
            err = raw_err(repo, "close", "T-2", *more, "--commit", head_of(repo))[2]
        assert head_of(repo)[:7] in err, err
        git(repo, "merge", "-q", "t/T-1")  # nothing beyond main any more
        assert raw_err(repo, "land", "T-1", "--note", "n")[0] == 0
        assert len(reading_mod.load(repo)["T-1"].files) == 4


def test_start_branch_and_staged_branch_base() -> None:  # D2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        git(repo, "branch", "-m", "t/T-1", "work/x")
        assert lrun(repo, "start", "T-1", "--branch", "work/x")[0] == 0
        assert reading_mod.load(repo)["T-1"].branch == "work/x"
        assert lrun(repo, "start", "T-1", "--branch", "work/y")[0] == 0
        assert reading_mod.load(repo)["T-1"].branch == "work/y"
        assert lrun(repo, "start", "T-1", "--branch", "work/x")[0] == 0
        code, out, err = raw_err(repo, "staged", "T-1", "--note", "b", "--desc", "x")
        e: Entry = reading_mod.load(repo)["T-1"]
        assert code == 0 and len(e.files) == 4 and e.branch == "work/x", (out, e)
        # bad names are refused before git sees them
        assert "not a branch name" in lrun(repo, "start", "T-1", "--branch", "a b")[1]
        # a base that is not a branch: no files change, a note says why, no error
        git(repo, "branch", "dev")
        assert lrun(repo, "start", "T-1")[0] == 0  # staged -> running: more work
        code, out, err = raw_err(
            repo, "staged", "T-1", "--note", "again", "--branch", "work/x",
            "--base", "nope",
        )
        assert code == 0 and "note: no files recorded for T-1" in err, (out, err)
        assert len(reading_mod.load(repo)["T-1"].files) == 4
        # pm/config.json `base`; a bad value is refused by the one reader
        assert lrun(repo, "start", "T-1")[0] == 0
        (repo / "pm/config.json").write_text('{"base": "dev"}\n')
        assert raw_err(repo, "staged", "T-1", "--note", "c")[0] == 0
        assert len(reading_mod.load(repo)["T-1"].files) == 4
        assert lrun(repo, "start", "T-1")[0] == 0
        (repo / "pm/config.json").write_text('{"base": "-x"}\n')
        out = refused(repo, "staged", "T-1", "--note", "c", "--desc", "x")
        assert out == 'error: pm/config.json: "base" must be a branch name\n', out


def test_commit_fallback_and_reuse_warning() -> None:  # D2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        (repo / "fix.txt").write_text("fix\n")
        commit_all(repo)
        full: str = head_of(repo)
        lrun(repo, "add", "task", "u", "--note", "n")
        code, out, err = raw_err(
            repo, "close", "T-1", "--note", "direct", "--desc", "Fixed.",
            "--commit", full,
        )
        e: Entry = reading_mod.load(repo)["T-1"]
        assert code == 0 and err == "" and e.branch == "", (out, err)
        assert len(e.commits) == 1 and full.startswith(e.commits[0]), e.commits
        paths: set[str] = {str(x["path"]) for x in e.files}
        assert paths == {"fix.txt"} and {x["commit"] for x in e.files} == {e.commits[0]}
        # the same commit on another entry: one commit may name several (T-500)
        code, out, err = raw_err(
            repo, "close", "T-2", "--note", "same", "--desc", "Again.",
            "--commit", full[:10],
        )
        assert code == 0 and err == "", (out, err)
        assert reading_mod.load(repo)["T-2"].commits == e.commits
        # an unknown hash is refused, nothing is written
        lrun(repo, "add", "task", "w", "--note", "n")
        out = refused(repo, "close", "T-3", "--note", "x", "--desc", "x",
                      "--commit", "deadbeef")
        no: str = "error: --commit {}: no such commit in this repo (a blob or " \
                  "tree hash is no commit)\n"
        assert out == no.format("deadbeef"), out
        blob: str = head_of(repo, "HEAD:fix.txt")  # a blob is no commit
        assert refused(repo, "close", "T-3", "--note", "x", "--desc", "x",
                       "--commit", blob) == no.format(blob)
        git(repo, "tag", "-a", "v1", "-m", "tag")  # an annotated tag peels to its commit
        code, out = lrun(repo, "close", "T-3", "--note", "x", "--commit",
                         head_of(repo, "v1"))
        e3: Entry = reading_mod.load(repo)["T-3"]
        assert code == 0 and len(e3.commits) == 1, out
        assert head_of(repo).startswith(e3.commits[0]), e3.commits
        lrun(repo, "reopen", "T-3", "--note", "again")
        out = refused(repo, "close", "T-3", "--note", "x", "--desc", "x",
                      "--commit", "zz")
        assert "want a commit hash" in out, out
        assert lrun_raw(repo, "add", "event", "two", "--commit", full,
                        "--commit", head_of(repo, "HEAD~1"))[0] == 0
        assert len(reading_mod.load(repo)["E-1"].commits) == 2
        # a second branch on two entries warns too; one ID only
        code, out, err = raw_err(
            repo, "staged", "T-3", "--note", "b", "--desc", "x", "--branch", "t/T-1"
        )
        assert code == 0 and "branch t/T-1 is already recorded" not in err
        lrun(repo, "add", "task", "v", "--note", "n")
        code, out, err = raw_err(
            repo, "staged", "T-4", "--note", "b", "--desc", "x", "--branch", "t/T-1"
        )
        assert code == 0 and "branch t/T-1 is already recorded on T-3" in err, err
        lrun(repo, "add", "task", "x1", "--note", "n")
        lrun(repo, "add", "task", "x2", "--note", "n")
        out = refused(repo, "staged", "T-5", "T-6", "--note", "b", "--desc", "x",
                      "--branch", "t/T-1")
        assert "give one ID" in out, out
        # more entries on the branch: still one line, three of them by name (DB-349)
        for n, others in ((5, "T-3, T-4:"), (6, "T-3, T-4, T-5:"),
                          (7, "T-3, T-4, T-5 and 1 more:")):
            if n == 7:
                lrun(repo, "add", "task", "x3", "--note", "n")
            code, out, err = raw_err(repo, "staged", f"T-{n}", "--note", "b",
                                     "--desc", "x", "--branch", "t/T-1")
            assert code == 0 and err.count("already recorded on") == 1, err
            assert f"t/T-1 is already recorded on {others}" in err, err
        # HEAD is stored as the hash it has where the caller stands; every other name
        # of git is refused with what works
        wt: Path = Path(d) / "wt"
        git(repo, "worktree", "add", "-q", "--detach", str(wt))
        git(wt, "commit", "-q", "--allow-empty", "-m", "in the worktree")
        assert head_of(wt) != head_of(repo)
        cwd: Path = Path.cwd()
        for top, eid in ((repo, "E-2"), (wt, "E-3")):
            lrun(repo, "add", "event", "x")
            for name in ("main", "HEAD~1", "head"):
                out = refused(repo, "set", eid, "--commit", name)
                assert "want a commit hash" in out and "or HEAD" in out, out
            try:
                os.chdir(top)
                code, out = lrun(repo, "set", eid, "--commit", "HEAD")
            finally:
                os.chdir(cwd)
            assert code == 0, out
            (stored,) = reading_mod.load(repo)[eid].commits
            assert head_of(top).startswith(stored), (top, stored)


def test_merge_commit_files_and_unmerged_close_warning() -> None:  # B2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        # close over an unmerged t/T-1: closes, and says what close does not do
        lrun(repo, "add", "task", "u", "--note", "n")
        git(repo, "branch", "t/T-2", "t/T-1")
        code, out, err = raw_err(repo, "close", "T-2", "--note", "n", "--desc", "x")
        assert code == 0 and reading_mod.load(repo)["T-2"].files == [], (out, err)
        assert err.startswith("warning: branch t/T-2 has 2 commits that are not on "
                              "main, and close records no files from it: rk reopen "
                              "T-2, then rk staged T-2"), err
        # one commit: singular (DB-101 n4)
        lrun(repo, "add", "task", "v", "--note", "n")  # T-3
        git(repo, "branch", "t/T-3", "t/T-1~1")
        code, out, err = raw_err(repo, "close", "T-3", "--note", "n", "--desc", "x")
        assert code == 0 and err.startswith(
            "warning: branch t/T-3 has 1 commit that is not on main, and close"
        ), err
        # merged, then a plain close: no files, a note that names --commit (DB-101)
        git(repo, "merge", "-q", "--no-ff", "-m", "merge", "t/T-1")
        merge: str = head_of(repo)
        code, out, err = raw_err(repo, "close", "T-1", "--note", "n", "--desc", "x")
        assert code == 0 and err == (
            "note: branch t/T-1 has no commits beyond main and T-1 records no "
            "files: if its work is merged, rk set T-1 --commit <commit> (repeat it "
            "for each commit) records them\n"
        ), err
        # T-422: rk set --commit records them on the done entry, no reopen
        code, out, err = raw_err(repo, "set", "T-1", "--commit", merge)
        e0: Entry = reading_mod.load(repo)["T-1"]
        assert code == 0 and e0.status == "done" and e0.files, (out, err)
        assert {str(x["path"]) for x in e0.files} == {*TRACED, "new.txt"}, e0.files
        code, out = lrun(repo, "set", "S-1", "--commit", merge)
        assert code == 1 and "a stage records no files" in out, out
        code, out = lrun(repo, "set", "T-1", "T-2", "--commit", merge)
        assert code == 1 and "--commit names the work of one entry" in out, out
        assert lrun(repo, "reopen", "T-1", "--note", "record the files")[0] == 0
        # --commit <merge> stores the files of the merge
        code, out, err = raw_err(repo, "close", "T-1", "--note", "n", "--desc", "x",
                                 "--commit", merge)
        e: Entry = reading_mod.load(repo)["T-1"]
        assert code == 0 and "unmerged" not in err and "not on main" not in err, err
        got: dict[str, tuple[str, str, int, int]] = {
            str(x["path"]): (
                str(x["status"]), str(x["old"]), int(str(x["add"])), int(str(x["del"]))
            )
            for x in e.files
        }
        assert got == {**TRACED, "new.txt": ("A", "", 2, 0)}, got
        assert err == "", err
        # no note when the entry has files, or when there is no branch
        assert lrun(repo, "reopen", "T-1", "--note", "again")[0] == 0
        code, out, err = raw_err(repo, "close", "T-1", "--note", "n", "--desc", "x")
        assert code == 0 and err == "", err
        lrun(repo, "add", "task", "nb", "--note", "n")  # T-4
        code, out, err = raw_err(repo, "start", "T-4")  # the start note (n4)
        assert err == (
            "note: running ends with rk staged, then rk land (work on a branch), "
            "or rk close (landed, or no branch); staged and close need --desc\n"
        ), err
        code, out, err = raw_err(repo, "close", "T-4", "--note", "n", "--desc", "x")
        assert code == 0 and err == "", err
        # an empty commit yields no files: a warning, the hash is still stored
        git(repo, "commit", "-q", "--allow-empty", "-m", "empty")
        lrun(repo, "add", "task", "w", "--note", "n")  # T-5
        code, out, err = raw_err(repo, "close", "T-5", "--note", "n", "--desc", "x",
                                 "--commit", head_of(repo))
        e = reading_mod.load(repo)["T-5"]
        assert code == 0 and "changes no files here" in err, err
        assert e.files == [] and len(e.commits) == 1


def test_desc_ending_commands_need_one() -> None:  # D1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        add_bare(repo, "task", "b")
        add_bare(repo, "debt", "c", note="")
        why: str = "needs --desc: full sentences for a human reader"
        for argv in (("close", "T-1"), ("staged", "T-1")):
            out = raw_refused(repo, *argv)  # all that is missing, in one refusal
            assert "needs --note" in out and "needs --desc" in out, (argv, out)
            out = raw_refused(repo, *argv, "--note", "x")
            assert out.startswith(f"error: {argv[0]} {argv[1]} {why}"), (argv, out)
        for argv, word in ((("drop", "T-1"), "dropped"), (("shelve", "DB-1"), "shelved"),
                           (("drop", "DB-1"), "dropped")):
            out = raw_refused(repo, *argv, "--note", "x")
            assert out == (
                f"error: {argv[0]} {argv[1]} needs --desc: one or two sentences for a "
                f"human reader, why it is {word}; --note stays the agent trace\n"
            ), out
        # added already ended: needs --desc like every add (DB-106; imports exempt)
        for st in ("done", "dropped"):
            out = raw_refused(repo, "add", "task", "z", "--note", "n", "--status", st)
            assert out.startswith("error: an entry needs --desc"), out
        code, out = lrun_raw(repo, "add", "task", "z", "--note", "n", "--status",
                             "done", "--desc", "Did it myself.")
        assert code == 0 and reading_mod.load(repo)["T-3"].desc == "Did it myself.", out
        lrun(repo, "staged", "T-2", "--note", "w", "--desc", "Staged it.")
        assert lrun_raw(repo, "land", "--note", "m")[0] == 0  # desc from staged
        lrun(repo, "reopen", "T-2", "--note", "more")
        lrun(repo, "staged", "T-2", "--note", "w")
        lrun_raw(repo, "land", "T-2", "--note", "m", "--desc", "Merged.")
        assert reading_mod.load(repo)["T-2"].desc == "Staged it."
        # a later desc counts; --desc on staged/land fills, rk set replaces
        assert lrun_raw(repo, "set", "T-1", "--desc", "Early text.")[0] == 0
        assert lrun_raw(repo, "close", "T-1", "--note", "ok")[0] == 0
        assert reading_mod.load(repo)["T-1"].desc == "Early text."
        code, _ = lrun_raw(repo, "close", "DB-1", "--note", "ok", "--desc", " New. ")
        assert code == 0
        assert reading_mod.load(repo)["DB-1"].desc == "New."
        # a decision is dropped with a desc too; reopen needs none
        add_bare(repo, "decision", "q", status="done")
        out = raw_refused(repo, "drop", "D-2", "--note", "x")
        assert "needs --desc" in out, out
        assert lrun_raw(repo, "reopen", "T-1", "--note", "again")[0] == 0
        # set --desc replaces; empty text is refused; add --desc stores
        assert lrun_raw(repo, "set", "T-1", "--desc", "Replaced.")[0] == 0
        assert reading_mod.load(repo)["T-1"].desc == "Replaced."
        out = raw_refused(repo, "set", "T-1", "--desc", "  ")
        assert out.startswith("error: --desc needs text"), out
        code, out = lrun_raw(repo, "add", "task", "n", "--note", "n", "--desc", "At.")
        assert code == 0 and reading_mod.load(repo)["T-4"].desc == "At.", out


# ---- S-6 W3: claims (R2-R4, D-153, D-165) -------------------------------------
SA: str = "aaaaaaaa-session-a"  # two sessions (no real id form: anon_check)
SB: str = "bbbbbbbb-session-b"


def test_claim_fold_rules() -> None:  # R2
    """fold takes a claim on a stage, f {"session": id} only; on a stage that is
    not open it has no effect (F2: a union merge); a second claim of a session
    moves it; a status other than open ends it."""
    stage: str = ev_line("S-1", "01-paper-x", typ="stage")
    task: str = ev_line("T-1", "t")

    def claim(eid: str, f: dict[str, object]) -> str:
        return json.dumps(session_mod.make_event("lead", "claim", eid, f)) + "\n"

    def fold(text: str) -> dict[str, Entry]:
        return fold_mod.fold(old_ledger_mod.parse(text.encode()))

    for text, want in (
        (task + claim("T-1", {"session": SA}), "claim on T-1: not a stage"),
        (claim("S-9", {"session": SA}), "claim on S-9: not a stage"),
        (stage + claim("S-1", {}), 'a claim needs f {"session": <session id>}'),
        (stage + claim("S-1", {"session": 7}), "a claim needs f"),
        (stage + claim("S-1", {"session": SA, "x": "y"}), "a claim needs f"),
        (ev_line("S-1", "p", typ="stage", status="planned") + claim(
            "S-1", {}), "a claim needs f"),  # bad f: refused on any stage
    ):
        try:
            fold(text)
            raise AssertionError(f"folded: {text}")
        except errors_mod.LedgerError as err:
            assert want in str(err), err
    two: str = stage + ev_line("S-2", "02-paper-y", typ="stage")
    st: dict[str, Entry] = fold(two + claim("S-1", {"session": SA}))
    assert (st["S-1"].claim, st["S-1"].status, st["S-2"].claim) == (SA, "open", "")
    st = fold(two + claim("S-1", {"session": SA}) + claim("S-2", {"session": SA}))
    assert (st["S-1"].claim, st["S-2"].claim) == ("", SA)  # one per session
    st = fold(two + claim("S-1", {"session": SA}) + claim("S-1", {"session": SB}))
    assert st["S-1"].claim == SB  # taken over
    done: str = json.dumps(
        session_mod.make_event("lead", "set", "S-1", {"status": "done"})
    )
    st = fold(stage + claim("S-1", {"session": SA}) + done + "\n")
    assert st["S-1"].claim == "" and STATUS.shown_status(st, st["S-1"]) == "done"
    # F2: a claim on a stage that is not open (planned, done, dropped, shelved):
    # no claim, no error, and the session keeps its claim elsewhere
    for status in ("planned", "done", "dropped", "shelved"):
        other: str = ev_line("S-3", "p", typ="stage", status=status)
        st = fold(two + other + claim("S-2", {"session": SA})
                  + claim("S-3", {"session": SA}))
        assert (st["S-3"].claim, st["S-3"].status, st["S-2"].claim) == (
            "", status, SA
        ), status
    # [close, claim]: a union merge of a branch that closed S-1 and one that
    # claimed it; the ledger still loads, S-1 stays done and unclaimed
    st = fold(stage + done + "\n" + claim("S-1", {"session": SB}))
    assert (st["S-1"].status, st["S-1"].claim) == ("done", ""), st["S-1"]
    assert STATUS.shown_status(st, st["S-1"]) == "done"


def test_claim_commands_and_display() -> None:  # R1, R3, R4
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        with env(CLAUDE_CODE_SESSION_ID=SA):
            code, out = lrun(repo, "add", "stage", "paper-x", "--open")  # S-1
        assert code == 0 and out.endswith(
            "\nclaimed S-1 for session aaaaaaaa\n"
        ), out
        ev: dict[str, Any] = jl(repo)[-1]
        assert (ev["ev"], ev["id"], ev["f"], ev["sid"]) == (
            "claim", "S-1", {"session": SA}, SA
        ), ev
        with env(CLAUDE_CODE_SESSION_ID=SB):
            assert lrun(repo, "add", "stage", "paper-y")[0] == 0  # S-2 planned
            code, out = lrun(repo, "stage-open", "S-2")
        assert code == 0 and out == (
            "opened S-2: 02-paper-y\n"
            "folder pm/stages/P-2-paper-y/ -> pm/stages/02-paper-y/\n"
            "refs: 1 rewritten\nclaimed S-2 for session bbbbbbbb\n"
        ), out
        # the default stage: the caller's claim; no claim and two open: none
        for sess, want in ((SA, "stage S-1"), (SB, "stage S-2"), (None, "no stage")):
            with env(CLAUDE_CODE_SESSION_ID=sess):
                out = lrun(repo, "add", "task", "t", "--note", "n")[1]
            assert out.endswith(f"({want})\n"), (sess, out)
        # display: running <sid8>, stored status open
        out = lrun(repo, "list")[1]
        assert "\nS-1   running aaaaaaaa lead" in out, out
        assert out.startswith("open 5 (running 2): "), out
        out = lrun(repo, "list", "--status", "running")[1]  # the shown status
        assert "\nS-2   running bbbbbbbb" in out, out
        assert STATUS.shown_status(
            reading_mod.load(repo), reading_mod.load(repo)["S-2"]
        ) == "running"
        status: str = (repo / CONST.STATUS_REL).read_text()
        assert re.search(
            r"- S-1 01-paper-x \(running aaaaaaaa \d+m; tasks: 1 open\)", status
        ), status
        at: datetime = datetime.fromisoformat("2026-01-05T09:00:00+00:00")
        ages: list[str] = [
            STATUS.age(at.isoformat(), at + timedelta(seconds=n))
            for n in (0, 59, 60, 3599, 3600, 86399, 86400, 30 * 86400)
        ]
        assert ages == ["0m", "0m", "1m", "59m", "1h", "23h", "1d", "30d"], ages
        out = lrun(repo, "show", "S-1")[1]
        assert "\nstatus: open\nshown: running aaaaaaaa (claimed by session " \
            f"{SA})\n" in out, out
        assert f" lead claim session={SA}\n" in out, out  # history
        # stage-claim: take over, move, again, refusals
        with env(CLAUDE_CODE_SESSION_ID=SA):
            code, out = lrun(repo, "stage-claim", "S-2")
            assert code == 0 and out == (
                "claimed S-2 for session aaaaaaaa (taken over from bbbbbbbb); S-1 "
                "is no longer claimed by this session\n"
            ), out
            n: int = len(jl(repo))
            code, out = lrun(repo, "stage-claim", "02")  # by code
            assert code == 0 and out == "S-2 is claimed by this session already\n"
            assert len(jl(repo)) == n
            assert lrun(repo, "add", "stage", "paper-z")[0] == 0  # S-3 planned
            out = raw_refused(repo, "stage-claim", "S-3")
            assert out == (
                "error: S-3 is planned: only an open stage is claimed: rk "
                "stage-open S-3\n"
            ), out
            out = raw_refused(repo, "stage-claim", "T-1")
            assert out == "error: T-1 is of type task, not a stage\n", out
        st: dict[str, Entry] = reading_mod.load(repo)
        assert (st["S-1"].claim, st["S-2"].claim) == ("", SA)
        with env(CLAUDE_CODE_SESSION_ID=None):
            out = raw_refused(repo, "stage-claim", "S-1")
            assert out.startswith(
                "error: stage-claim S-1: no session id (RK_SESSION_ID, "
                "OPENCODE_SESSION_ID, CODEX_THREAD_ID or CLAUDE_CODE_SESSION_ID unset)"
            ), out
            dec(repo, "go", "--then", "nothing:n")
            code, out, err = raw_err(repo, "stage-open", "S-3", *WHY)  # no claim
        assert code == 0 and out.endswith("refs: 1 rewritten\n"), out
        assert err == (
            "note: S-3 not claimed: no session id (RK_SESSION_ID, "
            "OPENCODE_SESSION_ID, CODEX_THREAD_ID or CLAUDE_CODE_SESSION_ID unset); "
            "a session takes it with rk stage-claim S-3 (parallel plain shells: export "
            "RK_SESSION_ID=<a name of your own> in each first)\n"  # DB-235
        ), err
        assert reading_mod.load(repo)["S-3"].claim == "" and jl(repo)[-1]["ev"] == "set"
        # stage-close ends the claim; reopen claims it for the reopening session
        for t in ("T-2", "T-3"):
            lrun(repo, "close", t, "--note", "ok")
        sign_off_close(repo, "S-2")
        assert reading_mod.load(repo)["S-2"].claim == ""
        record: str = (repo / "pm/stages/02-paper-y/LEDGER.md").read_text()
        assert "running" not in record and "\nsid: bbbbbbbb-" in record, record
        with env(CLAUDE_CODE_SESSION_ID=SB):
            code, out = lrun(repo, "reopen", "S-2", "--note", "more")
        assert code == 0 and out == (
            "reopened S-2: more\nclaimed S-2 for session bbbbbbbb\n"
        ), out
        assert reading_mod.load(repo)["S-2"].claim == SB
        # session start lines
        with env(CLAUDE_CODE_SESSION_ID=SB):
            lines: list[str] = start_lines(repo)
        assert lines[1:] == [
            "stage: S-2 pm/stages/02-paper-y/ (claimed by this session)",
        ] + [x for x in lines[2:] if x.startswith("spec: ")], lines
        with env(CLAUDE_CODE_SESSION_ID=SA):
            lines = start_lines(repo)
        assert lines[1:3] == [
            "stage: none claimed by this session",
            "S-2 claimed by bbbbbbbb; take over: rk stage-claim S-2",
        ], lines
        with env(CLAUDE_CODE_SESSION_ID=None):
            assert not any(x.startswith("stage:") for x in start_lines(repo))


def test_stage_unclaim() -> None:  # B5, D-214..D-216
    """Another session frees a claimed stage: set of reason and note, then an
    empty-session claim; a running task warns; a stage not claimed writes
    nothing; one not open is refused; any session retakes it."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        with env(CLAUDE_CODE_SESSION_ID=SA):
            assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1
            assert lrun(repo, "add", "task", "t", "--note", "n")[0] == 0  # T-1
            assert lrun(repo, "add", "task", "u", "--note", "n")[0] == 0  # T-2
            assert lrun(repo, "start", "T-1")[0] == 0
        n: int = len(jl(repo))
        with env(CLAUDE_CODE_SESSION_ID=SB):  # take-over unclaim (D-215)
            code, out, err = raw_err(
                repo, "stage-unclaim", "01", "--note", "pause: wait for data"
            )
        assert code == 0 and out == (
            "unclaimed S-1 from session aaaaaaaa: pause: wait for data\n"
        ), out
        assert err == (
            "warning: T-1 running (owner lead): rk staged, shelve or close T-1\n"
        ), err
        evs: list[dict[str, Any]] = jl(repo)[n:]
        assert [(e["ev"], e["id"], e["f"], e["sid"]) for e in evs] == [
            ("set", "S-1", {"reason": "pause: wait for data"}, SB),
            ("claim", "S-1", {"session": ""}, SB),
        ], evs
        assert evs[0]["more"] == {"note": "pause: wait for data"}, evs
        st: Entry = reading_mod.load(repo)["S-1"]
        assert (st.claim, st.unclaimed, st.status) == ("", SA, "open"), st
        assert "\nS-1   open " in lrun(repo, "list")[1]
        out = lrun(repo, "show", "S-1")[1]
        assert "\nreason: pause: wait for data\n" in out, out
        assert "\nshown:" not in out, out
        assert f" lead claim session= (unclaimed from session {SA})\n" in out, out
        assert lrun(repo, "token", "--stages")[1] == "S-1 01 -\n"
        with env(CLAUDE_CODE_SESSION_ID=SB):
            assert start_lines(repo)[1:3] == [
                "stage: none claimed by this session",
                "S-1 unclaimed by aaaaaaaa: pause: wait for data; take it: rk "
                "stage-claim S-1",
            ]
        n = len(jl(repo))
        assert lrun(repo, "stage-unclaim", "S-1", "--note", "x") == (
            0, "S-1 is not claimed\n"
        )
        assert len(jl(repo)) == n
        assert raw_refused(repo, "stage-unclaim", "S-1") == (
            "error: stage-unclaim needs --note TEXT: why the stage is freed; it is "
            "added as a new line of the note and stored as the entry's reason\n"
        )
        assert lrun(repo, "add", "stage", "paper-z")[0] == 0  # S-2 planned
        assert raw_refused(repo, "stage-unclaim", "S-2", "--note", "x") == (
            "error: S-2 is planned: only an open stage is unclaimed\n"
        )
        with env(CLAUDE_CODE_SESSION_ID=SB):  # retaken by any session
            assert lrun(repo, "stage-claim", "S-1") == (
                0, "claimed S-1 for session bbbbbbbb\n"
            )
            assert not any("unclaimed by" in x for x in start_lines(repo))
        st = reading_mod.load(repo)["S-1"]
        assert (st.claim, st.unclaimed) == (SB, "")
        # blind9 3: the pause reason is shown only while the stage is unclaimed
        out = lrun(repo, "show", "S-1")[1]
        assert "\nreason:" not in out and "pause: wait for data" in out, out  # note
        with env(CLAUDE_CODE_SESSION_ID=SA):
            lrun(repo, "stage-unclaim", "S-1", "--note", "again")
        assert "\nreason: again\n" in lrun(repo, "show", "S-1")[1]


def test_stage_close_checks_again_under_the_lock() -> None:  # R5, DB-21
    """A HARD finding that appears after the pre-lock checks (another session
    moved the stage folder away) refuses the close inside the lock."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = staged_repo(root)  # S-1 01-paper-x, T-1, D-1
        lrun(repo, "close", "T-1", "--note", "ok")
        real: Callable[..., dict[str, Entry]] = writing_mod.append

        def racing(*args: object, **kw: object) -> dict[str, Entry]:
            (repo / "pm/stages/01-paper-x").rename(root / "moved")
            return real(*args, **kw)

        before: dict[str, bytes] = ledger_files(repo)
        writing_mod.append = racing
        try:
            code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        finally:
            writing_mod.append = real
        assert code == 1 and "HARD missing stage folder (1)" in out, out
        assert "error: stage-close S-1 refused: 1 HARD finding(s) above" in out, out
        assert ledger_files(repo) == before
        (root / "moved").rename(repo / "pm/stages/01-paper-x")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and out.startswith(CLOSED_D1), out


def test_doctor_done_stage_not_in_head() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        commit_all(repo)
        (repo / "pm/stages/01-paper-x/notes/n.md").write_text("x")
        lrun(repo, "close", "T-1", "--note", "ok")
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        lrun(repo, "add", "task", "later", "--note", "n")  # after the close
        code, out = doctor(repo)
        assert code == 0, out
        assert group(out, CHECKS.G_UNCOMMITTED) == [
            # the note and the LEDGER.md that stage-close wrote
            "S-1 01-paper-x: 2 ledger lines and 2 folder files not in HEAD"
        ], out
        commit_all(repo)
        assert group(doctor(repo)[1], CHECKS.G_UNCOMMITTED) == []


def test_reopen_stage() -> None:  # a stage closed too early
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))  # S-1 01-paper-x, T-1, D-1
        rec: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
        code, out = lrun(repo, "reopen", "S-1", "--note", "x")
        assert code == 1 and "cannot reopen S-1: it is open" in out, out
        lrun(repo, "close", "T-1", "--note", "ok")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        first: str = rec.read_text()
        lrun(repo, "add", "stage", "paper-y", "--open")  # S-2, same kind
        lrun(repo, "add", "decision", "ok2", "--owner", "user", "--link", "S-2")
        assert lrun(repo, "stage-close", "S-2", "--sign-off", "D-2")[0] == 0
        lrun(repo, "add", "stage", "software-z", "--open")  # S-3, other kind: no block
        commit_all(repo)
        code, out = lrun(repo, "reopen", "S-1", "--note", "closed too early")
        assert code == 0 and out == "reopened S-1: closed too early\n", out
        ev: dict[str, Any] = jl(repo)[-1]
        assert ev["who"] == "lead" and ev["f"]["reason"] == "closed too early", ev
        assert reading_mod.load(repo)["S-1"].status == "open"
        assert rec.read_text() == first  # left as it is until the next close
        assert lrun(repo, "reopen", "T-1", "--note", "more")[0] == 0  # check passes
        assert lrun(repo, "start", "T-1")[0] == 0
        assert lrun(repo, "add", "task", "u", "--note", "n", "--stage", "S-1")[0] == 0
        commit_all(repo)
        assert doctor(repo) == (0, "doctor: no findings\n")
        assert doctor(repo, "--stage", "S-1") == (0, "doctor S-1: no findings\n")
        lrun(repo, "close", "T-1", "--note", "ok")
        lrun(repo, "close", "T-2", "--note", "ok")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "D-1 was logged before S-1 was reopened" in out, out
        lrun(repo, "add", "decision", "ok3", "--owner", "user", "--link", "S-1",
             "--stage", "S-1")  # D-3
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-3")
        assert code == 0 and out == (
            "closed S-1: sign-off D-3\nwrote pm/stages/01-paper-x/LEDGER.md\n"
        ), out
        text: str = rec.read_text()
        assert text != first, text
        assert text == RECORD.render_stage_record(
            reading_mod.read_events(repo), "S-1", repo
        )
        assert "- T-2 task done (lead) u\n" in text and "- D-3 ok3" in text, text
        st: Any = reading_mod.load(repo)["S-1"]
        assert st.status == "done" and st.extra["reason"] == "closed"
        assert st.extra["signed_off"].split(", ")[-1] == "D-3", st
        assert st.links == ["D-1", "D-3"], st.links
        commit_all(repo)
        assert doctor(repo) == (0, "doctor: no findings\n")
        assert doctor(repo, "--stage", "S-1") == (0, "doctor S-1: no findings\n")


def test_add_stage_open_computes_nn() -> None:  # W1 T1, Q2, Q11, Q12
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "AGENTS.md").write_text("<!-- research-kit: 2026-01-01a -->\n")
        code, out = lrun(repo, "add", "stage", "paper-x", "--open")
        assert code == 0 and out == (
            "logged S-1: 01-paper-x\n"
            "folder pm/stages/01-paper-x/ (deliverables/ notes/ code/ chat/)\n"
        ), out
        evs: list[dict[str, Any]] = jl(repo)
        assert len(evs) == 1 and evs[0]["ev"] == "add", evs  # one add event (Q11)
        assert evs[0]["f"]["status"] == "open" and evs[0]["f"]["title"] == "01-paper-x"
        assert evs[0]["f"]["refs"] == ["pm/stages/01-paper-x/"], evs[0]
        assert evs[0]["rules"] == {"AGENTS.md": "2026-01-01a"}, evs[0]
        folder: Path = repo / "pm/stages/01-paper-x"
        assert sorted(p.name for p in folder.iterdir()) == sorted(ADD.STAGE_DIRS)
        out = lrun(repo, "add", "stage", "software-y", "--open")[1]
        assert out.startswith("logged S-2: 02-software-y\n"), out
        lrun(repo, "add", "stage", "07-paper-old", "--imported", "--source", "a:1")
        assert (
            stage_mod._max_nn(reading_mod.load(repo)) == 7
        )  # imported NN titles count (Q2)
        out = lrun(repo, "add", "stage", "experiment-z", "--open")[1]
        assert out.startswith("logged S-4: 08-experiment-z\n"), out
        lrun(repo, "add", "task", "o", "--imported", "--source", "a:2",
             "--legacy-id", "09")  # T-1: code 09 names an entry: skipped (Q12)
        out = lrun(repo, "add", "stage", "thesis-w", "--open")[1]
        assert out.startswith("logged S-5: 10-thesis-w\n"), out
        assert not (repo / "pm/stages/09-thesis-w").exists()
        lrun(repo, "add", "stage", "99-paper-old", "--imported", "--source", "a:3")
        assert stage_mod._max_nn(reading_mod.load(repo)) == 99
        out = lrun(repo, "add", "stage", "reverse-v", "--open")[1]
        assert out.startswith("logged S-7: 100-reverse-v\n"), out


# T3, D-29/D-33: receipt, P- folder, queue; red: STAGE_RE refuses `paper-scan`
def test_add_stage_plans() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "a.md").write_text("a")
        dirs: str = " ".join(f"{s}/" for s in ADD.STAGE_DIRS)
        assert CONST.STATUSES[-1] == "shelved" and "planned" in CONST.STATUSES
        assert stage_mod.queue_end(reading_mod.load(repo)) == "1"  # no stage yet
        code, out = lrun(repo, "add", "stage", "paper-scan")
        assert code == 0 and out == (
            "logged S-1: paper-scan (planned)\n"
            f"folder pm/stages/P-1-paper-scan/ ({dirs})\n"
        ), out
        folder: Path = repo / "pm/stages/P-1-paper-scan"
        assert sorted(p.name for p in folder.iterdir()) == sorted(ADD.STAGE_DIRS)
        st: Any = reading_mod.load(repo)
        assert st["S-1"].status == "planned" and st["S-1"].title == "paper-scan"
        assert st["S-1"].refs == ["pm/stages/P-1-paper-scan/"], st["S-1"].refs
        assert st["S-1"].extra["queue"] == "1", st["S-1"].extra
        assert not (repo / "pm/stages/paper-scan").exists()
        code, out = lrun(repo, "add", "stage", "software-y", "--ref", "a.md")
        assert code == 0 and out.splitlines()[0] == "logged S-2: software-y (planned)"
        assert out.splitlines()[1].startswith("folder pm/stages/P-2-software-y/ ("), out
        st = reading_mod.load(repo)
        assert st["S-2"].extra["queue"] == "2", st["S-2"].extra
        assert st["S-2"].refs == ["pm/stages/P-2-software-y/", "a.md"], st["S-2"].refs
        assert (repo / "pm/stages/P-2-software-y/notes").is_dir()
        assert stage_mod.queue_end(st) == "3"
        assert stage_mod.stage_dir(st["S-1"]) == "pm/stages/P-1-paper-scan/"
        code, out = lrun(repo, "add", "stage", "old", "--imported", "--source", "a:1")
        assert code == 0 and out == "logged S-3: old\n", out  # imported: as it was
        assert stage_mod.stage_dir(reading_mod.load(repo)["S-3"]) == "pm/stages/old/"
        assert not (repo / "pm/stages/old").exists()
        code, out = lrun(repo, "add", "stage", "paper-scan")  # a title names one
        assert code == 1 and "already names S-1" in out, out


def sign_off_close(repo: Path, sid: str) -> None:
    """Log a user decision linked to `sid`, then stage-close `sid` on it."""
    code, out = lrun(
        repo, "add", "decision", f"ok {sid}", "--owner", "user", "--link", sid
    )
    assert code == 0, out
    did: str = out.split()[1].rstrip(":")  # "logged D-1: ok S-1 (stage S-1)"
    code, out = lrun(repo, "stage-close", sid, "--sign-off", did)
    assert code == 0 and f"closed {sid}: sign-off {did}\n" in out, out


# T4, D-29/Q7: only a planned stage opens, no merge of folders; red: same
def test_stage_open_refusals() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        stages: Path = repo / "pm/stages"
        only: str = ": only a planned stage opens\n"

        def refuse(argv: list[str], *want: str) -> None:
            """Refused with code 1, `want` in the message, nothing changed."""
            before: dict[str, bytes | None] = snapshot(root)
            code, out = lrun(repo, *argv)
            assert code == 1 and all(w in out for w in want), (argv, out)
            assert snapshot(root) == before, argv

        for title in ("paper-a", "paper-b"):  # S-1, S-2
            assert lrun(repo, "add", "stage", title)[0] == 0
        assert lrun(repo, "stage-open", "S-1")[0] == 0  # 01-paper-a
        refuse(["stage-open", "S-1"], f"error: S-1 is open{only}")
        sign_off_close(repo, "S-1")
        refuse(["stage-open", "S-1"], f"error: S-1 is done{only}")
        code, out = lrun(
            repo, "add", "stage", "old3", "--imported", "--source", "a:1",
            "--status", "shelved",
        )  # fmt: skip
        assert code == 0 and out == "logged S-3: old3\n", out
        refuse(["stage-open", "S-3"], f"error: S-3 is shelved{only}")
        assert lrun(repo, "add", "task", "t", "--note", "n")[0] == 0  # T-1
        refuse(["stage-open", "T-1"], "error: T-1 is of type task, not a stage\n")
        (stages / "02-paper-b").mkdir()  # the NN S-2 would take exists: no merge
        refuse(
            ["stage-open", "S-2"],
            "error: cannot stage-open S-2: pm/stages/02-paper-b/ is there already; "
            "folders are not merged: move it away first\n",
        )
        (stages / "02-paper-b").rmdir()
        (stages / "P-2-paper-b/notes/a.md").write_text("a")
        assert lrun(
            repo, "add", "debt", "d", "--stage", "S-2",
            "--ref", "pm/stages/P-2-paper-b/notes/a.md",
        )[0] == 0  # fmt: skip
        (stages / "P-2-paper-b").rename(root / "moved")  # lost with a file in it
        refuse(
            ["stage-open", "S-2"],
            "error: cannot stage-open S-2: no folder pm/stages/P-2-paper-b/; "
            "restore it first\n",
        )
        (root / "moved").rename(stages / "P-2-paper-b")
        code, out = lrun(repo, "stage-open", "S-2")  # the refusals were all of it
        assert code == 0 and out.startswith("opened S-2: 02-paper-b\n"), out
        assert lrun(repo, "add", "stage", "paper-c")[0] == 0  # S-4
        shutil.rmtree(stages / "P-4-paper-c")  # empty, as a clone has it
        code, out = lrun(repo, "stage-rename", "S-4", "paper-d")
        assert code == 0 and "made anew" in out, out
        shutil.rmtree(stages / "P-4-paper-d")
        code, out = lrun(repo, "stage-open", "S-4")
        assert code == 0 and "made anew" in out, out
        assert (stages / "03-paper-d/notes").is_dir()


# T4, D-33 (rename undone on a failure BEFORE the ledger line is written; a
# failure after it: test_stage_open_failure_after_write); red: stage-open unknown
def test_stage_open_rolls_back_rename() -> None:
    with tempfile.TemporaryDirectory() as d:  # injected in fold (plan section 11)
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-scan")[0] == 0
        pdir: Path = repo / "pm/stages/P-1-paper-scan"
        (pdir / "notes/a.md").write_text("a")
        code, out = lrun(
            repo, "add", "debt", "d", "--stage", "S-1",
            "--ref", "pm/stages/P-1-paper-scan/notes/a.md",
        )  # fmt: skip
        assert code == 0, out
        before: dict[str, bytes | None] = snapshot(Path(d))
        real: Any = fold_mod.fold_as_given

        def fold_fails_after_rename(
            *args: object
        ) -> object:
            """append folds the new lines before it writes them; at that point the
            folder has been renamed: a failure after the rename, before the write."""
            if not pdir.exists():
                raise OSError(28, "injected: no space left on device")
            return real(*args)

        fold_mod.fold_as_given = fold_fails_after_rename
        try:
            code, out = lrun(repo, "stage-open", "S-1")
        finally:
            fold_mod.fold_as_given = real
        assert code == 1 and "no space left on device: nothing was written" in out, out
        assert snapshot(Path(d)) == before  # P folder and file back, ledger as was
        assert (pdir / "notes/a.md").read_text() == "a"
        assert not (repo / "pm/stages/01-paper-scan").exists()
        st: Any = reading_mod.load(repo)
        assert st["S-1"].status == "planned" and st["S-1"].title == "paper-scan"
        code, out = lrun(repo, "stage-open", "S-1")  # a retry works
        assert code == 0 and out.startswith("opened S-1: 01-paper-scan\n"), out
        lrun(repo, "add", "stage", "paper-two")  # S-2: fails after the ledger lines
        with mock.patch.object(status_file_mod, "write_status", _injected):
            lrun(repo, "stage-open", "S-2")
        assert (repo / "pm/stages/02-paper-two").is_dir()


def plan_stages(repo: Path, *titles: str) -> None:
    """Plan each `<kind>-<topic>` (T3 form); each add must succeed."""
    for t in titles:
        code, out = lrun(repo, "add", "stage", t)
        assert code == 0, (t, out)


def queue_ids(repo: Path) -> list[str]:
    return [e.id for e in stage_mod.plan_queue(reading_mod.load(repo))]


def queue_values(repo: Path) -> dict[str, str]:
    return {
        e.id: e.extra["queue"] for e in stage_mod.plan_queue(reading_mod.load(repo))
    }


def forecast_of(repo: Path) -> dict[str, str]:
    return stage_mod.plan_forecast(reading_mod.load(repo))


def lrun_exit(repo: Path, *argv: str) -> int:
    """Exit code of an argv that argparse or the handler may refuse: the
    SystemExit code of an argparse error (stderr swallowed), else the return."""
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            code, _ = lrun(repo, *argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1
    return code


def refused(repo: Path, *argv: str) -> str:
    """argv must be refused by the handler (code 1) and write nothing."""
    before: dict[str, bytes] = ledger_files(repo)
    code, out = lrun(repo, *argv)
    assert code == 1 and out.startswith("error: "), (argv, code, out)
    assert ledger_files(repo) == before, argv
    return out


def plan_row(eid: str, title: str, queue: str, status: str = "planned") -> str:
    """A hand-written stage add line carrying a queue value (no CLI needed)."""
    f: dict[str, object] = {
        "type": "stage", "title": title, "status": status, "owner": "lead",
        "stage": "", "note": "", "links": [], "refs": [], "queue": queue,
    }
    return json.dumps(session_mod.make_event("lead", "add", eid, f)) + "\n"


# T6 / D-27, plan 3.1; red: --before/--after, `queue`, plan_queue, queue_slot missing
def test_queue_append_and_moves() -> None:
    target: str = "; the target must be a planned stage\n"
    mover: str = ": --before/--after move a planned stage\n"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a", "paper-b", "paper-c")  # S-1 S-2 S-3
        st: dict[str, Any] = reading_mod.load(repo)
        assert [st[s].extra["queue"] for s in ("S-1", "S-2", "S-3")] == [
            "1", "2", "3",
        ]
        assert stage_mod.queue_slot(st, "S-2", None) == "3/2"  # midpoint of 1 and 2
        assert stage_mod.queue_slot(st, None, "S-1") == "3/2"
        assert stage_mod.queue_slot(st, None, "S-2") == "5/2"
        assert stage_mod.queue_slot(st, None, None) == "4"  # no place given: the end
        # insert: one add event carries the value, nobody else is touched
        n: int = len(jl(repo))
        code, out = lrun(repo, "add", "stage", "paper-d", "--before", "S-2")
        assert code == 0 and out.startswith("logged S-4: paper-d (planned)\n"), out
        assert len(jl(repo)) == n + 1
        ev: dict[str, Any] = jl(repo)[-1]
        assert ev["ev"] == "add" and ev["id"] == "S-4", ev
        assert ev["f"]["status"] == "planned" and ev["f"]["queue"] == "3/2", ev
        assert queue_ids(repo) == ["S-1", "S-4", "S-2", "S-3"]
        code, out = lrun(repo, "add", "stage", "paper-e", "--before", "S-2")
        assert code == 0, out  # S-2's neighbour is now S-4 (3/2): 2 and 3/2
        assert queue_values(repo)["S-5"] == "7/4"
        assert queue_ids(repo) == ["S-1", "S-4", "S-5", "S-2", "S-3"]
        # move: ONE set event holding only `queue`; no other value changes
        before: dict[str, str] = queue_values(repo)
        n = len(jl(repo))
        code, out = lrun(repo, "set", "S-3", "--after", "S-1")
        assert code == 0 and out == "updated S-3: queue\n", out
        assert len(jl(repo)) == n + 1
        ev = jl(repo)[-1]
        assert ev["ev"] == "set" and ev["id"] == "S-3", ev
        assert ev["f"] == {"queue": "5/4"}, ev  # midpoint of 1 and 3/2
        after: dict[str, str] = queue_values(repo)
        assert {k: v for k, v in after.items() if k != "S-3"} == {
            k: v for k, v in before.items() if k != "S-3"
        }, (before, after)
        assert queue_ids(repo) == ["S-1", "S-3", "S-4", "S-5", "S-2"]
        # to the end, to the front: X+1 after the last, X-1 before the first
        assert lrun(repo, "set", "S-1", "--after", "S-2")[0] == 0
        assert queue_values(repo)["S-1"] == "3"  # 2 + 1 (S-1 itself left out)
        assert queue_ids(repo) == ["S-3", "S-4", "S-5", "S-2", "S-1"]
        assert lrun(repo, "add", "stage", "paper-f", "--before", "S-3")[0] == 0
        assert lrun(repo, "add", "stage", "paper-g", "--after", "S-1")[0] == 0
        assert queue_values(repo)["S-6"] == "1/4"  # 5/4 - 1
        assert queue_values(repo)["S-7"] == "4"  # 3 + 1
        assert queue_ids(repo) == [
            "S-6", "S-3", "S-4", "S-5", "S-2", "S-1", "S-7",
        ]
        vals: dict[str, str] = queue_values(repo)
        assert len(set(vals.values())) == len(vals), vals  # all distinct
        # refusals: target or mover not planned; each writes nothing
        assert lrun(repo, "add", "stage", "software-o", "--open")[0] == 0  # S-8
        assert lrun(repo, "add", "task", "t", "--note", "n")[0] == 0  # T-1
        lrun(repo, "add", "stage", "05-paper-old", "--imported", "--source",
             "A:1", "--status", "shelved")  # S-9
        out = refused(repo, "add", "stage", "paper-x", "--before", "S-8")
        assert out == f"error: --before S-8: S-8 is open{target}", out
        out = refused(repo, "add", "stage", "paper-x", "--after", "S-9")
        assert out == f"error: --after S-9: S-9 is shelved{target}", out
        out = refused(repo, "add", "stage", "paper-x", "--before", "S-99")
        assert out == "error: no stage 'S-99'\n", out
        out = refused(repo, "add", "stage", "paper-x", "--before", "T-1")
        assert out == "error: T-1 is of type task, not a stage\n", out
        out = refused(repo, "set", "S-2", "--before", "S-8")
        assert out == f"error: --before S-8: S-8 is open{target}", out
        out = refused(repo, "set", "S-8", "--before", "S-2")  # mover open
        assert out == f"error: S-8 is open{mover}", out
        out = refused(repo, "set", "S-9", "--after", "S-2")  # mover shelved
        assert out == f"error: S-9 is shelved{mover}", out
        out = refused(repo, "set", "T-1", "--before", "S-2")  # mover a task
        assert out == f"error: T-1 is a task{mover}", out
        # --before/--after with --open: refused, no line, no folder
        stages: dict[str, bytes | None] = snapshot(repo / "pm" / "stages")
        n = len(jl(repo))
        for flag in ("--before", "--after"):
            code, out = lrun(repo, "add", "stage", "paper-x", "--open", flag, "S-2")
            assert code == 1 and out == (
                "error: --before/--after: only when a stage is planned (add stage "
                "<kind>-<topic>, without --open)\n"
            ), (flag, out)
        assert len(jl(repo)) == n and snapshot(repo / "pm" / "stages") == stages
        # --before with --after: mutually exclusive (argparse), add and set
        assert lrun_exit(
            repo, "add", "stage", "paper-x", "--before", "S-2", "--after", "S-3"
        ) == 2
        assert lrun_exit(repo, "set", "S-2", "--before", "S-3", "--after", "S-4") == 2
        assert len(jl(repo)) == n
    # numeric order, not string order: "10" sorts before "9" as text
    with tempfile.TemporaryDirectory() as d:
        repo = new_repo(Path(d))
        plan_stages(repo, *[f"paper-t{i:02d}" for i in range(1, 11)])
        assert reading_mod.load(repo)["S-10"].extra["queue"] == "10"
        assert queue_ids(repo) == [f"S-{i}" for i in range(1, 11)]
    # plan_queue: planned only, by Fraction(queue) then id; a shelved stage keeps a
    # stale value that is ignored
    with tempfile.TemporaryDirectory() as d:
        repo = new_repo(Path(d))
        put(repo, (
            plan_row("S-1", "paper-a", "1")
            + plan_row("S-2", "paper-b", "1")
            + plan_row("S-3", "paper-c", "1/2")
            + plan_row("S-4", "paper-d", "1/4", "shelved")
        ))
        assert queue_ids(repo) == ["S-3", "S-1", "S-2"]


# T6 / D-31, plan 3.2; red: `--follows` on a planned add unknown (SystemExit 2)
def test_forecast_follows() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # 01, S-1
        for title in ("software-y", "thesis-w"):  # S-2 S-3: follow-ups of S-1
            code, out = lrun(repo, "add", "stage", title, "--follows", "S-1")
            assert code == 0, out
        plan_stages(repo, "software-z")  # S-4, a plain planned stage
        st: dict[str, Any] = reading_mod.load(repo)
        assert st["S-2"].status == "planned" and st["S-2"].extra["follows"] == "S-1"
        assert st["S-3"].extra["follows"] == "S-1"
        assert "follows" not in st["S-4"].extra
        # a follow-up takes no place: S-4 is still the first plain planned stage
        assert forecast_of(repo) == {"S-2": "~01b", "S-3": "~01c", "S-4": "~02"}
        plan_stages(repo, "paper-q")  # S-5
        assert forecast_of(repo)["S-5"] == "~03"
        # S-3 opens as 01b (follows kept from plan time): S-2 moves to the next
        # free letter, the plain stages keep their numbers
        code, out = lrun(repo, "stage-open", "S-3")
        assert code == 0, out
        assert reading_mod.load(repo)["S-3"].title == "01b-thesis-w"
        assert forecast_of(repo) == {"S-2": "~01c", "S-4": "~02", "S-5": "~03"}
        # the target must be open or done
        n: int = len(jl(repo))
        out = refused(repo, "add", "stage", "paper-r", "--follows", "S-4")  # planned
        assert out == (
            "error: --follows S-4: S-4 (software-z) is planned and has no NN yet; "
            "follow an opened stage\n"
        ), out
        lrun(repo, "add", "stage", "05-paper-old", "--imported", "--source",
             "A:1", "--status", "shelved")  # S-6
        out = refused(repo, "add", "stage", "paper-r", "--follows", "S-6")  # shelved
        assert out == (
            "error: --follows S-6: S-6 (05-paper-old) is shelved; follow an open "
            "or done stage\n"
        ), out
        assert lrun(repo, "add", "task", "t", "--note", "n")[0] == 0  # T-1
        out = refused(repo, "add", "stage", "paper-r", "--follows", "T-1")
        assert out == "error: T-1 is of type task, not a stage\n", out
        out = refused(repo, "add", "stage", "paper-r", "--follows", "S-99")
        assert out == "error: no stage 'S-99'\n", out
        assert len(jl(repo)) == n + 2  # only the import row and T-1
    with tempfile.TemporaryDirectory() as d:  # a done target is fine
        repo = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")  # S-1
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and out.startswith("closed S-1"), out
        code, out = lrun(repo, "add", "stage", "software-y", "--follows", "S-1")
        assert code == 0, out
        assert reading_mod.load(repo)["S-2"].extra["follows"] == "S-1"
        assert forecast_of(repo) == {"S-2": "~01b"}


# T7 / D-28, D-34, lead Q4 Q5; red: `set --status` unknown (SystemExit 2)
def test_set_status_stage_transitions() -> None:
    table: str = (
        ": set --status takes planned -> shelved, shelved -> planned, planned "
        "or shelved -> dropped\n"
    )
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a", "paper-b", "paper-c")  # S-1 S-2 S-3
        assert lrun(repo, "add", "stage", "software-o", "--open")[0] == 0  # S-4
        assert lrun(repo, "add", "task", "t", "--note", "n")[0] == 0  # T-1, in S-4
        lrun(repo, "add", "stage", "05-paper-old", "--imported", "--source",
             "A:1", "--status", "shelved")  # S-5
        # planned -> shelved: the note is required and stored as `reason`
        out: str = refused(repo, "set", "S-1", "--status", "shelved")
        assert out == (
            "error: --status shelved needs --note: why (it is stored as the "
            "reason)\n"
        ), out
        why: str = "not now: waiting for data"
        code, out = lrun(repo, "set", "S-1", "--status", "shelved", "--note", why)
        assert code == 0 and out == "updated S-1: status, reason, note\n", out
        st: dict[str, Any] = reading_mod.load(repo)
        assert st["S-1"].status == "shelved" and st["S-1"].extra["reason"] == why
        ev: dict[str, Any] = jl(repo)[-1]
        assert ev["ev"] == "set" and ev["id"] == "S-1", ev
        assert ev["f"]["status"] == "shelved" and ev["f"]["reason"] == why, ev
        assert queue_ids(repo) == ["S-2", "S-3"]  # a shelved stage is out of it
        # no forecast for S-1; the base is 5 (the imported 05-paper-old counts)
        assert forecast_of(repo) == {"S-2": "~06", "S-3": "~07"}
        assert (repo / "pm/stages/P-1-paper-a").is_dir()  # folder untouched
        # shelved -> planned: no note, back at the queue end
        code, out = lrun(repo, "set", "S-1", "--status", "planned")
        assert code == 0 and out == "updated S-1: status, queue, reason\n", out
        assert reading_mod.load(repo)["S-1"].status == "planned"
        assert jl(repo)[-1]["f"]["status"] == "planned", jl(repo)[-1]
        assert jl(repo)[-1]["f"]["queue"] == "4", jl(repo)[-1]  # floor(max) + 1
        assert (
            reading_mod.load(repo)["S-1"].extra["reason"] == ""
        )  # the shelve's is cleared
        assert queue_ids(repo) == ["S-2", "S-3", "S-1"]
        assert forecast_of(repo) == {"S-2": "~06", "S-3": "~07", "S-1": "~08"}
        # the three refusals of the plan (text pinned), the S-n being the real id
        out = refused(repo, "set", "S-1", "--status", "open", "--note", "x")
        assert out == "error: --status open: only stage-open opens: rk stage-open S-1\n"
        for sid in ("S-1", "S-4"):
            out = refused(repo, "set", sid, "--status", "done", "--note", "x")
            assert out == (
                "error: --status done: a stage closes with its sign-off: use "
                f"stage-close {sid}\n"
            ), out
        for status in ("shelved", "planned", "dropped"):
            out = refused(repo, "set", "T-1", "--status", status, "--note", "x")
            assert out == (
                f"error: --status {status}: set gives a status to a stage only; "
                # R19 (T-82); names start, staged, land (DB-78)
                "for T-1 use start, staged, land, close, drop, shelve or reopen\n"
            ), out
        # imported shelved -> planned (Q5), and what the table does not list
        out = refused(repo, "set", "S-5", "--status", "planned")
        assert out == (
            "error: S-5 is imported: it has no P- folder and is not planned "
            "again; drop it or plan a new stage\n"
        ), out
        for status in ("shelved", "dropped", "planned"):  # an open stage
            out = refused(repo, "set", "S-4", "--status", status, "--note", "x")
            assert out == f"error: cannot set S-4 from open to {status}{table}", out
        # planned -> dropped: note required, stored as reason, folder stays
        refused(repo, "set", "S-2", "--status", "dropped")
        code, out = lrun(repo, "set", "S-2", "--status", "dropped", "--note", "no")
        assert code == 0, out
        st = reading_mod.load(repo)
        assert st["S-2"].status == "dropped" and st["S-2"].extra["reason"] == "no"
        assert queue_ids(repo) == ["S-3", "S-1"]
        assert forecast_of(repo) == {"S-3": "~06", "S-1": "~07"}
        assert (repo / "pm/stages/P-2-paper-b").is_dir()
        # shelved -> dropped: the new reason replaces the old
        code, out = lrun(repo, "set", "S-3", "--status", "shelved", "--note", "later")
        assert code == 0, out
        code, out = lrun(repo, "set", "S-3", "--status", "dropped", "--note", "never")
        assert code == 0, out
        assert reading_mod.load(repo)["S-3"].extra["reason"] == "never"
        code, out = lrun(repo, "set", "S-5", "--status", "dropped", "--note", "old")
        assert code == 0, out  # an imported shelved stage may be dropped
        assert reading_mod.load(repo)["S-5"].status == "dropped"
        # a dropped stage does not come back
        for status in ("planned", "shelved"):
            out = refused(repo, "set", "S-2", "--status", status, "--note", "x")
            assert out == f"error: cannot set S-2 from dropped to {status}{table}"
        # `nothing to set` names the new flags
        out = refused(repo, "set", "S-1")
        assert out == (
            "error: nothing to set (give --title, --owner, --label, --stage, "
            "--status, --note, --note-replace, --desc, --link, --link-drop, "
            "--commit, --commit-drop, --ref, "
            "--ref-drop, --before, --after, --pin, --no-pin, --milestone, --type; "
            "on a decision or a task --rests-on or --rests-on-drop; on a decision "
            "--then, --then-task, --because, --rejected or --carries-on; on a task "
            "--fixes or --fixes-drop; on a stage --correction)\n"
            # --desc: DB-89; --commit: T-422; --type: D-641; --correction: T-508
            # --commit-drop: T-555; --rests-on: T-826
            # --pin, --no-pin, --milestone: T-222; --then and the rest: D-636
        ), out


# T11, D-42: done stage needs --note; record rewritten; red: stage-rename unknown
def test_stage_rename_done() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # 01-paper-x
        old: str = "pm/stages/01-paper-x"
        new: str = "pm/stages/01-paper-y"
        (repo / old / "notes/a.md").write_text("a")
        code, out = lrun(
            repo, "add", "debt", "d", "--owner", "lead", "--ref", f"{old}/notes/a.md"
        )
        assert code == 0, out
        sign_off_close(repo, "S-1")
        before: dict[str, bytes | None] = snapshot(root)
        code, out = lrun(repo, "stage-rename", "S-1", "paper-y")
        assert code == 1 and out == (
            "error: S-1 is done: renaming a closed stage needs --note: why (text "
            "outside the ledger keeps the old path)\n"
        ), out  # a done stage: the cost is said
        assert snapshot(root) == before
        n: int = len(jl(repo))
        code, out = lrun(
            repo, "stage-rename", "S-1", "paper-y", "--note", "topic was wrong"
        )
        assert code == 0 and out.splitlines() == [
            "renamed S-1: 01-paper-x -> 01-paper-y",
            f"folder {old}/ -> {new}/",
            "refs: 2 rewritten",
            f"wrote {new}/LEDGER.md",
        ], out
        st: Any = reading_mod.load(repo)
        assert st["S-1"].status == "done" and st["S-1"].title == "01-paper-y"
        assert st["DB-1"].refs == [f"{new}/notes/a.md"]
        ev: dict[str, Any] = next(e for e in jl(repo)[n:] if e["id"] == "S-1")
        assert set(ev["f"]) == {"title"} and set(ev["more"]) == {"refs", "note"}, ev
        assert st["S-1"].note.endswith("\ntopic was wrong"), st["S-1"].note
        assert not (repo / old).exists() and (repo / new / "notes/a.md").is_file()
        rec: Path = repo / new / "LEDGER.md"
        text: str = rec.read_text()
        now: str = RECORD.render_stage_record(
            reading_mod.read_events(repo), "S-1", repo
        )
        assert text == now, text
        commit_all(repo)
        code, out = doctor(repo)
        assert code == 0 and "HARD" not in out, out
        stable: dict[str, bytes | None] = snapshot(root)
        code, out = lrun(repo, "stage-close", "S-1")  # the record is current
        assert code == 1 and "S-1 is done, not open" in out, out
        assert snapshot(root) == stable  # byte-stable: nothing rewritten
        # D-43: head and body as of the close, plus one line for the rename
        day: str = ev["ts"][:10]
        assert text.startswith(
            "# Ledger of stage S-1 01-paper-x (generated)\n"
            f"renamed to 01-paper-y on {day}\n\n"
        ), text
        assert text.count("renamed to") == 1, text
        # a second rename after the close: still one line, the last title
        code, out = lrun(repo, "stage-rename", "S-1", "paper-z", "--note", "again")
        assert code == 0, out
        evs2: list[dict[str, Any]] = [e for e in jl(repo) if e["id"] == "S-1"]
        last: str = evs2[-1]["ts"][:10]  # the date of the last title change
        rec = repo / "pm/stages/01-paper-z/LEDGER.md"
        text = rec.read_text()
        now: str = RECORD.render_stage_record(
            reading_mod.read_events(repo), "S-1", repo
        )
        assert text == now, text
        assert text.startswith(
            "# Ledger of stage S-1 01-paper-x (generated)\n"
            f"renamed to 01-paper-z on {last}\n\n"
        ), text
        assert text.count("renamed to") == 1, text
        commit_all(repo)
        code, out = doctor(repo)
        assert code == 0 and "HARD" not in out, out
        stable = snapshot(root)
        code, out = lrun(repo, "stage-close", "S-1")  # current: byte-stable
        assert code == 1 and "S-1 is done, not open" in out, out
        assert snapshot(root) == stable
        # a record written before the rename (no line) is not current: rewritten
        rec.write_text(text.replace(f"renamed to 01-paper-z on {last}\n", ""))
        code, out = lrun(repo, "stage-close", "S-1")
        assert code == 0 and "wrote pm/stages/01-paper-z/LEDGER.md" in out, out
        assert rec.read_text() == text


# W1 T10, DB-29 / spec "Done when" 4: the user's case end to end through the CLI
def test_db29_probe() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        p: str = "pm/stages/P-1-paper-scan"
        code, out = lrun(repo, "add", "stage", "paper-scan")  # S-1, planned
        assert code == 0 and out.startswith("logged S-1: paper-scan (planned)\n"), out
        (repo / p / "notes/a.md").write_text("a")
        code, out = lrun(repo, "add", "debt", "d", "--stage", "S-1", "--ref",
                         f"{p}/notes/a.md")  # DB-1, in the planned stage
        assert code == 0 and out == "logged DB-1: d (stage S-1)\n", out
        code, out = lrun(repo, "add", "task", "t", "--note", "n", "--stage", "S-1")
        assert code == 0 and out == "logged T-1: t (stage S-1)\n", out
        n: int = len(jl(repo))
        code, out = lrun(repo, "start", "T-1")  # not in a planned stage
        assert code == 1 and out == (
            "error: stage S-1 is planned: rk stage-open S-1 first\n"
        ), out
        assert len(jl(repo)) == n
        commit_all(repo)
        assert doctor(repo)[0] == 0
        code, out = lrun(repo, "add", "stage", "paper-draft", "--before", "S-1")
        assert code == 0 and out.startswith("logged S-2: paper-draft (planned)\n")
        assert queue_ids(repo) == ["S-2", "S-1"]
        assert forecast_of(repo) == {"S-2": "~01", "S-1": "~02"}
        n = len(jl(repo))
        code, out = lrun(repo, "add", "stage", "software-tool", "--open")  # between
        assert code == 0 and out.startswith("logged S-3: 01-software-tool\n"), out
        assert [(e["ev"], e["id"]) for e in jl(repo)[n:]] == [("add", "S-3")]
        assert forecast_of(repo) == {"S-2": "~02", "S-1": "~03"}  # shifted, unwritten
        commit_all(repo)
        assert doctor(repo)[0] == 0
        code, out = lrun(repo, "stage-open", "S-1")  # later: the next free NN
        assert code == 0 and out == (
            "opened S-1: 02-paper-scan\n"
            f"folder {p}/ -> pm/stages/02-paper-scan/\n"
            "refs: 2 rewritten\n"
        ), out
        st: Any = reading_mod.load(repo)
        assert (st["S-1"].status, st["S-1"].title) == ("open", "02-paper-scan")
        assert st["DB-1"].stage == "S-1" and st["T-1"].stage == "S-1"
        assert st["DB-1"].refs == ["pm/stages/02-paper-scan/notes/a.md"]
        assert (repo / "pm/stages/02-paper-scan/notes/a.md").read_text() == "a"
        assert not (repo / p).exists()
        assert forecast_of(repo) == {"S-2": "~03"}
        assert lrun(repo, "start", "T-1") == (0, "started T-1: t\n")
        commit_all(repo)
        code, out = doctor(repo)
        assert code == 0 and "HARD" not in out, out


def test_doctor_entries_without_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "before", "--note", "n")
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "add", "stage", "software-y", "--open")  # two open: no default stage
        lrun(repo, "add", "task", "inside", "--note", "n")
        lrun(repo, "add", "task", "staged", "--note", "n", "--stage", "S-1")
        lrun(repo, "add", "task", "imp", "--imported", "--source", "A:1")
        g: str = CHECKS.G_NOSTAGE
        assert g.endswith(" (set ID --stage S-n)"), g  # the heading names the fix
        both: list[str] = ["T-2 (S-2, S-1) inside"]  # two open: both, S-2 first
        assert group(doctor(repo)[1], g) == both
        assert group(doctor(repo, "--stage", "S-1")[1], g) == both
        assert group(doctor(repo, "--stage", "S-2")[1], g) == both
        late: str = CHECKS.G_LATE
        assert "(set ID --stage S-n;" in late, late
        assert group(doctor(repo)[1], late) == []
        lrun(repo, "set", "T-2", "--stage", "S-1")
        lrun(repo, "close", "T-2", "--note", "ok")
        lrun(repo, "close", "T-3", "--note", "ok")
        for k in (1, 2):
            lrun(repo, "add", "decision", f"ok{k}", "--owner", "user",
                 "--link", f"S-{k}", "--stage", f"S-{k}")
            lrun(repo, "stage-close", f"S-{k}", "--sign-off", f"D-{k}")
        lrun(repo, "add", "debt", "found late")  # no stage open: no stage
        lrun(repo, "add", "stage", "paper-z", "--open")
        lrun(repo, "add", "debt", "in S-3")  # the default stage again
        out: str = doctor(repo)[1]
        assert group(out, g) == [] and group(out, late) == [
            "DB-1 (after S-2) found late"
        ], out
        assert group(doctor(repo, "--stage", "S-2")[1], late) == [
            "DB-1 (after S-2) found late"
        ]


def test_core_values() -> None:
    """The three axes of the core AGENTS.md, "" for what the kit does not know."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        agents: Path = repo / "AGENTS.md"
        cfg: Path = repo / "pm/config.json"

        def app(*lines: str) -> None:
            agents.write_text(
                "Mode: light\nGit policy: integrator commits\n"  # not the appendix
                "## Project appendix (kept)\n\n" + "\n".join(lines) + "\n"
            )

        agents.unlink(missing_ok=True)
        assert RULES.core_values(repo) == {"git": "", "mode": "", "pm": "tracked"}
        for policy in ("user", "orchestrator", "integrator"):
            for mode in ("full", "light"):
                for pm in ("local", "tracked"):
                    app(f"Mode: {mode}", f"Git policy: {policy} commits")
                    cfg.write_text(json.dumps({"pm": pm}))
                    assert RULES.core_values(repo) == {
                        "git": policy, "mode": mode, "pm": pm
                    }, (policy, mode, pm)
        app("Mode:  full ", "Git policy: user commits (asked in May)", "Mode: light")
        assert RULES.appendix_values(agents.read_text()) == {
            "git": "user", "mode": "full"
        }
        app("Mode: heavy", "Git policy: users commits", "Git policy: user commits")
        cfg.write_text("{")
        assert RULES.core_values(repo) == {"git": "", "mode": "", "pm": ""}
        agents.write_text("Mode: full\nGit policy: user commits\n")  # no appendix
        assert RULES.appendix_values(agents.read_text()) == {"git": "", "mode": ""}


def test_light_mode_refuses_new_and_opened_stages() -> None:
    """Light mode has no stages: rk add stage (planned or --open) and rk stage-open
    refuse, name rk upgrade and leave ledger and folders alone. A stage from before
    stays readable and closes; imported history and an unknown mode pass."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        agents: Path = repo / "AGENTS.md"
        lrun(repo, "add", "stage", "paper-old", "--open")  # S-1, no mode line yet
        lrun(repo, "add", "stage", "paper-next")  # S-2, planned
        agents.write_text("## Project appendix\n\nMode: light\n")
        before: dict[str, bytes] = ledger_files(repo)
        folders: list[str] = sorted(p.name for p in (repo / "pm/stages").iterdir())
        for argv in (("add", "stage", "paper-x"), ("add", "stage", "paper-x", "--open"),
                     ("stage-open", "S-2")):
            code, out = lrun(repo, *argv)
            assert code == 1 and out.startswith("error: ") and "light mode" in out, out
            assert "rk upgrade" in out and out.count("\n") == 1, out
        assert ledger_files(repo) == before
        assert sorted(p.name for p in (repo / "pm/stages").iterdir()) == folders
        assert lrun(repo, "add", "task", "a", "--note", "n")[0] == 0
        lrun(repo, "close", "T-1", "--note", "ok")
        assert "paper-old" in lrun(repo, "show", "S-1")[1]
        assert lrun(repo, "add", "stage", "07-old", "--imported", "--source", "A.md:1",
                    "--status", "done", "--note", "n")[0] == 0
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0, out
        for n, mode in enumerate(("Mode: full", "Mode: heavy", "")):
            agents.write_text(f"## Project appendix\n\n{mode}\n")
            code, out = lrun(repo, "add", "stage", f"paper-y{n}")
            assert code == 0, (mode, out)
        assert lrun(repo, "stage-open", "S-2")[0] == 0


def test_stage_close_runs_stage_checks() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        (repo / "r.md").write_text("x")
        lrun(repo, "close", "T-1", "--note", "ok", "--ref", "r.md")
        lrun(repo, "add", "decision", "cut", "--owner", "lead")
        (repo / "r.md").rename(Path(d) / "moved.md")
        n: int = len(jl(repo))
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and group(out, "missing ref") == ["T-1 r.md"], out
        assert "stage-close S-1 refused: 1 HARD finding(s) above" in out, out
        assert "--ref-drop" in out and len(jl(repo)) == n, out
        lrun(repo, "set", "T-1", "--ref-drop", "r.md")
        folder: Path = repo / "pm/stages/01-paper-x"
        folder.rename(Path(d) / "moved")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "missing stage folder" in out, out
        assert len(jl(repo)) == n + 1, out
        (Path(d) / "moved").rename(folder)
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and CLOSED_D1 in out, out
        assert "SOFT decisions of the stage not owned by user" in out, out
        assert "D-2 (lead) cut" in out, out


def test_doctor_start() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        kit: str = f"kit {errors_mod.kit_version()}"
        bare: Path = root / "bare"  # no ledger anywhere above: kit line only
        bare.mkdir()
        cwd: Path = Path.cwd()
        buf: io.StringIO = io.StringIO()
        try:
            os.chdir(bare)
            with contextlib.redirect_stdout(buf), env(PATH=str(root / "nobin")):
                code: int = L.main(["doctor", "--start"])
        finally:
            os.chdir(cwd)
        assert code == 0 and buf.getvalue() == f"{kit}\n", buf.getvalue()
        repo: Path = new_repo(root)
        code, out = lrun(repo, "doctor", "--start")
        assert code == 0 and out == f"{kit}\n", out
        (repo / "AGENTS.md").write_text("<!-- research-kit: 2000-01-01a -->\n")
        (repo / "pm/kinds/paper.md").write_text(
            "<!-- research-kit-kind paper: 2000-01-01a -->\n"
        )
        append(repo, "{torn")  # no fold: still fine
        code, out = lrun(repo, "doctor", "--start")
        a_kit: str | None = RULES._line1_stamp(RULES.TEMPLATE_DIR / "AGENTS.md")
        p_kit: str | None = RULES._line1_stamp(RULES.TEMPLATE_DIR / "kinds/paper.md")
        assert code == 0 and out.splitlines() == [  # two behind: both shown
            kit,
            f"AGENTS.md 2000-01-01a, kit {a_kit}: run /rk-sync",
            f"pm/kinds/paper.md 2000-01-01a, kit {p_kit}: run /rk-sync",
        ], out
        for k in ("software", "thesis"):
            (repo / f"pm/kinds/{k}.md").write_text(
                f"<!-- research-kit-kind {k}: 2000-01-01a -->\n"
            )
        code, out = lrun(repo, "doctor", "--start")
        assert code == 0 and out.splitlines() == [  # more: still 3 lines (hook)
            kit,
            f"AGENTS.md 2000-01-01a, kit {a_kit}: run /rk-sync",
            "+3 more: rk doctor",
        ], out


# ---- reref, ref fixes in closed stages, compatibility (plan G1, G6, T5, T6) --


def reref_repo(root: Path) -> Path:
    """Refs into pm/waste/team/03b/ on an imported entry, a done task of a done
    stage, an open task of that done stage, and one ref with OLD in the middle."""
    repo: Path = new_repo(root)
    old: Path = repo / "pm/waste/team/03b"
    old.mkdir(parents=True)
    for name in ("a.md", "b.md", "c.md"):
        (old / name).write_text(name)
    (repo / "keep/pm/waste/team/03b").mkdir(parents=True)
    (repo / "keep/pm/waste/team/03b/a.md").write_text("x")
    lrun(repo, "add", "task", "imp", "--imported", "--source", "A:1",
         "--ref", "pm/waste/team/03b/a.md", "--status", "done")
    lrun(repo, "add", "stage", "paper-scan", "--open")
    lrun(repo, "add", "task", "done one", "--note", "n",
         "--ref", "pm/waste/team/03b/b.md", "--ref", "keep/pm/waste/team/03b/a.md")
    lrun(repo, "add", "debt", "open one", "--ref", "pm/waste/team/03b/c.md")
    lrun(repo, "close", "T-2", "--note", "ok")
    lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
    code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
    assert code == 0, out  # DB-1 stays open in the done stage
    return repo


def test_reref() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = reref_repo(Path(d))
        new: str = "pm/stages/01-paper-scan/notes/team/"
        n: int = len(jl(repo))
        code, out = lrun(repo, "reref", "pm/waste/team/03b/", new)
        assert code == 1 and "reref refused, nothing written: 3 new path" in out, out
        assert f"T-1 {new}a.md" in out and len(jl(repo)) == n, out
        (repo / new).mkdir(parents=True)
        for name in ("a.md", "b.md", "c.md"):
            (repo / "pm/waste/team/03b" / name).rename(repo / new / name)
        code, out = lrun(repo, "reref", "pm/waste/team/03b/", new, "--dry-run")
        assert code == 0 and out.endswith(
            "would change 3 refs of 3 entries (dry run, nothing written)\n"
        ), out
        assert len(jl(repo)) == n
        code, out = lrun(repo, "reref", "pm/waste/team/03b/", new)
        assert code == 0 and out.splitlines() == [
            f"T-1 pm/waste/team/03b/a.md -> {new}a.md",
            f"T-2 pm/waste/team/03b/b.md -> {new}b.md",
            f"DB-1 pm/waste/team/03b/c.md -> {new}c.md",
            "changed 3 refs of 3 entries",
        ], out
        evs: list[dict[str, Any]] = jl(repo)[n:]
        assert [(e["ev"], e["id"], list(e["more"])) for e in evs] == [
            ("set", "T-1", ["refs"]),
            ("set", "T-2", ["refs"]),
            ("set", "DB-1", ["refs"]),
        ], evs
        st: dict[str, Any] = reading_mod.load(repo)
        assert st["T-1"].refs == [f"{new}a.md"] and st["T-1"].status == "done"
        assert st["T-2"].refs == ["keep/pm/waste/team/03b/a.md", f"{new}b.md"]
        assert st["DB-1"].refs == [f"{new}c.md"] and st["DB-1"].status == "open"
        assert st["DB-1"].stage == "S-1"
        assert st["S-1"].status == "done"
        n = len(jl(repo))
        code, out = lrun(repo, "reref", "pm/waste/team/03b/", new)
        assert code == 0 and out == (
            "no ref starts with 'pm/waste/team/03b/'; nothing written\n"
        ), out
        assert len(jl(repo)) == n
        assert lrun(repo, "reref", "", new)[0] == 1
        (repo / new / "old").mkdir()
        for name in ("a.md", "b.md", "c.md"):
            (repo / new / name).rename(repo / new / "old" / name)
        assert lrun(repo, "reref", new, f"{new}old")[0] == 1
        assert lrun(repo, "reref", new[:-2], "pm/waste")[0] == 0  # "tea" is not "team"
        assert len(jl(repo)) == n


# A ledger as the previous released tool (0.1.8, commit 05bf026) wrote it: no
# kit / sid / rules keys. Add one such fixture per release (plan T6).
COMPAT_0_1_8: list[dict[str, object]] = [
    {"ts": "2026-11-13T12:00:00+01:00", "who": "lead", "ev": "add", "id": "S-1",
     "f": {"type": "stage", "title": "01-paper-old", "status": "done",
           "owner": "lead", "stage": "", "note": "", "links": [], "refs": [],
           "imported": True, "source": "TASKS.md:1"}},
    {"ts": "2026-11-13T12:00:01+01:00", "who": "lead", "ev": "add", "id": "H-1",
     "f": {"type": "handoff", "title": "moved handoff", "status": "open",
           "owner": "lead", "stage": "", "note": "",
           "links": [], "refs": ["pm/handoffs/open/gone.md"], "imported": True,
           "source": "handoffs.jsonl:1"}},
    {"ts": "2026-11-13T12:10:00+01:00", "who": "lead", "ev": "add", "id": "T-1",
     "f": {"type": "task", "title": "migration", "status": "open", "owner": "lead",
           "stage": "", "note": "", "links": [],
           "refs": ["pm/waste/team/run1/sr1-r1.md"]}},
    {"ts": "2026-11-13T14:00:00+01:00", "who": "lead", "ev": "add", "id": "S-2",
     "f": {"type": "stage", "title": "02-paper-new", "status": "open",
           "owner": "lead", "stage": "", "note": "", "links": [], "refs": []}},
    {"ts": "2026-11-13T14:01:00+01:00", "who": "lead", "ev": "add", "id": "T-2",
     "f": {"type": "task", "title": "scan", "status": "open", "owner": "sr1",
           "stage": "S-2", "note": "", "links": [], "refs": []}},
    {"ts": "2026-11-13T14:02:00+01:00", "who": "hook", "ev": "set", "id": "T-2",
     "f": {"status": "running"}},
    {"ts": "2026-11-13T15:00:00+01:00", "who": "lead", "ev": "set", "id": "T-2",
     "f": {"status": "done", "note": "ok", "refs": ["pm/waste/team/02/sr1-r1.md"]}},
    {"ts": "2026-11-13T16:00:00+01:00", "who": "lead", "ev": "add", "id": "D-1",
     "f": {"type": "decision", "title": "sign-off", "status": "done",
           "owner": "user", "stage": "S-2", "note": "", "links": ["S-2"],
           "refs": []}},
    {"ts": "2026-11-13T16:01:00+01:00", "who": "lead", "ev": "set", "id": "S-2",
     "f": {"status": "done", "note": "closed; sign-off D-1",
           "links": ["D-1"]}},
    {"ts": "2026-11-13T17:00:00+01:00", "who": "lead", "ev": "add", "id": "T-3",
     "f": {"type": "task", "title": "chat archive", "status": "done",
           "owner": "lead", "stage": "", "note": "", "links": [], "refs": []}},
]  # fmt: skip


def test_ref_forms() -> None:
    """crit6 m2, m4, m10: empty and ../ refs refused, DOI:/arXiv: pass, an old
    bad ref can still be dropped, long ref lines are clipped."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "t", "--note", "n")
        for bad in ("", "../x.md", "pm/../../x.md"):
            code, out = lrun(repo, "set", "T-1", "--ref", bad)
            assert code == 1 and ("empty" in out or "outside the repo" in out), out
        for ok in ("DOI:10.1/X", "arXiv:2401.00001", "doi:10.2/y"):
            assert lrun(repo, "set", "T-1", "--ref", ok)[0] == 0, ok
        # an old tool wrote ../
        ev: dict[str, object] = session_mod.make_event(
            "lead", "set", "T-1", {"refs": ["../old.md", "doi:10.2/y"]}
        )
        put(repo, json.dumps(ev) + "\n")
        code, out = lrun(repo, "set", "T-1", "--ref-drop", "../old.md")
        assert code == 0 and reading_mod.load(repo)["T-1"].refs == ["doi:10.2/y"], out
        long: str = "a" * 300 + ".md"
        put(repo, json.dumps(
            session_mod.make_event("lead", "set", "T-1", {"refs": [long]})
        ))
        line: str = group(doctor(repo)[1], "missing ref")[0]
        assert len(line) == CONST.TITLE_MAX and line.endswith("..."), line


# ---- follow-up round: clones, ref rules everywhere, worktrees (blind1 1-3) ----


def clone_of(repo: Path, dst: Path) -> Path:
    """`repo` committed (all files, its .gitignore applies) and cloned to `dst`."""
    commit_all(repo)
    git(repo, "clone", "-q", str(repo), str(dst))
    return dst


def test_doctor_in_fresh_clone() -> None:
    """blind1 1: a clone has no git-ignored files and no empty folders; refs
    there and such stage folders are SOFT. A ledger of the new kit and one of
    the previous release (0.1.8) both give 0 hard in the clone."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root / "a")
        (repo / ".gitignore").write_text("pm/waste/\npm/reviews/\npm/stages/*/chat/\n")
        lrun(repo, "add", "stage", "paper-goal", "--open")  # subfolders, no file
        chat: Path = repo / "pm/stages/01-paper-goal/chat/INDEX.md"
        chat.write_text("x")
        (repo / "pm/reviews").mkdir()
        (repo / "pm/reviews/crit.md").write_text("x")
        (repo / "kept.md").write_text("x")
        lrun(repo, "add", "task", "archive", "--note", "n", "--ref",
             "pm/stages/01-paper-goal/chat/INDEX.md", "--ref", "pm/reviews/crit.md",
             "--ref", "kept.md")
        code, out = doctor(repo)
        assert code == 0 and "HARD" not in out, out
        with env(**GIT_ENV):
            cl: Path = clone_of(repo, root / "clone")
        code, out = doctor(cl)
        assert code == 0 and "HARD" not in out, out
        assert group(out, CHECKS.G_IGNORED_GONE) == [
            "T-1 pm/stages/01-paper-goal/chat/INDEX.md", "T-1 pm/reviews/crit.md"
        ], out
        assert group(out, CHECKS.G_FOLDER_EMPTY) == [
            "S-1 pm/stages/01-paper-goal/"
        ], out
        (cl / "kept.md").rename(root / "moved.md")  # tracked, then gone: damage
        assert group(doctor(cl)[1], "missing ref") == ["T-1 kept.md"]
        old: Path = new_repo(root / "b")  # the previous release's ledger
        lines: list[dict[str, object]] = [*COMPAT_0_1_8, {
            "ts": "2026-11-13T18:00:00+01:00", "who": "lead", "ev": "add",
            "id": "S-3", "f": {"type": "stage", "title": "03-paper-empty",
                               "status": "open", "owner": "lead", "stage": "",
                               "note": "", "links": [], "refs": []}}, {
            "ts": "2026-11-13T18:01:00+01:00", "who": "lead", "ev": "add",
            "id": "T-4", "f": {"type": "task", "title": "chat archive",
                               "status": "done", "owner": "lead", "stage": "S-3",
                               "note": "", "links": [],
                               "refs": ["pm/stages/03-paper-empty/chat/INDEX.md"]}},
        ]  # fmt: skip
        put(old, "".join(json.dumps(e) + "\n" for e in lines))
        for rel in ("pm/waste/team/run1/sr1-r1.md", "pm/waste/team/02/sr1-r1.md",
                    "pm/stages/02-paper-new/notes/x.md",
                    "pm/stages/03-paper-empty/chat/INDEX.md"):
            (old / rel).parent.mkdir(parents=True, exist_ok=True)
            (old / rel).write_text("x")
        (old / ".gitignore").write_text("pm/waste/\npm/stages/*/chat/\n")
        assert doctor(old)[0] == 0
        with env(**GIT_ENV):
            ocl: Path = clone_of(old, root / "oclone")
        code, out = doctor(ocl)
        assert code == 0 and "HARD" not in out, out
        assert group(out, CHECKS.G_FOLDER_EMPTY) == [
            "S-3 pm/stages/03-paper-empty/"
        ], out
        tracked: Path = ocl / "pm/stages/02-paper-new"  # had a tracked file
        tracked.rename(root / "moved-stage")
        assert group(doctor(ocl)[1], "missing stage folder") == [
            "S-2 pm/stages/02-paper-new/"
        ]


def wt_hint(wt: Path, main: Path) -> str:
    """The worktree part of a --ref refusal (bughunt H1, M3)."""
    return (
        f"a ref is checked against the main checkout {main}, which holds the "
        f"ledger, not against the worktree {wt}: merge first, or give the path "
        "relative to the repo root once the file is there"
    )


# bughunt H1, M3: a worktree with no pm/ (pm local), nested in the repo
# (pm/worktrees/) or beside it; a ref is never stored as a path into it
def test_ref_into_a_linked_worktree() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        main: Path = new_repo(root)
        nest: Path = main / "pm" / "worktrees" / "wtn"
        side: Path = root / "wtb"
        for wt in (nest, side):
            wt.mkdir(parents=True)
            (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/{wt.name}\n")
            (wt / "only.md").write_text("x")
            (wt / "both.md").write_text("x")
        (main / "both.md").write_text("x")

        def at(cwd: Path, ref: str) -> tuple[int, str]:
            old: Path = Path.cwd()
            buf: io.StringIO = io.StringIO()
            try:
                os.chdir(cwd)
                with contextlib.redirect_stdout(buf):
                    code: int = L.main(["add", "debt", "x", "--desc", "d", "--ref",
                                        ref, "--repo", str(main)])
            finally:
                os.chdir(old)
            return code, buf.getvalue()

        for cwd, wt in ((main, nest), (nest, nest), (main, side), (side, side)):
            code, out = at(cwd, str(wt / "only.md"))  # absolute, only in the worktree
            here: str = "this" if cwd == wt else "the"
            assert code == 1 and out == (
                f"error: --ref only.md: exists in {here} worktree {wt} but not in the "
                f"main checkout; {wt_hint(wt, main)}\n"
            ), (cwd, out)
        for wt in (nest, side):  # relative, typed inside the worktree
            code, out = at(wt, "only.md")
            assert code == 1 and out == (
                f"error: --ref only.md: exists in this worktree {wt} but not in the "
                f"main checkout; {wt_hint(wt, main)}\n"
            ), out
            code, out = at(wt, "gone.md")
            assert code == 1 and out == (
                f"error: --ref gone.md: no such file or folder (relative to the repo "
                f"root {main}); write it first, or give a URL (://) or doi:...; "
                f"{wt_hint(wt, main)}\n"
            ), out
        assert jl(main) == []
        for cwd, wt in ((main, nest), (nest, nest), (main, side), (side, side)):
            assert at(cwd, str(wt / "both.md"))[0] == 0  # the main checkout has it
        assert [e["f"]["refs"] for e in jl(main)] == [["both.md"]] * 4


# ---- 0.2.1: receipts, status-word titles, stage record ----------------------


# T-222 stretch (CORE-L 2, QW-1): a decision that says it replaces one still in
# force gets one stderr note naming rk supersede; nothing is refused
def test_decision_that_says_it_replaces_one_in_force() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in ("old rule", "other rule", "gone rule"):  # D-1, D-2, D-3
            lrun(repo, "add", "decision", t, "--owner", "user")
        lrun(repo, "drop", "D-3", "--note", "x")
        code, out, err = raw_err(
            repo, "add", "decision", "new rule", "--owner", "user", "--desc",
            "This Supersedes D-1 and replaces D-3.", "--note", "overrides D-2",
            *FOLLOW,
        )
        assert code == 0 and out == (
            "logged D-4: new rule (no stage)\n  then: nothing: d\n"
        ), out
        assert err == (
            "note: D-4 says it replaces D-1, D-2, still in force: rk supersede "
            "D-<n> \"<title>\" --owner NAME --desc TEXT --then WHAT --because TEXT "
            "replaces one and marks it superseded\n"
        ), err
        assert reading_mod.load(repo)["D-1"].status == "done"  # nothing acted on
        code, out, err = raw_err(  # the one it supersedes is no longer in force
            repo, "supersede", "D-1", "rule v2", "--owner", "user", "--desc",
            "Replaces D-1.", *FOLLOW,
        )
        assert code == 0 and err == "", err
        code, out, err = raw_err(
            repo, "supersede", "D-5", "rule v3", "--owner", "user", "--desc",
            "Replaces D-5, also overrides D-2.", *FOLLOW,
        )
        assert code == 0 and err.startswith("note: D-6 says it replaces D-2, "), err
        for argv in (("add", "task", "t", "--note", "replaces D-2"),
                     ("add", "decision", "plain", "--owner", "user", *FOLLOW)):
            code, out, err = raw_err(repo, *argv, "--desc", "d")
            assert code == 0 and err == "", (argv, err)
        for title, lead in (("T-1 is broken", "T-1"), ("UTF-8: x", "")):
            err = raw_err(repo, "add", "debt", title, "--desc", "d")[2]
            assert (f"starts with {lead};" in err) == bool(lead), (title, err)


# D-244: a rule that is hidden by a wrong claim hurts more than one shown twice, so a
# quote, a denial, a condition or a question is no claim
def test_wording_in_doubt_claims_nothing() -> None:
    for text, said in (
        ("This replaces D-5.", ["D-5"]),
        ("Panels, replacing the rule of D-5 and D-12.", ["D-5", "D-12"]),
        ("Never push to main (overrides D-5)", ["D-5"]),  # a clause of its own
        ("No tabs. Supersedes D-5; may change.", ["D-5"]),
        ("This was replaced in practice by D-5.", []),  # names the newer one
        ("Replaces the tabs. D-5 stays.", []),
        ("It is not a rule that replaces D-5.", []),
        ("This doesn't count as replacing D-5.", []),
        ("Tabs return without replacing D-5.", []),
        ("Look whether this replaces D-5.", []),
        ("Tabs go if the panel replaces D-5.", []),
        ("Is this replacing D-5 for good?", []),
        ('The draft said "replaces D-5".', []),
        ("The note 'Done. This replaces D-5' was wrong.", []),
    ):
        assert wording_mod.says_replaces(text) == said, (
            text, wording_mod.says_replaces(text)
        )


def test_stage_close_writes_record() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")
        rec: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
        lrun(repo, "add", "task", "t", "--note", "n")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert not rec.exists()  # nothing but stage-close writes it
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 1
        assert not rec.exists()  # a refused close writes nothing
        lrun(repo, "close", "T-1", "--note", "ok")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and out == (
            "closed S-1: sign-off D-1\nwrote pm/stages/01-paper-x/LEDGER.md\n"
        ), out
        text: str = rec.read_text()
        assert text == RECORD.render_stage_record(
            reading_mod.read_events(repo), "S-1", repo
        )
        assert text.startswith("# Ledger of stage S-1 01-paper-x (generated)\n")
        assert "- T-1 task done (lead) t\n" in text and "### user\n- D-1 ok" in text
        assert not (rec.parent / "LEDGER.md.tmp").exists()
        lrun(repo, "add", "task", "later", "--note", "n")  # other commands: untouched
        lrun(repo, "set", "T-2", "--owner", "sr1")
        assert rec.read_text() == text


# ---- shelved: known, not planned now ----------------------------------------


def test_shelve_cycle() -> None:  # R1-R3, R8, R9, I1, I3
    assert CONST.STATUSES[-1] == "shelved" and CONST.OPEN_STATUSES == (
        "open", "running", "staged"
    )
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "notes").mkdir()
        (repo / "notes/a.md").write_text("x")
        lrun(repo, "add", "task", "a", "--note", "n")  # T-1
        lrun(repo, "add", "task", "b", "--note", "n")  # T-2
        lrun(repo, "add", "debt", "flaky test")  # DB-1
        lrun(repo, "add", "decision", "dd", "--owner", "user")  # D-1
        lrun(repo, "add", "stage", "paper-x", "--open")  # S-1
        # refusals: no note, a stage, a decision
        code, out = lrun(repo, "shelve", "T-1")
        assert code == 1 and out == (  # T-422: it says what the note is for
            "error: shelve needs --note TEXT: why it has this status now; it is "
            "added as a new line of the note and stored as the entry's reason\n"
        ), out
        code, out = lrun(repo, "shelve", "S-1", "--note", "x")
        assert code == 1 and out == "error: S-1 is a stage: use stage-close\n", out
        code, out = lrun(repo, "shelve", "D-1", "--note", "x")
        assert code == 1 and out == (
            "error: D-1 is a decision; decisions are in force when logged: "
            "supersede or drop\n"
        ), out
        assert "supersede or drop" in refused(repo, "start", "D-1")
        lrun(repo, "supersede", "D-1", "d2", "--owner", "user")  # D-2
        lrun(repo, "drop", "D-2", "--note", "x")
        lrun(repo, "add", "decision", "d3", "--owner", "user")  # D-3
        lrun(repo, "supersede", "D-3", "d4", "--owner", "user")  # D-4
        # neither works on a decision that is not in force: what does
        for i, way in (("D-1", "rk add decision"), ("D-2", "rk add decision"),
                       ("D-3", "D-4 stands in its place")):
            for argv in (["start", i], ["reopen", i, "--note", "x"],
                         ["set", i, "--pin"], ["supersede", i, "x", "--owner", "ann"]):
                assert way in refused(repo, *argv), (argv, way)
            assert lrun(repo, "set", i, "--no-pin")[0] == 0, i
        assert reading_mod.load(repo)["T-1"].status == "open"
        # the move: receipt (I3), event (I1)
        code, out = lrun(repo, "shelve", "T-1", "--note", "not now: no user need\nmore")
        assert code == 0 and out == (
            "shelved T-1: not now: no user need (no stage)\n"
        ), out
        ev: dict[str, Any] = jl(repo)[-1]
        assert ev["ev"] == "set" and ev["id"] == "T-1" and "kit" in ev, ev
        assert ev["f"] == {
            "status": "shelved",
            "reason": "not now: no user need\nmore",
            "desc": "d",  # DB-89: lrun adds --desc d to an ending command
        }, ev["f"]
        note: str = reading_mod.load(repo)["T-1"].note
        assert note == "n\nnot now: no user need\nmore", note
        # refs and links only when given
        code, out = lrun(repo, "shelve", "DB-1", "--note", "later", "--ref",
                         "notes/a.md", "--link", "T-2")
        assert code == 0 and out == "shelved DB-1: later (no stage)\n", out
        f: dict[str, Any] = jl(repo)[-1]["f"]
        assert set(f) == {"status", "reason", "desc"}, f
        more: dict[str, Any] = jl(repo)[-1]["more"]
        assert more == {"refs": ["notes/a.md"], "links": ["T-2"], "note": "later"}, more
        # out of shelved: only reopen and drop; the existing refusal texts
        for cmd, text in (
            ("shelve", "cannot shelve T-1: it is shelved"),
            ("close", "cannot close T-1: it is shelved"),
            ("start", "T-1 is shelved: use reopen first"),
        ):
            argv: list[str] = [cmd, "T-1"] + ([] if cmd == "start" else ["--note", "x"])
            code, out = lrun(repo, *argv)
            assert code == 1 and out == f"error: {text}\n", (cmd, out)
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-1\n")  # R8
        assert code == 2 and "T-1 is shelved" in out, out
        code, out = lrun(repo, "reopen", "T-1", "--note", "wanted again")
        assert code == 0 and out == "reopened T-1: wanted again (no stage)\n", out
        e: Any = reading_mod.load(repo)["T-1"]
        assert e.status == "open" and e.extra["reason"] == "wanted again", e
        lrun(repo, "shelve", "T-1", "--note", "again not now")
        code, out = lrun(repo, "drop", "T-1", "--note", "never")
        assert code == 0 and out == "dropped T-1: never (no stage)\n", out
        assert reading_mod.load(repo)["T-1"].extra["reason"] == "never"
        # only from open or running
        lrun(repo, "start", "T-2")
        assert lrun(repo, "shelve", "T-2", "--note", "from running")[0] == 0
        code, out = lrun(repo, "shelve", "T-1", "--note", "x")  # dropped
        assert code == 1 and out == "error: cannot shelve T-1: it is dropped\n", out
        lrun(repo, "reopen", "T-2", "--note", "r")
        lrun(repo, "close", "T-2", "--note", "d")
        code, out = lrun(repo, "shelve", "T-2", "--note", "x")  # done
        assert code == 1 and out == "error: cannot shelve T-2: it is done\n", out
        # add --status shelved: import only, no reason; import rows may carry it
        code, out = lrun(repo, "add", "task", "z", "--note", "n", "--status", "shelved")
        assert code == 1 and "--status shelved: only with --imported" in out, out
        code, out = lrun(repo, "add", "task", "z", "--imported", "--source", "A:1",
                         "--status", "shelved")
        assert code == 0, out
        assert "reason" not in reading_mod.load(repo)["T-3"].extra
        rows: Path = write_rows(
            Path(d), [{"type": "debt", "title": "old", "source": "B:2",
                       "status": "shelved"}]
        )
        code, out = lrun(repo, "import", str(rows))
        assert code == 0 and "shelved 1" in out, out
        assert reading_mod.load(repo)["DB-2"].status == "shelved"


def closed_stage_repo(root: Path) -> Path:
    """Stage S-1 (01-paper-x) with a user sign-off D-1, not yet closed."""
    repo: Path = new_repo(root)
    lrun(repo, "add", "stage", "paper-x", "--open")
    lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
    return repo


def test_stage_record_write_failure_and_regenerate() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = closed_stage_repo(Path(d))
        folder: Path = repo / "pm/stages/01-paper-x"
        real: Callable[..., None] = os.replace

        def deny(src: str | Path, dst: str | Path) -> None:
            if str(dst).endswith("LEDGER.md"):
                raise OSError(13, "denied")
            real(src, dst)

        MODEL_PLACE.os.replace = deny
        try:
            code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        finally:
            MODEL_PLACE.os.replace = real
        want: str = "pm/stages/01-paper-x/LEDGER.md could not be written: denied"
        assert code == 1 and want in out, out
        assert "rk stage-close S-1" in out, out  # says how to write it again
        assert reading_mod.load(repo)["S-1"].status == "done"  # the close line is there
        assert not (folder / "LEDGER.md").exists(), "no half record"
        assert not (folder / "LEDGER.md.tmp").exists(), "no tmp left behind"
        n: int = len(jl(repo))
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and out == (
            "S-1 is already closed; no ledger line written\n"
            "wrote pm/stages/01-paper-x/LEDGER.md\n"
        ), out
        assert len(jl(repo)) == n  # the record only, no ledger line
        text: str = (folder / "LEDGER.md").read_text()
        assert text == RECORD.render_stage_record(
            reading_mod.read_events(repo), "S-1", repo
        )
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "S-1 is done, not open" in out, out  # as before
        assert len(jl(repo)) == n and (folder / "LEDGER.md").read_text() == text
        assert lrun(repo, "reopen", "S-1", "--note", "more")[0] == 0
        lrun(repo, "add", "decision", "ok again", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")[0] == 0
        assert "## Reopened (1)" in (folder / "LEDGER.md").read_text()


def test_stage_record_not_over_a_hand_made_file() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = closed_stage_repo(Path(d))
        rec: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
        rec.write_text("my own notes\n")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "pm/stages/01-paper-x/LEDGER.md is there" in out, out
        assert "not overwritten" in out, out
        assert rec.read_text() == "my own notes\n"
        assert (
            reading_mod.load(repo)["S-1"].status == "done"
        )  # the close line is written
        n: int = len(jl(repo))
        code, out = lrun(repo, "stage-close", "S-1")  # still refused, still intact
        assert code == 1 and "not overwritten" in out, out
        assert rec.read_text() == "my own notes\n" and len(jl(repo)) == n
        if not stand.WINDOWS and os.geteuid() != 0:  # one rk may not read is no gap
            rec.chmod(0)
            code, out = lrun(repo, "stage-close", "S-1")
            rec.chmod(0o644)
            assert code == 1 and "Permission denied" in out, out
            assert rec.read_text() == "my own notes\n"
        rec.unlink()  # moved away: now it can be written
        code, out = lrun(repo, "stage-close", "S-1")
        assert code == 0 and out.endswith("wrote pm/stages/01-paper-x/LEDGER.md\n")
        head: str = "# Ledger of stage S-1 01-paper-x (generated)"
        assert rec.read_text().startswith(head)


# T8 / D-32, lead Q6 Q10; red: start succeeds in a planned stage today
def test_start_refused_in_planned_stage() -> None:
    planned: str = "stage S-1 is planned: rk stage-open S-1 first"
    shelved: str = (
        "stage S-1 is shelved: rk set S-1 --status planned, then rk stage-open S-1"
    )
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a")  # S-1
        for argv in (
            ("task", "t1", "--note", "n"),  # T-1
            ("task", "free", "--note", "n"),  # T-2: no stage (planned is no default)
            ("task", "t3", "--note", "n"),  # T-3
            ("task", "free2", "--note", "n"),  # T-4
            ("debt", "d"), ("fetch", "f"), ("deferred", "x"),  # DB-1 F-1 DF-1
        ):
            staged: bool = argv[1] not in ("free", "free2")
            extra: tuple[str, ...] = ("--stage", "S-1") if staged else ()
            code, out = lrun(repo, "add", *argv, *extra)
            assert code == 0, (argv, out)
        st: dict[str, Any] = reading_mod.load(repo)
        assert st["T-1"].stage == "S-1" and st["T-2"].stage == "", st
        # unit: the check raises the T8 sentence, or returns None
        try:
            core_stage.check_startable(st, st["T-1"])
            raise AssertionError("planned stage accepted")
        except errors_mod.LedgerError as err:
            assert str(err) == planned, str(err)
        assert core_stage.check_startable(st, st["T-2"]) is None
        # every type start accepts, exact error, ledger unchanged
        for eid in ("T-1", "DB-1", "F-1", "DF-1"):
            assert refused(repo, "start", eid) == f"error: {planned}\n", eid
        # brief-check: rc 2, nothing started, all or nothing
        raw: dict[str, bytes] = ledger_files(repo)
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-1\n")
        assert code == 2 and planned in out, out
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-4, T-1\n")
        assert code == 2 and planned in out, out
        assert ledger_files(repo) == raw
        assert reading_mod.load(repo)["T-4"].status == "open"
        # an unstaged task starts as before
        code, out = lrun(repo, "start", "T-2")
        assert code == 0 and out == "started T-2: free\n", out
        # shelved: the same, with its own sentence
        assert lrun(repo, "set", "S-1", "--status", "shelved", "--note", "r")[0] == 0
        for eid in ("T-1", "DB-1"):
            assert refused(repo, "start", eid) == f"error: {shelved}\n", eid
        raw = ledger_files(repo)
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-3\n")
        assert code == 2 and shelved in out, out
        assert ledger_files(repo) == raw
        st = reading_mod.load(repo)
        try:
            core_stage.check_startable(st, st["T-3"])
            raise AssertionError("shelved stage accepted")
        except errors_mod.LedgerError as err:
            assert str(err) == shelved, str(err)
        # after stage-open everything starts
        assert lrun(repo, "set", "S-1", "--status", "planned")[0] == 0
        assert lrun(repo, "stage-open", "S-1")[0] == 0
        st = reading_mod.load(repo)
        assert core_stage.check_startable(st, st["T-1"]) is None
        code, out = lrun(repo, "start", "T-1")
        assert code == 0 and out == "started T-1: t1\n", out
        assert lrun(repo, "start", "DB-1")[1] == "started DB-1: d\n"
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-3\n")
        assert code == 0 and out == "started T-3: t3\n", out
    with tempfile.TemporaryDirectory() as d:  # imported shelved: no way back, no advice
        repo = new_repo(Path(d))
        code, out = lrun(repo, "add", "stage", "05-paper-old", "--imported",
                         "--source", "A:1", "--status", "shelved")  # S-1
        assert code == 0, out
        code, out = lrun(repo, "add", "task", "old", "--imported", "--source",
                         "A:2", "--stage", "S-1")  # T-1
        assert code == 0, out
        assert refused(repo, "start", "T-1") == "error: stage S-1 is shelved\n"
        raw = ledger_files(repo)
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-1\n")
        assert code == 2 and "stage S-1 is shelved" in out, out
        assert "rk set S-1" not in out and ledger_files(repo) == raw


# T9 / D-35, plan 3.3, lead Q9; red: `planned_line` missing
def test_list_planned_line() -> None:
    exp: str = "planned 3: ~03 paper-scan, ~04 paper-draft, ~05 paper-review"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert stage_mod.planned_line(reading_mod.load(repo)) == ""
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1, 01
        assert lrun(repo, "add", "stage", "software-y", "--open")[0] == 0  # S-2, 02
        assert "planned" not in lrun(repo, "list")[1]  # none planned: no line
        plan_stages(repo, "paper-scan", "paper-draft", "paper-review")  # S-3 S-4 S-5
        assert stage_mod.planned_line(reading_mod.load(repo)) == exp
        lines: list[str] = lrun(repo, "list")[1].splitlines()
        assert lines[0].startswith("open 2 (running 0)"), lines  # planned not counted
        assert lines[1] == exp, lines  # line 2, right after the head line
        assert lines[2].startswith("S-1") and lines[3].startswith("S-2"), lines
        # only the unfiltered list carries it (Q9)
        for argv in (
            ("--type", "stage"), ("--owner", "lead"), ("--stage", "S-1"),
            ("--status", "planned"), ("--type", "task"),
        ):
            out: str = lrun(repo, "list", *argv)[1]
            body: list[str] = out.splitlines()[1:]  # line 1: the head (R13, T-82)
            assert not any(ln.startswith("planned ") for ln in body), argv
        # a planned follow-up counts and shows `~NNx`, in queue order
        assert lrun(repo, "add", "stage", "paper-fu", "--follows", "S-1")[0] == 0
        assert stage_mod.planned_line(reading_mod.load(repo)) == (
            "planned 4: ~03 paper-scan, ~04 paper-draft, ~05 paper-review, "
            "~01b paper-fu"
        )
        for sid in ("S-3", "S-4", "S-3", "S-4"):  # T-1 to T-4
            assert lrun(repo, "add", "task", "t", "--note", "n", "--stage", sid)[0] == 0
        # shelved or dropped stages are not planned
        for sid in ("S-3", "S-4", "S-5"):
            assert lrun(repo, "set", sid, "--status", "shelved", "--note", "x")[0] == 0
        out = lrun(repo, "list", "--status", "shelved", "--type", "task")[1]
        ids: list[str] = [ln.split()[0] for ln in out.splitlines()[1:]]
        assert ids == ["T-1", "T-3", "T-2", "T-4"], out  # stage by stage
        assert lrun(repo, "set", "S-6", "--status", "dropped", "--note", "x")[0] == 0
        assert stage_mod.planned_line(reading_mod.load(repo)) == ""
        assert not any(
            ln.startswith("planned ") for ln in lrun(repo, "list")[1].splitlines()
        )
    # a long queue: cut to LINE_MAX between items, ending `+k more`
    with tempfile.TemporaryDirectory() as d:
        repo = new_repo(Path(d))
        plan_stages(repo, *[f"paper-t{i:02d}" for i in range(1, 13)])  # S-1..S-12
        out = lrun(repo, "list")[1]
        assert all(len(ln) <= CONST.LINE_MAX for ln in out.splitlines()), out
        line: str = out.splitlines()[1]
        assert line.startswith("planned 12: ~01 paper-t01, ~02 paper-t02"), line
        more: str = ": rk list --status planned"  # R13 (T-82): the cut names the list
        assert line.endswith(more), line
        tail: list[str] = line[: -len(more)].split()[-2:]
        assert tail[1] == "more" and tail[0][1:].isdigit(), line  # "+k more"
        k: int = int(tail[0][1:])
        body: str = line.split(": ", 1)[1].rsplit("+", 1)[0].rstrip(", ")
        shown: list[str] = body.split(", ")
        assert shown == [f"~{i:02d} paper-t{i:02d}" for i in range(1, len(shown) + 1)]
        assert len(shown) >= 2 and len(shown) + k == 12, (shown, k)  # R13: longer cut


def _injected(*args: object, **kwargs: object) -> None:
    raise OSError(28, "injected: no space left on device")


# ---- staged (spec-staged-status, D-49 to D-51) --------------------------------


def work_repo(root: Path) -> Path:
    """Open stage S-1 (01-paper-x), T-1 running, DB-1 open, both in S-1."""
    repo: Path = new_repo(root)
    assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0
    add_bare(repo, "task", "run")  # DB-106: bare, as an old ledger's
    assert lrun(repo, "start", "T-1")[0] == 0
    add_bare(repo, "debt", "fix it", note="")
    return repo


# spec Landing: all, named, --stage, refusal, landed 0
def test_land() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))
        code, out = lrun(repo, "land", "--note", "nothing yet")
        assert code == 0 and out == "landed 0\n", out
        assert lrun(repo, "add", "debt", "d2")[0] == 0  # DB-2
        assert lrun(repo, "add", "stage", "software-y", "--open")[0] == 0  # S-2
        assert lrun(repo, "add", "debt", "d3", "--stage", "S-2")[0] == 0  # DB-3
        assert lrun(repo, "add", "debt", "d4", "--stage", "S-2")[0] == 0  # DB-4
        assert lrun(
            repo, "staged", "T-1", "DB-1", "DB-2", "DB-3", "DB-4", "--note", "w1"
        )[0] == 0
        # a named entry that is not staged refuses the whole call
        assert lrun(repo, "add", "debt", "d5")[0] == 0  # DB-5, open
        out: str = refused(repo, "land", "DB-1", "DB-5", "--note", "dev")
        assert out == "error: cannot land DB-5: it is open, not staged\n", out
        out = refused(repo, "land", "--stage", "S-2", "DB-1", "--note", "dev")
        assert out == "error: cannot land DB-1: it is in S-1, not S-2\n", out
        n: int = len(jl(repo))
        code, out = lrun(repo, "land", "DB-2", "DB-1", "--note", "on dev 1a2b")
        assert code == 0 and out == (
            "landed DB-2: on dev 1a2b (stage S-1)\n"
            "landed DB-1: on dev 1a2b (stage S-1)\n"
        ), out
        assert len(jl(repo)) == n + 2
        code, out = lrun(repo, "land", "--stage", "S-2", "--note", "on dev 3c4d")
        assert code == 0 and out == (
            "landed DB-3: on dev 3c4d (stage S-2)\n"
            "landed DB-4: on dev 3c4d (stage S-2)\n"
        ), out
        # D-240: no session, two stages open: a bare land is refused
        out = refused(repo, "land", "--note", "on dev 5e6f")
        assert out.startswith(BARE_LAND) and "staged: S-1: T-1;" in out, out
        code, out = lrun(repo, "land", "--stage", "S-1", "--note", "on dev 5e6f")
        assert code == 0 and out == "landed T-1: on dev 5e6f (stage S-1)\n", out
        st: Any = reading_mod.load(repo)
        assert [st[i].status for i in ("T-1", "DB-1", "DB-2", "DB-3", "DB-4")] == [
            "done"
        ] * 5
        assert st["DB-1"].extra["reason"] == "on dev 1a2b"
        assert st["DB-5"].status == "open"
        out = refused(repo, "land", "--note", "")
        assert out == (
            "error: land needs --note TEXT: where the work landed (the merge or "
            "fast-forward); it is added as a new line of the note and stored as the "
            "entry's reason\n"
        ), out


BARE_LAND: str = (
    "error: a bare land lands the staged entries of this session's stage only: "
)


# D-240 (bughunt H2): a bare land never lands another session's staged work
def test_bare_land_lands_only_the_sessions_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        with env(**{KIT_CONST.SID_ENV: "aaaaaaaa-1"}):
            assert lrun(repo, "add", "stage", "software-a", "--open")[0] == 0  # S-1
            assert lrun(repo, "add", "task", "a", "--note", "n")[0] == 0  # T-1, S-1
        with env(**{KIT_CONST.SID_ENV: "bbbbbbbb-2"}):
            assert lrun(repo, "add", "stage", "software-b", "--open")[0] == 0  # S-2
            assert lrun(repo, "add", "task", "b", "--note", "n")[0] == 0  # T-2, S-2
            assert lrun(repo, "add", "debt", "c")[0] == 0  # DB-1, S-2
        assert lrun(repo, "staged", "T-1", "T-2", "DB-1", "--note", "w")[0] == 0
        assert lrun(repo, "add", "stage", "paper-c", "--open")[0] == 0  # S-3
        assert lrun(repo, "add", "debt", "none", "--stage", "S-3")[0] == 0  # DB-2
        assert lrun(repo, "staged", "DB-2", "--note", "w")[0] == 0
        with env(**{KIT_CONST.SID_ENV: "aaaaaaaa-1"}):
            code, out = lrun(repo, "land", "--note", "merged a")
        assert code == 0 and out == "landed T-1: merged a (stage S-1)\n", out
        st: dict[str, Entry] = reading_mod.load(repo)
        assert [st[i].status for i in ("T-2", "DB-1", "DB-2")] == ["staged"] * 3
        # no claim, three stages open: refused, the staged ids listed per stage
        out = refused(repo, "land", "--note", "m")
        assert out == (
            f"{BARE_LAND}no session id ({CONST.SID_NAMES} unset) and 3 stages are "
            "open; "
            "staged: S-2: T-2, DB-1; S-3: DB-2; name them (rk land ID... --note T) "
            "or pass --stage S-<n>\n"
        ), out
        with env(**{KIT_CONST.SID_ENV: "cccccccc-3"}):  # a session that claims none
            out = refused(repo, "land", "--note", "m")
        assert out.startswith(f"{BARE_LAND}this session claims no stage and 3"), out
        # ids and --stage are unchanged
        code, out = lrun(repo, "land", "--stage", "S-3", "--note", "m3")
        assert code == 0 and out == "landed DB-2: m3 (stage S-3)\n", out
        with env(**{KIT_CONST.SID_ENV: "bbbbbbbb-2"}):
            code, out = lrun(repo, "land", "--note", "merged b")
        assert code == 0 and out == (
            "landed T-2: merged b (stage S-2)\nlanded DB-1: merged b (stage S-2)\n"
        ), out
        # nothing staged anywhere: landed 0, whatever the stages
        code, out = lrun(repo, "land", "--note", "m")
        assert code == 0 and out == "landed 0\n", out


NEED_CLOSE_DESC: str = (
    "needs --desc: full sentences for a human reader (what was done, why, which "
    "files in words); --note stays the agent trace"
)


# DB-92 (S-6 W1): close, drop, shelve, reopen take several ids; all or nothing
def test_multi_id_close_drop_shelve_reopen() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))  # S-1, T-1 running, DB-1 open
        for t in ("d2", "d3", "d4", "d5"):  # DB-2 .. DB-5
            add_bare(repo, "debt", t, note="")
        # close: every entry needs its own desc; the refusal names each one
        out: str = raw_refused(repo, "close", "T-1", "DB-1", "--note", "n")
        assert out == (
            f"error: close T-1 {NEED_CLOSE_DESC}\nerror: close DB-1 {NEED_CLOSE_DESC}\n"
        ), out
        out = raw_refused(repo, "close", "T-1", "DB-1", "--note", "n", "--desc", "x")
        assert out == (
            "error: --desc describes one entry: give one ID, and run the command "
            "once per ID\n"
        ), out
        out = raw_refused(
            repo, "close", "T-1", "DB-1", "--note", "n", "--commit", "abc1234"
        )
        assert out == (  # the entries' own refusals (no desc yet) are listed too
            "error: --commit names the work of one entry: give one ID, and run the "
            "command once per ID\n"
            f"error: close T-1 {NEED_CLOSE_DESC}\nerror: close DB-1 {NEED_CLOSE_DESC}\n"
        ), out
        for i in ("T-1", "DB-1"):
            assert lrun(repo, "set", i, "--desc", "own " + i)[0] == 0
        # one bad id refuses the whole call: one error line per bad id
        out = raw_refused(repo, "close", "T-1", "X-9", "DB-1", "T-99", "--note", "n")
        assert out == "error: no such entry X-9\nerror: no such entry T-99\n", out
        assert lrun(repo, "close", "DB-2", "--note", "n")[0] == 0
        out = raw_refused(repo, "close", "T-1", "DB-2", "S-1", "--note", "n")
        assert out == (
            "error: cannot close DB-2: it is done\n"
            "error: S-1 is a stage: use stage-close\n"
        ), out
        # one write, one receipt line each; a duplicate id (or its label) collapses
        assert lrun(repo, "set", "DB-1", "--label", "01/W1")[0] == 0
        n: int = len(jl(repo))
        code, out = lrun_raw(
            repo, "close", "T-1", "DB-1", "T-1", "01/W1", "--note", "on main"
        )
        assert code == 0 and out == (
            "closed T-1: on main (stage S-1) (done, not checked)\n"
            "closed DB-1: on main (stage S-1) (done, not checked)\n"
        ), out
        assert len(jl(repo)) == n + 2
        assert [reading_mod.load(repo)[i].status for i in ("T-1", "DB-1")] == [
            "done"
        ] * 2
        code, out = lrun_raw(repo, "reopen", "T-1", "DB-1", "--note", "again")
        assert code == 0 and out == (
            "reopened T-1: again (stage S-1)\nreopened DB-1: again (stage S-1)\n"
        ), out
        assert len(jl(repo)) == n + 4
        # a bad shared value is one line, not one per id
        out = raw_refused(repo, "close", "T-1", "DB-1", "--note", "n", "--link", "X-9")
        assert out == "error: --link X-9: no such entry X-9\n", out
        # shelve / drop: one shared --desc fills a missing one, an entry's own stays
        n = len(jl(repo))
        code, out, err = raw_err(
            repo, "shelve", "DB-3", "DB-1", "--note", "later", "--desc", "Shared."
        )
        assert code == 0 and out == (
            "shelved DB-3: later (stage S-1)\nshelved DB-1: later (stage S-1)\n"
        ), out
        assert err == "note: DB-1 keeps its desc; rk set DB-1 --desc replaces it\n"
        st: Any = reading_mod.load(repo)
        assert (st["DB-3"].desc, st["DB-1"].desc) == ("Shared.", "own DB-1")
        assert len(jl(repo)) == n + 2
        code, out, err = raw_err(  # the same text again: no note
            repo, "drop", "DB-3", "DB-4", "--note", "gone", "--desc", "Shared."
        )
        assert code == 0 and err == "" and out == (
            "dropped DB-3: gone (stage S-1)\ndropped DB-4: gone (stage S-1)\n"
        ), (out, err)
        assert len(jl(repo)) == n + 4
        st = reading_mod.load(repo)
        assert [st[i].status for i in ("DB-3", "DB-4")] == ["dropped"] * 2
        assert st["DB-4"].desc == "Shared."
        # one id: --desc replaces as before
        assert lrun_raw(repo, "drop", "DB-1", "--note", "x", "--desc", "New.")[0] == 0
        assert reading_mod.load(repo)["DB-1"].desc == "New."
        # shared --ref and --link reach every entry
        (repo / "notes.md").write_text("x")
        assert lrun(repo, "add", "debt", "d6", "--desc", "six")[0] == 0  # DB-6
        code, out = lrun_raw(
            repo, "shelve", "DB-5", "DB-6", "--note", "n", "--desc", "Five.",
            "--ref", "notes.md", "--link", "T-1",
        )  # fmt: skip
        assert code == 0, out
        st = reading_mod.load(repo)
        for i in ("DB-5", "DB-6"):
            assert st[i].refs == ["notes.md"] and st[i].links == ["T-1"], st[i]
        (repo / "b.md").write_text("x")  # they join those that are there
        lrun(repo, "drop", "DB-5", "--note", "n", "--ref", "b.md", "--link", "DB-6")
        e: Entry = reading_mod.load(repo)["DB-5"]
        assert (e.refs, e.links) == (["notes.md", "b.md"], ["T-1", "DB-6"]), e
    with tempfile.TemporaryDirectory() as d:  # reopen: several stages, one kind
        repo = new_repo(Path(d))
        for t in ("01-software-old", "02-software-older", "03-paper-old"):
            lrun(repo, "add", "stage", t, "--imported", "--status", "done",
                 "--source", "old.md:1")
            (repo / "pm/stages" / t).mkdir(parents=True)
        code, out = lrun_raw(repo, "reopen", "S-1", "S-3", "S-2", "--note", "x")
        assert code == 0 and out == (
            "reopened S-1: x\nreopened S-3: x\nreopened S-2: x\n"
        ), out


def json_out(repo: Path, *argv: str) -> dict[str, Any]:
    """stdout of a `--json` call: one line, one JSON object, ASCII only."""
    code, out = lrun_raw(repo, *argv, "--json")
    assert code == 0, out
    assert out.endswith("\n") and out.count("\n") == 1 and out.isascii(), out
    obj: dict[str, Any] = json.loads(out)
    assert isinstance(obj, dict) and list(obj) == ["entries"], out
    return obj


# DB-91 / R13 / JSON-OUT: `show` and `list` with --json
def test_show_list_json() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))  # S-1, T-1 running, DB-1 open
        title: str = "déjà \"vu\""
        assert lrun(repo, "add", "debt", title, "--desc", "x\ny")[0] == 0
        assert lrun(repo, "add", "stage", "paper-y")[0] == 0  # S-2 planned
        assert lrun(
            repo, "add", "task", "in planned", "--stage", "S-2", "--note", "n"
        )[0] == 0
        assert lrun(repo, "close", "DB-1", "--note", "n", "--desc", "done")[0] == 0
        for i in range(32):  # more than the default list limit
            assert lrun(repo, "add", "debt", f"bulk {i}", "--desc", "b")[0] == 0
        state: dict[str, Entry] = reading_mod.load(repo)
        keys: set[str] = {f.name for f in dataclasses.fields(MODEL_ENTRY.Entry)} | {"shown"}
        # show: argument order, every field, no history, shown = the shown status
        obj: dict[str, Any] = json_out(repo, "show", "DB-2", "T-1", "T-2")
        assert [e["id"] for e in obj["entries"]] == ["DB-2", "T-1", "T-2"]
        assert all(set(e) == keys for e in obj["entries"]), obj
        assert obj["entries"][0]["title"] == title
        assert obj["entries"][0]["desc"] == "x\ny"
        assert [e["shown"] for e in obj["entries"]] == ["open", "running", "planned"]
        assert obj["entries"][0] == {
            **dataclasses.asdict(state["DB-2"]), "shown": "open"
        }
        # an unknown id: no JSON, `error:` on stdout, exit 1 (as without --json)
        code, out = lrun_raw(repo, "show", "T-1", "X-9", "--json")
        assert code == 1 and out == "error: no such entry X-9\n", out
        # list: the same ids as the text list without a limit, for every option set
        for opts in ((), ("--all",), ("--status", "done"), ("--stage", "S-1"),
                     ("--type", "debt"), ("--owner", "lead"),
                     ("--status", "planned"), ("--type", "debt", "--all")):
            code, text = lrun_raw(repo, "list", *opts, "--limit", "0")
            want: list[str] = [
                ln.split()[0] for ln in text.splitlines()[1:]
                if ln.split() and ln.split()[0] in state
            ]
            got: list[dict[str, Any]] = json_out(repo, "list", *opts)["entries"]
            assert [e["id"] for e in got] == want, (opts, want, got)
            assert all(set(e) == keys for e in got)
        assert len(json_out(repo, "list")["entries"]) > VIEWS.LIST_LIMIT
        # an explicit --limit cuts, as for the text list
        got = json_out(repo, "list", "--limit", "3")["entries"]
        assert len(got) == 3, got
        # no entry: an empty list, still valid JSON
        with tempfile.TemporaryDirectory() as d2:
            assert json_out(new_repo(Path(d2)), "list")["entries"] == []


# spec "What staged counts as": not done for stage-close (text names rk land)
# and for the drop of a planned stage; no staging in a planned or shelved stage
def test_staged_blocks_and_guards() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))
        assert lrun(repo, "staged", "T-1", "--note", "w1")[0] == 0
        assert lrun(repo, "add", "decision", "sign-off", "--owner", "user")[0] == 0
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and (
            "T-1 staged: land the staged ones once merged (rk land T-<n>...), "
            "close, drop, shelve, re-stage"
        ) in out, out
        plan_stages(repo, "software-p")  # S-2
        assert lrun(repo, "add", "debt", "p", "--stage", "S-2")[0] == 0  # DB-2
        out = refused(repo, "staged", "DB-2", "--note", "w1")
        assert out == (  # R19 (T-82)
            "error: cannot stage DB-2: its stage S-2 is planned (work runs only in "
            "an open stage): rk stage-open S-2\n"
        ), out
        out = refused(repo, "set", "T-1", "--stage", "S-2")
        assert out.startswith("error: S-2 is planned: a staged task cannot go"), out
        # a staged entry in a planned stage (only by a hand edit) blocks its drop
        ev: dict[str, Any] = session_mod.make_event(
            "hand", "set", "T-1", {"stage": "S-2"}
        )
        put(repo, json.dumps(ev) + "\n")
        assert lrun(repo, "close", "DB-2", "--note", "x")[0] == 0
        out = refused(repo, "set", "S-2", "--status", "dropped", "--note", "no")
        assert out.startswith(  # R20 (T-82)
            "error: cannot drop S-2: entries of it are not closed: T-1;"
        ), out


# ---- shown status (D-56, spec-staged-status "Addition ... (D-56)") -----------


def shown_repo(root: Path) -> Path:
    """S-1 01-software-a open; planned queue S-3 paper-c, S-2 paper-b, S-4
    paper-d (follows S-1); DB-1 open in S-2; T-1, DB-2 open in S-3; DB-3 open in
    S-1 (the spec example)."""
    repo: Path = new_repo(root)
    for argv in (
        ("stage", "software-a", "--open"),
        ("stage", "paper-b"),
        ("stage", "paper-c", "--before", "S-2"),
        ("stage", "paper-d", "--follows", "S-1"),
        ("debt", "dd", "--stage", "S-2"),
        ("task", "tt", "--note", "n", "--stage", "S-3"),
        ("debt", "ee", "--stage", "S-3"),
        ("debt", "ff", "--stage", "S-1"),
    ):
        code, out = lrun(repo, "add", *argv)
        assert code == 0, (argv, out)
    return repo


# blind7 F1 (T-67): an entry shown planned or shelved is in exactly one
# STATUS.md section (planned: under its stage in `## Planned stages`; shelved:
# `## Shelved`) and in `rk list --all` with its shown status
def test_status_md_inherited_entries_findable() -> None:
    def where(text: str, i: str) -> list[str]:
        return [h for h, body in sections(text).items() if f"- {i} (" in body]

    with tempfile.TemporaryDirectory() as d:
        repo: Path = shown_repo(Path(d))
        text: str = (repo / CONST.STATUS_REL).read_text()
        for i in ("T-1", "DB-2", "DB-1"):
            assert where(text, i) == ["## Planned stages"], (i, text)
        block: list[str] = sections(text)["## Planned stages"].splitlines()
        k: int = block.index("- ~02 S-3 paper-c (entries: 2)")
        assert [ln.split()[1] for ln in block[k + 1:k + 3]] == ["T-1", "DB-2"]
        assert where(text, "DB-3") == ["## Open debt"], text
        assert lrun(repo, "set", "S-2", "--status", "shelved", "--note", "l")[0] == 0
        text = (repo / CONST.STATUS_REL).read_text()
        assert where(text, "DB-1") == ["## Shelved"], text
        assert where(text, "S-2") == ["## Shelved"], text
        rows: dict[str, str] = {
            ln.split()[0]: ln.split()[1]
            for ln in lrun(repo, "list", "--all")[1].splitlines()[2:]
        }
        assert (rows["DB-1"], rows["T-1"], rows["DB-3"]) == (
            "shelved", "planned", "open"
        ), rows


# ---- local-only mode (S-4, design-local-only-mode R2 to R7; W1: red first) ---
# `pm` = "local" in pm/config.json: doctor, doctor --start and stage-close skip
# the git checks on pm/. Texts are those of design I5; the broken-config texts
# those of I2.

LOCAL_NOTICE: str = "pm: local only (pm/config.json): git checks on pm/ skipped"
BROKEN_CONFIGS: list[tuple[str, str]] = [  # (file text, <what> of I2)
    ("[1]\n", "not a JSON object"),
    ("{torn", "not a JSON object"),
    ('{"pm": "x"}', '"pm" must be "local" or "tracked"'),
    ('{"pm": 1}', '"pm" must be "local" or "tracked"'),
]


def make_local(repo: Path, text: str = '{"pm": "local"}\n') -> None:
    """Write pm/config.json (default: the local declaration)."""
    (repo / "pm/config.json").write_text(text)


def done_uncommitted(root: Path) -> Path:
    """Committed repo, then stage S-1 closed: its close is not in HEAD."""
    repo: Path = staged_repo(root)
    commit_all(repo)
    (repo / "pm/stages/01-paper-x/notes/n.md").write_text("x")
    assert lrun(repo, "close", "T-1", "--note", "ok")[0] == 0
    code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
    assert code == 0, out
    return repo


def committed_refs_repo(root: Path, rels: list[str], ignore: str) -> Path:
    """staged_repo whose T-1 has the files `rels` as refs; `ignore` is the
    .gitignore; committed before the refs are set."""
    repo: Path = staged_repo(root)
    for rel in rels:
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("x")
    (repo / ".gitignore").write_text(ignore)
    commit_all(repo)
    refs: list[str] = [x for rel in rels for x in ("--ref", rel)]
    code, out = lrun(repo, "set", "T-1", *refs)
    assert code == 0, out
    return repo


IGNORE_ALL: str = "build/\npm/waste/\npm/scratch/\npm/stages/*/chat/\n"


# R5 table row "ref to a git-ignored file that is not here": under pm/ (chat/
# refs included) a HARD missing ref instead; outside pm/ as in 0.2.5
def test_local_doctor_missing_ref_under_pm_is_hard() -> None:
    with tempfile.TemporaryDirectory() as d:
        rels: list[str] = [
            "pm/scratch/x.md", "pm/stages/01-paper-x/chat/INDEX.md",
            "build/out.md",
        ]
        repo: Path = committed_refs_repo(Path(d), rels, IGNORE_ALL)
        for rel in rels:
            (repo / rel).unlink()
        code, out = doctor(repo)  # tracked: all three SOFT
        assert code == 0 and group(out, CHECKS.G_REF) == [], out
        assert group(out, CHECKS.G_IGNORED_GONE) == [f"T-1 {r}" for r in rels], out
        make_local(repo)
        code, out = doctor(repo)
        assert out.splitlines()[0] == LOCAL_NOTICE, out
        assert code == 1, out
        assert group(out, CHECKS.G_REF) == [f"T-1 {r}" for r in rels[:2]], out
        assert group(out, CHECKS.G_IGNORED_GONE) == ["T-1 build/out.md"], out
        assert "HARD missing ref (2)" in out, out


# R5: the count line counts the findings printed, not the skipped ones
def test_local_doctor_count_line_counts_printed() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        commit_all(repo)
        waste: Path = repo / "pm/waste/team/w.md"
        waste.parent.mkdir(parents=True)
        waste.write_text("x")
        assert lrun(repo, "set", "T-1", "--ref", "pm/waste/team/w.md")[0] == 0
        (repo / "pm/stages/01-paper-x/notes/n.md").write_text("x")
        assert lrun(repo, "close", "T-1", "--note", "ok")[0] == 0
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        waste.unlink()
        code, out = doctor(repo)  # tracked: the waste row, the stage and the new lines
        assert code == 0 and out.endswith("doctor: 0 hard, 3 soft\n"), out
        make_local(repo)
        code, out = doctor(repo)
        assert code == 0 and out.splitlines()[0] == LOCAL_NOTICE, out
        assert out.endswith("doctor: 0 hard, 1 soft\n"), out


# R4 + I5c: broken config: doctor lists HARD `pm/config.json does not parse`,
# exits 1 and checks the repo as tracked (no notice; the git groups run)
def test_local_broken_config_doctor() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = done_uncommitted(Path(d))
        assert group(doctor(repo)[1], CHECKS.G_UNCOMMITTED) != []  # tracked
        for text, what in BROKEN_CONFIGS:
            make_local(repo, text)
            code, out = doctor(repo)
            assert code == 1, (text, out)
            assert out.startswith("HARD pm/config.json does not parse (1)\n"), out
            assert group(out, "pm/config.json does not parse") == [what], out
            assert LOCAL_NOTICE not in out, out
            assert group(out, CHECKS.G_UNCOMMITTED) != [], out  # as tracked


# ---- debt batch (S-4, design-debt-batch R3 to R25; T-82: red first) ----------
# Texts are those of the R lines and INTERFACES I1, I2 of that design.


def spec_line(sid: str, title: str, code: str) -> str:
    """I1: the start line of an open stage without its `<code>/SPEC` decision."""
    return (
        f"spec: {sid} {title} has no user decision labelled {code}/SPEC "
        "(AGENTS.md 3.3)"
    )


def start_lines(repo: Path) -> list[str]:
    code, out = lrun(repo, "doctor", "--start")
    assert code == 0, out
    return out.splitlines()


# R3 (I1, I2): one `spec:` line per open stage that has no user decision labelled
# `<stage code>/SPEC`, after the kit part
def test_spec_start_line() -> None:
    kit: str = f"kit {errors_mod.kit_version()}"
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root / "a")
        assert lrun(repo, "add", "stage", "software-x", "--open")[0] == 0  # S-1
        want: str = spec_line("S-1", "01-software-x", "01")
        assert start_lines(repo) == [kit, want], start_lines(repo)
        add: list[str] = ["add", "decision", "spec approved"]
        assert lrun(repo, *add, "--owner", "user", "--label", "01/SPEC")[0] == 0
        assert start_lines(repo) == [kit]  # the decision is there: no line
        # each of these leaves the line: not the user's, dropped, another stage's
        for name, owner, label, drop in (
            ("b", "lead", "01/SPEC", False),
            ("c", "user", "01/SPEC", True),
            ("e", "user", "02/SPEC", False),
        ):
            other: Path = new_repo(root / name)
            assert lrun(other, "add", "stage", "software-x", "--open")[0] == 0
            assert lrun(other, *add, "--owner", owner, "--label", label)[0] == 0
            if drop:
                assert lrun(other, "drop", "D-1", "--note", "withdrawn")[0] == 0
            assert start_lines(other) == [kit, want], name
        # two open stages: one line each, in ledger order; a decision clears its own
        two: Path = new_repo(root / "two")
        assert lrun(two, "add", "stage", "software-x", "--open")[0] == 0  # S-1
        assert lrun(two, "add", "stage", "paper-y", "--open")[0] == 0  # S-2
        l2: str = spec_line("S-2", "02-paper-y", "02")
        assert start_lines(two) == [kit, want, l2]
        assert lrun(two, *add, "--owner", "user", "--label", "01/SPEC")[0] == 0
        assert start_lines(two) == [kit, l2]
        assert lrun(two, *add, "--owner", "user", "--label", "02/SPEC")[0] == 0
        assert start_lines(two) == [kit]
        # light mode with an old open stage: its AGENTS.md has no section 3.3
        old: Path = new_repo(root / "old")
        assert lrun(old, "add", "stage", "software-x", "--open")[0] == 0
        for mode, lines in (("full", [want]), ("light", []), ("odd", [want])):
            (old / "AGENTS.md").write_text(f"## Project appendix\n\nMode: {mode}\n")
            got: list[str] = [x for x in start_lines(old) if x.startswith("spec: ")]
            assert got == lines, (mode, got)


def test_reopen_a_running_task() -> None:  # DB-127, D-234
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "task", "job", "--note", "n")[0] == 0  # T-1
        assert lrun(repo, "add", "task", "idle", "--note", "n")[0] == 0  # T-2
        assert lrun(repo, "start", "T-1")[0] == 0
        started: str = reading_mod.load(repo)["T-1"].started
        assert started and reading_mod.load(repo)["T-1"].status == "running"
        code, out = lrun(repo, "reopen", "T-1", "--note", "blocked by X")
        assert code == 0 and out == "reopened T-1: blocked by X (no stage)\n", out
        t1: Entry = reading_mod.load(repo)["T-1"]
        assert (t1.status, t1.started) == ("open", started), t1  # the stamp stays
        assert t1.extra["reason"] == "blocked by X", t1.extra
        ev: dict[str, Any] = jl(repo)[-1]
        assert (ev["ev"], ev["id"], ev["f"]["status"]) == ("set", "T-1", "open"), ev
        assert "set status=open" in lrun(repo, "show", "T-1")[1]  # in the history
        # it can start again
        assert lrun(repo, "start", "T-1")[1] == "started T-1: job\n"
        assert reading_mod.load(repo)["T-1"].status == "running"
        # several ids: a running and a closed one reopen together
        assert lrun(repo, "start", "T-2")[0] == 0
        assert lrun(repo, "close", "T-2", "--note", "ok")[0] == 0
        code, out = lrun(repo, "reopen", "T-1", "T-2", "--note", "again")
        assert code == 0 and out == (
            "reopened T-1: again (no stage)\nreopened T-2: again (no stage)\n"
        ), out
        # unchanged: an open entry still refuses, and so does a missing note
        assert refused(repo, "reopen", "T-1", "--note", "x") == (
            "error: cannot reopen T-1: it is open\n"
        )
        assert lrun(repo, "start", "T-1")[0] == 0
        assert refused(repo, "reopen", "T-1").startswith("error: ")
        assert reading_mod.load(repo)["T-1"].status == "running"
        # the hint of `set --status` names a command that works for it now
        out = refused(repo, "set", "T-1", "--status", "open", "--note", "x")
        assert "use start, staged, land, close, drop, shelve or reopen" in out, out
        assert lrun(repo, "reopen", "T-1", "--note", "x")[0] == 0


# R17: close, drop, shelve on a shelved stage name the command that does it
def test_close_drop_shelve_on_shelved_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a", "software-b")  # S-1, S-2
        assert lrun(repo, "set", "S-2", "--status", "shelved", "--note", "l")[0] == 0
        for cmd in ("close", "drop", "shelve"):
            out: str = refused(repo, cmd, "S-2", "--note", "x")
            assert out == (
                "error: S-2 is a shelved stage: use rk set S-2 --status dropped "
                "--note ... (or --status planned)\n"
            ), out
        for argv in (("start",), ("staged", "--note", "x")):
            out = refused(repo, argv[0], "S-1", *argv[1:])
            assert "rk stage-open S-1" in out, (argv, out)
            assert "--status planned, then rk stage-open S-2" in refused(
                repo, argv[0], "S-2", *argv[1:]), argv
        out = refused(repo, "close", "S-1", "--note", "x")  # planned: as before
        assert out == (
            "error: S-1 is a planned stage: use rk set S-1 --status shelved|dropped "
            "--note ...\n"
        ), out


# ---- T-178: DB-111 F3, F6, F7 and DB-113 F1 (claimed stage display, ignored claim)


# ---- DB-106 (R14, D-162): add and supersede need --desc, imports exempt -----


def test_add_requires_desc_every_type() -> None:  # but an event (D-641)
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for typ in [t for t in CONST.BUILTIN_TYPES if t != "event"]:
            argv: list[str] = ["add", typ, f"{typ} title", "--owner", "ann",
                               "--note", "n"]
            before: dict[str, bytes] = ledger_files(repo)
            code, out, err = raw_err(repo, *argv)
            assert code == 1 and "--desc" in out, (typ, code, out, err)
            assert ledger_files(repo) == before, typ
            for bad in ("", "  "):  # empty or blank is missing
                code, out, err = raw_err(repo, *argv, "--desc", bad)
                assert code == 1 and "--desc" in out, (typ, bad, code, out)
            assert ledger_files(repo) == before, typ
        code, out, err = raw_err(
            repo, "add", "task", "t", "--note", "n", "--desc", "Why and what."
        )
        assert code == 0 and reading_mod.load(repo)["T-1"].desc == "Why and what.", (
            out,
            err,
        )


# a fault of rk add: an option, its value (None: left out), words of its refusal
Fault = tuple[str, "str | None", str]
# ---- teardown (T-303, arch2-r1 I1, R1-R7, D-335..D-338) ---------------------

RUN_TAIL: str = " --run   (the user is asked once)"


def td_repo(root: Path) -> Path:
    """A git repo on base `main` (pm/config.json has none: main) with stage S-1
    and open tasks T-1 to T-4; worktrees, waste folders and .venv ignored."""
    repo: Path = new_repo(root)
    git(repo, "init", "-q", "-b", "main")
    (repo / ".gitignore").write_text("pm/worktrees/\npm/waste/\nWASTE/\n.venv/\n")
    lrun(repo, "add", "stage", "software-x", "--open")
    for t in ("a", "b", "c", "d"):
        lrun(repo, "add", "task", t, "--note", "n")
    commit_all(repo)
    return repo


def td_branch(repo: Path, name: str, wt: bool = True, ahead: bool = False) -> Path:
    """Branch `name` from main; `wt`: checked out in pm/worktrees/<name, / as ->;
    `ahead` (needs `wt`): one commit that is not on main. The worktree path."""
    path: Path = repo / "pm" / "worktrees" / name.replace("/", "-")
    if wt:
        git(repo, "worktree", "add", "-q", "-b", name, str(path))
    else:
        git(repo, "branch", name)
    if ahead:
        git(path, "commit", "-q", "--allow-empty", "-m", "w")
    return path


def td(
    repo: Path, *argv: str, harness: str | None = "claude-code"
) -> tuple[int, str]:
    """(exit code, stdout) of rk teardown, git without the user's config; the
    tool is named (RK_HARNESS) so the `run it:` tail does not follow the gate's
    own environment (None: RK_HARNESS unset, the tool is detected)."""
    with env(RK_HARNESS=harness):
        code, out, _ = raw_err(repo, "teardown", *argv)
    return code, out


def tip(repo: Path, branch: str) -> str:
    return GIT.short_hash(repo, f"refs/heads/{branch}")


def has_ref(repo: Path, ref: str) -> bool:
    exe: str | None = shutil.which("git")
    assert exe is not None
    return subprocess.run(
        [exe, "-C", str(repo), "rev-parse", "--verify", "--quiet", ref],
        capture_output=True,
    ).returncode == 0


@contextlib.contextmanager
def git_spy(
    fail: str = "", late: Callable[[], None] | None = None
) -> Iterator[list[list[str]]]:
    """Every git argument list rk runs (after -C DIR); `fail`: the first two
    words of a call ("worktree remove") answered with exit 1, not run; `late`: what
    another program does just before a worktree is removed."""
    calls: list[list[str]] = []
    real: Callable[..., subprocess.CompletedProcess[bytes] | None] = (
        git_call_mod._git_run
    )

    def spy(
        repo: Path, args: list[str], stdin: bytes = b""
    ) -> subprocess.CompletedProcess[bytes] | None:
        calls.append(list(args))
        if late and args[:2] == ["worktree", "remove"]:
            late()
        if fail and " ".join(args[:2]) == fail:
            return subprocess.CompletedProcess(args, 1, b"", b"boom\n")
        return real(repo, args, stdin)

    git_call_mod._git_run = spy
    try:
        yield calls
    finally:
        git_call_mod._git_run = real


def test_teardown_keeps_unfinished() -> None:
    """R1: only done / dropped / superseded tasks are selected; a branch that an
    unfinished entry records is kept; no id, no stage = every finished task with
    a branch."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        for b in ("t/T-1", "t/T-2", "t/T-3"):
            td_branch(repo, b, wt=False)
        lrun(repo, "close", "T-1", "--note", "ok")
        lrun(repo, "start", "T-2")
        lrun(repo, "drop", "T-3", "--note", "no")
        lrun(repo, "start", "T-4", "--branch", "t/T-3")  # running, records t/T-3
        h1, h2, h3 = tip(repo, "t/T-1"), tip(repo, "t/T-2"), tip(repo, "t/T-3")
        before: dict[str, bytes] = ledger_files(repo)
        want: list[str] = [
            "teardown plan, base main: 1 remove, 1 keep",
            f"REMOVE T-1  branch t/T-1 {h1}  worktree -",
            f"KEEP   T-3  branch t/T-3 {h3}  worktree -  why: T-4 (running) records "
            "branch t/T-3",
            "run it: rk teardown T-1 --base main" + RUN_TAIL,
        ]
        for argv in ((), ("--stage", "S-1")):
            code, out = td(repo, *argv)
            assert (code, out.splitlines()) == (0, want), (argv, out)
        code, out = td(repo, "T-2")
        assert code == 0 and out.splitlines() == [
            "teardown plan, base main: 0 remove, 1 keep",
            f"KEEP   T-2  branch t/T-2 {h2}  worktree -  why: T-2 is running",
        ], out
        code, out = td(repo, "S-1")
        assert code == 1 and "S-1 is of type stage" in out, out
        assert ledger_files(repo) == before  # no ledger event
        assert all(has_ref(repo, f"refs/heads/t/T-{n}") for n in (1, 2, 3))
        # t/T-2-fix is of T-2 as well, t/T-2x of none
        for b in ("t/T-2-fix", "t/T-2x"):
            td_branch(repo, b, wt=False)
        assert "why: T-2 (running) works on" in td(repo, "--branch", "t/T-2-fix")[1]
        lrun(repo, "close", "T-2", "--note", "ok")
        out = td(repo, "T-2")[1]
        assert "REMOVE T-2  branch t/T-2 " in out and "t/T-2x" not in out, out
        way: str = "rk teardown --branch t/T-2-fix"
        assert "KEEP   T-2  branch t/T-2-fix" in out and way in out, out
        td(repo, "T-2", "--run")
        assert not has_ref(repo, "refs/heads/t/T-2"), out
        assert "REMOVE T-2  branch t/T-2-fix" in td(repo)[1]
        td_branch(repo, "t/T-2-b", wt=False)  # two, and neither is t/T-2
        out = td(repo, "T-2")[1]
        assert out.count("KEEP   T-2") == 2 and "REMOVE" not in out, out
        # finished tasks without a branch cost no git
        writing_mod.append(repo, lambda _: [
            json.loads(ev_line(f"T-{n}", "x", status="done")) for n in range(5, 305)
        ])
        with git_spy() as calls:
            td(repo)
        assert len(calls) < 30, len(calls)
        assert "why: no branch t/T-9" in td(repo, "T-9")[1]


def old_git(d: Path, z_exit: int = 129) -> Path:
    """A folder with a git that stands in for one older than 2.36 (DB-203): it
    refuses `worktree list --porcelain -z` (exit `z_exit`; git's usage error is
    129) and prints the plain list as the -z list with NUL turned into newline,
    i.e. every path raw, as such a git does. It prints a lock reason raw too,
    where real git 2.31-2.35 C-quote it: the stand-in is the harder case."""
    real: str | None = shutil.which("git")
    assert real is not None
    old: Path = d / "oldgit"
    old.mkdir()
    stand.stand_in(
        old / "git",  # args: -C DIR worktree list --porcelain [-z]
        "#!/bin/sh\n"
        'if [ "$3 $4 $5 $6" = "worktree list --porcelain -z" ]; then\n'
        f"  echo \"error: unknown switch \\`z'\" >&2; exit {z_exit}\nfi\n"
        'if [ "$3 $4 $5 $#" = "worktree list --porcelain 5" ]; then\n'
        f'  "{real}" "$@" -z | tr "\\000" "\\n"; exit 0\nfi\n'
        f'exec "{real}" "$@"\n',
    )
    return old


def test_teardown_git_before_2_36_refuses_on_doubt() -> None:
    """crit8 B1: with git < 2.36 a worktree path that holds a newline can cut
    its block in the plain list and point a row at another worktree. Any doubt
    refuses the whole run: plan and --run remove nothing, the open T-1's
    worktree and the finished T-2's both stay."""
    if stand.WINDOWS:
        print("left out: six of seven odd paths: no newline in a Windows path")
    zero: str = "0" * 40
    for name, tail in (
        ("newline", "a\nb"),
        ("trailing newline next to its namesake", "NAMESAKE"),
        ("worktree line", "z\nworktree KEEP"),
        ("full fake block", f"z\nHEAD {zero}\nbranch refs/heads/zz\n\nworktree KEEP"),
        # every block parses, no path twice: git's own records catch it
        ("fake block to a new path", f"z\nHEAD {zero}\nbranch refs/heads/zz\n\n"
         "worktree /nonexistent-exp18"),
        ("branch line", "z\nbranch refs/heads/zz"),
        ("lock reason", ""),
    ):
        if stand.WINDOWS and tail:
            continue
        with tempfile.TemporaryDirectory() as d:
            repo: Path = td_repo(Path(d))
            keep: Path = td_branch(repo, "t/T-1")  # T-1 stays open
            odd: Path = repo / "pm" / "worktrees" / tail.replace("KEEP", str(keep))
            if tail == "NAMESAKE":
                odd = Path(str(keep) + "\n")
            if tail:
                git(repo, "worktree", "add", "-q", "-b", "t/T-2", str(odd))
            else:  # T-3 (open) locked with a reason that reads as two more lines
                odd = td_branch(repo, "t/T-2")
                wt3: Path = td_branch(repo, "t/T-3")
                git(repo, "worktree", "lock", "--reason",
                    f"x\nworktree {keep}\nbranch refs/heads/t/T-2", str(wt3))
            lrun(repo, "close", "T-2", "--note", "ok")
            old: Path = old_git(Path(d))
            with env(PATH=f"{old}{os.pathsep}{os.environ['PATH']}"):
                for argv in (("T-2",), ("T-2", "--run")):
                    code, out = td(repo, *argv)
                    assert code == 1 and "git older than 2.36" in out, (name, out)
                    assert "nothing removed" in out, (name, out)
            assert keep.is_dir() and odd.is_dir(), name
            assert has_ref(repo, "refs/heads/t/T-1") and has_ref(repo, "refs/heads/t/T-2")
    with tempfile.TemporaryDirectory() as d:  # a stray file is no doubt
        repo = td_repo(Path(d))
        wt: Path = td_branch(repo, "t/T-1")
        lrun(repo, "close", "T-1", "--note", "ok")
        (repo / ".git" / "worktrees" / ".DS_Store").write_bytes(b"\x00")
        with env(PATH=f"{old_git(Path(d))}{os.pathsep}{os.environ['PATH']}"):
            assert td(repo, "T-1", "--run")[0] == 0 and not wt.exists()


def test_teardown_keeps_unmerged() -> None:
    """R2: a branch is removed only when its tip is on the base (--base, else
    pm/config.json); --run reads it again."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt: Path = td_branch(repo, "t/T-1", ahead=True)
        lrun(repo, "close", "T-1", "--note", "ok")
        h1: str = tip(repo, "t/T-1")
        code, out = td(repo)
        assert code == 0 and out.splitlines()[1] == (
            f"KEEP   T-1  branch t/T-1 {h1}  worktree pm/worktrees/t-T-1  why: "
            "1 commit not on main"
        ), out
        git(repo, "branch", "rel", "t/T-1")
        code, out = td(repo, "--base", "rel")
        assert code == 0 and out.splitlines()[:2] == [
            "teardown plan, base rel: 1 remove, 0 keep",
            f"REMOVE T-1  branch t/T-1 {h1}  worktree pm/worktrees/t-T-1",
        ], out
        (repo / "pm" / "config.json").write_text('{"base": "rel"}')
        assert td(repo)[1].splitlines()[0].startswith("teardown plan, base rel:")
        git(wt, "commit", "-q", "--allow-empty", "-m", "late")  # after the plan
        code, out = td(repo, "T-1", "--run")
        assert code == 0 and out.splitlines()[0].startswith(
            f"kept   T-1  branch t/T-1 {tip(repo, 't/T-1')}  worktree "
            "pm/worktrees/t-T-1  why: 1 commit not on rel"
        ), out
        assert has_ref(repo, "refs/heads/t/T-1") and wt.is_dir()
        code, out = td(repo, "--base", "a b")
        assert code == 1 and "--base a b: not a branch name" in out, out


def test_teardown_keeps_dirty() -> None:
    """R3: a worktree goes only when clean and not locked, never with --force."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt: Path = td_branch(repo, "t/T-1")
        lrun(repo, "close", "T-1", "--note", "ok")
        (wt / "new.txt").write_text("x")
        assert "why: worktree not clean: 1 uncommitted path" in td(repo)[1]
        (wt / "new.txt").unlink()
        (wt / ".gitignore").write_text("changed\n")  # a tracked file changed
        assert "why: worktree not clean: 1 uncommitted path" in td(repo)[1]
        git(wt, "checkout", "-q", "--", ".gitignore")
        git(repo, "worktree", "lock", str(wt))
        assert "why: worktree is locked" in td(repo)[1]
        git(repo, "worktree", "unlock", str(wt))
        for mark in ("assume-unchanged", "skip-worktree"):
            git(wt, "update-index", f"--{mark}", ".gitignore")
            (wt / ".gitignore").write_text("changed\n")
            assert "assume-unchanged" in td(repo)[1], mark
            git(wt, "update-index", f"--no-{mark}", ".gitignore")
            git(wt, "checkout", "-q", "--", ".gitignore")
        trash: Path = wt / "pm/waste/a.txt"  # git ignores it, only the user empties it
        trash.parent.mkdir(parents=True)
        trash.write_text("x")
        td(repo, "T-1", "--run")
        assert trash.is_file()
        trash.unlink()
        assert "REMOVE T-1  branch t/T-1" in td(repo)[1]
        with git_spy() as calls:
            code, out = td(repo, "T-1", "--run")
        assert code == 0 and out.startswith("removed T-1: worktree"), out
        assert not wt.exists() and not has_ref(repo, "refs/heads/t/T-1")
        removes: list[list[str]] = [c for c in calls if c[:2] == ["worktree", "remove"]]
        assert len(removes) == 1 and len(removes[0]) == 3, calls
        assert Path(removes[0][2]).resolve() == wt.resolve(), calls
        assert not any("--force" in c or "-f" in c for c in calls), calls


def test_teardown_protected() -> None:
    """R4: never the main checkout, the worktree of the caller's cwd, the base
    branch (config and --base), a remote ref; the runner takes no other git."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        td_branch(repo, "t/T-1", wt=False)
        wt2: Path = td_branch(repo, "t/T-2")
        td_branch(repo, "t/T-3", wt=False)
        git(repo, "update-ref", "refs/remotes/origin/t/T-3", "t/T-3")
        for i in ("T-1", "T-2", "T-3"):
            lrun(repo, "close", i, "--note", "ok")
        git(repo, "checkout", "-q", "t/T-1")
        assert "why: checked out in the main checkout" in td(repo, "T-1")[1]
        git(repo, "checkout", "-q", "main")
        old: str = os.getcwd()
        os.chdir(wt2 / "pm")
        try:
            assert "why: your cwd is in its worktree" in td(repo, "T-2")[1]
        finally:
            os.chdir(old)
        git(repo, "branch", "rel")
        for argv in (("--branch", "main"), ("--branch", "main", "--base", "rel"),
                     ("--branch", "rel", "--base", "rel")):
            code, out = td(repo, *argv)
            assert code == 0 and "why: the base branch" in out, (argv, out)
        code, out = td(repo, "T-3", "--run")
        assert code == 0 and out.startswith("removed T-3: branch t/T-3"), out
        assert has_ref(repo, "refs/remotes/origin/t/T-3")
        wt4: Path = td_branch(repo, "t/T-4")
        lrun(repo, "close", "T-4", "--note", "ok")
        git(wt4, "worktree", "add", "-q", "-b", "inner", "pm/worktrees/inner")
        (wt4 / "pm/worktrees/inner/draft.txt").write_text("x")
        td(repo, "T-4", "--run")
        assert (wt4 / "pm/worktrees/inner/draft.txt").is_file()
        for args in (["push"], ["worktree", "prune"], ["gc"], ["fetch"],
                     ["worktree", "remove", "--force", str(wt2)],
                     ["branch", "-d", "t/T-2"], ["branch", "-D", "--", "x"],
                     ["branch", "-D", "-r", "origin/t/T-3"], ["worktree", "list"],
                     ["worktree", "list", "-z", "--porcelain"]):
            try:
                git_call_mod.git_teardown(repo, args)
            except ValueError:
                continue
            raise AssertionError(f"teardown runner ran git {args}")


def test_teardown_run_receipt() -> None:
    """R6, R7: the plan runs only GIT_READ and worktree list --porcelain -z; --run
    removes exactly the rows it prints as removed, prints each tip, keeps the
    branch when the worktree step fails, exits 1 then; no ledger event."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt1: Path = td_branch(repo, "t/T-1")
        td_branch(repo, "t/T-2", wt=False)
        td_branch(repo, "t/T-3", ahead=True)
        wt4: Path = td_branch(repo, "t/T-4")
        for n in (1, 2, 3, 4):
            lrun(repo, "close", f"T-{n}", "--note", "ok")
        h: dict[int, str] = {n: tip(repo, f"t/T-{n}") for n in (1, 2, 3, 4)}
        before: dict[str, bytes] = ledger_files(repo)
        git(repo, "branch", "lane")
        td(repo, "--branch", "lane", "--run")  # that one, no finished task
        assert wt1.is_dir() and not has_ref(repo, "refs/heads/lane")
        with git_spy() as calls:
            code, out = td(repo, "T-1", "T-2", "T-3")
        assert code == 0 and out.splitlines()[-1] == (
            "run it: rk teardown T-1 T-2 --base main" + RUN_TAIL
        ), out
        assert calls and all(
            c[0] in git_call_mod.GIT_READ
            or c == ["worktree", "list", "--porcelain", "-z"]
            for c in calls
        ), calls
        code, out = td(repo, "T-1", "T-2", "T-3", "--run")
        assert (code, out.splitlines()) == (0, [
            f"removed T-1: worktree pm/worktrees/t-T-1, branch t/T-1 (was {h[1]})",
            f"removed T-2: branch t/T-2 (was {h[2]})",
            f"kept   T-3  branch t/T-3 {h[3]}  worktree pm/worktrees/t-T-3  why: 1 "
            "commit not on main",
            "teardown run, base main: 2 removed, 1 kept, 0 failed",
        ]), out
        assert not wt1.exists() and not has_ref(repo, "refs/heads/t/T-1")
        assert not has_ref(repo, "refs/heads/t/T-2") and has_ref(repo, "refs/heads/t/T-3")
        with git_spy(fail="worktree remove"):
            code, out = td(repo, "T-4", "--run")
        assert code == 1 and out.splitlines() == [
            f"failed T-4  branch t/T-4 {h[4]}  worktree pm/worktrees/t-T-4  why: git "
            "worktree remove failed: boom; branch kept",
            "teardown run, base main: 0 removed, 0 kept, 1 failed",
        ], out
        assert wt4.is_dir() and has_ref(repo, "refs/heads/t/T-4")
        with git_spy(late=lambda: git(wt4, "commit", "-q", "--allow-empty", "-m", "w")):
            assert td(repo, "T-4", "--run")[0] == 1
        assert not wt4.exists() and has_ref(repo, "refs/heads/t/T-4")
        assert ledger_files(repo) == before


# ---- the same number on two computers (T-501, D-642, D-646) ------------------


@contextlib.contextmanager
def clock() -> Iterator[None]:
    """Each new ledger line is a minute later than the one before (from 10:00), so
    the order of a test's commands says which of two entries is the earlier one."""
    real: Callable[..., dict[str, object]] = session_mod.make_event
    minute: Iterator[int] = itertools.count()

    def ticking(
        who: str, ev: str, eid: str, fields: dict[str, object]
    ) -> dict[str, object]:
        out: dict[str, object] = real(who, ev, eid, fields)
        h, m = divmod(next(minute), 60)
        out["ts"] = f"2026-12-22T{10 + h}:{m:02}:00+01:00"
        return out

    session_mod.make_event = ticking
    try:
        yield
    finally:
        session_mod.make_event = real


def rk_run(repo: Path, *argv: str) -> str:
    """`rk <argv>` as a user runs it (so a double number is repaired): its stdout
    and stderr; it must exit 0."""
    with env(**GIT_ENV):
        rc, out = rk._inproc([*argv, "--repo", str(repo)], True)
    assert rc == 0, out
    return out


def two_computers(root: Path) -> tuple[Path, Path]:
    """A and B: two clones of one repo with pm/ in git, the ledger merged by union,
    and stage S-1 open in it (`lrun`: its why takes no decision, so no number)."""
    start: Path = new_repo(root / "start")
    (start / ".gitattributes").write_bytes(
        (kit_files.TEMPLATE_DIR / "gitattributes").read_bytes()
    )
    (start / ".gitignore").write_text("pm/STATUS.md\npm/.index/\n")
    assert lrun(start, "add", "stage", "paper-x", "--open")[0] == 0
    (start / "pm/stages/01-paper-x/BRIEF.md").write_text("x\n")
    commit_all(start)
    hub: Path = root / "hub.git"
    git(root, "clone", "-q", "--bare", str(start), str(hub))
    for name in ("A", "B"):
        git(root, "clone", "-q", str(hub), str(root / name))
    return root / "A", root / "B"


HOWS: dict[str, tuple[str, ...]] = {
    "merge": ("--no-rebase", "--no-edit"), "rebase": ("--rebase",),
    "autostash": ("--rebase", "--autostash"),
}


def pull(repo: Path, how: str) -> None:
    """git pull; `autostash`: with the ledger's new lines not committed."""
    if how != "autostash":
        commit_all(repo)
    git(repo, "pull", "-q", *HOWS[how])


def push(repo: Path) -> None:
    commit_all(repo)
    git(repo, "push", "-q")


def log_task(repo: Path, title: str) -> None:
    rk_run(repo, "add", "task", title, "--note", "n", "--desc", "d")


def close_task(repo: Path, eid: str) -> None:
    rk_run(repo, "close", eid, "--note", "ok", "--checked", "c", "--desc", "d")


def view(repo: Path) -> dict[str, tuple[object, ...]]:
    """What a user sees of each entry: {title: (id, status, links, then, owner)}."""
    return {
        e.title: (e.id, e.status, e.links, e.extra.get("then"), e.owner)
        for e in reading_mod.load(repo).values()
    }


def same_view(a: Path, b: Path) -> dict[str, tuple[object, ...]]:
    """A pulls what B pushed: both show the same entries in as many numbers, the next
    command repairs nothing more and doctor finds nothing hard."""
    pull(a, "merge")
    for repo in (a, b):
        before: dict[str, bytes] = ledger_files(repo)
        rk_run(repo, "list")  # it may tell what the pull brought
        assert ledger_files(repo) == before
        assert "two entries were" not in rk_run(repo, "list")
        assert "HARD" not in rk_run(repo, "doctor"), rk_run(repo, "doctor")
    assert view(a) == view(b), (view(a), view(b))
    assert len(view(a)) == len(reading_mod.load(a))
    return view(a)


def log_decision(repo: Path, title: str, *more: str) -> None:
    rk_run(repo, "add", "decision", title, "--owner", "user", "--then", "nothing:n",
           "--because", "x", "--desc", "d", *more)


def checked_on(repo: Path, *lines: str) -> None:
    """S-2 opened from D-1 on this computer, D-1 and T-1 its turns, these sentences
    its result, checked."""
    rk_run(repo, "add", "stage", "paper-y", "--open", "--desc", "d", *WHY)
    (repo / "pm/stages/02-paper-y/BRIEF.md").write_text("x\n")
    rk_run(repo, "stage-result", "S-2", "--turns", "D-1,T-1", "--file",
           text_file(repo, *lines))
    rk_run(repo, "stage-result", "S-2", "--who", "crit1", "--verdicts",
           text_file(repo, *("supported",) * len(lines)))


def test_a_result_moves_with_its_records() -> None:  # T-508
    """The origin, the turns and the records of a checked result have numbers that the
    other computer used too: they follow their entries. The words of a sentence stay,
    and the check counts, whether the stage was closed before the pull or after it."""
    for how, closed in itertools.product(HOWS, (True, False)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            for repo in (b, a):  # B's are the earlier ones: A's get new numbers
                log_decision(repo, f"start {repo.name}")
                log_task(repo, f"task {repo.name}")
            close_task(a, "T-1")
            log_decision(a, "between")
            checked_on(a, "T-1 is built (T-1,D-1).", "D-1 (T-1) held (S-1, D-2)")
            log_decision(a, "ok", "--link", "S-2")  # D-3
            close: tuple[str, ...] = ("stage-close", "S-2", "--sign-off", "D-3")
            if closed:
                rk_run(a, *close)
            on: dict[str, Any] = next(
                x["ids"] for x in jl(a) if x["f"].get("result")
            )
            assert set(on) == {"S-1", "S-2", "T-1", "D-1", "D-2"}, on
            push(a)
            pull(b, how)
            out: str = rk_run(b, "list")
            assert '"start A" (added later) is now D-4' in out, out
            assert '"task A" (added later) is now T-2' in out, out
            if not closed:
                rk_run(b, *close)
            push(b)
            same_view(a, b)
            for repo in (a, b):
                e: Entry = reading_mod.load(repo)["S-2"]
                assert e.extra["result"] == (
                    "T-1 is built (T-2,D-4).\nD-1 (T-1) held (S-1, D-2)"
                ), (how, closed, e)
                assert [ids for _, ids, _ in core_stage.sentences(e)] == [
                    ["T-2", "D-4"], ["S-1", "D-2"]], e
                assert (e.extra["why_from"], e.extra["turns"]) == (
                    "D-4", "D-4, T-2"), e
                assert (e.status, e.links) == ("done", ["D-4", "D-3"]), e
                assert core_stage.result_gap(e) == "" and "unchecked" not in e.extra, e
                assert (
                    core_stage.changed_since_check(reading_mod.read_events(repo), e)
                    == []
                ), e


def test_a_check_belongs_to_its_draft() -> None:  # crit36 finding 1
    """A and B each store a draft, then A's checker answers. The check never counts for
    B's text, which came later, also not when both wrote the same words about a task
    each calls T-1; a check that B's draft has already stays."""
    for how, same, own in itertools.product(HOWS, (False, True), (False, True)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            for repo in (a, b):
                log_task(repo, f"task {repo.name}")
            for repo in (a, b):
                rk_run(repo, "stage-result", "S-1", "--who", "exp1", "--file", text_file(
                    repo, "It is built (T-1)." if same else f"{repo.name} won (T-1)."))
            for repo, who in ((b, "crit2"), (a, "crit1")) if own else ((a, "crit1"),):
                rk_run(repo, "stage-result", "S-1", "--who", who, "--verdicts",
                       text_file(repo, "supported"))
                assert core_stage.result_gap(reading_mod.load(repo)["S-1"]) == "", (
                    how,
                    repo,
                )
            push(a)
            pull(b, how)
            rk_run(b, "list")
            push(b)
            same_view(a, b)
            for repo in (a, b):
                e: Entry = reading_mod.load(repo)["S-1"]
                assert [ids for _, ids, _ in core_stage.sentences(e)] == [
                    ["T-2"]
                ], (how, e)
                assert ("not checked" in core_stage.result_gap(e)) is not own, (
                    how,
                    same,
                    e,
                )
                assert e.extra["check_by"] == ("crit2" if own else ""), (how, same, e)
                shown: str = rk_run(repo, "show", "S-1")
                assert ("\nresult_check: not checked\n" in shown) is not own, shown


def test_record_of_weekly_files_closed_on_both_computers() -> None:  # T-833
    """Both close S-1 before they sync: the record names every line as week file and
    line, the record's own last one too."""
    rel: str = "pm/stages/01-paper-x/LEDGER.md"
    with tempfile.TemporaryDirectory() as d, clock():
        a, b = two_computers(Path(d))
        for repo in (a, b):
            log_decision(repo, f"ok {repo.name}", "--link", "S-1")
            rk_run(repo, "stage-close", "S-1", "--unchecked", "w", "--sign-off", "D-1")
        push(a)
        pull(b, "merge")
        rk_run(b, "list")
        text: str = (b / rel).read_text(encoding="utf-8")
        [window] = [x for x in text.splitlines() if x.startswith("Window: ")]
        assert len(re.findall(r"-ledger\.jsonl:\d+", window)) == 2, window
        assert not re.search(r"\b\d{9,}\b", window), window
        for repo in (a, b):  # both open it again; one closes it
            rk_run(repo, "reopen", "S-1", "--note", f"more {repo.name}")
        push(a)
        pull(b, "merge")
        log_decision(b, "again", "--link", "S-1")
        rk_run(b, "stage-close", "S-1", "--unchecked", "w", "--sign-off", "D-3")
        text = (b / rel).read_text(encoding="utf-8")
        assert "## Reopened (1)" in text, text
        head, rest = text.split("\n", 1)  # git's marks stand below the same head
        marked: str = f"{head}\n<<<<<<< HEAD\n{rest}=======\n{rest}>>>>>>> theirs\n"
        (b / rel).write_text(marked, encoding="utf-8")
        rk_run(b, "list")
        assert (b / rel).read_text(encoding="utf-8") == marked


def test_a_sign_off_moves_with_its_decision() -> None:  # crit36 finding 6
    """B closes S-1 with D-1, a number A's earlier decision has too. The stage names
    the decision that signed it off under its new number, and only that one is refused
    as its origin; also when an older kit wrote the number into the note."""
    for how, old in itertools.product(HOWS, (False, True)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            log_decision(a, "blue")
            log_decision(b, "sign-off", "--link", "S-1")
            close: tuple[str, ...] = ("stage-close", "S-1", "--unchecked", "w")
            rk_run(b, *close, "--sign-off", "D-1")
            if old:
                *lines, last = jl(b)
                assert last["more"].pop("signed_off") == ["D-1"], last
                last["f"]["note"] = "closed; sign-off D-1"
                del last["sum"]
                put_lines(b, [json.dumps(x) for x in (*lines, last)], PROJECT)
            push(a)
            pull(b, how)
            rk_run(b, "list")
            e: Entry = reading_mod.load(b)["S-1"]
            assert e.links == ["D-2"] and ("D-1" in e.note) is old, (how, e)
            assert ("\nsigned_off: D-2\n" in rk_run(b, "show", "S-1")) is not old
            out: str = refused(b, "set", "D-2", "--type", "event")
            assert "it signed off S-1" in out, (how, old, out)
            origin: tuple[str, ...] = ("stage-result", "S-1", "--afterwards", "--from")
            assert "D-2 signed S-1 off" in refused(b, *origin, "D-2"), (how, old)
            rk_run(b, *origin, "D-1")
            rk_run(b, "reopen", "S-1", "--note", "more")
            log_decision(b, "ok 2", "--link", "S-1")
            rk_run(b, *close, "--sign-off", "D-3")
            e = reading_mod.load(b)["S-1"]
            assert e.extra["signed_off"] == ("D-3" if old else "D-2, D-3"), (how, e)
            assert e.extra["reason"] == "closed" and "D-3" not in e.note, (how, e)


def _change_all(repo: Path, x: str, commit: str) -> None:
    """Computer `x` adds one of every field to T-1 and to S-1, most of them entries
    whose numbers the other one uses too, and takes one out of the lists."""
    log_task(repo, f"task {x}")  # T-2 on both, as are DB-3 and D-4
    rk_run(repo, "add", "debt", f"debt {x}", "--note", "n", "--desc", "d")
    log_decision(repo, f"rule {x}", "--link", "S-1")
    n: str = {"A": "1", "B": "2"}[x]
    rk_run(repo, "set", "T-1", "--link", "T-2", "--ref", f"doi:new{x}",
           "--fixes", "DB-3", "--rests-on", "D-4", "--commit", commit,
           "--ref-drop", f"doi:old{x}", "--fixes-drop", f"DB-{n}",
           "--rests-on-drop", f"D-{n}")
    rk_run(repo, "check-again", "T-1", "--still", f"why {x}")
    rk_run(repo, "set", "S-1", "--correction", f"not {x}")
    for eid in ("T-1", "T-2"):
        rk_run(repo, "close", eid, "--note", f"note {x}", "--checked", "c")
    rk_run(repo, "stage-close", "S-1", "--unchecked", "w", "--sign-off", "D-4")


def _shared_task(root: Path) -> tuple[Path, Path, list[str]]:
    """`two_computers`, both with a task T-1 that has two of what each is to take out,
    and rests on D-3, which no longer counts; two commits for it."""
    a, b = two_computers(root)
    for x in ("old A", "old B", "gone"):
        log_decision(a, x)
    for x in ("old A", "old B"):
        rk_run(a, "add", "debt", x, "--note", "n", "--desc", "d")
    commits: list[str] = []
    for x in ("a", "b"):
        (a / f"{x}.py").write_text(x)
        (a / "same.py").write_text(x)
        commit_all(a)
        commits.append(head_of(a))
    rk_run(a, "add", "task", "both", "--note", "n", "--desc", "d", "--ref", "doi:oldA",
           "--ref", "doi:oldB", "--fixes", "DB-1,DB-2", "--rests-on", "D-1,D-2,D-3")
    rk_run(a, "drop", "D-3", "--note", "x", "--desc", "d")
    push(a)
    pull(b, "merge")
    return a, b, commits


def test_two_computers_add_to_one_entry() -> None:
    """All that both added to the same entry is there, once, what one took out is gone,
    and the names of the added entries follow their new numbers: with git's merge and
    with a second file, whichever of the two gets the lines of the other."""
    for way, turned in itertools.product(("git", "file"), (False, True)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b, commits = _shared_task(Path(d))
            _change_all(a, "A", commits[0])
            _change_all(b, "B", commits[1])
            one, two = (b, a) if turned else (a, b)
            if way == "git":
                push(one)
                pull(two, "merge")
            else:
                (two / "pm" / "ledger 2.jsonl").write_bytes(b"".join(
                    x for name, x in files(one).items() if name != CONST.LEDGER_REL
                ))
            with mock.patch.object(MEND, "SETTLE_S", 0):
                rk_run(two, "list")
            state: Any = reading_mod.load(two)
            e, s = state["T-1"], state["S-1"]

            def named(ids: object) -> list[str]:
                """The titles of the entries that a field names."""
                found: Any = ids if isinstance(ids, list) else str(ids).split(", ")
                return sorted(state[i].title for i in found)

            rules: list[str] = ["rule A", "rule B"]
            where: tuple[object, ...] = (way, turned, e, s)
            assert named(e.links) == sorted([
                "old A", "old A", "old B", "old B", "gone", "debt A", "debt B",
                "task A", "task B", *rules,
            ]), where
            assert named(e.extra["fixes"]) == ["debt A", "debt B"], where
            assert named(e.extra["rests_on"]) == ["gone", *rules], where
            assert named(e.extra[CONST.DROPPED]) == ["old A", "old B"], where
            assert named(s.extra["signed_off"]) == named(s.links) == rules, where
            assert sorted(e.refs) == ["doi:newA", "doi:newB"], where
            assert e.note.splitlines() == ["n", "note A", "note B"], where
            assert s.extra["corrections"].splitlines() == ["not A", "not B"], where
            assert [x[-5:] for x in e.extra[CONST.ANSWERS].splitlines()] == [
                "why A", "why B",
            ], where
            py: list[str] = [x["path"] for x in e.files if x["path"].endswith(".py")]
            assert sorted(py) == ["a.py", "b.py", "same.py", "same.py"], where
            marks: list[str] = str(e.extra["changes"]).split(", ")
            for got in (e.commits, [x.partition(":")[0] for x in marks]):
                assert len(got) == 2, where
                assert sorted(got) == sorted(c[:12] for c in commits), where


def _joined(one: Path, two: Path, way: str) -> Any:
    """T-1 on `two`, which got the lines of `one`; the project of `two` is a copy."""
    here: Path = two.parent / f"{two.name}-{way}-{len(list(two.parent.iterdir()))}"
    shutil.copytree(two, here)
    data: bytes = b"".join(
        x for name, x in files(one).items() if name != CONST.LEDGER_REL
    )
    (here / "pm" / "ledger 2.jsonl").write_bytes(data)
    with mock.patch.object(MEND, "SETTLE_S", 0):
        out: str = rk_run(here, "list")
    assert "as the entry has another text" not in out, out
    return reading_mod.load(here)["T-1"]


def test_a_line_holds_what_its_command_named() -> None:
    """Also what the entry has already, since the other computer may just have taken it
    out; a title takes nothing from the note; a note that replaces one is whole; two
    changes of one second are two."""
    with tempfile.TemporaryDirectory() as d, clock():
        a, b, commits = _shared_task(Path(d))
        base: str = reading_mod.load(a)["T-1"].note
        for x in (a, b):
            rk_run(x, "set", "T-1", "--desc", "both had the commit", "--commit",
                   commits[0])
        rk_run(a, "set", "T-1", "--fixes-drop", "DB-1", "--ref-drop", "doi:oldA",
               "--rests-on-drop", "D-1", "--commit-drop", commits[0], "--note", "by A")
        full: str = "a very long title " * 12
        rk_run(b, "set", "T-1", "--fixes", "DB-1,DB-2", "--ref", "doi:oldA",
               "--rests-on", "D-1", "--commit", commits[0], "--title", full)
        for one, two in ((a, b), (b, a)):
            e: Any = _joined(one, two, "typed")
            assert "DB-1" in e.extra["fixes"] and "doi:oldA" in e.refs, e
            assert "D-1" in e.extra["rests_on"].split(", "), e
            assert e.commits == [commits[0][:12]], e
            assert {"a.py", "same.py"} <= {x["path"] for x in e.files}, e.files
            assert e.extra["changes"].startswith(commits[0][:12]), e
            assert e.note.startswith(f"{base}\nby A\n"), e.note
            assert e.note.endswith(full.strip()), e.note
        rk_run(b, "set", "T-1", "--title", "short")
        assert full.strip() in reading_mod.load(b)["T-1"].note
        rk_run(a, "set", "T-1", "--note", "goes")
        now: str = reading_mod.load(b)["T-1"].note + "\nmore"
        rk_run(b, "set", "T-1", "--note-replace", now)
        for one, two in ((a, b), (b, a)):
            assert _joined(one, two, "whole").note == now
        a = Path(shutil.copytree(b, Path(d) / "C"))
        ticking: Callable[..., dict[str, object]] = session_mod.make_event
        with mock.patch.object(session_mod, "make_event", lambda *x: {
            **ticking(*x), "ts": "2026-12-23T10:00:00+01:00",
        }):  # a clock that is ahead: the lines after it get its time
            rk_run(a, "set", "T-1", "--desc", "ahead")
            b = Path(shutil.copytree(a, Path(d) / "D"))
        for x, link in ((a, "DB-1"), (b, "DB-2")):
            rk_run(x, "set", "T-1", "--link", link, "--note", f"in {x.name}")
        for one, two in ((a, b), (b, a)):
            e = _joined(one, two, "second")
            assert {"in C", "in D"} <= set(e.note.split("\n")), e.note


def test_a_note_on_a_valid_decision_names_its_title() -> None:
    """rk find shows only the title: whoever corrects a decision in its note is told."""
    with tempfile.TemporaryDirectory() as d, clock():
        a, _, _ = _shared_task(Path(d))
        log_decision(a, "quote 166")  # D-4
        hint: str = "rk find shows only the title of D-4"
        out: str = rk_run(a, "set", "D-4", "--note", "not quotable")
        assert hint in out and "rk supersede D-4" in out, out
        for argv in (
            ("D-4", "--note", "x", "--title", "no speed ratio"),
            ("D-4", "--desc", "e"), ("T-1", "--note", "x"),
        ):
            assert "rk find shows" not in rk_run(a, "set", *argv), argv
        emptied: str = rk_run(a, "set", "D-4", "--note-replace", "")
        assert "updated D-4" in emptied and hint not in emptied, emptied
        rk_run(a, "drop", "D-4", "--note", "wrong", "--desc", "d")
        assert hint not in rk_run(a, "set", "D-4", "--note", "y")


def test_a_wrong_link_is_taken_back() -> None:
    """Gone at both ends, also when both hold it, and after the join with a computer
    that wrote to the entry meanwhile; a link that another field needs stays."""
    with tempfile.TemporaryDirectory() as d, clock():
        a, b, _ = _shared_task(Path(d))
        log_decision(a, "wrong", "--link", "T-1")  # D-4
        rk_run(a, "set", "T-1", "--link", "D-4")
        push(a)
        pull(b, "merge")
        for argv, way in (
            (("T-1", "DB-1"), "rk set T-1 --fixes-drop DB-1"),
            (("DB-1", "T-1"), "rk set T-1 --fixes-drop DB-1"),
            (("T-1", "D-1"), "rk set T-1 --rests-on-drop D-1"),
            (("S-1", "T-1"), "S-1 and T-1 are not linked"),
        ):
            out: str = refused(a, "set", argv[0], "--link-drop", argv[1])
            assert way in out and out.count("\n") == 1, (argv, out)
        rk_run(a, "set", "T-1", "--link-drop", "D-4")
        rk_run(b, "set", "T-1", "--note", "by B")
        for one, two in ((a, b), (b, a)):
            e: Any = _joined(one, two, "drop")
            assert "D-4" not in e.links and "by B" in e.note, e
        state: Any = reading_mod.load(a)
        assert "T-1" not in state["D-4"].links, state["D-4"]
        for eid, other in (("T-1", "D-4"), ("D-4", "T-1")):
            shown, _, history = rk_run(a, "show", eid).partition("\nhistory:\n")
            assert other not in shown and other in history, (shown, history)
            assert other not in rk_run(a, "trace", eid), eid
        rk_run(a, "supersede", "D-1", "new", "--owner", "user", "--desc", "d",
               "--then", "DB-2", "--because", "b")  # D-5
        for argv, way in (
            (("D-5", "DB-2"), "rk set D-5 --then"), (("D-5", "D-1"), "stays"),
        ):
            assert way in refused(a, "set", argv[0], "--link-drop", argv[1]), argv
        rk_run(a, "set", "T-1", "--fixes-drop", "DB-1", "--link-drop", "DB-1")
        assert "DB-1" not in reading_mod.load(a)["T-1"].links
        # what follows is told of the decision that was named, not of the other end
        log_decision(a, "one", "--link", "DB-1")  # D-6
        log_decision(a, "two", "--link", "D-6")  # D-7
        rk_run(a, "set", "D-6", "--link", "D-7")
        out = rk_run(a, "set", "D-7", "--link-drop", "D-6", "--then", "DB-2")
        assert "updated D-6" in out and out.count("  then: ") == 1, out
        # an event keeps the `then` of its time as a decision; that ties nothing
        rk_run(a, "close", "DB-2", "--note", "n")
        rk_run(a, "set", "D-7", "--type", "event")
        assert reading_mod.load(a)["D-7"].extra.get("then"), "the case is a real one"
        rk_run(a, "set", "D-7", "--link-drop", "DB-2")
        assert "DB-2" not in reading_mod.load(a)["D-7"].links


def raw_line(
    eid: str, at: str, ev: str = "set", sid: str = "", **f: object
) -> dict[str, object]:
    """A line as an older kit wrote it: no `on`, with a session id when given."""
    out: dict[str, object] = {
        "ts": f"2026-12-22T{at}:00+01:00", "who": "lead", "ev": ev, "id": eid, "f": f,
        "kit": "0.3.8",
    }
    return {**out, "sid": sid} if sid else out


def raw_add(
    eid: str, at: str, title: str, sid: str = "", **f: object
) -> dict[str, object]:
    return raw_line(eid, at, "add", sid, **{
        "type": "stage" if eid[0] == "S" else "task", "title": title,
        "status": "open", "owner": "lead", "stage": "", "note": "", "links": [],
        "refs": [], **f,
    })


def days_ago(days: float) -> str:
    return (datetime.now().astimezone() - timedelta(days=days)).isoformat()


def test_a_line_that_may_mean_another_entry() -> None:
    """A computer with an older kit goes on with T-1 while the other one gives its
    entry T-2. Its lines do not say so: after the move they stay at T-1, and doctor
    names them, both entries and what to type."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"

        def old(
            eid: str, days: float, sid: str, ev: str = "set", **f: object
        ) -> dict[str, object]:
            return {**raw_line(eid, "", ev, sid, **f), "ts": days_ago(days)}

        one: Any = {**raw_add("T-1", "", "A's", "a"), "ts": days_ago(9)}
        two: Any = {**raw_add("T-1", "", "B's", "b"), "ts": days_ago(8)}
        event: Any = raw_add("D-1", "", "red", "c", type="decision", links=["T-1"])
        lines: list[Any] = [
            one,
            two,
            old("T-1", 1, "rk", "renumber", to="T-2", lines=[change_mod.line_key(two)]),
            old("T-1", 2, "b", note="n"),  # before the repair, arrived after it
            old("T-1", 0.5, "a", desc="by the session that logged A's"),
            old("T-1", 0.4, "b", status="done", reason="r"),
            {**event, "ts": days_ago(0.3)},
            old("T-1", 0.2, "c", owner="ann"),
            {
                **old("T-1", 0.1, "b", desc="x"),
                "on": {"T-1": change_mod.line_key(one)[:8]},
            },
        ]
        write(repo, [json.dumps(x) for x in lines])
        rk_run(repo, "migrate")
        may: str = 'for T-1 "A\'s": if T-2 "B\'s" was meant, '
        want: list[str] = [
            f"name T-1, count {may}rk set T-2 says it there (rk show T-1: "
            "what the lines changed)",
            f"names T-1, counts {may}rk reopen T-1 --note TEXT and rk close T-2 "
            "--note TEXT",
            f"names T-1, counts {may}rk set D-1 --link T-2",
        ]
        state: dict[str, Entry] = reading_mod.load(repo)
        assert (state["T-1"].status, state["T-1"].note) == ("done", "n"), state
        code, out = doctor(repo)
        said: list[str] = group(out, CHECKS.G_GUESS)
        assert code == 0 and len(said) == len(want), out
        for x, line in zip(want, said):
            assert line.endswith(x), (x, line)
        # titles no rk command writes: still one line for each
        odd: Path = Path(d) / "odd"
        write(odd, [json.dumps(x) for x in (
            {**raw_add("T-1", "", ""), "ts": days_ago(3)},
            {**raw_add("T-1", "", "x\ny"), "ts": days_ago(2)}, old("T-1", 1, "c", desc="z"),
        )])
        rk_run(odd, "migrate")
        assert 'counts for T-2 "x y": if T-1 "" was' in doctor(odd)[1]


def test_later_change_counts() -> None:  # D-655
    """A pushes a change of T-1 (or a claim of S-1) and B makes one before it pulls:
    the later one counts on both sides, wherever git puts the lines; of two notes both
    do, the later one last."""
    start: tuple[str, ...] = ("start", "T-1")
    close: tuple[str, ...] = ("close", "T-1", "--note", "ok", "--desc", "d")
    changes: dict[str, tuple[tuple[str, ...], tuple[str, ...], str]] = {
        "owner": (("set", "T-1", "--owner", "ann"), ("set", "T-1", "--owner", "bob"),
                  "bob"),
        "note": (("set", "T-1", "--note", "one"), ("set", "T-1", "--note", "two"),
                 "n\none\ntwo"),
        "status": (start, close, "done"),
        "back": (close, start, "running"),
        "claim": (("stage-claim", "S-1"), ("stage-claim", "S-1"), "s-two"),
    }
    for how, (what, (old, new, want)), a_first in itertools.product(
        HOWS, changes.items(), (True, False)
    ):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            log_task(a, "x")
            push(a)
            pull(b, "merge")
            first, second = (a, b) if a_first else (b, a)
            with env(RK_SESSION_ID="s-one"):
                rk_run(first, *old)
            with env(RK_SESSION_ID="s-two"):
                rk_run(second, *new)
            push(a)
            pull(b, how)
            push(b)
            same_view(a, b)
            case: tuple[object, ...] = (how, what, a_first)
            for repo in (a, b):
                state: dict[str, Entry] = reading_mod.load(repo)
                e: Entry = state["S-1" if what == "claim" else "T-1"]
                got: str = {
                    "owner": e.owner, "note": e.note, "claim": e.claim
                }.get(what, e.status)
                assert got == want, (case, e)
                assert e.updated == max(str(x["ts"]) for x in jl(repo)), (case, e)
                if what == "back":
                    assert e.started == e.updated, (case, e)


# ---- a second ledger file in a cloud folder (T-541, D-646) -------------------

LEFT: str = "was not joined to the ledger: "
@contextlib.contextmanager
def settled(seconds: float = 0.0) -> Iterator[None]:
    """How long a second file must rest; 0: one just written is joined at once."""
    real: float = MEND.SETTLE_S
    MEND.SETTLE_S = seconds
    try:
        yield
    finally:
        MEND.SETTLE_S = real


def ledger_bytes(repo: Path) -> bytes:
    return (repo / CONST.LEDGER_REL).read_bytes()


def put_file(path: Path, raw: bytes) -> None:
    """As a cloud service writes: a temp file, then a rename over the old one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path = path.with_name(".sync-tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, path)


# ---- faults a blind review found (T-580) ------------------------------------


def test_teardown_sees_untracked_files_git_hides() -> None:
    """With git's setting status.showUntrackedFiles=no, a worktree that holds an
    unsaved file is still kept, git's own check before it removes one still sees the
    file, and close still names a ref that is not committed."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt: Path = td_branch(repo, "t/T-1")
        lrun(repo, "close", "T-1", "--note", "ok")
        git(repo, "config", "status.showUntrackedFiles", "no")
        (wt / "results.csv").write_text("the only copy\n")
        for argv in ((), ("T-1", "--run")):
            code, out = td(repo, *argv)
            assert "worktree not clean: 1 uncommitted path" in out, (argv, out)
            assert (wt / "results.csv").is_file(), argv
        with env(**GIT_ENV):  # a file that came after the look at the worktree
            res: Any = git_call_mod.git_teardown(repo, ["worktree", "remove", str(wt)])
        assert res.returncode != 0 and (wt / "results.csv").is_file(), res
        (repo / "new.md").write_text("x\n")
        err: str = raw_err(
            repo, "close", "T-2", "--note", "ok", "--checked", "c", "--desc", "d",
            "--ref", "new.md",
        )[2]
        assert "its refs are not committed: new.md" in err, err
        assert "commit them" in err and "reopen" not in err, err


ODD: str = "bad \udcff title"  # what Python makes of a byte that is not UTF-8


def test_text_that_is_not_utf8_is_refused() -> None:
    """From the command line and from an import row; nothing is written, and the
    message names the entry and the field. A whole emoji passes."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out, _ = raw_err(repo, "add", "task", ODD, "--note", "n", "--desc", "d")
        assert code == 1 and "the title of T-1" in out, out
        assert "not valid UTF-8" in out and "nothing was written" in out, out
        rows: Path = Path(d) / "in.jsonl"
        row: dict[str, str] = {"type": "task", "title": "cut \ud83d", "owner": "x",
                               "source": "a:1"}
        rows.write_text("\n" + json.dumps(row) + "\n")
        for more in ((), ("--dry-run",)):
            code, out, _ = raw_err(repo, "import", str(rows), *more)
            assert code == 1 and f"{rows}:2: the title of T-1" in out, out
        assert read(repo) == [], read(repo)
        code, out, _ = raw_err(repo, "show", ODD)  # the error itself can be printed
        assert code == 1 and "bad ? title" in out, out
        lrun(repo, "add", "task", "whole \U0001f600", "--note", "n")
        assert reading_mod.load(repo)["T-1"].title == "whole \U0001f600"


def test_wait_for_the_lock_speaks_and_ends() -> None:
    """Another rk holds the lock and never lets go: one line that rk waits, then a
    refusal with nothing written. One that lets go in time is no error. A hook's rk
    says nothing: the hook reads its output and has a time limit of its own."""

    def add(said: list[str]) -> None:
        try:
            writing_mod.append(repo, lambda _: [json.loads(ev_line("T-1", "a"))])
            said.append("written")
        except errors_mod.LedgerError as e:
            said.append(str(e))

    old: tuple[float, float] = (
        getattr(STORE, "LOCK_SAY_S", 0), getattr(STORE, "LOCK_MAX_S", 0)
    )
    try:
        for hook, wrote in ((None, False), ("1", False), (None, True)):
            STORE.LOCK_SAY_S, STORE.LOCK_MAX_S = 0.0, 0.2 if hook else 60.0
            with tempfile.TemporaryDirectory() as d, env(RK_HOOK_CALL=hook):
                repo: Path = new_repo(Path(d))
                said: list[str] = []
                err: io.StringIO = io.StringIO()
                waiter: threading.Thread = threading.Thread(
                    target=add, args=(said,), daemon=True
                )
                with (repo / CONST.LEDGER_REL).open("ab+") as fh:
                    STORE.lock(fh)
                    with contextlib.redirect_stderr(err):
                        waiter.start()
                        end: float = time.monotonic() + 60  # an rk that hangs is mute
                        while not hook and waiter.is_alive() and time.monotonic() < end:
                            if "\n" in err.getvalue():
                                break  # rk has said that it waits
                            time.sleep(0.01)
                        if not wrote:  # its time is up: at once, or after 0.2 s
                            STORE.LOCK_MAX_S = min(STORE.LOCK_MAX_S, 0.2)
                            waiter.join(60)
                        hung: bool = waiter.is_alive()
                        STORE.unlock(fh)
                        waiter.join(60)
                assert wrote or not hung, "rk waits for ever"
                assert err.getvalue().count("\n") == (hook is None), err.getvalue()
                assert hook or "another rk" in err.getvalue(), err.getvalue()
                if wrote:
                    assert said == ["written"] and len(jl(repo)) == 1, said
                else:
                    assert "nothing was written" in said[0] and jl(repo) == [], said
    finally:
        STORE.LOCK_SAY_S, STORE.LOCK_MAX_S = old


# ---- a task names the debts it repairs (DB-358, D-734) -----------------------

# what the tests below call a command: its arguments behind the ids
MOVES: dict[str, tuple[str, ...]] = {
    "start": (), "staged": ("--note", "on t/x", "--checked", "ran it"),
    "land": ("--note", "merged", "--checked", "ran it"),
    "close": ("--note", "ok", "--checked", "ran it"), "reopen": ("--note", "again"),
    "drop": ("--note", "no", "--desc", "d"), "shelve": ("--note", "no", "--desc", "d"),
}


def do(repo: Path, line: str, *more: str) -> str:
    """The command `line` ("staged T-1 T-2") with what MOVES gives it: its stdout and
    stderr; it must exit 0."""
    cmd, *rest = line.split()
    return rk_run(repo, cmd, *rest, *MOVES.get(cmd, ()), *more)


def with_debts(root: Path, debts: int, *tasks: str) -> Path:
    """Stage S-1 open with DB-1 to DB-<debts>, and a task for each of `tasks`: what its
    --fixes names, "" for a task without."""
    repo: Path = new_repo(root)
    assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0
    for n in range(debts):
        do(repo, "add debt", f"fault {n + 1}", "--desc", "d")
    for n, ids in enumerate(tasks):
        do(repo, "add task", f"work {n + 1}", "--note", "n", "--desc", "d",
           *(("--fixes", ids) if ids else ()))
    return repo


def words(repo: Path, *ids: str) -> str:
    """The stored statuses of `ids`."""
    state: dict[str, Entry] = reading_mod.load(repo)
    return " ".join(state[i].status for i in ids)


def test_a_debt_follows_its_task() -> None:
    """One task, one debt: each command moves both in one write, the receipt says so in
    a line behind the task, and the debt records why and how we know."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 1, "DB-1")
        steps: tuple[tuple[str, str, str], ...] = (
            ("start", "open", ""),
            ("staged", "staged", "  DB-1 staged with it (repaired by T-1)"),
            ("start", "open", "  DB-1 back to open: T-1 repairs it and is running"),
            ("staged", "staged", "  DB-1 staged with it (repaired by T-1)"),
            ("land", "done", "  DB-1 landed with it (repaired by T-1)"),
        )
        for cmd, want, line in steps:
            n: int = len(jl(repo))
            out: list[str] = do(repo, f"{cmd} T-1").splitlines()
            assert out[1:2] == ([line] if line else out[1:2]), (cmd, out)
            assert sum("DB-1" in x for x in out) == bool(line), (cmd, out)
            assert words(repo, "DB-1") == want, (cmd, words(repo, "DB-1"))
            assert len(jl(repo)) == n + 1 + bool(line), cmd
        e: Entry = reading_mod.load(repo)["DB-1"]
        assert e.extra["reason"] == "repaired by T-1", e
        assert e.extra["checked"] == "see T-1", e
        assert e.note.splitlines()[-1] == "repaired by T-1", e.note
        assert e.note.count("repaired by T-1") == 2, "not again when it lands"
        assert not (e.commits or e.files or e.branch), e
        # done stays done
        out = do(repo, "reopen T-1").splitlines()
        assert words(repo, "T-1", "DB-1") == "open done", out
        assert sum("DB-1 stays done" in x and "rk reopen DB-1" in x for x in out) == 1
        assert "DB-1" not in do(repo, "start T-1"), "said once, when it was reopened"


def test_two_tasks_for_one_debt() -> None:
    """In every order the debt is as far as the task that is least far."""
    far: dict[str, int] = {"open": 0, "staged": 1, "done": 2}
    path: tuple[str, ...] = ("staged", "land")
    for order in sorted(set(itertools.permutations(("T-1", "T-1", "T-2", "T-2")))):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = with_debts(Path(d), 1, "DB-1", "DB-1")
            left: dict[str, Iterator[str]] = {t: iter(path) for t in ("T-1", "T-2")}
            for t in order:
                out: str = do(repo, f"{next(left[t])} {t}")
                a, b, debt = words(repo, "T-1", "T-2", "DB-1").split()
                assert far[debt] == min(far[a], far[b]), (order, a, b, debt)
                assert out.count("DB-1") == 1, (order, out)
            e: Entry = reading_mod.load(repo)["DB-1"]
            assert (e.extra["reason"], e.extra["checked"]) == (
                "repaired by T-1, T-2", "see T-1, T-2"), e
    with tempfile.TemporaryDirectory() as d:  # what the lines say
        repo = with_debts(Path(d), 1, "DB-1")
        do(repo, "staged T-1")
        out = do(repo, "add task", "work 2", "--note", "n", "--desc", "d",
                 "--fixes", "DB-1")
        want: str = "  DB-1 back to open: T-2 repairs it too and is open"
        assert out.splitlines()[1] == want and words(repo, "DB-1") == "open", out
        out = do(repo, "land T-1")
        want = "  DB-1 stays open: T-2 repairs it too and is open"
        assert out.splitlines()[1:] == [want], out
        out = do(repo, "drop T-2")  # who gave up repairs nothing, and closes nothing
        want = ("  DB-1 stays open: only T-1 repaired it; if that is all: "
                'rk close DB-1 --note "repaired by T-1"')
        assert out.splitlines()[1:] == [want], out
        assert words(repo, "DB-1") == "open"
    with tempfile.TemporaryDirectory() as d:  # one of them without a proof
        repo = with_debts(Path(d), 1, "DB-1", "DB-1")
        do(repo, "close T-1")
        rk_run(repo, "close", "T-2", "--note", "ok")
        e = reading_mod.load(repo)["DB-1"]
        assert (e.status, e.extra["checked"]) == ("done", ""), e


def test_landing_leaves_a_debt_that_was_taken_back() -> None:
    """A debt that a person reopened or started after its task was staged is not closed
    with that task; doctor names both ways. Staged again, it is."""
    for back, end in itertools.product(("reopen", "start"), ("land", "close")):
        status: str = "open" if back == "reopen" else "running"
        for again in (False, True):
            with tempfile.TemporaryDirectory() as d:
                repo: Path = with_debts(Path(d), 1, "DB-1")
                do(repo, "staged T-1")
                do(repo, f"{back} DB-1")
                if again:
                    do(repo, "staged DB-1")
                out: str = do(repo, f"{end} T-1")
                if again:
                    assert words(repo, "DB-1") == "done", (back, end, out)
                    continue
                assert (
                    f"  DB-1 stays {status}: it was not staged when T-1 ended; if it "
                    'is repaired: rk close DB-1 --note "repaired by T-1"\n'
                ) in out, out
                assert words(repo, "T-1", "DB-1") == f"done {status}", (back, end)
                assert (
                    f'DB-1 ({status}, its tasks: done): rk close DB-1 --note "repaired '
                    'by T-1"; if the repair did not hold: rk set T-1 --fixes-drop DB-1'
                ) in do(repo, "doctor --limit 0")


def test_question_about_a_link() -> None:
    ask: str = "note: only linked: does T-1 repair DB-1? If so: rk set T-1 --fixes DB-1"
    for cmd in ("staged", "close"):
        with tempfile.TemporaryDirectory() as d:  # either way round, once
            repo: Path = with_debts(Path(d), 2, "")
            do(repo, "set T-1 --link DB-1")
            do(repo, "set DB-2 --link T-1")
            out: str = do(repo, f"{cmd} T-1")
            assert out.count("only linked") == 1, out
            assert "T-1 repair DB-1, DB-2? If so: rk set T-1 --fixes DB-1,DB-2" in out
            assert words(repo, "DB-1", "DB-2") == "open open", "nothing moves"
            do(repo, "set T-1 --fixes DB-1,DB-2")
            assert words(repo, "DB-1", "DB-2") in ("staged staged", "done done")
    with tempfile.TemporaryDirectory() as d:  # from the debt
        repo = with_debts(Path(d), 1, "", "")
        do(repo, "close T-1")
        do(repo, "set DB-1 --link T-1,T-2")  # T-2 is not finished
        assert ask in (out := do(repo, "staged DB-1")), out
        assert "T-2" not in out
        do(repo, "set T-2 --fixes DB-1")  # its tasks are known now
        do(repo, "reopen DB-1")
        assert "only linked" not in do(repo, "close DB-1")
    with tempfile.TemporaryDirectory() as d:  # no question
        repo = with_debts(Path(d), 2, "DB-1", "")
        do(repo, "close DB-2")
        do(repo, "set T-1 --link DB-2")
        assert "only linked" not in do(repo, "close T-1"), "one named, one done"
        do(repo, "add debt", "y", "--desc", "d")
        do(repo, "add task", "Review: y", "--note", "n", "--desc", "d", "--link",
           "DB-3")
        assert "only linked" not in do(repo, "close T-3"), "a review repairs nothing"
        assert "only linked" not in do(repo, "start T-2")


def test_fixes_follow_a_new_number() -> None:
    """Both computers log DB-1 and a task that repairs it: each task keeps its debt."""
    for how, a_first in itertools.product(HOWS, (True, False)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            for repo, who in ((a, "one"), (b, "two")) if a_first else (
                (b, "one"), (a, "two")
            ):
                do(repo, "add debt", f"fault {who}", "--desc", "d")
                do(repo, "add task", f"work {who}", "--note", "n", "--desc", "d",
                   "--fixes", "DB-1")
            push(a)
            pull(b, how)
            rk_run(b, "list")
            push(b)
            same_view(a, b)
            got: dict[str, object] = {
                e.title: (e.id, e.extra.get("fixes"))
                for e in reading_mod.load(a).values() if e.type == "task"
            }
            assert got == {
                "work one": ("T-1", "DB-1"), "work two": ("T-2", "DB-2")}, (how, got)
            do(a, "staged T-2")
            assert words(a, "DB-1", "DB-2") == "open staged"


# ---- T-648: small faults of the ledger commands -----------------------------


def test_windows_runs_the_installed_git_exe() -> None:
    """On Windows rk starts the git.exe of a full folder on PATH, also where Python's own
    search stops at a git.exe of the project or at a git.bat, which cmd.exe would run."""
    ran: list[str] = []
    here: str = os.getcwd()
    with tempfile.TemporaryDirectory() as d, as_windows():
        batch, installed, repo = (Path(d) / n for n in ("batch", "installed", "repo"))
        for file in (batch / "git.bat", installed / "git.exe", repo / "git.exe"):
            file.parent.mkdir()
            file.touch()
        path: str = os.pathsep.join([".", "", str(batch), str(installed)])
        real: tuple[Any, Any] = (git_call_mod.shutil.which, git_call_mod.subprocess.run)
        git_call_mod.subprocess.run = lambda argv, **k: ran.append(argv[0])
        os.chdir(repo)
        try:
            for found in (os.path.join(".", "git.exe"), str(batch / "git.bat")):
                git_call_mod.shutil.which = lambda name, found=found: found
                with env(PATH=path):
                    git_call_mod.run_git(repo, ["status"])
        finally:
            os.chdir(here)
            git_call_mod.shutil.which, git_call_mod.subprocess.run = real
        assert ran == [str(installed / "git.exe")] * 2, ran


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        noise: io.StringIO = io.StringIO()  # DB-111 F8: the commands' note: lines
        try:
            with contextlib.redirect_stderr(noise):
                fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if noise.getvalue():  # shown only for a failing test
                print(f"stderr of {name}:\n{noise.getvalue()}", end="")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=3, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
