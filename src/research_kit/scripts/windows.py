"""How rk finds a program that it starts on Windows, and what it asks Windows: about a
process, and where the user's temp folder is.

A file of its own below the hooks and the ledger, which both need it. It imports the
standard library only. `running` answers on every system; a hook loads this file on
Windows, elsewhere only at the start of a Vibe session.
"""

from __future__ import annotations

import contextlib
import functools
import os
import struct
import sys
from collections.abc import Iterator
from pathlib import PureWindowsPath
from types import SimpleNamespace
from typing import NamedTuple


def exe(name: str) -> str:
    """The program `name` on Windows, '' without one: only <name>.exe in a full folder
    of PATH, or at the full path `name`. shutil.which looks in the current folder first,
    where a program came with the project, and takes a .bat or .cmd, whose arguments
    cmd.exe would read. The one search for all of rk that starts a program there."""
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        path: str = os.path.join(folder, f"{name}.exe")  # a full path drops `folder`
        # .root, not isabs: from Python 3.13 on isabs refuses Git Bash's /usr/bin
        if PureWindowsPath(folder).root and os.path.isfile(path):
            return path
    return ""


# ---- the temp folder ----------------------------------------------------------------

# winnt.h: TOKEN_DUPLICATE | TOKEN_IMPERSONATE | TOKEN_QUERY
TOKEN_RIGHTS: int = 0x2 | 0x4 | 0x8


def temp_folders() -> list[str]:
    """The user's temp folders: TEMP and TMP of Windows' own settings, then the one in
    the user's profile; [] when Windows does not say. Windows builds the user's
    variables anew for this: those of this process, which its caller can set, count for
    nothing (DB-363). The profile's is asked for too, since the settings can name
    another folder than the programs of the session use: a subfolder for each session,
    or the system's own while the profile is not loaded (DB-368)."""
    import ctypes

    out: list[str] = []
    token: ctypes.c_void_p = ctypes.c_void_p()
    # one below 1 << 15: Windows counts a text's room in bytes, in a 16-bit number
    text: ctypes.Array[ctypes.c_wchar] = ctypes.create_unicode_buffer((1 << 15) - 1)
    try:
        api: SimpleNamespace = _api()
    except OSError:
        return []
    if not api.OpenProcessToken(
        api.GetCurrentProcess(), TOKEN_RIGHTS, ctypes.byref(token)
    ):
        return []
    try:
        for name in ("%TEMP%", "%TMP%"):
            done: int = api.ExpandEnvironmentStringsForUserW(
                token, name, text, len(text)
            )
            if done and os.path.isabs(text.value):  # an unknown name stays as it is
                out.append(text.value)
        size: ctypes.c_uint32 = ctypes.c_uint32(len(text))
        if api.GetUserProfileDirectoryW(token, text, ctypes.byref(size)):
            out.append(os.path.join(text.value, "AppData", "Local", "Temp"))
    finally:
        api.CloseHandle(token)
    return out


# ---- processes ----------------------------------------------------------------------

# Windows has no `ps`, and os.kill ends the process it asks about. A pid there is the
# system's, as os.getpid() gives it; the shell of Git Bash counts its own ($$, $PPID).

# names and values of Microsoft's headers winnt.h, winbase.h, winerror.h, tlhelp32.h
PROCESS_QUERY_LIMITED_INFORMATION: int = 0x1000
SYNCHRONIZE: int = 0x100000
WAIT_OBJECT_0: int = 0
ERROR_INVALID_PARAMETER: int = 87
TH32CS_SNAPPROCESS: int = 2
PROCESSENTRY32W: str = "@IIIPIIIiI520s0P"  # its fields: ProcessEntry
UNICODE_STRING: str = "@HHP"  # the bytes of the text, the bytes of its room, the text
# for NtQueryInformationProcess, from Windows 8.1 on. Microsoft's page does not list it:
# it is the only quick way, and any status but success counts as "not known"
COMMAND_LINE_INFORMATION: int = 60


class ProcessEntry(NamedTuple):
    """The fields of PROCESSENTRY32W in their order."""

    size: int
    usage: int
    pid: int
    heap: int
    module: int
    threads: int
    parent: int
    priority: int
    flags: int
    file: bytes


def parents() -> dict[int, int]:
    """The parent of every process whose parent runs; {} when Windows does not say.
    Windows keeps the pid of a parent that has ended and soon gives it to another
    process: one that started after its child is not its parent. Without that a walk
    upward could get into another session."""
    try:
        above: dict[int, int] = _snapshot()
    except OSError:
        return {}
    born: dict[int, int] = {pid: _started(pid) for pid in above}
    return {
        pid: up for pid, up in above.items() if up in born and born[up] <= born[pid]
    }


