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
hook_vibe: ModuleType = importlib.import_module("research_kit.scripts.hook.vibe")
rk_const: ModuleType = importlib.import_module("research_kit.scripts.ledger.constants")
model: ModuleType = importlib.import_module("research_kit.scripts.ledger.core.model")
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


def test_windows_tells_a_command_line() -> None:
    """The whole line as it was given: blanks, quotes, an umlaut, nearly the longest."""
    if not only_windows("test_windows_tells_a_command_line"):
        return
    for args in (FLAGS, ("a b", 'say "hi"', "gr\u00fcn", "", "C:\\x y\\"), ("z" * 32000,)):
        with child(*args) as p:
            want: str = subprocess.list2cmdline(p.args)
            got: str = windows.command_line(p.pid)
            assert got == want, (
                f"got {len(got)} characters {got[-200:]!r}, "
                f"want {len(want)} {want[-200:]!r}; {told(p.pid)}")
    assert windows.command_line(NEVER) == "", told(NEVER)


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


def test_another_system_gives_no_answer() -> None:
    """No exception, and what each caller did before it could ask."""
    if stand.WINDOWS:
        print("SKIP test_another_system_gives_no_answer: this is Windows")
        return
    me: int = os.getpid()
    assert windows.parents() == {}
    assert windows.command_line(me) == ""
    assert windows.temp_folders() == []
    assert windows.running(me) is True
    assert windows._not_ended(me) is True


def test_the_layouts_are_those_of_the_headers() -> None:
    """tlhelp32.h and winternl.h, 64 bits: Windows refuses a snapshot whose row has
    another size, and rk would find no parent."""
    if sys.maxsize < 1 << 32:
        print("SKIP test_the_layouts_are_those_of_the_headers: a 32-bit Python")
        return
    assert struct.calcsize(windows.PROCESSENTRY32W) == 568
    assert struct.calcsize(windows.UNICODE_STRING) == 16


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


def test_a_parent_is_older_than_its_child() -> None:
    """A pid given again: 30 was started from a 20 that ended, and today's 20 started
    later. 40's parent has ended and nobody has its pid; 1 is a process whose start
    Windows does not tell."""
    above: dict[int, int] = {1: 1, 10: 1, 20: 10, 30: 20, 40: 99, 50: 10}
    born: dict[int, int] = {1: 0, 10: 5, 20: 9, 30: 7, 40: 8, 50: 5}
    with answers(_snapshot=lambda: above, _started=born.__getitem__):
        assert windows.parents() == {1: 1, 10: 1, 20: 10, 50: 10}


def test_a_pane_teammate_is_known() -> None:
    lines: dict[int, str] = {
        11: "claude.exe --agent-id m@t --team-name t --agent-type x",
        12: "claude.exe --team-name t", 13: "claude.exe --agent x", 14: "",
        15: "claude.exe why do --team-name and --agent-id go together, a@b?",
    }
    with on_windows(), answers(command_line=lines.__getitem__):
        got: dict[int, bool] = {pid: teammate(str(pid)) for pid in lines}
        assert got == {11: True, 12: False, 13: False, 14: False, 15: False}, got
        assert teammate("\u00b2") is False  # a digit that int() does not read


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
                got: str = model.vibe_session()
                assert got == want, (step, got)
        with on_windows(d), answers(parents=dict):  # Windows does not say
            assert model.vibe_session() == ""


def test_records_of_dead_processes_go() -> None:
    with tempfile.TemporaryDirectory() as d:
        folder: Path = Path(d) / "research-kit" / "vibe"
        folder.mkdir(parents=True)
        for name in ("11", "12", "count-13"):
            (folder / f"{name}.json").write_text("{}", encoding="utf-8")
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": d}), \
                answers(running=lambda pid: pid == 11):
            hook_vibe.prune()
        left: list[str] = sorted(p.stem for p in folder.iterdir())
        assert left == ["11", "count-13"], left


def test_a_dead_viewer_is_known() -> None:
    """`running` says of this process that it ended: its answer counts, no signal."""
    me: int = os.getpid()
    with answers(running=lambda pid: pid != me):
        assert not viewer._pid_alive(me)
        assert viewer._pid_alive(NEVER)
        assert not viewer._pid_alive(0)


