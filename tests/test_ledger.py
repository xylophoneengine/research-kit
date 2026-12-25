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
import shutil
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

RK_PY: Path = stand.SCRIPTS / "rk.py"
KIT_PY: list[Path] = sorted((stand.SCRIPTS / "kit").glob("*.py"))
_spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk", RK_PY)
assert _spec is not None and _spec.loader is not None
rk: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rk)
kit_files: ModuleType = importlib.import_module("research_kit.scripts.kit.files")
L: ModuleType = rk.ledger.cli
# the parts of the ledger store: a test replaces a name in the file that defines it
MODEL: ModuleType = importlib.import_module("research_kit.scripts.ledger.core.model")
STATUS: ModuleType = importlib.import_module("research_kit.scripts.ledger.core.status")
STORE: ModuleType = importlib.import_module("research_kit.scripts.ledger.core.store")
GIT: ModuleType = importlib.import_module("research_kit.scripts.ledger.git.reading")
CHECKS: ModuleType = importlib.import_module("research_kit.scripts.ledger.show.doctor")
MEND: ModuleType = importlib.import_module("research_kit.scripts.ledger.core.merge")
RECORD: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.stage_ops.record"
)
core_stage: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.stage"
)
DECISIONS: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.entry_ops.decisions"
)
ADD: ModuleType = importlib.import_module("research_kit.scripts.ledger.entry_ops.add")
IMPORTING: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.entry_ops.importing"
)
INPUTS: ModuleType = importlib.import_module("research_kit.scripts.ledger.inputs")
REFS: ModuleType = importlib.import_module("research_kit.scripts.ledger.git.files")
RULES: ModuleType = importlib.import_module("research_kit.scripts.ledger.core.config")
STAGES: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.stage_ops.opening"
)
STAGE_CLOSE: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.stage_ops.closing"
)
VIEWS: ModuleType = importlib.import_module("research_kit.scripts.ledger.show.views")
CONST: ModuleType = importlib.import_module("research_kit.scripts.ledger.constants")
KIT_CONST: ModuleType = importlib.import_module("research_kit.scripts.constants")
Entry = MODEL.Entry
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


def new_repo(root: Path) -> Path:
    """Repo dir with an empty pm/ledger.jsonl and pm/kinds/."""
    repo: Path = root / "repo"
    (repo / "pm" / "kinds").mkdir(parents=True)
    (repo / CONST.LEDGER_REL).write_text("")
    return repo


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
                    bare: bool = not STORE.load(repo)[i].desc
                except (KeyError, MODEL.LedgerError):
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
        eid: str = MODEL.next_id(state, CONST.BUILTIN_TYPES[typ])
        made.append(eid)
        f: dict[str, object] = {
            "type": typ, "title": title, "status": status, "owner": "lead",
            "stage": stage, "note": note, "links": [], "refs": [],
        }
        return [MODEL.make_event("lead", "add", eid, f)]

    STORE.append(repo, build)
    return made[0]


def jl(repo: Path) -> list[dict[str, Any]]:
    text: str = (repo / CONST.LEDGER_REL).read_text()
    return [json.loads(ln) for ln in text.splitlines() if ln.strip()]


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
    return json.dumps(MODEL.make_event("lead", "add", eid, f)) + "\n"


def test_add_and_fold() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out = lrun(repo, "add", "task", "Write loader", "--note", "n")
        assert code == 0 and out == "logged T-1: Write loader (no stage)\n", out
        ev: dict[str, Any] = jl(repo)[0]
        assert list(ev)[:5] == ["ts", "who", "ev", "id", "f"] and ev["ev"] == "add"
        assert ev["kit"] == MODEL.kit_version() != "unknown", ev
        assert ev["f"]["status"] == "open" and ev["f"]["owner"] == "lead", ev
        out = lrun(repo, "add", "task", "B", "--note", "n")[1]
        assert out == "logged T-2: B (no stage)\n", out
        out = lrun(repo, "add", "decision", "dE00", "--owner", "user")[1]
        assert out.startswith("logged D-1"), out
        assert STORE.load(repo)["D-1"].status == "done"
        n: int = len(jl(repo))
        code, out = lrun(repo, "add", "decision", "x")
        assert code == 1 and "--owner" in out, out
        assert len(jl(repo)) == n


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


def test_duplicate_id_detected() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / CONST.LEDGER_REL).write_text(
            ev_line("T-1", "a") + ev_line("T-2", "b") + ev_line("T-1", "c")
        )
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        code, out = lrun(repo, "add", "task", "x", "--note", "n")
        assert code == 1 and "duplicate id T-1: lines 1 and 3" in out, out
        assert (repo / CONST.LEDGER_REL).read_bytes() == before


def test_bad_line_fails_loudly() -> None:
    for bad in ("{not json", "<<<<<<< HEAD"):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = new_repo(Path(d))
            (repo / CONST.LEDGER_REL).write_text(ev_line("T-1", "a") + bad + "\n")
            before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
            code, out = lrun(repo, "add", "task", "x", "--note", "n")
            assert code == 1 and "pm/ledger.jsonl:2" in out and "by hand" in out, out
            assert (repo / CONST.LEDGER_REL).read_bytes() == before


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
        rcs: list[int] = [p.wait() for p in procs]
        assert all(rc == 0 for rc in rcs), rcs
        ids: list[str] = sorted(e["id"] for e in jl(repo))
        assert ids == sorted(f"T-{i}" for i in range(1, 21)), ids


# ---- Windows, simulated (DB-81): no Windows here, so L.WINDOWS is switched on
# and a fake msvcrt is put where `import msvcrt` finds it.

MSVCRT_SIM: str = '''\
"""rk.py on the Windows lock path: argv[1] = rk.py, the rest its arguments.
msvcrt.locking is simulated by a POSIX record lock on the same byte range at
the fd's current position, which is how the real one picks its range."""
import errno, fcntl, importlib.util, os, sys, types
import subprocess  # before the fake msvcrt, which it would take for the real one

def locking(fd: int, mode: int, n: int) -> None:
    pos: int = os.lseek(fd, 0, os.SEEK_CUR)
    if mode == 0:  # LK_UNLCK
        fcntl.lockf(fd, fcntl.LOCK_UN, n, pos)
        return
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, n, pos)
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


def test_windows_lock_polls_one_byte_past_the_data() -> None:
    """LK_NBLCK is retried while taken (no ~10 s LK_LOCK give-up), on one byte
    far past the ledger's end (Windows locks are mandatory: unlocked readers
    must not touch it), and released at the same byte."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        m, calls = fake_msvcrt(busy=2)
        with as_windows(m):
            code, out = lrun(repo, "add", "task", "on windows", "--note", "n")
        assert code == 0, out
        assert [e["f"]["title"] for e in jl(repo)] == ["on windows"]
        off: int = STORE.WIN_LOCK_OFFSET
        assert calls == [(2, off, 1)] * 3 + [(0, off, 1)], calls
        assert (repo / CONST.LEDGER_REL).stat().st_size < off < 2**31


def test_windows_lock_error_and_failed_build() -> None:
    """Only a lock violation means busy: another error ends the command, nothing is
    written. A build that fails still releases the lock."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        m, calls = fake_msvcrt(fail=errno.EBADF)
        with as_windows(m):
            code, out = lrun(repo, "add", "task", "x", "--note", "n")
        assert code == 1 and os.strerror(errno.EBADF) in out, out
        assert "nothing was written" in out, out
        assert len(calls) == 1 and jl(repo) == [], calls

        def build(_state: dict[str, Any]) -> list[dict[str, object]]:
            raise MODEL.LedgerError("refused")

        m, calls = fake_msvcrt()
        with as_windows(m):
            try:
                STORE.append(repo, build)
            except MODEL.LedgerError:
                pass
        off: int = STORE.WIN_LOCK_OFFSET
        assert calls == [(2, off, 1), (0, off, 1)], calls


def test_windows_lock_concurrent_appends() -> None:
    """test_concurrent_appends on the Windows lock path, msvcrt simulated by a
    record lock on the same byte (MSVCRT_SIM): 20 writers, no line lost."""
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
                refusals[0] = MODEL.WIN_REPLACE_TRIES + 1
                err: io.StringIO = io.StringIO()
                with contextlib.redirect_stderr(err):
                    code, out = lrun(repo, "add", "task", "b", "--note", "n")
                assert code == 0 and out.startswith("logged T-2: b"), out
                assert "STATUS.md is locked" in err.getvalue(), err.getvalue()
                assert "rk render" in err.getvalue() and not tmp.exists()
                assert "T-2" not in status.read_text(encoding="utf-8")
                refusals[0] = MODEL.WIN_REPLACE_TRIES + 1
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
            assert STORE.load(repo)["T-1"].refs == ["pm/notes/a.md"]
            code, out = lrun(repo, "reref", "pm\\notes\\a.md", "pm\\b.md")
            assert code == 0, out
            assert STORE.load(repo)["T-1"].refs == ["pm/b.md"]
            for bad in ("..\\x.md", "/x.md", "C:x.md", "C:/x.md", "c:\\x.md"):
                code, out = lrun(repo, "set", "T-1", "--ref", bad)
                assert code == 1 and "outside the repo" in out, (bad, out)
            assert REFS.rel_refs(repo, ["doi:10.1\\x"]) == ["doi:10.1\\x"]
        if stand.WINDOWS:
            print("left out: a \\ or C: inside a file name (no Windows name holds one)")
        else:
            assert REFS._posix_ref("a\\b") == "a\\b" and not GIT.is_outside("C:x.md")
        assert GIT.is_outside("../x.md") and not GIT.is_outside("pm/../pm/x.md")


def test_no_git_call() -> None:
    """Only doctor, stage-close, close (the unmerged-branch look, --ref files,
    --commit), staged and land (file tracing; DB-78, DB-89) run git, only
    read-only subcommands, all through ledger.git.run_git; every other command never
    runs git."""
    store: Path = stand.SCRIPTS / "ledger"
    parts: list[Path] = sorted(
        p for d in ("", "core", "entry_ops", "stage_ops")
        for p in (store / d).glob("*.py")
    ) + [store / f"{m}.py" for m in (
        "git/reading", "git/files", "git/teardown", "show/views", "show/doctor"
    )]
    brief: Path = stand.SCRIPTS / "agents/brief.py"  # rk brief-check
    for src in (RK_PY, *KIT_PY, brief, *parts):
        text: str = src.read_text()
        bad: tuple[str, ...] = ("os.system", "os.exec", "os.popen", "import pty")
        assert not any(w in text for w in bad), src
    assert not any("subprocess" in p.read_text() for p in (RK_PY, *KIT_PY))
    assert "subprocess" not in brief.read_text() and "run_git(" not in brief.read_text()
    # one text of all parts; those that may ask git come last, below the heading
    asks: list[Path] = [store / f"{m}.py" for m in (
        "git/reading", "git/teardown", "show/doctor"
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
    assert GIT.GIT_READ == {
        "status", "diff", "ls-files", "check-ignore", "show", "rev-parse",
        "log", "patch-id",  # T-500: git/commits.py reads commits
        "grep",  # T-829: and the weekly files in them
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
            ("doctor", "--start"),
            ("add", "decision", "ok", "--owner", "user", "--link", "S-1",
             "--desc", "d", *FOLLOW),
        ):
            assert tool(*argv) == [], argv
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
        assert (
            "worktree" in td_calls and set(td_calls) <= GIT.GIT_READ | {"worktree"}
        ), td_calls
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
            assert calls and set(calls) <= GIT.GIT_READ, (argv, calls)
            seen: set[str] = set(envlog.read_text().splitlines())
            assert seen == {"0 nodir"}, seen  # no index write; no inherited GIT_DIR
        try:
            GIT.run_git(repo, ["commit", "-m", "x"])
        except ValueError:
            pass
        else:
            raise AssertionError("run_git ran a write command")


def test_repo_lookup() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert MODEL.find_repo(repo / "pm" / "kinds") == repo.resolve()
        bare: Path = Path(d) / "bare"
        bare.mkdir()
        snap: dict[str, bytes | None] = snapshot(bare)
        code, out = lrun(bare, "add", "task", "x", "--note", "n")
        assert code == 1 and "pm/ledger.jsonl" in out, out
        assert snapshot(bare) == snap


def test_worktree_main_reads_both_kinds_of_path() -> None:
    """On Windows the resolved gitdir has backslashes: a worktree found no main ledger."""
    for kind, top in ((PurePosixPath, "/r"), (PureWindowsPath, "C:\\r")):
        main: PurePath = kind(top, "repo")
        git_: PurePath = main / ".git"
        assert MODEL._worktree_main(git_ / "worktrees" / "wt") == main
        for other in (git_, git_ / "worktrees", git_ / "modules" / "sub",
                      git_ / "modules" / "worktrees" / "sub",
                      git_ / "worktrees" / "wt" / "modules" / "sub", kind(top)):
            assert MODEL._worktree_main(other) is None, other


def test_worktree_uses_main_ledger() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        main: Path = new_repo(root)
        (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
        wt: Path = new_repo(root / "wt")
        (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n")
        assert MODEL.find_repo(wt / "pm" / "kinds") == main
        assert MODEL.find_repo(wt, explicit=True) == wt  # --repo is taken as given
        rel: Path = new_repo(root / "rel")  # relative gitdir
        (rel / ".git").write_text("gitdir: ../../repo/.git/worktrees/wt\n")
        assert MODEL.find_repo(rel) == main
        sub: Path = new_repo(root / "sub")  # submodule: .git file, not a worktree
        (sub / ".git").write_text(f"gitdir: {main}/.git/modules/sub\n")
        decoy: Path = main / ".git" / "modules" / "sub" / "pm"  # ledger at the gitdir
        decoy.mkdir(parents=True)
        (decoy / "ledger.jsonl").write_text("")
        assert MODEL.find_repo(sub) == sub  # pins the /.git/worktrees/ check
        wsub: Path = new_repo(wt / "wsub")  # submodule inside a worktree
        (main / ".git" / "worktrees" / "wt" / "modules" / "wsub").mkdir(parents=True)
        (wsub / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt/modules/wsub\n")
        assert MODEL.find_repo(wsub) == wsub
        lone: Path = root / "lone"  # main checkout without a ledger
        (lone / ".git" / "worktrees" / "w").mkdir(parents=True)
        w: Path = new_repo(lone / "w")
        (w / ".git").write_text(f"gitdir: {lone}/.git/worktrees/w\n")
        assert MODEL.find_repo(w) == w
        r: subprocess.CompletedProcess[str] = subprocess.run(
            [sys.executable, "-I", str(RK_PY), "add", "task", "from wt", "--note", "n",
             "--desc", "d"],
            cwd=wt / "pm", capture_output=True, text=True,
        )
        assert r.returncode == 0 and r.stdout == "logged T-1: from wt (no stage)\n", r
        assert len(jl(main)) == 1 and jl(wt) == [], (jl(main), jl(wt))


def test_unterminated_last_line_kept() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / CONST.LEDGER_REL).write_text(ev_line("T-1", "a").rstrip("\n"))
        code, out = lrun(repo, "add", "task", "b", "--note", "n")
        assert code == 0 and out == "logged T-2: b (no stage)\n", out
        raw: str = (repo / CONST.LEDGER_REL).read_text()
        assert raw.endswith("\n") and len(raw.splitlines()) == 2, raw
        assert [e["id"] for e in jl(repo)] == ["T-1", "T-2"]


def test_import_fields() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out = lrun(
            repo, "add", "task", "old", "--status", "done", "--imported",
            "--source", "pm/living/TASKS.md:44", "--legacy-id", "07-12",
            "--date", "2025-03-04",
        )
        assert code == 0, out
        e: Any = STORE.load(repo)["T-1"]
        assert e.status == "done" and e.created == "2025-03-04", e
        assert e.extra == {
            "imported": True, "legacy_id": "07-12",
            "source": "pm/living/TASKS.md:44", "date": "2025-03-04",
        }, e.extra
        x: tuple[str, ...] = ("add", "task", "x", "--note", "n")
        assert lrun(repo, *x, "--date", "2025-01-01")[0] == 1
        assert lrun(repo, "add", "task", "x", "--imported")[0] == 1
        assert lrun(repo, *x, "--status", "superseded")[0] == 1
        assert lrun(
            repo, "add", "task", "x", "--imported", "--source", "a:1",
            "--date", "2025-13-01",
        )[0] == 1
        assert len(jl(repo)) == 1


def test_title_one_line_and_ascii() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "task", "a\nb", "--note", "n")[0] == 1
        assert lrun(repo, "add", "task", "   ", "--note", "n")[0] == 1
        assert lrun(repo, "add", "task", "Δ métrique", "--note", "n")[0] == 0
        raw: str = (repo / CONST.LEDGER_REL).read_text()
        assert raw.isascii(), raw
        assert STORE.load(repo)["T-1"].title == "Δ métrique"


def test_link_and_stage_validation() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "task", "x", "--note", "n", "--link", "X-9")[0] == 1
        assert lrun(repo, "add", "stage", "software-x", "--open")[1] == (
            "logged S-1: 01-software-x\n"
            "folder pm/stages/01-software-x/ (deliverables/ notes/ code/ chat/)\n"
        )
        lrun(repo, "add", "task", "a", "--note", "n")
        assert STORE.load(repo)["T-1"].stage == "S-1"
        lrun(repo, "add", "stage", "paper-y", "--open")
        lrun(repo, "add", "task", "b", "--note", "n")
        assert STORE.load(repo)["T-2"].stage == ""
        lrun(
            repo, "add", "task", "c", "--note", "n", "--stage", "02-paper-y",
            "--link", "T-1",
        )
        e: Any = STORE.load(repo)["T-3"]
        assert e.stage == "S-2" and e.links == ["T-1"], e
        assert lrun(repo, "add", "task", "d", "--note", "n", "--stage", "S-9")[0] == 1
        assert lrun(repo, "add", "task", "d", "--note", "n", "--stage", "T-1")[0] == 1


def test_title_length_cap() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        long: str = "w" * CONST.TITLE_MAX
        assert lrun(repo, "add", "task", long, "--note", "n")[0] == 0
        code, out = lrun(repo, "add", "task", "ab\n" + long, "--note", "n")
        assert code == 1 and "one non-empty line" in out, out  # D-549: never cut
        code, out = lrun(repo, "set", "T-1", "--title", "a\nb")
        assert code == 1 and "one non-empty line" in out, out
        lrun(repo, "add", "decision", "d" * CONST.TITLE_MAX, "--owner", "user")
        lrun(repo, "add", "stage", "software-" + "s" * (CONST.TITLE_MAX - 12), "--open")
        lrun(repo, "add", "task", "u" * CONST.TITLE_MAX, "--note", "n",
             "--owner", "user")
        lrun(repo, "start", "T-2")
        st: str = (repo / CONST.STATUS_REL).read_text()
        for ln in st.splitlines():
            if ln.startswith("- "):
                assert len(ln) <= CONST.LINE_MAX and ln.endswith("..."), ln
        assert len(jl(repo)) == 5


def test_long_title_is_cut_and_kept_in_the_note() -> None:
    """D-549: add, supersede and set --title cut a title over TITLE_MAX at the last
    word that fits, put the full text at the top of the note and say so; one word
    longer than TITLE_MAX is cut inside it; an import is still refused."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        words: str = "fix the parser " * 12  # 180 chars, spaces every few
        code, out = lrun(repo, "add", "task", words, "--note", "DELIVERABLE: x")
        assert code == 0 and CONST.TITLE_CUT in out, out
        e: MODEL.Entry = STORE.load(repo)["T-1"]
        assert len(e.title) <= CONST.TITLE_MAX and words.startswith(e.title), e.title
        assert e.title.endswith(" fix the"), e.title  # 160 falls inside "parser"
        assert e.note == words.strip() + "\nDELIVERABLE: x", e.note
        # crit1 B1: a new title takes the old full-title line out of the note
        code, out = lrun(repo, "set", "T-1", "--title", "short")
        assert code == 0 and STORE.load(repo)["T-1"].note == "DELIVERABLE: x", out
        code, out = lrun(repo, "set", "T-1", "--title", words)
        assert STORE.load(repo)["T-1"].note == words.strip() + "\nDELIVERABLE: x", out
        other: str = "rename it " * 20
        lrun(repo, "set", "T-1", "--title", other, "--note", "more")
        assert STORE.load(repo)["T-1"].note == (
            other.strip() + "\nDELIVERABLE: x\nmore"
        ), STORE.load(repo)["T-1"].note
        lrun(repo, "set", "T-1", "--title", "short", "--note-replace", "keep me")
        assert STORE.load(repo)["T-1"].note == "keep me"
        lrun(repo, "set", "T-1", "--title", words, "--note", "n")  # restore for below
        lrun(repo, "set", "T-1", "--note-replace", "DELIVERABLE: x")
        lrun(repo, "set", "T-1", "--title", words)  # the full line again, once
        assert STORE.load(repo)["T-1"].note == words.strip() + "\nDELIVERABLE: x"
        code, out = lrun(
            repo, "add", "task", "w" * (CONST.TITLE_MAX + 5), "--note", "n"
        )
        assert code == 0 and STORE.load(repo)["T-2"].title == "w" * CONST.TITLE_MAX, out
        code, out = lrun(repo, "set", "T-2", "--title", "short " * 30)
        assert code == 0 and CONST.TITLE_CUT in out, out
        e = STORE.load(repo)["T-2"]
        assert e.title.endswith("short") and len(e.title) <= CONST.TITLE_MAX, e.title
        assert e.note.startswith(("short " * 30).strip() + "\n"), e.note
        lrun(repo, "set", "T-2", "--title", "short " * 30)  # again: kept once
        assert STORE.load(repo)["T-2"].note == e.note
        lrun(repo, "add", "decision", "keep it", "--owner", "user", "--desc", "d")
        code, out = lrun(repo, "supersede", "D-1", "keep " * 40, "--owner", "user")
        assert code == 0 and CONST.TITLE_CUT in out, out
        e = STORE.load(repo)["D-2"]
        assert len(e.title) <= CONST.TITLE_MAX and e.note.startswith("keep keep"), e
        code, out = lrun(repo, "add", "task", "plain", "--note", "n")
        assert code == 0 and CONST.TITLE_CUT not in out, out
        # crit1 R2-1 (case H): a long first line no cut wrote stays on a retitle
        plan: str = "Parser rewrite plan: " + "step " * 35
        code, out = lrun(repo, "add", "task", "Parser", "--note",
                         plan + "\nDELIVERABLE: x")
        tid: str = out.split()[1].rstrip(":")  # "logged T-n: Parser ..."
        kept: str = STORE.load(repo)[tid].note
        assert len(kept.splitlines()[0]) > CONST.TITLE_MAX, kept
        code, out = lrun(repo, "set", tid, "--title", "Parser v2")
        assert code == 0 and "title, note" not in out, out
        assert STORE.load(repo)[tid].note == kept, STORE.load(repo)[tid].note


def test_title_that_starts_with_an_id_gets_a_hint() -> None:
    """T-563: the viewer does not show the ids at the start of such a title in front
    (`ownTitle` in ui/src/lib/ledger.ts, the same shapes there); `rk add` says so,
    and adds it."""
    cut: list[tuple[str, str]] = [
        ("DB-268: build X", "DB-268"),
        ("DB-268/D-556: X", "DB-268"),
        ("DB-268, D-556: X", "DB-268"),
        ("DB-218 + DB-219: join 0.3.1", "DB-218"),
        ("DB-1 and DB-2: X", "DB-1"),
        ("DB-1 DB-2: X", "DB-1"),
        ("DB-273..276: X", "DB-273"),
        ("DB-273..DB-275: X", "DB-273"),
        ("DB-179 marker: no change", "DB-179"),
        ("DF-8 dropped: no optional fast JSON parser", "DF-8"),
        ("S-10 stays open past 0.3.2: renamed", "S-10"),
        ("DB-224, DB-225 join 0.3.1: x", "DB-224"),
        ("S-10 signed off: close the stage", "S-10"),
        ("T-501 a: b: c", "T-501"),
        ("DB-1 UTF-8 check: x", "DB-1"),  # "F-8" inside a word is no id
    ]
    whole: list[str] = [
        "DB-222 folds into T-333: one shared teammate check",  # an id among the words
        "DB-224 joins 0.3.1 in T-335: exp21 fixes the race",
        "DB-23 (4): imported",  # the words begin with a bracket
        "DB-23 [new]: imported",
        "DB-1 0.3.1: x",  # or hold no letter
        "D-304 re-test of the whole thing after the new build: passes",
        "DB-1:",
        "DB-1: ",
        "DB-179 marker: ",
        "DB-1:no blank",
        "D-254 asks only for a check",
        "DB-218 + DB-219 join 0.3.1",
        "fix DB-2: the loader",
        "DB-268's rule: keep",
        "UTF-8-safe names: yes",
        "UTF-8: x",  # no prefix of the kit
        "SHA-256: x",
        "X-3: a type the project added",
        "build X",
    ]
    for title, first in cut:
        assert INPUTS.title_lead(title) == first, title
    for title in whole:
        assert INPUTS.title_lead(title) == "", title
    for p in ("T", "D", "DF", "F", "DB", "H", "S", "E"):
        assert INPUTS.title_lead(f"{p}-3: x") == f"{p}-3", p
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        err: io.StringIO = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = lrun(repo, "add", "task", "DB-268: build X", "--note", "n")
        assert code == 0 and out == "logged T-1: DB-268: build X (no stage)\n", out
        assert err.getvalue() == (
            "hint: the title starts with DB-268; begin with words and give the "
            "other entry with --link\n"
        ), err.getvalue()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = lrun(repo, "add", "task", "build X", "--note", "n")
        assert code == 0 and "hint:" not in err.getvalue(), err.getvalue()


def test_links_alias_start_reopen_desc_show_field() -> None:
    """T-422: --links is --link and a value may list ids A,B; start and reopen take
    --desc; show --field NAME prints one field plain; brief-check reads a FILE."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "decision", "a", "--owner", "user")  # D-1
        lrun(repo, "add", "decision", "b", "--owner", "user")  # D-2
        code, out = lrun(repo, "add", "task", "t", "--note", "n", "--links", "D-1,D-2")
        assert code == 0 and STORE.load(repo)["T-1"].links == ["D-1", "D-2"], out
        code, out = lrun(repo, "set", "T-1", "--links", "D-2", "--link", "D-1")
        assert code == 0 and STORE.load(repo)["T-1"].links == ["D-1", "D-2"], out
        code, out = lrun(repo, "add", "task", "u", "--note", "n", "--links", "D-1,X-9")
        assert code == 1 and "--link X-9" in out, out
        code, out = lrun(repo, "start", "T-1", "--desc", "now with a desc")
        assert code == 0 and STORE.load(repo)["T-1"].desc == "now with a desc", out
        code, out = lrun(repo, "start", "T-1", "--desc", "a newer desc")
        assert code == 0 and "desc recorded" in out, out
        assert STORE.load(repo)["T-1"].desc == "a newer desc"
        lrun(repo, "close", "T-1", "--note", "done")
        code, out = lrun(repo, "reopen", "T-1", "--note", "more", "--desc", "again")
        assert code == 0 and STORE.load(repo)["T-1"].desc == "again", out
        assert lrun(repo, "show", "T-1", "--field", "desc") == (0, "again\n")
        assert lrun(repo, "show", "T-1", "--field", "links") == (0, "D-1\nD-2\n")
        assert lrun(repo, "show", "T-1", "--field", "status") == (0, "open\n")
        assert lrun(repo, "show", "T-1", "--field", "reason") == (0, "more\n")
        assert lrun(repo, "show", "T-1", "--field", "label") == (0, "")
        code, out = lrun(repo, "show", "T-1", "D-1", "--field", "title")
        assert (code, out) == (0, "T-1:\nt\nD-1:\na\n"), out
        code, out = lrun(repo, "show", "T-1", "--field", "nope")
        assert code == 1 and "--field nope: no such field; known: " in out, out
        brief: Path = Path(d) / "brief.md"
        brief.write_text("DELIVERABLE: x\nTASK: T-1\n", encoding="utf-8")
        code, out = lrun(repo, "brief-check", str(brief))
        assert code == 0 and STORE.load(repo)["T-1"].status == "running", out
        code, out = lrun(repo, "brief-check", str(Path(d) / "none.md"))
        assert code == 1 and "brief-check " in out, out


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
        e: Any = STORE.load(repo)["T-1"]
        assert out == "closed T-1: loader works (no stage)\n", out
        assert e.status == "done" and e.refs == ["a.md", "b.md"], e
        assert lrun(repo, "close", "T-1", "--note", "again")[0] == 1
        assert lrun(repo, "start", "T-1")[0] == 1  # use reopen
        lrun(repo, "add", "task", "B", "--note", "n")
        lrun(repo, "drop", "T-2", "--note", "not needed")
        assert STORE.load(repo)["T-2"].status == "dropped"
        lrun(repo, "reopen", "T-2", "--note", "needed after all")
        e = STORE.load(repo)["T-2"]
        assert e.status == "open" and e.note == "n\nnot needed\nneeded after all", e
        assert lrun(repo, "reopen", "T-2", "--note", "x")[0] == 1  # already open
        code, out = lrun(repo, "start", "T-2", "--owner", "sr2")
        assert code == 0 and STORE.load(repo)["T-2"].owner == "sr2", out
        long: str = "x" * 70 + "\nsecond line"
        out = lrun(repo, "close", "T-2", "--note", long)[1]
        assert out == f"closed T-2: {'x' * 60} (no stage)\n", out
        assert lrun(repo, "close", "T-9", "--note", "x")[0] == 1  # unknown id


def test_close_refuses_stage_and_decision() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        code, out = lrun(repo, "close", "S-1", "--note", "x")
        assert code == 1 and "stage-close" in out, out
        assert lrun(repo, "drop", "S-1", "--note", "x")[0] == 1
        assert lrun(repo, "reopen", "S-1", "--note", "x")[0] == 1
        lrun(repo, "add", "decision", "use dE00", "--owner", "user")
        code, out = lrun(repo, "close", "D-1", "--note", "x")
        assert code == 1 and "supersede" in out, out
        assert lrun(repo, "drop", "D-1", "--note", "revoked")[0] == 0
        assert STORE.load(repo)["D-1"].status == "dropped"
        code, out = lrun(repo, "reopen", "D-1", "--note", "x")
        assert code == 1 and "supersede or drop" in out, out
        n: int = len(jl(repo))
        code, out = lrun(repo, "start", "S-1")
        assert code == 1 and "stage-close" in out, out
        assert STORE.load(repo)["S-1"].status == "open"
        code, out = lrun(repo, "add", "decision", "q?", "--owner", "user",
                         "--status", "open")
        assert code == 1 and "deferred" in out, out
        assert lrun(
            repo, "add", "stage", "software-s", "--open", "--status", "done"
        )[0] == 1
        assert len(jl(repo)) == n
        assert lrun(
            repo, "add", "stage", "old", "--status", "done", "--imported",
            "--source", "a:1",
        )[0] == 0


def test_closed_stage_takes_no_open_entry() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-a", "--open")
        lrun(repo, "add", "task", "t", "--note", "n")
        lrun(repo, "add", "deferred", "later")
        lrun(repo, "close", "T-1", "--note", "ok")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        lrun(repo, "add", "stage", "software-b", "--open")
        lrun(repo, "add", "task", "u", "--note", "n")  # T-2, stage S-2
        n: int = len(jl(repo))
        code, out = lrun(repo, "add", "task", "late", "--note", "n", "--stage", "S-1")
        assert code == 1 and "S-1 is closed" in out, out
        assert lrun(repo, "set", "T-2", "--stage", "S-1")[0] == 1
        code, out = lrun(repo, "reopen", "T-1", "--note", "again")
        assert code == 1 and "set T-1 --stage" in out, out
        assert len(jl(repo)) == n
        code, out = lrun(
            repo, "add", "task", "x", "--note", "n", "--stage", "S-1",
            "--status", "done",
        )
        assert code == 0, out  # created closed: allowed
        assert lrun(repo, "set", "T-1", "--stage", "S-2")[0] == 0  # T-1 is done
        assert lrun(repo, "reopen", "T-1", "--note", "again")[0] == 0
        assert lrun(repo, "list", "--stage", "S-1")[1].startswith("open 1 ")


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
            e: Any = STORE.load(repo)[eid]
            assert e.stage == "S-1" and e.status == "open", e
        code, out = lrun(repo, "add", "debt", "found later", "--stage", "S-1")
        assert code == 0 and out == "logged DB-2: found later (stage S-1)\n", out
        rows: Path = write_rows(
            Path(d),
            [{"type": "fetch", "title": "old", "source": "B:1", "stage": "S-1"}],
        )
        assert lrun(repo, "import", str(rows))[0] == 0  # the backfill case
        assert STORE.load(repo)["F-2"].stage == "S-1"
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
        assert STORE.load(repo)["T-1"].stage == "S-2"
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
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 1  # done


def test_closed_stage_declared_type_and_import_rows() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        (repo / "pm/kinds/k.md").write_text("<!-- rk:type sample SM -->\n")
        lrun(repo, "add", "stage", "paper-x", "--open")  # S-1
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        lrun(repo, "add", "stage", "paper-y", "--open")  # S-2
        # a declared type is a non-task: open entries go into the done stage
        code, out = lrun(repo, "add", "sample", "a", "--stage", "S-1")
        assert code == 0 and out == "logged SM-1: a (stage S-1)\n", out
        lrun(repo, "add", "sample", "b")  # SM-2, default stage S-2
        code, out = lrun(repo, "set", "SM-2", "--stage", "S-1")
        assert code == 0 and out == "updated SM-2: stage (stage S-1)\n", out
        assert lrun(repo, "start", "SM-1")[0] == 0
        assert lrun(repo, "drop", "SM-2", "--note", "x")[0] == 0
        code, out = lrun(repo, "reopen", "SM-2", "--note", "back")  # from dropped
        assert code == 0 and out == "reopened SM-2: back (stage S-1)\n", out
        # import rows: a running non-task passes, an open or running task does not
        rows: Path = write_rows(root, [
            {"type": "debt", "title": "d", "source": "A:1", "stage": "S-1",
             "status": "running"},
            {"type": "sample", "title": "s", "source": "A:2", "stage": "S-1"},
            {"type": "task", "title": "t", "source": "A:3", "stage": "S-1",
             "status": "running"},
            {"type": "task", "title": "u", "source": "A:4", "stage": "S-1"},
        ])
        code, out = lrun(repo, "import", str(rows), "--dry-run")
        out = out.replace(f"{root}{os.sep}", "")  # the errors start with the file path
        assert code == 1 and out == (
            "rows.jsonl:3: S-1 is closed (done); a running task cannot go into it: "
            "pass --stage with an open stage\n"
            "rows.jsonl:4: S-1 is closed (done); an open task cannot go into it: "
            "pass --stage with an open stage\n"
        ), out
        out = lrun(repo, "list", "--stage", "S-1", "--all")[1]
        assert len(out.splitlines()) == 4, out  # head, D-1, SM-1, SM-2: no import


def test_supersede() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "decision", "metric dE76", "--owner", "user")
        n: int = len(jl(repo))
        code, out = lrun(repo, "supersede", "D-1", "metric dE00", "--owner", "user")
        s: dict[str, Any] = STORE.load(repo)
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
            what: str = "add decision" if cmd[0] == "add" else "supersede"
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
        assert not {"then", "because"} & set(STORE.load(repo)["D-2"].extra)
        rows: Path = write_rows(Path(d), [
            {"type": "decision", "title": "older", "source": "A:2", "owner": "user",
             "note": "n"},
        ])
        assert lrun_raw(repo, "import", str(rows))[0] == 0
        assert STATUS.decision_state(STORE.load(repo), STORE.load(repo)["D-3"]) == (
            "not recorded then"
        )
        # no other type takes them
        for typ in ("task", "debt", "stage"):
            for opt in (("--then", "D-1"), ("--then-task", "t"), ("--because", "b"),
                        ("--rejected", "r")):
                out = raw_refused(
                    repo, "add", typ, "software-x", "--note", "n", "--desc", "d", *opt
                )
                assert "only on a decision" in out, (typ, opt, out)


def test_then_forms() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        lrun(repo, "add", "task", "a", "--note", "n", "--label", "01/W1")
        lrun(repo, "add", "debt", "b")
        lrun(repo, "add", "deferred", "c")
        lrun(repo, "add", "fetch", "p")
        code, out = dec(repo, "x", "--then", "T-1,DB-1", "--rejected", "do it by hand")
        assert (code, out) == (
            0, "logged D-1: x (stage S-1)\n  then: T-1 open, DB-1 open\n"
        ), out
        e: Any = STORE.load(repo)["D-1"]
        assert e.extra["then"] == "T-1, DB-1" and e.links == ["T-1", "DB-1"], e
        assert e.extra["because"] == "said so", e
        assert e.extra["rejected"] == "do it by hand", e
        assert MODEL.then_ids(e) == ["T-1", "DB-1"]
        # labels and stage codes are stored as ids, repeated ones once, links are kept
        assert dec(repo, "y", "--link", "F-1", "--then", "01/W1", "--then",
                   "DF-1, 01 ,T-1")[0] == 0
        e = STORE.load(repo)["D-2"]
        assert e.extra["then"] == "T-1, DF-1, S-1", e
        assert e.links == ["F-1", "T-1", "DF-1", "S-1"], e
        for given, stored in (
            ("later:spec section 5", "later: spec section 5"),
            ("later: spec, T-1 and\nsection 5 ", "later: spec, T-1 and section 5"),
            ("nothing:already so", "nothing: already so"),
            ("Nothing: see https://x.invalid", "nothing: see https://x.invalid"),
        ):
            code, out = dec(repo, "z", "--then", given)
            e = list(STORE.load(repo).values())[-1]
            assert code == 0 and e.extra["then"] == stored, (given, out, e)
            assert out.endswith(f"\n  then: {stored}\n"), out
            assert MODEL.then_ids(e) == [] and e.links == [], e
        base: tuple[str, ...] = (
            "add", "decision", "no", "--owner", "user", "--desc", "d", "--because", "b"
        )
        for argv, want in (
            (("--then", "nothing"), "nothing"), (("--then", "later"), "later"),
            (("--then", "nothing: "), "nothing"), (("--then", ""), "--then"),
            (("--then", " , "), "--then"), (("--then", "later:<place>"), "placeholder"),
            (("--then", "D-1"), "D-1 is a decision"),
            (("--then", "F-1"), "F-1 is a fetch"),
            (("--then", "T-99"), "--then T-99: no such entry"),
            (("--then", "T-1,T-99"), "T-99"),
            (("--then", "T-1", "--then", "later:x"), "alone"),
            (("--then", "nothing:x", "--then", "DB-1"), "alone"),
            (("--then", "nothing:x", "--then", "later:y"), "alone"),
            (("--then", "nothing:x", "--then-task", "t"), "alone"),
        ):
            out = raw_refused(repo, *base, *argv)
            assert want in out, (argv, out)
        # supersede takes the same forms
        code, out = lrun_raw(
            repo, "supersede", "D-1", "x2", "--owner", "user", "--desc", "d",
            "--because", "b", "--then", "DB-1", "--rejected", "r",
        )
        assert code == 0 and out.endswith(
            "(supersedes D-1; stage S-1)\n  then: DB-1 open\n"
        ), out
        e = list(STORE.load(repo).values())[-1]
        assert e.links == ["D-1", "DB-1"] and e.extra["then"] == "DB-1", e
        assert (e.extra["because"], e.extra["rejected"]) == ("b", "r"), e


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
        s: dict[str, Any] = STORE.load(repo)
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
        s = STORE.load(repo)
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
        s = STORE.load(repo)
        assert code == 0 and s["D-2"].status == "superseded", out
        assert s["D-3"].extra["then"] == "T-4" and s["T-4"].links == ["D-3"], s


def test_then_task_goes_to_an_open_stage() -> None:
    """A decision of a closed stage gets its task in the stage that is open now."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        assert dec(repo, "x", "--then", "later:the next stage")[0] == 0
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")[0] == 0
        assert lrun_raw(repo, "set", "D-1", "--then-task", "a")[0] == 0
        assert STORE.load(repo)["T-1"].stage == ""  # no stage is open
        lrun(repo, "add", "stage", "software-y", "--open")
        code, out = lrun_raw(repo, "set", "D-1", "--then-task", "b")
        assert code == 0 and STORE.load(repo)["T-2"].stage == "S-2", out


def test_decision_state() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))

        def state_of(eid: str) -> str:
            s: dict[str, Any] = STORE.load(repo)
            return str(STATUS.decision_state(s, s[eid]))

        for t in ("a", "b", "c"):
            lrun(repo, "add", "task", t, "--note", "n")
        dec(repo, "one", "--then", "T-1")
        dec(repo, "two", "--then", "T-1,T-2")
        dec(repo, "later", "--then", "later:the spec")
        dec(repo, "nothing", "--then", "nothing:so it is")
        assert [state_of(f"D-{k}") for k in range(1, 5)] == [
            "to do", "to do", "to do", "nothing to do"
        ]
        for cmd in ("start", "staged"):  # begun or not landed is not carried out
            lrun(repo, cmd, "T-1", *(("--note", "n") if cmd == "staged" else ()))
            assert state_of("D-1") == "to do", cmd
        lrun(repo, "land", "T-1", "--note", "n")
        assert state_of("D-1") == "carried out"
        assert state_of("D-2") == "to do"  # D-540: one of two parts is done
        lrun(repo, "shelve", "T-2", "--note", "n")
        assert state_of("D-2") == "partly dropped"
        lrun(repo, "reopen", "T-2", "--note", "n")
        assert state_of("D-2") == "to do"
        lrun(repo, "drop", "T-2", "--note", "n")
        assert state_of("D-2") == "partly dropped"
        # a dropped part beside an open one: there is still something to do
        dec(repo, "both", "--then", "T-2,T-3")
        assert state_of("D-5") == "to do"
        # a stage carries a decision too: planned and open are to do
        lrun(repo, "add", "stage", "software-x")
        dec(repo, "stage", "--then", "S-1")
        assert state_of("D-6") == "to do"
        lrun(repo, "stage-open", "S-1")
        assert state_of("D-6") == "to do"
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-7")
        assert state_of("D-6") == "carried out"
        # an entry of an older kit, and a task shown with its shelved stage
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(ev_line("D-8", "old style", "decision", "done"))
        assert state_of("D-8") == "not recorded then"
        lrun(repo, "add", "stage", "software-y")
        lrun(repo, "add", "task", "in it", "--note", "n", "--stage", "S-2")
        dec(repo, "parked", "--then", "T-4")
        assert state_of("D-9") == "to do"
        lrun(repo, "set", "S-2", "--status", "shelved", "--note", "not now")
        assert state_of("D-9") == "partly dropped"


def test_later_is_settled_with_set() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "a", "--note", "n")
        dec(repo, "x", "--then", "later:the spec")
        code, out = lrun_raw(repo, "set", "D-1", "--then", "T-1")
        assert (code, out) == (
            0, "updated D-1: then, links (no stage)\n  then: T-1 open\n"
        ), out
        e: Any = STORE.load(repo)["D-1"]
        assert e.extra["then"] == "T-1" and e.links == ["T-1"], e
        shown: str = lrun(repo, "show", "D-1")[1]
        assert "then=later: the spec" in shown and "then=T-1" in shown, shown
        assert "\nthen: T-1\n" in shown, shown
        code, out = lrun_raw(
            repo, "set", "D-1", "--then-task", "b", "--because", "new", "--rejected",
            "r", "--link", "T-1",
        )
        assert code == 0 and out == (
            "updated D-1: links, because, rejected, then (no stage)\n"
            "  then: T-2 open\n"
        ), out
        s: dict[str, Any] = STORE.load(repo)
        e = s["D-1"]
        assert e.extra["then"] == "T-2" and e.links == ["T-1", "T-2"], e
        assert (e.extra["because"], e.extra["rejected"]) == ("new", "r"), e
        assert s["T-2"].links == ["D-1"] and s["T-2"].note == "from D-1", s["T-2"]
        # one option alone changes nothing else and prints no `then:` line
        code, out = lrun_raw(repo, "set", "D-1", "--because", "newer")
        assert (code, out) == (0, "updated D-1: because (no stage)\n"), out
        assert STORE.load(repo)["D-1"].extra["then"] == "T-2"
        dec(repo, "y", "--then", "later:the spec")
        for argv, want in (
            (("T-1", "--then", "T-2"), "only on a decision"),
            (("T-1", "--because", "b"), "only on a decision"),
            (("D-1", "--then", "D-2"), "D-2 is a decision"),
            (("D-1", "--then", "nothing"), "nothing"),
            (("D-1", "--because", ""), "--because needs text"),
            (("D-1", "D-2", "--then", "T-1"), "--then sets one entry"),
            (("D-1", "D-2", "--then-task", "t"), "--then-task sets one entry"),
            (("D-1", "D-2", "--because", "b"), "--because sets one entry"),
            (("D-1", "D-2", "--rejected", "b"), "--rejected sets one entry"),
        ):
            out = raw_refused(repo, "set", *argv)
            assert want in out, (argv, out)
        assert "--then" in raw_refused(repo, "set", "D-1")  # "nothing to set" names it


def test_then_stage_is_no_sign_off() -> None:
    """--then S-1 links the stage that carries a decision out; that link is not the
    sign-off that stage-close asks for."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        assert dec(repo, "build it", "--then", "S-1")[0] == 0
        assert STORE.load(repo)["D-1"].links == ["S-1"]
        out: str = raw_refused(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert "D-1 names S-1 in --then" in out, out
        assert "--then" in out and "--because" in out, out  # the shown command works
        assert dec(repo, "ok", "--then", "nothing:it is done", "--link", "S-1")[0] == 0
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")[0] == 0


def test_set_then_takes_the_old_stage_out() -> None:
    """A stage that only the old --then named leaves the links with it, so a decision
    that once was carried out by a stage does not sign that stage off. Every other
    id stays: a link given by hand is not lost."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        for t in ("a", "b", "c"):
            lrun(repo, "add", "task", t, "--note", "n")

        def links() -> list[str]:
            return STORE.load(repo)["D-1"].links

        assert dec(repo, "build it", "--then", "S-1", "--link", "T-3")[0] == 0
        assert lrun_raw(repo, "set", "D-1", "--then", "T-1")[0] == 0
        assert links() == ["T-3", "T-1"], links()
        lrun(repo, "close", "T-1", "T-2", "T-3", "--note", "n")
        out: str = raw_refused(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert "D-1 does not link S-1" in out, out
        # a task, a debt and a deferred stay, whether --link or --then named them
        lrun(repo, "add", "debt", "x")
        lrun(repo, "add", "deferred", "y")
        lrun_raw(repo, "set", "D-1", "--then", "T-3,DB-1,DF-1")
        assert links() == ["T-3", "T-1", "DB-1", "DF-1"], links()
        lrun_raw(repo, "set", "D-1", "--then", "T-2")
        assert links() == ["T-3", "T-1", "DB-1", "DF-1", "T-2"], links()
        # a stage that stays is kept, one that --link gives in the same call too
        lrun_raw(repo, "set", "D-1", "--then", "S-1")
        lrun_raw(repo, "set", "D-1", "--then", "S-1,T-2")
        assert links()[-1] == "S-1", links()
        lrun_raw(repo, "set", "D-1", "--then", "T-2", "--link", "S-1")
        assert links()[-1] == "S-1", links()
        # a text names nothing: the old stage leaves as well; other fields leave links
        lrun_raw(repo, "set", "D-1", "--then", "S-1")
        lrun_raw(repo, "set", "D-1", "--because", "newer")
        assert links()[-1] == "S-1", links()
        code, out = lrun_raw(repo, "set", "D-1", "--then", "later:the spec")
        assert (code, links()) == (0, ["T-3", "T-1", "DB-1", "DF-1", "T-2"]), (
            out, links())
        assert out.startswith("updated D-1: then, links "), out


# ---- D-641: events: something happened or was said, and that is all


def test_event_needs_only_a_title() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        code, out = lrun_raw(repo, "add", "event", "compact first")
        assert (code, out) == (0, "logged E-1: compact first (event, stage S-1)\n"), out
        e: Entry = STORE.load(repo)["E-1"]
        assert (e.type, e.status, e.stage, e.desc) == ("event", "done", "S-1", ""), e
        assert "checked" not in e.extra and STATUS.proof(e) == "", e
        assert "checked" not in lrun_raw(repo, "show", "E-1")[1]
        # what it may carry: an owner, a link, the pin, a desc
        out = lrun_raw(repo, "add", "event", "we ship on friday", "--owner", "user",
                       "--link", "E-1", "--pin", "--desc", "Said in the call.")[1]
        assert out == "logged E-2: we ship on friday (event, stage S-1)\n", out
        e = STORE.load(repo)["E-2"]
        assert e.owner == "user" and e.links == ["E-1"] and e.extra["pin"] is True, e
        # it is over when it is logged: no open status, no decision option
        for st in ("open", "running"):
            out = raw_refused(repo, "add", "event", "x", "--status", st)
            assert "an event has happened" in out and "add task" in out, out
        out = raw_refused(repo, "add", "event", "x", "--then", "nothing:n")
        assert "'x' is an event: " in out and "only on a decision" in out, out
        for cmd in ("close", "reopen", "shelve", "staged"):
            out = raw_refused(repo, cmd, "E-1", "--note", "n", "--desc", "d")
            assert "E-1" in out, (cmd, out)
        out = raw_refused(repo, "reopen", "E-1", "--note", "n")
        assert "E-1 is an event" in out and "rk drop E-1" in out, out
        # logged by mistake: drop, without a desc
        assert lrun_raw(repo, "drop", "E-1", "--note", "never said")[0] == 0
        assert STORE.load(repo)["E-1"].status == "dropped"


def test_event_records_commits() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        (repo / "one.txt").write_text("1\n")
        commit_all(repo)
        one: str = head_of(repo)
        (repo / "two.txt").write_text("2\n")
        commit_all(repo)
        two: str = head_of(repo)
        code, out = lrun_raw(repo, "add", "event", "typos", "--commit", one,
                             "--commit", two[:10])
        assert code == 0, out
        e: Entry = STORE.load(repo)["E-1"]
        assert [x["path"] for x in e.files] == ["one.txt", "two.txt"], e.files
        assert len(e.commits) == 2 and one.startswith(e.commits[0]), e.commits
        out = raw_refused(repo, "add", "event", "x", "--commit", "deadbeef")
        assert "deadbeef" in out, out
        out = raw_refused(repo, "add", "task", "x", "--note", "n", "--desc", "d",
                          "--commit", one)
        assert "--commit" in out and "add event" in out, out


def test_event_type_declared_by_the_project() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        kind: Path = repo / "pm/kinds/k.md"
        assert MODEL.known_types(repo)["event"] == CONST.BUILTIN_TYPES["event"] == "E"
        # its own type `event`: an ordinary type of the project, as before
        for prefix in ("EV", "E"):
            kind.write_text(f"<!-- rk:type event {prefix} -->\n")
            assert MODEL.known_types(repo)["event"] == prefix, prefix
            out: str = raw_refused(repo, "add", "event", "fair")
            assert "--desc" in out, out
            assert lrun_raw(repo, "add", "event", "fair", "--desc", "d")[0] == 0
            eid: str = f"{prefix}-1"
            assert STORE.load(repo)[eid].status == "open", eid
            assert lrun_raw(repo, "close", eid, "--note", "n", "--checked", "c")[0] == 0
            assert STATUS.proof(STORE.load(repo)[eid]) == "c", eid
            assert lrun_raw(repo, "reopen", eid, "--note", "n")[0] == 0
        lrun(repo, "add", "decision", "use tabs", "--owner", "user")
        out = raw_refused(repo, "set", "D-1", "--type", "event")
        assert "pm/kinds/k.md:1 declares <!-- rk:type event E -->" in out, out
        # its own type with the prefix E: rk's event takes EV
        kind.write_text("<!-- rk:type exam E -->\n")
        types: dict[str, str] = MODEL.known_types(repo)
        assert (types["exam"], types["event"]) == ("E", "EV"), types
        out = lrun(repo, "add", "exam", "algebra")[1]
        assert out == "logged E-2: algebra (no stage)\n", out
        out = lrun_raw(repo, "add", "event", "said so")[1]
        assert out == "logged EV-2: said so (event, no stage)\n", out
        # both prefixes taken: a free one, no error; another clash stays refused
        kind.write_text("<!-- rk:type exam E -->\n<!-- rk:type evening EV -->\n")
        types = MODEL.known_types(repo)
        assert len(set(types.values())) == len(types), types
        assert (types["exam"], types["evening"]) == ("E", "EV"), types
        kind.write_text("<!-- rk:type exam E -->\n<!-- rk:type essay E -->\n")
        assert "k.md:2" in raw_refused(repo, "add", "event", "x")


def test_event_import_row() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        rows: Path = write_rows(Path(d), [
            {"type": "event", "title": "we met", "source": "A:1", "owner": "user"},
        ])
        code, out = lrun_raw(repo, "import", str(rows))
        assert code == 0 and "event: 1 (done 1) E-1..E-1" in out, out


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
        state: dict[str, Entry] = STORE.load(repo)
        assert state["D-1"].type == state["D-2"].type == "event", state
        listed: str = lrun_raw(repo, "list", "--type", "decision", "--all")[1]
        assert "D-3" in listed and "D-1" not in listed and "D-2" not in listed, listed
        assert "D-1" in lrun_raw(repo, "list", "--type", "event", "--all")[1]
        assert lrun(repo, "add", "decision", "next", "--owner", "lead")[1].startswith(
            "logged D-4")  # the numbers of the events stay taken
        # the same type again changes nothing
        assert lrun_raw(repo, "set", "D-1", "--type", "event")[1] == (
            "unchanged D-1 (stage S-1)\n")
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
        e: Entry = STORE.load(repo)["D-1"]
        assert (e.type, e.extra["because"]) == ("decision", "b"), e
        # an event has no desc: asked for, unless given now
        lrun_raw(repo, "add", "event", "never push")
        out = raw_refused(repo, "set", "E-1", "--type", "decision", *back)
        assert "needs --desc" in out, out
        code, out = lrun_raw(repo, "set", "E-1", "--type", "decision", "--owner",
                             "user", "--desc", "Nobody pushes but me.", *back)
        assert code == 0 and STORE.load(repo)["E-1"].type == "decision", out
        assert "--then" in raw_refused(repo, "set", "D-2", "--then", "T-1")
        # only between these two
        for i, what in (("T-1", "a task"), ("S-1", "a stage")):
            for to in ("event", "decision"):
                out = raw_refused(repo, "set", i, "--type", to)
                assert f"{i} is {what}" in out, (i, to, out)
        # one refused entry refuses the whole call
        raw_refused(repo, "set", "D-3", "T-1", "--type", "event")
        assert STORE.load(repo)["D-3"].type == "decision"


def test_set_type_protects() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        for t, more in (
            ("spec approved", ("--label", "01/SPEC")),
            ("0.1.0 is out", ("--milestone", "0.1.0")),
            ("ship it", ("--link", "S-1")),
            ("old rule", ()),
            ("plain", ("--link", "S-1", "--label", "01/W1")),
        ):
            lrun(repo, "add", "decision", t, "--owner", "user", *more)
        lrun(repo, "supersede", "D-4", "new rule", "--owner", "user")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-3")[0] == 0
        for i, why in (
            ("D-1", "label 01/SPEC"), ("D-2", "milestone 0.1.0"),
            ("D-3", "signed off S-1"), ("D-4", "superseded by D-6"),
            ("D-6", "supersedes D-4"),
        ):
            out: str = raw_refused(repo, "set", i, "--type", "event")
            assert f"{i} stays a decision: " in out and why in out, (i, out)
        # a stage link alone and another label protect nothing
        assert lrun_raw(repo, "set", "D-5", "--type", "event")[0] == 0


def test_set_type_refuses_a_decision_with_work_to_do() -> None:
    """An event has no `then` that anyone reads: the work would be forgotten."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in ("a", "b"):
            lrun(repo, "add", "task", t, "--note", "n")
        lrun(repo, "close", "T-1", "--note", "n")
        dec(repo, "split it", "--then", "later:spec section 5")
        dec(repo, "two parts", "--then", "T-1,T-2")
        dec(repo, "carried out", "--then", "T-1")
        dec(repo, "nothing to do", "--then", "nothing:n")
        with (repo / CONST.LEDGER_REL).open("a") as fh:  # of an older kit: no `then`
            fh.write(ev_line("D-5", "old style", "decision", "done"))
        for i, what in (("D-1", "later: spec section 5"), ("D-2", "T-2 open")):
            out: str = raw_refused(repo, "set", i, "--type", "event")
            assert f"{i} " in out and what in out and "T-1" not in out, (i, out)
            assert f"rk set {i} --then" in out and "keep it a decision" in out, out
        # one of several refuses the call; the rest is as before
        raw_refused(repo, "set", "D-3", "D-1", "--type", "event")
        assert lrun_raw(repo, "set", "D-3", "D-4", "D-5", "--type", "event")[0] == 0
        # settled: allowed
        lrun_raw(repo, "set", "D-1", "--then", "nothing:it is in the spec")
        lrun(repo, "close", "T-2", "--note", "n")
        assert lrun_raw(repo, "set", "D-1", "D-2", "--type", "event")[0] == 0


def test_lines_name_an_event() -> None:
    """A line without the type says `event` in place of `done`; else a decision that
    became an event reads like a decision."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "decision", "zz decided", "--owner", "user")
        lrun(repo, "add", "decision", "zz became", "--owner", "user")
        lrun_raw(repo, "set", "D-2", "--type", "event")
        lrun_raw(repo, "add", "event", "zz mistake")
        lrun_raw(repo, "drop", "E-1", "--note", "n")
        lrun(repo, "add", "task", "zz task", "--note", "n", "--link", "D-1,D-2,E-1")
        want: list[str] = [
            "D-1 done: zz decided", "D-2 event: zz became", "E-1 dropped: zz mistake",
        ]
        found: list[str] = lrun(repo, "search", "zz")[1].splitlines()
        assert found == ["T-1 open: zz task", *want[::-1]], found
        shown: str = lrun(repo, "show", "T-1")[1]
        assert "linked:\n  " + "\n  ".join(want) + "\n" in shown, shown
        assert "\nstatus: done\n" in lrun(repo, "show", "D-2")[1]  # the field stays
        recent: list[str] = lrun(repo, "recent")[1].splitlines()
        assert [x.split(" ", 3)[3] for x in recent[1:]] == [
            want[2], want[1], want[0]], recent
        rows: list[str] = lrun(repo, "list", "--all", "--limit", "0")[1].splitlines()
        assert {x.split()[0]: x.split()[1] for x in rows[1:]} == {
            "T-1": "open", "D-1": "done", "D-2": "event", "E-1": "dropped"}, rows
        done: list[str] = lrun(repo, "list", "--status", "done")[1].splitlines()
        assert done[0].startswith("done 2: ") and len(done) == 3, done
        # a project's own type `event` is an ordinary one: its status is shown
        (repo / "pm/kinds/k.md").write_text("<!-- rk:type event EV -->\n")
        lrun(repo, "add", "event", "yy fair")
        lrun(repo, "close", "EV-1", "--note", "n")
        assert lrun(repo, "search", "yy")[1] == "EV-1 done: yy fair\n"
        assert " EV-1 done: yy fair" in lrun(repo, "recent", "-n", "1")[1]
        listed: str = lrun(repo, "list", "--type", "event", "--all")[1]
        assert " done " in listed and " event " not in listed, listed


def test_unreadable_kind_file_stops_no_event() -> None:
    """Then nothing counts as declared for the commands that only ask whose type
    `event` is; what needs the types themselves keeps its error."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        bad: Path = repo / "pm/kinds/k.md"
        for n, folder in ((1, False), (2, True)):  # a folder: OSError on each system
            lrun(repo, "add", "stage", "software-x", "--open")
            lrun_raw(repo, "add", "event", "never push")
            lrun_raw(repo, "add", "event", "by mistake")
            lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", f"S-{n}")
            if folder:
                bad.unlink()
                bad.mkdir()
            else:
                bad.write_bytes(b"\xff\xfe not UTF-8\n")
            assert MODEL.own_event(repo) == "", n
            try:
                MODEL.known_types(repo)
                raise AssertionError("known_types keeps its error")
            except (OSError, MODEL.LedgerError):
                pass
            said: str = f"E-{2 * n}"
            assert lrun_raw(repo, "drop", said, "--note", "n")[0] == 0
            assert f"{said} dropped: " in lrun(repo, "search", "mistake")[1]
            code, out = lrun(repo, "stage-close", f"S-{n}", "--sign-off", f"D-{n}")
            assert code == 0 and "1 event may be a decision" in out, out
            if not folder:
                bad.write_text("")  # the next round adds entries again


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
        STORE.append(
            repo, lambda s: [MODEL.make_event("lead", "set", "E-6", {"stage": ""})]
        )
        found: list[Entry] = STAGE_CLOSE.event_candidates(STORE.load(repo), "S-1")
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


def test_event_next() -> None:
    """`next`: whoever stops writes down the next step, on an event only."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out = lrun_raw(
            repo, "add", "event", "closing the gaps", "--next", "ask for\nthe sign-off")
        assert (code, out) == (0, "logged E-1: closing the gaps (event, no stage)\n")
        assert STORE.load(repo)["E-1"].extra["next"] == "ask for the sign-off"
        assert "\nnext: ask for the sign-off\n" in lrun_raw(repo, "show", "E-1")[1]
        assert lrun_raw(repo, "show", "E-1", "--field", "next") == (
            0, "ask for the sign-off\n")
        lrun_raw(repo, "add", "event", "compact")
        assert lrun_raw(repo, "show", "E-2", "--field", "next") == (0, "")
        for text, want in ((" ", "--next needs text"), ("<step>", "placeholder")):
            assert want in raw_refused(repo, "add", "event", "x", "--next", text)
        out = raw_refused(repo, "add", "task", "x", "--note", "n", "--desc", "d",
                          "--next", "y")
        assert "--next" in out and "add event" in out, out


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
        e: Entry = STORE.load(repo)["S-1"]
        assert code == 0 and e.status == "open", out
        assert (e.extra["why"], e.extra["why_by"], e.extra["why_from"]) == (
            "Loading is slow.", "agent", "D-1, D-3"), e
        assert e.links == ["D-1", "D-3"], e
        code, out = lrun_raw(repo, *add, *WHY)
        e = STORE.load(repo)["S-2"]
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
            x: dict[str, Any] = STORE.load(repo)["S-1"].extra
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
        e: Entry = STORE.load(repo)["S-1"]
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


def test_result_sentences() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        for t in ("build it", "test it", "write it"):
            lrun(repo, "add", "task", t, "--note", "n")
        lrun_raw(repo, "close", "T-1", "--note", "n", "--desc", "d", "--checked",
                 "ran it")
        lrun(repo, "drop", "T-2", "--note", "n")
        for lines, want in (
            (("a (T-1)",) * 6, "6 sentences"), (("", " "), "no sentence"),
        ):
            out: str = raw_refused(
                repo, "stage-result", "S-1", "--file", text_file(repo, *lines))
            assert want in out, out
        gone: str = str(repo / "gone.txt")
        assert "gone.txt" in raw_refused(repo, "stage-result", "S-1", "--file", gone)
        assert "--file" in raw_refused(repo, "stage-result", "S-1")
        code, out = result(repo, "--who", "exp1", "--file", text_file(
            repo, "The kit is out (T-1, D-1).", "", "  It is fast.  ",
            "Nobody asked (T-99)", "All is written (T-2,T-3, T-98)"))
        assert code == 0, out
        e: Entry = STORE.load(repo)["S-1"]
        assert core_stage.sentences(e) == [
            ("The kit is out.", ["T-1", "D-1"], ""), ("It is fast.", [], ""),
            ("Nobody asked", ["T-99"], ""),
            ("All is written", ["T-2", "T-3", "T-98"], ""),
        ], core_stage.sentences(e)
        assert e.extra["result_by"] == "exp1", e
        for want in (
            "1. The kit is out.\n   T-1 done (ran it): build it\n"
            "   D-1 done (nothing to do): start it\n2. It is fast.\n   unsupported",
            "3. Nobody asked\n   T-99 unknown\n   unsupported",
            "4. All is written\n   T-2 dropped: test it\n   T-3 open: write it\n"
            "   T-98 unknown\n   unsupported",  # one unknown record is enough
        ):
            assert want in out, (want, out)
        assert out.count("\n   unsupported") == 3, out
        assert "rk stage-result S-1 --verdicts FILE --who NAME" in out, out
        shown: str = lrun_raw(repo, "show", "S-1")[1]
        assert "\nresult_check: not checked\n" in shown, shown
        assert "\nresult: The kit is out (T-1, D-1).\\nIt is fast.\\n" in shown, shown
        assert lrun_raw(repo, "show", "S-1", "--field", "result")[1].splitlines() == [
            "The kit is out (T-1, D-1).", "It is fast.", "Nobody asked (T-99)",
            "All is written (T-2,T-3, T-98)"]
        # a record that was replaced says by what
        lrun(repo, "supersede", "D-1", "start it now", "--owner", "user")
        out = result(repo, "--file", text_file(repo, "x (D-1)"))[1]
        assert "D-1 superseded (by D-2): start it" in out, out
        # in the middle of a sentence, or with words beside them: no record
        for text in ("The kit (T-1) is out.", "It is out (see T-1).", "Out ()", "(x)"):
            result(repo, "--file", text_file(repo, text))
            assert core_stage.sentences(STORE.load(repo)["S-1"]) == [(text, [], "")], (
                text
            )


def test_turns() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        for k in range(8):
            lrun(repo, "add", "task", f"t{k}", "--note", "n")
        assert result(repo, "--turns", "D-1,T-4", "--turns", "T-4")[0] == 0
        assert STORE.load(repo)["S-1"].extra["turns"] == "D-1, T-4"
        eight: str = ",".join(f"T-{k}" for k in range(1, 9))
        for given, want in ((eight, "at most 7"), ("T-99", "--turns T-99"),
                            (" ", "--turns")):
            out: str = raw_refused(repo, "stage-result", "S-1", "--turns", given)
            assert want in out, (given, out)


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

        assert "exp1" in refused_with("exp1", "supported", "supported")
        assert "1 line" in refused_with("crit1", "supported")
        assert "3 lines" in refused_with("crit1", *("supported",) * 3)
        for bad in ("ok", "Supported", "wrong", "wrong: ", "too strong", "supported x"):
            assert "line 2" in refused_with("crit1", "supported", bad), bad
        code, out = result(repo, "--who", "crit1", "--verdicts", text_file(
            repo, "supported", "", "too strong: only once"))
        assert code == 0 and "1 of 2 sentences supported" in out, out
        assert "2. b: too strong: only once" in out, out
        e: Entry = STORE.load(repo)["S-1"]
        assert e.extra["check_by"] == "crit1", e
        assert core_stage.sentences(e) == [
            ("a", ["D-1"], "supported"), ("b", ["D-1"], "too strong: only once")], e
        # a new draft starts again, its author included
        result(repo, "--who", "crit1", "--file", text_file(repo, "c (D-1)"))
        e = STORE.load(repo)["S-1"]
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
        assert "unchecked" not in STORE.load(repo)["S-1"].extra
        # reopened: what was checked no longer covers the stage
        lrun(repo, "reopen", "S-1", "--note", "n")
        dec(repo, "ok again", "--then", "nothing:n", "--link", "S-1")
        close = ("stage-close", "S-1", "--sign-off", "D-3")
        assert "not checked" in raw_refused(repo, *close)
        assert lrun_raw(repo, *close, "--unchecked", "no\ntime")[0] == 0
        e: Entry = STORE.load(repo)["S-1"]
        assert (e.status, e.extra["unchecked"]) == ("done", "no time"), e
        shown: str = lrun_raw(repo, "show", "S-1")[1]
        assert "\nunchecked: no time\n" in shown, shown
        assert "\nresult_check: not checked\n" in shown, shown
        lrun(repo, "reopen", "S-1", "--note", "n")
        assert "\nunchecked: " not in lrun_raw(repo, "show", "S-1")[1]


def test_invented_sentence_stops_the_close() -> None:  # spec 6, point 4
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        lrun(repo, "add", "task", "Windows sandbox", "--note", "n")
        lrun(repo, "drop", "T-1", "--note", "no tester")
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        out: str = result(repo, "--file", text_file(
            repo, "Loading is fast (D-1).", "The Windows sandbox works (T-1)."))[1]
        assert "   T-1 dropped: Windows sandbox\n" in out, out  # the record says no
        result(repo, "--who", "crit1", "--verdicts", text_file(
            repo, "supported", "wrong: T-1 was dropped"))
        out = raw_refused(repo, "stage-close", "S-1", "--sign-off", "D-2")
        assert "wrong: T-1 was dropped" in out, out
        assert STORE.load(repo)["S-1"].status == "open"


def test_sentence_without_a_record_is_never_supported() -> None:  # spec 4.4, point 2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        out: str = result(repo, "--file", text_file(
            repo, "Loading is fast (D-1).", "Users like it.", "It sells (T-99)."))[1]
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


def test_origin_is_no_sign_off() -> None:
    """The decision a stage was opened from links the stage and stands in its links,
    and still does not sign it off."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x")
        dec(repo, "start it", "--then", "nothing:n", "--link", "S-1")
        assert lrun_raw(repo, "stage-open", "S-1", *WHY)[0] == 0
        assert STORE.load(repo)["S-1"].links == ["D-1"]
        close: tuple[str, ...] = (
            "stage-close", "S-1", "--unchecked", "d", "--sign-off")
        assert "D-1 is what S-1 was opened from" in raw_refused(repo, *close, "D-1")
        for argv in (("doctor", "--stage", "S-1"), ("doctor", "--start")):
            assert "D-1" not in lrun_raw(repo, *argv)[1], argv
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        assert lrun_raw(repo, *close, "D-2")[0] == 0


def test_old_stage() -> None:
    """Opened by an older kit: the close asks for the result, not for the why. A
    stage that is closed already gets both afterwards, in the ledger only."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")  # as an older kit
        lrun(repo, "add", "stage", "software-later")
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        shown: str = lrun_raw(repo, "show", "S-1")[1]
        assert "\nwhy: not recorded then\n" in shown and "\nresult" not in shown, shown
        assert "\nwhy" not in lrun_raw(repo, "show", "S-2")[1]  # not opened yet
        assert "S-2 is planned" in raw_refused(
            repo, "stage-result", "S-2", "--turns", "D-1")
        good: str = text_file(repo, "supported")
        result(repo, "--file", text_file(repo, "a (D-1)"))
        result(repo, "--who", "crit1", "--verdicts", text_file(repo, "supported"))
        code, out = lrun_raw(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and "why" not in STORE.load(repo)["S-1"].extra, out
        # its result was checked at the close: that stays, and nothing else is shut
        good = text_file(repo, "supported")
        for opt in (("--file", good), ("--verdicts", good, "--who", "crit2")):
            out = raw_refused(repo, "stage-result", "S-1", "--afterwards", *opt)
            assert "is checked and stays" in out and "--correction" in out, (opt, out)
        dec(repo, "start it", "--then", "nothing:n")
        for opt in (("--turns", "D-1"), ("--from", "D-2"), ("--why", "It was slow.")):
            assert result(repo, "--afterwards", *opt)[0] == 0, opt
        x: dict[str, Any] = STORE.load(repo)["S-1"].extra
        assert (x["why"], x["why_by"], x["why_from"], x["turns"]) == (
            "It was slow.", "afterwards", "D-2", "D-1"), x
        assert (x["result"], x["result_check"]) == ("a (D-1)", "supported"), x
        for opt in (("--turns", "D-2"), ("--from", "D-2"), ("--why", "It was old.")):
            out = raw_refused(repo, "stage-result", "S-1", "--afterwards", *opt)
            assert f"{opt[0]}: S-1 has" in out and "--correction" in out, (opt, out)


def test_a_missing_why_goes_in_while_the_stage_is_open() -> None:
    """A stage of an older kit takes its why and origin with --afterwards while it is
    open: nothing else that way, a decision as origin, and what is there stays."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        dec(repo, "start it", "--then", "nothing:n")
        lrun_raw(repo, "add", "event", "start with x")
        for slug in ("software-x", "software-y", "software-z"):
            lrun(repo, "add", "stage", slug, "--open")  # as an older kit
        lrun(repo, "add", "stage", "software-p")  # planned
        why: tuple[str, ...] = ("--why", "It was slow.")
        origin: tuple[str, ...] = ("--from", "D-1")
        out: str = raw_refused(repo, "stage-result", "S-1", *why)
        assert "after the close" not in out and "--afterwards --why" in out, out
        for more in (("--file", "a (D-1)"), ("--verdicts", "supported"),
                     ("--turns", "D-1")):
            flag, value = more
            if flag != "--turns":
                value = text_file(repo, value)
            out = raw_refused(
                repo, "stage-result", "S-1", "--afterwards", *why, flag, value)
            assert "takes --file, --verdicts and --turns without" in out, out
        out = raw_refused(
            repo, "stage-result", "S-1", "--afterwards", "--from", "E-1")
        assert "E-1 is an event" in out, out
        out = raw_refused(repo, "stage-result", "S-4", "--afterwards", *why)
        assert "S-4 is planned" in out, out
        for sid, calls in (
            ("S-1", ((*why, *origin),)), ("S-2", (why, origin)),
            ("S-3", (origin, why)),
        ):
            for call in calls:
                code, out = lrun_raw(
                    repo, "stage-result", sid, "--afterwards", *call)
                assert code == 0, (sid, call, out)
            e: Entry = STORE.load(repo)[sid]
            assert [e.status, *(e.extra[f] for f in ("why", "why_by", "why_from"))] == [
                "open", "It was slow.", "afterwards", "D-1"
            ] and "D-1" in e.links, e
        for again in (why, origin):
            out = raw_refused(repo, "stage-result", "S-1", "--afterwards", *again)
            assert "has this already" in out and "--correction" in out, out


def test_afterwards_in_any_order() -> None:
    """What a closed stage lacks goes in one by one, whatever comes first; what is
    there stays."""
    steps: dict[str, tuple[str, ...]] = {
        "why": ("--why", "It was slow."), "from": ("--from", "D-1"),
        "turns": ("--turns", "D-1"), "draft": ("--file", "a (D-1)"),
        "check": ("--who", "crit1", "--verdicts", "supported"),
    }
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        dec(repo, "start it", "--then", "nothing:n")
        orders: list[tuple[str, ...]] = [
            o for o in itertools.permutations(steps)
            if o.index("draft") < o.index("check")
        ]
        for k, order in enumerate(orders, 1):
            sid: str = f"S-{k}"
            lrun(repo, "add", "stage", f"software-x{k}", "--imported", "--source",
                 f"a:{k}", "--status", "done")
            for name in order:
                *opt, last = steps[name]
                if name in ("draft", "check"):
                    last = text_file(repo, last)
                code, out = lrun_raw(
                    repo, "stage-result", sid, "--afterwards", *opt, last)
                assert code == 0, (order, name, out)
            e: Entry = STORE.load(repo)[sid]
            assert [e.extra[f] for f in (
                "why", "why_by", "why_from", "turns", "result", "result_check"
            )] == ["It was slow.", "afterwards", "D-1", "D-1", "a (D-1)",
                   "supported"], (order, e)


def test_next_step_on_a_draft_from_before_the_close() -> None:
    """Closed unchecked with a draft: rk takes a new check only, and names no call that
    it refuses."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        assert result(repo, "--file", text_file(repo, "a (D-1)"))[0] == 0
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-1", "--unchecked", "late")
        code, out = result(repo, "--who", "crit1", "--afterwards", "--verdicts",
                           text_file(repo, "too strong: D-1"))
        assert code == 0 and "--file DRAFT" not in out, out
        assert "rk set S-1 --correction TEXT" in out, out
        raw_refused(repo, "stage-result", "S-1", "--afterwards", "--file",
                    text_file(repo, "b (D-1)"))


def test_result_afterwards() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-x", "--open")  # as an older kit
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        STORE.append(repo, lambda s: [  # an older kit closed it without a word on this
            MODEL.make_event("lead", "set", "S-1", {"unchecked": ""})])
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
        x: dict[str, Any] = STORE.load(repo)["S-1"].extra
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
        e: Entry = STORE.load(repo)["S-1"]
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
        x = STORE.load(repo)["S-2"].extra
        assert "why_by" not in x and "why" not in x, x  # nobody wrote one
        assert "\nwhy: not recorded then\n" in lrun_raw(repo, "show", "S-2")[1]
        assert not (repo / "pm/stages/old").exists()


def test_result_from_before_the_close_stays() -> None:
    """Closed with --unchecked: the text it closed with can be checked later, but not
    replaced; one without a result takes a draft."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        result(repo, "--file", text_file(repo, "a (D-1)"))
        close: tuple[str, ...] = ("stage-close", "S-1", "--sign-off")
        assert lrun_raw(repo, *close, "D-2", "--unchecked", "no time")[0] == 0
        out: str = raw_refused(repo, "stage-result", "S-1", "--afterwards", "--file",
                               text_file(repo, "b (D-1)"))
        assert "before the close" in out and "--correction" in out, out
        assert result(repo, "--who", "crit1", "--afterwards", "--verdicts",
                      text_file(repo, "supported"))[0] == 0
        x: dict[str, Any] = STORE.load(repo)["S-1"].extra
        assert (x["unchecked"], x["why_by"]) == ("", "user"), x


def checked_stage(repo: Path, *lines: str) -> None:
    """S-1 of `why_stage` with this result, every sentence `supported`."""
    result(repo, "--file", text_file(repo, *lines))
    code, out = result(repo, "--who", "crit1", "--verdicts",
                       text_file(repo, *("supported",) * len(lines)))
    assert code == 0, out


def test_verdicts_show_every_sentence() -> None:
    """The author stored another draft while the checker read the first one: the
    receipt shows which sentences the verdicts went to, records included."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        result(repo, "--file", text_file(repo, "It is built (D-1).", "b (D-1)"))
        result(repo, "--file", text_file(repo, "Everyone uses it (D-1).", "b (S-1)"))
        out: str = result(repo, "--who", "crit1", "--verdicts",
                          text_file(repo, "supported", "wrong: no"))[1]
        assert "1 of 2 sentences supported" in out, out
        assert "\n1. Everyone uses it.: supported (D-1)\n" in out, out
        assert "\n2. b: wrong: no (S-1)\n" in out, out


def test_checker_name_in_another_spelling() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        result(repo, "--who", "Exp1", "--file", text_file(repo, "a (D-1)"))
        good: str = text_file(repo, "supported")
        for who in ("Exp1", "exp1", "EXP1"):
            out: str = raw_refused(
                repo, "stage-result", "S-1", "--who", who, "--verdicts", good)
            assert "wrote the result" in out, (who, out)
        assert result(repo, "--who", "exp10", "--verdicts", good)[0] == 0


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
        assert lrun_raw(repo, *close)[0] == 0


def test_a_step_forward_is_no_change() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        lrun(repo, "add", "stage", "software-other", "--open")
        lrun(repo, "add", "stage", "software-next")
        lrun(repo, "add", "task", "goes on", "--note", "n", "--stage", "S-2")
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        checked_stage(repo, "The rest goes on (T-1, S-3).")
        for argv in (
            ("start", "T-1"), ("staged", "T-1", "--note", "n"),
            ("land", "T-1", "--note", "n"), ("stage-open", "S-3"),
        ):
            assert lrun(repo, *argv)[0] == 0, argv
        code, out = lrun_raw(repo, "stage-close", "S-1", "--sign-off", "D-2")
        assert code == 0, out


def test_close_on_a_check_out_of_date() -> None:
    """--unchecked WHY closes it; the stage shows as not checked, and the check can
    be made afterwards."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        dec(repo, "use A", "--then", "nothing:n")
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        checked_stage(repo, "A (D-2).")
        lrun(repo, "supersede", "D-2", "use B", "--owner", "user")
        code, out = lrun_raw(repo, "stage-close", "S-1", "--sign-off", "D-3",
                             "--unchecked", "no time")
        assert code == 0, out
        shown: str = lrun_raw(repo, "show", "S-1")[1]
        assert "\nunchecked: no time\n" in shown, shown
        assert "\nresult_check: not checked\n" in shown, shown
        # without a check nothing changed since it, whatever became of the record
        assert core_stage.changed_since_check(
            STORE.read_events(repo), STORE.load(repo)["S-1"]
        ) == []
        assert result(repo, "--who", "crit2", "--afterwards", "--verdicts",
                      text_file(repo, "supported"))[0] == 0
        x: dict[str, Any] = STORE.load(repo)["S-1"].extra
        assert (x["unchecked"], x["check_by"]) == ("", "crit2"), x


def test_close_names_the_result_before_the_sign_off() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)

        def refusal(gap: str) -> None:
            out: str = raw_refused(repo, "stage-close", "S-1")
            assert gap in out and "needs --sign-off" in out, out
            assert out.index(gap) < out.index("needs --sign-off"), out
            assert "show the user the result with the question" in out, out

        refusal("has no result")
        result(repo, "--file", text_file(repo, "a (D-1)"))
        refusal("not checked")


def test_unknown_record_is_never_supported() -> None:
    """One existing record beside a mistyped number is not enough."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        out: str = result(repo, "--file", text_file(
            repo, "It is built (T-99, D-1).", "Fine (D-1).", "Lost (T-98)."))[1]
        for want in ("T-99", "T-98"):
            assert f"   unsupported: {want} does not exist" in out, out
        out = raw_refused(repo, "stage-result", "S-1", "--who", "crit1", "--verdicts",
                          text_file(repo, *("supported",) * 3))
        assert "1. It is built. (T-99 does not exist)" in out, out
        assert "3. Lost. (T-98 does not exist)" in out and "Fine" not in out, out
        assert result(repo, "--who", "crit1", "--verdicts", text_file(
            repo, "wrong: T-99?", "supported", "too strong: T-98?"))[0] == 0


def test_origin_of_a_closed_stage() -> None:
    """The day's arrangement that opened an old stage may be an event by now; its own
    sign-off is never what it came from."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun_raw(repo, "add", "event", "start with x")
        lrun(repo, "add", "task", "a", "--note", "n")
        lrun(repo, "add", "stage", "software-x", "--open")  # as an older kit
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-1")
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        for ref, want in (
            ("D-1", "D-1 signed S-1 off"), ("E-1,D-1", "D-1 signed S-1 off"),
            ("T-1", "T-1 is a task"),
        ):
            out: str = raw_refused(
                repo, "stage-result", "S-1", "--afterwards", "--from", ref)
            assert want in out, (ref, out)
        assert result(repo, "--afterwards", "--from", "E-1")[0] == 0
        e: Entry = STORE.load(repo)["S-1"]
        assert e.extra["why_from"] == "E-1" and "E-1" in e.links, e
        # nor when it is open again
        lrun(repo, "add", "stage", "software-z", "--open")
        dec(repo, "ok", "--then", "nothing:n", "--link", "S-2")
        lrun(repo, "stage-close", "S-2", "--sign-off", "D-2")
        lrun(repo, "reopen", "S-2", "--note", "more")
        assert STORE.load(repo)["S-2"].status == "open"
        out = raw_refused(repo, "stage-result", "S-2", "--afterwards", "--from", "D-2")
        assert "D-2 signed S-2 off" in out, out
        # a stage that opens now needs a decision; the refusal says how to get one
        lrun(repo, "add", "stage", "software-y")
        out = raw_refused(repo, "stage-open", "S-3", *WHY[:4], "--from", "E-1")
        assert "E-1 is an event" in out and "rk set E-1 --type decision" in out, out
        # the sign-off of another stage may well open the next one
        assert lrun_raw(repo, "stage-open", "S-3", *WHY)[0] == 0


def test_origin_stays_a_decision() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        dec(repo, "plain", "--then", "nothing:n", "--link", "S-1")
        out: str = raw_refused(repo, "set", "D-1", "--type", "event")
        assert "D-1 stays a decision: S-1 was opened from it" in out, out
        assert lrun_raw(repo, "set", "D-2", "--type", "event")[0] == 0


def test_light_mode_has_no_stage_result() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        (repo / "AGENTS.md").write_text("## Project appendix\n\nMode: light\n")
        out: str = raw_refused(repo, "stage-result", "S-1", "--turns", "D-1")
        assert "light mode" in out, out


def test_close_checked() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in ("a", "b", "c", "e"):
            lrun(repo, "add", "task", t, "--note", "n")

        def proof(eid: str) -> str:
            return str(STATUS.proof(STORE.load(repo)[eid]))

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
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(ev_line("T-9", "old style", status="done"))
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
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(ev_line("D-2", "old style", "decision", "done"))
        lines = shown("D-2")
        for key in ("then", "because", "state"):
            assert lines.count(f"{key}: not recorded then") == 1, (key, lines)
        assert not any(x.startswith("rejected") for x in lines), lines
        assert lrun_raw(repo, "show", "D-1", "--field", "then")[1] == "T-1\n"
        for key in ("then", "because", "rejected"):  # known, not set here
            assert lrun_raw(repo, "show", "D-2", "--field", key) == (0, ""), key


def test_show_field_prints_what_show_prints() -> None:
    """`state` and `checked` are worked out: --field gives the text of show."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in ("a", "b", "c"):
            lrun(repo, "add", "task", t, "--note", "n", "--desc", "d")
        lrun_raw(repo, "close", "T-1", "--note", "n")
        lrun_raw(repo, "close", "T-2", "--note", "n", "--checked", "ran it")
        lrun(repo, "add", "task", "i", "--imported", "--source", "A:1", "--status",
             "done")
        dec(repo, "x", "--then", "T-1")
        dec(repo, "y", "--then", "T-3")
        for eid, name, want in (
            ("T-1", "checked", "done, not checked"), ("T-2", "checked", "ran it"),
            ("T-4", "checked", "not recorded then"), ("D-1", "state", "carried out"),
            ("D-2", "state", "to do"),
        ):
            assert f"\n{name}: {want}\n" in lrun_raw(repo, "show", eid)[1], eid
            got: tuple[int, str] = lrun_raw(repo, "show", eid, "--field", name)
            assert got == (0, f"{want}\n"), (eid, got)
        # show prints no such line: nothing here either, and no refusal
        for eid, name in (("T-3", "checked"), ("D-1", "checked"), ("T-1", "state")):
            assert f"\n{name}: " not in lrun_raw(repo, "show", eid)[1], eid
            assert lrun_raw(repo, "show", eid, "--field", name) == (0, ""), eid


def test_staged_and_land_checked() -> None:
    """The proof is given with staged, or with land; a landing or a close without
    one keeps what staged stored, and only that."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in "abcde":
            lrun(repo, "add", "task", t, "--note", "n", "--desc", "d")

        def run(cmd: str, *argv: str) -> str:
            code, out = lrun_raw(repo, cmd, *argv, "--note", "n")
            assert code == 0, (cmd, argv, out)
            return out

        def proof(eid: str) -> str:
            return str(STATUS.proof(STORE.load(repo)[eid]))

        out: str = run("staged", "T-1", "T-2", "T-3", "--checked", " test_x passes ")
        assert "not checked" not in out, out
        assert "\nchecked: test_x passes\n" in lrun(repo, "show", "T-1")[1]
        assert run("land", "T-1") == "landed T-1: n (no stage)\n"
        assert proof("T-1") == "test_x passes"
        run("land", "T-2", "--checked", "seen on the branch")  # the later word counts
        assert proof("T-2") == "seen on the branch"
        assert run("close", "T-3") == "closed T-3: n (no stage)\n"
        assert proof("T-3") == "test_x passes"
        # more work after the proof: staged again without one, the old one is gone
        run("staged", "T-4", "--checked", "test_y passes")
        assert lrun_raw(repo, "start", "T-4")[0] == 0
        assert "not checked" not in run("staged", "T-4")  # it is not done yet
        assert "\nchecked:" not in lrun(repo, "show", "T-4")[1]
        assert run("land", "T-4").endswith("(done, not checked)\n")
        assert proof("T-4") == "done, not checked"
        # the same for a finished one that is reopened and closed without staged
        run("reopen", "T-1")
        assert run("close", "T-1").endswith("(done, not checked)\n")
        # one landing of two, one with a proof: the receipt tells them apart
        run("reopen", "T-2")
        run("staged", "T-2", "--checked", "ok")
        run("staged", "T-5")
        assert run("land", "T-2", "T-5") == (
            "landed T-2: n (no stage)\nlanded T-5: n (no stage) (done, not checked)\n"
        )
        # one proof given with the landing goes to all of its entries
        run("reopen", "T-2", "T-5")
        run("staged", "T-2", "T-5")
        assert "not checked" not in run("land", "T-2", "T-5", "--checked", "both seen")
        assert proof("T-2") == proof("T-5") == "both seen"
        run("reopen", "T-5")
        for cmd in ("staged", "close"):
            assert "placeholder" in raw_refused(
                repo, cmd, "T-5", "--note", "n", "--checked", "<how>"
            )


def test_set_appends_lists() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for name in ("a.md", "b.md", "c.md"):
            (repo / name).write_text(name)
        lrun(repo, "add", "task", "t", "--note", "n", "--ref", "a.md", "--ref", "b.md")
        code, out = lrun(
            repo, "set", "T-1", "--ref", "a.md", "--ref", "c.md", "--owner", "sr2"
        )
        e: Any = STORE.load(repo)["T-1"]
        assert code == 0 and out == "updated T-1: owner, refs (no stage)\n", out
        assert e.refs == ["a.md", "b.md", "c.md"] and e.owner == "sr2", e
        assert e.status == "open"
        lrun(repo, "add", "task", "u", "--note", "n")
        lrun(repo, "set", "T-2", "--link", "T-1", "--link", "T-1", "--title", "v")
        e = STORE.load(repo)["T-2"]
        assert e.links == ["T-1"] and e.title == "v", e
        n: int = len(jl(repo))
        code, out = lrun(repo, "set", "T-1")
        assert code == 1 and "nothing to set" in out, out
        assert lrun(repo, "set", "T-1", "--stage", "S-9")[0] == 1
        assert lrun(repo, "set", "T-1", "--link", "X-9")[0] == 1
        assert lrun(repo, "set", "T-1", "--title", "a\nb")[0] == 1
        assert len(jl(repo)) == n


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
            old: bytes = (repo / CONST.LEDGER_REL).read_bytes()
            code, out = lrun(repo, *cmd)
            assert code == 0, (cmd, out)
            assert (repo / CONST.LEDGER_REL).read_bytes().startswith(old), cmd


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


def test_status_declared_type_and_recent_decisions() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "pm/kinds/k.md").write_text("<!-- rk:type sample SM -->\n")
        lrun(repo, "add", "sample", "a sample")
        lrun(repo, "add", "decision", "early", "--owner", "user")  # no stage
        sec: dict[str, str] = sections((repo / CONST.STATUS_REL).read_text())
        assert "SM-1" in sec["## Open sample"]
        assert "D-1" in sec["## Recent decisions"]  # no stage is open: all count
        lrun(repo, "add", "stage", "paper-x", "--open")
        for i in range(7):
            lrun(repo, "add", "decision", f"dec {i}", "--owner", "user")
        lrun(repo, "add", "stage", "software-y", "--open")  # another kind: both open
        lrun(
            repo, "add", "decision", "last", "--owner", "user", "--stage",
            "02-software-y",
        )
        sec = sections((repo / CONST.STATUS_REL).read_text())
        rec: str = sec["## Recent decisions"]
        assert len(rec.splitlines()) == 5 and "D-9" in rec and "D-5" in rec, rec
        assert "D-4" not in rec and "D-1 " not in rec
        lrun(repo, "add", "decision", "big call", "--owner", "user")  # two open stages
        assert STORE.load(repo)["D-10"].stage == ""
        rec = sections((repo / CONST.STATUS_REL).read_text())["## Recent decisions"]
        assert "D-10" in rec and len(rec.splitlines()) == 5, rec


def test_render_command() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / CONST.LEDGER_REL).write_text(ev_line("T-1", "by hand"))
        assert not (repo / CONST.STATUS_REL).exists()
        code, out = lrun(repo, "render")
        assert code == 0 and out == "wrote pm/STATUS.md (1 open)\n", out
        assert "T-1" in (repo / CONST.STATUS_REL).read_text()


def test_list_default_and_filters() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        seed_views(repo)
        out: str = lrun(repo, "list")[1]
        assert out.splitlines()[0].startswith("open "), out
        assert "D-2" not in out and "T-4" not in out
        lines: list[str] = lrun(repo, "list", "--type", "task")[1].splitlines()
        assert all(ln.startswith("T-") for ln in lines[1:]), lines
        assert lines[1].startswith("T-3"), lines  # owner user first
        assert lines[2].startswith("T-1"), lines  # then running first
        assert "T-3" in lrun(repo, "list", "--owner", "user")[1]
        assert "T-1" in lrun(repo, "list", "--stage", "01-software-x")[1]
        assert lrun(repo, "list", "--type", "tsak")[0] == 1
        assert "T-4" in lrun(repo, "list", "--all")[1]
        head: str = out.splitlines()[0]
        assert head.startswith("open 8 (running 1): task 3"), head
        ids: list[str] = [ln.split()[0] for ln in out.splitlines()[1:]]
        assert ids[:4] == ["S-1", "H-1", "T-3", "T-1"], ids  # stage, handoff, user


def test_list_columns_separate() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / CONST.LEDGER_REL).write_text(ev_line("DF-1000", "wide", "deferred"))
        lrun(repo, "add", "decision", "a", "--owner", "averyverylongname")
        lrun(repo, "supersede", "D-1", "b", "--owner", "user")
        out: list[str] = lrun(repo, "list", "--all")[1].splitlines()[1:]
        cols: list[list[str]] = [ln.split()[:3] for ln in out]
        assert ["DF-1000", "open", "lead"] in cols, out
        assert ["D-1", "superseded", "averyver"] in cols, out
        assert all(len(ln) <= CONST.LINE_MAX for ln in out), out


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
        (repo / CONST.LEDGER_REL).write_text("".join(rows))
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
        (repo / CONST.LEDGER_REL).write_text("".join(rows))
        out = lrun(repo, "list")[1]
        assert len(out.encode()) <= LIST_MAX_BYTES, len(out.encode())
        assert all(len(ln) <= CONST.LINE_MAX for ln in out.splitlines()), out
        head: str = out.splitlines()[0]
        assert head.startswith("open 200 (running 134): "), head
        shown: list[str] = head.split(": ", 1)[1].removesuffix(", ...").split(", ")
        assert shown and all(x == f"{t} 25" for x, t in zip(shown, types)), head
        assert head.endswith(", ...") and len(shown) < len(types), head


def test_show_history() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "Loader", "--note", "line1\nline2")
        lrun(repo, "start", "T-1")
        out: str = lrun(repo, "show", "T-1")[1]
        assert "title: Loader" in out and "history:" in out, out
        assert " add " in out and " set " in out and "status=running" in out, out
        hist: list[str] = [  # event lines; the kit/sid line under each is indented
            h for h in out.split("history:\n")[1].splitlines() if h[:4] != "    "
        ]
        assert len(hist) == 2 and all(h.startswith("  ") for h in hist), hist
        assert lrun(repo, "show", "T-99")[0] == 1
        lrun(repo, "add", "decision", "use dE00", "--owner", "user", "--link", "T-1")
        lrun(repo, "add", "fetch", "smith2020")
        lrun(repo, "set", "T-1", "--link", "F-1")
        out = lrun(repo, "show", "T-1")[1]
        linked: list[str] = out.split("linked:\n")[1].split("history:")[0].splitlines()
        assert linked == ["  F-1 open: smith2020", "  D-1 done: use dE00"], linked


def test_search() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "Fix Loader", "--note", "n")
        lrun(repo, "close", "T-1", "--note", "ok")
        lrun(
            repo, "add", "task", "Old row", "--imported", "--legacy-id", "07-12",
            "--source", "pm/living/TASKS.md:44",
        )
        assert "T-1 done" in lrun(repo, "search", "loader")[1]
        assert "[src pm/living/TASKS.md:44]" in lrun(repo, "search", "07-12")[1]
        assert lrun(repo, "search", "loader", "--type", "decision")[1] == ""
        assert lrun(repo, "search", "zzz")[1] == ""
        assert lrun(repo, "search", "x", "--type", "tsak")[0] == 1


def test_search_file_absolute_and_newest_first() -> None:  # DB-133 (M4, M5)
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "pm" / "notes").mkdir()
        (repo / "pm" / "notes" / "n.md").write_text("x\n")
        lrun(repo, "add", "task", "first task", "--note", "n")
        lrun(repo, "set", "T-1", "--ref", "./pm/notes/n.md")
        # M4: the repo-relative, ./ and absolute spellings find the same entry
        for p in ("pm/notes/n.md", "./pm/notes/n.md", str(repo / "pm/notes/n.md"),
                  str(repo.resolve() / "pm" / "notes" / ".." / "notes" / "n.md")):
            assert lrun(repo, "search", "--file", p)[1].startswith("T-1 "), p
        assert lrun(repo, "search", "--file", "/elsewhere/n.md")[1] == ""
        assert lrun(repo, "search", "--file", "")[0] == 1
        # M5: more hits than the limit: the newest are listed, newest first
        for i in range(2, 26):
            lrun(repo, "add", "task", f"match {i}", "--note", "n")
        out: list[str] = lrun(repo, "search", "match")[1].splitlines()
        assert out[0].startswith("T-25 ") and out[19].startswith("T-6 "), out
        assert out[20].startswith("+4 more"), out
        assert len(lrun(repo, "search", "match", "--limit", "0")[1].splitlines()) == 24


def test_recent() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "a", "--note", "n")
        lrun(repo, "add", "task", "b", "--note", "n")
        lrun(repo, "add", "task", "c", "--note", "n")
        lrun(repo, "start", "T-1")
        out: list[str] = lrun(repo, "recent", "-n", "3")[1].splitlines()
        assert len(out) == 3 and " T-1 " in out[0] and " set " in out[0], out
        assert " T-3 " in out[1] and " T-2 " in out[2], out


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
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and CLOSED_D1 in out, out
        # D-2 was made while S-1 and S-2 were open: one hint names both (opened
        # last first), at S-1's close as in 0.2.3, and the same line in doctor
        assert "SOFT entry without stage" in out and "D-2 (S-2, S-1) lead ok" in out
        assert "D-2 (S-2, S-1) lead ok" in doctor(repo, "--stage", "S-2")[1]
        s: Any = STORE.load(repo)["S-1"]
        assert s.status == "done" and "D-1" in s.links, s
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 1
        assert lrun(repo, "stage-close", "T-1", "--sign-off", "D-1")[0] == 1


def test_stage_close_sign_off_needs_link() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-a", "--open")
        lrun(repo, "add", "decision", "use dE00", "--owner", "user")  # stage S-1
        assert STORE.load(repo)["D-1"].stage == "S-1"
        n: int = len(jl(repo))
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "does not link S-1" in out, out
        assert "ask the user" in out and "--link S-1" in out, out
        assert len(jl(repo)) == n and STORE.load(repo)["S-1"].status == "open"
        lrun(repo, "add", "decision", "01 done", "--owner", "user", "--link", "S-1")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")
        assert code == 0 and out == (
            "closed S-1: sign-off D-2\nwrote pm/stages/01-software-a/LEDGER.md\n"
        ), out


def test_brief_check() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "old", "--note", "n")
        lrun(repo, "close", "T-1", "--note", "done")
        lrun(repo, "add", "task", "work", "--note", "n")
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
        e: Any = STORE.load(repo)["T-2"]
        assert e.status == "running" and jl(repo)[-1]["who"] == "hook", e
        m: int = len(jl(repo))
        assert bcheck(repo, "DELIVERABLE: x\nTASK: T-2\n")[0] == 0
        assert len(jl(repo)) == m
        bare: Path = Path(d) / "bare"
        bare.mkdir()
        assert bcheck(bare, "DELIVERABLE: x\n") == (0, "")
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write("{bad\n")
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-2\n")
        assert code == 2 and f"{CONST.LEDGER_REL}:{m + 1}" in out, out


def test_brief_check_follow_up() -> None:  # DB-242, I5, D-499
    """--follow-up: the same refusals; an open task starts as usual (stage check,
    event, `started` line); a staged or running task is checked and not moved."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))

        def row(eid: str, typ: str, title: str, status: str, stage: str) -> str:
            return json.dumps({
                "ts": "2026-01-05T09:00:00+00:00", "who": "lead", "ev": "add",
                "id": eid, "f": {"type": typ, "title": title, "status": status,
                                 "owner": "lead", "stage": stage, "note": "",
                                 "links": [], "refs": []},
            }) + "\n"

        (repo / CONST.LEDGER_REL).write_text(
            row("S-1", "stage", "01-software-x", "open", "")
            + row("S-2", "stage", "software-y", "planned", "")
            + row("T-1", "task", "staged", "staged", "S-1")
            + row("T-2", "task", "open", "open", "S-1")
            + row("T-3", "task", "closed", "done", "S-1")
            + row("T-4", "task", "planned", "open", "S-2")
            + row("T-5", "task", "running", "running", "S-1")
            + row("D-1", "decision", "x", "done", "S-1")
        )
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        brief: str = "DELIVERABLE: x\nTASK: {}\n"
        for text in (brief.format("T-5"), "no brief here"):
            assert bcheck(repo, text, "--follow-up") == (0, ""), text  # not moved
        code, out = bcheck(repo, brief.format("T-1"), "--follow-up")
        assert code == 0 and out.startswith("note: T-1 "), out  # not moved, and said
        for task, why in (("T-3", "T-3 is done"), ("T-9", "T-9 unknown"),
                          ("D-1", "D-1 is not a task"), ("", "no TASK: line"),
                          ("T-4", "T-4: stage S-2 is planned")):  # it would start
            code, out = bcheck(repo, brief.format(task) if task else "DELIVERABLE: x\n",
                               "--follow-up")
            assert code == 2 and out.startswith("refused: ") and why in out, out
        assert (repo / CONST.LEDGER_REL).read_bytes() == before  # no event
        # a new open task named in a follow-up starts as usual; the staged one stays
        code, out = bcheck(repo, brief.format("T-1, T-2"), "--follow-up")
        assert code == 0 and out.startswith("started T-2: open\nnote: T-1 "), out
        st: dict[str, Entry] = STORE.load(repo)
        assert (st["T-1"].status, st["T-2"].status) == ("staged", "running")
        out = bcheck(repo, brief.format("T-1"))[1]  # control
        assert out.startswith("started T-1: staged\nnote: T-1 "), out


def test_brief_check_starts_only_what_the_line_is_for() -> None:  # DB-365
    """An id in the text of the TASK: line is not started, judged or set back; without
    an id or label in front the first id of the line is the task."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for title in ("review", "after a no", "small one"):
            assert lrun(repo, "add", "task", title, "--note", "n")[0] == 0
        assert lrun(repo, "staged", "T-3", "--note", "on a branch")[0] == 0
        for opts in (("--follow-up",), ()):  # a message, a spawn
            code, out = bcheck(
                repo, "TASK: T-1, round 2: T-2 after your no, and the small T-3.\n"
                "DELIVERABLE: x\n", *opts)
            assert code == 0 and "T-2" not in out and "T-3" not in out, out
            st: dict[str, Entry] = STORE.load(repo)
            assert [st[i].status for i in ("T-1", "T-2", "T-3")] == [
                "running", "open", "staged"], opts
        assert bcheck(repo, "DELIVERABLE: x\nTASK: the review T-2, not T-9\n")[0] == 0
        assert STORE.load(repo)["T-2"].status == "running"


def test_brief_check_list_of_tasks() -> None:  # DB-365
    """What joins ids and labels to a list in the TASK: line, and what ends it."""
    one: str = "started T-1: t1\n"
    both: str = one + "started T-2: t2\n"
    for line, want in (
        ("T-1 and T-2", both), ("T-1, and T-2", both), ("T-1 + T-2", both),
        ("T-1&T-2", both), ("T-1/T-2", both), ("03b/W1 and 03b/W2", both),
        ("(T-1, T-2)", both), ("T-1 (T-2, T-3)", one),
        ("T-1: T-2 after your no", one), ("T-1 and the small T-2", one),
    ):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = new_repo(Path(d))
            for n in ("1", "2"):
                lrun(repo, "add", "task", "t" + n, "--note", "n",
                     "--label", "03b/W" + n)
            got: tuple[int, str] = bcheck(repo, f"DELIVERABLE: x\nTASK: {line}\n")
            assert got == (0, want), (line, got)


def test_running_age_counts_from_start() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        now: datetime = datetime.now().astimezone()

        def row(ev: str, eid: str, days: int, hours: int, f: dict[str, Any]) -> str:
            ts: str = (now - timedelta(days=days, hours=hours)).isoformat(
                timespec="seconds"
            )
            return json.dumps(
                {"ts": ts, "who": "lead", "ev": ev, "id": eid, "f": f}
            ) + "\n"

        base: dict[str, Any] = {
            "type": "task", "title": "Slow", "status": "open", "owner": "sr1",
            "stage": "", "note": "", "links": [], "refs": [],
        }
        (repo / CONST.LEDGER_REL).write_text(
            row("add", "T-1", 10, 0, base)  # created 10d ago
            + row("set", "T-1", 0, 2, {"status": "running"})  # started 2h ago
            + row("add", "T-2", 10, 0, {**base, "title": "Waiting"})
        )
        st: dict[str, Any] = STORE.load(repo)
        assert STATUS.age(st["T-1"].started, now) == "2h", st["T-1"].started
        lrun(repo, "render")
        sec: dict[str, str] = sections((repo / CONST.STATUS_REL).read_text())
        assert "(sr1, 2h) Slow" in sec["## Running"], sec["## Running"]
        assert "(sr1, 10d) Waiting" in sec["## Open tasks"]  # open: from created
        row1: str = [ln for ln in lrun(repo, "list")[1].splitlines() if "Slow" in ln][0]
        assert "  2h  Slow" in row1, row1
        # reopened and started again: counts from the latest start
        lrun(repo, "close", "T-1", "--note", "x")
        lrun(repo, "reopen", "T-1", "--note", "y")
        lrun(repo, "start", "T-1")
        assert STATUS.age(STORE.load(repo)["T-1"].started, now) == "0m"
        sec = sections((repo / CONST.STATUS_REL).read_text())
        assert "(sr1, 0m) Slow" in sec["## Running"], sec["## Running"]


def test_a_time_outside_the_calendar_has_no_age() -> None:  # T-742
    """The first and the last hour of the calendar in another zone are no time here:
    rk list and rk doctor show the entry without an age instead of a traceback."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        f: dict[str, object] = {
            "type": "task", "title": "Old", "status": "running", "owner": "sr1",
            "stage": "", "note": "", "links": [], "refs": [],
        }
        for ts in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-12:00"):
            (repo / CONST.LEDGER_REL).write_text(json.dumps(
                {"ts": ts, "who": "lead", "ev": "add", "id": "T-1", "f": f}
            ) + "\n")
            code, out = lrun(repo, "list")
            assert code == 0 and re.search(r" \?  Old", out), (ts, out)
            lrun(repo, "doctor")  # its check of long running tasks reads the time too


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
    """The ledger's lines without their time; of `on` only the ids, since its
    fingerprints are made from the time too."""
    return [
        {k: sorted(v) if k == "on" else v for k, v in e.items() if k != "ts"}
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
        code, out = lrun(repo, "import", str(rows))
        assert code == 0, out
        assert out.splitlines() == [
            "stage: 1 (done 1) S-1..S-1",
            "task: 2 (done 1, dropped 1) T-1..T-2",
            "decision: 1 (done 1) D-1..D-1",
            "total 4 imported",
        ], out
        st: dict[str, Any] = STORE.load(repo)
        assert st["T-1"].stage == "S-1" and st["T-2"].stage == "S-1"
        assert st["D-1"].extra["imported"] is True and "S-1" in st["T-1"].links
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


def test_import_stores_links_as_ids() -> None:  # DB-346
    """A link given as a label, or two in one value, is stored as real ids, as rk add
    does; a "@KEY" too, also one whose row comes later."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, [
            {"type": "task", "title": "a", "source": "P.md:1", "label": "x/W1"},
            {"type": "task", "title": "b", "source": "P.md:2",
             "link": ["x/W1", "@late", "T-1, x/W1"]},
            {"type": "task", "title": "c", "source": "P.md:3", "key": "late",
             "link": ["T-1,T-2"]},
        ])
        code, out = lrun(repo, "import", str(rows))
        assert code == 0, out
        st: dict[str, Any] = STORE.load(repo)
        assert (st["T-2"].links, st["T-3"].links) == (["T-1", "T-3"], ["T-1", "T-2"])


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


# DB-93 (R16): no silent `lead`, no ending without a reason; every row named
def test_import_refuses_missing_owner_and_ending_without_note() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, [
            {"type": "task", "title": "ok", "source": "A:1", "owner": "ann"},
            {"type": "task", "title": "no owner", "source": "A:2"},
            {"type": "task", "title": "no reason", "source": "A:3", "owner": "ann",
             "status": "done"},
            {"type": "task", "title": "blank reason", "source": "A:4",
             "owner": "ann", "status": "dropped", "note": "  "},
            {"type": "task", "title": "neither", "source": "A:5",
             "status": "done"},
            {"type": "task", "title": "open, no note", "source": "A:6",
             "owner": "ann", "status": "open"},
            # D-209: a decision is done by default; the effective status counts
            {"type": "decision", "title": "dec", "source": "A:7", "owner": "user"},
            {"type": "decision", "title": "dec2", "source": "A:8", "owner": "user",
             "status": "done"},
            {"type": "decision", "title": "dec3", "source": "A:9", "owner": "user",
             "note": "why"},
            {"type": "decision", "title": "dec4", "source": "A:10"},
        ], strict=True)
        before: dict[str, bytes | None] = snapshot(root)
        for extra in ((), ("--dry-run",)):
            code, out = lrun(repo, "import", str(rows), *extra)
            out = out.replace(f"{root}{os.sep}", "")
            assert code == 1 and out == (
                "rows.jsonl:2: owner is required (who did or decided it; there is "
                "no default)\n"
                "rows.jsonl:3: a done row needs a note: why it ended\n"
                "rows.jsonl:4: a dropped row needs a note: why it ended\n"
                "rows.jsonl:5: owner is required (who did or decided it; there is "
                "no default); a done row needs a note: why it ended\n"
                "rows.jsonl:7: a done row needs a note: why it ended\n"
                "rows.jsonl:8: a done row needs a note: why it ended\n"
                "rows.jsonl:10: owner is required (who did or decided it; there is "
                "no default); a done row needs a note: why it ended\n"
            ), out
            assert snapshot(root) == before  # nothing written
        fixed: Path = write_rows(root, [
            {"type": "task", "title": "a", "source": "A:2", "owner": "ann",
             "status": "done", "note": "shipped"},
        ], strict=True)
        assert lrun(repo, "import", str(fixed))[0] == 0
        assert STORE.load(repo)["T-1"].owner == "ann"


# D-209, blind6 F1: `rk add --imported` passes the same owner and note checks
def test_add_imported_needs_owner_and_ending_note() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        base: tuple[str, ...] = ("add", "task", "old", "--imported", "--source", "a:1")
        owner: str = "owner is required (who did or decided it; there is no default)"
        ended: str = "a done row needs a note: why it ended"
        for argv, want in (
            (base, owner),
            ((*base, "--owner", "ann", "--status", "done"), ended),
            ((*base, "--status", "done"), f"{owner}; {ended}"),
            ((*base, "--owner", "ann", "--status", "dropped", "--note", " "),
             "a dropped row needs a note: why it ended"),
            (("add", "decision", "d", "--imported", "--source", "a:2",
              "--owner", "user"), ended),  # implicit done counts
        ):
            out: str = raw_refused(repo, *argv)
            assert out == f"error: {want}\n", (argv, out)
        for k, argv in enumerate((
            (*base, "--owner", "ann"),  # open: no note needed
            (*base, "--owner", "ann", "--status", "done", "--note", "shipped"),
            ("add", "decision", "d", "--imported", "--source", "a:2",
             "--owner", "user", "--note", "why"),
        )):
            code, out = lrun_raw(repo, *argv, "--legacy-id", f"L{k}")
            assert code == 0, (argv, out)


# crit1 minor 1: call-level refusals do not hide unknown ids or other refusals
def test_multi_id_call_refusals_listed_with_the_rest() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))  # S-1, T-1 running, DB-1 open
        assert lrun(repo, "add", "debt", "d2")[0] == 0  # DB-2
        assert lrun(repo, "set", "DB-1", "--desc", "one")[0] == 0
        assert lrun(repo, "close", "DB-1", "--note", "n")[0] == 0
        desc: str = (
            "error: --desc describes one entry: give one ID, and run the command "
            "once per ID\n"
        )
        out: str = raw_refused(
            repo, "close", "DB-1", "DB-2", "X-9", "--note", "n", "--desc", "y"
        )
        assert out == (
            "error: no such entry X-9\n" + desc
            + "error: cannot close DB-1: it is done\n"
        ), out
        # a shared --link that does not exist
        out = raw_refused(
            repo, "close", "DB-1", "DB-2", "X-9", "--note", "n", "--link", "L-9"
        )
        assert out == (
            "error: no such entry X-9\nerror: --link L-9: no such entry L-9\n"
            "error: cannot close DB-1: it is done\n"
        ), out
        # one resolved id and one unknown: the one-id options still count both
        out = raw_refused(
            repo, "close", "DB-2", "X-9", "--note", "n", "--desc", "y"
        )
        assert out == "error: no such entry X-9\n" + desc, out
        # set: the same
        out = raw_refused(repo, "set", "DB-1", "DB-2", "X-9", "--title", "t")
        assert out == (
            "error: no such entry X-9\nerror: --title sets one entry: give one ID, "
            "and run the command once per ID\n"
        ), out
        out = raw_refused(repo, "set", "DB-2", "X-9", "--stage", "S-9")
        assert out == (
            "error: no such entry X-9\nerror: no stage 'S-9'\n"
        ), out


# DB-97: --dry-run lists every would-be entry, then the counts as before
def test_import_dry_run_lists_entries() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, IMPORT_ROWS)
        code, out = lrun(repo, "import", str(rows), "--dry-run")
        assert code == 0, out
        lines: list[str] = out.splitlines()
        assert lines[:4] == [
            "S-1 done Old stage", "T-1 done t1", "T-2 dropped t2", "D-1 done d1",
        ], out
        assert lines[4:] == [  # the summary as before
            "stage: 1 (done 1) S-1..S-1", "task: 2 (done 1, dropped 1) T-1..T-2",
            "decision: 1 (done 1) D-1..D-1",
            "total 4 would be imported (dry run, nothing written)",
        ], out
        code, out = lrun(repo, "import", str(rows))  # a real run: counts only
        assert code == 0 and out.splitlines() == lines[4:-1] + [
            "total 4 imported"
        ], out


# DB-94: doctor says once that imported sources point at missing files
def test_doctor_imported_missing_sources_one_soft_line() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        (repo / "there.md").write_text("x\n")
        rows: Path = write_rows(root, [
            *({"type": "task", "title": f"g{k}", "source": f"gone{k}.md:{k + 1}",
               "ref": ["gone0.md"]} for k in range(3)),
            {"type": "task", "title": "kept", "source": "there.md:7"},
            {"type": "task", "title": "bare", "source": "gone9.md"},
            {"type": "task", "title": "outside", "source": "/nowhere/x.md:1"},
        ])
        assert lrun(repo, "import", str(rows))[0] == 0
        assert lrun(repo, "add", "task", "own", "--note", "n")[0] == 0
        code, out = doctor(repo)
        assert code == 0, out  # never HARD
        assert len(group(out, CHECKS.G_SOURCES)) == 1, out
        assert group(out, CHECKS.G_SOURCES) == [
            "4 sources of 6 imported entries point at missing files, e.g. "
            "T-1 gone0.md"
        ], out
        assert (
            f"SOFT {CHECKS.G_SOURCES}" in out
            and f"HARD {CHECKS.G_SOURCES}" not in out
        )
        # reref leaves `source` alone (it is where the row came from)
        before: list[str | bool] = [
            STORE.load(repo)[f"T-{k}"].extra["source"] for k in range(1, 6)
        ]
        assert lrun(repo, "reref", "gone0.md", "there.md")[0] == 0
        assert STORE.load(repo)["T-1"].refs == ["there.md"]  # the ref moved
        after: list[str | bool] = [
            STORE.load(repo)[f"T-{k}"].extra["source"] for k in range(1, 6)
        ]
        assert after == before, (before, after)  # the source did not
    with tempfile.TemporaryDirectory() as d:  # all sources there: no line
        root = Path(d)
        repo = new_repo(root)
        (repo / "there.md").write_text("x\n")
        rows = write_rows(root, [
            {"type": "task", "title": "kept", "source": "there.md:7"},
        ])
        assert lrun(repo, "import", str(rows))[0] == 0
        assert group(doctor(repo)[1], CHECKS.G_SOURCES) == []


def test_import_dry_run() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, IMPORT_ROWS)
        before: dict[str, bytes | None] = snapshot(root)
        code, out = lrun(repo, "import", str(rows), "--dry-run")
        assert code == 0 and "dry run, nothing written" in out, out
        assert "task: 2 (done 1, dropped 1) T-1..T-2" in out, out
        assert snapshot(root) == before


def test_import_dry_run_leaves_the_loaded_state() -> None:
    """The rows number on from the ledger and see each other, but are not in the state
    that load gave."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        assert lrun(repo, "add", "task", "there", "--note", "n")[0] == 0
        rows: Path = write_rows(root, [
            {"type": "stage", "title": "Old stage", "source": "A.md:1"},
            {"type": "task", "title": "new", "source": "A.md:2",
             "stage": "Old stage", "link": ["T-1"]},
        ])
        state: Mapping[str, object] = STORE.load(repo)
        before: dict[str, object] = dict(state)
        with mock.patch.object(STORE, "load", return_value=state) as load:
            code, out = lrun(repo, "import", str(rows), "--dry-run")
        assert load.called and code == 0, out
        assert out.splitlines() == [
            "S-1 open Old stage", "T-2 open new", "stage: 1 (open 1) S-1..S-1",
            "task: 1 (open 1) T-2..T-2",
            "total 2 would be imported (dry run, nothing written)",
        ], out
        assert list(before) == ["T-1"] and dict(state) == before


def test_import_rerun_guard() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, IMPORT_ROWS)
        assert lrun(repo, "import", str(rows))[0] == 0
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        code, out = lrun(repo, "import", str(rows))
        lines: list[str] = out.splitlines()
        assert code == 1 and len(lines) == 4, out
        assert lines[0].endswith(":1: already imported as S-1"), out
        assert (repo / CONST.LEDGER_REL).read_bytes() == before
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


def test_import_closed_stage_refused() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, [
            {"type": "stage", "title": "S", "source": "P.md:1", "status": "done"},
            {"type": "task", "title": "a", "source": "P.md:2", "stage": "S-1",
             "status": "done"},
            {"type": "task", "title": "b", "source": "P.md:3", "stage": "S-1"},
        ])
        code, out = lrun(repo, "import", str(rows))
        assert code == 1 and out.count("\n") == 1, out
        assert "rows.jsonl:3: S-1 is closed" in out, out
        assert jl(repo) == []


def test_import_title_over_160_refused() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(
            root, [{"type": "task", "title": "x" * 161, "source": "P.md:1"}]
        )
        code, out = lrun(repo, "import", str(rows))
        assert code == 1 and "rows.jsonl:1:" in out and "161 characters" in out, out
        assert jl(repo) == []


def test_notes_append() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "a", "--note", "orig\ntext")
        for cmd in (("close", "T-1"), ("reopen", "T-1"), ("drop", "T-1")):
            assert lrun(repo, *cmd, "--note", cmd[0])[0] == 0
        assert lrun(repo, "set", "T-1", "--note", "set")[0] == 0
        note: str = STORE.load(repo)["T-1"].note
        assert note == "orig\ntext\nclose\nreopen\ndrop\nset", note
        lrun(repo, "add", "debt", "b")  # empty note: just the text
        lrun(repo, "set", "DB-1", "--note", "first")
        assert STORE.load(repo)["DB-1"].note == "first"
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
        assert STORE.load(repo)["T-1"].note == "new"
        assert lrun(repo, "set", "T-1", "--note-replace", "")[0] == 0
        assert STORE.load(repo)["T-1"].note == ""


def test_stage_close_keeps_note() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "software-a", "--open", "--note", "scope: x")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        note: str = STORE.load(repo)["S-1"].note
        assert note == "scope: x\nclosed", note
        assert STORE.load(repo)["S-1"].extra["signed_off"] == "D-1"


def test_close_drop_link() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in ("a", "b", "c"):
            lrun(repo, "add", "task", t, "--note", "n")
        lrun(repo, "set", "T-1", "--link", "T-2")
        code, out = lrun(
            repo, "close", "T-1", "--note", "ok", "--link", "T-3", "--link", "T-2"
        )
        assert code == 0, out
        assert STORE.load(repo)["T-1"].links == ["T-2", "T-3"]
        assert lrun(repo, "drop", "T-2", "--note", "no", "--link", "T-1")[0] == 0
        assert STORE.load(repo)["T-2"].links == ["T-1"]
        n: int = len(jl(repo))
        code, out = lrun(repo, "drop", "T-3", "--note", "no", "--link", "X-9")
        assert code == 1 and "X-9" in out, out
        assert len(jl(repo)) == n


def test_import_multi_file() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        (root / "a").mkdir()
        (root / "b").mkdir()
        one: Path = write_rows(root / "a", [
            {"type": "stage", "title": "Old", "source": "P.md:1", "status": "done"},
        ])
        two: Path = write_rows(root / "b", [
            {"type": "task", "title": "t", "source": "Q.md:1", "stage": "Old",
             "status": "done"},
        ])
        code, out = lrun(repo, "import", str(two), str(one), "--dry-run")
        assert code == 1 and f"{two}:1: no stage 'Old'" in out, out  # order counts
        code, out = lrun(repo, "import", str(one), str(two), "--dry-run")
        assert code == 0 and "total 2 would be imported" in out, out
        assert jl(repo) == []
        code, out = lrun(repo, "import", str(one), str(two))
        assert code == 0 and out.endswith("total 2 imported\n"), out
        assert STORE.load(repo)["T-1"].stage == "S-1"
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        empty: Path = root / "empty.jsonl"
        empty.write_text("\n")
        bad: Path = write_rows(root, [
            {"type": "task", "title": "u", "source": "R.md:1"},
            {"type": "task", "title": "v"},
        ])
        code, out = lrun(repo, "import", str(empty), str(bad))
        assert code == 1 and out.splitlines() == [
            f"{empty}: no rows", f"{bad}:2: missing key 'source'"
        ], out
        assert (repo / CONST.LEDGER_REL).read_bytes() == before


def test_import_key_links() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        lrun(repo, "add", "task", "pre", "--note", "n")
        rows: Path = write_rows(root, [
            {"type": "task", "title": "a", "source": "P.md:1",
             "link": ["@later", "T-1", "@b"], "key": "a"},
            {"type": "decision", "title": "b", "source": "P.md:2", "owner": "user",
             "key": "b", "link": ["@a"]},
            {"type": "task", "title": "c", "source": "P.md:3", "key": "later"},
        ])
        code, out = lrun(repo, "import", str(rows))
        assert code == 0, out
        st: dict[str, Any] = STORE.load(repo)
        assert st["T-2"].links == ["T-3", "T-1", "D-1"], st["T-2"]
        assert st["D-1"].links == ["T-2"], st["D-1"]
        assert all("key" not in e["f"] for e in jl(repo)), jl(repo)
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        bad: Path = write_rows(root, [
            {"type": "task", "title": "x", "source": "Z.md:1", "key": "k"},
            {"type": "task", "title": "y", "source": "Z.md:2", "key": "k"},
            {"type": "task", "title": "z", "source": "Z.md:3", "link": ["@nope"]},
            {"type": "task", "title": "w", "source": "Z.md:4", "key": "a b"},
        ])
        code, out = lrun(repo, "import", str(bad))
        lines: list[str] = out.splitlines()
        assert code == 1 and len(lines) == 3, out
        assert lines[0] == f"{bad}:2: duplicate key 'k' (first at {bad}:1)", out
        assert lines[1] == f"{bad}:3: link @nope: no row with that key", out
        assert lines[2].startswith(f"{bad}:4: key 'a b'"), out
        assert (repo / CONST.LEDGER_REL).read_bytes() == before


def test_import_takes_only_a_link_with_an_at_sign_for_a_key() -> None:  # crit70
    """A row's key may look like an id without its first letter: a link to the debt DB-1
    is not one to the row with the key B-1."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "debt", "old debt", "--note", "n")
        rows: Path = write_rows(Path(d), [
            {"type": "task", "title": "a", "source": "P.md:1", "key": "B-1"},
            {"type": "task", "title": "b", "source": "P.md:2", "link": ["DB-1", "@B-1"]},
        ])
        code, out = lrun(repo, "import", str(rows))
        assert code == 0, out
        assert STORE.load(repo)["T-2"].links == ["DB-1", "T-1"], jl(repo)


def test_import_row_with_a_bad_value_takes_no_key() -> None:  # crit70 finding 3
    """A line that is no row, here for its label, gives one error of its own: the next
    row may have its key, and a link to the key means that one."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        bad: dict[str, object] = {
            "type": "task", "title": "a", "source": "P.md:1", "key": "k", "label": "a b"
        }
        good: dict[str, object] = {
            "type": "task", "title": "b", "source": "P.md:2", "key": "k"
        }
        link: dict[str, object] = {
            "type": "task", "title": "c", "source": "P.md:3", "link": ["@k"]
        }
        for rows, more in (
            ([bad, good, link], []),
            ([good, bad, link], []),  # the label is named, not the key taken twice
            ([bad, link], ["2: link @k: no row with that key"]),
        ):
            path: Path = write_rows(Path(d), rows)
            code, out = lrun(repo, "import", str(path))
            said: list[str] = [x.removeprefix(f"{path}:") for x in out.splitlines()]
            at: int = rows.index(bad) + 1
            assert code == 1 and said[0].startswith(f"{at}: label 'a b': "), out
            assert said[1:] == more, out


def test_import_help_documents_rows() -> None:
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            L.main(["import", "--help"])
        except SystemExit:
            pass
    text: str = buf.getvalue()
    for key in (
        *IMPORTING.STR_KEYS, *IMPORTING.LIST_KEYS, "@KEY", "FILE [FILE ...]"
    ):
        assert key in text, key
    assert "required: type, title, source" in text and "order given" in text, text
    assert "never @KEY" in text and "must come\nbefore" in text, text
    flat: str = " ".join(text.split())  # closed stages: what the rows may do
    assert (
        "A done (closed) stage refuses only a task or stage row that is open or "
        "running (such a row fails the whole batch)" in flat
    ), flat
    assert "every other row may name it (backfill)" in flat, flat
    with tempfile.TemporaryDirectory() as d:  # the example rows import as shown
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: list[str] = [
            ln.strip() for ln in text.splitlines() if ln.startswith("  {")
        ]
        assert len(rows) == 3, rows
        (root / "ex.jsonl").write_text("\n".join(rows) + "\n")
        code, out = lrun(repo, "import", str(root / "ex.jsonl"))
        assert code == 0, out
        assert STORE.load(repo)["T-1"].links == ["F-1"]


def test_search_exact() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        long: str = "Long imported title " + "x" * 80
        for src, legacy in (("P.md:1", "07-1"), ("P.md:10", "07-10")):
            lrun(
                repo, "add", "task", long, "--imported", "--source", src,
                "--legacy-id", legacy,
            )
        lrun(repo, "add", "task", "plain P.md:1", "--note", "n")
        out: str = lrun(repo, "search", "--source", "P.md:1")[1]
        assert out == f"T-1 open: {long} [src P.md:1]\n", out
        out = lrun(repo, "search", "--legacy-id", "07-10")[1]
        assert out.startswith("T-2 open: ") and long in out, out
        assert lrun(repo, "search", "--legacy-id", "07")[1] == ""
        out = lrun(repo, "search", "P.md:1")[1]  # substring: all three, full titles
        assert len(out.splitlines()) == 3 and out.count(long) == 2, out
        assert lrun(repo, "search", "Long", "--source", "P.md:10")[1].startswith(
            "T-2 "
        )
        code, out = lrun(repo, "search")
        assert code == 1 and "--source" in out, out


def test_label_add_set_unique() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out = lrun(repo, "add", "task", "a", "--note", "n", "--label", "03b/W4")
        assert code == 0 and out == "logged T-1: a (no stage)\n", out
        assert STORE.load(repo)["T-1"].extra == {"legacy_id": "03b/W4"}
        show: list[str] = lrun(repo, "show", "T-1")[1].splitlines()
        assert show[:2] == ["id: T-1", "label: 03b/W4"], show
        assert not any(ln.startswith("legacy_id:") for ln in show), show
        n: int = len(jl(repo))
        code, out = lrun(repo, "add", "task", "b", "--note", "n", "--label", "03b/W4")
        assert code == 1 and "already names T-1 (a)" in out, out
        for bad in ("a b", "x/" + "x" * 39, "T-3", "", "W4", "the"):
            code, out = lrun(repo, "add", "task", "b", "--note", "n", "--label", bad)
            assert code == 1 and "--label" in out, (bad, out)
        code, out = lrun(repo, "set", "T-1", "--label", "fix")
        assert code == 1 and "a / is required" in out, out
        assert len(jl(repo)) == n
        x40: str = "x/" + "x" * 38
        code, out = lrun(repo, "add", "task", "b", "--note", "n", "--label", x40)
        assert code == 0, out
        code, out = lrun(repo, "set", "T-2", "--label", "03b/W4")
        assert code == 1 and "T-1" in out, out
        code, out = lrun(repo, "set", "T-2", "--label", "03b/W7")
        assert code == 0 and out == "updated T-2: label (no stage)\n", out
        assert lrun(repo, "set", "T-1", "--label", "03b/W4")[0] == 0  # its own
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                lrun(repo, "add", "task", "c", "--note", "n", "--label", "a",
                     "--legacy-id", "b", "--imported", "--source", "s:1")
            raise AssertionError("--label with --legacy-id accepted")
        except SystemExit:
            pass
        # imported duplicates are tolerated; a label never moves off an import key
        for i in (1, 2):
            assert lrun(
                repo, "add", "task", f"old{i}", "--imported", "--source", f"P.md:{i}",
                "--legacy-id", "07/1",  # legacy ids: any form
            )[0] == 0
        code, out = lrun(repo, "set", "T-3", "--label", "03b/W9")
        assert code == 1 and "legacy id '07/1'" in out, out
        code, out = lrun(repo, "add", "task", "c", "--note", "n", "--label", "07/1")
        assert code == 1 and "already names T-3" in out, out
        code, out = lrun(repo, "show", "07/1")
        assert code == 1 and "T-3 old1" in out and "T-4 old2" in out, out
        assert lrun(repo, "search", "W4")[1] == "T-1 open: a\n"
        assert lrun(repo, "search", "--label", "03b/W4")[1] == "T-1 open: a\n"
        assert lrun(repo, "search", "--label", "03b")[1] == ""  # exact
        assert lrun(repo, "search", "--legacy-id", "03b/W7")[1] == "T-2 open: b\n"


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
        e: Any = STORE.load(repo)["T-2"]
        assert e.stage == "S-2" and e.links == ["T-1"], e
        assert lrun(repo, "set", "03b/W7", "--link", "03b/W4", "--stage", "03b")[
            1
        ] == "updated T-2: links (stage S-2)\n"  # same stage again: not an event
        assert lrun(repo, "close", "03b/W4", "--note", "ok")[1] == (
            "closed T-1: ok (stage S-2)\n"
        )
        assert lrun(repo, "reopen", "03b/W4", "--note", "x")[1] == (
            "reopened T-1: x (stage S-2)\n"
        )
        out = lrun(repo, "drop", "03b/W4", "--note", "y", "--link", "03b/W7")[1]
        assert out == "dropped T-1: y (stage S-2)\n"
        assert STORE.load(repo)["T-1"].links == ["T-2"]
        assert "T-2" in lrun(repo, "list", "--stage", "03b")[1]
        lrun(repo, "close", "T-2", "--note", "ok")
        lrun(repo, "add", "decision", "m", "--owner", "user", "--label", "03b/D1")
        out = lrun(repo, "supersede", "03b/D1", "m2", "--owner", "user")[1]
        assert out == (
            "logged D-2: m2 (supersedes D-1; stage S-2)\n  then: nothing: d\n"
        ), out
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "03b",
             "--label", "03b/signoff")
        assert STORE.load(repo)["D-3"].links == ["S-2"]
        code, out = lrun(repo, "stage-close", "03b", "--sign-off", "03b/signoff")
        assert code == 0 and out.startswith("closed S-2: sign-off D-3\n"), out
        assert "D-3" in STORE.load(repo)["S-2"].links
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


def test_brief_check_labels() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "a", "--note", "n", "--label", "03b/W4")
        lrun(repo, "add", "task", "b", "--note", "n")
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: 03b/W4. (the loader)\n")
        assert code == 0 and out == "started T-1: a\n", out
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: the W6c item\n")
        assert code == 2 and "no TASK: line naming a task" in out, out
        assert "--note" in out and "--label" in out, out
        # prose is inert: legacy ids never count, labels only lead the line
        for i in (1, 2):
            lrun(repo, "add", "task", f"o{i}", "--imported", "--source", f"P:{i}",
                 "--legacy-id", "W4")  # T-3, T-4
        lrun(repo, "add", "task", "o3", "--imported", "--source", "P:3",
             "--legacy-id", "1")  # T-5
        lrun(repo, "add", "task", "c", "--note", "n", "--label", "03b/W2")  # T-6
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-2 (step 1; old W4 rows)\n")
        assert code == 0 and out == "started T-2: b\n", out
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: 1\n")
        assert code == 2 and "no TASK: line" in out, out
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-2 and then 03b/W2\n")
        assert code == 0 and out == "", out  # 03b/W2 follows prose: inert
        st: dict[str, Any] = STORE.load(repo)
        assert [st[i].status for i in ("T-3", "T-4", "T-5", "T-6")] == ["open"] * 4
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-2, 03b/W2 loader\n")
        assert code == 0 and out == "started T-6: c\n", out
        # two non-imported entries with one label: only by hand edits; refused
        f: dict[str, object] = {
            "type": "task", "title": "h", "status": "open", "owner": "lead",
            "stage": "", "note": "", "links": [], "refs": [], "legacy_id": "03b/W2",
        }
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(json.dumps(MODEL.make_event("lead", "add", "T-9", f)) + "\n")
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: 03b/W2\n")
        assert code == 2 and "'03b/W2' names more than one entry" in out, out


def test_import_label_key() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, [
            {"type": "task", "title": "a", "source": "P.md:1", "label": "03b/W4"},
            {"type": "task", "title": "b", "source": "P.md:2", "label": "03b/W4"},
        ])
        assert lrun(repo, "import", str(rows))[0] == 0
        st: dict[str, Any] = STORE.load(repo)
        assert st["T-1"].extra["legacy_id"] == "03b/W4" == st["T-2"].extra["legacy_id"]
        assert lrun(repo, "import", str(rows))[0] == 1  # re-run guard: label = key
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        bad: Path = write_rows(root, [
            {"type": "task", "title": "c", "source": "Q:1", "label": "a",
             "legacy_id": "a"},
            {"type": "task", "title": "d", "source": "Q:2", "label": "a b"},
        ])
        code, out = lrun(repo, "import", str(bad))
        lines: list[str] = out.splitlines()
        assert code == 1 and "label or legacy_id, not both" in lines[0], out
        assert "label 'a b'" in lines[1], out
        assert (repo / CONST.LEDGER_REL).read_bytes() == before


def test_task_needs_note() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        for extra in ((), ("--note", "  \n ")):
            code, out = lrun(repo, "add", "task", "work", *extra)
            assert code == 1 and "add task needs --note" in out, out
            assert "deliverable and its scope, one to three lines" in out, out
        assert jl(repo) == []
        assert lrun(repo, "add", "task", "w", "--note", "deliverable: x")[0] == 0
        assert lrun(repo, "add", "task", "o", "--imported", "--source", "a:1")[0] == 0
        assert lrun(repo, "add", "debt", "d")[0] == 0  # other types: unchanged
        rows: Path = write_rows(root, [{"type": "task", "title": "r", "source": "b:1"}])
        assert lrun(repo, "import", str(rows))[0] == 0


def test_stage_folder() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out = lrun(repo, "add", "stage", "paper-scan", "--open")
        assert code == 0, out
        folder: Path = repo / "pm/stages/01-paper-scan"
        assert sorted(p.name for p in folder.iterdir()) == sorted(ADD.STAGE_DIRS)
        assert STORE.load(repo)["S-1"].refs == ["pm/stages/01-paper-scan/"]
        kept: Path = repo / "pm/stages/01b-software-x/notes/old.md"
        kept.parent.mkdir(parents=True)
        kept.write_text("keep")
        (repo / "a.md").write_text("a")
        code, out = lrun(repo, "add", "stage", "software-x", "--open", "--follows",
                         "S-1", "--ref", "a.md")  # a letter code: 01b
        assert code == 0 and kept.read_text() == "keep", out
        assert (kept.parents[1] / "deliverables").is_dir()
        assert STORE.load(repo)["S-2"].refs == ["pm/stages/01b-software-x/", "a.md"]
        n: int = len(jl(repo))
        for bad in ("01-a", "1-paper-x", "03-Paper-x", "03b paper x", "paper"):
            code, out = lrun(repo, "add", "stage", bad)
            assert code == 1 and "<kind>-<topic>" in out, (bad, out)
            assert "NN[letter]" not in out, (bad, out)
        assert len(jl(repo)) == n
        assert sorted(p.name for p in (repo / "pm/stages").iterdir()) == [
            "01-paper-scan", "01b-software-x"
        ]
        code, out = lrun(repo, "add", "stage", "old", "--imported", "--source", "a:1")
        assert code == 0 and out == "logged S-3: old\n", out
        assert (
            not (repo / "pm/stages/old").exists()
            and STORE.load(repo)["S-3"].refs == []
        )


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
                INPUTS.check_names(STORE.load(repo), "stage", title, new)
                raise AssertionError(f"{title}: no clash")
            except MODEL.LedgerError as err:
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


def test_brief_check_label_punctuation() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for i in (1, 2, 3):
            lrun(repo, "add", "task", f"t{i}", "--note", "n", "--label", f"03b/W{i}")
        for i, line in ((1, "03b/W1: the loader"), (2, "(03b/W2)"), (3, "03b/W3;")):
            code, out = bcheck(repo, f"DELIVERABLE: x\nTASK: {line}\n")
            assert code == 0 and out == f"started T-{i}: t{i}\n", (line, out)
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: see 03b/W3\n")
        assert code == 2 and "first on the line" in out, out
        assert "set <label> --owner <teammate>" in out and "not added again" in out
        assert len(out) < 1000, len(out)  # the hook cuts its deny text at 1000


def test_search_help_metavar() -> None:
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            L.main(["search", "--help"])
        except SystemExit:
            pass
    text: str = buf.getvalue()
    assert "[--label LABEL]" in text and "LEGACY_ID" not in text, text


def test_stage_dirs_match_agents() -> None:
    text: str = (stand.PKG / "template" / "AGENTS.md").read_text()
    block: str = text.split("### 3.2 Stage folder", 1)[1].split("```", 2)[1]
    dirs: list[str] = [
        ln.split()[0].rstrip("/")
        for ln in block.splitlines()[2:]
        if ln.strip() and ln.split()[0].endswith("/")
    ]
    assert tuple(dirs) == ADD.STAGE_DIRS, dirs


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
            assert MODEL.session_id() == want, (kv, MODEL.session_id())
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


def test_no_session_texts_of_the_claim_commands() -> None:  # T-397 review, finding 1
    """No session id: outside Vibe `stage-claim` says to run it from the session
    (no tool named); in a Vibe shell the cause is the plugin's hooks, which wrote no
    session file, and both claim texts say so."""
    vibe: str = (
        "rk found no Vibe session, so the research-kit plugin's hooks have not run "
        "in it: link the plugin (rk guide setup) and start a new session"
    )
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x")  # S-1
        lrun(repo, "add", "stage", "paper-y")  # S-2
        dec(repo, "go", "--then", "nothing:n")
        ids: dict[str, str | None] = {
            "RK_SESSION_ID": None, "CLAUDE_CODE_SESSION_ID": None,
            "CODEX_THREAD_ID": None, "OPENCODE_SESSION_ID": None,
        }
        with env(**ids, VIBE_SESSION=None):
            out: str = raw_refused(repo, "stage-claim", "S-1")
            assert out.endswith("run it from the session that takes the stage\n"), out
            assert "Claude Code" not in out and "Vibe" not in out, out
            code, _, err = raw_err(repo, "stage-open", "S-1", *WHY)
            assert "not claimed: no session id (" in err and "Vibe" not in err, err
        with env(**ids, VIBE_SESSION="1"):
            out = raw_refused(repo, "stage-claim", "S-1")
            assert out == f"error: stage-claim S-1: {vibe}\n", out
            code, _, err = raw_err(repo, "stage-open", "S-2", *WHY)
            assert f"S-2 not claimed: {vibe}; a session takes it" in err, err


def test_vibe_session_walk_limits() -> None:  # 0.3.5 T1: 20 steps, cycles, timeout
    """The way by ps, with a stand-in for it, so on Windows too, where rk asks Windows
    itself (test_windows.py)."""
    with tempfile.TemporaryDirectory() as d, \
            mock.patch.object(CONST, "WINDOWS", False):
        cache: Path = Path(d) / "cache"
        bindir: Path = Path(d) / "bin"
        bindir.mkdir()
        ps: Path = bindir / "ps"
        start: int = os.getppid()
        chain: list[int] = [start, *range(900001, 900040)]
        rows: str = "".join(f"{a} {b}\\n" for a, b in zip(chain, chain[1:]))
        stand.stand_in(ps, f'#!/bin/sh\nprintf "{rows}"\n')
        ask: Callable[..., str] = subprocess.check_output

        def patient(*args: object, **kwargs: object) -> str:
            """The 2 s that rk gives ps are 60 s: the stand-in may start late."""
            return ask(*args, **{**kwargs, "timeout": 60})

        with env(PATH=stand.bare_path(bindir), XDG_CACHE_HOME=str(cache)):
            with mock.patch.object(subprocess, "check_output", patient):
                assert MODEL.vibe_session() == ""
                _vibe_file(cache, chain[19], json.dumps({"session": "step-20"}))
                assert MODEL.vibe_session() == "step-20"  # the 20th pid is still read
                (cache / "research-kit" / "vibe" / f"{chain[19]}.json").unlink()
                _vibe_file(cache, chain[20], json.dumps({"session": "step-21"}))
                assert MODEL.vibe_session() == ""  # the 21st is not
                cycle: str = f'#!/bin/sh\nprintf "{start} {start}\\n"\n'
                stand.stand_in(ps, cycle)
                assert MODEL.vibe_session() == ""
            # slower than the 2 s limit: who waits for its answer finds the session
            _vibe_file(cache, chain[19], json.dumps({"session": "waited"}))
            stand.stand_in(ps, f'#!/bin/sh\nsleep 30\nprintf "{rows}"\n')
            assert MODEL.vibe_session() == ""
            stand.stand_in(ps, "#!/bin/sh\nexit 3\n")
            assert MODEL.vibe_session() == ""


def test_sid_token() -> None:  # D-497, R15, I9 (DB-256)
    """The short token of a session id: an opencode id's random tail (last 8), any
    other id's first 8; hook/base.py's copy agrees (D-288). Two opencode sessions whose
    ids share their first 8 characters keep apart in every place rk's Python cuts an
    id. Known gap DB-257: the viewer (ui/src, slice(0, 8)) still shows the first 8."""
    cases: list[tuple[str, str]] = [
        ("ses_d89c25287ffeOsnkyojBNu3Uao", "jBNu3Uao"),
        ("ses_00000000000000000000000002", "00000002"),
        ("ses_12345678", "12345678"),
        ("7d32b8a6-8697-4e01-8ed8-f3c6c079192f", "7d32b8a6"),  # Claude Code
        ("01a270a7-0000-7000-8000-000000000001", "01a270a7"),  # Codex
        ("ses_stale", "ses_stal"),  # outside the form: unchanged
        ("ses_1234567", "ses_1234"),
        ("ses_d89c-25287ffeOsnkyo", "ses_d89c"),
        ("xses_12345678", "xses_123"),
        ("ses_12345678\n", "ses_1234"),
        ("aaaaaaaa-session-a", "aaaaaaaa"), ("", ""),
    ]
    hook_base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
    for sid, want in cases:
        assert (MODEL.sid_token(sid), hook_base.sid_token(sid)) == (want, want), sid
    oa: str = "ses_d89c25287ffeOsnkyojBNu3Uao"
    ob: str = "ses_d89c25287ffeOsnkyocli6MWSu"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        with env(OPENCODE_SESSION_ID=oa):
            code, out = lrun(repo, "add", "stage", "paper-x", "--open")  # S-1
            assert code == 0 and "claimed S-1 for session jBNu3Uao" in out, out
            assert lrun(repo, "token") == (0, "01\n")
        with env(OPENCODE_SESSION_ID=ob):
            assert lrun(repo, "token") == (0, "cli6MWSu\n")
            assert lrun(repo, "token", "--stages") == (0, "S-1 01 jBNu3Uao\n")
            lines: list[str] = start_lines(repo)
            assert lines[1:3] == [
                "stage: none claimed by this session",
                "S-1 claimed by jBNu3Uao; take over: rk stage-claim S-1",
            ], lines
            assert lrun(repo, "stage-claim", "S-1") == (
                0, "claimed S-1 for session cli6MWSu (taken over from jBNu3Uao)\n"
            )
            s1: str = next(
                x for x in lrun(repo, "list")[1].splitlines() if x.startswith("S-1 ")
            )
            assert " cli6MWSu " in s1 and "ses_" not in s1, s1
            out = lrun(repo, "show", "S-1")[1]
            assert f"\nshown: running cli6MWSu (claimed by session {ob})\n" in out, out
        with env(OPENCODE_SESSION_ID=oa):
            assert lrun(repo, "stage-unclaim", "S-1", "--note", "x") == (
                0, "unclaimed S-1 from session cli6MWSu: x\n"
            )
            assert "S-1 unclaimed by cli6MWSu: x; take it: rk stage-claim S-1" in (
                start_lines(repo)
            )


def test_hint_names_claude_only_under_claude_code() -> None:  # DB-251, D-489
    with env(RK_HARNESS="claude-code"):
        assert MODEL.fix_hint() == MODEL.HINT and "outside Claude" in MODEL.HINT
        assert str(MODEL.bad_line(1, "x")).endswith("; " + MODEL.HINT)
    for h in ("opencode", "codex", "none"):
        with env(RK_HARNESS=h):
            assert (
                MODEL.fix_hint() == MODEL.HINT_AGENT
                and "Claude" not in MODEL.fix_hint()
            ), h
            assert str(MODEL.bad_line(1, "x")).endswith("; " + MODEL.HINT_AGENT), h
            assert MODEL.hint_for(None) == MODEL.HINT_AGENT, h
            assert str(MODEL.bad_line(1, "x", MODEL.NEWER)).endswith(
                "; " + MODEL.NEWER
            ), h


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
        version: str = MODEL.KIT_VERSION.read_text().strip()
        assert all(e["kit"] == version for e in evs), evs
        assert [e.get("sid") for e in evs] == ["sess-1", "sess-1", None, None], evs
        assert "sid" not in evs[2] and "sid" not in evs[3], evs
        out: str = lrun(repo, "show", "T-1")[1]
        assert f"    kit={version} sid=sess-1\n" in out, out
        assert out.count(f"    kit={version}\n") == 2, out


def test_old_ledger_without_new_keys() -> None:
    """Events written before kit/sid/rules fold and print exactly as before."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        old: list[dict[str, object]] = [
            {"ts": "2026-01-01T10:00:00+01:00", "who": "lead", "ev": "add",
             "id": "S-1", "f": {"type": "stage", "title": "01-paper-x",
                                "status": "open", "owner": "lead", "stage": "",
                                "note": "", "links": [], "refs": []}},
            {"ts": "2026-01-01T10:01:00+01:00", "who": "lead", "ev": "add",
             "id": "T-1", "f": {"type": "task", "title": "imp", "status": "done",
                                "owner": "lead", "stage": "", "note": "",
                                "links": [], "refs": ["gone.md"], "imported": True,
                                "source": "A.md:1"}},
        ]  # fmt: skip
        (repo / CONST.LEDGER_REL).write_text("".join(json.dumps(e) + "\n" for e in old))
        st: dict[str, Any] = STORE.load(repo)
        assert st["T-1"].extra == {"imported": True, "source": "A.md:1"}, st
        for eid in ("S-1", "T-1"):
            out: str = lrun(repo, "show", eid)[1]
            hist: list[str] = out.split("history:\n")[1].splitlines()
            assert len(hist) == 1 and "kit=" not in out and "sid=" not in out, out
        with env(CLAUDE_CODE_SESSION_ID=None):  # mixed: old lines, then new ones
            assert lrun(repo, "add", "task", "new", "--note", "n")[0] == 0
        assert STORE.load(repo)["T-2"].stage == "S-1"
        assert "kit" in jl(repo)[-1] and "kit" not in jl(repo)[0]


def test_rules_on_stage_add_and_close() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "AGENTS.md").write_text("<!-- research-kit: 2026-01-01a -->\n# x\n")
        (repo / "pm/kinds/paper.md").write_text(
            "<!-- research-kit-kind paper: 2026-01-02b -->\n"
        )
        (repo / "pm/kinds/own.md").write_text("# no stamp\n")
        want: dict[str, str] = {
            "AGENTS.md": "2026-01-01a", "pm/kinds/paper.md": "2026-01-02b"
        }
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "add", "task", "t", "--note", "n")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        (repo / "AGENTS.md").write_text("<!-- research-kit: 2026-01-05c -->\n")
        lrun(repo, "close", "T-1", "--note", "ok")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0, out
        evs: list[dict[str, Any]] = jl(repo)
        assert evs[0]["rules"] == want, evs[0]
        assert evs[-1]["rules"] == {**want, "AGENTS.md": "2026-01-05c"}, evs[-1]
        assert all("rules" not in e for e in evs[1:-1]), evs
        out = lrun(repo, "show", "S-1")[1]
        assert "rules=AGENTS.md:2026-01-01a,pm/kinds/paper.md:2026-01-02b" in out, out
        assert "rules=AGENTS.md:2026-01-05c," in out, out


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
        assert STORE.load(repo)["T-1"].refs[-1] == "pm/stages/01-paper-x/notes/r.md"
        code, out = lrun(repo, "set", "T-1", "--ref-drop", str(inside))
        assert code == 0 and "pm/stages/01-paper-x/notes/r.md" not in (
            STORE.load(repo)["T-1"].refs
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


def test_ref_drop() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for name in ("a.md", "b.md", "c.md"):
            (repo / name).write_text(name)
        lrun(repo, "add", "task", "t", "--note", "n", "--ref", "a.md", "--ref", "b.md")
        (repo / "a.md").rename(Path(d) / "moved.md")  # moved away: the ref is stale
        code, out = lrun(repo, "set", "T-1", "--ref-drop", "a.md", "--ref", "c.md")
        assert code == 0 and out == "updated T-1: refs (no stage)\n", out
        assert STORE.load(repo)["T-1"].refs == ["b.md", "c.md"]
        show: str = lrun(repo, "show", "T-1")[1]
        assert '"a.md"' in show.split("history:")[1], show  # history keeps it
        n: int = len(jl(repo))
        code, out = lrun(repo, "set", "T-1", "--ref-drop", "x.md")
        assert code == 1 and "--ref-drop x.md: not a ref of T-1" in out, out
        assert "b.md, c.md" in out and len(jl(repo)) == n, out
        assert lrun(repo, "set", "T-1", "--ref-drop", "b.md")[0] == 0
        assert STORE.load(repo)["T-1"].refs == ["c.md"]


def test_show_several_ids() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "a", "--note", "n")
        lrun(repo, "add", "task", "b", "--note", "n", "--label", "01/W2")
        code, out = lrun(repo, "show", "T-1", "01/W2")
        assert code == 0 and out.startswith("id: T-1\n"), out
        assert "\n\nid: T-2\n" in out and out.count("history:") == 2, out
        code, out = lrun(repo, "show", "T-1", "T-9")
        assert code == 1 and out == "error: no such entry T-9\n", out


def test_add_receipt_names_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        out: str = lrun(repo, "add", "task", "a", "--note", "n")[1]
        assert out == "logged T-1: a (no stage)\n", out
        out = lrun(repo, "add", "stage", "paper-x", "--open")[1]
        assert out.startswith("logged S-1: 01-paper-x\n"), out
        out = lrun(repo, "add", "fetch", "smith")[1]
        assert out == "logged F-1: smith (stage S-1)\n", out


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
        # the commit hook as rk init leaves it (T-498)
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
        commit_all(repo)
        before: dict[str, bytes | None] = snapshot(Path(d))
        stamps: list[tuple[int, int]] = [  # a rewrite in the same second: new inode
            ((repo / f).stat().st_ino, (repo / f).stat().st_mtime_ns)
            for f in (CONST.LEDGER_REL, CONST.STATUS_REL)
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
            for f in (CONST.LEDGER_REL, CONST.STATUS_REL)
        ]
        assert now == stamps, (stamps, now)


def test_doctor_parse_error() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write("{torn\n")
        code, out = doctor(repo)
        assert code == 1 and out.startswith("HARD ledger does not parse (1)\n"), out
        assert "pm/ledger.jsonl:4: not a JSON line" in out, out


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


def test_doctor_missing_stage_folder() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        lrun(repo, "add", "stage", "02-paper-y", "--imported", "--source", "A:1")
        (repo / "pm/stages/01-paper-x").rename(Path(d) / "moved")
        code, out = doctor(repo)
        assert code == 1, out  # the imported stage has no folder: not a finding
        assert group(out, "missing stage folder") == ["S-1 pm/stages/01-paper-x/"]
        assert group(out, "missing ref") == [], out  # its own folder ref: once


def test_doctor_ledger_against_head() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        commit_all(repo)
        lrun(repo, "add", "task", "u", "--note", "n")  # appended: fine
        assert doctor(repo)[0] == 0
        path: Path = repo / CONST.LEDGER_REL
        lines: list[str] = path.read_text().splitlines(keepends=True)
        path.write_text(lines[0] + lines[2] + lines[1] + "".join(lines[3:]))
        code, out = doctor(repo)
        assert code == 1, out
        assert group(out, "ledger not append-only against HEAD") == [
            "pm/ledger.jsonl:2 differs from HEAD: lines were changed or removed, "
            "not only appended"
        ], out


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


def test_doctor_heading_names_fix() -> None:
    """Plan G3: the waste/ignored heading says how to fix it."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        (repo / "pm/waste/team").mkdir(parents=True)
        (repo / "pm/waste/team/r.md").write_text("x")
        lrun(repo, "set", "T-1", "--ref", "pm/waste/team/r.md")
        head: str = next(
            ln for ln in doctor(repo)[1].splitlines() if ln.startswith("SOFT ref in")
        )
        assert head == (
            "SOFT ref in a git-ignored or waste folder (move the file to the stage's "
            "notes/team/ or pm/logs/team/, then rk reref) (1)"
        ), head


def test_doctor_kit_ignored_places_not_flagged() -> None:
    """A ref the kit prescribes into a folder its own .gitignore ignores (the
    stage chat/ archive) is no finding; other ignored places are, pm/reviews/
    of older repos among them (new team reviews go to a tracked folder)."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        rels: tuple[str, ...] = (
            "pm/stages/01-paper-x/chat/INDEX.md", "pm/reviews/critic_x.md",
            "pm/scratch/x.md",
        )
        for rel in rels:
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text("x")
        (repo / ".gitignore").write_text(
            "pm/stages/*/chat/\npm/reviews/\npm/scratch/\n"
        )
        commit_all(repo)
        lrun(repo, "set", "T-1", *(x for rel in rels for x in ("--ref", rel)))
        assert group(doctor(repo)[1], CHECKS.G_IGNORED) == [  # reviews: a finding
            "T-1 pm/reviews/critic_x.md (ignored)", "T-1 pm/scratch/x.md (ignored)"
        ]


def close_err(repo: Path, *argv: str) -> tuple[int, str, str]:
    """(code, stdout, stderr) of a command run in-process with git available."""
    err: io.StringIO = io.StringIO()
    with contextlib.redirect_stderr(err), env(**GIT_ENV):
        code, out = lrun(repo, *argv)
    return code, out, err.getvalue()


def test_close_warns_on_uncommitted_refs() -> None:  # DB-78
    """close still closes, but names uncommitted --ref files and rk staged;
    committed refs, a non-git repo and local-only pm/ refs give no warning."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        commit_all(repo)
        (repo / "work.py").write_text("x")
        code, out, err = close_err(repo, "close", "T-1", "--note", "ok",
                                   "--ref", "work.py")
        assert code == 0 and out.startswith("closed T-1"), (code, out)
        assert STORE.load(repo)["T-1"].status == "done"
        assert err.startswith("warning: T-1 is closed, but its refs are not "
                              "committed: work.py;"), err
        assert "rk staged T-1" in err, err
        # committed: silent; drop never warns
        commit_all(repo)
        lrun(repo, "add", "task", "u", "--note", "n")
        (repo / "w2.py").write_text("x")
        assert close_err(repo, "drop", "T-2", "--note", "no", "--ref", "w2.py")[2] == ""
        lrun(repo, "add", "task", "v", "--note", "n")
        assert close_err(repo, "close", "T-3", "--note", "ok", "--ref", "w2.py")[2]
        commit_all(repo)
        lrun(repo, "add", "task", "w", "--note", "n")
        assert close_err(repo, "close", "T-4", "--note", "ok", "--ref", "w2.py")[2] == ""


def test_close_no_warning_outside_git_or_local_pm() -> None:  # DB-78
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))  # no git repo at all
        (repo / "work.py").write_text("x")
        code, _, err = close_err(repo, "close", "T-1", "--note", "ok",
                                 "--ref", "work.py")
        assert code == 0 and err == "", (code, err)
    with tempfile.TemporaryDirectory() as d:
        repo = staged_repo(Path(d))
        commit_all(repo)
        make_local(repo)
        (repo / "pm/logs").mkdir()
        (repo / "pm/logs/r.md").write_text("x")  # untracked, under pm/
        code, _, err = close_err(repo, "close", "T-1", "--note", "ok",
                                 "--ref", "pm/logs/r.md")
        assert code == 0 and err == "", (code, err)


# ---- DB-89: desc, files traced from a task branch ---------------------------


def raw_err(repo: Path, *argv: str) -> tuple[int, str, str]:
    """(code, stdout, stderr) of the command exactly as given, git available."""
    err: io.StringIO = io.StringIO()
    with contextlib.redirect_stderr(err), env(**GIT_ENV):
        code, out = lrun_raw(repo, *argv)
    return code, out, err.getvalue()


def raw_refused(repo: Path, *argv: str) -> str:
    """Output of a command run as given that must be refused and write nothing."""
    before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
    code, out = lrun_raw(repo, *argv)
    assert code == 1 and (repo / CONST.LEDGER_REL).read_bytes() == before, (argv, out)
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
        e: Entry = STORE.load(repo)["T-1"]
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
            x["commit"] == "" and set(x) == set(MODEL.FILE_KEYS) for x in e.files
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


def test_land_after_merge_keeps_files() -> None:  # D2: base...branch is empty
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        assert raw_err(repo, "staged", "T-1", "--note", "b", "--desc", "x")[0] == 0
        before: Entry = STORE.load(repo)["T-1"]
        git(repo, "merge", "-q", "--no-ff", "-m", "merge", "t/T-1")
        code, out, err = raw_err(repo, "land", "T-1", "--note", "merged")
        assert code == 0 and err == "", (out, err)  # desc came from staged
        e: Entry = STORE.load(repo)["T-1"]
        assert e.status == "done" and e.files == before.files, e
        assert e.commits == before.commits and e.branch == "t/T-1"


def test_start_branch_and_staged_branch_base() -> None:  # D2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        git(repo, "branch", "-m", "t/T-1", "work/x")
        assert lrun(repo, "start", "T-1", "--branch", "work/x")[0] == 0
        assert STORE.load(repo)["T-1"].branch == "work/x"
        code, out, err = raw_err(repo, "staged", "T-1", "--note", "b", "--desc", "x")
        e: Entry = STORE.load(repo)["T-1"]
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
        assert len(STORE.load(repo)["T-1"].files) == 4
        # pm/config.json `base`; a bad value is refused by the one reader
        assert lrun(repo, "start", "T-1")[0] == 0
        (repo / "pm/config.json").write_text('{"base": "dev"}\n')
        assert raw_err(repo, "staged", "T-1", "--note", "c")[0] == 0
        assert len(STORE.load(repo)["T-1"].files) == 4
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
        e: Entry = STORE.load(repo)["T-1"]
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
        assert STORE.load(repo)["T-2"].commits == e.commits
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
        e3: Entry = STORE.load(repo)["T-3"]
        assert code == 0 and len(e3.commits) == 1, out
        assert head_of(repo).startswith(e3.commits[0]), e3.commits
        lrun(repo, "reopen", "T-3", "--note", "again")
        out = refused(repo, "close", "T-3", "--note", "x", "--desc", "x",
                      "--commit", "zz")
        assert "want a commit hash" in out, out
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


def test_merge_commit_files_and_unmerged_close_warning() -> None:  # B2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        # close over an unmerged t/T-1: closes, and says what close does not do
        lrun(repo, "add", "task", "u", "--note", "n")
        git(repo, "branch", "t/T-2", "t/T-1")
        code, out, err = raw_err(repo, "close", "T-2", "--note", "n", "--desc", "x")
        assert code == 0 and STORE.load(repo)["T-2"].files == [], (out, err)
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
        e0: Entry = STORE.load(repo)["T-1"]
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
        e: Entry = STORE.load(repo)["T-1"]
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
        e = STORE.load(repo)["T-5"]
        assert code == 0 and "changes no files here" in err, err
        assert e.files == [] and len(e.commits) == 1


def test_tracing_minors_crit1_m4() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        assert raw_err(repo, "staged", "T-1", "--note", "b", "--desc", "x")[0] == 0
        # a commit of the branch adds no second row for a file the branch trace has
        tip: str = head_of(repo, "t/T-1")
        code, out, err = raw_err(repo, "land", "T-1", "--note", "m", "--commit", tip)
        e: Entry = STORE.load(repo)["T-1"]
        assert code == 0 and len(e.files) == 4, [x["path"] for x in e.files]
        assert sorted(str(x["path"]) for x in e.files) == sorted(TRACED), e.files
        # a branch with no commits beyond the base: staged says so, land does not
        lrun(repo, "add", "task", "u", "--note", "n")
        git(repo, "branch", "t/T-2", "main")
        code, out, err = raw_err(repo, "staged", "T-2", "--note", "b", "--desc", "x")
        assert code == 0 and "branch t/T-2 has no commits beyond main" in err, err
        code, out, err = raw_err(repo, "land", "T-2", "--note", "m")
        assert code == 0 and "no commits beyond" not in err, err
        # search --file: a folder or empty name is refused; "" old names never match
        assert "needs a file path" in lrun(repo, "search", "--file", ".")[1]
        assert lrun(repo, "search", "--file", "")[0] == 1


def test_desc_with_several_ids_is_refused() -> None:  # crit1 m5
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        lrun(repo, "add", "task", "b", "--note", "n")
        out = raw_refused(repo, "staged", "T-1", "T-2", "--note", "s", "--desc", "Both.")
        assert out == (
            "error: --desc describes one entry: give one ID, and run the command "
            "once per ID\n"
        ), out
        assert lrun_raw(repo, "staged", "T-1", "--note", "s", "--desc", "One.")[0] == 0
        assert lrun_raw(repo, "staged", "T-2", "--note", "s", "--desc", "Two.")[0] == 0
        # every entry has one: a --desc over several ids is only a (kept) no-op
        assert lrun_raw(repo, "land", "--note", "m", "--desc", "Kept.")[0] == 0


def test_no_branch_or_no_git_no_files_no_error() -> None:  # D2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        add_bare(repo, "task", "u")
        code, out, err = raw_err(repo, "staged", "T-2", "--note", "b", "--desc", "x")
        e: Entry = STORE.load(repo)["T-2"]
        assert code == 0 and err == "" and e.files == [] and e.branch == "", (e, err)
    with tempfile.TemporaryDirectory() as d:
        repo = staged_repo(Path(d))  # no git repo at all
        code, out, err = raw_err(repo, "staged", "T-1", "--note", "b", "--desc", "x")
        assert code == 0 and err == "", (out, err)
        code, out, err = raw_err(
            repo, "land", "T-1", "--note", "m", "--commit", "abcd1234"
        )  # git cannot run: nothing stored, not an error
        assert code == 0 and STORE.load(repo)["T-1"].files == [], (out, err)


def test_files_relative_to_a_repo_below_the_git_top() -> None:  # D2
    """The repo is a subfolder of the git repo: paths read as refs do, files of
    sibling folders are left out (both branch and --commit reads)."""
    with tempfile.TemporaryDirectory() as d:
        top: Path = Path(d)
        repo: Path = staged_repo(top)  # top/repo
        git(top, "init", "-q")
        (repo / "a.txt").write_text("a\n")
        (top / "outside.txt").write_text("o\n")
        git(top, "add", "-A")
        git(top, "commit", "-q", "-m", "base")
        git(top, "branch", "-M", "main")
        git(top, "checkout", "-q", "-b", "t/T-1")
        (repo / "a.txt").write_text("a\nb\n")
        (top / "outside.txt").write_text("o\np\n")
        git(top, "commit", "-q", "-am", "work")
        git(top, "checkout", "-q", "main")
        code, out, err = raw_err(repo, "staged", "T-1", "--note", "b", "--desc", "x")
        e: Entry = STORE.load(repo)["T-1"]
        assert code == 0 and [x["path"] for x in e.files] == ["a.txt"], (err, e.files)
        lrun(repo, "add", "task", "u", "--note", "n")
        full: str = head_of(top, "t/T-1")
        code, out, err = raw_err(repo, "close", "T-2", "--note", "n", "--desc", "x",
                                 "--commit", full)
        e = STORE.load(repo)["T-2"]
        assert code == 0 and [x["path"] for x in e.files] == ["a.txt"], (err, e.files)


def test_parse_diff_shapes() -> None:  # D2: no git needed
    ns: bytes = b"R100\0r.txt\0q.txt\0D\0d.txt\0A\0n b.txt\0T\0t.sh\0M\0bin.dat\0"
    nu: bytes = (
        b"1\t0\t\0r.txt\0q.txt\0" b"0\t1\td.txt\0" b"2\t0\tn b.txt\0"
        b"1\t1\tt.sh\0" b"-\t-\tbin.dat\0"
    )
    got: list[dict[str, object]] = GIT._parse_diff(ns, nu, "abc1234")
    assert [(x["status"], x["old"], x["path"], x["add"], x["del"]) for x in got] == [
        ("R", "r.txt", "q.txt", 1, 0), ("D", "", "d.txt", 0, 1),
        ("A", "", "n b.txt", 2, 0), ("M", "", "t.sh", 1, 1),
        ("M", "", "bin.dat", -1, -1),
    ], got
    assert all(x["commit"] == "abc1234" for x in got)
    assert GIT._parse_diff(b"", b"", "") == []


def test_desc_ending_commands_need_one() -> None:  # D1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        add_bare(repo, "task", "b")
        add_bare(repo, "debt", "c", note="")
        why: str = "needs --desc: full sentences for a human reader"
        for argv in (("close", "T-1"), ("staged", "T-1")):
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
        assert code == 0 and STORE.load(repo)["T-3"].desc == "Did it myself.", out
        lrun(repo, "staged", "T-2", "--note", "w", "--desc", "Staged it.")
        assert lrun_raw(repo, "land", "--note", "m")[0] == 0  # desc from staged
        # a later desc counts; --desc on staged/land fills, rk set replaces
        assert lrun_raw(repo, "set", "T-1", "--desc", "Early text.")[0] == 0
        assert lrun_raw(repo, "close", "T-1", "--note", "ok")[0] == 0
        assert STORE.load(repo)["T-1"].desc == "Early text."
        code, _ = lrun_raw(repo, "close", "DB-1", "--note", "ok", "--desc", " New. ")
        assert code == 0
        assert STORE.load(repo)["DB-1"].desc == "New."
        # a decision is dropped with a desc too; reopen needs none
        add_bare(repo, "decision", "q", status="done")
        out = raw_refused(repo, "drop", "D-2", "--note", "x")
        assert "needs --desc" in out, out
        assert lrun_raw(repo, "reopen", "T-1", "--note", "again")[0] == 0
        # set --desc replaces; empty text is refused; add --desc stores
        assert lrun_raw(repo, "set", "T-1", "--desc", "Replaced.")[0] == 0
        assert STORE.load(repo)["T-1"].desc == "Replaced."
        out = raw_refused(repo, "set", "T-1", "--desc", "  ")
        assert out.startswith("error: --desc needs text"), out
        code, out = lrun_raw(repo, "add", "task", "n", "--note", "n", "--desc", "At.")
        assert code == 0 and STORE.load(repo)["T-4"].desc == "At.", out


def test_land_desc_fills_only_missing() -> None:  # D1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        add_bare(repo, "task", "b")
        assert lrun_raw(repo, "staged", "T-1", "--note", "s", "--desc", "One.")[0] == 0
        assert lrun_raw(repo, "staged", "T-2", "--note", "s", "--desc", "Two.")[0] == 0
        code, out, err = raw_err(repo, "land", "--note", "m", "--desc", "Land text.")
        assert code == 0, out
        assert "note: T-1 keeps its desc; rk set T-1 --desc replaces it" in err, err
        st: dict[str, Entry] = STORE.load(repo)
        assert (st["T-1"].desc, st["T-2"].desc) == ("One.", "Two.")


# bughunt L4: an editor's UTF-8 BOM before line 1 is read past, never written
def test_ledger_with_a_bom_reads() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        path: Path = repo / CONST.LEDGER_REL
        path.write_bytes(b"\xef\xbb\xbf" + ev_line("T-1", "first").encode())
        code, out = lrun(repo, "show", "T-1")
        assert code == 0 and "title: first" in out, out
        assert lrun(repo, "add", "task", "second", "--note", "n")[0] == 0
        assert doctor(repo)[0] == 0
        raw: bytes = path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf{") and raw.count(b"\xef\xbb\xbf") == 1
        assert [e.id for e in STORE.load(repo).values()] == ["T-1", "T-2"]
        assert STORE.load(repo)["T-2"].lines == [2]  # line numbers as before


def test_newer_kit_line_gives_one_clear_error() -> None:  # D-139: clean break
    """A line that fails to load and was written by a newer kit names the kit
    and the fix, not the field; the same line from an older kit does not."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        ok: str = ev_line("T-1", "t")
        bad: dict[str, object] = MODEL.make_event("lead", "set", "T-1", {"files": "x"})
        for kit, newer in (("99.0.0", True), ("0.0.1", False), ("junk", False)):
            bad["kit"] = kit
            (repo / CONST.LEDGER_REL).write_text(ok + json.dumps(bad) + "\n")
            code, out = lrun(repo, "list")
            assert code == 1, out
            if newer:
                assert out.startswith(
                    "error: pm/ledger.jsonl line 2 was written by kit 99.0.0, newer "
                    f"than this rk ({MODEL.kit_version()}): update research-kit, then "
                    "run rk-sync and rk-doctor"
                ), out
            else:
                assert "field files must be a list" in out, out
        # an unknown list field of a future kit (the case an old rk meets)
        fut: dict[str, object] = MODEL.make_event("lead", "set", "T-1", {"zzz": ["a"]})
        fut["kit"] = "99.0.0"
        (repo / CONST.LEDGER_REL).write_text(ok + json.dumps(fut) + "\n")
        out = lrun(repo, "list")[1]
        assert out.startswith("error: pm/ledger.jsonl line 2 was written by kit 99"), out
        fut["kit"] = MODEL.kit_version()  # the same kit: the plain field error
        (repo / CONST.LEDGER_REL).write_text(ok + json.dumps(fut) + "\n")
        assert "field zzz must be a string or boolean" in lrun(repo, "list")[1]
        assert (
            MODEL._version("0.2.10") > MODEL._version("0.2.9")
            and MODEL._version("x") == ()
        )
        assert MODEL._version("0.2.10+hotfix") > MODEL._version("0.2.10")  # T-213


KIT_ORDER: tuple[str, ...] = (  # T-213: strictly ascending
    "0.2.9", "0.2.10", "0.2.10+hotfix", "0.2.10+hotfix2", "0.2.10+hotfix3",
    "0.2.10+hotfix10", "0.2.11", "0.3.0-dev", "0.3.0", "0.3.0+hotfix",
)


def test_kit_version_order() -> None:  # T-213
    for i, low in enumerate(KIT_ORDER):
        for high in KIT_ORDER[i + 1:]:
            assert MODEL._version(low) < MODEL._version(high), (low, high)
            assert not MODEL._version(low) >= MODEL._version(high), (low, high)
        assert MODEL._version(low) == MODEL._version(low) and MODEL._version(low), low
    # a number at the end decides, then the text; a pre-release stays below its release
    assert MODEL._version("0.2.10+a2") < MODEL._version("0.2.10+b2")
    assert (
        MODEL._version("0.3.0-dev")
        < MODEL._version("0.3.0-rc1")
        < MODEL._version("0.3.0")
    )
    assert MODEL._version("0.3.0-dev") > MODEL._version("0.2.99+hotfix9")
    # neither form: not comparable, as before
    for junk in ("", "x", "unknown", "0.2.", "0.2.10+", "0.2.10-", "v0.2.10", "0.2 .1",
                 "0.2.10+a b", "0.2.10+hot_fix", "-dev", "+hotfix"):
        assert MODEL._version(junk) == (), junk


@contextlib.contextmanager
def as_kit(version: str) -> Iterator[None]:
    """`MODEL.kit_version()` answers `version` for the block."""
    real: Callable[[], str] = MODEL.kit_version
    MODEL.kit_version = lambda: version
    try:
        yield
    finally:
        MODEL.kit_version = real


def test_newer_kit_with_suffixed_versions() -> None:  # T-213
    """This kit is 0.2.10+hotfix2: lines of 0.2.10+hotfix3, 0.2.11, 0.3.0-dev and
    0.3.0 are newer (clear error, upgrade hint); 0.2.10+hotfix2, 0.2.10+hotfix and
    0.2.10 are not."""
    newer: tuple[str, ...] = ("0.2.10+hotfix3", "0.2.11", "0.3.0-dev", "0.3.0")
    not_newer: tuple[str, ...] = (
        "0.2.10+hotfix2", "0.2.10+hotfix", "0.2.10", "0.2.9", "junk", "",
    )
    stage: str = ev_line("S-1", "01-paper-x", typ="stage")
    bad_claim: dict[str, object] = MODEL.make_event(
        "lead", "claim", "S-1", {"session": 7}
    )
    with tempfile.TemporaryDirectory() as d, as_kit("0.2.10+hotfix2"):
        repo: Path = new_repo(Path(d))
        ok: str = ev_line("T-1", "t")
        bad: dict[str, object] = MODEL.make_event("lead", "set", "T-1", {"files": "x"})
        for kit in (*newer, *not_newer):
            bad["kit"] = bad_claim["kit"] = kit
            (repo / CONST.LEDGER_REL).write_text(ok + json.dumps(bad) + "\n")
            code, out = lrun(repo, "list")
            assert code == 1, (kit, out)
            if kit in newer:
                assert out.startswith(
                    f"error: pm/ledger.jsonl line 2 was written by kit {kit}, newer "
                    "than this rk (0.2.10+hotfix2): update research-kit, then run "
                    "rk-sync and rk-doctor"
                ), (kit, out)
            else:
                assert "field files must be a list" in out, (kit, out)
            # the bad claim line: the same four get the upgrade hint through fold
            text: str = stage + json.dumps(bad_claim) + "\n"
            try:
                MODEL.fold(STORE.parse(text.encode()))
                raise AssertionError(f"folded a bad claim, kit {kit!r}")
            except MODEL.LedgerError as err:
                if kit in newer:  # fold names the kit; the hint is the helper's
                    assert f"written by kit {kit}" in str(err), (kit, err)
                    assert MODEL.hint_for(kit) == MODEL.NEWER, kit
                else:
                    assert str(err).endswith(f"; {MODEL.HINT}"), (kit, err)
                    assert MODEL.hint_for(kit) == MODEL.HINT, kit


# ---- S-6 W3: claims (R2-R4, D-153, D-165) -------------------------------------
SA: str = "aaaaaaaa-session-a"  # two sessions (no real id form: anon_check)
SB: str = "bbbbbbbb-session-b"


def test_claim_line_stops_an_older_reader() -> None:  # R2, D-165: clean break
    """A reader that knows only add and set (0.2.8) meets a claim line of a
    newer kit: its newer-kit error, not a field error."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        with env(CLAUDE_CODE_SESSION_ID=SA):
            assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0
        assert [e["ev"] for e in jl(repo)] == ["add", "claim"]
        kit: Callable[[], str] = MODEL.kit_version
        events: tuple[str, ...] = MODEL.EVENTS
        try:
            MODEL.kit_version, MODEL.EVENTS = (lambda: "0.0.1"), ("add", "set")
            code, out = lrun(repo, "list")
        finally:
            MODEL.kit_version, MODEL.EVENTS = kit, events
        assert code == 1 and out.startswith(
            f"error: pm/ledger.jsonl line 2 was written by kit {kit()}, newer than "
            "this rk (0.0.1): update research-kit, then run rk-sync and rk-doctor"
        ), out


def test_claim_fold_rules() -> None:  # R2
    """fold takes a claim on a stage, f {"session": id} only; on a stage that is
    not open it has no effect (F2: a union merge); a second claim of a session
    moves it; a status other than open ends it."""
    stage: str = ev_line("S-1", "01-paper-x", typ="stage")
    task: str = ev_line("T-1", "t")

    def claim(eid: str, f: dict[str, object]) -> str:
        return json.dumps(MODEL.make_event("lead", "claim", eid, f)) + "\n"

    def fold(text: str) -> dict[str, Entry]:
        return MODEL.fold(STORE.parse(text.encode()))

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
        except MODEL.LedgerError as err:
            assert want in str(err), err
    two: str = stage + ev_line("S-2", "02-paper-y", typ="stage")
    st: dict[str, Entry] = fold(two + claim("S-1", {"session": SA}))
    assert (st["S-1"].claim, st["S-1"].status, st["S-2"].claim) == (SA, "open", "")
    st = fold(two + claim("S-1", {"session": SA}) + claim("S-2", {"session": SA}))
    assert (st["S-1"].claim, st["S-2"].claim) == ("", SA)  # one per session
    st = fold(two + claim("S-1", {"session": SA}) + claim("S-1", {"session": SB}))
    assert st["S-1"].claim == SB  # taken over
    done: str = json.dumps(MODEL.make_event("lead", "set", "S-1", {"status": "done"}))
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


def test_unclaim_fold_and_upgrade_hint() -> None:  # D-217
    """An empty-session claim ends the stage's claim and keeps the holder in
    `unclaimed` until the next claim or status change; on a stage that is not
    open it is ignored like any claim. An unknown ev and a bad claim line end
    with the upgrade hint."""
    stage: str = ev_line("S-1", "01-paper-x", typ="stage")

    def claim(eid: str, sess: object) -> str:
        return json.dumps(
            MODEL.make_event("lead", "claim", eid, {"session": sess})
        ) + "\n"

    def fold(text: str) -> dict[str, Entry]:
        return MODEL.fold(STORE.parse(text.encode()))

    st: dict[str, Entry] = fold(stage + claim("S-1", SA) + claim("S-1", ""))
    assert (st["S-1"].claim, st["S-1"].unclaimed, st["S-1"].status) == (
        "", SA, "open"
    ), st["S-1"]
    assert STATUS.shown_status(st, st["S-1"]) == "open" and st["S-1"].lines == [1, 2, 3]
    # crit3 m1: a second empty claim (a union merge) keeps the holder
    st = fold(stage + claim("S-1", SA) + claim("S-1", "") + claim("S-1", ""))
    assert (st["S-1"].claim, st["S-1"].unclaimed) == ("", SA), st["S-1"]
    st = fold(stage + claim("S-1", SA) + claim("S-1", "") + claim("S-1", SB))
    assert (st["S-1"].claim, st["S-1"].unclaimed) == (SB, "")  # retaken
    done: str = json.dumps(MODEL.make_event("lead", "set", "S-1", {"status": "done"}))
    st = fold(stage + claim("S-1", SA) + claim("S-1", "") + done + "\n")
    assert (st["S-1"].claim, st["S-1"].unclaimed) == ("", "")
    st = fold(stage + done + "\n" + claim("S-1", ""))  # ignored: not open
    assert (st["S-1"].status, st["S-1"].lines) == ("done", [1, 2])
    events: list[tuple[int, dict[str, object]]] = STORE.parse(
        (stage + done + "\n" + claim("S-1", "")).encode()
    )
    assert CHECKS._ignored_claims(events) == [(3, "S-1")]
    unknown: str = json.dumps(MODEL.make_event("lead", "pause", "S-1", {}))
    try:  # an unknown ev keeps the upgrade hint
        fold(stage + unknown + "\n")
        raise AssertionError("folded an unknown ev")
    except MODEL.LedgerError as err:
        assert "unknown ev 'pause'" in str(err) and str(err).endswith(
            "; a newer research-kit may have written it: update the plugin"
        ), err
    # DB-124 m3: a bad claim line of this kit gets the plain hint; the upgrade hint
    # only when the line's kit is newer (fold then names the kit, as for any line)
    bad: str = claim("S-1", 7)
    try:
        fold(stage + bad)
        raise AssertionError("folded a bad claim")
    except MODEL.LedgerError as err:
        want: str = 'a claim needs f {"session": <session id>} only'
        assert want in str(err) and str(err).endswith(f"; {MODEL.HINT}"), err
        assert "newer" not in str(err), err
    for kit in ("", "unknown", None):  # no kit stamp, or no version: plain hint
        row: dict[str, Any] = json.loads(bad)
        if kit is None:
            del row["kit"]
        else:
            row["kit"] = kit
        try:
            fold(stage + json.dumps(row) + "\n")
            raise AssertionError(f"folded a bad claim, kit {kit!r}")
        except MODEL.LedgerError as err:
            assert str(err).endswith(f"; {MODEL.HINT}"), (kit, err)
    row = json.loads(bad)
    row["kit"] = "99.0.0"
    try:
        fold(stage + json.dumps(row) + "\n")
        raise AssertionError("folded a bad claim of a newer kit")
    except MODEL.LedgerError as err:
        assert "was written by kit 99.0.0, newer than this rk" in str(err), err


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
            STORE.load(repo), STORE.load(repo)["S-2"]
        ) == "running"
        status: str = (repo / CONST.STATUS_REL).read_text()
        assert "- S-1 01-paper-x (running aaaaaaaa 0m; tasks: 1 open)" in status, status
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
        st: dict[str, Entry] = STORE.load(repo)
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
        assert STORE.load(repo)["S-3"].claim == "" and jl(repo)[-1]["ev"] == "set"
        # stage-close ends the claim; reopen claims it for the reopening session
        for t in ("T-2", "T-3"):
            lrun(repo, "close", t, "--note", "ok")
        sign_off_close(repo, "S-2")
        assert STORE.load(repo)["S-2"].claim == ""
        record: str = (repo / "pm/stages/02-paper-y/LEDGER.md").read_text()
        assert "running" not in record and "\nsid: bbbbbbbb-" in record, record
        with env(CLAUDE_CODE_SESSION_ID=SB):
            code, out = lrun(repo, "reopen", "S-2", "--note", "more")
        assert code == 0 and out == (
            "reopened S-2: more\nclaimed S-2 for session bbbbbbbb\n"
        ), out
        assert STORE.load(repo)["S-2"].claim == SB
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
            ("set", "S-1", {"note": "pause: wait for data",
                            "reason": "pause: wait for data"}, SB),
            ("claim", "S-1", {"session": ""}, SB),
        ], evs
        st: Entry = STORE.load(repo)["S-1"]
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
        st = STORE.load(repo)["S-1"]
        assert (st.claim, st.unclaimed) == (SB, "")
        # blind9 3: the pause reason is shown only while the stage is unclaimed
        out = lrun(repo, "show", "S-1")[1]
        assert "\nreason:" not in out and "pause: wait for data" in out, out  # note
        with env(CLAUDE_CODE_SESSION_ID=SA):
            lrun(repo, "stage-unclaim", "S-1", "--note", "again")
        assert "\nreason: again\n" in lrun(repo, "show", "S-1")[1]


def test_show_keeps_a_reason_not_from_unclaim() -> None:  # blind9 3
    """A claimed stage's reason from a reopen is no pause reason: show keeps it."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        with env(CLAUDE_CODE_SESSION_ID=SA):
            assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0
            assert lrun(repo, "stage-unclaim", "S-1", "--note", "pause")[0] == 0
            assert lrun(repo, "stage-claim", "S-1")[0] == 0
        sign_off_close(repo, "S-1")
        with env(CLAUDE_CODE_SESSION_ID=SA):
            assert lrun(repo, "reopen", "S-1", "--note", "more work")[0] == 0
        st: Entry = STORE.load(repo)["S-1"]
        assert st.claim == SA and st.extra["reason"] == "more work", st
        assert "\nreason: more work\n" in lrun(repo, "show", "S-1")[1]


def test_desc_placeholder_refused() -> None:  # blind9 2
    """A --desc that is only an example's `<...>` placeholder is refused on
    every command that takes --desc; an import is exempt."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        want: str = (
            "error: --desc '<for a human>' is a placeholder from an example: "
            "replace it with full sentences for a human reader\n"
        )
        ph: tuple[str, str] = ("--desc", " <for a human> ")
        assert lrun(repo, "add", "task", "t", "--note", "n")[0] == 0  # T-1
        for argv in (
            ("add", "decision", "x", "--owner", "user", *ph),
            ("supersede", "T-1", "u", "--owner", "user", *ph),
            ("set", "T-1", *ph),
            ("close", "T-1", "--note", "ok", *ph),
            ("drop", "T-1", "--note", "no", *ph),
            ("shelve", "T-1", "--note", "later", *ph),
            ("staged", "T-1", "--note", "s", *ph),
        ):
            assert raw_refused(repo, *argv) == want, argv
        assert raw_refused(repo, "set", "T-1", "--desc", "<text>").startswith(
            "error: --desc '<text>' is a placeholder"
        )
        assert "is a placeholder" in raw_refused(repo, "set", "T-1", "--desc", "<...>")
        # a desc that only holds a placeholder among words is a desc
        for text in ("Keeps <x> as is.", "..."):
            assert lrun_raw(repo, "set", "T-1", "--desc", text)[0] == 0, text
        code, out = lrun_raw(
            repo, "add", "decision", "old", "--imported", "--source", "a:1",
            "--status", "done", "--owner", "user", "--note", "n",
            "--desc", "<for a human>",
        )
        assert code == 0, out  # imports exempt


def test_reopen_of_several_stages_claims_the_last() -> None:  # R2 (lead: one line)
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in ("01-software-old", "02-paper-old"):
            lrun(repo, "add", "stage", t, "--imported", "--status", "done",
                 "--source", "old.md:1")
            (repo / "pm/stages" / t).mkdir(parents=True)
        with env(CLAUDE_CODE_SESSION_ID=SA):  # no stage open: no claim lines
            assert not any(x.startswith("stage:") for x in start_lines(repo))
            assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-3
            code, out = lrun_raw(repo, "reopen", "S-1", "S-2", "--note", "x")
        assert code == 0 and out == (
            "reopened S-1: x\nreopened S-2: x\n"
            "claimed S-2 for session aaaaaaaa; S-3 is no longer claimed by this "
            "session\n"
        ), out
        assert [e["ev"] for e in jl(repo)[-3:]] == ["set", "set", "claim"]
        st: dict[str, Entry] = STORE.load(repo)
        assert [st[i].claim for i in ("S-1", "S-2", "S-3")] == ["", SA, ""]


def test_token() -> None:  # S-6 R7 (D-154): file token of the calling session
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "token") == (0, "")  # no session id: nothing
        with env(CLAUDE_CODE_SESSION_ID=SA):
            assert lrun(repo, "token") == (0, "aaaaaaaa\n")  # no claim: sid8
            assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1
            assert lrun(repo, "token") == (0, "01\n")  # the claimed stage's code
        lrun(repo, "add", "stage", "old-x", "--imported", "--source", "a:1",
             "--status", "open")  # S-2: no NN code, its id stands in
        with env(CLAUDE_CODE_SESSION_ID=SB):
            code, out = lrun(repo, "stage-claim", "S-2")
            assert code == 0, out
            assert lrun(repo, "token") == (0, "S-2\n"), lrun(repo, "token")
            code, out = lrun(repo, "token", "--stages")
        assert code == 0 and out == "S-1 01 aaaaaaaa\nS-2 S-2 bbbbbbbb\n", out
        assert lrun(repo, "add", "stage", "paper-y", "--open")[0] == 0  # S-3
        out = lrun(repo, "token", "--stages")[1]
        assert out.endswith("\nS-3 02 -\n"), out  # unclaimed: -


def test_stage_close_checks_again_under_the_lock() -> None:  # R5, DB-21
    """A HARD finding that appears after the pre-lock checks (another session
    moved the stage folder away) refuses the close inside the lock."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = staged_repo(root)  # S-1 01-paper-x, T-1, D-1
        lrun(repo, "close", "T-1", "--note", "ok")
        real: Callable[..., dict[str, Entry]] = STORE.append

        def racing(*args: object, **kw: object) -> dict[str, Entry]:
            (repo / "pm/stages/01-paper-x").rename(root / "moved")
            return real(*args, **kw)

        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        STORE.append = racing
        try:
            code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        finally:
            STORE.append = real
        assert code == 1 and "HARD missing stage folder (1)" in out, out
        assert "error: stage-close S-1 refused: 1 HARD finding(s) above" in out, out
        assert (repo / CONST.LEDGER_REL).read_bytes() == before
        (root / "moved").rename(repo / "pm/stages/01-paper-x")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and out.startswith(CLOSED_D1), out


def test_search_file_matches_ref_suffix() -> None:  # as the viewer does
    refs: list[str] = ["a/b.py:12", "c.md#s", "d.py"]
    e: Entry = Entry("T-1", "task", "t", "open", "x", "", "", [], refs, "", "", {}, [])
    for p, want in (("a/b.py", True), ("c.md", True), ("d.py", True),
                    ("a/b.p", False), ("b.py", False), ("a/b.py:12", False)):
        assert VIEWS._names_file(e, p) is want, p


def test_files_field_shape_refused_on_load() -> None:  # D2: the stored shape
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        good: dict[str, object] = {"path": "a", "old": "", "status": "M",
                                   "add": 1, "del": 0, "commit": ""}
        for bad in ({**good, "status": "X"}, {**good, "add": True},
                    {"path": "a"}, {**good, "extra": 1}, "a"):
            line: str = json.dumps(MODEL.make_event("lead", "add", "T-1", {
                "type": "task", "title": "t", "status": "open", "owner": "x",
                "stage": "", "note": "n", "links": [], "refs": [], "files": [bad],
            })) + "\n"
            (repo / CONST.LEDGER_REL).write_text(line)
            try:
                STORE.load(repo)
            except MODEL.LedgerError as err:
                assert "files" in str(err), err
            else:
                raise AssertionError(f"accepted {bad!r}")
        ok: str = json.dumps(MODEL.make_event("lead", "add", "T-1", {
            "type": "task", "title": "t", "status": "open", "owner": "x",
            "stage": "", "note": "n", "links": [], "refs": [], "files": [good],
            "branch": "t/T-1", "commits": ["abc1234"], "desc": "D.",
        })) + "\n"
        (repo / CONST.LEDGER_REL).write_text(ok)
        e: Entry = STORE.load(repo)["T-1"]
        assert e.files == [good] and e.branch == "t/T-1" and e.desc == "D."
        assert e.commits == ["abc1234"] and e.extra == {}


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
        assert STORE.load(repo)["S-1"].status == "open"
        assert rec.read_text() == first  # left as it is until the next close
        assert lrun(repo, "reopen", "T-1", "--note", "more")[0] == 0  # check passes
        assert lrun(repo, "start", "T-1")[0] == 0
        assert lrun(repo, "add", "task", "u", "--note", "n", "--stage", "S-1")[0] == 0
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
        assert text == RECORD.render_stage_record(STORE.read_events(repo), "S-1")
        assert "- T-2 task done (lead) u\n" in text and "- D-3 ok3" in text, text
        st: Any = STORE.load(repo)["S-1"]
        assert st.status == "done" and st.extra["reason"] == "closed"
        assert st.extra["signed_off"].split(", ")[-1] == "D-3", st
        assert st.links == ["D-1", "D-3"], st.links
        commit_all(repo)
        assert doctor(repo) == (0, "doctor: no findings\n")
        assert doctor(repo, "--stage", "S-1") == (0, "doctor S-1: no findings\n")


def reopened_repo(root: Path) -> Path:
    """S-1 (01-paper-x) closed with D-1, DB-1 logged stage-less while it was
    closed, S-1 reopened, a new sign-off D-2 logged, not yet closed again."""
    repo: Path = staged_repo(root)
    lrun(repo, "close", "T-1", "--note", "ok")
    lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
    lrun(repo, "add", "debt", "gap")  # DB-1: no stage open, so none
    lrun(repo, "reopen", "S-1", "--note", "closed too early")
    lrun(repo, "add", "decision", "ok2", "--owner", "user", "--link", "S-1")
    return repo


def test_reopened_stage_record_write_failure() -> None:  # blind11 F1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = reopened_repo(Path(d))
        rec: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
        first: str = rec.read_text()
        real: Callable[..., None] = os.replace

        def deny(src: str | Path, dst: str | Path) -> None:
            if str(dst).endswith("LEDGER.md"):
                raise OSError(13, "denied")
            real(src, dst)

        MODEL.os.replace = deny
        try:
            code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")
        finally:
            MODEL.os.replace = real
        assert code == 1 and "could not be written" in out, out
        assert STORE.load(repo)["S-1"].status == "done" and rec.read_text() == first
        code, out = lrun(repo, "stage-close", "S-1")  # the documented rerun
        assert code == 0 and out.startswith("S-1 is already closed"), out
        text: str = rec.read_text()
        assert text == RECORD.render_stage_record(STORE.read_events(repo), "S-1"), text
        assert "Window: ledger lines 1 to 5 (" in text, text
        assert f"), 7 to {len(jl(repo))} (" in text, text
        code, out = lrun(repo, "stage-close", "S-1")  # current now: plain refusal
        assert code == 1 and "S-1 is done, not open" in out, out


def test_doctor_gap_of_reopened_stage() -> None:  # blind11 F2, crit8 m1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = reopened_repo(Path(d))
        late: list[str] = ["DB-1 (after S-1) gap"]
        out: str = doctor(repo)[1]
        assert (
            group(out, CHECKS.G_LATE) == late
            and group(out, CHECKS.G_NOSTAGE) == []
        ), out
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")
        out = doctor(repo)[1]
        assert (
            group(out, CHECKS.G_LATE) == late
            and group(out, CHECKS.G_NOSTAGE) == []
        ), out
        lrun(repo, "add", "debt", "after")  # DB-2, after the second close
        out = doctor(repo)[1]
        assert group(out, CHECKS.G_LATE) == ["DB-2 (after S-1) after", *late], out


def test_doctor_reopened_imported_stage() -> None:  # blind14 F1, crit8-r12 m1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "01-paper-old", "--imported", "--source",
             "old.md:1", "--status", "done")  # line 1
        (repo / "pm/stages/01-paper-old").mkdir(parents=True)
        (repo / "old.md").write_text("x\n")  # its source is there (DB-94)
        lrun(repo, "add", "stage", "software-x", "--open")  # line 2
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-2")
        lrun(repo, "stage-close", "S-2", "--sign-off", "D-1")  # line 4
        commit_all(repo)
        assert doctor(repo) == (0, "doctor: no findings\n")  # S-1 still skipped
        lrun(repo, "reopen", "S-1", "--note", "redo")  # line 5
        lrun(repo, "add", "decision", "ok2", "--owner", "user", "--link", "S-1")
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")  # line 7
        lrun(repo, "add", "debt", "made after")  # DB-1, no stage open
        out: str = doctor(repo)[1]
        assert group(out, CHECKS.G_LATE) == ["DB-1 (after S-1) made after"], out
        assert group(out, CHECKS.G_UNCOMMITTED) == [
            "S-1 01-paper-old: 3 ledger lines and 1 folder files not in HEAD"
        ], out


def closed_s1_repo(root: Path) -> Path:
    """S-1 (01-software-a) added and closed with D-1 (lines 1 to 3)."""
    repo: Path = new_repo(root)
    lrun(repo, "add", "stage", "software-a", "--open")
    lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
    lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
    return repo


def test_doctor_imported_open_stage_reopened() -> None:  # blind15 F1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = closed_s1_repo(Path(d))
        for i, title in ((1, "02-paper-x"), (2, "03-experiment-y")):  # open
            lrun(repo, "add", "stage", title, "--imported", "--source", f"a:{i}")
        lrun(repo, "add", "task", "loose", "--note", "n")  # T-1: two open, none
        (repo / "pm/stages/02-paper-x").mkdir(parents=True)
        for k in (2, 3):  # close S-2, reopen it, close it again
            lrun(repo, "add", "decision", f"ok{k}", "--owner", "user", "--link",
                 "S-2", "--stage", "S-2")
            assert lrun(repo, "stage-close", "S-2", "--sign-off", f"D-{k}")[0] == 0
            if k == 2:
                lrun(repo, "reopen", "S-2", "--note", "again")
        rec: str = (repo / "pm/stages/02-paper-x/LEDGER.md").read_text()
        assert "- T-1 task open (lead) loose [no stage]" in rec, rec  # in span 0
        out: str = doctor(repo)[1]
        # made while S-2 and S-3 were open: both, S-3 (opened last) first
        assert group(out, CHECKS.G_NOSTAGE) == ["T-1 (S-3, S-2) loose"], out
        assert group(out, CHECKS.G_LATE) == [], out


def test_doctor_import_line_is_no_close() -> None:  # exp6-r4 Lead's call 1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for i, title in ((1, "01-paper-old"), (2, "02-software-old")):
            lrun(repo, "add", "stage", title, "--imported", "--source", f"o:{i}",
                 "--status", "done")
        lrun(repo, "add", "task", "t1", "--note", "n")
        lrun(repo, "add", "debt", "d1")
        out: str = doctor(repo)[1]
        assert (
            group(out, CHECKS.G_LATE) == []
            and group(out, CHECKS.G_NOSTAGE) == []
        ), out
        lrun(repo, "add", "stage", "paper-new", "--open")  # S-3, a real open and close
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-3")
        lrun(repo, "stage-close", "S-3", "--sign-off", "D-1")
        lrun(repo, "add", "stage", "04-paper-x", "--imported", "--source", "o:3",
             "--status", "done")  # an import line ends no gap either
        lrun(repo, "add", "debt", "d2")  # DB-2: late after S-3
        out = doctor(repo)[1]
        assert group(out, CHECKS.G_LATE) == ["DB-2 (after S-3) d2"], out


def test_doctor_and_pre_check_name_one_stage() -> None:  # crit8-r14 B1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = closed_s1_repo(Path(d))  # lines 1 to 3
        lrun(repo, "add", "stage", "02-paper-x", "--imported", "--source", "a:1")
        lrun(repo, "add", "stage", "03-experiment-y", "--imported", "--source",
             "a:2")  # S-3: imported open before S-2's reopen, never closed
        (repo / "pm/stages/02-paper-x").mkdir(parents=True)
        lrun(repo, "add", "decision", "ok2", "--owner", "user", "--link", "S-2",
             "--stage", "S-2")
        lrun(repo, "stage-close", "S-2", "--sign-off", "D-2")
        lrun(repo, "reopen", "S-2", "--note", "again")
        lrun(repo, "add", "decision", "ok3", "--owner", "user", "--link", "S-2")
        hint: str = "D-3 (S-2, S-3) ok3"  # both open: S-2 (reopened) opened last
        assert group(doctor(repo)[1], CHECKS.G_NOSTAGE) == [hint]
        assert group(doctor(repo, "--stage", "S-2")[1], CHECKS.G_NOSTAGE) == [hint]
        assert group(doctor(repo, "--stage", "S-3")[1], CHECKS.G_NOSTAGE) == [hint]
        code, out = lrun(repo, "stage-close", "S-2", "--sign-off", "D-3")
        assert code == 0 and f"  {hint}\n" in out, out  # the pre-check: the same


def test_doctor_hint_one_open_stage() -> None:  # exp6-r7: the 0.2.3 form
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")
        with (repo / CONST.LEDGER_REL).open("a") as fh:  # stage-less, S-1 alone open
            fh.write(ev_line("T-1", "inside"))
        assert group(doctor(repo)[1], CHECKS.G_NOSTAGE) == ["T-1 (S-1) inside"]


def test_doctor_stage_late_pass_sees_all_stages() -> None:  # blind16 F1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-a", "--open")
        lrun(repo, "add", "stage", "software-b", "--open")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1",
             "--stage", "S-1")
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")  # S-2 still open
        with (repo / CONST.LEDGER_REL).open("a") as fh:  # stage-less, after S-1 closed
            fh.write(ev_line("DB-1", "while S-2", typ="debt"))
        out: str = doctor(repo)[1]
        assert group(out, CHECKS.G_NOSTAGE) == ["DB-1 (S-2) while S-2"], out
        assert group(out, CHECKS.G_LATE) == [], out
        out = doctor(repo, "--stage", "S-1")[1]  # was "DB-1 (after S-1)"
        assert (
            group(out, CHECKS.G_LATE) == []
            and group(out, CHECKS.G_NOSTAGE) == []
        ), out
        out = doctor(repo, "--stage", "S-2")[1]
        assert group(out, CHECKS.G_NOSTAGE) == ["DB-1 (S-2) while S-2"], out


def test_doctor_imported_open_stage_closed_here() -> None:  # crit8-r13 m1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = closed_s1_repo(Path(d))
        lrun(repo, "add", "stage", "02-paper-x", "--imported", "--source", "a:1")
        lrun(repo, "add", "decision", "ok2", "--owner", "user", "--link", "S-2")
        assert lrun(repo, "stage-close", "S-2", "--sign-off", "D-2")[0] == 0
        lrun(repo, "add", "debt", "late")  # DB-1, right after S-2 closed
        out: str = doctor(repo)[1]
        assert group(out, CHECKS.G_LATE) == ["DB-1 (after S-2) late"], out


def test_record_of_reopened_stage() -> None:  # brief 025 fixes 1, 2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = reopened_repo(Path(d))  # closed at 5, DB-1 at 6, reopened at 7
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")  # line 9
        lines: list[str] = (repo / "pm/stages/01-paper-x/LEDGER.md").read_text(
        ).splitlines()
        assert lines[1] == "<!-- rk:stage-record S-1 close 9 -->", lines
        day: str = jl(repo)[6]["ts"][:10]
        i: int = lines.index("## Reopened (1)")
        assert lines[i + 1] == (
            f"- line 7, {day}, lead, after the close at line 5: closed too early"
        ), lines
        ts: list[str] = [ev["ts"] for ev in jl(repo)]  # times per span (blind13 F2)
        assert lines[i - 2] == (
            f"Window: ledger lines 1 to 5 ({ts[0]} to {ts[4]}), "
            f"7 to 9 ({ts[6]} to {ts[8]})."
        ), lines
        # fix 2: DB-1, written while S-1 was closed, is not claimed by the record
        assert not [x for x in lines if "DB-1" in x], lines
        assert "## Entries touched in the window, not of the stage (0)" in lines


def test_record_of_reopened_stage_imported_closed() -> None:  # blind13 F1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "01-software-old", "--imported", "--status",
             "done", "--source", "old.md:1")
        (repo / "pm/stages/01-software-old").mkdir(parents=True)
        assert lrun(repo, "reopen", "S-1", "--note", "resume old")[0] == 0
        lrun(repo, "add", "decision", "sign-off", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        rec: Path = repo / "pm/stages/01-software-old/LEDGER.md"
        text: str = rec.read_text()
        lines: list[str] = text.splitlines()
        assert lines[1] == "<!-- rk:stage-record S-1 close 4 -->", lines
        i: int = lines.index("## Reopened (1)")
        assert lines[i + 1].startswith("- line 2, ") and lines[i + 1].endswith(
            "after the import at line 1 (done): resume old"  # blind14 F3
        ), lines
        assert lines[i - 2].startswith("Window: ledger lines 1 to 1 ("), lines
        code, out = lrun(repo, "stage-close", "S-1")  # current: plain refusal
        assert code == 1 and "S-1 is done, not open" in out, out
        assert rec.read_text() == text


def test_several_open_stages_of_one_kind() -> None:  # R1 (D-152)
    """add --open, stage-open, reopen and stage-rename no longer refuse a stage
    of a kind that has an open stage."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1
        code, out = lrun(repo, "add", "stage", "paper-y", "--open")  # S-2
        assert code == 0 and out.startswith("logged S-2: 02-paper-y\n"), out
        assert lrun(repo, "add", "stage", "paper-z")[0] == 0  # S-3 planned
        assert lrun(repo, "stage-open", "S-3")[0] == 0  # 03-paper-z
        code, out = lrun(repo, "stage-rename", "S-3", "paper-w")
        assert code == 0, out
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        code, out = lrun(repo, "reopen", "S-1", "--note", "x")
        assert code == 0 and out == "reopened S-1: x\n", out
        st: dict[str, Entry] = STORE.load(repo)
        assert [st[i].status for i in ("S-1", "S-2", "S-3")] == ["open"] * 3
        assert INPUTS.default_stage(st, "task", False) == ""  # several open: none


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
        assert MODEL._max_nn(STORE.load(repo)) == 7  # imported NN titles count (Q2)
        out = lrun(repo, "add", "stage", "experiment-z", "--open")[1]
        assert out.startswith("logged S-4: 08-experiment-z\n"), out
        lrun(repo, "add", "task", "o", "--imported", "--source", "a:2",
             "--legacy-id", "09")  # T-1: code 09 names an entry: skipped (Q12)
        out = lrun(repo, "add", "stage", "thesis-w", "--open")[1]
        assert out.startswith("logged S-5: 10-thesis-w\n"), out
        assert not (repo / "pm/stages/09-thesis-w").exists()
        lrun(repo, "add", "stage", "99-paper-old", "--imported", "--source", "a:3")
        assert MODEL._max_nn(STORE.load(repo)) == 99
        out = lrun(repo, "add", "stage", "reverse-v", "--open")[1]
        assert out.startswith("logged S-7: 100-reverse-v\n"), out


def test_add_stage_open_refuses_nn_title() -> None:  # W1 T1, Q1
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        before: dict[str, bytes | None] = snapshot(root)
        for argv in (
            ("stage", "03-paper-x", "--open"),
            ("stage", "paper", "--open"),
            ("task", "x", "--note", "n", "--open"),
            ("task", "x", "--note", "n", "--follows", "S-1"),  # a stage only
        ):
            code, out = lrun(repo, "add", *argv)
            assert code == 1 and out.startswith("error: "), (argv, out)
        code, out = lrun(repo, "add", "stage", "03-paper-x", "--open")
        assert CONST.PLAN_FORM in out, out
        assert snapshot(root) == before


def test_open_title_follows() -> None:  # W1 T1, Q3, Q12
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")  # S-1 01-paper-x
        st: dict[str, Any] = STORE.load(repo)
        assert core_stage.open_title(st, "paper-y", "S-1") == "01b-paper-y"
        assert core_stage.open_title(st, "paper-y", None) == "02-paper-y"
        lrun(repo, "add", "stage", "software-q", "--open", "--follows", "S-1")  # S-2
        st = STORE.load(repo)
        assert st["S-2"].title == "01b-software-q", st["S-2"]
        assert core_stage.open_title(st, "paper-y", "S-1") == "01c-paper-y"
        assert core_stage.open_title(st, "paper-y", "S-2") == "01c-paper-y"
        lrun(repo, "add", "stage", "old", "--imported", "--source", "a:1")  # S-3
        try:
            core_stage.open_title(STORE.load(repo), "paper-y", "S-3")
            raise AssertionError("no NN title: refused")
        except MODEL.LedgerError as err:
            assert "S-3" in str(err), err
        code, out = lrun(repo, "add", "stage", "thesis-z", "--open", "--follows", "S-1")
        assert code == 0 and out.startswith("logged S-4: 01c-thesis-z\n"), out
        assert (repo / "pm/stages/01c-thesis-z/notes").is_dir()


# T3, D-29/D-33: receipt, P- folder, queue; red: STAGE_RE refuses `paper-scan`
def test_add_stage_plans() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "a.md").write_text("a")
        dirs: str = " ".join(f"{s}/" for s in ADD.STAGE_DIRS)
        assert CONST.STATUSES[-1] == "shelved" and "planned" in CONST.STATUSES
        assert STATUS.queue_end(STORE.load(repo)) == "1"  # no stage yet
        code, out = lrun(repo, "add", "stage", "paper-scan")
        assert code == 0 and out == (
            "logged S-1: paper-scan (planned)\n"
            f"folder pm/stages/P-1-paper-scan/ ({dirs})\n"
        ), out
        folder: Path = repo / "pm/stages/P-1-paper-scan"
        assert sorted(p.name for p in folder.iterdir()) == sorted(ADD.STAGE_DIRS)
        st: Any = STORE.load(repo)
        assert st["S-1"].status == "planned" and st["S-1"].title == "paper-scan"
        assert st["S-1"].refs == ["pm/stages/P-1-paper-scan/"], st["S-1"].refs
        assert st["S-1"].extra["queue"] == "1", st["S-1"].extra
        assert not (repo / "pm/stages/paper-scan").exists()
        code, out = lrun(repo, "add", "stage", "software-y", "--ref", "a.md")
        assert code == 0 and out.splitlines()[0] == "logged S-2: software-y (planned)"
        assert out.splitlines()[1].startswith("folder pm/stages/P-2-software-y/ ("), out
        st = STORE.load(repo)
        assert st["S-2"].extra["queue"] == "2", st["S-2"].extra
        assert st["S-2"].refs == ["pm/stages/P-2-software-y/", "a.md"], st["S-2"].refs
        assert (repo / "pm/stages/P-2-software-y/notes").is_dir()
        assert STATUS.queue_end(st) == "3"
        assert MODEL.stage_dir(st["S-1"]) == "pm/stages/P-1-paper-scan/"
        code, out = lrun(repo, "add", "stage", "old", "--imported", "--source", "a:1")
        assert code == 0 and out == "logged S-3: old\n", out  # imported: as it was
        assert MODEL.stage_dir(STORE.load(repo)["S-3"]) == "pm/stages/old/"
        assert not (repo / "pm/stages/old").exists()
        code, out = lrun(repo, "add", "stage", "paper-scan")  # a title names one
        assert code == 1 and "already names S-1" in out, out


# T3, D-32/D-34: planned is no open stage; entries may join it; red: add refused
def test_planned_not_open() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        assert lrun(repo, "add", "stage", "paper-y")[0] == 0  # S-1, planned
        out: str = lrun(repo, "list")[1]
        assert out.splitlines()[0] == "open 0 (running 0)", out
        assert "S-1" not in out, out
        assert INPUTS.default_stage(STORE.load(repo), "task", False) == ""
        code, out = lrun(
            repo, "add", "debt", "later", "--owner", "lead", "--stage", "S-1"
        )
        assert code == 0 and "DB-1" in out, out
        code, out = lrun(repo, "add", "task", "t", "--note", "n", "--stage", "S-1")
        assert code == 0 and "T-1" in out, out
        assert lrun(repo, "add", "debt", "loose", "--owner", "lead")[0] == 0  # DB-2
        st: Any = STORE.load(repo)
        stages_of: list[str] = [st[i].stage for i in ("DB-1", "T-1", "DB-2")]
        assert stages_of == ["S-1", "S-1", ""], stages_of
        before: dict[str, bytes | None] = snapshot(root)
        code, out = lrun(repo, "stage-close", "S-1")
        assert code == 1 and "S-1 is planned, not open" in out, out
        assert snapshot(root) == before
        code, out = lrun(repo, "add", "stage", "paper-x", "--open")  # beside a plan
        assert code == 0 and out.startswith("logged S-2: 01-paper-x\n"), out
        assert INPUTS.default_stage(  # not S-1
            STORE.load(repo), "task", False
        ) == "S-2"
        rows: list[str] = lrun(repo, "list")[1].splitlines()[1:]
        ids: list[str] = [ln.split()[0] for ln in rows]
        assert "S-2" in ids and "S-1" not in ids, ids
        assert STORE.load(repo)["S-1"].status == "planned"


# T3, D-29/Q1: an NN title is refused with the hint; red: today it opens the stage
def test_add_stage_refuses_nn_title() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        before: dict[str, bytes | None] = snapshot(root)
        for title in ("03-paper-x", "03b-paper-x"):
            code, out = lrun(repo, "add", "stage", title)
            assert code == 1 and out == (
                f"error: stage title '{title}' has an NN: use <kind>-<topic>; "
                "the NN comes at stage-open; to open it now: rk add stage "
                "<kind>-<topic> --open --desc T\n"
            ), out
            assert snapshot(root) == before, title  # nothing written, no folder
        assert not (repo / "pm/stages").exists()
        code, out = lrun(
            repo, "add", "stage", "03-paper-x", "--imported", "--source", "a:1"
        )  # imported: as it was
        assert code == 0 and out == "logged S-1: 03-paper-x\n", out
        assert not (repo / "pm/stages").exists()


# T3, D-28/D-34: planned only by add stage; red: argparse choices lack `planned`
def test_planned_status_only_by_add_stage() -> None:
    msg: str = (
        "--status planned: a stage is planned by add stage <kind>-<topic> "
        "without --status; no other add and no import row sets it"
    )
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        before: dict[str, bytes | None] = snapshot(root)
        for argv in (
            ("task", "t", "--note", "n", "--status", "planned"),
            ("debt", "d", "--status", "planned"),
            ("stage", "paper-q", "--status", "planned"),
            ("task", "t", "--imported", "--source", "a:1", "--status", "planned"),
        ):
            code, out = lrun(repo, "add", *argv)
            assert code == 1 and out == f"error: {msg}\n", (argv, out)
            assert snapshot(root) == before, argv
        for row in (
            {"type": "task", "title": "x", "source": "P:1", "status": "planned"},
            {"type": "stage", "title": "paper-q", "source": "P:2", "status": "planned"},
        ):
            rows: Path = write_rows(root, [row])
            before = snapshot(root)
            code, out = lrun(repo, "import", str(rows))
            assert code == 1 and f"{rows}:1: {msg}" in out, (row, out)
            assert snapshot(root) == before, row
        assert jl(repo) == []


# T3, D-29: a planned title has no stage code; red: code `paper` would clash
def test_planned_title_has_no_code() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for title in ("paper-scan", "paper-draft"):  # same first word: no clash
            code, out = lrun(repo, "add", "stage", title)
            assert code == 0, (title, out)
        assert lrun(repo, "show", "paper-scan")[1].startswith("id: S-1\n")
        assert lrun(repo, "show", "paper-draft")[1].startswith("id: S-2\n")
        n: int = len(jl(repo))
        code, out = lrun(repo, "show", "paper")
        assert code == 1 and "no such entry paper" in out, out
        assert len(jl(repo)) == n


# T3, D-33: doctor knows the P- folder; red: a stage cannot be planned yet
def test_doctor_planned_stage_folder() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-scan")[0] == 0
        code, out = doctor(repo)
        assert code == 0 and "HARD" not in out, out
        shutil.rmtree(repo / "pm/stages/P-1-paper-scan")
        code, out = doctor(repo)
        assert code == 1, out
        assert group(out, "missing stage folder") == [
            "S-1 pm/stages/P-1-paper-scan/"
        ], out
        assert group(out, "missing ref") == [], out  # its own folder ref: once


def sign_off_close(repo: Path, sid: str) -> None:
    """Log a user decision linked to `sid`, then stage-close `sid` on it."""
    code, out = lrun(
        repo, "add", "decision", f"ok {sid}", "--owner", "user", "--link", sid
    )
    assert code == 0, out
    did: str = out.split()[1].rstrip(":")  # "logged D-1: ok S-1 (stage S-1)"
    code, out = lrun(repo, "stage-close", sid, "--sign-off", did)
    assert code == 0 and f"closed {sid}: sign-off {did}\n" in out, out


# T4, D-29/D-33: receipt, status, rename, ref rewrite, rules; red: stage-open unknown
def test_stage_open_basic() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        agents: Path = repo / "AGENTS.md"
        agents.write_text("<!-- research-kit: 2026-01-01a -->\n# x\n")
        assert lrun(repo, "add", "stage", "paper-scan")[0] == 0  # S-1, P-1-paper-scan
        old: str = "pm/stages/P-1-paper-scan"
        new: str = "pm/stages/01-paper-scan"
        (repo / old / "notes/a.md").write_text("a")
        near: Path = repo / "pm/stages/P-1-paper-scan2"  # same prefix, not the folder
        near.mkdir()
        (near / "x.md").write_text("x")
        (repo / "keep.md").write_text("k")
        debts: tuple[tuple[str, ...], ...] = (
            ("--stage", "S-1", "--ref", f"{old}/notes/a.md", "--ref", "keep.md"),
            ("--ref", "pm/stages/P-1-paper-scan2/x.md"),  # DB-2: not under the folder
            ("--ref", "keep.md"),  # DB-3: no ref under the folder
        )
        for i, argv in enumerate(debts, 1):  # DB-1, DB-2, DB-3
            code, out = lrun(repo, "add", "debt", f"d{i}", "--owner", "lead", *argv)
            assert code == 0, out
        n: int = len(jl(repo))
        agents.write_text("<!-- research-kit: 2026-01-05c -->\n# x\n")
        code, out = lrun(repo, "stage-open", "S-1")
        assert code == 0 and out == (
            "opened S-1: 01-paper-scan\n"
            f"folder {old}/ -> {new}/\n"
            "refs: 2 rewritten\n"  # the stage's own ref and DB-1's
        ), out
        st: Any = STORE.load(repo)
        assert st["S-1"].status == "open" and st["S-1"].title == "01-paper-scan"
        assert st["S-1"].refs == [f"{new}/"], st["S-1"].refs
        assert st["DB-1"].refs == [f"{new}/notes/a.md", "keep.md"], st["DB-1"].refs
        assert st["DB-2"].refs == ["pm/stages/P-1-paper-scan2/x.md"], st["DB-2"].refs
        assert st["DB-3"].refs == ["keep.md"] and st["DB-1"].stage == "S-1"
        assert not (repo / old).exists(), "P folder must be gone"
        assert (repo / new / "notes/a.md").read_text() == "a"
        assert sorted(p.name for p in (repo / new).iterdir()) == sorted(
            ADD.STAGE_DIRS
        )
        evs: list[dict[str, Any]] = jl(repo)[n:]  # one set on the stage, one per ref
        by_id: dict[str, dict[str, Any]] = {e["id"]: e for e in evs}
        assert sorted(by_id) == ["DB-1", "S-1"] and len(evs) == 2, evs
        assert by_id["S-1"]["ev"] == "set", evs
        assert set(by_id["S-1"]["f"]) == {"status", "title", "refs"}, evs
        assert by_id["S-1"]["rules"] == {"AGENTS.md": "2026-01-05c"}, evs  # at open
        assert by_id["DB-1"]["ev"] == "set" and list(by_id["DB-1"]["f"]) == ["refs"]
        assert "rules" not in by_id["DB-1"], evs
        commit_all(repo)
        code, out = doctor(repo)
        assert code == 0 and "HARD" not in out, out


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
        (stages / "P-2-paper-b").rename(root / "moved")  # the P folder is missing
        refuse(
            ["stage-open", "S-2"],
            "error: cannot stage-open S-2: no folder pm/stages/P-2-paper-b/; "
            "restore it first\n",
        )
        (root / "moved").rename(stages / "P-2-paper-b")
        code, out = lrun(repo, "stage-open", "S-2")  # the refusals were all of it
        assert code == 0 and out.startswith("opened S-2: 02-paper-b\n"), out


# T4, D-26/D-31: the next free NN at open, not at plan; red: stage-open unknown
def test_stage_open_takes_next_nn() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for title in ("paper-a", "software-b"):  # S-1, S-2: planned in this order
            assert lrun(repo, "add", "stage", title)[0] == 0
        code, out = lrun(repo, "stage-open", "S-2")
        assert code == 0 and out.splitlines()[:2] == [
            "opened S-2: 01-software-b",
            "folder pm/stages/P-2-software-b/ -> pm/stages/01-software-b/",
        ], out
        code, out = lrun(repo, "stage-open", "S-1")
        assert code == 0 and out.splitlines()[:2] == [
            "opened S-1: 02-paper-a",
            "folder pm/stages/P-1-paper-a/ -> pm/stages/02-paper-a/",
        ], out
        st: Any = STORE.load(repo)
        assert (st["S-1"].title, st["S-1"].status) == ("02-paper-a", "open")
        assert (st["S-2"].title, st["S-2"].status) == ("01-software-b", "open")
        assert sorted(p.name for p in (repo / "pm/stages").iterdir()) == [
            "01-software-b", "02-paper-a"
        ]


# T4, D-31 (+ lead's answers Q3): letter b first, c next, no number used; red: same
def test_stage_open_follows() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1 01-paper-x
        sign_off_close(repo, "S-1")
        for title in ("paper-y", "paper-z", "software-w", "experiment-v"):
            assert lrun(repo, "add", "stage", title)[0] == 0  # S-2 .. S-5, planned
        n: int = len(jl(repo))
        code, out = lrun(repo, "stage-open", "S-4", "--follows", "S-3")  # S-3 planned
        assert code == 1 and out == (
            "error: --follows S-3: S-3 (paper-z) is planned and has no NN yet; "
            "follow an opened stage\n"
        ), out
        assert len(jl(repo)) == n
        assert sorted(p.name for p in (repo / "pm/stages").iterdir()) == [
            "01-paper-x", "P-2-paper-y", "P-3-paper-z", "P-4-software-w",
            "P-5-experiment-v",
        ]  # nothing renamed or made by the refusal
        code, out = lrun(repo, "stage-open", "S-2", "--follows", "S-1")
        assert code == 0 and out.splitlines()[:2] == [
            "opened S-2: 01b-paper-y",
            "folder pm/stages/P-2-paper-y/ -> pm/stages/01b-paper-y/",
        ], out
        code, out = lrun(repo, "stage-open", "S-4", "--follows", "S-1")
        assert code == 0 and out.splitlines()[0] == "opened S-4: 01c-software-w", out
        code, out = lrun(repo, "stage-open", "S-5")  # a letter uses up no number
        assert code == 0 and out.splitlines()[0] == "opened S-5: 02-experiment-v", out
        st: Any = STORE.load(repo)
        assert [st[f"S-{i}"].title for i in (1, 2, 3, 4, 5)] == [
            "01-paper-x", "01b-paper-y", "paper-z", "01c-software-w",
            "02-experiment-v",
        ]
        assert st["S-3"].status == "planned"
        assert sorted(p.name for p in (repo / "pm/stages").iterdir()) == [
            "01-paper-x", "01b-paper-y", "01c-software-w", "02-experiment-v",
            "P-3-paper-z",
        ]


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
        real: Any = MODEL.fold

        def fold_fails_after_rename(
            events: list[dict[str, object]]
        ) -> dict[str, Entry]:
            """append folds the new lines before it writes them; at that point the
            folder has been renamed: a failure after the rename, before the write."""
            if not pdir.exists():
                raise OSError(28, "injected: no space left on device")
            return real(events)

        MODEL.fold = fold_fails_after_rename
        try:
            code, out = lrun(repo, "stage-open", "S-1")
        finally:
            MODEL.fold = real
        assert code == 1 and "no space left on device: nothing was written" in out, out
        assert snapshot(Path(d)) == before  # P folder and file back, ledger as was
        assert (pdir / "notes/a.md").read_text() == "a"
        assert not (repo / "pm/stages/01-paper-scan").exists()
        st: Any = STORE.load(repo)
        assert st["S-1"].status == "planned" and st["S-1"].title == "paper-scan"
        code, out = lrun(repo, "stage-open", "S-1")  # a retry works
        assert code == 0 and out.startswith("opened S-1: 01-paper-scan\n"), out


# T4, spec Folder (doctor flags a ref into a gone P- folder); no new code, pins it
def test_doctor_ref_into_gone_p_folder() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for title in ("paper-x", "software-y"):  # S-1 stays planned, S-2 opens
            assert lrun(repo, "add", "stage", title)[0] == 0
        assert lrun(repo, "stage-open", "S-2")[0] == 0  # pm/stages/01-software-y/
        ghost: Path = repo / "pm/stages/P-9-x"  # a P folder no stage owns
        ghost.mkdir(parents=True)
        (ghost / "a.md").write_text("a")
        code, out = lrun(repo, "add", "debt", "d", "--ref", "pm/stages/P-9-x/a.md")
        assert code == 0, out  # DB-1
        assert doctor(repo)[0] == 0  # the ref holds; P-1-paper-x of S-1 is there
        shutil.rmtree(ghost)
        code, out = doctor(repo)
        assert code == 1, out
        assert group(out, "missing ref") == ["DB-1 pm/stages/P-9-x/a.md"], out
        assert group(out, "missing stage folder") == [], out
        # the real case: a ref left on the P path after stage-open renamed it
        stale: Path = repo / "pm/stages/P-2-software-y/notes"
        stale.mkdir(parents=True)
        (stale / "b.md").write_text("b")
        code, out = lrun(
            repo, "add", "debt", "late", "--ref", "pm/stages/P-2-software-y/notes/b.md"
        )
        assert code == 0, out  # DB-2
        shutil.rmtree(repo / "pm/stages/P-2-software-y")
        code, out = doctor(repo)
        assert code == 1, out
        assert sorted(group(out, "missing ref")) == [
            "DB-1 pm/stages/P-9-x/a.md",
            "DB-2 pm/stages/P-2-software-y/notes/b.md",
        ], out
        assert group(out, "missing stage folder") == [], out  # S-2 is at 01-


# T5, D-33 (a planned add is no reopen); red: record has `Reopened (1)`, add-line window
def test_record_of_planned_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        agents: Path = repo / "AGENTS.md"
        agents.write_text("<!-- research-kit: 2026-01-01a -->\n")
        assert lrun(repo, "add", "stage", "paper-x")[0] == 0  # line 1, planned
        lrun(repo, "add", "debt", "while planned", "--owner", "lead", "--stage", "S-1")
        lrun(repo, "add", "debt", "unrelated", "--owner", "lead")  # DB-2: no stage
        lrun(repo, "add", "task", "unrelated too", "--note", "n")  # T-1: no stage
        agents.write_text("<!-- research-kit: 2026-01-05c -->\n")
        code, out = lrun(repo, "stage-open", "S-1")
        assert code == 0 and out.startswith("opened S-1: 01-paper-x\n"), out
        assert lrun(repo, "add", "task", "t", "--note", "n")[0] == 0  # T-2, in S-1
        assert lrun(repo, "close", "T-2", "--note", "ok")[0] == 0
        agents.write_text("<!-- research-kit: 2026-01-09d -->\n")
        sign_off_close(repo, "S-1")  # D-1, closes
        rec: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
        text: str = rec.read_text()
        events: list[tuple[int, dict[str, object]]] = STORE.read_events(repo)
        assert text == RECORD.render_stage_record(events, "S-1"), text
        opened: list[tuple[int, dict[str, object]]] = []  # the stage-open event
        for n, ev in events:
            f: Any = ev.get("f")
            if (
                ev.get("id") == "S-1" and ev.get("ev") == "set"
                and isinstance(f, dict) and "title" in f
            ):
                opened.append((n, ev))
        assert len(opened) == 1 and opened[0][0] > 1, opened  # not the add line
        open_n, open_ev = opened[0]
        end, close_ev = events[-1]
        assert text.startswith("# Ledger of stage S-1 01-paper-x (generated)\n"), text
        assert "Reopened" not in text and "rk:stage-record" not in text, text
        assert RECORD.RECORD_MARK_RE.search(text) is None, text
        assert text.count("Window: ledger lines") == 1, text  # one span, 0.2.3 form
        assert (
            f"Window: ledger lines {open_n} to {end}, "
            f"{open_ev['ts']} to {close_ev['ts']}.\n"
        ) in text, text  # starts at the open line and its time, not the add line
        assert "rules at open: AGENTS.md 2026-01-05c\n" in text, text
        assert text.endswith("rules at close: AGENTS.md 2026-01-09d\n"), text
        assert (
            "## Entries of the stage (3)\n"
            "- DB-1 debt open (lead) while planned\n"
            "- T-2 task done (lead) t\n"
            "- D-1 decision done (user) ok S-1\n"
        ) in text, text
        assert (
            "## Entries touched in the window, not of the stage (0)\nnone\n" in text
        ), text
        assert "DB-2" not in text and "T-1" not in text, text
        first: bytes = rec.read_bytes()
        code, out = lrun(repo, "stage-close", "S-1")  # the record is current: refusal
        assert code == 1 and "S-1 is done, not open" in out, out
        assert rec.read_bytes() == first


# T5, D-33: planned -> open is no reopen; red: _reopen_line counts it, close refused
def test_signoff_while_planned_accepted_at_close() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x")[0] == 0  # S-1, planned
        code, out = lrun(
            repo, "add", "decision", "ok S-1", "--owner", "user",
            "--link", "S-1", "--stage", "S-1",
        )  # fmt: skip
        assert code == 0 and "D-1" in out, out  # logged while the stage is planned
        assert lrun(repo, "stage-open", "S-1")[0] == 0
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and "closed S-1: sign-off D-1\n" in out, out
        assert "reopened" not in out, out
        # a real reopen still needs a new sign-off (the 0.2.3 rule, unchanged)
        assert lrun(repo, "reopen", "S-1", "--note", "closed too early")[0] == 0
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "D-1 was logged before S-1 was reopened" in out, out


def plan_stages(repo: Path, *titles: str) -> None:
    """Plan each `<kind>-<topic>` (T3 form); each add must succeed."""
    for t in titles:
        code, out = lrun(repo, "add", "stage", t)
        assert code == 0, (t, out)


def queue_ids(repo: Path) -> list[str]:
    return [e.id for e in STATUS.plan_queue(STORE.load(repo))]


def queue_values(repo: Path) -> dict[str, str]:
    return {e.id: e.extra["queue"] for e in STATUS.plan_queue(STORE.load(repo))}


def forecast_of(repo: Path) -> dict[str, str]:
    return STATUS.plan_forecast(STORE.load(repo))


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
    before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
    code, out = lrun(repo, *argv)
    assert code == 1 and out.startswith("error: "), (argv, code, out)
    assert (repo / CONST.LEDGER_REL).read_bytes() == before, argv
    return out


def plan_row(eid: str, title: str, queue: str, status: str = "planned") -> str:
    """A hand-written stage add line carrying a queue value (no CLI needed)."""
    f: dict[str, object] = {
        "type": "stage", "title": title, "status": status, "owner": "lead",
        "stage": "", "note": "", "links": [], "refs": [], "queue": queue,
    }
    return json.dumps(MODEL.make_event("lead", "add", eid, f)) + "\n"


# T6 / D-27, plan 3.1; red: --before/--after, `queue`, plan_queue, queue_slot missing
def test_queue_append_and_moves() -> None:
    target: str = "; the target must be a planned stage\n"
    mover: str = ": --before/--after move a planned stage\n"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a", "paper-b", "paper-c")  # S-1 S-2 S-3
        st: dict[str, Any] = STORE.load(repo)
        assert [st[s].extra["queue"] for s in ("S-1", "S-2", "S-3")] == [
            "1", "2", "3",
        ]
        assert STATUS.queue_slot(st, "S-2", None) == "3/2"  # midpoint of 1 and 2
        assert STATUS.queue_slot(st, None, "S-1") == "3/2"
        assert STATUS.queue_slot(st, None, "S-2") == "5/2"
        assert STATUS.queue_slot(st, None, None) == "4"  # no place given: the end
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
        assert STORE.load(repo)["S-10"].extra["queue"] == "10"
        assert queue_ids(repo) == [f"S-{i}" for i in range(1, 11)]
    # plan_queue: planned only, by Fraction(queue) then id; a shelved stage keeps a
    # stale value that is ignored
    with tempfile.TemporaryDirectory() as d:
        repo = new_repo(Path(d))
        (repo / CONST.LEDGER_REL).write_text(
            plan_row("S-1", "paper-a", "1")
            + plan_row("S-2", "paper-b", "1")
            + plan_row("S-3", "paper-c", "1/2")
            + plan_row("S-4", "paper-d", "1/4", "shelved")
        )
        assert queue_ids(repo) == ["S-3", "S-1", "S-2"]


# T6 / D-26, D-31, spec Numbering; red: plan_forecast missing
def test_forecast_shift_and_fix() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # 01
        plan_stages(repo, "software-a", "thesis-b", "experiment-c")  # S-2 S-3 S-4
        assert forecast_of(repo) == {"S-2": "~02", "S-3": "~03", "S-4": "~04"}
        # a stage is inserted and opened: the forecasts shift, nothing is written
        n: int = len(jl(repo))
        code, out = lrun(repo, "add", "stage", "experiment-i", "--open")  # S-5
        assert code == 0, out
        new: list[dict[str, Any]] = jl(repo)[n:]
        assert [(x["ev"], x["id"]) for x in new] == [("add", "S-5")], new
        assert STORE.load(repo)["S-5"].title == "02-experiment-i"
        assert forecast_of(repo) == {"S-2": "~03", "S-3": "~04", "S-4": "~05"}
        # its own open fixes the NN; the others keep theirs
        code, out = lrun(repo, "stage-open", "S-2")
        assert code == 0, out
        assert STORE.load(repo)["S-2"].title == "03-software-a"
        assert forecast_of(repo) == {"S-3": "~04", "S-4": "~05"}
        # imported NN titles count (Q2), shelved or not; same base as stage-open
        lrun(repo, "add", "stage", "07-paper-old", "--imported", "--source",
             "A:1", "--status", "shelved")  # S-6
        assert forecast_of(repo) == {"S-3": "~08", "S-4": "~09"}
        assert lrun(repo, "stage-open", "S-3")[0] == 0
        assert STORE.load(repo)["S-3"].title == "08-thesis-b"  # = its forecast
        # two digits pad, three do not
        lrun(repo, "add", "stage", "98-paper-huge", "--imported", "--source",
             "A:2", "--status", "shelved")  # S-7
        plan_stages(repo, "paper-d")  # S-8
        assert forecast_of(repo) == {"S-4": "~99", "S-8": "~100"}


# T6 / D-31, plan 3.2; red: `--follows` on a planned add unknown (SystemExit 2)
def test_forecast_follows() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # 01, S-1
        for title in ("software-y", "thesis-w"):  # S-2 S-3: follow-ups of S-1
            code, out = lrun(repo, "add", "stage", title, "--follows", "S-1")
            assert code == 0, out
        plan_stages(repo, "software-z")  # S-4, a plain planned stage
        st: dict[str, Any] = STORE.load(repo)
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
        assert STORE.load(repo)["S-3"].title == "01b-thesis-w"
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
        assert STORE.load(repo)["S-2"].extra["follows"] == "S-1"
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
        st: dict[str, Any] = STORE.load(repo)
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
        assert STORE.load(repo)["S-1"].status == "planned"
        assert jl(repo)[-1]["f"]["status"] == "planned", jl(repo)[-1]
        assert jl(repo)[-1]["f"]["queue"] == "4", jl(repo)[-1]  # floor(max) + 1
        assert STORE.load(repo)["S-1"].extra["reason"] == ""  # the shelve's is cleared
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
        st = STORE.load(repo)
        assert st["S-2"].status == "dropped" and st["S-2"].extra["reason"] == "no"
        assert queue_ids(repo) == ["S-3", "S-1"]
        assert forecast_of(repo) == {"S-3": "~06", "S-1": "~07"}
        assert (repo / "pm/stages/P-2-paper-b").is_dir()
        # shelved -> dropped: the new reason replaces the old
        code, out = lrun(repo, "set", "S-3", "--status", "shelved", "--note", "later")
        assert code == 0, out
        code, out = lrun(repo, "set", "S-3", "--status", "dropped", "--note", "never")
        assert code == 0, out
        assert STORE.load(repo)["S-3"].extra["reason"] == "never"
        code, out = lrun(repo, "set", "S-5", "--status", "dropped", "--note", "old")
        assert code == 0, out  # an imported shelved stage may be dropped
        assert STORE.load(repo)["S-5"].status == "dropped"
        # a dropped stage does not come back
        for status in ("planned", "shelved"):
            out = refused(repo, "set", "S-2", "--status", status, "--note", "x")
            assert out == f"error: cannot set S-2 from dropped to {status}{table}"
        # `nothing to set` names the new flags
        out = refused(repo, "set", "S-1")
        assert out == (
            "error: nothing to set (give --title, --owner, --label, --stage, "
            "--status, --note, --note-replace, --desc, --link, --commit, "
            "--commit-drop, --ref, "
            "--ref-drop, --before, --after, --pin, --no-pin, --milestone, --type; "
            "on a decision --then, --then-task, --because or --rejected; on a task "
            "--fixes or --fixes-drop; on a stage --correction)\n"
            # --desc: DB-89; --commit: T-422; --type: D-641; --correction: T-508
            # --commit-drop: T-555
            # --pin, --no-pin, --milestone: T-222; --then and the rest: D-636
        ), out


# T7 / D-34 (drop refusal lists the open entries); red: `set --status` unknown
def test_drop_planned_stage_with_open_entries() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1
        assert lrun(repo, "add", "task", "run", "--note", "n")[0] == 0  # T-1, S-1
        assert lrun(repo, "start", "T-1")[0] == 0
        plan_stages(repo, "software-p")  # S-2, folder P-2-software-p
        assert lrun(repo, "add", "debt", "flaky", "--stage", "S-2")[0] == 0  # DB-1
        moved: str = refused(repo, "set", "T-1", "--stage", "S-2")  # m4, D-32
        assert moved == (
            "error: S-2 is planned: a running task cannot go into it (work runs "
            "only in an open stage): close or shelve it first, or open the stage: "
            "rk stage-open S-2\n"
        ), moved
        assert STORE.load(repo)["T-1"].status == "running"
        assert lrun(
            repo, "add", "task", "next", "--note", "n", "--stage", "S-2"
        )[0] == 0  # T-2
        busy: str = (
            "error: cannot drop S-2: entries of it are not closed: DB-1, T-2; "
            "close, drop or re-stage each (set ID --stage S-x) first\n"
        )  # in ledger order; R20 (T-82)
        out: str = refused(
            repo, "set", "S-2", "--status", "dropped", "--note", "not needed"
        )
        assert out == busy, out
        assert STORE.load(repo)["S-2"].status == "planned"
        # shelving is allowed with open entries; the drop is still refused
        code, out = lrun(repo, "set", "S-2", "--status", "shelved", "--note", "later")
        assert code == 0, out
        out = refused(repo, "set", "S-2", "--status", "dropped", "--note", "x")
        assert out == busy, out
        # closed or shelved entries do not block
        assert lrun(repo, "close", "DB-1", "--note", "done")[0] == 0
        assert lrun(repo, "close", "T-1", "--note", "done")[0] == 0
        assert lrun(repo, "close", "T-2", "--note", "done")[0] == 0
        assert lrun(repo, "add", "debt", "later", "--stage", "S-2")[0] == 0  # DB-2
        assert lrun(repo, "shelve", "DB-2", "--note", "later")[0] == 0
        folders: dict[str, bytes | None] = snapshot(repo / "pm" / "stages")
        code, out = lrun(repo, "set", "S-2", "--status", "dropped", "--note", "gone")
        assert code == 0, out
        st: dict[str, Any] = STORE.load(repo)
        assert st["S-2"].status == "dropped" and st["S-2"].extra["reason"] == "gone"
        assert snapshot(repo / "pm" / "stages") == folders  # waste step is later
        assert (repo / "pm/stages/P-2-software-p").is_dir()


# T11, D-41/D-42: open stage: folder, refs, receipt; red: stage-rename unknown
def test_stage_rename_open() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # 01-paper-x
        old: str = "pm/stages/01-paper-x"
        new: str = "pm/stages/01-paper-y"
        (repo / old / "notes/a.md").write_text("a")
        (repo / "keep.md").write_text("k")
        code, out = lrun(
            repo, "add", "debt", "d", "--owner", "lead",
            "--ref", f"{old}/notes/a.md", "--ref", "keep.md",
        )  # fmt: skip
        assert code == 0, out  # DB-1, in S-1
        assert STAGES._renamed_title(STORE.load(repo)["S-1"], "paper-y") == "01-paper-y"
        n: int = len(jl(repo))
        code, out = lrun(repo, "stage-rename", "S-1", "paper-y")
        assert code == 0 and out.splitlines() == [
            "renamed S-1: 01-paper-x -> 01-paper-y",
            f"folder {old}/ -> {new}/",
            "refs: 2 rewritten",  # the stage's own ref and the debt's: every ref
        ], out
        st: Any = STORE.load(repo)
        assert st["S-1"].status == "open" and st["S-1"].title == "01-paper-y"
        assert st["S-1"].refs == [f"{new}/"], st["S-1"].refs
        assert st["DB-1"].refs == [f"{new}/notes/a.md", "keep.md"], st["DB-1"].refs
        assert not (repo / old).exists()
        assert (repo / new / "notes/a.md").read_text() == "a"
        assert sorted(p.name for p in (repo / new).iterdir()) == sorted(
            ADD.STAGE_DIRS
        )
        evs: list[dict[str, Any]] = jl(repo)[n:]  # one set on the stage, one per entry
        by_id: dict[str, dict[str, Any]] = {e["id"]: e for e in evs}
        assert sorted(by_id) == ["DB-1", "S-1"] and len(evs) == 2, evs
        assert all(e["ev"] == "set" for e in evs), evs
        assert set(by_id["S-1"]["f"]) == {"title", "refs"}, evs  # no status change
        assert list(by_id["DB-1"]["f"]) == ["refs"], evs
        commit_all(repo)
        code, out = doctor(repo)
        assert code == 0 and "HARD" not in out, out
        sign_off_close(repo, "S-1")  # a letter stays: 01b-paper-w -> 01b-paper-v
        rec: str = (repo / new / "LEDGER.md").read_text()  # renamed before the close
        assert rec.startswith("# Ledger of stage S-1 01-paper-y (generated)\n\n"), rec
        assert "renamed to" not in rec, rec  # D-43: no line
        code, out = lrun(repo, "add", "stage", "paper-w", "--open", "--follows", "S-1")
        assert code == 0 and out.startswith("logged S-2: 01b-paper-w\n"), out
        code, out = lrun(repo, "stage-rename", "S-2", "paper-v")
        assert code == 0 and out.splitlines()[:2] == [
            "renamed S-2: 01b-paper-w -> 01b-paper-v",
            "folder pm/stages/01b-paper-w/ -> pm/stages/01b-paper-v/",
        ], out


# T11, D-41/D-34: planned stage: P-<n> stays, queue and status untouched; red: same
def test_stage_rename_planned() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for title in ("paper-scan", "paper-draft"):  # S-1, S-2: queue "1", "2"
            assert lrun(repo, "add", "stage", title)[0] == 0
        old: str = "pm/stages/P-1-paper-scan"
        new: str = "pm/stages/P-1-paper-survey"
        (repo / old / "notes/a.md").write_text("a")
        code, out = lrun(
            repo, "add", "debt", "d", "--owner", "lead", "--stage", "S-1",
            "--ref", f"{old}/notes/a.md",
        )  # fmt: skip
        assert code == 0, out
        assert STAGES._renamed_title(
            STORE.load(repo)["S-1"], "paper-survey"
        ) == "paper-survey"
        n: int = len(jl(repo))
        code, out = lrun(repo, "stage-rename", "S-1", "paper-survey")
        assert code == 0 and out.splitlines() == [
            "renamed S-1: paper-scan -> paper-survey",
            f"folder {old}/ -> {new}/",
            "refs: 2 rewritten",
        ], out
        st: Any = STORE.load(repo)
        assert st["S-1"].title == "paper-survey" and st["S-1"].status == "planned"
        assert st["S-1"].extra["queue"] == "1" and st["S-2"].extra["queue"] == "2"
        assert st["S-1"].refs == [f"{new}/"], st["S-1"].refs
        assert st["DB-1"].refs == [f"{new}/notes/a.md"], st["DB-1"].refs
        assert not (repo / old).exists()
        assert (repo / new / "notes/a.md").read_text() == "a"
        assert set(jl(repo)[n]["f"]) == {"title", "refs"}, jl(repo)[n]
        assert lrun(repo, "show", "paper-survey")[1].startswith("id: S-1\n")
        code, out = lrun(repo, "stage-rename", "S-2", "software-draft")  # kind free
        assert code == 0 and out.splitlines()[:2] == [
            "renamed S-2: paper-draft -> software-draft",
            "folder pm/stages/P-2-paper-draft/ -> pm/stages/P-2-software-draft/",
        ], out
        assert (repo / "pm/stages/P-2-software-draft").is_dir()
        assert STORE.load(repo)["S-2"].extra["queue"] == "2"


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
        st: Any = STORE.load(repo)
        assert st["S-1"].status == "done" and st["S-1"].title == "01-paper-y"
        assert st["DB-1"].refs == [f"{new}/notes/a.md"]
        ev: dict[str, Any] = next(e for e in jl(repo)[n:] if e["id"] == "S-1")
        assert set(ev["f"]) == {"title", "refs", "note"}, ev  # the note: a new line
        assert st["S-1"].note.endswith("\ntopic was wrong"), st["S-1"].note
        assert not (repo / old).exists() and (repo / new / "notes/a.md").is_file()
        rec: Path = repo / new / "LEDGER.md"
        text: str = rec.read_text()
        assert text == RECORD.render_stage_record(STORE.read_events(repo), "S-1"), text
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
        assert text == RECORD.render_stage_record(STORE.read_events(repo), "S-1"), text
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


# T11, D-41/D-42: each refusal names its reason and changes nothing; red: same
def test_stage_rename_refusals() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        stages: Path = repo / "pm/stages"

        def refuse(argv: list[str], want: str) -> None:
            """Refused with code 1 and exactly `want`, nothing changed."""
            before: dict[str, bytes | None] = snapshot(root)
            code, out = lrun(repo, *argv)
            assert code == 1 and out == f"error: {want}\n", (argv, out)
            assert snapshot(root) == before, argv

        code, out = lrun(repo, "add", "stage", "old", "--imported", "--source", "a:1")
        assert code == 0 and out == "logged S-1: old\n", out
        for argv in (
            ["add", "stage", "paper-a", "--open"],  # S-2 01-paper-a
            ["add", "stage", "software-b"],  # S-3 planned
            ["add", "stage", "paper-c"],  # S-4 planned
            ["add", "stage", "software-d", "--open"],  # S-5 02-software-d
        ):
            assert lrun(repo, *argv)[0] == 0, argv
        refuse(  # legacy path: frozen
            ["stage-rename", "S-1", "paper-z"],
            "S-1 is imported: its folder is a legacy path and keeps its name",
        )
        refuse(
            ["stage-rename", "S-2", "paper-a"],
            "S-2 is named 01-paper-a already: nothing to rename",
        )
        for sid, bad in (
            ("S-2", "03-paper-x"), ("S-2", "paper"), ("S-3", "03-paper-x")
        ):
            refuse(  # planned too
                ["stage-rename", sid, bad],
                f"stage-rename {sid} '{bad}': want <kind>-<topic>, e.g. paper-scan "
                "(letters, digits, _ . - in the topic); the NN or P-<n> stays",
            )
        refuse(  # a name clash: the existing check_names text
            ["stage-rename", "S-3", "paper-c"],
            "stage 'paper-c': 'paper-c' already names S-4 (paper-c); stage codes, "
            "stage titles and labels are unique",
        )
        (stages / "01-paper-z").mkdir()  # the target folder exists: no merge
        refuse(
            ["stage-rename", "S-2", "paper-z"],
            "cannot stage-rename S-2: pm/stages/01-paper-z/ is there already; "
            "folders are not merged: move it away first",
        )
        (stages / "01-paper-z").rmdir()
        (stages / "01-paper-a").rename(root / "moved")  # the source folder is missing
        refuse(
            ["stage-rename", "S-2", "paper-z"],
            "cannot stage-rename S-2: no folder pm/stages/01-paper-a/; restore it "
            "first",
        )
        (root / "moved").rename(stages / "01-paper-a")
        code, out = lrun(repo, "set", "S-4", "--status", "dropped", "--note", "x")
        assert code == 0, out
        refuse(
            ["stage-rename", "S-4", "paper-q"],
            "S-4 is dropped: a dropped or superseded stage is not renamed",
        )
        code, out = lrun(repo, "stage-rename", "S-2", "paper-z")  # only those reasons
        assert code == 0, out
        assert out.startswith("renamed S-2: 01-paper-a -> 01-paper-z\n"), out


# T11, D-33 (rename undone on a failure before the ledger line is written;
# injection as in T4; after it: test_stage_rename_failure_after_write): red: same
def test_stage_rename_rolls_back() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # 01-paper-x
        old: Path = repo / "pm/stages/01-paper-x"
        (old / "notes/a.md").write_text("a")
        code, out = lrun(
            repo, "add", "debt", "d", "--owner", "lead",
            "--ref", "pm/stages/01-paper-x/notes/a.md",
        )  # fmt: skip
        assert code == 0, out
        before: dict[str, bytes | None] = snapshot(Path(d))
        real: Any = MODEL.fold

        def fold_fails_after_rename(
            events: list[dict[str, object]]
        ) -> dict[str, Entry]:
            """append folds the new lines before it writes them; at that point the
            folder has been renamed: a failure after the rename, before the write."""
            if not old.exists():
                raise OSError(28, "injected: no space left on device")
            return real(events)

        MODEL.fold = fold_fails_after_rename
        try:
            code, out = lrun(repo, "stage-rename", "S-1", "paper-y")
        finally:
            MODEL.fold = real
        assert code == 1 and "no space left on device: nothing was written" in out, out
        assert snapshot(Path(d)) == before  # folder and file back, ledger as was
        assert (old / "notes/a.md").read_text() == "a"
        assert not (repo / "pm/stages/01-paper-y").exists()
        assert STORE.load(repo)["S-1"].title == "01-paper-x"
        code, out = lrun(repo, "stage-rename", "S-1", "paper-y")  # a retry works
        assert code == 0 and out.startswith("renamed S-1: 01-paper-x -> 01-paper-y\n")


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
        st: Any = STORE.load(repo)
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


def test_reopen_stage_without_folder() -> None:  # brief 025 fix 4
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "01-pilot", "--imported", "--source", "A.md:1")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        n: int = len(jl(repo))
        code, out = lrun(repo, "reopen", "S-1", "--note", "x")
        assert code == 1 and out == (
            "error: cannot reopen S-1: no folder pm/stages/01-pilot/ (an imported "
            "or folderless stage); restore it or add a new stage\n"
        ), out
        assert len(jl(repo)) == n and STORE.load(repo)["S-1"].status == "done"
        (repo / "pm/stages/01-pilot").mkdir(parents=True)  # restored: reopens
        assert lrun(repo, "reopen", "S-1", "--note", "x")[0] == 0


def test_record_recognised_by_mark() -> None:  # brief 025 fix 5
    with tempfile.TemporaryDirectory() as d:
        repo: Path = reopened_repo(Path(d))
        lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")
        rec: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
        text: str = rec.read_text()
        # a later kit may word the Window line otherwise: the mark still holds
        other: str = text.replace("Window: ledger lines", "Window (lines)")
        rec.write_text(other)
        code, out = lrun(repo, "stage-close", "S-1")
        assert code == 1 and "S-1 is done, not open" in out, out
        assert rec.read_text() == other  # recognised: not rewritten
        # a 0.2.3 record of the last close: no mark, Window from add to close
        events: list[tuple[int, dict[str, object]]] = STORE.read_events(repo)
        st: Any = MODEL.fold(events)["S-1"]
        old: str = "\n".join([
            text.split("\n", 1)[0], "",
            f"Window: ledger lines 1 to 9, {st.created} to {st.updated}.", "",
        ])
        rec.write_text(old)
        code, out = lrun(repo, "stage-close", "S-1")
        assert code == 1 and "S-1 is done, not open" in out, out
        assert rec.read_text() == old  # recognised by the old match
        rec.write_text(old.replace("1 to 9", "1 to 5"))  # of the first close
        code, out = lrun(repo, "stage-close", "S-1")
        assert code == 0 and rec.read_text() == text, out  # stale: rewritten


def test_doctor_no_git() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        code, out = doctor(repo)
        assert code == 0, out
        assert out.splitlines()[0] == "git: not a git repo; git checks skipped", out
        with env(PATH=str(Path(d) / "nobin")):
            out = doctor(repo)[1]
        assert out.splitlines()[0] == "git: no git binary; git checks skipped", out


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


def test_doctor_running_over_24h() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "slow", "--note", "n")
        lrun(repo, "add", "task", "fast", "--note", "n")
        old: str = (datetime.now().astimezone() - timedelta(hours=30)).isoformat()
        ev: dict[str, object] = MODEL.make_event(
            "lead", "set", "T-1", {"status": "running"}
        )
        ev["ts"] = old
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(json.dumps(ev) + "\n")
        lrun(repo, "start", "T-2")
        out: str = doctor(repo)[1]
        assert group(out, CHECKS.G_RUNNING) == ["T-1 (lead, 1d) slow"], out


def test_doctor_imported_missing_refs_counted() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, [
            {"type": "task", "title": f"i{k}", "source": f"A:{k}",
             "ref": [f"gone{k}.md", "https://x.org"]}
            for k in range(3)
        ])  # fmt: skip
        lrun(repo, "import", str(rows))
        code, out = doctor(repo)
        assert code == 0, out
        assert group(out, CHECKS.G_IMPORTED) == [
            "3 refs of 3 imported entries missing, e.g. T-1 gone0.md"
        ], out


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
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        folders: list[str] = sorted(p.name for p in (repo / "pm/stages").iterdir())
        for argv in (("add", "stage", "paper-x"), ("add", "stage", "paper-x", "--open"),
                     ("stage-open", "S-2")):
            code, out = lrun(repo, *argv)
            assert code == 1 and out.startswith("error: ") and "light mode" in out, out
            assert "rk upgrade" in out and out.count("\n") == 1, out
        assert (repo / CONST.LEDGER_REL).read_bytes() == before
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


def test_core_values_in_a_worktree_of_a_local_only_repo() -> None:
    """Neither file is in git there: both are read from the main checkout."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "AGENTS.md").write_text(
            "## Project appendix\nMode: full\nGit policy: orchestrator commits\n"
        )
        (repo / "pm/config.json").write_text('{"pm": "local"}')
        wt: Path = Path(d) / "wt"
        wt.mkdir()
        (wt / ".git").write_text(f"gitdir: {repo}/.git/worktrees/wt\n")
        assert RULES.core_values(wt) == {
            "git": "orchestrator", "mode": "full", "pm": "local"
        }


def test_doctor_stamps_behind() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        kit: str | None = RULES._line1_stamp(RULES.TEMPLATE_DIR / "AGENTS.md")
        kpaper: str | None = RULES._line1_stamp(RULES.TEMPLATE_DIR / "kinds/paper.md")
        (repo / "AGENTS.md").write_text("<!-- research-kit: 2000-01-01a -->\n")
        (repo / "pm/kinds/paper.md").write_text(
            "<!-- research-kit-kind paper: 2000-01-01a -->\n"
        )
        (repo / "pm/kinds/software.md").write_text(
            "<!-- research-kit-kind software: 9999-01-01a -->\n"  # ahead: fine
        )
        (repo / "pm/kinds/own.md").write_text(
            "<!-- research-kit-kind own: 2000-01-01a -->\n"  # no template: skipped
        )
        out: str = doctor(repo)[1]
        assert group(out, "rule file behind the kit (run /rk-sync)") == [
            f"AGENTS.md 2000-01-01a, kit {kit}",
            f"pm/kinds/paper.md 2000-01-01a, kit {kpaper}",
        ], out


def test_doctor_sync_hint_follows_harness() -> None:
    """DB-227: /rk-sync is a Claude Code skill; elsewhere the hint is `rk sync`."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "AGENTS.md").write_text("<!-- research-kit: 2000-01-01a -->\n")
        for harness, hint in (
            ("claude-code", "/rk-sync"), ("codex", "rk sync"), ("none", "rk sync")
        ):
            with env(RK_HARNESS=harness):
                assert group(
                    doctor(repo)[1], f"rule file behind the kit (run {hint})"
                ), harness
                start: str = lrun(repo, "doctor", "--start")[1]
                assert start.count(f": run {hint}") == 1, (harness, start)


def test_doctor_stage_decisions_for_sign_off() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        lrun(repo, "add", "decision", "scope cut", "--owner", "lead",
             "--link", "D-1", "--link", "T-1")
        lrun(repo, "add", "decision", "metric", "--owner", "sr1")
        g: str = "decisions of the stage not owned by user (for the sign-off)"
        out: str = doctor(repo, "--stage", "S-1")[1]
        assert group(out, g) == [
            "D-2 (lead; links D-1) scope cut", "D-3 (sr1) metric"
        ], out
        assert group(doctor(repo)[1], g) == []  # stage view only


def test_doctor_group_cap() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "r.md").write_text("x")
        for k in range(23):
            lrun(repo, "add", "task", f"t{k}", "--note", "n", "--ref", "r.md")
        (repo / "r.md").rename(Path(d) / "moved.md")
        code, out = doctor(repo)
        lines: list[str] = group(out, "missing ref")
        assert code == 1 and len(lines) == 21, out
        assert lines[-1] == "+3 more (all: --limit 0)", out
        assert out.splitlines()[1] == "HARD missing ref (23)", out
        code, out = doctor(repo, "--limit", "0")
        assert code == 1 and len(group(out, "missing ref")) == 23, out
        assert len(group(doctor(repo, "--limit", "5")[1], "missing ref")) == 6
        assert doctor(repo, "--limit", "-1")[0] == 1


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
        kit: str = f"kit {MODEL.kit_version()}"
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
        (repo / CONST.LEDGER_REL).write_text("{torn\n")  # no fold: still fine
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
        assert [(e["ev"], e["id"], list(e["f"])) for e in evs] == [
            ("set", "T-1", ["refs"]),
            ("set", "T-2", ["refs"]),
            ("set", "DB-1", ["refs"]),
        ], evs
        st: dict[str, Any] = STORE.load(repo)
        assert st["T-1"].refs == [f"{new}a.md"] and st["T-1"].status == "done"
        assert st["T-2"].refs == [f"{new}b.md", "keep/pm/waste/team/03b/a.md"]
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


def test_ref_fix_on_imported_and_done_stage() -> None:
    """Plan G6: --ref-drop X --ref Y in one call on an imported entry and on an
    open entry of a done stage."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for name in ("x.md", "y.md"):
            (repo / name).write_text(name)
        lrun(repo, "add", "task", "imp", "--imported", "--source", "A:1",
             "--ref", "gone.md")
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "add", "debt", "left open", "--ref", "x.md")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        st: dict[str, Any] = STORE.load(repo)
        assert st["DB-1"].status == "open" and st["DB-1"].stage == "S-1"
        assert st["S-1"].status == "done"
        for eid, old in (("T-1", "gone.md"), ("DB-1", "x.md")):
            code, out = lrun(repo, "set", eid, "--ref-drop", old, "--ref", "y.md")
            assert code == 0 and out.startswith(f"updated {eid}: refs ("), (eid, out)
            assert STORE.load(repo)[eid].refs == ["y.md"], eid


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


def test_compat_emptied_waste_is_soft() -> None:
    """crit6 B2: refs an older kit wrote into pm/waste/team/, after the user
    emptied pm/waste/: SOFT, own group; stage-close is not refused. A missing
    ref elsewhere stays HARD."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        open_stage: list[dict[str, object]] = [  # S-2 still open, T-2 closed in it
            e for e in COMPAT_0_1_8
            if not (e["id"] == "S-2" and e["ev"] == "set") and e["id"] != "T-3"
        ]
        (repo / CONST.LEDGER_REL).write_text(
            "".join(json.dumps(e) + "\n" for e in open_stage)
        )
        (repo / "pm/stages/02-paper-new/notes").mkdir(parents=True)
        code, out = doctor(repo)  # no waste folder at all: emptied by the user
        assert code == 0 and "HARD" not in out, out
        assert group(out, CHECKS.G_WASTE_GONE) == [
            "T-1 pm/waste/team/run1/sr1-r1.md", "T-2 pm/waste/team/02/sr1-r1.md"
        ], out
        code, out = lrun(repo, "stage-close", "S-2", "--sign-off", "D-1")
        assert code == 0 and "\nclosed S-2: sign-off D-1\nwrote " in out, out
        assert "SOFT ref into the waste folder, file gone" in out, out
        (repo / "x.md").write_text("x")
        lrun(repo, "add", "task", "new", "--note", "n", "--ref", "x.md")
        (repo / "x.md").rename(Path(d) / "moved.md")
        code, out = doctor(repo)
        assert code == 1 and group(out, "missing ref") == ["T-3 x.md"], out
        for ref in ("./pm/waste/team/02/sr1-r1.md", "pm/waste/../waste/team/x.md"):
            assert CHECKS._waste(ref), ref  # compared after normpath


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
        with (repo / CONST.LEDGER_REL).open("a") as fh:  # an old tool wrote ../
            ev: dict[str, object] = MODEL.make_event(
                "lead", "set", "T-1", {"refs": ["../old.md", "doi:10.2/y"]}
            )
            fh.write(json.dumps(ev) + "\n")
        code, out = lrun(repo, "set", "T-1", "--ref-drop", "../old.md")
        assert code == 0 and STORE.load(repo)["T-1"].refs == ["doi:10.2/y"], out
        long: str = "a" * 300 + ".md"
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(json.dumps(
                MODEL.make_event("lead", "set", "T-1", {"refs": [long]})
            ))
            fh.write("\n")
        line: str = group(doctor(repo)[1], "missing ref")[0]
        assert len(line) == CONST.TITLE_MAX and line.endswith("..."), line


def test_reref_whole_path_components() -> None:
    """crit6 m3: OLD matches whole path components after normpath; NEW inside
    OLD is refused."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for rel in ("old/a.md", "old2/a.md", "new/a.md", "new/H.md", "H.md.bak"):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text("x")
        lrun(repo, "add", "task", "t", "--note", "n", "--ref", "./old/a.md",
             "--ref", "old2/a.md", "--ref", "H.md.bak")
        with (repo / CONST.LEDGER_REL).open("a") as fh:  # a ref to a moved file
            ev: dict[str, object] = MODEL.make_event(
                "lead", "set", "T-1", {"refs": ["./old/a.md", "old2/a.md",
                                                "H.md.bak", "H.md"]}
            )
            fh.write(json.dumps(ev) + "\n")
        code, out = lrun(repo, "reref", "old", "new/")
        assert code == 0 and out.splitlines()[0] == "T-1 ./old/a.md -> new/a.md", out
        assert lrun(repo, "reref", "H.md", "new/H.md")[0] == 0
        assert STORE.load(repo)["T-1"].refs == [
            "new/a.md", "old2/a.md", "H.md.bak", "new/H.md"
        ], STORE.load(repo)["T-1"].refs
        n: int = len(jl(repo))
        code, out = lrun(repo, "reref", "old2", "old2/sub")
        assert code == 1 and "inside OLD" in out and len(jl(repo)) == n, out


def test_compat_previous_ledger_doctor_no_hard() -> None:
    """Plan T6: a ledger of the previous release, with its folders, gives 0 hard."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / CONST.LEDGER_REL).write_text(
            "".join(json.dumps(e) + "\n" for e in COMPAT_0_1_8)
        )
        for rel in ("pm/waste/team/run1/sr1-r1.md", "pm/waste/team/02/sr1-r1.md",
                    "pm/stages/02-paper-new/notes/x.md"):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text("x")
        (repo / ".gitignore").write_text("pm/waste/\n")
        commit_all(repo)
        code, out = doctor(repo)
        assert code == 0 and out.endswith(" soft\n") and "HARD" not in out, out
        assert "doctor: 0 hard," in out, out
        code, out = doctor(repo, "--stage", "S-2")
        assert code == 0 and "HARD" not in out, out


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
        (old / CONST.LEDGER_REL).write_text(
            "".join(json.dumps(e) + "\n" for e in lines)
        )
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


def test_reref_and_doctor_ref_rules() -> None:
    """blind1 2: reref NEW follows the --ref rules; an absolute OLD inside the
    repo is made relative; doctor reports stored absolute and ../ refs."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        repo: Path = new_repo(root / "r")
        for rel in ("old/a.md", "new/a.md"):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text("x")
        lrun(repo, "add", "task", "t", "--note", "n", "--ref", "old/a.md")
        n: int = len(jl(repo))
        for bad in (str(root / "elsewhere"), "../elsewhere"):
            code, out = lrun(repo, "reref", "old", bad)
            assert code == 1 and "NEW" in out and "outside the repo" in out, out
        assert len(jl(repo)) == n
        code, out = lrun(repo, "reref", str(repo / "old"), str(repo / "new") + "/")
        assert code == 0 and out.splitlines()[0] == "T-1 old/a.md -> new/a.md", out
        assert STORE.load(repo)["T-1"].refs == ["new/a.md"]
        with (repo / CONST.LEDGER_REL).open("a") as fh:  # what an older tool stored
            ev: dict[str, object] = MODEL.make_event(
                "lead", "set", "T-1",
                {"refs": [str(repo / "new/a.md"), "../up.md", "new/a.md"]},
            )
            fh.write(json.dumps(ev) + "\n")
        code, out = doctor(repo)
        assert code == 0 and group(out, CHECKS.G_OUTSIDE) == [
            f"T-1 {repo / 'new/a.md'}", "T-1 ../up.md"
        ], out
        code, out = lrun(repo, "reref", str(repo / "new"), "old")
        assert code == 0, out  # the absolute stored ref matched as well
        assert STORE.load(repo)["T-1"].refs == ["old/a.md", "../up.md"]


def test_ref_from_worktree_only() -> None:
    """blind1 3: a ref to a file that exists only in the worktree says so."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        main: Path = new_repo(root)
        (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
        wt: Path = new_repo(root / "wt")
        (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n")
        (wt / "only.md").write_text("x")
        (wt / "both.md").write_text("x")
        (main / "both.md").write_text("x")
        cwd: Path = Path.cwd()
        outs: list[tuple[int, str]] = []
        try:
            os.chdir(wt)
            for argv in (
                ["add", "task", "a", "--note", "n", "--desc", "d",
                 "--ref", "only.md"],
                ["add", "task", "b", "--note", "n", "--desc", "d",
                 "--ref", str(wt / "only.md")],
                ["add", "task", "c", "--note", "n", "--desc", "d",
                 "--ref", str(wt / "both.md")],
            ):
                buf: io.StringIO = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    outs.append((L.main(argv), buf.getvalue()))
        finally:
            os.chdir(cwd)
        for code, out in outs[:2]:
            assert code == 1 and "exists in this worktree" in out, out
            assert f"main checkout {main}" in out and "merge first" in out, out
        assert outs[2][0] == 0, outs[2]
        assert [e["f"]["refs"] for e in jl(main)] == [["both.md"]]
        assert jl(wt) == []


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


def test_receipts_name_stage_or_none() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "loose", "--note", "n")
        assert lrun(repo, "set", "T-1", "--owner", "sr1")[1] == (
            "updated T-1: owner (no stage)\n"
        )
        assert lrun(repo, "close", "T-1", "--note", "ok")[1] == (
            "closed T-1: ok (no stage)\n"
        )
        assert lrun(repo, "reopen", "T-1", "--note", "again")[1] == (
            "reopened T-1: again (no stage)\n"
        )
        assert lrun(repo, "drop", "T-1", "--note", "no")[1] == (
            "dropped T-1: no (no stage)\n"
        )
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "add", "task", "in", "--note", "n")
        assert lrun(repo, "set", "T-2", "--owner", "sr2")[1] == (
            "updated T-2: owner (stage S-1)\n"
        )
        assert lrun(repo, "set", "T-1", "--stage", "S-1")[1] == (
            "updated T-1: stage (stage S-1)\n"
        )
        assert lrun(repo, "close", "T-2", "--note", "ok")[1] == (
            "closed T-2: ok (stage S-1)\n"
        )
        assert lrun(repo, "reopen", "T-1", "--note", "x")[1].endswith(" (stage S-1)\n")
        assert lrun(repo, "drop", "T-1", "--note", "no")[1].endswith(" (stage S-1)\n")


def test_set_same_stage_is_unchanged() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "add", "task", "a", "--note", "n")
        n: int = len(jl(repo))
        code, out = lrun(repo, "set", "T-1", "--stage", "S-1")
        assert code == 0 and out == "unchanged T-1 (stage S-1)\n", out
        assert len(jl(repo)) == n  # no event
        code, out = lrun(repo, "set", "T-1", "--stage", "01", "--note", "more")
        assert code == 0 and out == "updated T-1: note (stage S-1)\n", out
        ev: dict[str, Any] = jl(repo)[-1]
        assert ev["f"] == {"note": "n\nmore"}, ev  # the stage is not rewritten
        lrun(repo, "add", "stage", "software-y", "--open")  # another kind: both open
        out = lrun(repo, "set", "T-1", "--stage", "S-2")[1]
        assert out == "updated T-1: stage (stage S-2)\n", out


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
        assert STORE.load(repo)["D-1"].status == "done"  # nothing acted on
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


# crit1 N1 (fix round 2): a decision that says it does NOT replace another one
# gets no note; a denial in an earlier sentence does not hide a real claim
def test_decision_that_denies_replacing_gets_no_note() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "decision", "old rule", "--owner", "user")  # D-1
        for desc in (
            "Keep it short; this does not replace D-1, which still holds.",
            "It never supersedes D-1.",
            "No longer overrides D-1.",
            "This doesn't replace D-1.",
            "A new rule without replacing D-1.",
        ):
            code, out, err = raw_err(
                repo, "add", "decision", "another rule", "--owner", "user",
                "--desc", desc, *FOLLOW,
            )
            assert code == 0 and err == "", (desc, err)
        for desc in ("This now replaces D-1.", "Not final. Replaces D-1."):
            code, out, err = raw_err(
                repo, "add", "decision", "a newer rule", "--owner", "user",
                "--desc", desc, *FOLLOW,
            )
            assert code == 0 and " says it replaces D-1, " in err, (desc, err)


# DB-138 (fix round 3, crit1 R1): a denial anywhere in the clause before the
# verb counts, not only in the last three words. Unclear wording is no
# replacement (D-244), so the false denial "not only replaces D-1 but also
# widens it" is accepted. A denial after the verb, in an earlier sentence or
# before the parenthesis the wording stands in leaves the claim standing.
def test_denial_anywhere_in_the_clause_gets_no_note() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "decision", "old rule", "--owner", "user")  # D-1
        for desc in (
            "This does not in any way replace D-1.",
            "It is not the case that this rule now fully supersedes D-1.",
            "Nor does this new and longer rule override D-1.",
            "This does not (in any way) replace D-1.",
            "This rule not only replaces D-1 but also widens it.",  # accepted
        ):
            code, out, err = raw_err(
                repo, "add", "decision", "another rule", "--owner", "user",
                "--desc", desc, *FOLLOW,
            )
            assert code == 0 and err == "", (desc, err)
        for desc in (
            "Replaces D-1.",
            "Planning goes back to the architect role (supersedes D-1)",
            "D-9 replaces D-1, which never worked.",
            "We did not agree before. This replaces D-1.",
            "Agents never push to the main branch (replaces D-1).",
        ):
            code, out, err = raw_err(
                repo, "add", "decision", "a newer rule", "--owner", "user",
                "--desc", desc, *FOLLOW,
            )
            assert code == 0 and " says it replaces D-1, " in err, (desc, err)
        for text, said in (  # the guard itself, as the index calls it
            ("This does not in any way replace D-1", True),
            ("we no longer follow this; it replaces D-1", False),
            ("see v0.3 notes, this does not replace D-1", True),
            ("This is not it (see D-2) and so it replaces D-1", True),
        ):
            at: int = text.index("replace")
            assert DECISIONS.says_denied(text, at, len(text)) is said, text


# T-242 (crit1 v4 F1-F3, DB-139..DB-143): "instead of / rather than replacing",
# a denial before "e.g.", a question or condition and a quoted wording are no
# claim (D-244: unclear = no replacement). The note reads the index's wording
# (DB-142), so "replaces the rule of D-1" and "D-1 no longer holds" warn too.
def test_unclear_or_quoted_wording_gets_no_note() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "decision", "old rule", "--owner", "user")  # D-1
        for desc in (
            "Keep the review step instead of replacing D-1.",  # DB-139
            "Keep it rather than replacing D-1.",
            "This does not, e.g. for hotfixes, replace D-1.",  # DB-140
            "This does not, i.e. in no case, replace D-1.",
            "It does not cover tabs, spaces etc. and replace D-1.",
            "This is not, vs. the old rule, a way to replace D-1.",
            "This does not, approx. speaking, supersede D-1.",
            "Should this replace D-1? Undecided.",  # DB-141
            "If this replaces D-1 we lose the review.",
            "We asked whether it overrides D-1.",
            "This would replace D-1 once tested.",
            "It could supersede D-1 later.",
            "It might replace D-1.",
            "It may replace D-1 in 0.4.",
            "This replaces D-1?",
            "An explicit wording such as 'supersedes D-1' is reliable.",  # DB-143
            'An explicit wording such as "supersedes D-1" is reliable.',
            "An explicit wording such as `replaces D-1` is reliable.",
            "Wait for it instead of waiting for D-1.",  # -ing after "instead of"
        ):
            code, out, err = raw_err(
                repo, "add", "decision", "another rule", "--owner", "user",
                "--desc", desc, *FOLLOW,
            )
            assert code == 0 and err == "", (desc, err)
        for desc in (
            "No force pushes; this replaces D-1.",
            "Squash merges only (supersedes D-1)",
            "This replaces the rule of D-1.",  # DB-142: the index's gap
            "Viewer is green (was D-1)",
            "D-1 no longer holds for big ledgers.",
            "Layout as before, no longer as D-1 said.",
            "Two spaces instead of the tabs of D-1.",
            "It doesn't matter what D-1's text says; this replaces D-1.",
            "The team's call: supersedes D-1 (see the 'tabs' talk).",
        ):
            code, out, err = raw_err(
                repo, "add", "decision", "a newer rule", "--owner", "user",
                "--desc", desc, *FOLLOW,
            )
            assert code == 0 and " says it replaces D-1, " in err, (desc, err)
        assert DECISIONS.says_replaces("replaces D-1 and D-2, not D-3") == [
            "D-1", "D-2"
        ]


# T-248 (DB-146, the month only): "May" with a capital M inside a clause is the
# month, no denial; "may" and a clause that starts with "May" stay one
def test_may_the_month_is_no_denial() -> None:
    for text, said in (
        ("From May on, panels replace D-3.", ["D-3"]),
        ("Panels, as agreed in May, replace D-3.", ["D-3"]),
        ("It may replace D-3.", []),
        ("We may later replace D-3.", []),
        ("May we replace D-3 later.", []),
    ):
        assert DECISIONS.says_replaces(text) == said, (
            text, DECISIONS.says_replaces(text)
        )


# T-250: "May" is the month only next to a date (DB-154); a passive "replaced
# ... by D-n" names the newer one, no claim, also over a line end (DB-147,
# crit1 fix2 F2). A quote runs to its closing mark on the line, even across a
# clause end (crit1 fix2 F1, F5), so a stray apostrophe pair can hide a claim
# in between: the accepted miss of DB-144 under D-244 (the safe direction).
def test_may_by_a_date_quote_on_its_line_passive_by() -> None:
    for text, said in (
        ("Panels May Replace D-3 Later", []),  # DB-154
        ("Panels May Soon Replace D-3", []),
        ("May 2027: panels replace D-3.", ["D-3"]),
        ("Since mid-May panels replace D-3.", ["D-3"]),
        ("Until May 5 panels replace D-3.", ["D-3"]),
        ("On 5 May panels replace D-3.", ["D-3"]),  # blind3 F2(a)
        ("5 May: panels replace D-3", ["D-3"]),
        ("D-5 May Replace D-3 Later", []),  # DB-156: an id is no day
        ("Agents In v0.3 May Replace D-3", []),  # nor a version
        ("Build 2027 May Replace D-3", []),  # nor a longer number
        ("The note 'Done. This replaces D-3' was wrong.", []),  # F1
        ("The rule 'tabs only; replaces D-3' is a draft.", []),
        ("Rock 'n roll is out. This replaces D-3; the bands' view stays.",
         []),  # DB-144: the accepted miss
        ("A wording such as 'supersedes D-3' is reliable.", []),  # DB-143 stays
        ("This was replaced in practice by D-5.", []),  # DB-147
        ("Replaced, in the end, by D-5.", []),
        ("Replaced\nin practice by D-5.", []),  # F2
        ("replaced in\npractice by D-5.", []),
        # an active past tense with "by" in the gap is no claim on purpose (the
        # safe side under D-244), blind3 F3
        ("D-9 superseded rules set by D-5.", []),
        ("We replaced the tabs by D-5.", []),
        ("This replaces D-5.", ["D-5"]),
        ("Panels, replacing D-5 in practice.", ["D-5"]),
        ("Replaces rules set by D-5.", ["D-5"]),  # active: "by" names the old
    ):
        assert DECISIONS.says_replaces(text) == said, (
            text, DECISIONS.says_replaces(text)
        )


# T-222, design v2 3.1 (flag `pin`, lead calls 1): --pin / --no-pin, --milestone
def test_pin_and_milestone_flags() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")
        code, out = lrun(repo, "add", "decision", "rule", "--owner", "user",
                         "--pin", "--milestone", " 0.3.0 ")
        assert code == 0 and out == (
            "logged D-1: rule (stage S-1)\n  then: nothing: d\n"
        ), out
        assert jl(repo)[-1]["f"]["pin"] is True
        assert jl(repo)[-1]["f"]["milestone"] == "0.3.0"
        lrun(repo, "add", "task", "t", "--note", "n")  # T-1
        assert "pin" not in jl(repo)[-1]["f"] and "milestone" not in jl(repo)[-1]["f"]
        lrun(repo, "add", "debt", "x")  # DB-1
        code, out = lrun(repo, "set", "T-1", "DB-1", "--pin", "--milestone", "m1")
        assert code == 0 and out == (
            "updated T-1: pin, milestone (stage S-1)\n"
            "updated DB-1: pin, milestone (stage S-1)\n"
        ), out
        code, out = lrun(repo, "set", "T-1", "--no-pin")
        assert code == 0 and out == "updated T-1: pin (stage S-1)\n", out
        assert jl(repo)[-1]["f"] == {"pin": False}
        n: int = len(jl(repo))
        code, out = lrun(repo, "set", "T-1", "--no-pin", "--milestone", "m1")
        assert code == 0 and out == "unchanged T-1 (stage S-1)\n", out
        assert len(jl(repo)) == n  # nothing changed: no event
        for bad in ("", "  ", "a\nb"):
            out = refused(repo, "set", "T-1", "--milestone", bad)
            assert out == "error: --milestone: one non-empty line, e.g. 0.3.0\n", out
        st: dict[str, Entry] = STORE.load(repo)
        assert st["D-1"].extra["pin"] is True and st["T-1"].extra["pin"] is False
        assert (st["DB-1"].extra["pin"], st["DB-1"].extra["milestone"]) == (True, "m1")
        # supersede: the new decision inherits pin; --pin pins it anyway
        code, out = lrun(repo, "supersede", "D-1", "rule v2", "--owner", "user")
        assert code == 0 and out.startswith("logged D-2: rule v2 (supersedes D-1"), out
        assert jl(repo)[-2]["f"]["pin"] is True
        assert "milestone" not in jl(repo)[-2]["f"]  # a release mark is not inherited
        lrun(repo, "add", "decision", "plain", "--owner", "user")  # D-3
        lrun(repo, "supersede", "D-3", "plain v2", "--owner", "user")  # D-4
        assert "pin" not in jl(repo)[-2]["f"]
        lrun(repo, "supersede", "D-4", "plain v3", "--owner", "user", "--pin")  # D-5
        assert STORE.load(repo)["D-5"].extra["pin"] is True
        out = lrun(repo, "show", "D-2")[1]
        assert "\npin: True\n" in out, out
        out = lrun(repo, "show", "DB-1")[1]
        assert "\npin: True\n" in out and "\nmilestone: m1\n" in out, out
        # the 0.2.10 reader's rule (its _apply): a field outside its known ones must
        # be a string or a boolean; no new `ev`
        known: set[str] = {*MODEL.STR_FIELDS, *MODEL.LIST_FIELDS, "files"}
        for ev in jl(repo):
            assert ev["ev"] in ("add", "set", "claim"), ev
            for k, v in ev["f"].items():
                assert k in known or isinstance(v, (str, bool)), (k, v)


# bughunt L1: a relative ref is stored normalised; --ref-drop matches by the
# normalised form, also an old ref stored as typed (never rewritten)
def test_relative_ref_stored_normalised() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "pm" / "x").mkdir()
        (repo / "a.md").write_text("x")
        lrun(repo, "add", "task", "a", "--note", "n", "--ref", "./pm/x/../x/",
             "--ref", "pm//kinds")
        assert STORE.load(repo)["T-1"].refs == ["pm/x/", "pm/kinds"]

        def old(state: dict[str, Entry]) -> list[dict[str, object]]:
            return [MODEL.make_event("lead", "set", "T-1", {"refs": ["./a.md"]})]

        STORE.append(repo, old)  # as an older rk stored it
        assert lrun(repo, "set", "T-1", "--owner", "ann")[0] == 0
        assert STORE.load(repo)["T-1"].refs == ["./a.md"]  # not rewritten
        code, out = lrun(repo, "set", "T-1", "--ref", "a.md", "--ref-drop", "a.md")
        assert code == 0, out
        assert STORE.load(repo)["T-1"].refs == ["a.md"]
        assert lrun(repo, "set", "T-1", "--ref-drop", "./a.md")[0] == 0
        assert STORE.load(repo)["T-1"].refs == []


# bughunt L2: a stage is not its own stage
def test_set_stage_into_itself_is_refused() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")
        for ref in ("S-1", "01"):
            out: str = refused(repo, "set", "S-1", "--stage", ref)
            assert out == "error: S-1 cannot be in itself: --stage names S-1\n", out
        lrun(repo, "add", "stage", "software-y", "--open")
        code, out = lrun(repo, "set", "S-2", "--stage", "S-1")  # another: as before
        assert code == 0 and out == "updated S-2: stage\n", out


def test_add_receipt_closed_stage_link() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        out: str = lrun(repo, "add", "decision", "late", "--owner", "lead",
                        "--link", "S-1")[1]
        assert out == (
            "logged D-2: late (no stage: S-1 is closed)\n  then: nothing: d\n"
        ), out
        assert "rk set" not in out  # the closed stage's record is frozen
        assert STORE.load(repo)["D-2"].stage == ""  # the rule is kept
        out = lrun(repo, "set", "D-2", "--stage", "S-1")[1]  # set is unchanged
        assert out == "updated D-2: stage (stage S-1)\n", out
        # an open entry gets the plain tail (it may be set into S-1 by hand)
        out = lrun(repo, "add", "fetch", "smith", "--link", "S-1")[1]
        assert out == "logged F-1: smith (no stage)\n", out
        # a link to something that is not a stage, or to an open stage
        out = lrun(repo, "add", "decision", "again", "--owner", "lead",
                   "--link", "D-1")[1]
        assert out == "logged D-3: again (no stage)\n  then: nothing: d\n", out


def test_doctor_status_word_titles() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for k, title in enumerate(["OPEN: scan the rest", "todo port it",
                                   "Done reading", "opening move", "Doneness"]):
            lrun(repo, "add", "task", title, "--imported", "--source", f"A.md:{k}")
        for title in ["OPEN: old", "OPEN old"]:
            lrun(repo, "add", "fetch", title, "--status", "done")  # F-1, F-2
        for title in ["open access check", "open-source licence"]:
            lrun(repo, "add", "fetch", title, "--status", "done")  # titles, not states
        lrun(repo, "add", "fetch", "OPEN: not done yet")  # open: fine
        lrun(repo, "add", "fetch", "open: gone", "--status", "dropped")  # dropped
        lrun(repo, "add", "task", "todo later", "--note", "n")  # not imported: fine
        lrun(repo, "add", "task", "TODO: dropped row", "--imported", "--source", "A:9",
             "--status", "dropped")
        out: str = doctor(repo)[1]
        assert group(out, CHECKS.G_STATUS_WORD) == [
            "T-1 (open) OPEN: scan the rest",
            "T-2 (open) todo port it",
            "T-3 (open) Done reading",
        ], out  # the dropped imported row is not listed
        assert group(out, CHECKS.G_DONE_OPEN) == ["F-1 OPEN: old", "F-2 OPEN old"], out
        assert doctor(repo)[0] == 0  # soft only
        capped: str = doctor(repo, "--limit", "1")[1]  # both groups obey --limit
        assert group(capped, CHECKS.G_STATUS_WORD)[0] == (
            "T-1 (open) OPEN: scan the rest"
        )
        assert group(capped, CHECKS.G_DONE_OPEN)[0] == "F-1 OPEN: old", capped
        assert "T-2" not in capped and "F-2" not in capped, capped
        assert capped.count("+2 more") == 1 and capped.count("+1 more") == 1, capped
        lrun(repo, "set", "T-1", "--title", "scan the rest")
        assert len(group(doctor(repo)[1], CHECKS.G_STATUS_WORD)) == 2


def stage_ledger_lines() -> list[str]:
    """A hand-made ledger with fixed timestamps: stage S-1 from line 2 to 9."""
    rows: list[tuple[str, str, str, dict[str, object], dict[str, object]]] = [
        ("01", "add", "DB-1", {"type": "debt", "title": "old path", "status": "open",
                               "owner": "lead", "stage": "", "note": "",
                               "links": [], "refs": []}, {"kit": "0.2.0"}),
        ("02", "add", "S-1", {"type": "stage", "title": "01-paper-x",
                              "status": "open", "owner": "lead", "stage": "",
                              "note": "", "links": [], "refs": []},
         {"kit": "0.2.0", "sid": "s1", "rules": {"AGENTS.md": "2026-11-01a"}}),
        ("03", "add", "T-1", {"type": "task", "title": "Loader", "status": "open",
                              "owner": "sr1", "stage": "S-1", "note": "n",
                              "links": [], "refs": []}, {"kit": "0.2.0", "sid": "s1"}),
        ("04", "add", "D-1", {"type": "decision", "title": "use dE00",
                              "status": "done", "owner": "user", "stage": "S-1",
                              "note": "", "links": ["S-1"], "refs": []},
         {"kit": "0.2.0", "sid": "s1"}),
        ("05", "add", "D-2", {"type": "decision", "title": "cut scope",
                              "status": "done", "owner": "lead", "stage": "S-1",
                              "note": "", "links": [], "refs": []},
         {"kit": "0.2.1", "sid": "s2"}),
        ("06", "set", "T-1", {"status": "done"}, {"kit": "0.2.1", "sid": "s2"}),
        ("07", "add", "F-1", {"type": "fetch", "title": "smith2020",
                              "status": "open", "owner": "user", "stage": "S-1",
                              "note": "", "links": [], "refs": []}, {"kit": "0.2.1"}),
        ("08", "set", "DB-1", {"status": "dropped", "reason": "path is gone"},
         {"kit": "0.2.1", "sid": "s2"}),
        ("09", "set", "S-1", {"status": "done", "links": ["D-1"]},
         {"kit": "0.2.1", "sid": "s2", "rules": {"AGENTS.md": "2026-11-14a",
                                                 "pm/kinds/paper.md": "2026-11-14a"}}),
        ("10", "add", "T-2", {"type": "task", "title": "after", "status": "open",
                              "owner": "lead", "stage": "", "note": "n",
                              "links": [], "refs": []}, {"kit": "0.2.1"}),
    ]
    out: list[str] = []
    for day, kind, eid, f, extra in rows:
        ev: dict[str, object] = {
            "ts": f"2026-11-{day}T10:00:00+00:00", "who": "lead", "ev": kind,
            "id": eid, "f": f, **extra,
        }
        out.append(json.dumps(ev))
    return out


STAGE_RECORD_GOLDEN: str = """\
# Ledger of stage S-1 01-paper-x (generated)

Generated from pm/ledger.jsonl by rk.py when the stage was closed; frozen
with the stage. Do not edit: hand edits are blocked.
Window: ledger lines 2 to 9, 2026-11-02T10:00:00+00:00 to 2026-11-09T10:00:00+00:00.

## Entries of the stage (4)
- T-1 task done (sr1) Loader
- D-1 decision done (user) use dE00
- D-2 decision done (lead) cut scope
- F-1 fetch open (user) smith2020

## Entries touched in the window, not of the stage (1)
- DB-1 debt dropped (lead) old path -- reason: path is gone [no stage]

## Decisions by owner
### lead
- D-2 cut scope
### user
- D-1 use dE00

## Left open
- F-1 fetch open (user) smith2020

## Seen in the window
kit: 0.2.0, 0.2.1
sid: s1, s2
rules at open: AGENTS.md 2026-11-01a
rules at close: AGENTS.md 2026-11-14a, pm/kinds/paper.md 2026-11-14a
"""


def test_stage_record_golden() -> None:
    events: list[tuple[int, dict[str, object]]] = STORE.parse(
        ("\n".join(stage_ledger_lines()) + "\n").encode()
    )
    text: str = RECORD.render_stage_record(events, "S-1")
    assert text == STAGE_RECORD_GOLDEN, text
    # frozen: lines after the close do not change it, nor does a rerun
    assert RECORD.render_stage_record(events[:9], "S-1") == text
    assert RECORD.render_stage_record(events, "S-1") == text


def test_stage_record_dropped_without_reason() -> None:
    """An old-style dropped entry (no `reason`, or an empty one) gets no tail."""
    for reason in (None, ""):
        rows: list[str] = stage_ledger_lines()
        ev: dict[str, Any] = json.loads(rows[7])  # the set that drops DB-1
        assert ev["id"] == "DB-1" and ev["f"]["status"] == "dropped", ev
        if reason is None:
            del ev["f"]["reason"]
        else:
            ev["f"]["reason"] = reason
        rows[7] = json.dumps(ev)
        events: list[tuple[int, dict[str, object]]] = STORE.parse(
            ("\n".join(rows) + "\n").encode()
        )
        text: str = RECORD.render_stage_record(events, "S-1")
        assert "- DB-1 debt dropped (lead) old path [no stage]\n" in text, text
        assert "reason" not in text and "None" not in text, text


def test_status_commands_help_names_reason() -> None:
    for cmd in ("close", "drop", "shelve", "reopen"):
        buf: io.StringIO = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                L.main([cmd, "--help"])
        except SystemExit:
            pass
        text: str = " ".join(buf.getvalue().split())
        assert "required" in text and "stored as the entry's `reason`" in text, text
    assert "shelve" in CHECKS.G_RUNNING  # the over-24h hint names it too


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
        assert text == RECORD.render_stage_record(STORE.read_events(repo), "S-1")
        assert text.startswith("# Ledger of stage S-1 01-paper-x (generated)\n")
        assert "- T-1 task done (lead) t\n" in text and "### user\n- D-1 ok" in text
        assert not (rec.parent / "LEDGER.md.tmp").exists()
        lrun(repo, "add", "task", "later", "--note", "n")  # other commands: untouched
        lrun(repo, "set", "T-2", "--owner", "sr1")
        assert rec.read_text() == text


def test_stage_close_record_imported_stage_without_folder() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "01-pilot", "--imported", "--source", "A.md:1")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and out.endswith(
            "no LEDGER.md: S-1 has no folder pm/stages/01-pilot/\n"
        ), out
        assert not (repo / "pm/stages").exists()  # no folder made for it


def test_reason_field_of_close_drop_reopen() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "a", "--note", "n")
        lrun(repo, "add", "decision", "dd", "--owner", "user")
        old: str = ev_line("T-9", "old style")  # an entry from an older ledger
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(old)
        assert "reason:" not in lrun(repo, "show", "T-9")[1]
        lrun(repo, "drop", "T-1", "--note", "not needed\nsecond line")
        f: dict[str, Any] = jl(repo)[-1]["f"]
        assert f["reason"] == "not needed\nsecond line", f  # key "reason" in "f"
        assert f["note"] == "n\nnot needed\nsecond line", f  # the note keeps it too
        assert STORE.load(repo)["T-1"].extra["reason"] == "not needed\nsecond line"
        out: str = lrun(repo, "show", "T-1")[1]
        assert "\nreason: not needed\\nsecond line\n" in out, out
        lrun(repo, "reopen", "T-1", "--note", "needed after all")
        assert jl(repo)[-1]["f"]["reason"] == "needed after all"
        lrun(repo, "close", "T-1", "--note", "shipped")  # replaces it
        assert jl(repo)[-1]["f"]["reason"] == "shipped"
        out = lrun(repo, "show", "T-1")[1]
        assert "\nreason: shipped\n" in out, out
        assert out.count("\nreason: ") == 1, out  # one line, the current one
        # set, supersede, import and the status view do not carry it
        lrun(repo, "set", "T-1", "--note", "more")
        lrun(repo, "supersede", "D-1", "new dd", "--owner", "user")
        lrun(repo, "add", "task", "imp", "--imported", "--source", "A:1",
             "--status", "dropped")
        for ev in jl(repo)[-4:]:
            assert "reason" not in ev["f"], ev
        assert "reason" not in (repo / CONST.STATUS_REL).read_text()
        assert STORE.load(repo)["T-1"].extra["reason"] == "shipped"  # set kept it
        assert "reason" not in STORE.load(repo)["D-1"].extra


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
        assert STORE.load(repo)["T-1"].status == "open"
        # the move: receipt (I3), event (I1)
        code, out = lrun(repo, "shelve", "T-1", "--note", "not now: no user need\nmore")
        assert code == 0 and out == (
            "shelved T-1: not now: no user need (no stage)\n"
        ), out
        ev: dict[str, Any] = jl(repo)[-1]
        assert ev["ev"] == "set" and ev["id"] == "T-1" and "kit" in ev, ev
        assert ev["f"] == {
            "status": "shelved",
            "note": "n\nnot now: no user need\nmore",
            "reason": "not now: no user need\nmore",
            "desc": "d",  # DB-89: lrun adds --desc d to an ending command
        }, ev["f"]
        # refs and links only when given
        code, out = lrun(repo, "shelve", "DB-1", "--note", "later", "--ref",
                         "notes/a.md", "--link", "T-2")
        assert code == 0 and out == "shelved DB-1: later (no stage)\n", out
        f: dict[str, Any] = jl(repo)[-1]["f"]
        assert set(f) == {"status", "note", "reason", "refs", "links", "desc"}, f
        assert f["refs"] == ["notes/a.md"] and f["links"] == ["T-2"], f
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
        e: Any = STORE.load(repo)["T-1"]
        assert e.status == "open" and e.extra["reason"] == "wanted again", e
        lrun(repo, "shelve", "T-1", "--note", "again not now")
        code, out = lrun(repo, "drop", "T-1", "--note", "never")
        assert code == 0 and out == "dropped T-1: never (no stage)\n", out
        assert STORE.load(repo)["T-1"].extra["reason"] == "never"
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
        assert "reason" not in STORE.load(repo)["T-3"].extra
        rows: Path = write_rows(
            Path(d), [{"type": "debt", "title": "old", "source": "B:2",
                       "status": "shelved"}]
        )
        code, out = lrun(repo, "import", str(rows))
        assert code == 0 and "shelved 1" in out, out
        assert STORE.load(repo)["DB-2"].status == "shelved"


def test_shelve_views() -> None:  # R4-R6, I2
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")  # S-1
        lrun(repo, "add", "task", "run me", "--note", "n")  # T-1
        lrun(repo, "add", "task", "keep", "--note", "n")  # T-2
        lrun(repo, "add", "task", "for the user", "--note", "n", "--owner", "user")
        lrun(repo, "add", "debt", "flaky timing test on CI")  # DB-1
        lrun(repo, "add", "fetch", "smith2020")  # F-1
        lrun(repo, "add", "deferred", "plot later")  # DF-1
        lrun(repo, "start", "T-1")
        before: str = (repo / CONST.STATUS_REL).read_text()
        assert "## Shelved" not in before and "Open: 7." in before, before
        lrun(repo, "add", "task", "imp", "--imported", "--source", "A:1")  # T-4
        for eid in ("T-1", "T-3", "DB-1", "T-4", "DF-1"):
            assert lrun(repo, "shelve", eid, "--note", "not now")[0] == 0
        st: str = (repo / CONST.STATUS_REL).read_text()
        assert "Open: 3." in st, st  # S-1, T-2, F-1
        sec: dict[str, str] = sections(st)
        assert "## Running" not in sec and "## Needs you" not in sec, st
        assert "T-2" in sec["## Open tasks"] and "T-1" not in st.split("## Shelved")[0]
        assert "tasks: 1 open" in sec["## Stages"], sec["## Stages"]
        heads: list[str] = [ln for ln in st.splitlines() if ln.startswith("## ")]
        assert heads == ["## Stages", "## Open tasks", "## Open fetches",
                         "## Shelved"], heads  # after the last open section
        lines: list[str] = sec["## Shelved"].splitlines()
        want: list[str] = [  # builtin type order, then id number; no reason
            "- T-1 (lead, ", "- T-3 (user, ", "- T-4 (lead, ", "- DF-1 (lead, ",
            "- DB-1 (lead, ",
        ]
        assert len(lines) == 5, lines
        for ln, w in zip(lines, want):
            assert ln.startswith(w) and "not now" not in ln, ln
        assert lines[0].endswith(") run me") and lines[2].endswith(") imp [imported]")
        assert lines[4].endswith(") flaky timing test on CI"), lines
        out: str = lrun(repo, "list")[1]  # R6: hidden, head line counts open only
        assert out.splitlines()[0].startswith("open 3 (running 0)"), out
        assert "shelved" not in out and "T-1" not in out and "DB-1" not in out, out
        out = lrun(repo, "list", "--all")[1]
        rows: list[str] = [ln for ln in out.splitlines() if "shelved" in ln]
        assert len(rows) == 5 and rows[0].startswith("T-3   shelved"), out
        assert out.index("F-1 ") < out.index("T-3 "), out  # after the open rows
        assert lrun(repo, "render")[1] == "wrote pm/STATUS.md (3 open)\n"
        lrun(repo, "reopen", "T-1", "--note", "back")
        assert "T-1" in sections(
            (repo / CONST.STATUS_REL).read_text()
        )["## Open tasks"]


def test_shelve_stage_close() -> None:  # R4, R7, D1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "add", "task", "side", "--note", "n")  # T-1
        lrun(repo, "add", "task", "main", "--note", "n")  # T-2
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and (
            "T-1 open, T-2 open: close, drop, shelve, re-stage (set T-1 --stage "
            "S-<x>) or defer them (add deferred ... --desc T --link T-1, then drop "
            'T-1 --note "deferred as DF-<k>")'
        ) in out, out
        long: str = "x" * 70 + "\nsecond line"
        lrun(repo, "shelve", "T-1", "--note", long)
        lrun(repo, "close", "T-2", "--note", "done")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")  # no block
        assert code == 0 and "closed S-1: sign-off D-1" in out, out
        rec: str = (repo / "pm/stages/01-paper-x/LEDGER.md").read_text()
        assert f"- T-1 task shelved (lead) side -- reason: {'x' * 60}\n" in rec, rec
        assert "## Left open\nnone" in rec, rec  # shelved is not left open
        # D1: stays in the closed stage; reopen needs an open stage, drop does not
        code, out = lrun(repo, "reopen", "T-1", "--note", "again")
        assert code == 1 and out == (
            "error: S-1 is closed (done); an open task cannot go into it: "
            "re-stage it first: set T-1 --stage S-<x>, or reopen its stage with "
            "it: rk reopen S-1 T-1\n"
        ), out
        lrun(repo, "add", "stage", "paper-y", "--open")  # S-2
        code, out = lrun(repo, "set", "T-1", "--stage", "S-2")  # any stage is fine
        assert code == 0 and out == "updated T-1: stage (stage S-2)\n", out
        assert STORE.load(repo)["T-1"].status == "shelved"
        assert lrun(repo, "reopen", "T-1", "--note", "again")[0] == 0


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

        MODEL.os.replace = deny
        try:
            code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        finally:
            MODEL.os.replace = real
        want: str = "pm/stages/01-paper-x/LEDGER.md could not be written: denied"
        assert code == 1 and want in out, out
        assert "rk stage-close S-1" in out, out  # says how to write it again
        assert STORE.load(repo)["S-1"].status == "done"  # the close line is there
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
        assert text == RECORD.render_stage_record(STORE.read_events(repo), "S-1")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "S-1 is done, not open" in out, out  # as before
        assert len(jl(repo)) == n and (folder / "LEDGER.md").read_text() == text


def test_stage_record_of_retitled_imported_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "pm/stages/01-pilot").mkdir(parents=True)
        lrun(repo, "add", "stage", "01-pilot", "--imported", "--source", "A.md:1")
        lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        head: str = "# Ledger of stage S-1 01-pilot (generated)"  # the title at close
        assert (repo / "pm/stages/01-pilot/LEDGER.md").read_text().startswith(head)
        assert lrun(repo, "set", "S-1", "--title", "02-renamed")[0] == 0
        (repo / "pm/stages/02-renamed").mkdir()
        code, out = lrun(repo, "stage-close", "S-1")  # the new folder has no record
        assert code == 0 and "wrote pm/stages/02-renamed/LEDGER.md" in out, out
        new: Path = repo / "pm/stages/02-renamed/LEDGER.md"
        assert new.read_text().startswith(head)  # as of the close, not the new title
        code, out = lrun(repo, "stage-close", "S-1")  # now it has one: plain refusal
        assert code == 1 and "S-1 is done, not open" in out, out
        assert "not a generated record" not in out, out
        new.write_text(head + "\nWindow: stale\n")  # a generated head, old window
        assert lrun(repo, "stage-close", "S-1")[0] == 0  # F5: head as of the close
        assert "stale" not in new.read_text()


# bughunt M1: close, reopen, rename while open, close: the old record (its head
# names the old title) is the stage's own and is rewritten, not refused in a loop
def test_stage_close_after_reopen_and_rename() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "software-alpha", "--open")[0] == 0
        sign_off_close(repo, "S-1")
        assert lrun(repo, "reopen", "S-1", "--note", "more")[0] == 0
        assert lrun(repo, "stage-rename", "S-1", "software-beta")[0] == 0
        rec: Path = repo / "pm/stages/01-software-beta/LEDGER.md"
        old: str = "# Ledger of stage S-1 01-software-alpha (generated)"
        assert rec.read_text().startswith(old + "\n")
        code, out = lrun(repo, "add", "decision", "ok 2", "--owner", "user",
                         "--link", "S-1")
        assert code == 0, out
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-2")
        assert code == 0 and out == (
            "closed S-1: sign-off D-2\nwrote pm/stages/01-software-beta/LEDGER.md\n"
        ), out
        assert rec.read_text().startswith(
            "# Ledger of stage S-1 01-software-beta (generated)\n"
        )
        # another stage's generated head is still not this stage's record
        rec.write_text("# Ledger of stage S-12 01-software-beta (generated)\n")
        code, out = lrun(repo, "stage-close", "S-1")
        assert code == 1 and "not overwritten" in out, out


def test_stage_record_not_over_a_hand_made_file() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = closed_stage_repo(Path(d))
        rec: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
        rec.write_text("my own notes\n")
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "pm/stages/01-paper-x/LEDGER.md is there" in out, out
        assert "not overwritten" in out, out
        assert rec.read_text() == "my own notes\n"
        assert STORE.load(repo)["S-1"].status == "done"  # the close line is written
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


def test_stage_record_odd_folder_names() -> None:
    for title in ("..", "."):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = new_repo(Path(d))
            (repo / "pm/stages").mkdir()
            lrun(repo, "add", "stage", title, "--imported", "--source", "A.md:1")
            lrun(repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1")
            code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
            assert code == 0 and out.endswith(
                f"no LEDGER.md: S-1 has no folder pm/stages/{title}/\n"
            ), out
            found: list[str] = [str(p) for p in Path(d).rglob("LEDGER.md")]
            assert found == [], found  # nothing written above or into pm/stages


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
        st: dict[str, Any] = STORE.load(repo)
        assert st["T-1"].stage == "S-1" and st["T-2"].stage == "", st
        # unit: the check raises the T8 sentence, or returns None
        try:
            core_stage.check_startable(st, st["T-1"])
            raise AssertionError("planned stage accepted")
        except MODEL.LedgerError as err:
            assert str(err) == planned, str(err)
        assert core_stage.check_startable(st, st["T-2"]) is None
        # every type start accepts, exact error, ledger unchanged
        for eid in ("T-1", "DB-1", "F-1", "DF-1"):
            assert refused(repo, "start", eid) == f"error: {planned}\n", eid
        # brief-check: rc 2, nothing started, all or nothing
        raw: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-1\n")
        assert code == 2 and planned in out, out
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-4, T-1\n")
        assert code == 2 and planned in out, out
        assert (repo / CONST.LEDGER_REL).read_bytes() == raw
        assert STORE.load(repo)["T-4"].status == "open"
        # an unstaged task starts as before
        code, out = lrun(repo, "start", "T-2")
        assert code == 0 and out == "started T-2: free\n", out
        # shelved: the same, with its own sentence
        assert lrun(repo, "set", "S-1", "--status", "shelved", "--note", "r")[0] == 0
        for eid in ("T-1", "DB-1"):
            assert refused(repo, "start", eid) == f"error: {shelved}\n", eid
        raw = (repo / CONST.LEDGER_REL).read_bytes()
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-3\n")
        assert code == 2 and shelved in out, out
        assert (repo / CONST.LEDGER_REL).read_bytes() == raw
        st = STORE.load(repo)
        try:
            core_stage.check_startable(st, st["T-3"])
            raise AssertionError("shelved stage accepted")
        except MODEL.LedgerError as err:
            assert str(err) == shelved, str(err)
        # after stage-open everything starts
        assert lrun(repo, "set", "S-1", "--status", "planned")[0] == 0
        assert lrun(repo, "stage-open", "S-1")[0] == 0
        st = STORE.load(repo)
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
        raw = (repo / CONST.LEDGER_REL).read_bytes()
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-1\n")
        assert code == 2 and "stage S-1 is shelved" in out, out
        assert "rk set S-1" not in out and (repo / CONST.LEDGER_REL).read_bytes() == raw


def bullets(text: str) -> list[str]:
    """The `- ` lines of one STATUS.md section (the blank line before the next
    heading belongs to the section text and is dropped)."""
    return [ln for ln in text.splitlines() if ln.startswith("- ")]


# T9 / D-35, lead Q8; red: no `## Planned stages` section
def test_status_md_planned_block() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1, 01
        assert "## Planned stages" not in (repo / CONST.STATUS_REL).read_text()
        plan_stages(repo, "paper-scan", "software-b", "thesis-c")  # S-2 S-3 S-4
        assert lrun(repo, "add", "debt", "needs scan", "--stage", "S-2")[0] == 0
        st: str = (repo / CONST.STATUS_REL).read_text()
        sec: dict[str, str] = sections(st)
        rows: list[str] = bullets(sec["## Planned stages"])
        assert rows == [
            "- ~02 S-2 paper-scan (entries: 1)",
            "- ~03 S-3 software-b (entries: 0)",
            "- ~04 S-4 thesis-c (entries: 0)",
        ], rows
        assert "paper-scan" not in sec["## Stages"], sec["## Stages"]
        assert "Open: 1." in st, st  # S-1; DB-1 in planned S-2 shows planned (D-56)
        # shelved stages leave the block and sit in `## Shelved`, which follows it
        code, out = lrun(repo, "set", "S-3", "--status", "shelved", "--note", "later")
        assert code == 0, out
        # an open debt in S-1 for `## Open debt` (DB-1 shows planned, D-56)
        assert lrun(repo, "add", "debt", "in S-1", "--stage", "S-1")[0] == 0  # DB-2
        st = (repo / CONST.STATUS_REL).read_text()
        sec = sections(st)
        assert [r.split()[2] for r in bullets(sec["## Planned stages"])] == [
            "S-2", "S-4",
        ]
        assert "S-3" in sec["## Shelved"] and "S-3" not in sec["## Planned stages"]
        heads: list[str] = [ln for ln in st.splitlines() if ln.startswith("## ")]
        assert heads.index("## Shelved") == heads.index("## Planned stages") + 1, heads
        assert heads.index("## Open debt") < heads.index("## Planned stages"), heads
        # queue order and forecast follow a move
        assert lrun(repo, "set", "S-4", "--before", "S-2")[0] == 0
        rows = bullets(
            sections((repo / CONST.STATUS_REL).read_text())["## Planned stages"]
        )
        assert [(r.split()[1], r.split()[2]) for r in rows] == [
            ("~02", "S-4"), ("~03", "S-2"),
        ], rows
        # a closed entry no longer counts
        assert lrun(repo, "close", "DB-1", "--note", "done")[0] == 0
        rows = bullets(
            sections((repo / CONST.STATUS_REL).read_text())["## Planned stages"]
        )
        assert rows[1] == "- ~03 S-2 paper-scan (entries: 0)", rows
        # nothing planned: no section
        assert lrun(repo, "set", "S-2", "--status", "dropped", "--note", "x")[0] == 0
        assert lrun(repo, "set", "S-4", "--status", "shelved", "--note", "y")[0] == 0
        st = (repo / CONST.STATUS_REL).read_text()
        assert "## Planned stages" not in st and "## Shelved" in st, st


# T9 / D-35; red: `list --status` unknown (SystemExit 2)
def test_list_status_filter() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1, 01
        plan_stages(repo, "paper-scan", "software-b", "thesis-c")  # S-2 S-3 S-4
        assert lrun(repo, "add", "debt", "d", "--stage", "S-2")[0] == 0  # DB-1
        for title in ("open", "gone", "later"):  # T-1 T-2 T-3, in S-1
            assert lrun(repo, "add", "task", title, "--note", "n")[0] == 0
        assert lrun(repo, "close", "T-2", "--note", "ok")[0] == 0
        assert lrun(repo, "shelve", "T-3", "--note", "later")[0] == 0
        assert lrun(repo, "set", "S-4", "--status", "shelved", "--note", "x")[0] == 0
        assert lrun(repo, "set", "S-3", "--before", "S-2")[0] == 0  # queue: S-3 S-2

        def ids(*argv: str) -> list[str]:
            code, out = lrun(repo, "list", *argv)
            assert code == 0, out
            return [ln.split()[0] for ln in out.splitlines()[1:]]

        code, out = lrun(repo, "list", "--status", "planned")
        lines: list[str] = out.splitlines()
        assert lines[0].startswith("planned 3: "), lines  # R13 (T-82), was open 0
        assert head_counts(lines[0]) == ("planned", 3, {"stage": 2, "debt": 1}), lines
        assert [ln.split()[0] for ln in lines[1:]] == ["S-3", "S-2", "DB-1"], lines
        assert lines[1].split()[:3] == ["S-3", "planned", "lead"], lines
        assert lines[1].endswith("  ~02 software-b (0 entries)"), lines
        assert lines[2].endswith("  ~03 paper-scan (1 entry)"), lines  # DB-1
        assert set(ids("--status", "shelved")) == {"T-3", "S-4"}
        assert "~" not in lrun(repo, "list", "--status", "shelved")[1]
        assert set(ids("--status", "open")) == {"S-1", "T-1"}  # DB-1: planned, D-56
        assert ids("--status", "done") == ["T-2"]
        assert ids("--status", "planned", "--type", "task") == []
        assert lrun_exit(repo, "list", "--status", "bogus") == 2
        # the default list leaves planned stages out of its rows
        assert not {"S-2", "S-3", "S-4"} & set(ids())


# T9 / D-35, plan 3.3, lead Q9; red: `planned_line` missing
def test_list_planned_line() -> None:
    exp: str = "planned 3: ~03 paper-scan, ~04 paper-draft, ~05 paper-review"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert STATUS.planned_line(STORE.load(repo)) == ""
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1, 01
        assert lrun(repo, "add", "stage", "software-y", "--open")[0] == 0  # S-2, 02
        assert "planned" not in lrun(repo, "list")[1]  # none planned: no line
        plan_stages(repo, "paper-scan", "paper-draft", "paper-review")  # S-3 S-4 S-5
        assert STATUS.planned_line(STORE.load(repo)) == exp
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
        assert STATUS.planned_line(STORE.load(repo)) == (
            "planned 4: ~03 paper-scan, ~04 paper-draft, ~05 paper-review, "
            "~01b paper-fu"
        )
        # shelved or dropped stages are not planned
        for sid in ("S-3", "S-4", "S-5"):
            assert lrun(repo, "set", sid, "--status", "shelved", "--note", "x")[0] == 0
        assert lrun(repo, "set", "S-6", "--status", "dropped", "--note", "x")[0] == 0
        assert STATUS.planned_line(STORE.load(repo)) == ""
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


# fix r1, crit1 B1: a failure AFTER the ledger line is written (write_status)
# keeps the folder renamed: ledger and folder both new
def test_stage_open_failure_after_write() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-scan")[0] == 0
        (repo / "pm/stages/P-1-paper-scan/notes/a.md").write_text("a")
        code, out = lrun(
            repo, "add", "debt", "d", "--stage", "S-1",
            "--ref", "pm/stages/P-1-paper-scan/notes/a.md",
        )  # fmt: skip
        assert code == 0, out
        real: Any = STATUS.write_status
        STATUS.write_status = _injected
        try:
            code, out = lrun(repo, "stage-open", "S-1")
        finally:
            STATUS.write_status = real
        # an error nobody expects there: the message must not say "nothing was written"
        assert code == 1 and "rk recent whether it logged" in out, out
        st: Any = STORE.load(repo)
        assert st["S-1"].status == "open" and st["S-1"].title == "01-paper-scan"
        assert st["DB-1"].refs == ["pm/stages/01-paper-scan/notes/a.md"]
        assert (repo / "pm/stages/01-paper-scan/notes/a.md").read_text() == "a"
        assert not (repo / "pm/stages/P-1-paper-scan").exists()


# fix r1, crit1 B1: the same for stage-rename, failure in the ledger's fsync
def test_stage_rename_failure_after_write() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # 01-paper-x
        (repo / "pm/stages/01-paper-x/notes/a.md").write_text("a")
        code, out = lrun(
            repo, "add", "debt", "d", "--owner", "lead",
            "--ref", "pm/stages/01-paper-x/notes/a.md",
        )  # fmt: skip
        assert code == 0, out
        real: Any = os.fsync
        os.fsync = _injected
        try:
            code, out = lrun(repo, "stage-rename", "S-1", "paper-y")
        finally:
            os.fsync = real
        assert code == 0 and out.startswith("renamed S-1"), out  # it is written
        st: Any = STORE.load(repo)
        assert st["S-1"].title == "01-paper-y"
        assert st["DB-1"].refs == ["pm/stages/01-paper-y/notes/a.md"]
        assert (repo / "pm/stages/01-paper-y/notes/a.md").read_text() == "a"
        assert not (repo / "pm/stages/01-paper-x").exists()


# fix r1, crit1 B2: a stage not added planned keeps the 0.2.4 record bytes; an
# imported stage with --date starts its window at that date (st.created)
def test_record_imported_dated_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "pm/stages/07-paper-old").mkdir(parents=True)
        code, out = lrun(
            repo, "add", "stage", "07-paper-old", "--imported",
            "--source", "old.md:1", "--date", "2025-01-01",
        )  # fmt: skip
        assert code == 0, out
        code, out = lrun(
            repo, "add", "decision", "sign-off: 07-paper-old", "--owner", "user",
            "--link", "S-1",
        )  # fmt: skip
        assert code == 0, out
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0, out
        st: Any = STORE.load(repo)["S-1"]
        rec: Path = repo / "pm/stages/07-paper-old/LEDGER.md"
        window: str = (
            f"Window: ledger lines 1 to {st.lines[-1]}, 2025-01-01 to {st.updated}."
        )
        assert window in rec.read_text().split("\n"), rec.read_text()
        before: bytes = rec.read_bytes()
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 1 and "S-1 is done, not open" in out, out
        assert rec.read_bytes() == before


# fix r1, crit1 m1: a queue value that is no number is refused by fold, with
# the line, on every command; nothing is appended
def test_fold_refuses_bad_queue() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a", "software-b")
        good: str = (repo / CONST.LEDGER_REL).read_text()
        for val in ("x", "1/0", True):
            ev: dict[str, Any] = {
                "ts": "2026-11-16T10:00:00+01:00", "who": "hand", "ev": "set",
                "id": "S-2", "f": {"queue": val},
            }
            (repo / CONST.LEDGER_REL).write_text(good + json.dumps(ev) + "\n")
            for argv in (("list",), ("add", "debt", "x"), ("stage-open", "S-1")):
                out: str = refused(repo, *argv)
                assert out.startswith(
                    f"error: {CONST.LEDGER_REL}:3: bad queue {val!r}: want a number "
                    "like 2 or 3/2"
                ), (val, argv, out)
            assert (repo / "pm/stages/P-1-paper-a").is_dir()


# fix r1, crit1 m2: doctor's folder check skips a dropped stage (its P- folder
# goes to pm/waste)
def test_doctor_skips_dropped_stage_folder() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a")
        code, out = lrun(repo, "set", "S-1", "--status", "dropped", "--note", "no")
        assert code == 0, out
        (repo / "pm/waste").mkdir()
        (repo / "pm/stages/P-1-paper-a").rename(repo / "pm/waste/P-1-paper-a")
        code, out = doctor(repo)
        assert "P-1-paper-a" not in out and "S-1" not in out, out


# fix r1, crit1 m4 (D-32: work runs only in an open stage): a dropped stage
# takes no entry; a running entry does not go into a planned or shelved stage
def test_stage_guards_dropped_and_running() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # S-1
        plan_stages(repo, "software-p", "software-q")  # S-2, S-3
        code, out = lrun(repo, "set", "S-3", "--status", "dropped", "--note", "no")
        assert code == 0, out
        out = refused(repo, "add", "debt", "late", "--stage", "S-3")
        assert out == (
            "error: S-3 is dropped and takes no entry: pass --stage with an open "
            "stage\n"
        ), out
        assert lrun(repo, "add", "debt", "d", "--stage", "S-1")[0] == 0  # DB-1
        out = refused(repo, "set", "DB-1", "--stage", "S-3")
        assert out == "error: S-3 is dropped and takes no entry: pick an open stage\n"
        assert lrun(repo, "add", "task", "run", "--note", "n")[0] == 0  # T-1, S-1
        assert lrun(repo, "start", "T-1")[0] == 0
        code, out = lrun(repo, "set", "S-2", "--status", "shelved", "--note", "l")
        assert code == 0, out
        out = refused(repo, "set", "T-1", "--stage", "S-2")
        assert out == (
            "error: S-2 is shelved: a running task cannot go into it (work runs "
            "only in an open stage): close or shelve it first, or open the stage: "
            "rk set S-2 --status planned, then rk stage-open S-2\n"
        ), out
        # an open (not running) entry still moves into a planned or shelved stage
        assert lrun(repo, "set", "DB-1", "--stage", "S-2")[0] == 0
        # start in a planned stage keeps its own text
        assert lrun(repo, "set", "S-2", "--status", "planned")[0] == 0
        assert lrun(repo, "add", "task", "t2", "--note", "n", "--stage", "S-2")[0] == 0
        out = refused(repo, "start", "T-2")
        assert out == "error: stage S-2 is planned: rk stage-open S-2 first\n", out


# fix r1, blind2 (i) and (iii): close / shelve / drop of a planned stage name
# `set --status`; a drop names the P- folder that is left for pm/waste
def test_planned_stage_texts() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-x")
        for cmd in ("close", "shelve", "drop"):
            out: str = refused(repo, cmd, "S-1", "--note", "x")
            assert out == (
                "error: S-1 is a planned stage: use rk set S-1 --status "
                "shelved|dropped --note ...\n"
            ), (cmd, out)
        code, out = lrun(repo, "set", "S-1", "--status", "dropped", "--note", "no")
        assert code == 0 and out.splitlines()[1:] == [
            "folder pm/stages/P-1-paper-x/ is left: move it to pm/waste"
        ], out
        assert (repo / "pm/stages/P-1-paper-x").is_dir()  # the waste step is later


# fix r2, crit1 N1: imported history loads as it was (as 0.2.4): the m4 guards
# (dropped stage takes no entry, no running entry in a planned or shelved stage)
# do not apply to import rows and --imported adds
def test_import_keeps_history_past_m4_guards() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, [
            {"type": "stage", "title": "03-paper-old", "source": "L:1",
             "status": "dropped"},
            {"type": "task", "title": "t", "source": "L:2", "status": "done",
             "stage": "03"},
            {"type": "stage", "title": "04-paper-later", "source": "L:3",
             "status": "shelved"},
            {"type": "task", "title": "r", "source": "L:4", "status": "running",
             "stage": "04"},
        ])
        code, out = lrun(repo, "import", str(rows))
        assert code == 0, out
        st: Any = STORE.load(repo)
        assert st["T-1"].stage == "S-1" and st["S-1"].status == "dropped"
        assert st["T-2"].stage == "S-2" and st["T-2"].status == "running"
        code, out = lrun(
            repo, "add", "debt", "old", "--imported", "--source", "L:5",
            "--stage", "S-1",
        )  # fmt: skip
        assert code == 0, out
        assert STORE.load(repo)["DB-1"].stage == "S-1"
        # not imported: the guard holds
        out = refused(repo, "add", "debt", "new", "--stage", "S-1")
        assert out.startswith("error: S-1 is dropped and takes no entry"), out


# ---- staged (spec-staged-status, D-49 to D-51) --------------------------------


def work_repo(root: Path) -> Path:
    """Open stage S-1 (01-paper-x), T-1 running, DB-1 open, both in S-1."""
    repo: Path = new_repo(root)
    assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0
    add_bare(repo, "task", "run")  # DB-106: bare, as an old ledger's
    assert lrun(repo, "start", "T-1")[0] == 0
    add_bare(repo, "debt", "fix it", note="")
    return repo


# spec table rows open/running -> staged; several ids, one write; the refusals
def test_staged_command() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))
        (repo / "notes.md").write_text("x")
        out: str = refused(repo, "staged", "DB-1")
        assert out == (
            "error: staged needs --note TEXT: where the work sits (branch, commits, "
            "report); it is added as a new line of the note and stored as the "
            "entry's reason\n"
        ), out
        for i in ("T-1", "DB-1"):  # one --desc cannot go to two entries
            assert lrun(repo, "set", i, "--desc", "d")[0] == 0
        n: int = len(jl(repo))
        code, out = lrun_raw(
            repo, "staged", "T-1", "DB-1", "--note", "on w1 at abc1234",
            "--ref", "notes.md",
        )  # fmt: skip
        assert code == 0 and out == (
            "staged T-1: on w1 at abc1234 (stage S-1)\n"
            "staged DB-1: on w1 at abc1234 (stage S-1)\n"
        ), out
        assert len(jl(repo)) == n + 2
        st: Any = STORE.load(repo)
        for i in ("T-1", "DB-1"):
            assert st[i].status == "staged" and st[i].extra["reason"] == (
                "on w1 at abc1234"
            ), i
            assert st[i].note.endswith("on w1 at abc1234") and "notes.md" in st[i].refs
        # not again, not a stage, not a decision, not done; the whole call refused
        assert lrun(repo, "add", "decision", "use x", "--owner", "user")[0] == 0
        assert lrun(repo, "add", "debt", "other", "--desc", "o")[0] == 0  # DB-2, open
        for argv, want in (
            (("DB-2", "DB-1"), "cannot stage DB-1: it is staged"),
            (("S-1",), "S-1 is a stage: a stage closes with stage-close"),
            (("D-1",), "D-1 is a decision: decisions are in force when logged"),
        ):
            out = refused(repo, "staged", *argv, "--note", "x")
            assert out == f"error: {want}\n", (argv, out)
        assert STORE.load(repo)["DB-2"].status == "open"
        # one way in: not by set, not by add
        out = refused(repo, "set", "DB-2", "--status", "staged")
        assert out.startswith("error: --status staged: set gives a status"), out
        out = refused(repo, "add", "debt", "y", "--status", "staged")
        assert out == (
            "error: --status staged: an entry is staged by rk staged ID --note "
            "TEXT --desc TEXT, no add sets it\n"
        ), out


# spec table rows staged -> done (close), -> running (start, brief-check),
# -> open (reopen)
def test_staged_ways_out() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))
        assert lrun(repo, "add", "task", "two", "--note", "n")[0] == 0  # T-2
        assert lrun(repo, "staged", "T-1", "T-2", "DB-1", "--note", "w1")[0] == 0
        code, out = lrun(repo, "close", "DB-1", "--note", "landed on dev")
        assert code == 0 and out == "closed DB-1: landed on dev (stage S-1)\n", out
        code, out = lrun(repo, "start", "T-1")
        assert code == 0 and out == "started T-1: run\n", out
        assert STORE.load(repo)["T-1"].status == "running"
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-2\n")
        assert code == 0 and out.startswith("started T-2: two\nnote: T-2 "), out
        assert lrun(repo, "staged", "T-2", "--note", "w1 again")[0] == 0
        code, out = lrun(repo, "reopen", "T-2", "--note", "not done after all")
        assert code == 0 and out.startswith("reopened T-2: not done after all"), out
        assert STORE.load(repo)["T-2"].status == "open"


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
        st: Any = STORE.load(repo)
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
        st: dict[str, Entry] = STORE.load(repo)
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


# DB-285: rk start takes several ids as close does: all or nothing, one receipt each
def test_start_takes_several_ids() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for t in ("a", "b", "c", "d"):  # T-1 .. T-4
            assert lrun(repo, "add", "task", t, "--note", "n")[0] == 0
        assert lrun(repo, "drop", "T-4", "--note", "x")[0] == 0
        before: list[Any] = jl(repo)
        out: str = raw_refused(repo, "start", "T-1", "X-9", "T-4")
        assert out == (
            "error: no such entry X-9\nerror: T-4 is dropped: use reopen first\n"
        ), out
        for opt, val in (("--desc", "one text"), ("--branch", "t/x")):
            out = raw_refused(repo, "start", "T-1", "T-2", opt, val)
            assert out.startswith(f"error: {opt} ") and out.count("\n") == 1, out
            assert "run the command once per ID" in out, out
        assert jl(repo) == before, "a refused call writes nothing"
        assert lrun(repo, "start", "T-2")[0] == 0
        code, out, err = raw_err(
            repo, "start", "T-1", "T-2", "T-3", "T-1", "--owner", "sr1")
        assert (code, out) == (
            0, "started T-1: a\nT-2 already running; owner stays lead (rk set T-2 "
            "--owner sr1 changes it)\nstarted T-3: c\n"), out
        assert lrun(repo, "start", "T-1", "--owner", "sr1")[1] == (
            "T-1 already running\n")  # the owner it has: nothing to say
        assert err.count("note: running ends with") == 1, err
        state: dict[str, Any] = STORE.load(repo)
        assert [state[i].status for i in ("T-1", "T-2", "T-3")] == ["running"] * 3
        assert state["T-1"].owner == state["T-3"].owner == "sr1"
        assert state["T-2"].owner == "lead"


def test_start_refuses_an_empty_owner_as_set_does() -> None:
    """An empty name is a slip in a script: said, not passed over."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "task", "a", "--note", "n")[0] == 0
        before: list[Any] = jl(repo)
        want: str = raw_refused(repo, "set", "T-1", "--owner", "")
        assert want.startswith("error: --owner ''"), want
        assert raw_refused(repo, "start", "T-1", "--owner", "") == want
        assert jl(repo) == before, "a refused call writes nothing"


def test_a_refused_type_stands_without_an_article() -> None:
    """The type is a word of the project too, so no article fits all: "a event"."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        assert lrun(repo, "add", "event", "x")[0] == 0
        code, out = lrun(repo, "stage-open", "E-1")
        assert (code, out) == (1, "error: E-1 is of type event, not a stage\n")
        code, out = td(repo, "E-1")
        assert code == 1, out
        assert "E-1 is of type event: teardown takes task ids" in out, out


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
        assert [STORE.load(repo)[i].status for i in ("T-1", "DB-1")] == ["done"] * 2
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
        st: Any = STORE.load(repo)
        assert (st["DB-3"].desc, st["DB-1"].desc) == ("Shared.", "own DB-1")
        assert len(jl(repo)) == n + 2
        code, out, err = raw_err(  # the same text again: no note
            repo, "drop", "DB-3", "DB-4", "--note", "gone", "--desc", "Shared."
        )
        assert code == 0 and err == "" and out == (
            "dropped DB-3: gone (stage S-1)\ndropped DB-4: gone (stage S-1)\n"
        ), (out, err)
        assert len(jl(repo)) == n + 4
        st = STORE.load(repo)
        assert [st[i].status for i in ("DB-3", "DB-4")] == ["dropped"] * 2
        assert st["DB-4"].desc == "Shared."
        # one id: --desc replaces as before
        assert lrun_raw(repo, "drop", "DB-1", "--note", "x", "--desc", "New.")[0] == 0
        assert STORE.load(repo)["DB-1"].desc == "New."
        # shared --ref and --link reach every entry
        (repo / "notes.md").write_text("x")
        assert lrun(repo, "add", "debt", "d6", "--desc", "six")[0] == 0  # DB-6
        code, out = lrun_raw(
            repo, "shelve", "DB-5", "DB-6", "--note", "n", "--desc", "Five.",
            "--ref", "notes.md", "--link", "T-1",
        )  # fmt: skip
        assert code == 0, out
        st = STORE.load(repo)
        for i in ("DB-5", "DB-6"):
            assert st[i].refs == ["notes.md"] and st[i].links == ["T-1"], st[i]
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
        state: dict[str, Entry] = STORE.load(repo)
        keys: set[str] = {f.name for f in dataclasses.fields(MODEL.Entry)} | {"shown"}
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


# DB-104: an unknown id does not hide the refusals of the known ones
def test_multi_id_unknown_and_refused_together() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))  # S-1, T-1 running, DB-1 open
        assert lrun(repo, "add", "debt", "d2", "--desc", "two")[0] == 0  # DB-2
        assert lrun(repo, "close", "DB-2", "--note", "n")[0] == 0
        out: str = raw_refused(repo, "close", "DB-2", "X-9", "--note", "n")
        assert out == (
            "error: no such entry X-9\nerror: cannot close DB-2: it is done\n"
        ), out
        out = raw_refused(repo, "close", "X-9", "DB-2", "--note", "n")  # any order
        assert "cannot close DB-2: it is done" in out and "X-9" in out, out
        assert lrun(repo, "set", "DB-1", "--desc", "one")[0] == 0
        out = raw_refused(repo, "drop", "T-99", "DB-2", "DB-1", "--note", "n")
        assert out == (
            "error: no such entry T-99\nerror: cannot drop DB-2: it is done\n"
        ), out
        # set: the same, for a refusal of one entry (a dropped stage takes no entry)
        assert lrun(repo, "add", "stage", "paper-y")[0] == 0  # S-2, planned
        assert lrun(repo, "set", "S-2", "--status", "dropped", "--note", "x")[0] == 0
        out = raw_refused(repo, "set", "DB-1", "X-9", "--stage", "S-2")
        assert out == (
            "error: no such entry X-9\n"
            "error: DB-1: S-2 is dropped and takes no entry: pick an open stage\n"
        ), out
        # one unknown id alone: as before, no prefix
        assert raw_refused(repo, "close", "X-9", "--note", "n") == (
            "error: no such entry X-9\n"
        )


# DB-102: staged and land list every bad id, as close and set do
def test_staged_land_list_every_bad_id() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))  # S-1, T-1 running, DB-1 open
        assert lrun(repo, "add", "debt", "d2", "--desc", "two")[0] == 0  # DB-2
        assert lrun(repo, "close", "DB-2", "--note", "n")[0] == 0
        assert lrun(
            repo, "add", "decision", "dd", "--owner", "user", "--desc", "d"
        )[0] == 0
        for i in ("T-1", "DB-1"):
            assert lrun(repo, "set", i, "--desc", "own " + i)[0] == 0
        out: str = raw_refused(
            repo, "staged", "T-1", "X-9", "DB-2", "D-1", "T-99", "--note", "n"
        )
        assert out == (
            "error: no such entry X-9\nerror: no such entry T-99\n"
            "error: cannot stage DB-2: it is done\n"
            "error: D-1 is a decision: decisions are in force when logged\n"
        ), out
        out = raw_refused(repo, "land", "T-1", "DB-1", "X-9", "--note", "n")
        assert out == (
            "error: no such entry X-9\n"
            "error: cannot land T-1: it is running, not staged\n"
            "error: cannot land DB-1: it is open, not staged\n"
        ), out
        # one bad id alone: one line as before; good ids still go in one write
        assert raw_refused(repo, "staged", "X-9", "--note", "n") == (
            "error: no such entry X-9\n"
        )
        code, out = lrun_raw(repo, "staged", "T-1", "DB-1", "--note", "n")
        assert code == 0 and out == (
            "staged T-1: n (stage S-1)\nstaged DB-1: n (stage S-1)\n"
        ), out


# DB-103 m5: the "<ID>: " prefix is decided by the whole id, not a substring
def test_all_or_none_prefix_whole_id() -> None:
    def one(x: str) -> str:
        raise MODEL.LedgerError("cannot do T-10: no")  # names only T-10

    try:
        INPUTS.all_or_none(["T-1", "T-10"], one)
    except MODEL.LedgerError as err:
        assert str(err) == "T-1: cannot do T-10: no\nerror: cannot do T-10: no", err
    else:
        raise AssertionError("no refusal")


# DB-103 m3: a multi-id close warns about each unmerged branch, a refused call not
def test_multi_id_close_branch_warnings() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))  # T-1 (open), branch t/T-1: 2 commits
        for t in ("u", "v"):  # T-2, T-3
            assert lrun(repo, "add", "task", t, "--note", "n")[0] == 0
        for i in ("T-2", "T-3"):
            git(repo, "branch", f"t/{i}", "t/T-1")
            assert lrun(repo, "set", i, "--desc", "own " + i)[0] == 0
        # refused (X-9): nothing written, no warning
        code, out, err = raw_err(repo, "close", "T-2", "T-3", "X-9", "--note", "n")
        assert code == 1 and err == "", (out, err)
        code, out, err = raw_err(repo, "close", "T-2", "T-3", "--note", "n")
        assert code == 0, (out, err)
        assert out == (
            "closed T-2: n (stage S-1) (done, not checked)\n"
            "closed T-3: n (stage S-1) (done, not checked)\n"
        ), out
        warns: list[str] = [x for x in err.splitlines() if x.startswith("warning: ")]
        assert [w.split()[2] for w in warns] == ["t/T-2", "t/T-3"], err


# DB-103 m4: a task and its closed stage, reopened in one call
def test_reopen_stage_and_its_task_together() -> None:
    for order in (("S-1", "T-1"), ("T-1", "S-1")):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = new_repo(Path(d))
            assert lrun(
                repo, "add", "stage", "01-software-old", "--imported",
                "--status", "done", "--source", "old.md:1", "--owner", "lead",
                "--note", "n",
            )[0] == 0  # S-1
            (repo / "pm/stages/01-software-old").mkdir(parents=True)
            assert lrun(
                repo, "add", "task", "old", "--imported", "--status", "done",
                "--stage", "S-1", "--source", "old.md:2", "--owner", "lead",
                "--note", "n",
            )[0] == 0  # T-1
            # the task alone is refused, with its hints (blind6 F3: both ways)
            out: str = raw_refused(repo, "reopen", "T-1", "--note", "again")
            assert "re-stage it first: set T-1 --stage S-<x>" in out, out
            assert "or reopen its stage with it: rk reopen S-1 T-1" in out, out
            code, out = lrun_raw(repo, "reopen", *order, "--note", "again")
            assert code == 0, out
            st: Any = STORE.load(repo)
            assert (st["S-1"].status, st["T-1"].status) == ("open", "open"), out


# DB-92 (S-6 W1): set takes several ids; shared options only
def test_multi_id_set() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))  # S-1 01-paper-x, T-1, D-1
        (repo / "notes.md").write_text("x")
        # per-entry options refuse several ids, one line per option
        for argv in (
            ("--label", "01/W9"), ("--title", "t"), ("--note-replace", "x"),
            ("--ref-drop", "notes.md"), ("--status", "planned"),
            ("--before", "S-1"), ("--after", "S-1"),
        ):
            out: str = raw_refused(repo, "set", "T-1", "D-1", *argv)
            assert out == (
                f"error: {argv[0]} sets one entry: give one ID, and run the command "
                "once per ID\n"
            ), out
        out = raw_refused(repo, "set", "T-1", "D-1", "--desc", "d")
        assert out == (
            "error: --desc describes one entry: give one ID, and run the command "
            "once per ID\n"
        ), out
        out = raw_refused(repo, "set", "T-1", "D-1", "--title", "t", "--label", "01/W9")
        assert out == (
            "error: --label sets one entry: give one ID, and run the command once "
            "per ID\nerror: --title sets one entry: give one ID, and run the command "
            "once per ID\n"
        ), out
        assert lrun_raw(repo, "set", "T-1", "T-1", "--title", "one")[0] == 0  # dup
        # shared options: one receipt line per entry
        n: int = len(jl(repo))
        code, out = lrun_raw(
            repo, "set", "T-1", "D-1", "--owner", "user", "--note", "n",
            "--ref", "notes.md", "--link", "S-1",
        )  # fmt: skip
        assert code == 0 and out == (
            "updated T-1: owner, note, links, refs (stage S-1)\n"
            "updated D-1: owner, note, links, refs (stage S-1)\n"
        ), out
        assert len(jl(repo)) == n + 2
        out = raw_refused(repo, "set", "T-1", "T-99", "D-99", "--note", "n")
        assert out == "error: no such entry T-99\nerror: no such entry D-99\n", out
        for argv, want in (  # a bad shared value is one line, not one per id
            (("--stage", "S-99"), "no stage 'S-99'"),
            (("--link", "X-9"), "--link X-9: no such entry X-9"),
        ):
            out = raw_refused(repo, "set", "T-1", "D-1", *argv)
            assert out == f"error: {want}\n", out
        # --stage backfill: debts go into a closed stage, an open task cannot
        lrun(repo, "close", "T-1", "--note", "ok")
        assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
        assert lrun(repo, "add", "stage", "software-z", "--open")[0] == 0  # S-2
        for t in ("a", "b", "c"):  # DB-1 .. DB-3, in S-2
            assert lrun(repo, "add", "debt", t)[0] == 0
        assert lrun(repo, "add", "task", "t2", "--note", "n")[0] == 0  # T-2
        n = len(jl(repo))
        code, out = lrun_raw(repo, "set", "DB-1", "DB-2", "--stage", "S-1")
        assert code == 0 and out == (
            "updated DB-1: stage (stage S-1)\nupdated DB-2: stage (stage S-1)\n"
        ), out
        assert len(jl(repo)) == n + 2
        out = raw_refused(repo, "set", "DB-3", "T-2", "--stage", "S-1")
        assert out == (
            "error: T-2: S-1 is closed (done); an open task cannot go into it: "
            "pick an open stage\n"
        ), out
        assert STORE.load(repo)["DB-3"].stage == "S-2"
        # an entry already there: unchanged, no event; the others write
        n = len(jl(repo))
        code, out = lrun_raw(repo, "set", "DB-1", "DB-3", "--stage", "S-1")
        assert code == 0 and out == (
            "unchanged DB-1 (stage S-1)\nupdated DB-3: stage (stage S-1)\n"
        ), out
        assert len(jl(repo)) == n + 1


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
        ev: dict[str, Any] = MODEL.make_event("hand", "set", "T-1", {"stage": "S-2"})
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(json.dumps(ev) + "\n")
        assert lrun(repo, "close", "DB-2", "--note", "x")[0] == 0
        out = refused(repo, "set", "S-2", "--status", "dropped", "--note", "no")
        assert out.startswith(  # R20 (T-82)
            "error: cannot drop S-2: entries of it are not closed: T-1;"
        ), out


# spec Display: list head line, --status staged, STATUS.md block
def test_staged_display() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = work_repo(Path(d))
        before: str = lrun(repo, "list")[1]
        assert before.splitlines()[0] == "open 3 (running 1): task 1, debt 1, stage 1"
        assert "Staged" not in (repo / CONST.STATUS_REL).read_text()
        assert lrun(repo, "add", "debt", "mine", "--owner", "user")[0] == 0  # DB-2
        assert lrun(repo, "staged", "DB-1", "DB-2", "--note", "w1 at abc")[0] == 0
        lines: list[str] = lrun(repo, "list")[1].splitlines()
        assert lines[0] == "open 4 (running 1, staged 2): task 1, debt 2, stage 1"
        assert any(ln.startswith("DB-1  staged ") for ln in lines), lines
        lines = lrun(repo, "list", "--status", "staged")[1].splitlines()
        assert [ln.split()[0] for ln in lines[1:]] == ["DB-2", "DB-1"], lines
        sec: dict[str, str] = sections((repo / CONST.STATUS_REL).read_text())
        block: str = sec["## Staged (done, not landed)"]
        assert "DB-1" in block and "fix it" in block and "w1 at abc" in block, block
        assert "DB-2" in block and "DB-2" not in sec.get("## Needs you", "")
        assert "DB-1" not in sec.get("## Open debt", ""), sec
        st: str = (repo / CONST.STATUS_REL).read_text()
        assert st.index("## Staged") < st.index("## Running"), st


# spec "Done when" 4: the probe
def test_staged_probe() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "debt", "dB-29 style fix")[0] == 0
        code, out = lrun(repo, "staged", "DB-1", "--note", "on w1-planned-stages")
        assert code == 0 and out == "staged DB-1: on w1-planned-stages (no stage)\n"
        out = lrun(repo, "list")[1]
        assert out.splitlines()[0] == "open 1 (running 0, staged 1): debt 1", out
        assert "DB-1  staged " in out, out
        out = refused(repo, "land", "--note", "merged to dev")  # D-240: no stage
        assert out.endswith("staged: no stage: DB-1; name them (rk land ID... "
                            "--note T) or pass --stage S-<n>\n"), out
        code, out = lrun(repo, "land", "DB-1", "--note", "merged to dev")
        assert code == 0 and out == "landed DB-1: merged to dev (no stage)\n", out
        assert STORE.load(repo)["DB-1"].status == "done"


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


# D-56: the rule, owned by one function
def test_shown_status_rule() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = shown_repo(Path(d))
        st: dict[str, Any] = STORE.load(repo)
        shown: Any = STATUS.shown_status
        assert [shown(st, st[i]) for i in ("DB-1", "T-1", "DB-2", "DB-3")] == [
            "planned", "planned", "planned", "open"
        ]
        assert [shown(st, st[i]) for i in ("S-1", "S-2")] == ["open", "planned"]
        assert lrun(repo, "set", "S-2", "--status", "shelved", "--note", "l")[0] == 0
        assert lrun(repo, "close", "DB-2", "--note", "x")[0] == 0
        st = STORE.load(repo)
        assert shown(st, st["DB-1"]) == "shelved" and st["DB-1"].status == "open"
        assert shown(st, st["DB-2"]) == "done"  # only stored open inherits
        assert lrun(repo, "start", "DB-3")[0] == 0
        st = STORE.load(repo)
        assert shown(st, st["DB-3"]) == "running"
        assert lrun(repo, "stage-open", "S-3")[0] == 0  # turns open by itself
        st = STORE.load(repo)
        assert shown(st, st["T-1"]) == "open" and st["S-3"].title == "02-paper-c"


# D-56: rk list: out of the open list and counts; planned line counts; filters
def test_list_shown_status() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = shown_repo(Path(d))
        lines: list[str] = lrun(repo, "list")[1].splitlines()
        assert lines[:2] == [
            "open 2 (running 0): debt 1, stage 1",
            "planned 3: ~02 paper-c (2 entries), ~03 paper-b (1), ~01b paper-d",
        ], lines
        assert [ln.split()[0] for ln in lines[2:]] == ["S-1", "DB-3"], lines
        lines = lrun(repo, "list", "--status", "planned")[1].splitlines()
        assert [ln.split()[:2] for ln in lines[1:]] == [
            ["S-3", "planned"], ["T-1", "planned"], ["DB-2", "planned"],
            ["S-2", "planned"], ["DB-1", "planned"], ["S-4", "planned"],
        ], lines
        lines = lrun(repo, "list", "--status", "open")[1].splitlines()
        assert [ln.split()[0] for ln in lines[1:]] == ["S-1", "DB-3"], lines
        lines = lrun(repo, "list", "--stage", "S-2")[1].splitlines()
        assert [ln.split()[:2] for ln in lines[1:]] == [["DB-1", "planned"]], lines
        assert lrun(repo, "set", "S-2", "--status", "shelved", "--note", "l")[0] == 0
        lines = lrun(repo, "list", "--status", "shelved")[1].splitlines()
        assert [ln.split()[:2] for ln in lines[1:]] == [
            ["S-2", "shelved"], ["DB-1", "shelved"]
        ], lines
        lines = lrun(repo, "list")[1].splitlines()
        assert lines[1] == "planned 2: ~02 paper-c (2 entries), ~01b paper-d", lines


# D-56: STATUS.md: out of the open list, "Open: N" and "Needs you"; the planned
# block keeps its count
def test_status_md_shown_status() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = shown_repo(Path(d))
        code, out = lrun(
            repo, "add", "debt", "ask", "--owner", "user", "--stage", "S-2"
        )
        assert code == 0, out  # DB-4
        text: str = (repo / CONST.STATUS_REL).read_text()
        assert "Open: 2." in text.splitlines()[2], text
        sec: dict[str, str] = sections(text)
        assert "DB-3" in sec["## Open debt"] and "DB-1" not in sec["## Open debt"]
        assert "DB-4" not in sec.get("## Needs you", ""), sec
        assert "T-1" not in sec.get("## Open tasks", ""), sec
        assert "S-2 paper-b (entries: 2)" in sec["## Planned stages"], sec
        code, out = lrun(repo, "render")
        assert code == 0 and out == f"wrote {CONST.STATUS_REL} (2 open)\n", out


# D-56: rk show adds one line when the shown status differs
def test_show_shown_status() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = shown_repo(Path(d))
        out: str = lrun(repo, "show", "DB-1")[1]
        lines: list[str] = out.splitlines()
        i: int = lines.index("status: open")
        assert lines[i + 1] == "shown: planned (stage S-2 is planned)", lines
        out = lrun(repo, "show", "DB-3")[1]
        assert "shown:" not in out, out


# D-56, known for 0.2.4 ledgers: open entries of an imported shelved stage
def test_shown_status_imported_shelved_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out = lrun(
            repo, "add", "stage", "07-paper-old", "--imported", "--status",
            "shelved", "--source", "old.md:1",
        )  # fmt: skip
        assert code == 0, out
        assert lrun(repo, "add", "debt", "old one", "--stage", "S-1")[0] == 0
        st: dict[str, Any] = STORE.load(repo)
        assert STATUS.shown_status(st, st["DB-1"]) == "shelved"
        lines: list[str] = lrun(repo, "list")[1].splitlines()
        assert lines == ["open 0 (running 0)"], lines
        sec: dict[str, str] = sections((repo / CONST.STATUS_REL).read_text())
        assert "- DB-1 (" in sec["## Shelved"], sec  # blind7 F1: not lost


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
NO_BINARY: str = "git: no git binary; git checks skipped"
NOT_A_REPO: str = "git: not a git repo; git checks skipped"
BROKEN_CONFIGS: list[tuple[str, str]] = [  # (file text, <what> of I2)
    ("[1]\n", "not a JSON object"),
    ("{torn", "not a JSON object"),
    ('{"pm": "x"}', '"pm" must be "local" or "tracked"'),
    ('{"pm": 1}', '"pm" must be "local" or "tracked"'),
]


def make_local(repo: Path, text: str = '{"pm": "local"}\n') -> None:
    """Write pm/config.json (default: the local declaration)."""
    (repo / "pm/config.json").write_text(text)


def fake_git_log(root: Path) -> tuple[Path, Path]:
    """A git on PATH that logs its arguments and stdin and does nothing else:
    (the bin folder, the argument log: one line per call, `-C DIR ARGS`)."""
    fakebin: Path = root / "fakebin"
    fakebin.mkdir()
    log: Path = root / "git-args"
    stand.stand_in(
        fakebin / "git",
        f'#!/bin/sh\necho "$*" >> "{log}"\ncat >> "{root / "git-stdin"}"\nexit 0\n',
    )
    log.write_text("")
    return fakebin, log


def git_calls(log: Path) -> list[str]:
    """The logged calls without `-C DIR`: `ls-files -- pm/ledger.jsonl`, ..."""
    return [ln.split(" ", 2)[2] for ln in log.read_text().splitlines()]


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


# I2: the one reader of pm/config.json
def test_local_read_config() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        cfg: Path = repo / "pm/config.json"
        before: dict[str, bytes | None] = snapshot(Path(d))
        assert RULES.read_config(repo) == {"pm": "tracked"}  # no file
        assert snapshot(Path(d)) == before  # read-only
        good: list[tuple[str, dict[str, object]]] = [
            ('{"pm": "local"}', {"pm": "local"}),
            ('{"pm": "tracked"}\n', {"pm": "tracked"}),
            ("{}", {"pm": "tracked"}),  # no key = tracked
            ('{"x": [1, 2]}', {"x": [1, 2], "pm": "tracked"}),
            ('{"x": 1, "pm": "local"}', {"x": 1, "pm": "local"}),
        ]
        for text, want in good:
            cfg.write_text(text)
            assert RULES.read_config(repo) == want, (text, RULES.read_config(repo))
        bad: list[tuple[str, str]] = [
            *BROKEN_CONFIGS, ("null", "not a JSON object"), ("", "not a JSON object"),
        ]
        for text, what in bad:
            cfg.write_text(text)
            try:
                RULES.read_config(repo)
            except MODEL.LedgerError as e:
                assert str(e) == f"pm/config.json: {what}", (text, str(e))
            else:
                raise AssertionError(f"read_config accepted {text!r}")
        cfg.write_bytes(b"\xff\xfe{}")  # not UTF-8: same text
        for shape in ("bytes", "folder"):  # unreadable: same text
            if shape == "folder":
                cfg.unlink()
                cfg.mkdir()
            try:
                RULES.read_config(repo)
            except MODEL.LedgerError as e:
                assert str(e) == "pm/config.json: not a JSON object", (shape, str(e))
            else:
                raise AssertionError(f"read_config accepted {shape}")


# I3: the read-only git helpers rk.py uses (rk.py itself holds no subprocess)
def test_local_git_helpers() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        repo: Path = new_repo(root)
        plain: Path = root / "plain"
        plain.mkdir()
        with env(**GIT_ENV):
            assert GIT.git_exclude_file(plain) is None  # in no git repo
            assert GIT.git_tracked(plain, "pm/") is False
            git(repo, "init", "-q")
            got: Path | None = GIT.git_exclude_file(repo)
            assert got is not None and got.is_absolute(), got
            assert got.resolve() == (repo / ".git/info/exclude").resolve(), got
            (repo / "pm/x.md").write_text("x")
            assert GIT.git_tracked(repo, "pm/") is False  # untracked: no
            git(repo, "add", "pm/x.md")
            assert GIT.git_tracked(repo, "pm/") is True
            assert GIT.git_tracked(repo, "pm/x.md") is True
            assert GIT.git_tracked(repo, "other/") is False
            with env(PATH=str(root / "nobin")):  # git cannot run
                assert GIT.git_exclude_file(repo) is None
                assert GIT.git_tracked(repo, "pm/") is False


# I3 (addendum v2): the path of the repo folder below the git top level
def test_local_git_prefix() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        top: Path = root / "top"
        (top / "sub/deep").mkdir(parents=True)
        plain: Path = root / "plain"
        plain.mkdir()
        with env(**GIT_ENV):
            assert GIT.git_prefix(plain) is None  # in no git repo
            git(top, "init", "-q")
            assert GIT.git_prefix(top) == ""  # the top level: empty, no slash
            assert GIT.git_prefix(top / "sub") == "sub/"
            assert GIT.git_prefix(top / "sub/deep") == "sub/deep/"
            with env(PATH=str(root / "nobin")):  # git cannot run
                assert GIT.git_prefix(top / "sub") is None


# R3: rk.py never parses the config itself (and holds no subprocess: the
# existing test_no_git_call)
def test_local_rk_py_does_not_parse_config() -> None:
    assert not any("json.load" in p.read_text() for p in (RK_PY, *KIT_PY))


# R5: the notice is output line 1; a clean local repo prints it and the count
def test_local_doctor_notice_and_count() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        commit_all(repo)
        assert doctor(repo)[1] == "doctor: no findings\n"  # tracked: no notice
        make_local(repo)
        code, out = doctor(repo)
        assert code == 0 and out == f"{LOCAL_NOTICE}\ndoctor: no findings\n", out
        code, out = doctor(repo, "--stage", "S-1")
        assert code == 0, out
        assert out == f"{LOCAL_NOTICE}\ndoctor S-1: no findings\n", out


# R5: no git binary, not a repo: notice line 1, the 0.2.5 `git:` line is line 2
def test_local_doctor_notice_before_git_line() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        make_local(repo)
        code, out = doctor(repo)
        assert code == 0, out
        assert out.splitlines()[:2] == [LOCAL_NOTICE, NOT_A_REPO], out
        with env(PATH=str(Path(d) / "nobin")):
            out = doctor(repo)[1]
        assert out.splitlines()[:2] == [LOCAL_NOTICE, NO_BINARY], out
        out = doctor(repo, "--stage", "S-1")[1]
        assert out.splitlines()[:2] == [LOCAL_NOTICE, NOT_A_REPO], out


# R5 table row "ledger not append-only against HEAD": not run
def test_local_doctor_skips_ledger_against_head() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        commit_all(repo)
        lrun(repo, "add", "task", "u", "--note", "n")
        path: Path = repo / CONST.LEDGER_REL
        lines: list[str] = path.read_text().splitlines(keepends=True)
        path.write_text(lines[0] + lines[2] + lines[1] + "".join(lines[3:]))
        code, out = doctor(repo)  # tracked: the 0.2.5 finding
        assert code == 1 and group(out, CHECKS.G_HEAD) != [], out
        make_local(repo)
        code, out = doctor(repo)
        assert out.splitlines()[0] == LOCAL_NOTICE, out
        assert group(out, CHECKS.G_HEAD) == [] and "append-only" not in out, out
        assert code == 0, out


# R5 table row "done stage not in HEAD": not run
def test_local_doctor_skips_done_stage_not_in_head() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = done_uncommitted(Path(d))
        code, out = doctor(repo)  # tracked: the 0.2.5 finding
        assert code == 0 and group(out, CHECKS.G_UNCOMMITTED) != [], out
        make_local(repo)
        code, out = doctor(repo)
        assert out.splitlines()[0] == LOCAL_NOTICE, out
        assert group(out, CHECKS.G_UNCOMMITTED) == [] and "not in HEAD" not in out, out
        assert code == 0 and out.endswith("doctor: no findings\n"), out


# R5 table row "ref in a git-ignored or waste folder": under pm/ only waste
def test_local_doctor_ignored_refs_under_pm() -> None:
    with tempfile.TemporaryDirectory() as d:
        rels: list[str] = [
            "pm/waste/team/r1.md", "pm/scratch/x.md",
            "pm/stages/01-paper-x/chat/INDEX.md", "build/out.md", "notes.md",
        ]
        repo: Path = committed_refs_repo(Path(d), rels, IGNORE_ALL)
        waste: str = "T-1 pm/waste/team/r1.md (waste)"
        outside: str = "T-1 build/out.md (ignored)"
        want: list[str] = [waste, "T-1 pm/scratch/x.md (ignored)", outside]
        assert group(doctor(repo)[1], CHECKS.G_IGNORED) == want  # tracked: 0.2.5
        make_local(repo)
        code, out = doctor(repo)
        assert out.splitlines()[0] == LOCAL_NOTICE, out
        assert code == 0, out  # a ref outside pm/ stays as in 0.2.5
        assert group(out, CHECKS.G_IGNORED) == [waste, outside], out


def test_local_doctor_rule_file_refs_not_flagged() -> None:  # DB-64
    """Local-only: the kit's exclude block hides AGENTS.md and CLAUDE.md, so a
    ref to them is no ignored-folder finding; tracked mode and other refs stay."""
    with tempfile.TemporaryDirectory() as d:
        rels: list[str] = ["AGENTS.md", "CLAUDE.md", "./CLAUDE.md", "notes.md"]
        repo: Path = committed_refs_repo(Path(d), rels, "AGENTS.md\nCLAUDE.md\n")
        agents: str = "T-1 AGENTS.md (ignored)"  # tracked: 0.2.5 behaviour
        assert agents in group(doctor(repo)[1], CHECKS.G_IGNORED), doctor(repo)[1]
        make_local(repo)
        code, out = doctor(repo)
        assert out.splitlines()[0] == LOCAL_NOTICE, out
        assert code == 0 and group(out, CHECKS.G_IGNORED) == [], out
        (repo / "build").mkdir()  # another ignored ref still is a finding
        (repo / "build/out.md").write_text("x")
        (repo / ".gitignore").write_text("AGENTS.md\nCLAUDE.md\nbuild/\n")
        assert lrun(repo, "set", "T-1", "--ref", "build/out.md")[0] == 0
        assert group(doctor(repo)[1], CHECKS.G_IGNORED) == [
            "T-1 build/out.md (ignored)"
        ]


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


# R5 table rows "unchanged": a ref into pm/waste/ whose file is gone stays SOFT
# (the user empties the waste folder); refs outside pm/ as in 0.2.5
def test_local_doctor_unchanged_groups() -> None:
    with tempfile.TemporaryDirectory() as d:
        rels: list[str] = ["pm/waste/team/r1.md", "build/out.md", "build/gone.md"]
        repo: Path = committed_refs_repo(Path(d), rels, IGNORE_ALL)
        (repo / rels[0]).unlink()
        (repo / rels[2]).unlink()
        want: dict[str, list[str]] = {
            CHECKS.G_WASTE_GONE: ["T-1 pm/waste/team/r1.md"],
            CHECKS.G_IGNORED: ["T-1 build/out.md (ignored)"],
            CHECKS.G_IGNORED_GONE: ["T-1 build/gone.md"],
        }
        code, out = doctor(repo)
        assert code == 0 and {g: group(out, g) for g in want} == want, out
        make_local(repo)
        code, out = doctor(repo)
        assert out.splitlines()[0] == LOCAL_NOTICE, out
        assert code == 0 and {g: group(out, g) for g in want} == want, out
        assert out.endswith("doctor: 0 hard, 3 soft\n"), out


# R5 table row "stage folder not here, and git has no file of it": HARD
def test_local_doctor_missing_stage_folder_is_hard() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        commit_all(repo)
        shutil.rmtree(repo / "pm/stages/01-paper-x")
        code, out = doctor(repo)  # tracked: git has no file of it: SOFT
        assert code == 0, out
        assert group(out, CHECKS.G_FOLDER_EMPTY) == ["S-1 pm/stages/01-paper-x/"], out
        make_local(repo)
        code, out = doctor(repo)
        assert out.splitlines()[0] == LOCAL_NOTICE, out
        assert code == 1 and group(out, CHECKS.G_FOLDER_EMPTY) == [], out
        assert group(out, CHECKS.G_FOLDER) == ["S-1 pm/stages/01-paper-x/"], out
        assert "HARD missing stage folder (1)" in out, out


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
        code, out = doctor(repo)  # tracked: the waste row and not-in-HEAD
        assert code == 0 and out.endswith("doctor: 0 hard, 2 soft\n"), out
        make_local(repo)
        code, out = doctor(repo)
        assert code == 0 and out.splitlines()[0] == LOCAL_NOTICE, out
        assert out.endswith("doctor: 0 hard, 1 soft\n"), out


# R6: local doctor and stage-close run no `git show`, no `git status`, no
# check-ignore / ls-files on a path under pm/ except the skip_reason probe
def test_local_runs_no_git_on_pm() -> None:
    probe: str = f"ls-files -- {CONST.LEDGER_REL}"
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        fakebin, log = fake_git_log(root)
        path: str = f"{fakebin}{os.pathsep}{os.environ['PATH']}"

        def calls(repo: Path, *argv: str) -> list[str]:
            log.write_text("")
            with env(PATH=path):
                lrun(repo, *argv)
            return git_calls(log)

        def doctor_repo(sub: str) -> Path:
            """Done stage S-1 whose folder and a ref (under pm/) are gone."""
            repo: Path = staged_repo(root / sub)
            for rel in ("pm/scratch/x.md", "pm/scratch/y.md"):
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                (repo / rel).write_text("x")
            lrun(repo, "set", "T-1", "--ref", "pm/scratch/x.md", "--ref",
                 "pm/scratch/y.md")
            assert lrun(repo, "close", "T-1", "--note", "ok")[0] == 0
            assert lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")[0] == 0
            (repo / "pm/scratch/y.md").unlink()
            shutil.rmtree(repo / "pm/stages/01-paper-x")
            return repo

        def close_repo(sub: str) -> Path:
            """Open stage S-1; T-1 has a present ref under pm/."""
            repo: Path = staged_repo(root / sub)
            (repo / "pm/scratch").mkdir()
            (repo / "pm/scratch/x.md").write_text("x")
            lrun(repo, "set", "T-1", "--ref", "pm/scratch/x.md")
            assert lrun(repo, "close", "T-1", "--note", "ok")[0] == 0
            return repo

        tracked: list[str] = calls(doctor_repo("t1"), "doctor")
        subs: set[str] = {c.split()[0] for c in tracked}
        assert {"check-ignore", "show", "status"} <= subs, tracked  # the scenario
        local: Path = doctor_repo("l1")
        make_local(local)
        got: list[str] = calls(local, "doctor")
        assert set(got) <= {probe}, got
        got = calls(local, "doctor", "--stage", "S-1")
        assert set(got) <= {probe}, got
        sc: list[str] = ["stage-close", "S-1", "--sign-off", "D-1"]
        assert "check-ignore" in " ".join(calls(close_repo("t2"), *sc))
        local = close_repo("l2")
        make_local(local)
        got = calls(local, *sc)
        assert set(got) <= {probe}, got
        assert STORE.load(local)["S-1"].status == "done"  # the close itself ran


# D-73 (Q5): stage-close prints the notice only when it prints findings; it is
# line 1, the `git:` line line 2
def test_local_stage_close_notice_only_with_findings() -> None:
    def ready(sub: str) -> Path:
        """Stage S-1 with its task closed: stage-close is not refused."""
        repo: Path = staged_repo(Path(d) / sub)
        assert lrun(repo, "close", "T-1", "--note", "ok")[0] == 0
        return repo

    with tempfile.TemporaryDirectory() as d:
        clean: Path = ready("a")
        make_local(clean)
        code, out = lrun(clean, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and out.startswith("closed S-1: sign-off D-1\n"), out
        assert LOCAL_NOTICE not in out, out
        repo: Path = ready("b")
        assert lrun(repo, "add", "decision", "cut", "--owner", "lead")[0] == 0
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0, out
        assert "  D-2 (lead) cut" in out, out
        assert LOCAL_NOTICE not in out, out  # tracked: no notice
        repo = ready("c")
        make_local(repo)
        assert lrun(repo, "add", "decision", "cut", "--owner", "lead")[0] == 0
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0, out
        assert out.splitlines()[:2] == [LOCAL_NOTICE, NOT_A_REPO], out
        assert "  D-2 (lead) cut" in out, out
        assert "closed S-1: sign-off D-1" in out, out


# R7: doctor --start: `pm: local only` is line 2, at most 3 lines in all, one
# rule file behind = its line, several = `+N more: rk doctor` (D-71), no git
def test_local_doctor_start_lines() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        kit: str = f"kit {MODEL.kit_version()}"
        repo: Path = new_repo(root)
        make_local(repo)
        fakebin, log = fake_git_log(root)

        def start() -> list[str]:
            log.write_text("")
            with env(PATH=f"{fakebin}{os.pathsep}{os.environ['PATH']}"):
                code, out = lrun(repo, "doctor", "--start")
            assert code == 0, out
            assert git_calls(log) == [], "doctor --start ran git"
            assert len(out.splitlines()) <= 3, out
            return out.splitlines()

        got: list[str] = start()
        assert got == [kit, "pm: local only"], got
        (repo / "AGENTS.md").write_text("<!-- research-kit: 2000-01-01a -->\n")
        a_kit: str | None = RULES._line1_stamp(RULES.TEMPLATE_DIR / "AGENTS.md")
        assert start() == [
            kit, "pm: local only", f"AGENTS.md 2000-01-01a, kit {a_kit}: run /rk-sync"
        ]
        for n, k in enumerate(("paper", "software"), start=2):
            (repo / f"pm/kinds/{k}.md").write_text(
                f"<!-- research-kit-kind {k}: 2000-01-01a -->\n"
            )
            assert start() == [kit, "pm: local only", f"+{n} more: rk doctor"]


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


# R4 + I5b: broken config: doctor --start prints its line and exits 0
def test_local_broken_config_doctor_start() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        kit: str = f"kit {MODEL.kit_version()}"
        for text, _ in BROKEN_CONFIGS:
            make_local(repo, text)
            code, out = lrun(repo, "doctor", "--start")
            assert code == 0, out
            assert out.splitlines()[:2] == [kit, "pm/config.json does not parse"], out
            assert "pm: local only" not in out, out


# R4: broken config: stage-close exits 1 with `pm/config.json: <what>`, writes
# nothing (no ledger line, no stage record)
def test_local_broken_config_stage_close() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        assert lrun(repo, "close", "T-1", "--note", "ok")[0] == 0  # not refused
        for text, what in BROKEN_CONFIGS:
            make_local(repo, text)
            before: dict[str, bytes | None] = snapshot(Path(d))
            code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
            assert code == 1 and f"pm/config.json: {what}" in out, (text, out)
            assert snapshot(Path(d)) == before, text
        make_local(repo, "{}")  # no key = tracked: the same call now closes
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and "closed S-1: sign-off D-1" in out, out


# R4: add, set, list, show, start, close never read the file (a guard: green
# before the build, must stay green)
def test_local_broken_config_ledger_commands_unaffected() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        for text, _ in BROKEN_CONFIGS:
            make_local(repo, text)
            code, out = lrun(repo, "add", "task", "x", "--note", "n")
            assert code == 0, (text, out)
            tid: str = out.split()[1].rstrip(":")
            for argv in (
                ("set", tid, "--owner", "sr1"), ("list", "--all"), ("show", tid),
                ("start", tid), ("close", tid, "--note", "ok"),
            ):
                code, out = lrun(repo, *argv)
                assert code == 0, (text, argv, out)


# ---- debt batch (S-4, design-debt-batch R3 to R25; T-82: red first) ----------
# Texts are those of the R lines and INTERFACES I1, I2 of that design.


def head_counts(head: str) -> tuple[str, int, dict[str, int]]:
    """`planned 3: stage 2, debt 1` -> ("planned", 3, {"stage": 2, "debt": 1})."""
    first, _, rest = head.partition(": ")
    counts: dict[str, int] = {}
    try:
        status, n = first.split()
        for part in rest.split(", ") if rest else []:
            typ, _, c = part.rpartition(" ")
            counts[typ] = int(c)
        return status, int(n), counts
    except ValueError:  # not a `S <n>: ...` head (e.g. `open 0 (running 0)`)
        return "?", -1, {}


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
    kit: str = f"kit {MODEL.kit_version()}"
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


# R3 (I2): the stage code is the title up to the first `-` (03b); an open
# imported stage without an NN title gets no line; a torn ledger gives none
def test_spec_start_line_codes_and_torn_ledger() -> None:
    kit: str = f"kit {MODEL.kit_version()}"
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root / "a")
        code, out = lrun(
            repo, "add", "stage", "03b-paper-scan", "--imported", "--source", "A:1",
            "--status", "open",
        )  # fmt: skip
        assert code == 0, out
        code, out = lrun(
            repo, "add", "stage", "phase one", "--imported", "--source", "A:2",
            "--status", "open",
        )  # fmt: skip
        assert code == 0, out
        got: list[str] = start_lines(repo)
        assert got == [kit, spec_line("S-1", "03b-paper-scan", "03b")], got
        torn: Path = new_repo(root / "b")
        assert lrun(torn, "add", "stage", "software-x", "--open")[0] == 0
        with (torn / CONST.LEDGER_REL).open("a") as fh:
            fh.write("{torn\n")
        assert start_lines(torn) == [kit]  # the ledger does not fold: no line


# R3, R4 (D1): the spec lines come after the kit part (kit, pm, rule files)
def test_spec_start_line_after_kit_part() -> None:
    kit: str = f"kit {MODEL.kit_version()}"
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "software-x", "--open")[0] == 0
        want: str = spec_line("S-1", "01-software-x", "01")
        make_local(repo)
        got: list[str] = start_lines(repo)
        assert got == [kit, "pm: local only", want], got
        (repo / "AGENTS.md").write_text("<!-- research-kit: 2000-01-01a -->\n")
        a_kit: str | None = RULES._line1_stamp(RULES.TEMPLATE_DIR / "AGENTS.md")
        a_line: str = f"AGENTS.md 2000-01-01a, kit {a_kit}: run /rk-sync"
        assert start_lines(repo) == [kit, "pm: local only", a_line, want]
        make_local(repo, "{}")  # tracked: kit, two rule files, then the line
        (repo / "pm/kinds/paper.md").write_text(
            "<!-- research-kit-kind paper: 2000-01-01a -->\n"
        )
        p_kit: str | None = RULES._line1_stamp(RULES.TEMPLATE_DIR / "kinds/paper.md")
        p_line: str = f"pm/kinds/paper.md 2000-01-01a, kit {p_kit}: run /rk-sync"
        assert start_lines(repo) == [kit, a_line, p_line, want]


# R3 (T-88, DB-67): a superseded SPEC decision counts when its chain of
# replacements ends in a done decision owned by the user; another owner or a
# dropped end gives the line
def spec_chain_lines(
    holder_owner: str,
    owners: tuple[str, ...],
    drop_last: bool = False,
    label: str = "01/SPEC",
) -> tuple[list[str], list[str]]:
    """(the start lines, the lines the run should show without a spec line) of a
    repo whose open stage S-1 has D-1 labelled `label` by `holder_owner`, then
    superseded step by step with a decision of each of `owners` (D-2, D-3, ...);
    `drop_last` drops the newest decision (or D-1 when there is no step)."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "software-x", "--open")[0] == 0
        code, out = lrun(
            repo, "add", "decision", "spec approved", "--owner", holder_owner,
            "--label", label,
        )  # fmt: skip
        assert code == 0, out
        for i, owner in enumerate(owners):
            code, out = lrun(
                repo, "supersede", f"D-{i + 1}", "spec v2", "--owner", owner
            )
            assert code == 0, out
        if drop_last:
            last: str = f"D-{len(owners) + 1}"
            assert lrun(repo, "drop", last, "--note", "withdrawn")[0] == 0
        return start_lines(repo), [f"kit {MODEL.kit_version()}"]


# T-105 (crit1 F5 c): one test per case, so a failing case masks no other
def test_spec_line_cleared_by_a_user_replacement() -> None:
    got, clear = spec_chain_lines("user", ("user",))
    assert got == clear, got


def test_spec_line_stays_for_a_lead_replacement() -> None:
    want: str = spec_line("S-1", "01-software-x", "01")
    got, clear = spec_chain_lines("user", ("lead",))
    assert got == [*clear, want], got


def test_spec_line_cleared_by_a_chain_ending_in_the_user() -> None:
    got, clear = spec_chain_lines("user", ("lead", "user"))
    assert got == clear, got


def test_spec_line_stays_for_a_chain_ending_in_the_lead() -> None:
    want: str = spec_line("S-1", "01-software-x", "01")
    got, clear = spec_chain_lines("user", ("user", "lead"))
    assert got == [*clear, want], got


def test_spec_line_stays_when_the_end_of_the_chain_is_dropped() -> None:
    want: str = spec_line("S-1", "01-software-x", "01")
    got, clear = spec_chain_lines("user", ("user",), drop_last=True)
    assert got == [*clear, want], got


def test_spec_line_stays_when_the_spec_decision_is_dropped() -> None:
    want: str = spec_line("S-1", "01-software-x", "01")
    got, clear = spec_chain_lines("user", (), drop_last=True)
    assert got == [*clear, want], got


def test_spec_line_stays_for_another_stages_label() -> None:
    want: str = spec_line("S-1", "01-software-x", "01")
    got, clear = spec_chain_lines("user", ("user",), label="02/SPEC")
    assert got == [*clear, want], got


# T-105 (crit1 F5 a): the holder's own owner does not matter, only the end of the
# chain does: a lead-owned SPEC decision that a user decision supersedes clears the
# line (the old rule needed the holder itself to be the user's); green, by design
def test_spec_line_cleared_when_a_user_replaces_a_lead_holder() -> None:
    got, clear = spec_chain_lines("lead", ("user",))
    assert got == clear, got
    got, clear = spec_chain_lines("lead", ())  # no replacement: not the user's, a line
    assert got == [*clear, spec_line("S-1", "01-software-x", "01")], got


# R4 (T-88, DB-67): the label refusal for a dropped or superseded holder adds the
# way out; the text for a live holder stays as it was
def test_label_refusal_hint_for_dead_holder() -> None:
    hint: str = "rk set D-1 --label"
    base: str = "--label '01/SPEC' already names D-1"
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        for name, how in (("live", ""), ("sup", "supersede"), ("drop", "drop")):
            repo: Path = new_repo(root / name)
            code, out = lrun(
                repo, "add", "decision", "spec approved", "--owner", "user",
                "--label", "01/SPEC",
            )  # fmt: skip
            assert code == 0, out
            if how == "supersede":  # D-2 replaces D-1; D-3 is the one to label
                assert lrun(repo, "supersede", "D-1", "v2", "--owner", "user")[0] == 0
            if how == "drop":
                assert lrun(repo, "drop", "D-1", "--note", "x")[0] == 0
            code, out = lrun(repo, "add", "decision", "spec v2", "--owner", "user")
            assert code == 0, out
            new: str = out.split()[1].rstrip(":")  # "logged D-n: ..."
            n: int = len(jl(repo))
            code, out = lrun(repo, "set", new, "--label", "01/SPEC")
            assert code == 1, (name, out)
            assert base in out and "labels are unique" in out, (name, out)
            assert (hint in out) == bool(how), (name, out)
            if how:  # the hint names the way out; so does `add` with the label
                code, out = lrun(
                    repo, "add", "decision", "x", "--owner", "user",
                    "--label", "01/SPEC",
                )  # fmt: skip
                assert code == 1 and hint in out, (name, out)
            assert len(jl(repo)) == n, name
            if how:  # the way out works: free the label, then take it
                assert lrun(repo, "set", "D-1", "--label", "01/old")[0] == 0
                code, out = lrun(repo, "set", new, "--label", "01/SPEC")
                assert code == 0, (name, out)


# R5 (guard): no command is refused, and none changes its output, because the
# decision is missing; green before and after the build
def test_spec_missing_refuses_nothing() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "software-x", "--open")[0] == 0  # S-1
        outs: list[str] = []
        for argv in (
            ("add", "task", "a", "--note", "n"), ("start", "T-1"),
            ("add", "task", "b", "--note", "n"),
            ("staged", "T-2", "--note", "w1 at abc"),
            ("add", "task", "c", "--note", "n"), ("close", "T-3", "--note", "ok"),
            ("add", "task", "d", "--note", "n"),
        ):
            code, out = lrun(repo, *argv)
            assert code == 0, (argv, out)
            outs.append(out)
        code, out = bcheck(repo, "You are sr1\nDELIVERABLE: d\nTASK: T-4\n")
        assert code == 0, out
        outs.append(out)
        code, out = doctor(repo)
        assert code == 0, out
        outs.append(out)
        for argv in (
            ("close", "T-1", "--note", "ok"), ("land", "T-2", "--note", "merged"),
            ("close", "T-4", "--note", "ok"),
        ):
            assert lrun(repo, *argv)[0] == 0, argv
        code, out = lrun(
            repo, "add", "decision", "ok", "--owner", "user", "--link", "S-1"
        )  # D-1: the sign-off, no SPEC label
        assert code == 0, out
        code, out = lrun(repo, "stage-close", "S-1", "--sign-off", "D-1")
        assert code == 0 and "closed S-1: sign-off D-1" in out, out
        outs.append(out)
        assert not [o for o in outs if "spec:" in o], outs


# R6: no stage entries (light mode), or none open: no `spec:` line
def test_spec_no_line_without_open_stage() -> None:
    kit: str = f"kit {MODEL.kit_version()}"
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        control: Path = new_repo(root / "control")  # a stage entry: the line is there
        assert lrun(control, "add", "stage", "paper-x", "--open")[0] == 0
        assert spec_line("S-1", "01-paper-x", "01") in start_lines(control)
        light: Path = new_repo(root / "a")
        assert lrun(light, "add", "task", "t", "--note", "n")[0] == 0
        assert lrun(light, "add", "debt", "d")[0] == 0
        assert start_lines(light) == [kit]
        planned: Path = new_repo(root / "b")
        assert lrun(planned, "add", "stage", "paper-x")[0] == 0  # planned
        assert start_lines(planned) == [kit]
        closed: Path = new_repo(root / "c")
        assert lrun(closed, "add", "stage", "paper-x", "--open")[0] == 0
        sign_off_close(closed, "S-1")
        assert start_lines(closed) == [kit]


# R9: reopen of a stage whose title is no folder name (an imported stage)
def test_reopen_imported_title_no_folder_name() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out = lrun(
            repo, "add", "stage", "phase one", "--imported", "--source", "A:1",
            "--status", "done",
        )  # fmt: skip
        assert code == 0, out
        (repo / "pm/stages/phase one").mkdir(parents=True)  # its folder is there
        out = refused(repo, "reopen", "S-1", "--note", "x")
        assert out == (
            "error: cannot reopen S-1: its title 'phase one' is no folder name, so "
            "it can have no stage record (an imported stage); add a new stage\n"
        ), out


# R10 (I6): no pm/ at or above the cwd, a linked worktree of a main checkout that
# holds the ledger: the main checkout's ledger and config; no git is run
def test_worktree_without_pm_uses_main() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        main: Path = new_repo(root)
        make_local(main)
        (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
        wt: Path = root / "wt"
        (wt / "sub").mkdir(parents=True)
        (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n")
        plain: Path = root / "plain"  # no ledger, no worktree: as before
        plain.mkdir()
        fakebin, log = fake_git_log(root)
        with env(PATH=f"{fakebin}{os.pathsep}{os.environ['PATH']}"):
            assert MODEL.find_repo(wt) == main
            assert MODEL.find_repo(wt / "sub") == main
            assert RULES.read_config(wt)["pm"] == "local"
            for explicit in (plain, wt):  # --repo DIR: as given
                try:
                    MODEL.find_repo(explicit, explicit=True)
                except MODEL.LedgerError:
                    pass
                else:
                    raise AssertionError(f"find_repo({explicit}, explicit=True)")
            try:
                MODEL.find_repo(plain)
            except MODEL.LedgerError:
                pass
            else:
                raise AssertionError("find_repo found a ledger outside a worktree")
        assert git_calls(log) == [], "a lookup ran git"
        (wt / "pm").mkdir()  # the worktree's own config wins
        (wt / "pm/config.json").write_text('{"pm": "tracked"}\n')
        assert RULES.read_config(wt)["pm"] == "tracked"
        (wt / "pm/config.json").unlink()
        assert RULES.read_config(wt)["pm"] == "local"
        assert lrun(main, "add", "task", "from main", "--note", "n")[0] == 0

        def tool(*argv: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "-I", str(RK_PY), *argv], cwd=wt,
                capture_output=True, text=True,
            )

        r: subprocess.CompletedProcess[str] = tool("list")
        assert r.returncode == 0 and "T-1" in r.stdout, (r.stdout, r.stderr)
        r = tool("doctor")
        assert r.stdout.splitlines()[0] == LOCAL_NOTICE, (r.stdout, r.stderr)
        assert not (wt / CONST.LEDGER_REL).exists()
        assert lrun(wt, "list")[0] == 1  # --repo wt: no ledger there


# R11: reopen and stage-open of a planned or shelved stage say what to do; an
# imported shelved stage keeps today's texts
def test_reopen_and_open_planned_shelved_texts() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a", "software-b")  # S-1, S-2 planned
        assert lrun(repo, "set", "S-2", "--status", "shelved", "--note", "l")[0] == 0
        out: str = refused(repo, "reopen", "S-2", "--note", "x")
        assert out == (
            "error: cannot reopen S-2: it is shelved: rk set S-2 --status planned, "
            "then rk stage-open S-2\n"
        ), out
        out = refused(repo, "reopen", "S-1", "--note", "x")
        assert out == (
            "error: cannot reopen S-1: it is planned: rk stage-open S-1\n"
        ), out
        out = refused(repo, "stage-open", "S-2")
        assert out == (
            "error: S-2 is shelved: only a planned stage opens: rk set S-2 "
            "--status planned first\n"
        ), out
        code, out = lrun(
            repo, "add", "stage", "old3", "--imported", "--source", "a:1",
            "--status", "shelved",
        )  # fmt: skip
        assert code == 0 and out == "logged S-3: old3\n", out
        assert refused(repo, "reopen", "S-3", "--note", "x") == (
            "error: cannot reopen S-3: it is shelved\n"
        )
        assert refused(repo, "stage-open", "S-3") == (
            "error: S-3 is shelved: only a planned stage opens\n"
        )


def test_reopen_a_running_task() -> None:  # DB-127, D-234
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "task", "job", "--note", "n")[0] == 0  # T-1
        assert lrun(repo, "add", "task", "idle", "--note", "n")[0] == 0  # T-2
        assert lrun(repo, "start", "T-1")[0] == 0
        started: str = STORE.load(repo)["T-1"].started
        assert started and STORE.load(repo)["T-1"].status == "running"
        code, out = lrun(repo, "reopen", "T-1", "--note", "blocked by X")
        assert code == 0 and out == "reopened T-1: blocked by X (no stage)\n", out
        t1: Entry = STORE.load(repo)["T-1"]
        assert (t1.status, t1.started) == ("open", started), t1  # the stamp stays
        assert t1.extra["reason"] == "blocked by X", t1.extra
        ev: dict[str, Any] = jl(repo)[-1]
        assert (ev["ev"], ev["id"], ev["f"]["status"]) == ("set", "T-1", "open"), ev
        assert "set status=open" in lrun(repo, "show", "T-1")[1]  # in the history
        # it can start again
        assert lrun(repo, "start", "T-1")[1] == "started T-1: job\n"
        assert STORE.load(repo)["T-1"].status == "running"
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
        assert STORE.load(repo)["T-1"].status == "running"
        # the hint of `set --status` names a command that works for it now
        out = refused(repo, "set", "T-1", "--status", "open", "--note", "x")
        assert "use start, staged, land, close, drop, shelve or reopen" in out, out
        assert lrun(repo, "reopen", "T-1", "--note", "x")[0] == 0


# T-105 R7 (DB-69, guard): an imported shelved stage is never planned again, so its
# refusals carry no `rk set S-n --status planned` hint (a kit-made one does)
def test_imported_shelved_stage_refusal_texts() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        code, out = lrun(
            repo, "add", "stage", "old-run", "--imported", "--source", "a:1",
            "--status", "shelved",
        )  # fmt: skip
        assert code == 0 and out == "logged S-1: old-run\n", out
        assert refused(repo, "reopen", "S-1", "--note", "x") == (
            "error: cannot reopen S-1: it is shelved\n"
        )
        assert refused(repo, "stage-open", "S-1") == (
            "error: S-1 is shelved: only a planned stage opens\n"
        )
        plan_stages(repo, "paper-a")  # S-2 planned, then shelved: the hints stay
        assert lrun(repo, "set", "S-2", "--status", "shelved", "--note", "l")[0] == 0
        assert refused(repo, "stage-open", "S-2") == (
            "error: S-2 is shelved: only a planned stage opens: rk set S-2 "
            "--status planned first\n"
        )


# T-105 R1 (DB-43, D-119): `add stage <kind>-<topic> --open` on an NN folder that is
# there already says so in its receipt; without such a folder the receipt is as it
# was; `stage-open` still refuses a folder that is there (folders are not merged)
def test_add_stage_open_receipt_names_an_existing_folder() -> None:
    said: str = "(uses the existing folder)"
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        fresh: Path = new_repo(root / "fresh")
        code, out = lrun(fresh, "add", "stage", "software-x", "--open")
        assert code == 0 and said not in out, out
        assert out == (
            "logged S-1: 01-software-x\n"
            "folder pm/stages/01-software-x/ (deliverables/ notes/ code/ chat/)\n"
        ), out
        repo: Path = new_repo(root / "there")
        (repo / "pm/stages/01-software-x/notes").mkdir(parents=True)  # an old folder
        code, out = lrun(repo, "add", "stage", "software-x", "--open")
        assert code == 0, out
        assert out.startswith("logged S-1: 01-software-x\n"), out
        assert out.count(said) == 1, out
        assert "folder pm/stages/01-software-x/" in out, out
        assert (repo / "pm/stages/01-software-x/notes").is_dir()
        # DB-77 L2: only `--open` says it; a planned add with a folder there is plain
        queued: Path = new_repo(root / "queued")
        (queued / "pm/stages/P-1-paper-b").mkdir(parents=True)
        code, out = lrun(queued, "add", "stage", "paper-b")
        assert code == 0 and said not in out, out
        # the same stage planned, its NN folder there: stage-open refuses as before
        other: Path = new_repo(root / "plan")
        assert lrun(other, "add", "stage", "paper-b")[0] == 0  # S-1 planned
        (other / "pm/stages/01-paper-b").mkdir()
        assert refused(other, "stage-open", "S-1") == (
            "error: cannot stage-open S-1: pm/stages/01-paper-b/ is there already; "
            "folders are not merged: move it away first\n"
        )


# T-105 R2 (DB-68): a config error found through the worktree fallback names the
# main checkout's file; a broken file in the checkout itself reads as before
def test_worktree_config_error_names_the_main_checkout_file() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve()
        main: Path = new_repo(root)
        (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
        wt: Path = root / "wt"
        wt.mkdir()
        (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n")
        for text, what in (
            ("{torn", "not a JSON object"),
            ('{"pm": "x"}', '"pm" must be "local" or "tracked"'),
        ):
            make_local(main, text)
            msg: str = ""
            try:
                RULES.read_config(wt)
            except MODEL.LedgerError as e:
                msg = str(e)
            assert str(main / "pm/config.json") in msg, (text, msg)
            assert msg.endswith(what), (text, msg)
            msg = ""
            try:
                RULES.read_config(main)  # the file read in place: its short name
            except MODEL.LedgerError as e:
                msg = str(e)
            assert msg == f"pm/config.json: {what}", (text, msg)


# R12: stage-close of a stage that is not open prints the status, nothing else
def test_stage_close_not_open_prints_only_status() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-x")  # S-1 planned
        assert lrun(repo, "add", "task", "t", "--note", "n", "--stage", "S-1")[0] == 0
        for argv in (
            ["stage-close", "S-1"], ["stage-close", "S-1", "--sign-off", "D-9"]
        ):
            out: str = refused(repo, *argv)
            assert out == (
                "error: stage-close S-1 refused: S-1 is planned, not open\n"
            ), out
        assert lrun(repo, "set", "S-1", "--status", "shelved", "--note", "l")[0] == 0
        out = refused(repo, "stage-close", "S-1")
        assert out == "error: stage-close S-1 refused: S-1 is shelved, not open\n", out


# R13: `list --status S` (S not open, running, staged) starts with `S <n>` and
# the type counts of the listed rows
def test_list_status_head_counts() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = shown_repo(Path(d))  # S-1 open; planned S-3 S-2 S-4; entries
        assert lrun(repo, "close", "DB-3", "--note", "ok")[0] == 0
        assert lrun(repo, "set", "S-4", "--status", "shelved", "--note", "l")[0] == 0
        for status, want in (
            ("planned", {"stage": 2, "task": 1, "debt": 2}),  # S-3 S-2, T-1, DB-2 DB-1
            ("shelved", {"stage": 1}),  # S-4
            ("done", {"debt": 1}),  # DB-3
        ):
            out: str = lrun(repo, "list", "--status", status)[1]
            head: str = out.splitlines()[0]
            n: int = sum(want.values())
            got: tuple[str, int, dict[str, int]] = head_counts(head)
            assert got == (status, n, want), (status, head)
            assert not head.startswith("open "), head
            assert len(out.splitlines()) - 1 == n, out  # one row each
        assert lrun(repo, "list", "--status", "open")[1].startswith("open 1 (")
        assert lrun(repo, "list", "--status", "running")[1].startswith("open 0 (")


# R14: `show` prints `queue:` only for a planned stage
def test_show_queue_line_only_when_planned() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a", "software-b")  # S-1, S-2

        def queue_lines(sid: str) -> list[str]:
            out: str = lrun(repo, "show", sid)[1]
            return [ln for ln in out.splitlines() if ln.startswith("queue:")]

        for sid in ("S-1", "S-2"):  # planned: the line is there (a guard)
            assert len(queue_lines(sid)) == 1, lrun(repo, "show", sid)[1]
        assert lrun(repo, "stage-open", "S-1")[0] == 0
        assert queue_lines("S-1") == [], queue_lines("S-1")  # open now
        assert lrun(repo, "set", "S-2", "--status", "dropped", "--note", "x")[0] == 0
        assert queue_lines("S-2") == [], queue_lines("S-2")  # dropped
        plan_stages(repo, "thesis-c")  # S-3
        assert lrun(repo, "set", "S-3", "--status", "shelved", "--note", "l")[0] == 0
        assert queue_lines("S-3") == [], queue_lines("S-3")  # shelved


# R15: stage-rename to a name that differs only in case renames the folder where
# the file system ignores case; elsewhere nothing is asserted
def test_stage_rename_case_only() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        (root / "Probe").mkdir()
        if not (root / "probe").exists():
            return  # a case-sensitive file system: the rename is a plain rename
        repo: Path = new_repo(root / "r")
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0  # 01-paper-x
        (repo / "pm/stages/01-paper-x/notes/a.md").write_text("a")
        code, out = lrun(repo, "stage-rename", "S-1", "paper-X")
        assert code == 0, out
        assert out.startswith("renamed S-1: 01-paper-x -> 01-paper-X\n"), out
        assert STORE.load(repo)["S-1"].title == "01-paper-X"
        names: list[str] = os.listdir(repo / "pm/stages")  # the real case on disk
        assert "01-paper-X" in names, names
        assert (repo / "pm/stages/01-paper-X/notes/a.md").read_text() == "a"


# R16: a stage cannot move relative to itself
def test_set_stage_relative_to_itself() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a", "paper-b")  # S-1, S-2
        for flag in ("--before", "--after"):
            out: str = refused(repo, "set", "S-2", flag, "S-2")
            assert out == (
                f"error: {flag} S-2: a stage cannot move relative to itself\n"
            ), out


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
        out = refused(repo, "close", "S-1", "--note", "x")  # planned: as before
        assert out == (
            "error: S-1 is a planned stage: use rk set S-1 --status shelved|dropped "
            "--note ...\n"
        ), out


# R18: STATUS.md, Staged block: a line over LINE_MAX keeps the note whole and
# cuts the title with `...`; a line that fits is as before
def test_status_md_staged_line_keeps_note() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        title: str = "x" * 70
        assert lrun(repo, "add", "debt", title)[0] == 0  # DB-1
        assert lrun(repo, "add", "debt", "fix it")[0] == 0  # DB-2
        for i in ("DB-1", "DB-2"):
            assert lrun(repo, "staged", i, "--note", "w2-fix at 9f8e7d6")[0] == 0
        text: str = (repo / CONST.STATUS_REL).read_text()
        lines: list[str] = bullets(sections(text)["## Staged (done, not landed)"])
        long_: str = next(ln for ln in lines if ln.startswith("- DB-1 "))
        short: str = next(ln for ln in lines if ln.startswith("- DB-2 "))
        assert len(long_) <= CONST.LINE_MAX, long_
        assert long_.endswith("... -- w2-fix at 9f8e7d6"), long_
        assert long_.startswith("- DB-1 (lead, ") and title[:20] in long_, long_
        assert short.endswith(") fix it -- w2-fix at 9f8e7d6"), short


# R19: `rk staged` of an entry in a planned or shelved stage
def test_staged_entry_in_planned_or_shelved_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        plan_stages(repo, "paper-a")  # S-1 planned
        assert lrun(repo, "add", "debt", "d", "--stage", "S-1")[0] == 0  # DB-1
        way: str = "(work runs only in an open stage)"
        out: str = refused(repo, "staged", "DB-1", "--note", "w")
        assert out == (
            f"error: cannot stage DB-1: its stage S-1 is planned {way}: "
            "rk stage-open S-1\n"
        ), out
        assert lrun(repo, "set", "S-1", "--status", "shelved", "--note", "l")[0] == 0
        out = refused(repo, "staged", "DB-1", "--note", "w")
        assert out == (
            f"error: cannot stage DB-1: its stage S-1 is shelved {way}: "
            "rk set S-1 --status planned, then rk stage-open S-1\n"
        ), out
        code, out = lrun(
            repo, "add", "stage", "old", "--imported", "--source", "a:1",
            "--status", "shelved",
        )  # fmt: skip
        assert code == 0, out  # S-2
        assert lrun(repo, "add", "debt", "e", "--stage", "S-2")[0] == 0  # DB-2
        out = refused(repo, "staged", "DB-2", "--note", "w")
        assert out == (
            f"error: cannot stage DB-2: its stage S-2 is shelved {way}: "
            "re-stage it: rk set DB-2 --stage S-<x>\n"
        ), out


# R20: `list --all` sorts an entry shown planned or shelved with the not-open
# group, after every row shown open
def test_list_all_sorts_shown_status() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = shown_repo(Path(d))
        assert lrun(repo, "close", "DB-3", "--note", "ok")[0] == 0
        assert lrun(repo, "add", "debt", "gg", "--stage", "S-1")[0] == 0  # DB-4 open
        out: str = lrun(repo, "list", "--all")[1]
        rows: list[list[str]] = [
            ln.split() for ln in out.splitlines()[1:] if ln.split()[0][:2] in (
                "S-", "T-", "DB"
            )
        ]
        shown: list[str] = [r[1] for r in rows]
        last_open: int = max(i for i, s in enumerate(shown) if s == "open")
        first_not: int = min(
            i for i, s in enumerate(shown) if s in ("planned", "shelved", "done")
        )
        assert last_open < first_not, shown


# R20: `rk search` lines and the `linked:` lines of `rk show` print the shown status
def test_search_and_linked_print_shown_status() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = shown_repo(Path(d))  # DB-1 "dd" is open in the planned S-2
        found: list[str] = lrun(repo, "search", "dd")[1].splitlines()
        assert "DB-1 planned: dd" in found, found
        assert "DB-3 open: ff" in lrun(repo, "search", "ff")[1].splitlines()
        code, out = lrun(
            repo, "add", "task", "linker", "--note", "n", "--stage", "S-1",
            "--link", "DB-1",
        )  # fmt: skip
        assert code == 0, out
        tid: str = out.split()[1].rstrip(":")
        shown_out: list[str] = lrun(repo, "show", tid)[1].splitlines()
        assert "  DB-1 planned: dd" in shown_out, shown_out


# R21 (guard): the forecast of the plan queue's head is the code stage-open gives,
# plain and with --follows; green before and after the build
def test_forecast_matches_stage_open() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "stage", "paper-a", "--open")[0] == 0  # 01-paper-a
        sign_off_close(repo, "S-1")
        plan_stages(repo, "software-b")  # S-2
        assert lrun(repo, "add", "stage", "paper-fu", "--follows", "S-1")[0] == 0  # S-3
        assert lrun(repo, "add", "stage", "paper-fv", "--follows", "S-1")[0] == 0  # S-4
        assert lrun(repo, "set", "S-2", "--before", "S-3")[0] == 0
        for sid in ("S-2", "S-3", "S-4"):  # each in turn the head of the queue
            head: str = queue_ids(repo)[0]
            assert head == sid, queue_ids(repo)
            code_: str = forecast_of(repo)[head].lstrip("~")
            code, out = lrun(repo, "stage-open", head)
            assert code == 0, out
            title: str = STORE.load(repo)[head].title
            assert title.startswith(f"{code_}-"), (head, code_, title)
            sign_off_close(repo, head)


# ---- T-178: DB-111 F3, F6, F7 and DB-113 F1 (claimed stage display, ignored claim)


def claimed_repo(root: Path) -> Path:
    """S-1 claimed by session SA (shown running), T-1 in it; S-2 planned."""
    repo: Path = new_repo(root)
    with env(CLAUDE_CODE_SESSION_ID=SA):
        assert lrun(repo, "add", "stage", "paper-x", "--open")[0] == 0
    assert lrun(repo, "add", "task", "t", "--note", "n", "--link", "S-1")[0] == 0
    assert lrun(repo, "add", "stage", "paper-y")[0] == 0
    return repo


def test_list_status_open_lists_claimed_stage() -> None:  # DB-111 F3, R13
    with tempfile.TemporaryDirectory() as d:
        repo: Path = claimed_repo(Path(d))
        code, out = lrun(repo, "list", "--status", "open")
        assert code == 0 and "S-1 " in out and "T-1 " in out, out
        assert "S-2 " not in out, out  # planned: not open
        ids: list[str] = [e["id"] for e in json.loads(
            lrun(repo, "list", "--status", "open", "--json")[1])["entries"]]
        assert "S-1" in ids and "T-1" in ids and "S-2" not in ids, ids
        out = lrun(repo, "list", "--status", "running")[1]  # shown status: as before
        assert "S-1 " in out and "T-1 " not in out, out


def test_list_status_column_fits_claim() -> None:  # DB-111 F6
    with tempfile.TemporaryDirectory() as d:
        repo: Path = claimed_repo(Path(d))
        lrun(repo, "set", "T-1", "--owner", "zed")
        lines: list[str] = lrun(repo, "list")[1].splitlines()
        rows: list[str] = [ln for ln in lines if ln.startswith(("S-1", "T-1"))]
        assert len(rows) == 2 and "running aaaaaaaa" in rows[0], rows
        owners: list[int] = [ln.index(o, 6) for ln, o in zip(rows, ("lead", "zed"))]
        assert owners[0] == owners[1], rows  # the owner column does not shift


def test_linked_and_search_lines_show_claim() -> None:  # DB-111 F7
    with tempfile.TemporaryDirectory() as d:
        repo: Path = claimed_repo(Path(d))
        shown: str = lrun(repo, "show", "T-1")[1]
        assert "  S-1 running aaaaaaaa: 01-paper-x" in shown, shown
        found: str = lrun(repo, "search", "paper-x")[1]
        assert "S-1 running aaaaaaaa: 01-paper-x" in found, found


def test_ignored_claim_does_not_move_entry_and_doctor_names_it() -> None:  # DB-113 F1
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "old-x", "--imported", "--source", "a:1",
             "--status", "done")
        before: Entry = STORE.load(repo)["S-1"]
        late: dict[str, object] = MODEL.make_event(
            "lead", "claim", "S-1", {"session": SA}
        )
        late["ts"] = "2031-01-01T00:00:00+00:00"
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(json.dumps(late) + "\n")
        after: Entry = STORE.load(repo)["S-1"]
        assert after.claim == "" and after.status == "done", after
        assert (after.updated, after.lines) == (before.updated, before.lines), after
        code, out = lrun(repo, "doctor")
        assert code == 0, out  # soft
        assert "SOFT" in out and "claim line" in out and "S-1 line 2" in out, out
        assert "S-1 line 2" in lrun(repo, "doctor", "--stage", "S-1")[1]


# ---- DB-106 (R14, D-162): add and supersede need --desc, imports exempt -----


def test_add_requires_desc_every_type() -> None:  # but an event (D-641)
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for typ in [t for t in CONST.BUILTIN_TYPES if t != "event"]:
            argv: list[str] = ["add", typ, f"{typ} title", "--owner", "ann",
                               "--note", "n"]
            before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
            code, out, err = raw_err(repo, *argv)
            assert code == 1 and "--desc" in out, (typ, code, out, err)
            assert (repo / CONST.LEDGER_REL).read_bytes() == before, typ
            for bad in ("", "  "):  # empty or blank is missing
                code, out, err = raw_err(repo, *argv, "--desc", bad)
                assert code == 1 and "--desc" in out, (typ, bad, code, out)
            assert (repo / CONST.LEDGER_REL).read_bytes() == before, typ
        code, out, err = raw_err(
            repo, "add", "task", "t", "--note", "n", "--desc", "Why and what."
        )
        assert code == 0 and STORE.load(repo)["T-1"].desc == "Why and what.", (out, err)


def test_add_imported_needs_no_desc() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        code, out, err = raw_err(
            repo, "add", "task", "old", "--imported", "--source", "P.md:1",
            "--owner", "ann",  # D-209: an import row names its owner
        )
        assert code == 0 and not STORE.load(repo)["T-1"].desc, (out, err)
        rows: Path = write_rows(root, [
            {"type": "task", "title": "t2", "source": "P.md:2", "status": "done"},
        ])
        code, out, err = raw_err(repo, "import", str(rows))
        assert code == 0 and not STORE.load(repo)["T-2"].desc, (out, err)
        # an ending still demands a desc of an entry that has none (old ledgers)
        code, out, err = raw_err(repo, "close", "T-1", "--note", "ok")
        assert code == 1 and "--desc" in out, (code, out, err)


def test_add_builds_the_stand_in_owner_only_after_every_refusal() -> None:  # DB-120
    """No `lead` stand-in is made for an entry that is refused (the order of
    checks in `ledger.add.check`); an accepted add without --owner still gets it."""
    real: Callable[[str, str], str] = MODEL.valid_name
    made: list[str] = []

    def spy(value: str, flag: str) -> str:
        if flag == "--owner":  # not the author's name (--who)
            made.append(value)
        return real(value, flag)

    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        MODEL.valid_name = spy
        try:
            for argv in (
                ("add", "task", "no desc", "--note", "n"),  # NO_DESC
                ("add", "task", "x", "--imported", "--status", "done"),  # owner
                ("add", "task", "x", "--status", "planned", "--desc", "d",
                 "--note", "n"),  # a status no add sets
                ("add", "task", "x", "--desc", "d", "--date", "2026-01-01"),
            ):
                code, out, err = raw_err(repo, *argv)
                assert code == 1, (argv, code, out, err)
                assert "lead" not in made, (argv, made)
            code, out, err = raw_err(
                repo, "add", "task", "fine", "--desc", "d", "--note", "n"
            )
            assert code == 0 and "lead" in made, (out, err, made)
        finally:
            MODEL.valid_name = real
        assert STORE.load(repo)["T-1"].owner == "lead"


# a fault of rk add: an option, its value (None: left out), words of its refusal
Fault = tuple[str, "str | None", str]
LATE_FAULTS: list[Fault] = [  # the last ones, in the order rk names them
    ("--label", "x", "--label 'x'"),
    ("--milestone", "a\nb", "--milestone: one"),
    ("--checked", "c", "--checked: only"),
    ("--owner", "a b", "--owner 'a b'"),
    ("--commit", "abcd", "--commit: only"),
    ("--link", "T-9", "--link T-9"),
    ("--stage", "S-9", "no stage 'S-9'"),
]
ADD_FAULTS: dict[str, list[Fault]] = {
    "decision": [
        ("--owner", None, "a decision needs --owner"),
        ("--status", "planned", "--status planned"),
        ("--date", "2026-01-01", "--date: only"),
        ("--desc", None, "an entry needs --desc"),
        ("--then", None, "add decision needs --then"),
        ("--because", None, "add decision needs --because"),
        ("--status", "open", "a decision is in force"),
        ("--follows", "S-9", "--open and --follows"),
        ("--next", "n", "--next: only"),
        *LATE_FAULTS,
    ],
    "event": [
        ("title", "a\nb", "the title is"),
        ("--source", "A:1", "--source: only"),
        ("--because", "b", "'x' is an event: --then"),
        ("--status", "open", "--status open: an event"),
        ("--why", "w", "--why, --why-by and --from"),
        *(x for x in LATE_FAULTS if x[0] != "--commit"),  # an event takes it
        ("--next", "<n>", "--next '<n>' is a placeholder"),
        ("--desc", "<d>", "--desc '<d>' is a placeholder"),
    ],
    "stage": [
        ("--status", "staged", "--status staged"),
        ("--desc", "<d>", "--desc '<d>' is a placeholder"),
        ("--then", "T-1", "is a stage: --then"),
        ("--status", "done", "--status done: a new stage"),
        ("--why", "w", "--why, --why-by and --from"),
        ("--next", "n", "--next: only"),
        ("title", "x", "stage title 'x' is not a stage name"),
        *LATE_FAULTS,
        ("--before", "S-9", "no stage 'S-9'"),
    ],
    "task --imported": [
        ("--owner", None, "owner is required"),
        ("--status", "staged", "--status staged"),
        ("--because", "b", "'x' is a task: --then"),
        ("--source", None, "--imported needs --source"),
        ("--date", "x", "--date 'x'"),
        ("--before", "S-9", "--before/--after: only"),
        *LATE_FAULTS,
    ],
}


def test_add_with_two_faults_names_the_same_one_first() -> None:  # crit70 finding 2
    """Of two faults rk add names the one that stands first in ADD_FAULTS. That is the
    order it had before its checks were put into a class per type; they had moved a
    decision's owner and reasons, the name of a stage and --commit to other places."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for kind, faults in ADD_FAULTS.items():
            typ, *flags = kind.split()
            good: dict[str, str | None] = {
                "title": "software-x" if typ == "stage" else "x",
                "--owner": "user", "--desc": "d", "--note": "n",
            }
            if typ == "decision":
                good.update({"--then": "nothing:n", "--because": "b"})
            if flags:
                good["--source"] = "A:1"
            for (one, a, said), (two, b, _) in itertools.combinations(faults, 2):
                if one == two:
                    continue
                call: dict[str, str | None] = {**good, one: a, two: b}
                title: str = str(call.pop("title"))
                options: list[str] = [
                    x for k, v in call.items() if v is not None for x in (k, v)
                ]
                out: str = raw_refused(repo, "add", typ, title, *flags, *options)
                assert said in out.splitlines()[0], (kind, one, two, out)


def test_supersede_requires_desc() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        assert lrun(repo, "add", "decision", "old", "--owner", "user")[0] == 0
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        argv: list[str] = ["supersede", "D-1", "new", "--owner", "user", *FOLLOW]
        for extra in ([], ["--desc", ""], ["--desc", "  "]):
            code, out, err = raw_err(repo, *argv, *extra)
            assert code == 1 and "--desc" in out, (extra, code, out)
            assert (repo / CONST.LEDGER_REL).read_bytes() == before, extra
        code, out, err = raw_err(repo, *argv, "--desc", "Replaces the old one.")
        assert code == 0, (out, err)
        e: Entry = STORE.load(repo)["D-2"]
        assert e.desc == "Replaces the old one." and e.extra["supersedes"] == "D-1", e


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
def git_spy(fail: str = "") -> Iterator[list[list[str]]]:
    """Every git argument list rk runs (after -C DIR); `fail`: the first two
    words of a call ("worktree remove") answered with exit 1, not run."""
    calls: list[list[str]] = []
    real: Callable[..., subprocess.CompletedProcess[bytes] | None] = GIT._git_run

    def spy(
        repo: Path, args: list[str], stdin: bytes = b""
    ) -> subprocess.CompletedProcess[bytes] | None:
        calls.append(list(args))
        if fail and " ".join(args[:2]) == fail:
            return subprocess.CompletedProcess(args, 1, b"", b"boom\n")
        return real(repo, args, stdin)

    GIT._git_run = spy
    try:
        yield calls
    finally:
        GIT._git_run = real


def test_teardown_run_line_follows_harness() -> None:
    """DB-238: where the guard asks, the claude-code text stays byte-identical;
    under none nothing asks, so the line says to get the user's yes first."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        td_branch(repo, "t/T-1", wt=False)
        lrun(repo, "close", "T-1", "--note", "ok")
        base: str = "run it: rk teardown T-1 --base main --run"
        for harness, tail in (
            ("claude-code", "   (the user is asked once)"),
            ("none", "   (no guard asks here: get the user's yes first)"),
            ("no-such-tool", "   (no guard asks here: get the user's yes first)"),
            ("codex", "   (Codex cannot ask: the user runs this line)"),  # F2
            ("opencode", "   (the user is asked once)"),  # D-485: delete guard enforced
            ("vibe", "   (Vibe cannot ask: the user runs this line)"),
        ):
            code, out = td(repo, "T-1", harness=harness)
            assert code == 0 and out.splitlines()[-1] == base + tail, (harness, out)
        # DB-240 m2: the tool detected from the session variables, no RK_HARNESS
        asked: str = "   (the user is asked once)"
        codex: str = "   (Codex cannot ask: the user runs this line)"
        advisory: str = "   (no guard asks here: get the user's yes first)"
        for kv, tail in (({"CLAUDE_CODE_SESSION_ID": "s"}, asked),
                         ({"CODEX_THREAD_ID": "t"}, codex),
                         ({"OPENCODE_SESSION_ID": "ses_t"}, asked),
                         ({"VIBE_SESSION": "1"},
                          "   (Vibe cannot ask: the user runs this line)"),
                         ({}, advisory)):
            with env(**{"CLAUDE_CODE_SESSION_ID": None, "CODEX_THREAD_ID": None,
                        "OPENCODE_SESSION_ID": None, "VIBE_SESSION": None, **kv}):
                code, out = td(repo, "T-1", harness=None)
                assert code == 0 and out.splitlines()[-1] == base + tail, (kv, out)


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
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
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
        assert (repo / CONST.LEDGER_REL).read_bytes() == before  # no ledger event
        assert all(has_ref(repo, f"refs/heads/t/T-{n}") for n in (1, 2, 3))


def test_teardown_keeps_implied_branch() -> None:
    """R1 (arch2-r2 B): an unfinished task's branch is the recorded one, else its
    implied t/<id>: both are kept. The R1 reason comes before `no branch` (I1
    order R1, R4, R2, R3, R5)."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        td_branch(repo, "t/T-1")  # clean worktree, tip on main
        lrun(repo, "start", "T-1")  # running, records no branch
        lrun(repo, "start", "T-2", "--branch", "t/T-1")
        lrun(repo, "close", "T-2", "--note", "ok")
        h1: str = tip(repo, "t/T-1")
        why: str = "why: T-1 (running) works on branch t/T-1"
        code, out = td(repo, "--branch", "t/T-1")  # arch2 probe 1
        assert code == 0 and out.splitlines()[1] == (
            f"KEEP   t/T-1  branch t/T-1 {h1}  worktree pm/worktrees/t-T-1  {why}"
        ), out
        code, out = td(repo)  # arch2 probe 2: T-2 (closed) recorded t/T-1
        assert code == 0 and out.splitlines()[1] == (
            f"KEEP   T-2  branch t/T-1 {h1}  worktree pm/worktrees/t-T-1  {why}"
        ), out
        assert "run it:" not in out, out
        lrun(repo, "start", "T-3")  # running, and no branch t/T-3 exists
        code, out = td(repo, "T-3")
        assert code == 0 and out.splitlines()[1] == (
            "KEEP   T-3  branch t/T-3 -  worktree -  why: T-3 is running"
        ), out


def test_teardown_keeps_nested_worktree() -> None:
    """R3 (crit5 B1): a worktree that holds another listed worktree (here in its
    ignored pm/worktrees/, made from inside it with a relative path) is kept, so
    the inner one's uncommitted files survive."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt1: Path = td_branch(repo, "t/T-1")
        lrun(repo, "close", "T-1", "--note", "ok")  # done, merged, clean
        git(wt1, "worktree", "add", "-q", "-b", "t/T-2", "pm/worktrees/t-T-2")
        draft: Path = wt1 / "pm" / "worktrees" / "t-T-2" / "draft.txt"
        draft.write_text("x")
        h1: str = tip(repo, "t/T-1")
        want: str = (
            f"KEEP   T-1  branch t/T-1 {h1}  worktree pm/worktrees/t-T-1  why: "
            "worktree holds another worktree: pm/worktrees/t-T-1/pm/worktrees/t-T-2"
        )
        code, out = td(repo)
        assert code == 0 and out.splitlines()[1] == want, out
        code, out = td(repo, "T-1", "--run")
        assert code == 0 and out.splitlines()[0] == want.replace("KEEP  ", "kept  "), out
        assert draft.is_file() and has_ref(repo, "refs/heads/t/T-1")


def test_teardown_newline_path() -> None:
    """m3 (crit5): `worktree list --porcelain -z` reads a worktree path that
    holds a newline whole, so its row is judged and removed like any other."""
    if stand.WINDOWS:
        print("SKIP test_teardown_newline_path: no newline in a Windows path")
        return
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt: Path = repo / "pm" / "worktrees" / "a\nb"
        git(repo, "worktree", "add", "-q", "-b", "t/T-1", str(wt))
        lrun(repo, "close", "T-1", "--note", "ok")
        code, out = td(repo, "T-1")
        assert code == 0 and out.splitlines()[1].startswith("REMOVE T-1"), out
        code, out = td(repo, "T-1", "--run")
        assert code == 0 and out.startswith("removed T-1"), out
        assert not wt.exists() and not has_ref(repo, "refs/heads/t/T-1")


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


def test_teardown_git_before_2_36() -> None:
    """DB-203: a git older than 2.36 refuses `worktree list --porcelain -z`;
    teardown reads the plain list then, and a repo without odd paths is torn
    down as usual."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt1: Path = td_branch(repo, "t/T-1")
        wt2: Path = td_branch(repo, "t/T-2")  # open: kept
        lrun(repo, "close", "T-1", "--note", "ok")
        old: Path = old_git(Path(d))
        with env(PATH=f"{old}{os.pathsep}{os.environ['PATH']}"):
            with git_spy() as calls:
                code, out = td(repo, "T-1", "T-2")
            assert code == 0, out
            rows: list[str] = out.splitlines()[1:3]
            assert rows[0].startswith("REMOVE T-1"), out
            assert rows[1].startswith("KEEP   T-2") and rows[1].endswith("is open"), out
            lists: list[list[str]] = [c for c in calls if c[:2] == ["worktree", "list"]]
            assert lists == [["worktree", "list", "--porcelain", "-z"],
                             ["worktree", "list", "--porcelain"]], calls
            code, out = td(repo, "T-1", "--run")
        assert code == 0 and out.startswith("removed T-1"), out
        assert not wt1.exists() and not has_ref(repo, "refs/heads/t/T-1")
        assert wt2.is_dir() and has_ref(repo, "refs/heads/t/T-2")


def test_teardown_git_before_2_36_skips_stray_file() -> None:
    """DB-214 (crit8 D v2 m4): a file in .git/worktrees (a .DS_Store) is no
    worktree record, as git itself skips it: the plain list is still read and
    the finished task torn down."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt1: Path = td_branch(repo, "t/T-1")
        lrun(repo, "close", "T-1", "--note", "ok")
        (repo / ".git" / "worktrees" / ".DS_Store").write_bytes(b"\x00\x01")
        old: Path = old_git(Path(d))
        with env(PATH=f"{old}{os.pathsep}{os.environ['PATH']}"):
            code, out = td(repo, "T-1")
            assert code == 0 and out.splitlines()[1].startswith("REMOVE T-1"), out
            code, out = td(repo, "T-1", "--run")
        assert code == 0 and out.startswith("removed T-1"), out
        assert not wt1.exists() and not has_ref(repo, "refs/heads/t/T-1")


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


def test_teardown_other_list_failure_does_not_fall_back() -> None:
    """crit8 m1: only git's usage error for -z (git < 2.36) leads to the plain
    list; any other failure of the -z call stops teardown as before."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt1: Path = td_branch(repo, "t/T-1")
        lrun(repo, "close", "T-1", "--note", "ok")
        old: Path = old_git(Path(d), z_exit=128)
        with env(PATH=f"{old}{os.pathsep}{os.environ['PATH']}"):
            with git_spy() as calls:
                code, out = td(repo, "T-1", "--run")
        assert code == 1 and "git worktree list failed" in out, out
        assert ["worktree", "list", "--porcelain"] not in calls, calls
        assert wt1.is_dir() and has_ref(repo, "refs/heads/t/T-1")


def test_teardown_keeps_branch_in_two_worktrees() -> None:
    """R4 (DB-202): a branch checked out in two worktrees (`git worktree add -f`)
    is kept, both worktrees stay."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wt1: Path = td_branch(repo, "t/T-1")
        wt2: Path = repo / "pm" / "worktrees" / "t-T-1-again"
        git(repo, "worktree", "add", "-q", "-f", str(wt2), "t/T-1")
        lrun(repo, "close", "T-1", "--note", "ok")
        want: str = (
            f"KEEP   T-1  branch t/T-1 {tip(repo, 't/T-1')}  worktree "
            "pm/worktrees/t-T-1  why: checked out in more than one worktree"
        )
        code, out = td(repo)
        assert code == 0 and out.splitlines()[1] == want, out
        code, out = td(repo, "T-1", "--run")
        assert code == 0 and out.splitlines()[0] == want.replace("KEEP  ", "kept  "), out
        assert wt1.is_dir() and wt2.is_dir() and has_ref(repo, "refs/heads/t/T-1")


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
        for args in (["push"], ["worktree", "prune"], ["gc"], ["fetch"],
                     ["worktree", "remove", "--force", str(wt2)],
                     ["branch", "-d", "t/T-2"], ["branch", "-D", "--", "x"],
                     ["branch", "-D", "-r", "origin/t/T-3"], ["worktree", "list"],
                     ["worktree", "list", "-z", "--porcelain"]):
            try:
                GIT.git_teardown(repo, args)
            except ValueError:
                continue
            raise AssertionError(f"teardown runner ran git {args}")


def test_teardown_lists_ignored_keeps_waste() -> None:
    """R5 (D-335): the plan names a worktree's ignored entries; a non-empty
    WASTE/ or pm/waste/ keeps it."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        wts: list[Path] = [td_branch(repo, f"t/T-{n}") for n in (1, 2, 3, 4)]
        (wts[0] / ".venv").mkdir()
        (wts[0] / ".venv" / "x").write_text("x")
        (wts[1] / "pm" / "waste").mkdir(parents=True)
        (wts[1] / "pm" / "waste" / "a.txt").write_text("x")
        (wts[2] / "WASTE").mkdir()
        (wts[2] / "WASTE" / "b.txt").write_text("x")
        (wts[3] / "pm" / "waste").mkdir(parents=True)  # empty: no waste
        for n in (1, 2, 3, 4):
            lrun(repo, "close", f"T-{n}", "--note", "ok")
        lines: list[str] = td(repo)[1].splitlines()
        assert lines[1].endswith("worktree pm/worktrees/t-T-1  ignored: .venv/"), lines
        assert lines[2].endswith("why: worktree holds waste in pm/waste/"), lines
        assert lines[3].endswith("why: worktree holds waste in WASTE/"), lines
        assert lines[4].startswith("REMOVE T-4") and "ignored" not in lines[4], lines
        code, out = td(repo, "T-1", "--run")
        assert code == 0 and out.startswith("removed T-1: worktree"), out
        assert not wts[0].exists() and wts[1].is_dir()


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
        before: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        with git_spy() as calls:
            code, out = td(repo, "T-1", "T-2", "T-3")
        assert code == 0 and out.splitlines()[-1] == (
            "run it: rk teardown T-1 T-2 --base main" + RUN_TAIL
        ), out
        assert calls and all(
            c[0] in GIT.GIT_READ or c == ["worktree", "list", "--porcelain", "-z"]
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
        assert (repo / CONST.LEDGER_REL).read_bytes() == before


def test_teardown_branch_selector() -> None:
    """D-336: --branch NAME... takes explicitly named branches without a task,
    under R2 to R5 and R7 as tasks are."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        td_branch(repo, "t/T-1", wt=False)
        lrun(repo, "close", "T-1", "--note", "ok")  # not selected: --branch only
        td_branch(repo, "lane-a", wt=False)
        td_branch(repo, "lane-b", ahead=True)
        ha, hb = tip(repo, "lane-a"), tip(repo, "lane-b")
        code, out = td(repo, "--branch", "lane-a", "lane-b", "nope")
        assert (code, out.splitlines()) == (0, [
            "teardown plan, base main: 1 remove, 2 keep",
            f"REMOVE lane-a  branch lane-a {ha}  worktree -",
            f"KEEP   lane-b  branch lane-b {hb}  worktree pm/worktrees/lane-b  why: "
            "1 commit not on main",
            "KEEP   nope  branch nope -  worktree -  why: no branch nope",
            "run it: rk teardown --branch lane-a --base main" + RUN_TAIL,
        ]), out
        code, out = td(repo, "--branch", "a b")
        assert code == 1 and "--branch a b: not a branch name" in out, out
        code, out = td(repo, "--branch", "lane-a", "--run")
        assert code == 0 and out.splitlines()[0] == (
            f"removed lane-a: branch lane-a (was {ha})"
        ), out
        assert not has_ref(repo, "refs/heads/lane-a") and has_ref(repo, "refs/heads/t/T-1")


# ---- the same number on two computers (T-501, D-642, D-646) ------------------


@contextlib.contextmanager
def clock() -> Iterator[None]:
    """Each new ledger line is a minute later than the one before (from 10:00), so
    the order of a test's commands says which of two entries is the earlier one."""
    real: Callable[..., dict[str, object]] = MODEL.make_event
    minute: Iterator[int] = itertools.count()

    def ticking(
        who: str, ev: str, eid: str, fields: dict[str, object]
    ) -> dict[str, object]:
        out: dict[str, object] = real(who, ev, eid, fields)
        h, m = divmod(next(minute), 60)
        out["ts"] = f"2026-12-22T{10 + h}:{m:02}:00+01:00"
        return out

    MODEL.make_event = ticking
    try:
        yield
    finally:
        MODEL.make_event = real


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
    (start / ".gitattributes").write_text("pm/ledger.jsonl merge=union\n")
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
        for e in STORE.load(repo).values()
    }


def same_view(a: Path, b: Path) -> dict[str, tuple[object, ...]]:
    """A pulls what B pushed: both show the same entries in as many numbers, the next
    command repairs nothing more and doctor finds nothing hard."""
    pull(a, "merge")
    for repo in (a, b):
        raw: bytes = (repo / CONST.LEDGER_REL).read_bytes()
        rk_run(repo, "list")  # it may tell what the pull brought
        assert (repo / CONST.LEDGER_REL).read_bytes() == raw
        assert "two entries were" not in rk_run(repo, "list")
        assert "HARD" not in rk_run(repo, "doctor"), rk_run(repo, "doctor")
    assert view(a) == view(b), (view(a), view(b))
    assert len(view(a)) == len(STORE.load(a))
    return view(a)


def test_double_number_merge_rebase_autostash() -> None:
    """Both computers log T-1 and a decision carried out by it. However they sync,
    and whichever entry is the earlier one: it keeps the number, the later one gets
    the next free one, each decision points to its own task, no line is rewritten."""
    for how, a_first in itertools.product(HOWS, (True, False)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            for repo, who in ((a, "one"), (b, "two")) if a_first else (
                (b, "one"), (a, "two")
            ):
                log_task(repo, f"task {who}")
                rk_run(repo, "add", "decision", f"decision {who}", "--owner", "user",
                       "--then", "T-1", "--because", "x", "--desc", "d")
            push(a)
            pull(b, how)
            old: bytes = (b / CONST.LEDGER_REL).read_bytes()
            out: str = rk_run(b, "list")
            assert 'two entries were T-1: "task two" (added later) is now T-2' in out
            assert 'two entries were D-1: "decision two" (added later) is now D-2' in (
                out
            ), out
            assert (b / CONST.LEDGER_REL).read_bytes().startswith(old), "a line changed"
            push(b)
            assert same_view(a, b) | {"01-paper-x": ()} == {
                "01-paper-x": (),
                "task one": ("T-1", "open", [], None, "lead"),
                "task two": ("T-2", "open", [], None, "lead"),
                "decision one": ("D-1", "done", ["T-1"], "T-1", "user"),
                "decision two": ("D-2", "done", ["T-2"], "T-2", "user"),
            }, (how, a_first, view(a))
            shown: str = rk_run(a, "show", "T-2")
            assert "was: T-1 until 2026-12-22" in shown, shown
            assert "add type=task, title=task two" in shown, shown  # its own history


def test_doctor_help_names_the_repair() -> None:
    """rk doctor reads only, but a number used twice is repaired before it reads."""
    helped: str = " ".join(rk_run(Path("."), "doctor", "--help").split())
    said: str = "a number used twice is repaired first, as by every rk command"
    assert said in helped, helped
    assert said in " ".join(str(rk.__doc__).split()), "the usage of rk"


def test_line_behind_the_second_add() -> None:
    """A works on its T-1 while B's repair is already pushed: after A's pull that
    line still means A's task, whichever of the two moved, and a line A writes after
    the pull means the task that has the number now."""
    for how, a_first in itertools.product(HOWS, (True, False)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            for repo, title in ((a, "A's"), (b, "B's")) if a_first else (
                (b, "B's"), (a, "A's")
            ):
                log_task(repo, title)
            push(a)
            pull(b, how)
            rk_run(b, "list")
            push(b)
            close_task(a, "T-1")  # before A's pull: its own
            pull(a, how)
            now: dict[str, tuple[object, ...]] = view(a)
            assert (now["A's"][1], now["B's"][1]) == ("done", "open"), (how, now)
            rk_run(a, "set", "T-1", "--owner", "ann")  # who has the number now
            push(a)
            now = same_view(b, a)
            assert now["A's" if a_first else "B's"][4] == "ann", (how, now)
            assert now["B's" if a_first else "A's"][:2] == (
                "T-2", "open" if a_first else "done"
            ), (how, now)


def test_new_number_taken_on_the_other_computer() -> None:
    """A gives B's task the number T-2 and works on it; B meanwhile logs a T-2 of its
    own and closes it. Each line stays with the entry its writer meant."""
    for how in HOWS:
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            log_task(a, "A's")
            log_task(b, "B's")
            push(b)
            pull(a, how)
            rk_run(a, "set", "T-2", "--owner", "ann")  # repairs first: B's is T-2
            push(a)
            log_task(b, "B's second")
            close_task(b, "T-2")
            pull(b, how)
            assert '"B\'s second" (added later) is now T-3' in rk_run(b, "list")
            push(b)
            now: dict[str, tuple[object, ...]] = same_view(a, b)
            assert now["A's"] == ("T-1", "open", [], None, "lead"), (how, now)
            assert now["B's"] == ("T-2", "open", [], None, "ann"), (how, now)
            assert now["B's second"] == ("T-3", "done", [], None, "lead"), (how, now)


def test_repair_on_both_sides() -> None:
    """Both computers hold both entries and repair before they sync again: one
    result. Also when they chose different numbers, since one had a T-2 already."""
    for how, more in itertools.product(("merge", "rebase"), (False, True)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            log_task(a, "A's")
            push(a)
            log_task(b, "B's")
            commit_all(b)
            if more:
                log_task(b, "B's second")  # not committed: A does not get it
            git(b, "pull", "-q", *HOWS["autostash"])
            git(b, "push", "-q")  # nobody ran rk since the pull
            pull(a, "merge")
            rk_run(a, "set", "T-2", "--owner", "ann")
            mine: str = "T-3" if more else "T-2"  # B's number for the same task
            close_task(b, mine)
            assert view(b)["B's"][:2] == (mine, "done"), view(b)
            push(a)
            pull(b, how)
            rk_run(b, "list")
            push(b)
            now: dict[str, tuple[object, ...]] = same_view(a, b)
            assert now["A's"] == ("T-1", "open", [], None, "lead"), (how, now)
            assert now["B's"] == ("T-2", "done", [], None, "ann"), (how, now)
            if more:
                assert now["B's second"][1] == "open", (how, now)
                assert now["B's second"][0] not in ("T-1", "T-2"), (how, now)


def test_double_again_after_a_repair() -> None:
    """Three computers: B and C each repair alone, and B's new number is one that C
    has given already. The next repair settles it; all three end the same."""
    for how in HOWS:
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            c: Path = Path(d) / "C"
            git(Path(d), "clone", "-q", str(Path(d) / "hub.git"), str(c))
            for repo, title in ((a, "A's"), (b, "B's"), (c, "C's"), (c, "C's second")):
                log_task(repo, title)
            push(a)
            pull(b, how)
            assert "\"B's\" (added later) is now T-2" in rk_run(b, "list")
            pull(c, how)
            assert "\"C's\" (added later) is now T-3" in rk_run(c, "list")
            push(b)
            pull(c, how)
            out: str = rk_run(c, "list")
            assert "were T-2: \"C's second\" (added later) is now T-4" in out, out
            push(c)
            pull(b, how)
            assert view(b) == same_view(a, c), (how, view(b))
            assert {k: v[0] for k, v in view(a).items()} == {
                "01-paper-x": "S-1", "A's": "T-1", "B's": "T-2", "C's": "T-3",
                "C's second": "T-4",
            }, (how, view(a))


def test_work_before_the_pull() -> None:
    """Three computers each log a decision with a task made for it (one write whose
    two lines name each other); the third goes on with its task before it pulls."""
    for how in HOWS:
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            c: Path = Path(d) / "C"
            git(Path(d), "clone", "-q", str(Path(d) / "hub.git"), str(c))
            for repo in (a, b, c):
                rk_run(repo, "add", "decision", f"decision {repo.name}", "--owner",
                       "user", "--because", "x", "--desc", "d", "--then-task",
                       f"task {repo.name}")
            push(a)
            pull(b, how)
            rk_run(b, "list")
            push(b)
            close_task(c, "T-1")
            pull(c, how)
            rk_run(c, "set", "T-1", "--owner", "ann")  # repairs first: A's task
            push(c)
            pull(b, "merge")
            assert view(b) == same_view(a, c) == {
                "01-paper-x": ("S-1", "open", [], None, "lead"),
                "decision A": ("D-1", "done", ["T-1"], "T-1", "user"),
                "decision B": ("D-2", "done", ["T-2"], "T-2", "user"),
                "decision C": ("D-3", "done", ["T-3"], "T-3", "user"),
                "task A": ("T-1", "open", ["D-1"], None, "ann"),
                "task B": ("T-2", "open", ["D-2"], None, "lead"),
                "task C": ("T-3", "done", ["D-3"], None, "lead"),
            }, (how, view(a))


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
                x["on"] for x in jl(a) if x["f"].get("result")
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
                e: Entry = STORE.load(repo)["S-2"]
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
                    core_stage.changed_since_check(STORE.read_events(repo), e) == []
                ), e


def test_a_check_goes_by_time() -> None:  # D-655
    """A checks a result; B replaces a decision it rests on, after the check or before
    it. Only the first ends the check, whichever lines git puts first."""
    for how, after in itertools.product(HOWS, (True, False)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            log_decision(a, "use A")
            push(a)
            pull(b, how)

            def check() -> None:
                rk_run(a, "stage-result", "S-1", "--file", text_file(a, "A won (D-1)."))
                rk_run(a, "stage-result", "S-1", "--who", "crit1", "--verdicts",
                       text_file(a, "supported"))

            def replace() -> None:
                rk_run(b, "supersede", "D-1", "use B", "--owner", "user", "--then",
                       "nothing:n", "--because", "x", "--desc", "d")

            for step in (check, replace) if after else (replace, check):
                step()
            push(a)
            pull(b, how)
            log_decision(b, "ok", "--link", "S-1")
            code, out = lrun_raw(b, "stage-close", "S-1", "--sign-off", "D-3")
            assert (code == 1) is after, (how, after, out)
            assert ("(D-1 superseded by D-2)" in out) is after, (how, after, out)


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
                assert core_stage.result_gap(STORE.load(repo)["S-1"]) == "", (how, repo)
            push(a)
            pull(b, how)
            rk_run(b, "list")
            push(b)
            same_view(a, b)
            for repo in (a, b):
                e: Entry = STORE.load(repo)["S-1"]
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


def test_a_check_that_names_no_draft_does_not_count() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        why_stage(repo)
        result(repo, "--file", text_file(repo, "a (D-1)"))
        STORE.append(repo, lambda s: [MODEL.make_event(
            "crit1", "set", "S-1", {"result_check": "supported", "check_by": "crit1"})])
        assert "not checked" in core_stage.result_gap(STORE.load(repo)["S-1"])


def test_a_sign_off_goes_by_time() -> None:  # D-655
    """A reopens a closed stage; the user signs it off on B, after that or before it.
    Only the later sign-off closes it again, whichever lines git puts first."""
    for how, after in itertools.product(HOWS, (True, False)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            log_decision(a, "ok", "--link", "S-1")
            close: tuple[str, ...] = ("stage-close", "S-1", "--unchecked", "w")
            rk_run(a, *close, "--sign-off", "D-1")
            push(a)
            pull(b, how)

            def reopen() -> None:
                rk_run(a, "reopen", "S-1", "--note", "more to do")

            def sign() -> None:
                log_decision(b, "ok again", "--link", "S-1")

            for step in (reopen, sign) if after else (sign, reopen):
                step()
            push(a)
            pull(b, how)
            code, out = lrun(b, *close, "--sign-off", "D-2")
            assert (code == 0) is after, (how, after, out)
            assert ("D-2 was logged before S-1 was reopened" in out) is not after, out


def test_a_stage_signed_off_on_both_computers() -> None:  # T-722
    """Both computers close S-1, each with its own sign-off: the stage keeps the two, so
    neither can be made an event or be named as what the stage was opened from."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        write_lines(
            repo, raw_add("S-1", "10:00", "01-paper-x"),
            *(raw_add(i, at, i, type="decision", status="done", owner="user",
                      links=["S-1"]) for i, at in (("D-1", "10:01"), ("D-2", "10:02"))),
            *(raw_line("S-1", at, status="done", note="closed", links=[i], signed_off=i)
              for i, at in (("D-1", "10:03"), ("D-2", "10:04"))),
        )
        assert STORE.load(repo)["S-1"].extra["signed_off"] == "D-1, D-2"
        for i in ("D-1", "D-2"):
            assert "it signed off S-1" in refused(repo, "set", i, "--type", "event")
            assert f"{i} signed S-1 off" in refused(
                repo, "stage-result", "S-1", "--afterwards", "--from", i
            )


def test_pull_of_a_stage_closed_on_both_computers() -> None:  # T-728
    """Both computers close S-1 before they sync, for the first time or after a reopen.
    With the kit's .gitattributes git does not stop on the stage's LEDGER.md; the next
    rk command makes the file from the ledger, says so once, and both computers have
    the same one."""
    rel: str = "pm/stages/01-paper-x/LEDGER.md"
    close: tuple[str, ...] = ("stage-close", "S-1", "--unchecked", "w", "--sign-off")
    for how, again in itertools.product(HOWS, (False, True)):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            (a / ".gitattributes").write_bytes(
                (kit_files.TEMPLATE_DIR / "gitattributes").read_bytes()
            )
            if again:
                log_decision(a, "first", "--link", "S-1")
                rk_run(a, *close, "D-1")
                rk_run(a, "reopen", "S-1", "--note", "more to do")
            push(a)
            pull(b, "merge")
            for repo in (a, b):
                log_decision(repo, f"ok {repo.name}", "--link", "S-1")
                rk_run(repo, *close, "D-2" if again else "D-1")
            push(a)
            if how == "autostash":  # git never pulls over a file it does not know
                git(b, "add", rel)
            pull(b, how)
            said: str = f"{rel} was made anew"
            assert said in rk_run(b, "list"), (how, again)
            assert said not in rk_run(b, "list"), (how, again)
            events: list[Any] = STORE.read_events(b)
            text: str = (b / rel).read_text(encoding="utf-8")
            assert text == RECORD.render_stage_record(events, "S-1"), (how, again, text)
            assert "ok A" in text and "ok B" in text, text
            push(b)
            same_view(a, b)
            assert (a / rel).read_text(encoding="utf-8") == text, (how, again)
            assert "made anew" not in rk_run(a, "list"), (how, again)


def test_a_record_with_conflict_marks_is_left_alone() -> None:  # T-728
    """A project without the new .gitattributes line: git stops on LEDGER.md, and what
    the user has to settle there stays as git wrote it."""
    with tempfile.TemporaryDirectory() as d, clock():
        repo: Path = two_computers(Path(d))[0]
        log_decision(repo, "ok", "--link", "S-1")
        rk_run(repo, "stage-close", "S-1", "--unchecked", "w", "--sign-off", "D-1")
        path: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
        text: str = path.read_text(encoding="utf-8")
        marked: str = f"<<<<<<< HEAD\n{text}=======\n{text}>>>>>>> theirs\n"
        path.write_text(marked, encoding="utf-8")
        assert "made anew" not in rk_run(repo, "list")
        assert path.read_text(encoding="utf-8") == marked


def test_a_record_made_anew_by_a_hook_is_told() -> None:  # T-746
    """The hook of a session start is often the first rk after a pull, and what it says
    is dropped: the next command tells of the record it made anew, once."""
    said: str = "pm/stages/01-paper-x/LEDGER.md was made anew"
    for shows in ("session-start", "list"):
        with tempfile.TemporaryDirectory() as d, clock():
            repo: Path = two_computers(Path(d))[0]
            log_decision(repo, "ok", "--link", "S-1")
            rk_run(repo, "stage-close", "S-1", "--unchecked", "w", "--sign-off", "D-1")
            path: Path = repo / "pm/stages/01-paper-x/LEDGER.md"
            text: str = path.read_text(encoding="utf-8")
            path.write_text(text * 2, encoding="utf-8")  # as merge=union leaves it
            with env(RK_HOOK_CALL="1"):  # its stderr is dropped
                rk_run(repo, "token")
            assert path.read_text(encoding="utf-8") == text
            assert rk_run(repo, shows).count(said) == 1, shows
            assert said not in rk_run(repo, "list") + rk_run(repo, "session-start")


def test_a_record_that_cannot_be_written_stops_no_other() -> None:  # T-746
    """Two records that git joined, and the first cannot be written: the second is made
    anew and told, and the first by the next command that can."""
    with tempfile.TemporaryDirectory() as d, clock():
        repo: Path = two_computers(Path(d))[0]
        log_decision(repo, "why", "--link", "S-1")
        rk_run(repo, "add", "stage", "paper-y", "--open", "--desc", "d", *WHY)
        (repo / "pm/stages/02-paper-y/BRIEF.md").write_text("x\n")
        paths: list[Path] = []
        texts: list[str] = []
        for n, name in ((1, "01-paper-x"), (2, "02-paper-y")):
            log_decision(repo, f"ok {n}", "--link", f"S-{n}")
            rk_run(repo, "stage-close", f"S-{n}", "--unchecked", "w",
                   "--sign-off", f"D-{n + 1}")
            paths.append(repo / "pm/stages" / name / "LEDGER.md")
            texts.append(paths[-1].read_text(encoding="utf-8"))
        for path, text in zip(paths, texts):
            path.write_text(text * 2, encoding="utf-8")
        block: Path = paths[0].with_name("LEDGER.md.tmp")
        block.mkdir()  # a folder where rk writes first: no file can be made there
        out: str = rk_run(repo, "list")
        assert out.count("was made anew") == 1 and "02-paper-y/LEDGER.md was" in out, out
        assert [p.read_text(encoding="utf-8") for p in paths] == [texts[0] * 2, texts[1]]
        block.rmdir()
        out = rk_run(repo, "list")
        assert out.count("was made anew") == 1 and "01-paper-x/LEDGER.md was" in out, out
        assert [p.read_text(encoding="utf-8") for p in paths] == texts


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
                assert last["f"].pop("signed_off") == "D-1", last
                last["f"]["note"] = "closed; sign-off D-1"
                write_lines(b, *lines, last)
            push(a)
            pull(b, how)
            rk_run(b, "list")
            e: Entry = STORE.load(b)["S-1"]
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
            e = STORE.load(b)["S-1"]
            assert e.extra["signed_off"] == ("D-3" if old else "D-2, D-3"), (how, e)
            assert e.extra["reason"] == "closed" and "D-3" not in e.note, (how, e)


def test_a_stage_reopened_on_both_computers() -> None:  # D-655
    """Both reopen a closed stage, B closes it again after that: it is closed on both,
    and its record holds what A did in it until then, and not what came later."""
    for how in HOWS:
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            log_decision(a, "ok", "--link", "S-1")
            close: tuple[str, ...] = ("stage-close", "S-1", "--unchecked", "w")
            rk_run(a, *close, "--sign-off", "D-1")
            push(a)
            pull(b, how)
            for repo in (b, a):
                rk_run(repo, "reopen", "S-1", "--note", f"more {repo.name}")
            log_task(a, "in time")
            rk_run(a, "close", "T-1", "--note", "ok", "--checked", "c")
            log_decision(b, "ok again", "--link", "S-1")
            rk_run(b, *close, "--sign-off", "D-2")
            rk_run(a, "add", "debt", "too late", "--note", "n", "--desc", "d",
                   "--stage", "S-1")
            push(a)
            pull(b, how)
            push(b)
            pull(a, "merge")
            for repo in (a, b):
                assert STORE.load(repo)["S-1"].status == "done"
                events: list[tuple[int, dict[str, Any]]] = STORE.read_events(repo)
                text: str = RECORD.render_stage_record(events, "S-1")
                line: dict[str, int] = {
                    f"{ev['f'].get('signed_off') or ev['f'].get('reason')}": n
                    for n, ev in events
                }
                last: int = line["D-1, D-2"]
                assert f"), {line['more B']} to {last} (" in text, (how, text)
                assert "## Reopened (1)" in text and "more B" in text, (how, text)
                assert "- T-1 task done (lead) in time" in text, (how, text)
                assert "- D-2 ok again" in text and "too late" not in text, (how, text)
                assert "DB-1 (after S-1) too late" not in rk_run(repo, "doctor")


def test_lists_go_by_time() -> None:  # D-655
    """After a pull, what is newest or last is so by its time, not by its line: rk
    recent, the history of an entry, the recent decisions, the lines of the viewer."""
    for how in HOWS:
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            log_task(a, "task")
            push(a)
            pull(b, how)
            for k, repo in enumerate((a, b, a, b, a)):
                rk_run(repo, "set", "T-1", "--owner", f"w{k}")
                log_decision(repo, f"rule {k}")
            push(a)
            pull(b, how)
            rk_run(b, "list")
            times: list[str] = [str(x[1]["ts"]) for x in STORE.read_events(b)]
            assert times == sorted(times), (how, times)
            shown: str = rk_run(b, "show", "T-1")
            assert re.findall(r"set owner=(w\d)", shown) == [
                "w0", "w1", "w2", "w3", "w4"], (how, shown)
            recent: list[str] = [
                x[:16] for x in rk_run(b, "recent", "-n", "9").splitlines()
            ]
            assert recent == sorted(recent, reverse=True), (how, recent)
            status: str = (b / CONST.STATUS_REL).read_text()
            assert re.findall(r"\) rule (\d)", status) == ["4", "3", "2", "1", "0"], (
                status
            )


def test_a_dropped_commit_on_two_computers() -> None:  # T-555
    """One computer takes a commit out, the other puts one in, neither knows of the
    other. The limit of DB-301: the commits are stored whole, so the later line holds
    on both after the pulls, without an error, and the history keeps both."""
    for how, first in itertools.product(HOWS, "AB"):
        with tempfile.TemporaryDirectory() as d, clock():
            a, b = two_computers(Path(d))
            log_task(a, "task")
            hashes: list[str] = []
            for name in ("one", "two"):
                (a / f"{name}.txt").write_text("1\n")
                commit_all(a)
                hashes.append(head_of(a)[:7])
            one, two = hashes
            rk_run(a, "set", "T-1", "--commit", one, "--commit", two)
            push(a)
            pull(b, how)
            (b / "three.txt").write_text("1\n")
            commit_all(b)
            three: str = head_of(b)[:7]
            for name in (first, "AB".strip(first)):
                if name == "A":
                    rk_run(a, "set", "T-1", "--commit-drop", one)
                else:
                    rk_run(b, "set", "T-1", "--commit", three)
            push(b)
            pull(a, how)
            push(a)
            pull(b, how)
            want: list[str] = [one, two, three] if first == "A" else [two]
            for repo in (a, b):
                e: Entry = STORE.load(repo)["T-1"]
                case: tuple[object, ...] = (how, first, e.commits, e.files)
                assert e.commits == want, case
                assert {x["commit"] for x in e.files} == {*want}, case
                history: str = rk_run(repo, "show", "T-1").partition("history:")[2]
                for stored in ([two], [one, two, three]):
                    assert f"commits={json.dumps(stored)}" in history, (case, history)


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


def write_lines(repo: Path, *lines: dict[str, object]) -> bytes:
    raw: bytes = "".join(json.dumps(x) + "\n" for x in lines).encode()
    (repo / CONST.LEDGER_REL).write_bytes(raw)
    return raw


def test_three_adds_and_a_stage() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        folders: list[str] = ["pm/stages/01-paper-x/", "pm/stages/01-paper-y/"]
        for f in folders:
            (repo / f).mkdir(parents=True)
        raw: bytes = write_lines(
            repo,
            raw_add("S-1", "10:00", "01-paper-x", "s1", refs=[folders[0]]),
            raw_add("T-1", "10:03", "third", "s1", stage="S-1"),
            raw_add("S-1", "10:01", "01-paper-y", "s2", refs=[folders[1]]),
            raw_add("T-1", "10:01", "first", "s2", stage="S-1"),
            raw_add("T-1", "10:02", "second", "s3"),
            raw_line("S-1", "10:09", "claim", "s2", session="s2"),
        )
        said: list[str] = STORE.repair_double(repo, "lead")
        assert said == [
            'two entries were S-1: "01-paper-y" (added later) is now S-2',
            'two entries were T-1: "second" (added later) is now T-2',
            'two entries were T-1: "third" (added later) is now T-3',
        ], said
        state: dict[str, Entry] = STORE.load(repo)
        assert {e.id: (e.title, e.stage) for e in state.values()} == {
            "S-1": ("01-paper-x", ""), "S-2": ("01-paper-y", ""),
            "T-1": ("first", "S-2"), "T-2": ("second", ""), "T-3": ("third", "S-1"),
        }, state
        assert [state[s].refs for s in ("S-1", "S-2")] == [[f] for f in folders]
        assert (state["S-1"].claim, state["S-2"].claim) == ("", "s2")
        assert all((repo / f).is_dir() for f in folders)
        assert (repo / CONST.LEDGER_REL).read_bytes().startswith(raw)
        assert STORE.repair_double(repo, "lead") == []  # nothing left to do
        assert "S-2" in (repo / CONST.STATUS_REL).read_text()


def test_old_lines_without_on() -> None:
    """Lines of an older kit do not say which entry they mean: the session decides,
    else the last of the entries that stands before the line."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        write_lines(
            repo,
            raw_add("T-1", "10:00", "one", "s1"),
            raw_line("T-1", "10:01", note="order: one"),
            raw_add("T-1", "10:02", "two", "s2"),
            raw_line("T-1", "10:03", sid="s1", owner="sid: one"),
            raw_line("T-1", "10:04", sid="s3", desc="order: two"),
            raw_add("D-1", "10:05", "says later", "s1", type="decision", status="done",
                    then="later: after T-1, T-1", links=["T-1"]),
            raw_add("D-2", "10:06", "says T-1", "s2", type="decision", status="done",
                    then="T-1, D-1", links=["T-1", "D-1"], supersedes="T-1",
                    superseded_by="T-1", follows="T-1", because="T-1"),
        )
        said: list[str] = STORE.repair_double(repo, "lead")
        assert said == [
            'two entries were T-1: "two" (added later) is now T-2',
        ], said
        assert group(doctor(repo)[1], CHECKS.G_GUESS) == [  # by their order alone
            'line 2 names T-1, counts for T-1 "one": if T-2 "two" was meant, rk set T-2 '
            "says it there (rk show T-1: what the line changed)",
            'line 5 names T-1, counts for T-2 "two": if T-1 "one" was meant, rk set T-1 '
            "says it there (rk show T-2: what the line changed)",
        ], doctor(repo)
        state: dict[str, Entry] = STORE.load(repo)
        one, two = state["T-1"], state["T-2"]
        assert (one.title, one.note, one.owner, one.desc) == (
            "one", "order: one", "sid: one", ""
        ), one
        assert (two.title, two.note, two.owner, two.desc) == (
            "two", "", "lead", "order: two"
        ), two
        assert state["D-1"].links == ["T-1"]
        assert state["D-1"].extra["then"] == "later: after T-1, T-1"  # text: as it is
        assert state["D-2"].links == ["T-2", "D-1"], state["D-2"]
        x: dict[str, str | bool] = state["D-2"].extra
        assert (x["then"], x["because"]) == ("T-2, D-1", "T-1"), x
        assert {x[k] for k in ("supersedes", "superseded_by", "follows")} == {"T-2"}


def test_on_without_an_add() -> None:
    """An `on` that is the key of no add counts as none: the order decides, rk says so
    and doctor lists the line, softly."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        one: dict[str, object] = raw_add("T-1", "10:00", "one")
        write_lines(
            repo, one, raw_add("T-1", "10:02", "two"),
            {**raw_line("T-1", "10:03", owner="ann"), "on": {"T-1": "00000000"}},
            {**raw_line("T-1", "10:04", desc="x"),
             "on": {"T-1": MODEL.line_key(one)[:8]}},
            {**raw_line("T-1", "10:05", note="y"), "on": {"T-1": [7]}},
        )
        assert len(STORE.repair_double(repo, "lead")) == 1
        assert [x[:37] for x in group(doctor(repo)[1], CHECKS.G_GUESS)] == [
            "lines 3, 5 name T-1, count for T-2 \"t"
        ], doctor(repo)
        state: dict[str, Entry] = STORE.load(repo)
        assert (state["T-1"].owner, state["T-1"].desc) == ("lead", "x"), state
        assert (state["T-2"].owner, state["T-2"].note) == ("ann", "y"), state
        code, out = doctor(repo)
        assert code == 0 and group(out, CHECKS.G_ON) == [
            "T-1 line 3", "T-1 line 5"
        ], out


def test_every_reader_repairs() -> None:
    """Whatever reads the ledger first after the pull repairs it and says so."""
    ui: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.viewer.answers"
    )
    double: tuple[dict[str, object], ...] = (
        raw_add("T-1", "10:00", "first task", "s1"),
        raw_add("T-1", "10:01", "second task", "s2"),
    )
    say: str = 'two entries were T-1: "second task" (added later) is now T-2'
    for argv in (
        ("list",), ("find", "task"), ("show", "T-2"), ("recent",), ("doctor",),
        ("search", "task"), ("story",), ("trace", "T-2"), ("brief",),
        ("index", "status"), ("session-start",), ("render",),
        ("close", "T-2", "--note", "ok", "--desc", "d"), ("pin", "T-2"),
        ("note", "list"),
    ):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = new_repo(Path(d))
            old: bytes = write_lines(repo, *double)
            out: str = rk_run(repo, *argv)
            new: bytes = (repo / CONST.LEDGER_REL).read_bytes()
            assert new.startswith(old), argv
            if argv[0] == "note":  # reads no ledger: nothing to repair yet
                assert new == old, out
                continue
            assert out.count(say) == 1, (argv, out)
            assert [e.title for e in STORE.load(repo).values()] == [
                "first task", "second task"
            ], argv
            assert say not in rk_run(repo, "list"), argv  # told once
    with tempfile.TemporaryDirectory() as d:  # it checks the ledger before it writes
        repo = new_repo(Path(d))
        write_lines(repo, raw_add("S-1", "09:00", "01-paper-x"), *double)
        code, out = rk._inproc(["stage-close", "S-1", "--repo", str(repo)], True)
        assert say in out and "duplicate id" not in out, out
    with tempfile.TemporaryDirectory() as d:  # the viewer, as `rk ui` runs it
        repo = new_repo(Path(d))
        write_lines(repo, *double)
        STORE.REPAIRS.start()
        try:
            entries: list[dict[str, Any]] = ui.payload(repo)["entries"]
        finally:
            STORE.REPAIRS.stop()
            STORE.REPAIRS.take()
        assert [(e["id"], e["title"]) for e in entries] == [
            ("T-1", "first task"), ("T-2", "second task")
        ], entries


def test_a_refused_ledger_is_not_repaired() -> None:  # DB-354
    """A number used twice in a ledger that has a broken line too: rk names that line
    and writes nothing, whichever of the two entries is the later one."""
    two: dict[str, object] = raw_add("T-2", "10:01", "sound")
    no_status: list[dict[str, object]] = [
        raw_line("T-2", at, "add", type="task", title="broken")
        for at in ("10:00", "10:02")
    ]
    for lines, why in (
        ((two, no_status[0]), "jsonl:3: an add needs type, title and status"),
        ((two, no_status[1]), "jsonl:3: an add needs type, title and status"),
        ((two, raw_add("T-2", "10:02", "other"), raw_line("T-9", "10:03", note="n")),
         "jsonl:4: set on unknown id T-9"),
    ):
        for argv in (
            ("list",), ("search", "sound"), ("doctor",), ("set", "T-1", "--note", "n")
        ):
            with tempfile.TemporaryDirectory() as d:
                repo: Path = new_repo(Path(d))
                old: bytes = write_lines(repo, raw_add("T-1", "09:00", "one"), *lines)
                with env(**GIT_ENV):
                    code, out = rk._inproc([*argv, "--repo", str(repo)], True)
                assert code != 0 and why in out, (argv, code, out)
                assert (repo / CONST.LEDGER_REL).read_bytes() == old, (argv, why)
                assert "is now T-" not in out, (argv, out)


def days_ago(days: float) -> str:
    return (datetime.now().astimezone() - timedelta(days=days)).isoformat()


def moved_ledger(repo: Path, days: float, *more: str) -> bytes:
    """The ledger as a pull brings it: T-1 of two computers, given T-2 (then the
    numbers `more`) on the other one `days` ago."""
    two: dict[str, object] = {**raw_add("T-1", "", "B's"), "ts": days_ago(days + 1)}
    return write_lines(
        repo, {**raw_add("T-1", "", "A's"), "ts": days_ago(days + 2)}, two,
        *({**raw_line("T-1", "", "renumber", to=to, lines=[MODEL.line_key(two)]),
           "ts": days_ago(days - k / 24)} for k, to in enumerate(("T-2", *more))),
    )


def test_each_computer_tells_once() -> None:
    """A number that changed on the other computer is told here too: once, by any
    command, not after 14 days, and by no rk whose words nobody reads."""
    say: str = 'two entries were T-1: "B\'s" (added later) is now T-2'
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d) / "a")
        raw: bytes = moved_ledger(repo, 13.9)
        assert rk_run(repo, "list").count(say) == 1
        assert say not in rk_run(repo, "list") + rk_run(repo, "show", "T-2")
        assert (repo / CONST.LEDGER_REL).read_bytes() == raw
        old: Path = new_repo(Path(d) / "old")
        moved_ledger(old, 14.1)
        assert say not in rk_run(old, "list")
        start: Path = new_repo(Path(d) / "start")
        moved_ledger(start, 1)
        with env(RK_HOOK_CALL="1"):  # its stderr is dropped: it does not count
            assert say not in rk_run(start, "list")
            assert rk_run(start, "session-start").count(say) == 1
        assert say not in rk_run(start, "list")
        here: Path = new_repo(Path(d) / "here")
        write_lines(
            here, raw_add("T-1", "10:00", "A's"), raw_add("T-1", "10:01", "B's")
        )
        with env(RK_HOOK_CALL="1"):  # a hook's command repairs it
            assert say not in rk_run(here, "list")
        assert rk_run(here, "list").count(say) == 1


def test_a_line_that_may_mean_another_entry() -> None:
    """A computer with an older kit goes on with T-1 while the other one gives its
    entry T-2. Its lines do not say so: they stay at T-1, and rk names them, both
    entries and what to type, once on each computer; doctor does so always."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))

        def old(
            eid: str, days: float, sid: str, ev: str = "set", **f: object
        ) -> dict[str, object]:
            return {**raw_line(eid, "", ev, sid, **f), "ts": days_ago(days)}

        one: Any = {**raw_add("T-1", "", "A's", "a"), "ts": days_ago(9)}
        two: Any = {**raw_add("T-1", "", "B's", "b"), "ts": days_ago(8)}
        event: Any = raw_add("D-1", "", "red", "c", type="decision", links=["T-1"])
        lines: list[Any] = [
            one, two,
            old("T-1", 1, "rk", "renumber", to="T-2", lines=[MODEL.line_key(two)]),
            old("T-1", 2, "b", note="n"),  # before the repair, arrived after it
            old("T-1", 0.5, "a", desc="by the session that logged A's"),
            old("T-1", 0.4, "b", status="done", reason="r"),
            {**event, "ts": days_ago(0.3)},
            old("T-1", 0.2, "c", owner="ann"),
            {**old("T-1", 0.1, "b", desc="x"), "on": {"T-1": MODEL.line_key(one)[:8]}},
        ]
        write_lines(repo, *lines)
        may: str = 'for T-1 "A\'s": if T-2 "B\'s" was meant, '
        want: list[str] = [
            f"lines 4, 8 name T-1, count {may}rk set T-2 says it there (rk show T-1: "
            "what the lines changed)",
            f"line 6 names T-1, counts {may}rk reopen T-1 --note TEXT and rk close T-2 "
            "--note TEXT",
            f"line 7 names T-1, counts {may}rk set D-1 --link T-2",
        ]
        out: str = rk_run(repo, "list")
        for x in want:
            assert out.count(f"pm/ledger.jsonl, by an older kit: {x}\n") == 1, (x, out)
        assert "older kit" not in rk_run(repo, "list")
        state: dict[str, Entry] = STORE.load(repo)
        assert (state["T-1"].status, state["T-1"].note) == ("done", "n"), state
        code, out = doctor(repo)
        assert code == 0 and group(out, CHECKS.G_GUESS) == want, out
        # one more, and only that one is told; not one of a repair long ago
        with (repo / CONST.LEDGER_REL).open("a") as fh:
            fh.write(json.dumps(old("T-1", 0, "b", desc="z")) + "\n")
        out = rk_run(repo, "list")
        assert "older kit: line 10 names T-1" in out and out.count("older kit") == 1, out
        write_lines(repo, *(
            {**x, "ts": days_ago(30 - k)} for k, x in enumerate(lines[:4])
        ))
        assert "older kit" not in rk_run(repo, "list")
        # titles no rk command writes: the session start prints line by line
        odd: Path = new_repo(Path(d) / "odd")
        write_lines(
            odd, {**raw_add("T-1", "", ""), "ts": days_ago(3)},
            {**raw_add("T-1", "", "x\ny"), "ts": days_ago(2)}, old("T-1", 1, "c", desc="z"),
        )
        assert 'counts for T-2 "x y": if T-1 "" was' in rk_run(odd, "session-start")


def test_what_does_not_fit_is_told_next_time() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        adds: list[dict[str, object]] = [
            {**raw_add("T-1", "", f"title {k}"), "ts": days_ago(2 - k / 24)}
            for k in range(6)
        ]
        write_lines(repo, *adds, *(
            {**raw_line("T-1", "", "renumber", to=f"T-{k + 1}",
                        lines=[MODEL.line_key(x)]),
             "ts": days_ago(1)} for k, x in enumerate(adds) if k
        ))
        seen: list[list[str]] = [
            re.findall(r"is now (T-\d)", rk_run(
                repo, "session-start", "--budget", "1000"
            )) for _ in range(5)
        ]
        assert sorted(sum(seen, [])) == [f"T-{k}" for k in range(2, 7)], seen
        assert 0 < len(seen[0]) < 5 and seen[-1] == [], seen


def test_a_number_that_changed_twice() -> None:
    """Both computers repaired and chose other numbers: who had read the one that
    does not count is told again."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        moved_ledger(repo, 1, "T-3")
        lines: list[dict[str, object]] = jl(repo)
        write_lines(repo, *lines[:3])
        assert "two entries were" in rk_run(repo, "list")
        write_lines(repo, *lines)  # the earlier one counts, still T-2
        assert "two entries were" not in rk_run(repo, "list")
        lines[2]["ts"], lines[3]["ts"] = lines[3]["ts"], lines[2]["ts"]
        write_lines(repo, *lines)
        said: str = 'T-1: "B\'s" (added later) is now T-3 (for a time T-2)'
        assert said in rk_run(repo, "list")
        assert "two entries were" not in rk_run(repo, "list")


def test_told_file_that_cannot_be_written() -> None:
    """Then only the command that repairs says it, not each one for 14 days."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        blocker: Path = Path(d) / "file"
        blocker.write_text("x")
        with env(XDG_CACHE_HOME=str(blocker)):
            write_lines(
                repo, raw_add("T-1", "10:00", "one"), raw_add("T-1", "10:01", "two")
            )
            assert 'is now T-2' in rk_run(repo, "list")
            assert 'is now T-2' not in rk_run(repo, "list")


def test_show_names_who_had_the_number_too() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        moved_ledger(repo, 1, "T-3")
        shown: list[str] = rk_run(repo, "show", "T-1").splitlines()
        both: list[str] = [x for x in shown if x.startswith("also T-1 until 20")]
        assert len(both) == 1 and both[0].endswith(": T-2 B's"), shown
        assert any(
            x.startswith("was: T-1, T-3 until ")
            for x in rk_run(repo, "show", "T-2").splitlines()
        )
        code, out = rk._inproc(["show", "T-3", "--repo", str(repo)], True)
        assert code == 1 and "no such entry T-3: it is T-2 now" in out, out


def test_repair_needs_a_ledger_it_can_write() -> None:
    """A ledger that cannot be written: the error of before, nothing written."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        raw: bytes = write_lines(
            repo, raw_add("T-1", "10:00", "one"), raw_add("T-1", "10:01", "two")
        )
        (repo / CONST.LEDGER_REL).chmod(0o444)
        code, out = rk._inproc(["list", "--repo", str(repo)], True)
        (repo / CONST.LEDGER_REL).chmod(0o644)
        assert code == 1 and "duplicate id T-1: lines 1 and 2" in out, out
        assert (repo / CONST.LEDGER_REL).read_bytes() == raw


def test_an_add_that_names_its_own_number_in_on() -> None:
    """An add makes its entry, so an `on` for its own number says nothing. A line edited
    by hand once named the other entry there: it stayed at the number the repair took it
    away from, and every command wrote one more renumber line."""
    one: dict[str, object] = raw_add("T-1", "10:00", "one")
    two: dict[str, object] = raw_add("T-1", "10:01", "two")
    k1, k2 = (MODEL.line_key(x)[:8] for x in (one, two))
    for name, first, second in (
        ("the later names the earlier", one, {**two, "on": {"T-1": k1}}),
        ("the earlier names the later", {**one, "on": {"T-1": k2}}, two),
        ("each names itself", {**one, "on": {"T-1": k1}}, {**two, "on": {"T-1": k2}}),
        ("an entry that is not there", one, {**two, "on": {"T-1": "00000000"}}),
    ):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = new_repo(Path(d))
            write_lines(repo, first, second)
            for argv in (("list",), ("list",), ("find", "two"), ("recent",)):
                with env(**GIT_ENV):
                    rk._inproc([*argv, "--repo", str(repo)], True)
            assert [x["ev"] for x in jl(repo)] == ["add", "add", "renumber"], name
            titles: dict[str, str] = {e.id: e.title for e in STORE.load(repo).values()}
            assert titles == {"T-1": "one", "T-2": "two"}, (name, titles)


def test_a_ledger_that_may_not_be_read() -> None:
    """One line with the path and the reason and exit code 1, from whatever reads the
    ledger first, with an index from before or without one; never a traceback."""
    if stand.WINDOWS or os.geteuid() == 0:
        print("left out: a file its owner may not read: not on Windows, not as root")
        return
    for indexed in (True, False):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = new_repo(Path(d))
            path: Path = repo / CONST.LEDGER_REL
            log_task(repo, "work")
            if indexed:
                rk_run(repo, "find", "work")
                log_task(repo, "more")  # so that the index has to read the ledger
            path.chmod(0)
            try:
                for argv in (
                    ("list",), ("show", "T-1"), ("search", "work"), ("recent",),
                    ("find", "work"), ("inforce",), ("focus", "--sid", "s1"),
                    ("brief",), ("index",), ("story",), ("trace", "T-1"), ("trail",),
                ):
                    with env(**GIT_ENV):
                        code, out = rk._inproc([*argv, "--repo", str(repo)], True)
                    assert code == 1, (indexed, argv, code, out)
                    assert f"{CONST.LEDGER_REL}: Permission denied" in out, (argv, out)
                    assert out.count("\n") == 1, (indexed, argv, out)
                    assert "rk recent" not in out, (argv, out)  # nothing was logged
                code, out = doctor(repo)  # it lists it, as any ledger it cannot use
                assert code == 1 and "HARD" in out and "Permission denied" in out, out
            finally:
                path.chmod(0o644)


def test_line_twice_counts_once() -> None:  # D-654
    """A merge pull, then a rebase pull with lines not committed: git writes a line
    of B at two places. It counts once, at the first; the file stays as it is."""
    with tempfile.TemporaryDirectory() as d, clock():
        a, b = two_computers(Path(d))
        log_task(a, "A's")
        rk_run(a, "set", "T-1", "--owner", "ann")
        rk_run(b, "add", "debt", "B's", "--desc", "d")
        push(b)
        pull(a, "merge")
        rk_run(b, "set", "DB-1", "--owner", "bob")
        push(b)
        rk_run(a, "set", "T-1", "--owner", "eve")
        pull(a, "autostash")
        raw: bytes = (a / CONST.LEDGER_REL).read_bytes()
        lines: list[bytes] = raw.splitlines()
        assert len(lines) == len(set(lines)) + 1, raw  # git did it
        assert "two entries were" not in rk_run(a, "list")
        assert (a / CONST.LEDGER_REL).read_bytes() == raw
        push(a)
        now: dict[str, tuple[object, ...]] = same_view(b, a)
        assert (now["A's"][4], now["B's"][4]) == ("eve", "bob"), now
        assert len(STORE.load(a)["DB-1"].lines) == 2, STORE.load(a)["DB-1"]
    with tempfile.TemporaryDirectory() as d:  # a doubled change: the old value stays
        repo: Path = new_repo(Path(d))  # old, no double number, and doctor is quiet
        add: dict[str, object] = raw_add("T-1", "10:00", "x")
        old: dict[str, object] = raw_line("T-1", "10:01", owner="old")
        new: dict[str, object] = raw_line("T-1", "10:01", owner="new")
        write_lines(repo, add, old, new)
        quiet: tuple[int, str] = doctor(repo)
        raw = write_lines(repo, add, old, new, add, old)
        assert STORE.load(repo)["T-1"].owner == "new", STORE.load(repo)
        assert STORE.repair_double(repo, "lead") == [] and doctor(repo) == quiet
        assert (repo / CONST.LEDGER_REL).read_bytes() == raw


def test_later_change_counts() -> None:  # D-655
    """A pushes a change of T-1 (or a claim of S-1) and B makes one before it pulls:
    the later one counts on both sides, wherever git puts the lines."""
    start: tuple[str, ...] = ("start", "T-1")
    close: tuple[str, ...] = ("close", "T-1", "--note", "ok", "--desc", "d")
    changes: dict[str, tuple[tuple[str, ...], tuple[str, ...], str]] = {
        "owner": (("set", "T-1", "--owner", "ann"), ("set", "T-1", "--owner", "bob"),
                  "bob"),
        "note": (("set", "T-1", "--note", "one"), ("set", "T-1", "--note", "two"),
                 "n\ntwo"),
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
                state: dict[str, Entry] = STORE.load(repo)
                e: Entry = state["S-1" if what == "claim" else "T-1"]
                got: str = {
                    "owner": e.owner, "note": e.note, "claim": e.claim
                }.get(what, e.status)
                assert got == want, (case, e)
                assert e.updated == max(str(x["ts"]) for x in jl(repo)), (case, e)
                if what == "back":
                    assert e.started == e.updated, (case, e)


def test_confirmed_change_counts() -> None:  # D-656
    """What rk confirms counts: on a computer whose clock is behind (a new line is
    not dated before the last change it knows of its entry), and for a command that
    is given again within one second (the same line gets a second more)."""
    real: Callable[..., dict[str, object]] = MODEL.make_event
    now: str = ""

    def dated(
        who: str, ev: str, eid: str, fields: dict[str, object]
    ) -> dict[str, object]:
        return {**real(who, ev, eid, fields), "ts": f"2026-12-22T{now}+01:00"}

    MODEL.make_event = dated
    try:
        with tempfile.TemporaryDirectory() as d:
            now = "12:00:00"
            a, b = two_computers(Path(d))
            now = "12:02:00"  # A's clock is two minutes ahead
            log_task(a, "x")
            now = "12:02:20"
            rk_run(a, "start", "T-1")
            push(a)
            pull(b, "merge")
            now = "12:00:30"
            close_task(b, "T-1")
            rk_run(b, "set", "S-1", "--owner", "ann")
            assert [x["ts"][11:19] for x in jl(b)[-2:]] == ["12:02:20", "12:00:30"]
            push(b)
            assert same_view(a, b)["x"][:2] == ("T-1", "done"), view(a)
        with tempfile.TemporaryDirectory() as d:
            repo: Path = new_repo(Path(d))
            now = "12:00:00"
            log_task(repo, "x")
            for argv in (
                ("start", "T-1"), ("reopen", "T-1", "--note", "n"), ("start", "T-1"),
                ("reopen", "T-1", "--note", "n"), ("start", "T-1"),
            ):
                rk_run(repo, *argv)
                state: dict[str, Entry] = STORE.load(repo)
                want: str = "running" if argv[0] == "start" else "open"
                assert state["T-1"].status == want, (argv, jl(repo))
            assert len(STORE.load(repo)["T-1"].lines) == 6, jl(repo)
            assert max(x["ts"][11:19] for x in jl(repo)) <= "12:00:02", jl(repo)
    finally:
        MODEL.make_event = real


def test_order_of_times() -> None:  # D-655
    """Equal times and a time that cannot be read: the place in the file. A line is
    never older than the add of its entry: who wrote it had seen the entry."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        write_lines(
            repo,
            raw_add("T-1", "10:05", "x"),
            raw_line("T-1", "10:09", owner="nine", desc="nine"),
            raw_line("T-1", "10:07", owner="seven", note="seven"),
            {**raw_line("T-1", "", desc="no time"), "ts": "yesterday"},
            raw_line("T-1", "10:09", owner="nine again"),
            raw_add("T-2", "10:05", "y"),
            raw_line("T-2", "10:01", owner="clock behind", status="done"),
            raw_line("T-3", "10:03", note="above its add"),  # DB-377
            raw_line("T-3", "10:02", owner="above too"),
            raw_add("T-3", "10:20", "z"),
        )
        state: dict[str, Entry] = STORE.load(repo)
        one, two, three = state["T-1"], state["T-2"], state["T-3"]
        assert (three.owner, three.note) == ("above too", "above its add"), three
        assert three.lines == [10, 8, 9], three
        assert (one.owner, one.note, one.desc) == (
            "nine again", "seven", "no time"
        ), one
        assert one.lines == [1, 3, 2, 4, 5], one
        assert (two.owner, two.status) == ("clock behind", "done"), two
        assert two.updated == two.created, two  # the latest time seen


def test_duplicate_id_is_its_own_error() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        write_lines(repo, raw_add("T-1", "10:00", "a"), raw_add("T-1", "10:01", "b"))
        try:
            STORE.load(repo)
        except MODEL.DuplicateId as err:
            assert isinstance(err, MODEL.LedgerError), err
        else:
            raise AssertionError("no DuplicateId")


def test_line_key() -> None:
    """The same on every computer: not the order of the keys, not `on`."""
    line: dict[str, object] = raw_add("T-1", "10:00", "ä")
    key: str = MODEL.line_key(line)
    assert len(key) == 16 and set(key) <= set("0123456789abcdef"), key
    assert key == MODEL.line_key(dict(reversed(list(line.items()))))
    assert key == MODEL.line_key({**line, "on": {"S-1": "0" * 8}})
    assert key != MODEL.line_key({**line, "who": "x"})


def test_lines_say_which_entry_they_mean() -> None:
    """`on`: for each entry a line names, the start of the key of its add line; not
    for the entry an add makes."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "stage", "paper-x", "--open")
        lrun(repo, "add", "task", "t", "--note", "n")
        lrun_raw(repo, "add", "decision", "x", "--owner", "user", "--desc", "d",
                 "--because", "b", "--then", "T-1", "--then-task", "more")
        lrun(repo, "supersede", "D-1", "y", "--owner", "user")
        lines: list[dict[str, Any]] = jl(repo)
        key: dict[str, str] = {
            x["id"]: MODEL.line_key(x)[:8] for x in lines if x["ev"] == "add"
        }
        assert set(key) == {"S-1", "T-1", "D-1", "T-2", "D-2"}, key
        said: list[tuple[str, str, set[str]]] = [
            (x["ev"], x["id"], set(x.get("on", {}))) for x in lines
        ]
        assert said == [
            ("add", "S-1", set()), ("add", "T-1", {"S-1"}),
            ("add", "D-1", {"S-1", "T-1", "T-2"}), ("add", "T-2", {"S-1", "D-1"}),
            ("add", "D-2", {"S-1", "D-1"}), ("set", "D-1", {"D-1", "D-2"}),
        ], said
        assert all(v == key[k] for x in lines for k, v in x.get("on", {}).items())


def test_bad_renumber_line() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        for f in (
            {}, {"to": "T-2"}, {"to": "T-2", "lines": []}, {"to": "x", "lines": ["a"]},
            {"to": "T-1", "lines": ["a"]}, {"to": "T-2", "lines": [1]},
        ):
            write_lines(
                repo, raw_add("T-1", "10:00", "a"),
                raw_line("T-1", "10:01", "renumber", **f),
            )
            code, out = lrun(repo, "list")
            assert code == 1 and "pm/ledger.jsonl:2: a renumber line needs" in out, out


# ---- a second ledger file in a cloud folder (T-541, D-646) -------------------

# how the services name the second copy of a file two computers changed (OneDrive and
# Google Drive do not document it: as their users report it)
COPY_NAMES: tuple[str, ...] = (
    "ledger (conflicted copy 2026-12-22 183000).jsonl",  # a self-hosted service
    "ledger (Ann's conflicted copy 2026-12-22).jsonl",  # Dropbox
    "ledger 2.jsonl",  # iCloud Drive
    "ledger-ANNS-PC.jsonl",  # OneDrive
    "ledger (1).jsonl", "ledger[Conflict].jsonl",  # Google Drive
    "ledger.sync-conflict-20261222-183000-ABCDEFG.jsonl",  # Syncthing
)
JOINED: str = "a second ledger file was joined: "
LEFT: str = "was not joined to the ledger: "
UNFIT: str = "the two do not fit together, probably because a line was edited by hand"
GONE: str = "that this computer wrote"


@contextlib.contextmanager
def settled(seconds: float = 0.0) -> Iterator[None]:
    """How long a second file must rest; 0: one just written is joined at once."""
    real: float = MEND.SETTLE_S
    MEND.SETTLE_S = seconds
    try:
        yield
    finally:
        MEND.SETTLE_S = real


def two_folders(root: Path) -> tuple[Path, Path]:
    """A and B: one project with one entry (DB-1), in the cloud folder of each of two
    computers; no git."""
    a: Path = new_repo(root / "A")
    rk_run(a, "add", "debt", "base", "--desc", "d")
    b: Path = root / "B" / "repo"
    shutil.copytree(a, b)
    return a, b


def ledger_bytes(repo: Path) -> bytes:
    return (repo / CONST.LEDGER_REL).read_bytes()


def put_file(path: Path, raw: bytes) -> None:
    """As a cloud service writes: a temp file, then a rename over the old one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path = path.with_name(".sync-tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, path)


def second_files(repo: Path) -> list[str]:
    return sorted(
        x.name for x in (repo / "pm").glob("ledger*.jsonl") if x.name != "ledger.jsonl"
    )


def moved_files(repo: Path) -> dict[str, bytes]:
    return {x.name: x.read_bytes() for x in (repo / MEND.COPIES_REL).glob("*")}


def test_second_file_is_joined() -> None:
    """Both log T-1 and D-1; the service puts one ledger beside the other, under the
    name each service gives. One command later all entries are there, each decision
    points to its own task, no line was changed, and the file is moved, not lost."""
    for k, name in enumerate(COPY_NAMES):
        with tempfile.TemporaryDirectory() as d, clock(), settled():
            a, b = two_folders(Path(d))
            here, there = (a, b) if k % 2 else (b, a)
            for repo, who in ((a, "one"), (b, "two")):
                log_task(repo, f"task {who}")
                rk_run(repo, "add", "decision", f"decision {who}", "--owner", "user",
                       "--then", "T-1", "--because", "x", "--desc", "d")
                rk_run(repo, "set", "T-1", "--owner", who)
            old, copy = ledger_bytes(here), ledger_bytes(there)
            put_file(here / "pm" / name, copy)
            out: str = rk_run(here, "list")
            say: str = (
                f'{JOINED}2 entries and 1 change (T-1, D-1) from "{name}", now in '
                "pm/waste/ledger-copies/\n"
            )
            assert out.count(say) == 1, out
            assert 'two entries were T-1: "task two" (added later) is now T-2' in out
            new: bytes = ledger_bytes(here)
            assert new.startswith(old), "a line changed"
            lines: list[bytes] = new.splitlines()
            assert len(lines) == len(set(lines)), "a line twice"
            assert set(copy.splitlines()) <= set(lines), "a line lost"
            assert second_files(here) == [] and moved_files(here) == {name: copy}
            assert {k: v for k, v in view(here).items() if k != "base"} == {
                "task one": ("T-1", "open", [], None, "one"),
                "task two": ("T-2", "open", [], None, "two"),
                "decision one": ("D-1", "done", ["T-1"], "T-1", "user"),
                "decision two": ("D-2", "done", ["T-2"], "T-2", "user"),
            }, view(here)
            assert "task two" in (here / CONST.STATUS_REL).read_text()
            out = rk_run(here, "list")
            assert JOINED not in out and "two entries" not in out, out
            assert ledger_bytes(here) == new
            assert "HARD" not in rk_run(here, "doctor")
            put_file(there / CONST.LEDGER_REL, new)  # the service brings it over
            out = rk_run(there, "list")
            assert "is now T-2" in out and JOINED not in out and GONE not in out, out
            assert view(there) == view(here)


def test_every_command_joins() -> None:
    """Whatever runs first after the sync joins the file, also a command that writes
    and one that asks an index that was up to date."""
    for argv in (
        ("list",), ("find", "other"), ("show", "T-1"), ("recent",), ("doctor",),
        ("search", "other"), ("story",), ("trace", "T-1"), ("brief",), ("render",),
        ("close", "T-1", "--note", "ok", "--desc", "d", "--checked", "c"),
        ("add", "debt", "more", "--desc", "d"), ("trail",), ("note", "list"),
    ):
        with tempfile.TemporaryDirectory() as d, settled():
            a, b = two_folders(Path(d))
            log_task(b, "other")
            rk_run(a, "find", "other")
            put_file(a / "pm/ledger 2.jsonl", ledger_bytes(b))
            out: str = rk_run(a, *argv)
            say: str = f'{JOINED}1 entry (T-1) from "ledger 2.jsonl", now in'
            assert out.count(say) == 1, (
                argv, out
            )
            assert (
                "T-1" in STORE.load(a) and "other" in rk_run(a, "find", "other")
            ), argv


def test_a_join_by_a_hook_is_told_later() -> None:
    with tempfile.TemporaryDirectory() as d, settled():
        a, b = two_folders(Path(d))
        log_task(b, "other")
        put_file(a / "pm/ledger 2.jsonl", ledger_bytes(b))
        with env(RK_HOOK_CALL="1"):  # its stderr is dropped
            assert JOINED not in rk_run(a, "list")
            assert second_files(a) == [] and "T-1" in STORE.load(a)
            assert rk_run(a, "session-start").count(JOINED) == 1
        assert JOINED not in rk_run(a, "list") + rk_run(a, "session-start")
        log_task(b, "other")  # the same words again are a new event
        put_file(a / "pm/ledger 2.jsonl", ledger_bytes(b))
        assert rk_run(a, "list").count(JOINED) == 1
        with env(XDG_CACHE_HOME=str(a / CONST.LEDGER_REL)):  # nothing can be kept there
            log_task(b, "more")
            put_file(a / "pm/ledger 2.jsonl", ledger_bytes(b))
            assert rk_run(a, "list").count(JOINED) == 1
            assert JOINED not in rk_run(a, "list")
        assert len(moved_files(a)) == 3, "a moved file was overwritten"


def test_both_computers_join_at_once() -> None:
    """Each finds the other's ledger beside its own and joins it before the next sync;
    then their two results meet the same way. Both end at the same entries."""
    with tempfile.TemporaryDirectory() as d, clock(), settled():
        a, b = two_folders(Path(d))
        for repo in (a, b):
            log_task(repo, f"task {repo.parent.name}")
            log_decision(repo, f"decision {repo.parent.name}", "--link", "T-1")
        of_a, of_b = ledger_bytes(a), ledger_bytes(b)
        put_file(a / "pm/ledger 2.jsonl", of_b)
        put_file(b / "pm/ledger 2.jsonl", of_a)
        for repo in (a, b):
            assert JOINED in rk_run(repo, "list")
        assert view(a) == view(b) and len(view(a)) == 5, (view(a), view(b))
        assert ledger_bytes(a) != ledger_bytes(b)
        put_file(b / "pm/ledger 3.jsonl", ledger_bytes(a))  # A's version is second
        assert f"{JOINED}2 changes (T-1, D-1) from " in rk_run(b, "list")
        put_file(a / CONST.LEDGER_REL, ledger_bytes(b))
        out: str = rk_run(a, "list")
        assert JOINED not in out and GONE not in out, out
        assert view(a) == view(b) and len(view(a)) == 5, (view(a), view(b))
        assert ledger_bytes(a) == ledger_bytes(b)
        assert "HARD" not in rk_run(a, "doctor")


def test_second_file_that_stays() -> None:
    """A backup, another project's ledger, one that rk cannot read, one whose last line
    is not finished: not touched. One line says so (not for a backup), once; doctor
    always names it, softly."""
    with tempfile.TemporaryDirectory() as d, settled():
        a, b = two_folders(Path(d))
        log_task(b, "other")
        full: bytes = ledger_bytes(b)
        foreign: Path = new_repo(Path(d) / "C")
        log_task(foreign, "of another project")
        newer: bytes = json.dumps(
            {**raw_line("DB-1", "10:00", "merge"), "kit": "99.0.0"}
        ).encode()
        files: dict[str, tuple[bytes, str]] = {
            "ledger-backup.jsonl": (ledger_bytes(a), ""),
            "ledger copy.jsonl": (ledger_bytes(a)[:-1], ""),  # no line end: the same
            "ledger (1).jsonl": (
                ledger_bytes(foreign),
                "it does not start like the ledger, so it may be another project's",
            ),
            "ledger 2.jsonl": (full + b"<<<<<<< x\n{}\n", "line 3: not a JSON line"),
            "ledger 3.jsonl": (full[:-9], "its last line is not finished"),
            "ledger 4.jsonl": (full + newer + b"\n", "line 3 was written by kit 99.0"),
            "ledger 5.jsonl": (b"", ""),
        }
        for name, (raw, _) in files.items():
            (a / "pm" / name).write_bytes(raw)
        (a / "pm/ledger-link.jsonl").symlink_to(b / CONST.LEDGER_REL)
        (a / "pm/ledger-dir.jsonl").mkdir()
        put_file(a / "pm/kinds/ledger 2.jsonl", full)
        old: bytes = ledger_bytes(a)
        out: str = rk_run(a, "list")
        for name, (_, why) in files.items():
            assert out.count(f'"{name}" in pm/ {LEFT}{why}') == bool(why), (name, out)
        assert out.count(LEFT) == 4 and JOINED not in out, out
        assert LEFT not in rk_run(a, "list") + rk_run(a, "session-start")
        assert ledger_bytes(a) == old and moved_files(a) == {}
        assert all((a / "pm" / n).read_bytes() == raw for n, (raw, _) in files.items())
        code, text = doctor(a)
        found: list[str] = group(text, CHECKS.G_COPY)
        assert code == 0 and len(found) == len(files), text
        for name, (_, why) in files.items():
            line: str = next(x for x in found if x.startswith(f'"{name}": '))
            assert (why or "no line of its own") in line, (name, line)
        with (a / "pm/ledger 3.jsonl").open("ab") as fh:  # the service goes on
            fh.write(full[-9:])
        assert f'{JOINED}1 entry (T-1) from "ledger 3.jsonl"' in rk_run(a, "list")
        with (a / CONST.LEDGER_REL).open("ab") as fh:  # the ledger itself is broken
            fh.write(b"<<<<<<< x\n")
        (a / "pm/ledger 6.jsonl").write_bytes(full + json.dumps(
            raw_line("DB-1", "10:00", note="x")
        ).encode())
        code, out = rk._inproc(["list", "--repo", str(a)], True)
        assert code == 1 and "pm/ledger.jsonl:3: not a JSON line" in out, out
        assert LEFT not in out and JOINED not in out, out


def test_two_entries_of_one_second() -> None:  # crit42, round 2
    """One session logs two entries in the same second, and between them the service
    puts B's ledger in place: both get DB-2, with the same time and session. Nobody
    edited a line: both are there after the join."""
    with tempfile.TemporaryDirectory() as d, settled(), env(RK_SESSION_ID="a-1"):
        a, _ = two_folders(Path(d))
        base: bytes = ledger_bytes(a)
        lines: list[dict[str, object]] = [
            {**raw_add("DB-2", "10:00", title, "a-1"), "ts": "2026-12-22T10:00:00+01:00"}
            for title in ("the build is slow", "the logo is too dark")
        ]
        one, two = (base + json.dumps(x).encode() + b"\n" for x in lines)
        put_file(a / "pm/ledger 2.jsonl", one)
        put_file(a / CONST.LEDGER_REL, two)
        out: str = rk_run(a, "list")
        assert f"{JOINED}1 entry (DB-2) from " in out and LEFT not in out, out
        assert {"base", "the build is slow", "the logo is too dark"} == set(view(a))


def test_a_line_edited_by_hand() -> None:  # crit42, finding 2 and round 2
    """A corrects a title by hand, the other computer still has the old words, and the
    entry has later changes: the two files do not fit together. One line says so, once,
    also when the ledger grows; with the ledger's words in the second file it joins."""
    with tempfile.TemporaryDirectory() as d, settled():
        a, b = two_folders(Path(d))
        log_task(a, "first name")
        rk_run(a, "set", "T-1", "--owner", "ann")
        put_file(b / CONST.LEDGER_REL, ledger_bytes(a))
        log_task(b, "work of B")
        (a / CONST.LEDGER_REL).write_bytes(
            ledger_bytes(a).replace(b"first name", b"right name")
        )
        copy: Path = a / "pm/ledger 2.jsonl"
        put_file(copy, ledger_bytes(b))
        out: str = rk_run(a, "list")
        assert out.count(f'"ledger 2.jsonl" in pm/ {LEFT}{UNFIT}') == 1, out
        assert "copy the ledger's words into this file\n" in out, out
        assert not any(x in out for x in ("unknown id", "outside Claude", JOINED)), out
        for k in range(3):
            log_task(a, f"goes on {k}")
            assert LEFT not in rk_run(a, "list"), k
        assert UNFIT in group(doctor(a)[1], CHECKS.G_COPY)[0]
        put_file(copy, copy.read_bytes().replace(b"first name", b"right name"))
        assert f"{JOINED}1 entry (T-2) from " in rk_run(a, "list")
        assert {"right name", "work of B"} <= set(view(a))


def test_a_join_that_fails_says_so() -> None:  # crit42, findings 2 and 3
    """The ledger is empty while the service writes it, or the two files do not fit
    together: nothing is joined, one line says why, and it is tried again as soon as
    the ledger is another one, without a change of the second file."""
    with tempfile.TemporaryDirectory() as d, settled():
        a, b = two_folders(Path(d))
        base: bytes = ledger_bytes(a)
        log_task(b, "other")
        put_file(a / "pm/ledger 2.jsonl", ledger_bytes(b))
        put_file(a / CONST.LEDGER_REL, b"")
        out: str = rk_run(a, "list")
        assert f'"ledger 2.jsonl" in pm/ {LEFT}the ledger itself is empty' in out, out
        assert ledger_bytes(a) == b"" and moved_files(a) == {}
        put_file(a / CONST.LEDGER_REL, base)
        assert JOINED in rk_run(a, "list") and "other" in view(a)
        write_lines(a, raw_add("T-1", "10:00", "one"), raw_add("T-2", "10:01", "two"))
        good: bytes = ledger_bytes(a)
        move: dict[str, object] = raw_line("T-2", "10:02", to="T-1")
        move["ev"] = "renumber"
        put_file(a / "pm/ledger 3.jsonl", good + json.dumps(move).encode() + b"\n")
        out = rk_run(a, "list")
        assert out.count(f'"ledger 3.jsonl" in pm/ {LEFT}') == 1, out
        assert ledger_bytes(a) == good and LEFT not in rk_run(a, "list")
        assert "joined by the next" not in group(doctor(a)[1], CHECKS.G_COPY)[0]


def test_full_disk_leaves_no_half_line() -> None:  # crit42, finding 4
    """The disk is full in the middle of a line, at a join, a repair of numbers and an
    ordinary command: the ledger is as it was, and the next command works."""
    real: Callable[[int, Any], int] = os.write

    def full(fd: int, data: bytes | memoryview) -> int:
        if len(data) < 20:
            raise OSError(errno.ENOSPC, "injected: no space left on device")
        return real(fd, data[:len(data) // 2])

    with tempfile.TemporaryDirectory() as d, clock(), settled():
        a, b = two_folders(Path(d))
        log_task(a, "A's")
        log_task(b, "B's")
        double: bytes = ledger_bytes(a) + ledger_bytes(b).splitlines(True)[-1]
        for name, raw, argv in (
            ("ledger 2.jsonl", ledger_bytes(a), ("list",)),
            ("", double, ("list",)),
            ("", ledger_bytes(a), ("add", "debt", "more", "--desc", "d")),
        ):
            put_file(a / CONST.LEDGER_REL, raw)
            if name:
                put_file(a / "pm" / name, ledger_bytes(b))
            os.write = full
            try:
                rk._inproc([*argv, "--repo", str(a)], True)
            except OSError:
                pass
            finally:
                os.write = real
            assert ledger_bytes(a) == raw, (name, argv)
            if name:
                assert second_files(a) == [name]
            rk_run(a, *argv)
            assert ledger_bytes(a) != raw and len(view(a)) == 3, (name, argv, view(a))


def test_joined_file_that_cannot_be_moved() -> None:
    """The service holds it open (Windows): it is joined all the same, once; the receipt
    says where it is, and no empty file stands for it in the waste folder."""
    real: Callable[[Path, Path], None] = MODEL.replace_file

    def held(src: Path, dst: Path) -> None:
        if src.name == "ledger 2.jsonl":
            raise PermissionError(errno.EACCES, "held open")
        real(src, dst)

    with tempfile.TemporaryDirectory() as d, settled():
        a, b = two_folders(Path(d))
        log_task(b, "other")
        put_file(a / "pm/ledger 2.jsonl", ledger_bytes(b))
        MODEL.replace_file = held
        try:
            out: str = rk_run(a, "list")
            again: str = rk_run(a, "list")
        finally:
            MODEL.replace_file = real
        assert f'{JOINED}1 entry (T-1) from "ledger 2.jsonl", which could not be' in out
        assert "stays in pm/ (held open)" in out and JOINED not in again, (out, again)
        assert "T-1" in STORE.load(a) and second_files(a) == ["ledger 2.jsonl"]
        assert moved_files(a) == {}, moved_files(a)


def test_second_file_that_is_still_written() -> None:
    """One that changed within the last seconds waits for the next command, silently;
    a time in the future (another clock) does not make it wait for ever. While it
    waits, its lines do not count as gone."""
    with tempfile.TemporaryDirectory() as d:
        a, b = two_folders(Path(d))
        log_task(a, "A's")
        log_task(b, "B's")
        mine: bytes = ledger_bytes(a)
        put_file(a / "pm/ledger 2.jsonl", mine)
        put_file(a / CONST.LEDGER_REL, ledger_bytes(b))
        with settled(3600):  # just written, however long the commands take
            out: str = rk_run(a, "list")
            assert not any(x in out for x in (JOINED, LEFT, GONE)), out
            assert second_files(a) == ["ledger 2.jsonl"]
            assert ledger_bytes(a) == ledger_bytes(b)
            assert '"ledger 2.jsonl": 1 line of its own, joined by the next' in rk_run(
                a, "doctor"
            )
        later: float = time.time() + 86400
        os.utime(a / "pm/ledger 2.jsonl", (later, later))
        with settled(0.05):
            time.sleep(0.06)
            assert JOINED in rk_run(a, "list")
        assert {"A's", "B's"} <= set(view(a))


def test_joined_lines_stand_at_their_time() -> None:
    """The clocks differ: a joined line keeps its time and counts at it, wherever it
    stands in the file; what this computer writes next counts after it."""
    with tempfile.TemporaryDirectory() as d, settled():
        a: Path = new_repo(Path(d))
        base: dict[str, object] = raw_add("T-1", "10:00", "base")
        write_lines(a, base, raw_line("T-1", "10:05", owner="ann"),
                    raw_line("T-1", "10:06", note="A's, older"))
        copy: Path = a / "pm/ledger 2.jsonl"
        lines: tuple[dict[str, object], ...] = (
            raw_line("T-1", "10:03", owner="bob"),  # older: ann stays
            raw_line("T-1", "10:20", note="B's, newer"),
            raw_add("T-2", "09:00", "B's, clock behind"),
            raw_line("T-1", "09:30", desc="before its entry was added"),
        )
        copy.write_text("".join(json.dumps(x) + "\n" for x in (base, *lines)))
        assert f"{JOINED}1 entry and 3 changes (T-1, T-2) from " in rk_run(a, "list")
        assert [json.loads(x) for x in ledger_bytes(a).splitlines()[3:]] == list(lines)
        one: Entry = STORE.load(a)["T-1"]
        assert (one.owner, one.note) == ("ann", "B's, newer"), one
        assert one.desc == "before its entry was added", one
        times: list[str] = [str(x[1]["ts"]) for x in STORE.read_events(a)]
        assert times[0].startswith("2026-12-22T09:00"), times
        ahead: str = (datetime.now().astimezone() + timedelta(hours=2)).isoformat()
        copy.write_text("".join(json.dumps(x) + "\n" for x in (
            base, {**raw_line("T-1", "", owner="bob"), "ts": ahead}
        )))
        rk_run(a, "set", "T-1", "--owner", "eve")  # the command joins, then writes
        assert STORE.load(a)["T-1"].owner == "eve"


HELD_OPEN: str = "Windows replaces no file that rk holds open"


def test_service_replaces_the_ledger_during_a_join() -> None:
    """The service puts another file at pm/ledger.jsonl while rk writes: rk wrote into
    the old one, so the second file stays, and the next command joins it."""
    if stand.WINDOWS:
        print(f"SKIP test_service_replaces_the_ledger_during_a_join: {HELD_OPEN}")
        return
    with tempfile.TemporaryDirectory() as d, settled():
        a, b = two_folders(Path(d))
        base: bytes = ledger_bytes(a)
        log_task(b, "other")
        copy: Path = a / "pm/ledger 2.jsonl"
        put_file(copy, ledger_bytes(b))
        real: Callable[[int], None] = os.fsync

        def replaced(fd: int) -> None:
            real(fd)
            put_file(a / CONST.LEDGER_REL, base)

        os.fsync = replaced
        try:
            out: str = rk_run(a, "list")
        finally:
            os.fsync = real
        assert JOINED not in out and copy.is_file() and ledger_bytes(a) == base, out
        assert JOINED in rk_run(a, "list") and "T-1" in STORE.load(a)


def test_line_written_into_a_replaced_ledger() -> None:
    """The service replaces the ledger between rk's last look at it and its write: the
    line goes into a file that is gone, and then into the new one."""
    if stand.WINDOWS:
        print(f"SKIP test_line_written_into_a_replaced_ledger: {HELD_OPEN}")
        return
    with tempfile.TemporaryDirectory() as d:
        a, b = two_folders(Path(d))
        log_task(b, "other")
        real: Callable[..., None] = STORE.write_whole

        def replacing(*args: object) -> None:
            STORE.write_whole = real
            put_file(a / CONST.LEDGER_REL, ledger_bytes(b))
            real(*args)

        STORE.write_whole = replacing
        try:
            out: str = rk_run(a, "add", "debt", "not lost", "--desc", "d")
        finally:
            STORE.write_whole = real
        assert "not lost" in view(a) and "other" in view(a), view(a)
        assert "warning" not in out and GONE not in out + rk_run(a, "list"), out


def test_missing_lines_are_told_once() -> None:
    """The service keeps the other version and leaves no second file: the lines this
    computer wrote are gone. One line says so, once, with their numbers and the file
    that has their text; doctor says it while they are gone. rk puts none back."""
    with tempfile.TemporaryDirectory() as d:
        a, b = two_folders(Path(d))
        for k in range(12):
            log_task(a, f"A's {k}")
        rk_run(a, "set", "DB-1", "--owner", "ann")
        mine: bytes = ledger_bytes(a)
        log_task(b, "B's")
        assert GONE not in rk_run(a, "list") + rk_run(a, "doctor")
        put_file(a / CONST.LEDGER_REL, ledger_bytes(b))
        with env(RK_HOOK_CALL="1"):
            assert GONE not in rk_run(a, "list")
        out: str = rk_run(a, "list")
        ids: str = ", ".join(f"T-{k}" for k in range(1, 10))
        say: str = f"13 ledger lines {GONE} are gone from pm/ledger.jsonl ({ids} and 4 "
        assert say in out, out
        kept: Path = Path(out.split("their text: ")[1].splitlines()[0])
        assert set(mine.splitlines()) - set(ledger_bytes(b).splitlines()) <= set(
            kept.read_bytes().splitlines()
        )
        assert GONE not in rk_run(a, "list") + rk_run(a, "session-start")
        assert ledger_bytes(a) == ledger_bytes(b)
        code, text = doctor(a)
        found: list[str] = group(text, CHECKS.G_GONE)
        assert code == 0 and len(found) == 1 and str(kept) in found[0], text
        assert found[0].startswith("13 lines (T-1, "), found
        log_task(a, "goes on")  # only what is new is told
        assert GONE not in rk_run(a, "list")
        with settled():  # the file turns up after all
            put_file(a / "pm/ledger 2.jsonl", mine)
            assert JOINED in rk_run(a, "list")
        assert group(doctor(a)[1], CHECKS.G_GONE) == []
        put_file(a / CONST.LEDGER_REL, ledger_bytes(b))
        assert f"1 ledger line {GONE}" in rk_run(a, "list")  # the others were told


def looked_while(repo: Path, write: Callable[[], object]) -> str:
    """What a look says when `write` happens after it has read the ledger."""
    real: Callable[..., list[bytes]] = MEND.gone_lines

    def writing(*args: object) -> list[bytes]:
        MEND.gone_lines = real
        write()
        return real(*args)

    MEND.gone_lines = writing
    try:
        said: str = "\n".join(MEND.untold(repo))
        assert MEND.gone_lines is real, "the look compared no lines"
    finally:
        MEND.gone_lines = real
    return said


def test_no_line_is_gone_while_another_rk_writes() -> None:
    """Another rk logs between the reading and the look: no word, so that a later
    real loss of that line is still told, once."""
    with tempfile.TemporaryDirectory() as d:
        a: Path = new_repo(Path(d))
        log_task(a, "first")
        put_file(a / CONST.LEDGER_REL, ledger_bytes(a))  # changed since the last look
        assert GONE not in looked_while(a, lambda: log_task(a, "meanwhile"))
        put_file(a / CONST.LEDGER_REL, ledger_bytes(a).splitlines(True)[0])
        assert f"1 ledger line {GONE}" in rk_run(a, "list")
        assert GONE not in rk_run(a, "list")


def test_no_line_is_gone_while_the_file_is_half_written() -> None:
    with tempfile.TemporaryDirectory() as d:
        a: Path = new_repo(Path(d))
        log_task(a, "first")
        log_task(a, "second")
        whole: bytes = ledger_bytes(a)
        put_file(a / CONST.LEDGER_REL, whole[: whole.index(b"\n") + 20])
        assert GONE not in looked_while(
            a, lambda: put_file(a / CONST.LEDGER_REL, whole)
        )
        put_file(a / CONST.LEDGER_REL, whole.splitlines(True)[0])
        assert f"1 ledger line {GONE}" in rk_run(a, "list")
        assert GONE not in rk_run(a, "list")


def test_a_missing_line_is_told_at_the_same_size() -> None:
    with tempfile.TemporaryDirectory() as d:
        a: Path = new_repo(Path(d))
        log_task(a, "first")
        log_task(a, "second")
        assert GONE not in rk_run(a, "list")
        put_file(a / CONST.LEDGER_REL, ledger_bytes(a).replace(b"second", b"secund"))
        assert f"1 ledger line {GONE}" in rk_run(a, "list")
        assert GONE not in rk_run(a, "list")


def test_missing_lines_that_are_no_loss() -> None:
    """No word where git tracks the ledger (a branch switch takes lines away), none in
    a new project at the place of an old one; the file keeps the last lines only."""
    with tempfile.TemporaryDirectory() as d:
        a: Path = new_repo(Path(d))
        log_task(a, "base")
        commit_all(a)
        git(a, "checkout", "-q", "-b", "side")
        log_task(a, "on a branch")
        commit_all(a)
        git(a, "checkout", "-q", "-")
        assert "on a branch" not in view(a)
        assert GONE not in rk_run(a, "list") + rk_run(a, "doctor")
        a.rename(Path(d) / "old")
        new_repo(Path(d))
        log_task(a, "another project")
        assert GONE not in rk_run(a, "list") + rk_run(a, "doctor")
    with tempfile.TemporaryDirectory() as d:
        a = new_repo(Path(d))
        real: int = STORE.WROTE_MAX
        STORE.WROTE_MAX = 3
        try:
            for k in range(5):
                log_task(a, f"t{k}")
            put_file(a / CONST.LEDGER_REL, ledger_bytes(a).splitlines(True)[0])
            assert f"3 ledger lines {GONE}" in rk_run(a, "list")
        finally:
            STORE.WROTE_MAX = real


class Cloud:
    """A cloud service between two folders, as a script: it copies what one side
    changed. Of a file that both changed, one version keeps the name and the other
    becomes a second file, on both sides (Dropbox, Syncthing) or only where it was
    written (self-hosted services)."""

    def __init__(self, rng: random.Random, *repos: Path) -> None:
        self.rng: random.Random = rng
        self.server: dict[str, bytes] = self.files(repos[0])
        self.last: dict[Path, dict[str, bytes]] = {r: dict(self.server) for r in repos}
        self.own: dict[Path, set[str]] = {r: set() for r in repos}  # never uploaded
        self.count: int = 0

    @staticmethod
    def files(repo: Path) -> dict[str, bytes]:
        pm: Path = repo / "pm"
        return {
            str(x.relative_to(pm)): x.read_bytes()
            for x in [*pm.glob("ledger*.jsonl"), *pm.glob("waste/ledger-copies/*")]
        }

    def sync(self, repo: Path) -> None:
        here, last = self.files(repo), self.last[repo]
        for name in sorted({*here, *last, *self.server}):
            mine, theirs = here.get(name), self.server.get(name)
            if name in self.own[repo] or mine == theirs:
                continue
            if mine != last.get(name) and theirs != last.get(name) and mine and theirs:
                self.count += 1
                local: bool = self.rng.random() < 0.5
                keep, second = (theirs, mine) if local or self.rng.random() < 0.5 else (
                    mine, theirs
                )
                copy: str = name.replace(".jsonl", f" (conflict {self.count}).jsonl")
                put_file(repo / "pm" / copy, second)
                if local:
                    self.own[repo].add(copy)
                else:
                    self.server[copy] = second
                mine = self.server[name] = keep
                put_file(repo / "pm" / name, keep)
            elif mine == last.get(name) or mine is None and theirs:
                if theirs is None:
                    (repo / "pm" / name).unlink()
                else:
                    put_file(repo / "pm" / name, theirs)
            elif mine is None:
                del self.server[name]
            else:
                self.server[name] = mine
        self.last[repo] = {
            k: v for k, v in self.files(repo).items() if k not in self.own[repo]
        }


def cloud_run(seed: int, root: Path) -> None:
    """Two computers work at random, their clocks up to an hour apart, and the service
    syncs at random. At the end: no line lost, none twice, the same entries."""
    rng: random.Random = random.Random(seed)
    a, b = two_folders(root)
    cloud: Cloud = Cloud(rng, a, b)
    ahead: dict[Path, int] = {a: 0, b: rng.randint(-60, 60)}
    now: list[Any] = [datetime.fromisoformat("2026-12-22T10:00:00+01:00"), a]
    real: Callable[..., dict[str, object]] = MODEL.make_event

    def dated(*args: object) -> dict[str, object]:
        now[0] += timedelta(seconds=rng.choice((0, 1, 60, 600)))
        at: datetime = now[0] + timedelta(minutes=ahead[now[1]])
        return {**real(*args), "ts": at.isoformat()}

    written: set[bytes] = set()
    titles: set[str] = {"base"}
    said: str = ""
    MODEL.make_event = dated
    try:
        for step in range(rng.randint(8, 24)):
            repo: Path = rng.choice((a, b))
            now[1] = repo
            what: str = rng.choice(("task", "decision", "set", "list", "sync", "sync"))
            tasks: list[str] = sorted(x for x in STORE.load(repo) if x[0] == "T")
            if what == "sync":
                cloud.sync(repo)
                continue
            if what == "task" or (what != "list" and not tasks):
                what = "task"
                log_task(repo, f"task {step}")
                titles.add(f"task {step}")
            elif what == "decision":
                said += rk_run(
                    repo, "add", "decision", f"for {step}", "--owner", "user", "--then",
                    rng.choice(tasks), "--because", "x", "--desc", "d",
                )
                titles.add(f"for {step}")
            elif what == "set":
                said += rk_run(repo, "set", rng.choice(tasks), "--owner", f"w{step}")
            else:
                said += rk_run(repo, "list")
            written |= set(ledger_bytes(repo).splitlines())
        for _ in range(6):
            for repo in (a, b):
                now[1] = repo
                cloud.sync(repo)
                said += rk_run(repo, "list")
                written |= set(ledger_bytes(repo).splitlines())
    finally:
        MODEL.make_event = real
    raw: bytes = ledger_bytes(a)
    lines: list[bytes] = raw.splitlines()
    assert raw == ledger_bytes(b), "the two ledgers differ"
    assert len(lines) == len(set(lines)), "a line twice"
    assert set(lines) == written, "a line lost"
    assert view(a) == view(b)
    state: dict[str, Entry] = STORE.load(a)
    assert sorted(e.title for e in state.values()) == sorted(titles), view(a)
    assert GONE not in said and LEFT not in said, said
    assert "HARD" not in rk_run(a, "doctor") + rk_run(b, "doctor")


def test_random_work_in_a_cloud_folder() -> None:
    for seed in range(60):
        with tempfile.TemporaryDirectory() as d, settled():
            try:
                cloud_run(seed, Path(d))
            except AssertionError as err:
                raise AssertionError(f"seed {seed}: {err}") from err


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
            res: Any = GIT.git_teardown(repo, ["worktree", "remove", str(wt)])
        assert res.returncode != 0 and (wt / "results.csv").is_file(), res
        (repo / "new.md").write_text("x\n")
        err: str = raw_err(
            repo, "close", "T-2", "--note", "ok", "--checked", "c", "--desc", "d",
            "--ref", "new.md",
        )[2]
        assert "its refs are not committed: new.md" in err, err


@contextlib.contextmanager
def replaced_at_lock(repo: Path, times: int) -> Iterator[None]:
    """The first `times` that rk has opened the ledger and waits for its lock, git or a
    sync service puts a new file in its place."""
    real: Callable[[Any], None] = STORE.lock
    left: list[int] = [times]

    def lock(fh: BinaryIO) -> None:
        if left[0]:
            left[0] -= 1
            put_file(repo / CONST.LEDGER_REL, ledger_bytes(repo))
        real(fh)

    STORE.lock = lock
    try:
        yield
    finally:
        STORE.lock = real


def test_ledger_replaced_while_rk_waits() -> None:
    """The write goes into the file that is the ledger now, never into the deleted one;
    when the file changes all the time, nothing is written and rk says so."""
    if stand.WINDOWS:
        print("SKIP test_ledger_replaced_while_rk_waits: no open file is replaced there")
        return
    with tempfile.TemporaryDirectory() as d, clock(), settled():
        a, b = two_folders(Path(d))
        with replaced_at_lock(a, 2):
            log_task(a, "waited")
        assert "waited" in view(a), "a write is lost"
        with replaced_at_lock(a, 10**6):
            before: bytes = ledger_bytes(a)
            undone: list[int] = []
            try:
                STORE.append(
                    a, lambda _: [MODEL.make_event("x", "set", "T-1", {"note": "n"})],
                    lambda: undone.append(1),
                )
                raise AssertionError("written into a file that is gone")
            except MODEL.LedgerError as e:
                assert "nothing was written" in str(e) and "again" in str(e), e
            assert ledger_bytes(a) == before and undone == [1], undone
            code, out, _ = raw_err(a, "set", "T-1", "--note", "n")
            assert code == 1 and out.count("\n") == 1, out

        other: list[bytes] = [ledger_bytes(a), ledger_bytes(b)]  # B has no T-1
        ran: list[int] = []

        def slow(_: dict[str, Entry]) -> list[dict[str, object]]:
            ran.append(1)
            put_file(a / CONST.LEDGER_REL, other[len(ran) - 1])
            return [MODEL.make_event("x", "set", "T-1", {"note": "slow"})]

        # replaced later, while the command works out its lines: it does so once
        STORE.append(a, slow, lambda: undone.append(2))
        assert STORE.load(a)["T-1"].note == "slow" and (ran, undone) == ([1], [1])
        try:  # the new file does not have the entry
            STORE.append(a, slow, lambda: undone.append(3))
            raise AssertionError("a line about an entry that is not there")
        except MODEL.LedgerError as e:
            assert "nothing was written" in str(e), e
        assert ledger_bytes(a) == other[1] and undone == [1, 3], undone
        log_task(b, "B's")
        put_file(a / "pm/ledger 2.jsonl", ledger_bytes(b))
        with replaced_at_lock(a, 1):
            assert JOINED in rk_run(a, "list")
        assert "B's" in view(a)
        row: str = ev_line("T-9", "one")
        put_file(a / CONST.LEDGER_REL, (row + row.replace("one", "two")).encode())
        with replaced_at_lock(a, 1):
            assert len(STORE.repair_double(a, "lead")) == 1
        assert sorted(STORE.load(a)) == ["T-10", "T-9"]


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
        assert ledger_bytes(repo) == b"", ledger_bytes(repo)
        code, out, _ = raw_err(repo, "show", ODD)  # the error itself can be printed
        assert code == 1 and "bad ? title" in out, out
        lrun(repo, "add", "task", "whole \U0001f600", "--note", "n")
        assert STORE.load(repo)["T-1"].title == "whole \U0001f600"


def test_ledger_with_text_that_is_not_utf8_works() -> None:
    """An older rk took such a title: every command works again, doctor names the entry
    and the way out, and the way out works."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        put_file(repo / CONST.LEDGER_REL, ev_line("T-1", ODD).encode())
        for argv in (
            ("add", "task", "good \U0001f600", "--note", "n", "--desc", "d", "--link",
             "T-1"),
            ("list",), ("find", "title"), ("show", "T-1"), ("recent",), ("render",),
            ("session-start",), ("set", "T-1", "--note", "more"),
        ):
            r: subprocess.CompletedProcess[bytes] = subprocess.run(
                [sys.executable, "-I", str(RK_PY), *argv]
                + ([] if argv[0] == "session-start" else ["--repo", str(repo)]),
                cwd=repo, capture_output=True, check=False,
            )
            assert r.returncode == 0 and b"Traceback" not in r.stderr, (argv, r)
            if argv[0] in ("list", "find", "show"):
                assert b"bad ? title" in r.stdout, (argv, r)
        assert len(jl(repo)) == 3, "a line twice"
        assert "good \U0001f600" in (
            repo / CONST.STATUS_REL
        ).read_text(encoding="utf-8")
        code, out = doctor(repo)
        assert code == 0 and group(out, CHECKS.G_ON) == [], out
        assert group(out, CHECKS.G_HALF) == ["T-1 title: rk set T-1 --title TEXT"], out
        assert lrun(repo, "set", "T-1", "--title", "good title")[0] == 0
        out = doctor(repo)[1]
        assert group(out, CHECKS.G_HALF) == [], out


def test_fault_after_the_ledger_write_is_a_warning() -> None:
    """The entry is in the ledger, so the command succeeds and is not run again: when
    STATUS.md cannot be written, and when the disk does not confirm the line."""
    real: Callable[[int], None] = os.fsync

    def failing(_: int) -> None:
        raise OSError(errno.EIO, "injected")

    add: tuple[str, ...] = ("add", "task", "once", "--note", "n", "--desc", "d")
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "pm/STATUS.md.tmp").mkdir()
        code, out, err = raw_err(repo, *add)
        assert code == 0 and out.startswith("logged T-1"), out
        assert err.startswith("warning: ledger written") and "rk render" in err, err
        assert err.count("\n") == 1 and len(jl(repo)) == 1, err
        (repo / "pm/STATUS.md.tmp").rmdir()
        os.fsync = failing
        try:
            code, out, err = raw_err(repo, *add)
        finally:
            os.fsync = real
        assert code == 0 and out.startswith("logged T-2"), out
        assert "in the ledger" in err and err.count("\n") == 1, err
        assert len(jl(repo)) == 2 and "T-2" in (repo / CONST.STATUS_REL).read_text()


def test_file_errors_are_one_line() -> None:
    """No traceback: the file, the reason and what to do; before the write it also says
    that nothing was written."""
    real: Callable[[int, Any], int] = os.write

    def full(_: int, __: object) -> int:
        raise OSError(errno.ENOSPC, "No space left on device")

    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        os.write = full
        try:
            code, out, _ = raw_err(
                repo, "add", "task", "a", "--note", "n", "--desc", "d"
            )
        finally:
            os.write = real
        assert code == 1 and out.count("\n") == 1 and jl(repo) == [], out
        assert out.startswith(
            f"error: {CONST.LEDGER_REL}: No space left on device"
        ), out
        assert "nothing was written" in out and "again" in out, out
        config: Callable[..., Any] = STORE.load

        def unreadable(_: Path) -> dict[str, Entry]:
            raise PermissionError(errno.EACCES, "Permission denied", "/x/a file")

        STORE.load = unreadable
        try:
            code, out, _ = raw_err(repo, "list")
        finally:
            STORE.load = config
        assert code == 1 and out.count("\n") == 1, out
        assert out.startswith("error: /x/a file: Permission denied"), out


def test_line_ends_of_a_windows_checkout() -> None:
    """git's usual setting on Windows (core.autocrlf=true) writes \\r\\n into the
    checkout: that is no change of the ledger. With the kit's .gitattributes git writes
    \\n there too. A line that really changed is still found."""
    attributes: str = (kit_files.TEMPLATE_DIR / "gitattributes").read_text(
        encoding="utf-8"
    )
    for text, crlf in (("pm/ledger.jsonl merge=union\n", True), (attributes, False)):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = new_repo(Path(d))
            (repo / ".gitattributes").write_bytes(text.encode())
            (repo / ".gitignore").write_text("pm/STATUS.md\npm/.index/\n")
            log_task(repo, "one")
            log_task(repo, "two")
            commit_all(repo)
            here: Path = Path(d) / "clone"
            git(repo, "clone", "-q", "-c", "core.autocrlf=true", str(repo), str(here))
            assert (b"\r\n" in ledger_bytes(here)) is crlf, text
            code, out = doctor(here)
            assert code == 0 and "HARD" not in out, out
            log_task(here, "three")
            raw: bytes = ledger_bytes(here)
            assert CHECKS._head_lines(here, raw) == (2, None), text
            put_file(here / CONST.LEDGER_REL, raw.replace(b"two", b"2"))
            assert group(doctor(here)[1], CHECKS.G_HEAD)[0].startswith(
                f"{CONST.LEDGER_REL}:2 differs"
            ), text


def test_sync_in_a_checkout_with_windows_line_ends() -> None:
    """A project from before the new .gitattributes line, checked out with \\r\\n: after
    `rk sync --write` git sees no change of the ledger, stores \\n, and a merge with
    another computer holds no line twice."""

    def status(repo: Path) -> bytes:
        with env(**GIT_ENV):
            res: Any = GIT.run_git(repo, ["status", "--porcelain"])
        assert res.returncode == 0, res
        return res.stdout

    with tempfile.TemporaryDirectory() as d, clock(), env(**GIT_ENV):
        a, b = Path(d) / "a", Path(d) / "b"
        a.mkdir()
        rc, out = rk._inproc(
            ["init", str(a), "--kinds", "software", "--mode", "full"], True
        )
        assert rc == 0, out
        attributes: Path = a / ".gitattributes"
        new: str = attributes.read_text(encoding="utf-8")
        old: str = re.sub(r"(merge=union).*", r"\1", new)
        assert old != new, new
        attributes.write_bytes(old.encode())
        log_task(a, "one")
        commit_all(a)
        git(a, "clone", "-q", "-c", "core.autocrlf=true", str(a), str(b))
        assert b"\r\n" in ledger_bytes(b)
        rc, out = rk._inproc(["sync", str(b), "--write"], True)
        assert rc == 0 and "wrote .gitattributes" in out, out
        os.utime(b / CONST.LEDGER_REL, (1, 1))  # git must look into the file again
        assert CONST.LEDGER_REL.encode() not in status(b), status(b)
        commit_all(b)
        assert status(b) == b"", status(b)
        log_task(b, "two")
        commit_all(b)
        with env(**GIT_ENV):
            head: Any = GIT.run_git(b, ["show", f"HEAD:{CONST.LEDGER_REL}"])
        assert head.returncode == 0 and b"\r" not in head.stdout, head
        log_task(a, "three")
        commit_all(a)
        git(a, "pull", "-q", "--no-rebase", "--no-edit", str(b), "HEAD")
        lines: list[bytes] = [x.strip() for x in ledger_bytes(a).splitlines()]
        assert len(lines) == len(set(lines)) == 3, lines
        rk_run(a, "list")  # both logged a T-2: repaired here
        assert sorted(view(a)) == ["one", "three", "two"], view(a)
        assert "HARD" not in rk_run(a, "doctor") + rk_run(b, "doctor")


def test_planned_stage_with_a_new_number() -> None:
    """Two computers each plan a stage; the later one gets another number. Its folder
    keeps the name it was made with, and it can be renamed and opened."""
    with tempfile.TemporaryDirectory() as d, clock():
        a, b = two_computers(Path(d))
        for repo, name in ((a, "paper-aaa"), (b, "paper-bbb")):
            rk_run(repo, "add", "stage", name, "--desc", "d")
            (repo / f"pm/stages/P-2-{name}/notes/x.md").write_text("x\n")
        push(a)
        pull(b, "merge")
        assert 'now S-3' in rk_run(b, "list")
        assert "HARD" not in rk_run(b, "doctor"), rk_run(b, "doctor")
        code, out = lrun(b, "stage-rename", "S-3", "paper-ccc")
        assert code == 0 and "P-2-paper-bbb/ -> pm/stages/P-2-paper-ccc/" in out, out
        code, out = lrun(b, "stage-open", "S-3")
        assert code == 0 and "opened S-3: 02-paper-ccc" in out, out
        assert (b / "pm/stages/02-paper-ccc/notes/x.md").is_file()
        assert "HARD" not in rk_run(b, "doctor"), rk_run(b, "doctor")
        assert lrun(b, "stage-open", "S-2")[0] == 0  # the other one is not touched


def test_wait_for_the_lock_speaks_and_ends() -> None:
    """Another rk holds the lock and never lets go: one line that rk waits, then a
    refusal with nothing written. One that lets go in time is no error. A hook's rk
    says nothing: the hook reads its output and has a time limit of its own."""

    def add(said: list[str]) -> None:
        try:
            STORE.append(repo, lambda _: [json.loads(ev_line("T-1", "a"))])
            said.append("written")
        except MODEL.LedgerError as e:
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


def test_teardown_looks_past_git_settings() -> None:
    """The look at a worktree names what counts as a change: a git older than 2.31, to
    which rk cannot hand a setting, still shows the unsaved file, and a submodule with
    changes shows although the user's setting hides those."""
    real: Callable[..., Any] = subprocess.run

    def old_git(*args: object, **kw: dict[str, str]) -> object:  # read: kw["env"]
        if kw.get("env"):
            kw["env"] = {k: v for k, v in kw["env"].items() if k != "GIT_CONFIG_COUNT"}
        return real(*args, **kw)

    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        lib: Path = repo / "lib"
        lib.mkdir()
        (lib / "a.txt").write_text("a\n")
        git(lib, "init", "-q")
        git(lib, "add", "-A")
        git(lib, "commit", "-q", "-m", "c")
        commit_all(repo)  # `lib` as a submodule
        wt: Path = td_branch(repo, "t/T-1")
        lrun(repo, "close", "T-1", "--note", "ok")
        (wt / "results.csv").write_text("the only copy\n")
        git(repo, "config", "status.showUntrackedFiles", "no")
        subprocess.run = old_git
        try:
            out: str = td(repo)[1]
        finally:
            subprocess.run = real
        assert "worktree not clean: 1 uncommitted path" in out, out
        (wt / "results.csv").unlink()
        git(wt, "clone", "-q", str(lib), str(wt / "lib"))
        assert "1 remove, 0 keep" in td(repo)[1], td(repo)
        (wt / "lib/a.txt").write_text("changed\n")
        git(repo, "config", "diff.ignoreSubmodules", "all")
        out = td(repo)[1]
        assert "worktree not clean: 1 uncommitted path" in out, out


@contextlib.contextmanager
def git_works(repo: Path, new: bytes, held: bool, early: bool) -> Iterator[None]:
    """A git command in `repo` that puts the ledger `new` in place. It begins before rk
    does (`early`) or once rk is about to write, and has then decided on the file; it
    replaces it on rk's second wait, or when rk is through. `held`: index.lock is there
    until then; else git has let go of it between two steps."""
    folder: Path = repo / ".git"
    if folder.is_file():
        folder = Path(folder.read_text(encoding="utf-8").partition(": ")[2].strip())
    lock: Path = folder / "index.lock"
    sleep: Callable[[float], None] = time.sleep
    write: Callable[..., None] = STORE.write_whole
    left: list[int] = []  # one for each wait until git replaces the file

    def begin() -> None:
        left.extend((1, 1))
        lock.touch()
        if not held:
            lock.unlink()

    def end() -> None:
        left.clear()
        put_file(repo / CONST.LEDGER_REL, new)
        lock.unlink(missing_ok=True)

    def waiting(seconds: float) -> None:
        if left:
            left.pop()
            if not left:
                end()
        sleep(seconds)

    def writing(*args: object) -> None:
        STORE.write_whole = write
        begin()
        write(*args)

    time.sleep = waiting
    if early:
        begin()
    else:
        STORE.write_whole = writing
    try:
        yield
    finally:
        time.sleep, STORE.write_whole = sleep, write
        if left:
            end()


def test_entry_logged_while_git_replaces_the_ledger() -> None:
    """git decides which files it replaces and does it later. An entry logged in between
    is in the new ledger all the same, beside what git brought, also in a linked
    worktree; when git began first, rk waits and numbers it once."""
    with tempfile.TemporaryDirectory() as d, clock():
        a, b = two_computers(Path(d))
        start: bytes = ledger_bytes(b)
        log_task(b, "theirs")
        tree: Path = Path(d) / "tree"
        git(a, "worktree", "add", "-q", "-b", "side", str(tree))
        new: bytes = ledger_bytes(b)
        more: tuple[str, ...] = ("--note", "n", "--desc", "d")
        k: int = 0
        for repo in (a, tree):
            for held in (True, False):
                for early in (False, True):
                    case: tuple[str, bool, bool] = (repo.name, held, early)
                    k += 1
                    put_file(repo / CONST.LEDGER_REL, start)
                    with git_works(repo, new, held, early):
                        out: str = rk_run(repo, "add", "task", f"mine {k}", *more)
                    seen: dict[str, tuple[object, ...]] = view(repo)
                    assert "theirs" in seen and f"mine {k}" in seen, (case, seen)
                    assert "warning" not in out, (case, out)
                    number: object = seen[f"mine {k}"][0]
                    assert str(number) in out, (case, number, out)
                    assert early is ("two entries were" not in out), (case, out)
                    assert "HARD" not in rk_run(repo, "doctor"), case


def test_line_never_changes_another_entry() -> None:
    """git switches to another branch while rk closes an entry, and there its number
    stands for another one: that one stays as it is, and rk says that it did not work.
    The entry itself is not there, or it is there under the number it had before."""
    with tempfile.TemporaryDirectory() as d, clock():
        a, b = two_computers(Path(d))
        log_task(b, "theirs")
        log_task(a, "mine")
        mine, theirs = ledger_bytes(a), ledger_bytes(b)
        log_task(a, "third")  # T-2 beside my T-1
        third: bytes = ledger_bytes(a)
        put_file(a / CONST.LEDGER_REL, theirs + mine.splitlines(keepends=True)[-1])
        rk_run(a, "list")  # two entries were T-1: mine is T-2 now
        moved: bytes = ledger_bytes(a)
        assert view(a)["mine"][0] == "T-2", view(a)
        for eid, here, there in (("T-1", mine, theirs), ("T-2", moved, third)):
            close: tuple[str, ...] = (
                "close", eid, "--note", "ok", "--checked", "c", "--desc", "d"
            )
            for held in (True, False):  # replaced after the write
                put_file(a / CONST.LEDGER_REL, here)
                with git_works(a, there, held, early=False):
                    _, _, err = raw_err(a, *close)
                assert ledger_bytes(a) == there, (eid, held, view(a))
                assert "cannot make sure" in err and f"rk show {eid}" in err, err
            if stand.WINDOWS:
                print(f"left out: another file while rk holds it: {HELD_OPEN}")
                continue

            def switched(_: dict[str, Entry]) -> list[dict[str, object]]:
                put_file(a / CONST.LEDGER_REL, there)
                return [MODEL.make_event(
                    "x", "set", eid, {"status": "done", "note": "ok"}
                )]

            put_file(a / CONST.LEDGER_REL, here)
            undone: list[int] = []
            try:  # replaced before it
                STORE.append(a, switched, lambda: undone.append(1))
                raise AssertionError(f"another entry was changed: {view(a)}")
            except MODEL.LedgerError as e:
                assert "nothing was written" in str(e), e
            assert ledger_bytes(a) == there and undone == [1], (eid, undone)


def test_wait_for_git_has_an_end() -> None:
    """A lock that a crashed git left: rk writes after a while and says in one line that
    it cannot be sure. No wait in a git hook (that git waits for rk), none where pm/ is
    local only, and no git command of its own at any time."""
    old: float = getattr(STORE, "GIT_MAX_S", 0.0)
    add: tuple[str, ...] = ("add", "task", "x", "--note", "n", "--desc", "d")
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], float] = time.monotonic
    waits: list[float] = []  # for git only: rk also sleeps when a file is held

    def waiting(seconds: float) -> None:
        if sys._getframe(1).f_code.co_name == "let_git_finish":
            waits.append(seconds)
            assert len(waits) < 99, "rk waits for ever"
        else:
            sleep(seconds)

    def later() -> float:
        """The first wait for git uses up its time, and nothing else does."""
        return now() + 60 * len(waits)

    STORE.GIT_MAX_S = 60.0
    time.sleep, time.monotonic = waiting, later
    try:
        with tempfile.TemporaryDirectory() as d:
            repo, _ = two_computers(Path(d))
            lock: Path = repo / ".git/index.lock"
            lock.touch()
            code, out, err = raw_err(repo, *add)
            assert code == 0 and out.startswith("logged T-1"), out
            assert err.count("\n") == 1 and "rk show T-1" in err, err
            assert "x" in view(repo) and waits
            for name in ("GIT_INDEX_FILE", "GIT_DIR"):
                waits.clear()
                with env(**{name: "x"}):
                    code, out, err = raw_err(repo, *add)
                assert (code, err, waits) == (0, "", []), (name, out, err, waits)
            ev: dict[str, object] = MODEL.make_event("x", "set", "T-1", {"note": "n"})
            with git_spy() as calls:
                STORE.append(repo, lambda _: [ev])
            assert calls == [] and STORE.load(repo)["T-1"].note == "n", calls
            (repo / "pm/config.json").write_text('{"pm": "local"}', encoding="utf-8")
            waits.clear()
            assert raw_err(repo, *add)[2] == "" and not waits, waits
    finally:
        STORE.GIT_MAX_S, time.sleep, time.monotonic = old, sleep, now


def test_read_while_git_writes_the_ledger() -> None:
    """A read meets the half file git has written so far: rk waits for git and reads
    again (DB-320). A file that parses is never waited for, and a broken line is told
    at once when git is not at work."""
    with tempfile.TemporaryDirectory() as d:
        repo, _ = two_computers(Path(d))
        log_task(repo, "one")
        path: Path = repo / CONST.LEDGER_REL
        lock: Path = repo / ".git/index.lock"
        whole: bytes = ledger_bytes(repo)
        sleep: Callable[[float], None] = time.sleep
        waits: list[float] = []

        def waiting(seconds: float) -> None:
            waits.append(seconds)
            put_file(path, whole)  # git is through
            lock.unlink(missing_ok=True)
            sleep(seconds)

        time.sleep = waiting
        try:
            lock.touch()
            assert "one" in rk_run(repo, "list") and not waits
            put_file(path, whole[:-20])
            assert "one" in rk_run(repo, "list") and waits
            put_file(path, whole + b"{broken\n")
            os.utime(repo / ".git", (0, 0))  # git has long been quiet
            waits.clear()
            code, out, err = raw_err(repo, "list")
            assert code == 1 and "not a JSON line" in out + err and not waits, err
        finally:
            time.sleep = sleep


def test_reads_wait_once_for_a_killed_git() -> None:
    """git was killed half way: its lock stays and the ledger ends in half a line. The
    first read waits, the next ones of this process do not (T-715). A lock or a ledger
    that has changed is a git at work: waited for again. A write waits each time."""
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], float] = time.monotonic
    waits: list[float] = []  # for git only; each uses up the whole time

    def waiting(seconds: float) -> None:
        if sys._getframe(1).f_code.co_name == "let_git_finish":
            waits.append(seconds)
        else:
            sleep(seconds)

    def later() -> float:
        return now() + 60 * len(waits)

    def waited(call: Callable[[], object]) -> int:
        """How often `call`, which must refuse the half line, waited for git."""
        waits.clear()
        try:
            call()
        except MODEL.LedgerError:
            return len(waits)
        raise AssertionError("half a line was read")

    with tempfile.TemporaryDirectory() as d:
        repo, _ = two_computers(Path(d))
        log_task(repo, "one")
        path: Path = repo / CONST.LEDGER_REL
        lock: Path = repo / ".git/index.lock"
        whole: bytes = ledger_bytes(repo)
        lock.touch()
        put_file(path, whole[:-20])

        def read() -> object:
            return STORE.load(repo)

        def write() -> object:
            return STORE.append(repo, lambda _: [])

        time.sleep, time.monotonic = waiting, later
        try:
            counts: list[int] = [waited(read) for _ in range(3)]
            assert counts == [1, 0, 0], counts
            assert waited(write) == 1 and waited(read) == 0
            lock.write_bytes(b"new")
            assert [waited(read) for _ in range(2)] == [1, 0], "another lock"
            put_file(path, whole[:-10])
            assert [waited(read) for _ in range(2)] == [1, 0], "git wrote more"
        finally:
            time.sleep, time.monotonic = sleep, now
        put_file(path, whole)
        assert STORE.load(repo)["T-1"].title == "one"


def test_add_done_takes_checked() -> None:
    """Work that is logged as done when it is added says how it was checked, stored
    and shown as close does it (DB-303)."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        add: tuple[str, ...] = (
            "add", "task", "mine", "--owner", "user", "--note", "n", "--desc", "d"
        )
        done: tuple[str, ...] = (*add, "--status", "done")
        assert lrun_raw(repo, *done, "--checked", " I looked at it ")[0] == 0
        assert lrun_raw(repo, *done)[0] == 0
        assert "\nchecked: I looked at it\n" in lrun(repo, "show", "T-1")[1]
        assert "\nchecked: done, not checked\n" in lrun(repo, "show", "T-2")[1]
        for argv in (
            (*add, "--checked", "c"),
            (*add, "--checked", ""),
            (*add, "--status", "dropped", "--checked", "c"),
            ("add", "decision", "x", "--owner", "user", "--desc", "d", *FOLLOW,
             "--status", "done", "--checked", "c"),
            ("add", "event", "x", "--status", "done", "--checked", "c"),
        ):  # fmt: skip
            out: str = raw_refused(repo, *argv)
            assert "--checked: only with --status done" in out, (argv, out)
        assert "placeholder" in raw_refused(repo, *done, "--checked", "<how>")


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
    state: dict[str, Entry] = STORE.load(repo)
    return " ".join(state[i].status for i in ids)


def test_fixes_is_stored_and_shown() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 3, "DB-1,DB-2", "")
        t: Entry = STORE.load(repo)["T-1"]
        assert (t.extra["fixes"], t.links) == ("DB-1, DB-2", ["DB-1", "DB-2"]), t
        assert "fixes" not in STORE.load(repo)["T-2"].extra
        do(repo, "set T-2 --fixes DB-3 --fixes DB-1")
        do(repo, "set T-1 --fixes DB-3 --fixes-drop DB-2")
        t = STORE.load(repo)["T-1"]
        assert t.extra["fixes"] == "DB-1, DB-3", t
        assert t.links == ["DB-1", "DB-2", "DB-3"], "a link stays"
        assert "unchanged" in do(repo, "set T-1 --fixes DB-3")
        assert "\nfixes: DB-1 open, DB-3 open\n" in do(repo, "show T-1")
        do(repo, "start T-2")
        assert "\nfixed by: T-1 open, T-2 running\n" in do(repo, "show DB-1")
        assert "fixed by" not in do(repo, "show DB-2")
        assert do(repo, "show DB-1 --field fixed_by") == "T-1 open\nT-2 running\n"
        assert do(repo, "show T-1 --field fixes") == "DB-1 open\nDB-3 open\n"
        assert do(repo, "show T-1 DB-2 --field fixes") == (
            "T-1:\nDB-1 open\nDB-3 open\nDB-2:\n")
        (e,) = json.loads(do(repo, "show T-1 --json"))["entries"]
        assert e["extra"]["fixes"] == "DB-1, DB-3", e
        do(repo, "set T-1 --fixes-drop DB-1,DB-3")
        assert "\nfixes:" not in do(repo, "show T-1")


def test_fixes_refusals() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 1, "DB-1", "")
        task: tuple[str, ...] = ("add", "task", "x", "--note", "n", "--fixes")
        for argv, want in (
            (("set", "DB-1", "--fixes", "DB-1"),
             "DB-1 is a debt: --fixes and --fixes-drop go on the task that repairs a "
             "debt: rk set T-<n> --fixes DB-<n>"),
            (("set", "T-2", "--fixes", "T-1"),
             "--fixes T-1: T-1 is a task, and a task repairs a debt; name another "
             "entry with --link T-1"),
            ((*task, "S-1"), "--fixes S-1: S-1 is a stage, and"),
            ((*task, "DB-9"), "DB-9"),
            ((*task, ""), "--fixes needs the id of a debt: --fixes DB-<n>"),
            (("set", "T-2", "--fixes-drop", "DB-1"),
             "--fixes-drop DB-1: T-2 does not say that it repairs it (fixes: none)"),
            (("add", "debt", "x", "--fixes", "DB-1"), "--fixes: only on a task"),
        ):
            assert want in (out := refused(repo, *argv)), (argv, out)
        out: str = refused(repo, "set", "T-1", "T-2", "--fixes", "T-1")
        assert out.count("a task repairs a debt") == 1, "said once, not per task"
        do(repo, "set T-1 T-2 --fixes DB-1")  # shared by several
        assert STORE.load(repo)["T-2"].extra["fixes"] == "DB-1"
        assert lrun_exit(repo, "set", "T-1", "T-2", "--fixes-drop", "DB-1") != 0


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
        e: Entry = STORE.load(repo)["DB-1"]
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
            e: Entry = STORE.load(repo)["DB-1"]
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
        e = STORE.load(repo)["DB-1"]
        assert (e.status, e.extra["checked"]) == ("done", ""), e


def test_giving_up_a_task_closes_no_debt() -> None:
    """A debt goes forward only through a task that repairs it: not when another one is
    given up, also not after the first repair did not hold. Taken up again, that task
    moves the debt as ever."""
    ends: tuple[tuple[str, str, str], ...] = (
        ("close", "open", "rk close"), ("staged", "open", "rk staged"),
        ("close", "staged", "rk land"),
    )
    for give_up, (first, debt, way) in itertools.product(
        ("drop T-2", "shelve T-2", "set T-2 --fixes-drop DB-1"), ends
    ):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = with_debts(Path(d), 1, "DB-1", "DB-1")
            do(repo, f"{first} T-1")
            if debt == "staged":
                do(repo, "staged T-2")
            out: str = do(repo, give_up)
            line: str = (f"  DB-1 stays {debt}: only T-1 repaired it; if that is all: "
                         f'{way} DB-1 --note "repaired by T-1"\n')
            assert line in out and words(repo, "DB-1") == debt, (give_up, out)
            back: str = "reopen T-2"
            if give_up.startswith("set"):
                back = "set T-2 --fixes DB-1"
            do(repo, back)
            do(repo, "close T-2")
            want: str = "done" if first == "close" else "staged"
            assert words(repo, "DB-1") == want, (give_up, first)
    for give_up in ("drop T-2", "shelve T-2", "set T-2 --fixes-drop DB-1"):
        with tempfile.TemporaryDirectory() as d:  # the first repair did not hold
            repo = with_debts(Path(d), 1, "DB-1")
            do(repo, "close T-1")
            do(repo, "reopen DB-1")
            do(repo, "add task", "again", "--note", "n", "--desc", "d",
               "--fixes", "DB-1")
            assert "  DB-1 stays open: only T-1 repaired it" in do(repo, give_up)
            assert words(repo, "DB-1") == "open", give_up
    for both in ("T-1 T-2", "T-2 T-1"):
        with tempfile.TemporaryDirectory() as d:  # one is given up, one repairs it
            repo = with_debts(Path(d), 1, "", "")
            do(repo, "close T-1")
            do(repo, "drop T-2")
            do(repo, f"set {both} --fixes DB-1")
            assert words(repo, "DB-1") == "done", both


def test_given_up_debt_stays_so() -> None:
    for cmd, status in (("drop", "dropped"), ("shelve", "shelved")):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = with_debts(Path(d), 1, "DB-1")
            do(repo, f"{cmd} DB-1")
            for step in ("staged T-1", "land T-1"):
                assert "DB-1" not in do(repo, step)
                assert words(repo, "DB-1") == status, (cmd, step)


def test_several_in_one_call() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 3, "DB-1,DB-2", "DB-2")
        out: list[str] = do(repo, "staged T-1 T-2").splitlines()
        assert out == [
            "staged T-1: on t/x (stage S-1)",
            "  DB-1 staged with it (repaired by T-1)",
            "staged T-2: on t/x (stage S-1)",
            "  DB-2 staged with it (repaired by T-1, T-2)",
        ], out
        n: int = len(jl(repo))
        out = do(repo, "land T-1 DB-1").splitlines()  # the debt named with its task
        assert len(out) == 3 and len(jl(repo)) == n + 2, out
        assert out[1] == "  DB-2 stays staged: T-2 repairs it too and is staged", out
        e: Entry = STORE.load(repo)["DB-1"]
        assert (e.status, e.extra["reason"]) == ("done", "merged"), e
        assert words(repo, "DB-2") == "staged"


def test_bare_land_and_debts() -> None:
    """A bare land takes a debt with its tasks, never before the last of them."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 2, "DB-1")
        do(repo, "staged T-1 DB-2")
        out: str = do(repo, "land")
        assert words(repo, "T-1", "DB-1", "DB-2") == "done done done", out
        assert "  DB-1 landed with it" in out and out.count("DB-1") == 1, out
    with tempfile.TemporaryDirectory() as d:
        repo = with_debts(Path(d), 1, "DB-1", "DB-1")
        do(repo, "staged T-1 T-2")
        do(repo, "set T-2 --stage", assert_other_stage(repo))
        out = do(repo, "land --stage S-1")
        assert words(repo, "T-1", "T-2", "DB-1") == "done staged staged", out
        line: str = "DB-1 stays staged: T-2 repairs it too and is staged\n"
        assert out.count("DB-1") == 1 and f"  {line}" in out, out
        do(repo, "land T-2")
        assert words(repo, "DB-1") == "done"
    with tempfile.TemporaryDirectory() as d:  # staged by hand, its task is not
        repo = with_debts(Path(d), 2, "DB-1")
        do(repo, "staged DB-1")
        line = "DB-1 stays staged: T-1 repairs it and is open\n"
        assert do(repo, "land --stage S-1") == f"landed 0\n{line}"
        do(repo, "staged DB-2")
        out = do(repo, "land")
        assert out.startswith("landed DB-2: ") and out.endswith(f"\n{line}"), out
        assert words(repo, "DB-1", "DB-2") == "staged done", out
        assert_other_stage(repo)
        assert do(repo, "land --stage S-2") == "landed 0\n", "not of this stage"
        assert do(repo, "land") == f"landed 0\n{line}", "no stage: every one"
        do(repo, "land DB-1")  # named: the user says so
        assert words(repo, "DB-1") == "done"


def assert_other_stage(repo: Path) -> str:
    """A second open stage in `repo`; its id."""
    assert lrun(repo, "add", "stage", "software-y", "--open")[0] == 0
    return "S-2"


def test_ways_back_and_afterwards() -> None:
    with tempfile.TemporaryDirectory() as d:  # closed without a branch
        repo: Path = with_debts(Path(d), 1, "DB-1")
        out: str = do(repo, "close T-1")
        assert "  DB-1 closed with it (repaired by T-1)" in out, out
    for cmd in ("drop", "shelve", "reopen"):  # the only one that repairs it
        with tempfile.TemporaryDirectory() as d:
            repo = with_debts(Path(d), 1, "DB-1")
            do(repo, "staged T-1")
            out = do(repo, f"{cmd} T-1")
            why: str = "T-1 repairs it and is open" if cmd == "reopen" else (
                "no task repairs it now")
            assert f"  DB-1 back to open: {why}\n" in out, out
            assert words(repo, "DB-1") == "open", cmd
    for cmd, want in (("staged", "staged"), ("close", "done")):  # named afterwards
        with tempfile.TemporaryDirectory() as d:
            repo = with_debts(Path(d), 1, "")
            do(repo, f"{cmd} T-1")
            out = do(repo, "set T-1 --fixes DB-1")
            assert words(repo, "DB-1") == want and "  DB-1 " in out, out
            out = do(repo, "set T-1 --fixes-drop DB-1")
            assert words(repo, "DB-1") == ("open" if want == "staged" else "done"), out
    with tempfile.TemporaryDirectory() as d:  # a task logged when it was done
        repo = with_debts(Path(d), 1)
        do(repo, "add task", "x", "--note", "n", "--desc", "d", "--status", "done",
           "--fixes", "DB-1")
        e: Entry = STORE.load(repo)["DB-1"]
        assert (e.status, e.extra["checked"]) == ("done", ""), "a task without proof"


def test_debt_moved_by_hand_stays() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 2, "DB-1", "")
        do(repo, "staged DB-1")
        do(repo, "start T-1")
        do(repo, "set T-1 --note more")
        do(repo, "staged T-2")
        assert words(repo, "DB-1") == "staged", "its task said nothing new"
        do(repo, "land T-2")
        do(repo, "staged T-1")
        assert words(repo, "DB-1") == "staged"
        do(repo, "land T-1")
        e: Entry = STORE.load(repo)["DB-1"]
        assert (e.status, e.extra["checked"]) == ("done", "ran it"), "its own proof"
        do(repo, "start DB-2")  # running stays running
        do(repo, "add task", "x", "--note", "n", "--desc", "d", "--fixes", "DB-2")
        do(repo, "start T-3")
        assert words(repo, "DB-2") == "running"
        do(repo, "staged T-3")
        assert words(repo, "DB-2") == "staged"
        do(repo, "start DB-2")  # taken up by hand: it runs on with its task
        assert "DB-2" not in do(repo, "start T-3")
        assert words(repo, "DB-2") == "running"


def test_debt_that_cannot_move() -> None:
    """The task's command works; the receipt says why the debt stays and what to do."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 0, "")
        debt: str = add_bare(repo, "debt", "old")
        do(repo, f"set T-1 --fixes {debt}")
        out: str = do(repo, "staged T-1")
        want: str = f'rk staged {debt} --note "repaired by T-1" --desc "<for a human>"'
        assert f"  {debt} stays open: it has no desc; {want}\n" in out, out
        assert words(repo, "T-1", debt) == "staged open"
        assert f"{debt} (open, its tasks: staged): {want}" in do(repo, "doctor")
    with tempfile.TemporaryDirectory() as d:
        repo = with_debts(Path(d), 0, "")
        assert lrun(repo, "add", "stage", "paper-z")[0] == 0  # planned
        do(repo, "add debt x --desc d --stage S-2")
        do(repo, "set T-1 --fixes DB-1")
        out = do(repo, "staged T-1")
        assert "  DB-1 stays open: " in out and "rk staged DB-1" in out, out
        out = do(repo, "land T-1")  # nobody saw it staged: a person closes it
        assert (
            "  DB-1 stays open: it was not staged when T-1 ended; if it is repaired: "
            'rk close DB-1 --note "repaired by T-1"\n'
        ) in out, out
        assert words(repo, "T-1", "DB-1") == "done open", out
        do(repo, "close DB-1")  # a debt of any stage can be closed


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


def test_a_debt_behind_tasks_that_were_done_names_the_way() -> None:
    """Reopened, its tasks say nothing new: it stays, and the receipt has the command."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 2, "DB-1", "")
        do(repo, "close T-1 T-2")
        do(repo, "reopen DB-1")
        for line, by in (("set T-1 --fixes DB-2", "T-1"),
                         ("set T-2 --fixes DB-1", "T-1, T-2")):
            assert (
                "  DB-1 stays open: its tasks were done before; if it is repaired: "
                f'rk close DB-1 --note "repaired by {by}"\n'
            ) in (out := do(repo, line)), out
        assert words(repo, "DB-1", "DB-2") == "open done"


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


def test_question_about_a_link_comes_seldom() -> None:
    """Once per piece of work, not for a debt that its task only found, and short."""
    with tempfile.TemporaryDirectory() as d:  # not again when it lands
        repo: Path = with_debts(Path(d), 1, "")
        do(repo, "set T-1 --link DB-1")
        assert "only linked" in do(repo, "staged T-1")
        assert "only linked" not in do(repo, "land T-1")
        do(repo, "staged DB-1")
        assert "only linked" not in do(repo, "land DB-1")
    with tempfile.TemporaryDirectory() as d:  # the debt is younger than the task
        repo = with_debts(Path(d), 0, "")
        do(repo, "add debt", "found by it", "--desc", "d", "--link", "T-1")
        assert "only linked" not in do(repo, "close T-1")
        assert "only linked" not in do(repo, "close DB-1")
    with tempfile.TemporaryDirectory() as d:  # five pairs, three of them named
        repo = with_debts(Path(d), 5, "", "")
        do(repo, "set T-1 --link DB-1,DB-2")
        do(repo, "set T-2 --link DB-3,DB-4,DB-5")
        assert do(repo, "close T-1 T-2").splitlines()[-1] == (
            "note: only linked: does T-1 repair DB-1, DB-2; does T-2 repair DB-3? If "
            "so: rk set T-1 --fixes DB-1,DB-2; rk set T-2 --fixes DB-3; +2 more")


def test_question_about_a_link_of_a_task_logged_as_done() -> None:
    for status, asked in (("done", True), ("open", False)):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = with_debts(Path(d), 1)
            out: str = do(repo, "add task", "x", "--note", "n", "--desc", "d",
                          "--link", "DB-1", "--status", status)
            assert ("rk set T-1 --fixes DB-1" in out) == asked, (status, out)


def test_new_task_on_a_done_debt_is_noted() -> None:
    """The debt stays done, and the receipt of the open task that repairs it says so."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 1, "DB-1")
        do(repo, "close T-1")
        out: str = do(repo, "add task", "x", "--note", "n", "--desc", "d",
                      "--fixes", "DB-1")
        assert "note: DB-1 stays done, but T-2 repairs it too and is open" in out, out
        assert "rk reopen DB-1" in out and words(repo, "DB-1") == "done", out


def test_doctor_debt_behind_its_tasks() -> None:
    """Two computers can leave a debt behind its tasks; only that way round, and never
    for a plain link."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 4, "", "", "")
        do(repo, "set T-3 --link DB-4")
        do(repo, "close T-1 T-3")
        do(repo, "staged T-2 DB-3")

        def named(_: object) -> list[dict[str, object]]:
            """The tasks get their debts, as a merge would bring them: none moves."""
            return [
                MODEL.make_event("lead", "set", t, {"fixes": ids})
                for t, ids in (("T-1", "DB-1, DB-3"), ("T-2", "DB-2"))
            ]

        STORE.append(repo, named)
        out: str = do(repo, "doctor --limit 0")
        for line in (
            'DB-1 (open, its tasks: done): rk close DB-1 --note "repaired by T-1"',
            'DB-2 (open, its tasks: staged): rk staged DB-2 --note "repaired by T-2"',
            'DB-3 (staged, its tasks: done): rk land DB-3 --note "repaired by T-1"',
        ):
            assert line in out, (line, out)
        assert "DB-4 (" not in out and "HARD" not in out, out
        for line in ("close DB-1", "staged DB-2", "land DB-3"):
            do(repo, line)
        assert "its tasks:" not in do(repo, "doctor --limit 0")
    with tempfile.TemporaryDirectory() as d:  # reopened by hand: both ways are named
        repo = with_debts(Path(d), 2, "DB-1", "DB-1", "DB-2")
        do(repo, "close T-1 T-2")
        do(repo, "reopen DB-1")
        do(repo, "staged DB-2")  # further than its task: nothing to say
        out = do(repo, "doctor --limit 0")
        drops: list[str] = [f"set {t} --fixes-drop DB-1" for t in ("T-1", "T-2")]
        assert (
            'DB-1 (open, its tasks: done): rk close DB-1 --note "repaired by T-1, T-2"'
            f"; if the repair did not hold: rk {drops[0]}; rk {drops[1]}\n"
        ) in out, out
        assert "DB-2 (" not in out, out
        for line in drops:
            do(repo, line)
        assert "its tasks:" not in do(repo, "doctor --limit 0")
        assert words(repo, "DB-1") == "open"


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
                for e in STORE.load(a).values() if e.type == "task"
            }
            assert got == {
                "work one": ("T-1", "DB-1"), "work two": ("T-2", "DB-2")}, (how, got)
            do(a, "staged T-2")
            assert words(a, "DB-1", "DB-2") == "open staged"


def test_brief_check_takes_a_debt_back() -> None:
    """A task that a brief starts again takes its debt with it, as rk start does."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = with_debts(Path(d), 1, "DB-1")
        do(repo, "staged T-1")
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-1\n")
        assert code == 0 and out == (
            "started T-1: work 1\n"
            "  DB-1 back to open: T-1 repairs it and is running\n"
            "note: T-1 was staged and is running again\n"
        ), out
        assert words(repo, "T-1", "DB-1") == "running open"


# ---- T-648: small faults of the ledger commands -----------------------------


def test_doctor_path_behind_a_link_keeps_the_ignore_check() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        (repo / "real").mkdir()
        try:
            (repo / "link").symlink_to(repo / "real", target_is_directory=True)
        except OSError:  # Windows without the right to make links
            return
        (repo / ".gitignore").write_text("build/\n")
        commit_all(repo)
        (repo / "build").mkdir()
        made: list[Path] = [repo / "build" / "gone.md", repo / "link" / "gone.md"]
        for p in made:  # `set` takes a ref that is there; it goes afterwards
            p.write_text("x")
        assert lrun(
            repo, "set", "T-1", "--ref", "build/gone.md", "--ref", "link/gone.md"
        )[0] == 0
        for p in made:
            p.unlink()
        out: str = doctor(repo)[1]
        assert group(out, CHECKS.G_IGNORED_GONE) == ["T-1 build/gone.md"], out


def test_files_git_refuses_to_judge_do_not_hide_the_others() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        git(repo, "init", "-q")
        (repo / "real").mkdir()
        try:
            for name in ("data", "link"):
                (repo / name).symlink_to(repo / "real", target_is_directory=True)
        except OSError:  # Windows without the right to make links
            return
        (repo / ".gitignore").write_text("/data\n*.log\n")
        # a submodule that was not fetched: an empty folder, and git refuses its files
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},lost")
        # a clone in the folder that is no submodule: git answers for its files
        (repo / "clone").mkdir()
        git(repo / "clone", "init", "-q")
        refs: list[str] = [
            f"{x}/{i}.md" for x in ("data", "link", "lost") for i in range(9)]
        refs += ["clone/a.md", "clone/b.log", "c.log"]
        calls: list[list[str]] = []
        real: Callable[..., subprocess.CompletedProcess[bytes] | None] = GIT.run_git

        def counted(
            at: Path, args: list[str], data: bytes = b""
        ) -> subprocess.CompletedProcess[bytes] | None:
            calls.append(args)
            return real(at, args, data)

        with mock.patch.object(GIT, "run_git", counted):
            got: set[str] = CHECKS._ignored(repo, refs)
        # what lies behind an ignored link is ignored with it
        want: set[str] = {r for r in refs if r.startswith("data/") or ".log" in r}
        assert got == want, got ^ want
        assert len(calls) == 2, calls  # the submodules, then all paths at once


def test_commit_files_with_a_git_before_2_31() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = traced_repo(Path(d))
        git(repo, "merge", "-q", "--no-ff", "-m", "merge", "t/T-1")
        real: Callable[..., subprocess.CompletedProcess[bytes] | None] = GIT._git_run

        def old_git(
            where: Path, args: list[str], stdin: bytes = b""
        ) -> subprocess.CompletedProcess[bytes] | None:
            if "--diff-merges=first-parent" in args:
                return subprocess.CompletedProcess(args, 128, b"", b"fatal: unknown\n")
            return real(where, args, stdin)

        with mock.patch.object(GIT, "_git_run", old_git):
            code, out, err = raw_err(
                repo, "set", "T-1", "--commit", head_of(repo), "--desc", "x"
            )
        files: list[dict[str, object]] = STORE.load(repo)["T-1"].files
        assert {str(x["path"]) for x in files} == {*TRACED, "new.txt"}, (out, err)
        with git_spy(fail="show --name-status"):  # git fails: its reason is passed on
            code, out, err = raw_err(repo, "set", "T-1", "--commit", head_of(repo))
        assert "boom" in err, (code, out, err)


def test_kind_file_not_utf8_is_one_line_with_its_name() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "pm" / "kinds" / "k.md").write_bytes(b"# na\xefve\n")
        code, out = lrun(repo, "add", "task", "t", "--note", "n")
        assert code == 1 and "pm/kinds/k.md" in out, out
        assert out.count("\n") == 1, out


def test_search_file_below_a_folder_with_a_hash() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        (repo / "src" / "C#").mkdir(parents=True)
        (repo / "src" / "C#" / "a.cs").write_text("x")
        assert lrun(
            repo, "add", "task", "t", "--note", "n", "--ref", "src/C#/a.cs"
        )[0] == 0
        assert "T-1" in lrun(repo, "search", "--file", "src/C#/a.cs")[1]
        assert "T-1" not in lrun(repo, "search", "--file", "src/C")[1]


def test_line_end_behind_a_name_label_or_hash_is_refused() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        lrun(repo, "add", "task", "t", "--note", "n")
        for argv in (
            ("add", "task", "u", "--note", "n", "--owner", "bob\n"),
            ("add", "task", "u", "--note", "n", "--label", "03b/W4\n"),
            ("set", "T-1", "--commit", "abcd1234\n"),
            ("start", "T-1", "--branch", "t/T-1\n"),
        ):
            code, out = lrun(repo, *argv)
            assert code == 1, (argv, out)
        assert list(STORE.load(repo)) == ["T-1"]


def test_close_warning_reads_a_ref_as_a_path_not_a_pattern() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = staged_repo(Path(d))
        (repo / "a[1].md").write_text("x")
        commit_all(repo)
        (repo / "a1.md").write_text("x")  # uncommitted, and no ref of T-1
        code, out, err = close_err(repo, "close", "T-1", "--note", "ok",
                                   "--ref", "a[1].md")
        assert code == 0 and err == "", (out, err)


def test_import_reads_a_file_with_a_bom() -> None:
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        repo: Path = new_repo(root)
        rows: Path = write_rows(root, IMPORT_ROWS)
        rows.write_bytes(b"\xef\xbb\xbf" + rows.read_bytes())
        code, out = lrun(repo, "import", str(rows))
        assert code == 0 and "total 4 imported" in out, out


def test_updated_does_not_go_back_across_time_zones() -> None:
    def line(ev: str, ts: str, **f: object) -> str:
        got: dict[str, object] = MODEL.make_event("lead", ev, "T-1", f)
        return json.dumps({**got, "ts": ts}) + "\n"

    add: str = line(
        "add", "2026-01-05T12:00:00+01:00", type="task", title="t", status="open",
        owner="lead", stage="", note="", links=[], refs=[],
    )
    with tempfile.TemporaryDirectory() as d:
        repo: Path = new_repo(Path(d))
        # 09:30 UTC, from a clock that is behind: older than the add (11:00 UTC)
        (repo / CONST.LEDGER_REL).write_text(
            add + line("set", "2026-01-05T11:30:00+02:00", note="a")
        )
        assert STORE.load(repo)["T-1"].updated == "2026-01-05T12:00:00+01:00"
        # 11:30 UTC: later, though its text sorts first
        (repo / CONST.LEDGER_REL).write_text(
            add + line("set", "2026-01-05T11:30:00+00:00", note="b")
        )
        assert STORE.load(repo)["T-1"].updated == "2026-01-05T11:30:00+00:00"


def test_teardown_keeps_files_git_does_not_look_at() -> None:
    """A changed file that git was told not to look at is missing in `git status`: the
    worktree stays all the same. One that a sparse checkout left out holds no work."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = td_repo(Path(d))
        for name in ("a.txt", "b.txt"):
            (repo / name).write_text("1\n")
        commit_all(repo)
        wt: Path = td_branch(repo, "t/T-1")
        lrun(repo, "close", "T-1", "--note", "ok")
        for flag, name in (("assume-unchanged", "a.txt"), ("skip-worktree", "b.txt")):
            git(wt, "update-index", f"--{flag}", name)
            (wt / name).write_text("the only copy\n")
            code, out = td(repo, "T-1", "--run")
            assert "worktree not clean: 1 file marked" in out, (flag, out)
            assert (wt / name).read_text() == "the only copy\n", flag
            git(wt, "update-index", f"--no-{flag}", name)
            git(wt, "checkout", "-q", "--", name)
        git(wt, "update-index", "--skip-worktree", "b.txt")
        (wt / "b.txt").unlink()
        assert "1 remove, 0 keep" in td(repo)[1], td(repo)


def test_windows_runs_no_git_of_the_project() -> None:
    """Windows finds a git.exe in the current folder before the installed one, as a
    relative path: one that came with a project is not run."""
    ran: list[object] = []
    here: str = os.getcwd()
    with tempfile.TemporaryDirectory() as d, as_windows(), env(PATH=f".{os.pathsep}"):
        real: tuple[Any, Any] = (GIT.shutil.which, GIT.subprocess.run)
        GIT.shutil.which = lambda name: os.path.join(".", f"{name}.EXE")
        GIT.subprocess.run = lambda *a, **k: ran.append(a)
        (Path(d) / "git.exe").touch()
        os.chdir(d)
        try:
            said: str = GIT.skip_reason(Path(d))
            assert GIT.run_git(Path(d), ["status"]) is None
        finally:
            os.chdir(here)
            GIT.shutil.which, GIT.subprocess.run = real
    assert (said, ran) == ("git: no git binary; git checks skipped", []), (said, ran)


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
        real: tuple[Any, Any] = (GIT.shutil.which, GIT.subprocess.run)
        GIT.subprocess.run = lambda argv, **k: ran.append(argv[0])
        os.chdir(repo)
        try:
            for found in (os.path.join(".", "git.exe"), str(batch / "git.bat")):
                GIT.shutil.which = lambda name, found=found: found
                with env(PATH=path):
                    GIT.run_git(repo, ["status"])
        finally:
            os.chdir(here)
            GIT.shutil.which, GIT.subprocess.run = real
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