def command_line(pid: int) -> str:
    """The command line process `pid` was started with, '' when Windows does not say."""
    import ctypes

    # room for the longest there is: its length in bytes is a 16-bit number
    buffer: ctypes.Array[ctypes.c_char] = ctypes.create_string_buffer(1 << 17)
    try:
        with _process(pid, PROCESS_QUERY_LIMITED_INFORMATION) as handle:
            failed: int = _api().NtQueryInformationProcess(
                handle, COMMAND_LINE_INFORMATION, buffer, len(buffer), None
            )
    except OSError:
        return ""
    size, _, text = struct.unpack_from(UNICODE_STRING, buffer)
    return ctypes.wstring_at(text, size // 2) if text and not failed else ""


def running(pid: int) -> bool:
    """Whether process `pid` runs, whoever owns it, on every system; False for a number
    too large for a pid. On macOS and Linux 0 or less names a group of processes: a
    caller that may hold such a number refuses it first."""
    if sys.platform == "win32":  # os.kill would end the process there
        return _not_ended(pid)
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False
    except OSError:  # it runs, under another user
        return True
    return True


def _not_ended(pid: int) -> bool:
    """`running` on Windows; True also when Windows does not say. By a wait of no
    length, which ends at once for a process that has ended: its exit code says "still
    active" (259) for one that ended with 259 too."""
    try:
        with _process(pid, SYNCHRONIZE) as handle:
            return _api().WaitForSingleObject(handle, 0) != WAIT_OBJECT_0
    except ProcessLookupError:
        return False
    except OSError:  # it is there, and not ours to open
        return True


@functools.cache
def _api() -> SimpleNamespace:
    """The functions of Windows used here, by their names; OSError on another system.
    Each with the types of its result and arguments: without them ctypes cuts a handle
    to 32 bits."""
    import ctypes  # in each function: rk loads this file on every system, for `exe`

    if sys.platform == "win32":
        kernel32: ctypes.CDLL = ctypes.WinDLL("kernel32", use_last_error=True)
        ntdll: ctypes.CDLL = ctypes.WinDLL("ntdll")
        advapi32: ctypes.CDLL = ctypes.WinDLL("advapi32", use_last_error=True)
        userenv: ctypes.CDLL = ctypes.WinDLL("userenv", use_last_error=True)
    else:
        raise OSError("these functions are in Windows only")
    handle, pointer = ctypes.c_void_p, ctypes.c_void_p
    number, whole = ctypes.c_uint32, ctypes.c_int32  # DWORD; BOOL, NTSTATUS, an enum
    api: SimpleNamespace = SimpleNamespace()
    for dll, name, result, *arguments in (
        (kernel32, "OpenProcess", handle, number, whole, number),
        (kernel32, "CloseHandle", whole, handle),
        (kernel32, "WaitForSingleObject", number, handle, number),
        (kernel32, "GetProcessTimes", whole, handle, *[pointer] * 4),
        (kernel32, "CreateToolhelp32Snapshot", handle, number, number),
        (kernel32, "Process32FirstW", whole, handle, pointer),
        (kernel32, "Process32NextW", whole, handle, pointer),
        (ntdll, "NtQueryInformationProcess", whole, handle, whole, pointer, number,
         pointer),
        (kernel32, "GetCurrentProcess", handle),
        (advapi32, "OpenProcessToken", whole, handle, number, pointer),
        (userenv, "ExpandEnvironmentStringsForUserW", whole, handle, ctypes.c_wchar_p,
         pointer, number),
        (userenv, "GetUserProfileDirectoryW", whole, handle, pointer, pointer),
    ):
        if not hasattr(dll, name):  # Microsoft may take the one of ntdll away
            raise OSError(f"this Windows has no {name}")
        function = getattr(dll, name)
        function.restype, function.argtypes = result, arguments
        setattr(api, name, function)
    return api


@contextlib.contextmanager
def _process(pid: int, right: int) -> Iterator[int]:
    """A handle on process `pid` with the access `right`, closed afterwards.
    ProcessLookupError when there is no such process, another OSError when Windows
    refuses it."""
    import ctypes

    api: SimpleNamespace = _api()
    if not 0 <= pid < 1 << 32:  # ctypes would cut it to the pid of another process
        raise ProcessLookupError(f"{pid} is no pid")
    handle: int | None = api.OpenProcess(right, False, pid)
    if handle is None:
        error: int = ctypes.get_last_error() if sys.platform == "win32" else 0
        kind: type[OSError] = (
            ProcessLookupError if error == ERROR_INVALID_PARAMETER else OSError
        )
        raise kind(f"OpenProcess of {pid}: error {error}")
    try:
        yield handle
    finally:
        api.CloseHandle(handle)


def _snapshot() -> dict[int, int]:
    """The pid of every process with the pid it was started from, which may have ended
    since; OSError when Windows gives no list."""
    import ctypes

    api: SimpleNamespace = _api()
    handle: int | None = api.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if handle == ctypes.c_void_p(-1).value:  # INVALID_HANDLE_VALUE
        raise OSError("CreateToolhelp32Snapshot gives no list")
    entry: ctypes.Array[ctypes.c_char] = ctypes.create_string_buffer(
        struct.calcsize(PROCESSENTRY32W)
    )
    struct.pack_into("@I", entry, 0, len(entry))
    above: dict[int, int] = {}
    try:
        more: int = api.Process32FirstW(handle, entry)
        while more:
            row = ProcessEntry(*struct.unpack_from(PROCESSENTRY32W, entry))
            above[row.pid] = row.parent
            more = api.Process32NextW(handle, entry)
    finally:
        api.CloseHandle(handle)
    return above


def _started(pid: int) -> int:
    """When process `pid` started, in Windows' own count; 0 when Windows does not say
    (a process of the system), as if it had always been there."""
    import ctypes

    # started, ended, time in the kernel, time in the program
    times: ctypes.Array[ctypes.c_uint64] = (ctypes.c_uint64 * 4)()
    try:
        with _process(pid, PROCESS_QUERY_LIMITED_INFORMATION) as handle:
            _api().GetProcessTimes(
                handle, *(ctypes.byref(times, 8 * n) for n in range(4))
            )
    except OSError:
        return 0
    return times[0]