def test_hooks_and_viewer_ask_the_same_function() -> None:
    """On every system, with no switch set: neither has an answer of its own."""
    me: int = os.getpid()
    with tempfile.TemporaryDirectory() as d:
        folder: Path = Path(d) / "research-kit" / "vibe"
        folder.mkdir(parents=True)
        for pid in (me, NEVER):
            (folder / f"{pid}.json").write_text("{}", encoding="utf-8")
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": d}), \
                answers(running=lambda pid: pid != me):
            hook_vibe.prune()
            left: list[str] = [p.stem for p in folder.iterdir()]
            assert left == [str(NEVER)], left
            assert not viewer._pid_alive(me)
            assert viewer._pid_alive(NEVER)


def test_who_runs_on_macos_and_linux() -> None:
    if stand.WINDOWS:
        print("SKIP test_who_runs_on_macos_and_linux: this is Windows")
        return
    with child() as p:
        assert windows.running(p.pid)
    assert not windows.running(p.pid)
    assert windows.running(1)  # another user's
    assert not windows.running(10**30)  # no pid is that large
    # 0 is the caller's own process group: only the viewer refuses it
    assert windows.running(0) and not viewer._pid_alive(0)


def test_no_signal_is_sent_on_windows() -> None:
    """os.kill would end the process that is asked about."""
    with mock.patch.object(sys, "platform", "win32"), \
            mock.patch.object(os, "kill", side_effect=AssertionError("a signal")), \
            answers(_not_ended=lambda pid: pid == 11):
        assert windows.running(11)
        assert not windows.running(12)


def test_a_row_of_the_process_list_is_read_by_name() -> None:
    """Every number of a row differs, so a field taken for another one shows."""
    rows: Iterator[tuple[int, int]] = iter([(11, 10), (12, 11)])

    def fill(_: int, entry: Any) -> int:
        """The next row, laid out as Windows does; 0 after the last."""
        pid, parent = next(rows, (0, 0))
        struct.pack_into(windows.PROCESSENTRY32W, entry, 0, len(entry), 901, pid, 902,
                         903, 904, parent, 905, 906, b"x.exe")
        return pid

    api: Any = mock.Mock(Process32FirstW=fill, Process32NextW=fill)
    with answers(_api=lambda: api):
        assert windows._snapshot() == {11: 10, 12: 11}


def test_the_temp_folder_is_the_one_of_the_settings() -> None:
    """TEMP and TMP as Windows expands them for the user, then the one in the user's
    profile; a name it does not know stays as it is and counts as nothing. The token is
    closed each time."""
    ended: list[object] = []

    def told_by(
        settings: dict[str, str], token: int = 1, done: int = 1, profile: str = ""
    ) -> list[str]:
        """`temp_folders` on a Windows with these settings and this profile folder;
        `token`, `done`: what the two calls return, 0 for a failure."""
        def expand(_: object, text: str, buffer: Any, size: int) -> int:
            """As ExpandEnvironmentStringsForUserW."""
            assert size == len(buffer) and 2 * size < 1 << 16  # bytes, in 16 bits
            buffer.value = settings.get(text.strip("%"), text)
            return done

        def home(_: object, buffer: Any, size: Any) -> int:
            """As GetUserProfileDirectoryW, whose size is a pointer to a number."""
            assert size._obj.value == len(buffer)
            buffer.value = profile
            return int(profile != "")

        api: Any = mock.Mock(
            OpenProcessToken=lambda *_: token, CloseHandle=ended.append,
            ExpandEnvironmentStringsForUserW=expand, GetUserProfileDirectoryW=home,
        )
        with answers(_api=lambda: api), \
                mock.patch.dict(os.environ, dict.fromkeys(TEMP_NAMES, usr)):
            return windows.temp_folders()

    # abspath adds the drive on Windows: from Python 3.13 on, isabs refuses /d/t there
    t, u, me, usr = (os.path.abspath(p) for p in ("/d/t", "/d/u", "/u/me", "/usr"))
    assert told_by({"TEMP": t, "TMP": u}) == [t, u]
    assert told_by({"TMP": u}) == [u]
    assert told_by({}) == [] == told_by({"TEMP": t}, done=0)
    assert len(ended) == 4
    assert told_by({"TEMP": t}, token=0) == [] and len(ended) == 4
    # as on GitHub's machine: the settings name another folder than the programs use
    own: str = os.path.join(me, "AppData", "Local", "Temp")
    assert told_by({"TEMP": t}, profile=me) == [t, own]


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
