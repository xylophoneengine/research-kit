#!/usr/bin/env python3
"""What rk asks Windows about a process (windows.py), and the four places that ask.
Run: python3 -I test_windows.py (PASS/FAIL per test).

The first part needs Windows: real processes, which this suite starts and ends itself.
None of its tests waits for a time: a child says when it runs, and ends when its input
does. The second part runs on every system, with stand-ins for the answers of Windows.
"""

from __future__ import annotations

import contextlib
import ctypes
import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import test_stand_in as stand  # noqa: E402

_spec: ModuleSpec | None = importlib.util.spec_from_file_location(
    "rk", stand.SCRIPTS / "rk.py"
)
assert _spec is not None and _spec.loader is not None
_spec.loader.exec_module(importlib.util.module_from_spec(_spec))  # the package is known
windows: ModuleType = importlib.import_module("research_kit.scripts.windows")
hook_const: ModuleType = importlib.import_module("research_kit.scripts.hook.constants")
hook_base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
rk_const: ModuleType = importlib.import_module("research_kit.scripts.ledger.constants")
session_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.session"
)
viewer: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.viewer.running"
)

FLAGS: tuple[str, ...] = ("--team-name", "x", "--agent-id", "y@x")
NEVER: int = 0x7FFFFFFC  # no pid gets this high: Windows counts up from 4 and reuses
# what a caller could set to move the temp folder
TEMP_NAMES: tuple[str, ...] = ("TMPDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA")

# ---- Windows itself -----------------------------------------------------------------


def only_windows(name: str) -> bool:
    """False, with a printed line, on another system: the test is left out there."""
    if not stand.WINDOWS:
        print(f"SKIP {name}: it asks Windows itself")
    return bool(stand.WINDOWS)


@contextlib.contextmanager
def child(*args: str, code: int = 0) -> Iterator[subprocess.Popen[bytes]]:
    """A process that runs, with `args` in its command line; it ends with exit code
    `code` when its input is closed. Its pid is given to no other process while the
    Popen lives: that holds a handle on it."""
    text: str = f"import sys; print(1, flush=True); sys.stdin.read(); sys.exit({code})"
    p: subprocess.Popen[bytes] = subprocess.Popen(
        [sys.executable, "-I", "-c", text, *args],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    assert p.stdin is not None and p.stdout is not None
    try:
        assert p.stdout.readline().strip() == b"1", "the child did not start"
        yield p
    finally:
        p.stdin.close()
        p.wait()
        p.stdout.close()


def told(pid: int) -> str:
    """What Windows says about `pid`, call by call, for the text of a failure."""
    api: Any = windows._api()
    out: list[str] = [f"pid {pid}"]
    for right in (windows.PROCESS_QUERY_LIMITED_INFORMATION, windows.SYNCHRONIZE):
        handle: int | None = api.OpenProcess(right, False, pid)
        error: int = getattr(ctypes, "get_last_error")()
        out.append(f"OpenProcess({right:#x}): {handle}, error {error}")
        if handle is not None:
            room: Any = ctypes.create_string_buffer(1 << 17)
            status: int = api.NtQueryInformationProcess(
                handle, windows.COMMAND_LINE_INFORMATION, room, len(room), None)
            out.append(f"command line: status {status & 0xFFFFFFFF:#x}")
            out.append(f"wait: {api.WaitForSingleObject(handle, 0):#x}")
            api.CloseHandle(handle)
    above: dict[int, int] = windows._snapshot()
    out.append(f"{len(above)} processes, its parent {above.get(pid)}")
    out.append(f"started {windows._started(pid)}, this one {os.getpid()} "
               f"started {windows._started(os.getpid())}")
    return "; ".join(out)


def test_windows_tells_the_parent() -> None:
    if not only_windows("test_windows_tells_the_parent"):
        return
    with child() as p:
        got: dict[int, int] = windows.parents()
        assert got.get(p.pid) == os.getpid(), (got.get(p.pid), told(p.pid))
        assert NEVER not in got


def test_windows_tells_who_runs() -> None:
    """One that ended does not run, with 259 too, the code that means "still active";
    a process of the system does, whether or not Windows lets us open it."""
    if not only_windows("test_windows_tells_who_runs"):
        return
    assert windows.running(os.getpid()), told(os.getpid())
    assert windows.running(4), f"the process System: {told(4)}"
    for code in (0, 259):
        with child(code=code) as p:
            assert windows.running(p.pid), told(p.pid)
        assert p.returncode == code, p.returncode
        assert not windows.running(p.pid), f"ended with {code}: {told(p.pid)}"
    assert not windows.running(NEVER), told(NEVER)


def test_windows_tells_the_hook_of_a_teammate() -> None:
    """The way of a hook, with nothing replaced: CLAUDE_PID is a real process."""
    if not only_windows("test_windows_tells_the_hook_of_a_teammate"):
        return
    for args, want in ((FLAGS, True), (FLAGS[:2], False), ((), False)):
        with child(*args, "end") as p:
            assert teammate(str(p.pid)) is want, (args, told(p.pid))


def test_windows_tells_the_temp_folder() -> None:
    """It is there, the programs' own is among those named, and no variable of this
    process changes it, nor one its usual setting is made of (%USERPROFILE%)."""
    profile: Any = lambda _, text, size: setattr(text, "value", "/u/me") or 1
    with answers(_api=lambda: mock.Mock(
            OpenProcessToken=lambda *_: 1, GetUserProfileDirectoryW=profile,
            ExpandEnvironmentStringsForUserW=lambda *a: setattr(
                a[2], "value", os.path.abspath("/d/t")) or 1)):
        both: list[str] = windows.temp_folders()
    assert len(both) == 3 and both[-1].startswith("/u/me"), both
    if not only_windows("test_windows_tells_the_temp_folder"):
        return
    before: list[str] = windows.temp_folders()
    error: int = getattr(ctypes, "get_last_error")()
    assert before and os.path.isdir(before[0]), (before, f"error {error}")
    named: list[Path] = [Path(os.path.realpath(t)) for t in before]
    used: Path = Path(os.path.realpath(tempfile.gettempdir()))
    assert any(t in (used, *used.parents) for t in named), (before, str(used))
    with tempfile.TemporaryDirectory() as d, \
            mock.patch.dict(os.environ, dict.fromkeys(TEMP_NAMES, d)):
        assert windows.temp_folders() == before, (windows.temp_folders(), before)


# ---- the four places, on every system -----------------------------------------------


def answers(**given: object) -> Any:
    """windows.py with stand-ins for the functions named. `create`: on a windows.py
    without them the caller's own answer is what fails."""
    return mock.patch.multiple(windows, create=True, **given)


@contextlib.contextmanager
def on_windows(cache: str = "") -> Iterator[None]:
    """The switches of the hooks and of the ledger say Windows; rk's cache is below
    `cache`."""
    with mock.patch.object(hook_const, "WINDOWS", True), \
            mock.patch.object(rk_const, "WINDOWS", True), \
            mock.patch.dict(os.environ, {"XDG_CACHE_HOME": cache}):
        yield


def teammate(pid: str) -> bool:
    """What a hook takes a call for whose Claude Code process is `pid`."""
    ids: dict[str, str] = {"CLAUDE_PID": pid, "CLAUDE_CODE_SESSION_ID": "s-pane"}
    with mock.patch.dict(os.environ, ids):
        return bool(hook_base.Call().teammate({"session_id": "s-pane"}))


def test_a_vibe_session_is_found() -> None:
    """Up from this process's parent to the nearest record, 20 steps at most."""
    chain: list[int] = [os.getppid(), *range(900001, 900040)]
    above: dict[int, int] = dict(zip(chain, chain[1:]))
    with tempfile.TemporaryDirectory() as d:
        folder: Path = Path(d) / "research-kit" / "vibe"
        folder.mkdir(parents=True)
        for step, want in ((20, ""), (19, "step-19"), (3, "step-3")):
            (folder / f"{chain[step]}.json").write_text(
                json.dumps({"session": f"step-{step}"}), encoding="utf-8")
            with on_windows(d), answers(parents=lambda: above):
                got: str = session_mod.vibe_session()
                assert got == want, (step, got)
        born: dict[int, int] = {chain[0]: 5, chain[1]: 9}  # younger: no parent
        with on_windows(d), answers(
            _snapshot=lambda: {chain[0]: chain[1], chain[1]: 1}, _started=born.get
        ):
            (folder / f"{chain[1]}.json").write_text('{"session": "s"}', "utf-8")
            assert session_mod.vibe_session() == ""
        with on_windows(d), answers(parents=dict):  # Windows does not say
            assert session_mod.vibe_session() == ""


def test_no_signal_is_sent_on_windows() -> None:
    """os.kill would end the process that is asked about."""
    with mock.patch.object(sys, "platform", "win32"), \
            mock.patch.object(os, "kill", side_effect=AssertionError("a signal")), \
            answers(_not_ended=lambda pid: pid == 11):
        assert windows.running(11)
        assert not windows.running(12)


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as e:
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=-4, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
