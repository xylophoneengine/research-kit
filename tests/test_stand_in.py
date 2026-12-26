#!/usr/bin/env python3
"""What the test suites need to run on Windows too, in one place (T-574), and its own
check. Run: python3 -I test_stand_in.py (PASS/FAIL per test).

The one place that knows the way from the tests to the code (T-678): REPO, PKG,
SCRIPTS and PLUGIN are this tree's, never those of an installed rk.

The Python suites import this file and use, besides those,
  stand_in(path, text)  a program made of a sh script (a fake rk, git or ps)
  console_script(path, code)  one made of Python code, as pip installs it
  bare_env(HOME=...)    a child's environment with nothing of this one
  bare_path(folder...)  its PATH: the folders, git and the system's tools, no rk
  BASH                  the bash that runs the hook launcher
  forget(name)          rk's module `name` ("harness", "ledger.core.entry") is loaded
                        anew by its next import
  put(name, module)     ... or is `module`, a stand-in, from then on
  swapped(name=module)  ... or only inside a `with`
The .sh suites run the shell lines of `test_stand_in.py sh` (SHELL).

On macOS and Linux these are the plain things the suites did before. On Windows
- a sh script is no program: stand_in puts <path>.exe beside it, the launcher pip gives
  a console script, which hands the script to Git's bash;
- a child needs SYSTEMROOT, and its home folder is USERPROFILE, not HOME;
- `bash` from Python may be WSL's, so it is named by its path;
- Path.write_text would write \\r\\n: loading this file makes it write \\n.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from collections.abc import Callable, Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType

WINDOWS: bool = os.name == "nt"
PACKAGE: str = "research_kit.scripts"
TESTS: Path = Path(__file__).resolve().parent
REPO: Path = TESTS.parent
PKG: Path = REPO / "src" / "research_kit"
SCRIPTS: Path = PKG / "scripts"
PLUGIN: Path = REPO / "adapters" / "plugin"


def _git_root() -> Path:
    """The folder Git for Windows is installed in; elsewhere unused."""
    git: str | None = shutil.which("git") if WINDOWS else None
    for d in Path(git).parents if git else ():
        if (d / "usr" / "bin" / "bash.exe").is_file():
            return d
    assert not WINDOWS, f"no Git for Windows with its bash on PATH (git: {git})"
    return Path("/")


GIT_ROOT: Path = _git_root()
# usr/bin, not bin: bin/bash.exe puts Git's own folders before the caller's PATH
BASH: str = str(GIT_ROOT / "usr" / "bin" / "bash.exe") if WINDOWS else "bash"


def bare_path(*first: Path | str) -> str:
    """A PATH of the folders `first`, then git and the system's tools; no rk."""
    rest: list[str] = ["/usr/bin", "/bin"]
    if WINDOWS:
        system: Path = Path(os.environ["SYSTEMROOT"])
        rest = [str(GIT_ROOT / "cmd"), str(GIT_ROOT / "usr" / "bin"),
                str(system / "System32"), str(system)]
    return os.pathsep.join([*map(str, first), *rest])


def bare_env(**given: str) -> dict[str, str]:
    """An environment of PATH (bare_path, unless given) and `given`, nothing else; on
    Windows also the variables a program needs to start, and HOME as USERPROFILE."""
    env: dict[str, str] = {"PATH": bare_path(), **given}
    if WINDOWS:
        for k in ("SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP"):
            if k in os.environ:
                env.setdefault(k, os.environ[k])
        if "HOME" in env:
            env.setdefault("USERPROFILE", env["HOME"])
    return env


# ---- stand-ins --------------------------------------------------------------------

# the first line of a script on Windows: its arguments come in a variable, since bash
# would read quotes and * in arguments a Windows program gives it
ARGS: str = (
    '[ -z "${STAND_IN_ARGS+x}" ] || '
    '{ eval "set -- $STAND_IN_ARGS"; unset STAND_IN_ARGS; }\n'
)
# <path>.exe: bash runs <path>. The job ends bash and what it started with this process
# (a caller that kills a slow rk waits until nobody holds its output)
RUN_SCRIPT: str = """\
import ctypes, os, shlex, struct, subprocess, sys
k = ctypes.WinDLL("kernel32")
k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = ctypes.c_void_p
job = ctypes.c_void_p(k.CreateJobObjectW(None, None))
limits = struct.pack("<16xI124x", 0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
k.SetInformationJobObject(job, 9, limits, len(limits))
k.AssignProcessToJobObject(job, ctypes.c_void_p(k.GetCurrentProcess()))
bash = %r
env = {**os.environ, "STAND_IN_ARGS": shlex.join(sys.argv[1:]),
       "PATH": os.environ.get("PATH", "") + ";" + os.path.dirname(bash),
       "MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}
sys.exit(subprocess.call([bash, sys.argv[0][:-4]], env=env))
"""
# a script that only runs a Python file: that file, in this process, as an installed
# rk.exe does
RUN_PYTHON: str = """\
import runpy, sys
sys.argv[:1] = %r
runpy.run_path(sys.argv[0], run_name="__main__")
"""
ONLY_PYTHON: re.Pattern[str] = re.compile(
    r'#!/bin/sh\nexec "[^"]+" -I "([^"]+)"(?: "([^"$]+)")? "\$@"\n'
)
# runs a Python file, rk.py say, whose time limits last much longer (see there)
PATIENT: Path = TESTS / "hooks" / "test-patient.py"


def _launcher() -> bytes:
    """The start of a console script's .exe, from the pip of this Python."""
    pip: ModuleSpec | None = importlib.util.find_spec("pip")
    assert pip is not None and pip.origin, "the stand-ins need pip in this Python"
    name: str = "t64-arm.exe" if platform.machine() == "ARM64" else "t64.exe"
    return (Path(pip.origin).parent / "_vendor" / "distlib" / name).read_bytes()


def console_script(path: Path, main: str) -> Path:
    """The Python code `main` as the program `path`, as pip and uv install one;
    returns the file to start, on Windows <path>.exe."""
    if not WINDOWS:
        path.write_text(f"#!{sys.executable}\n{main}", encoding="utf-8")
        path.chmod(0o755)
        return path
    packed: io.BytesIO = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as z:
        z.writestr("__main__.py", main)
    exe: Path = path.with_name(path.name + ".exe")
    exe.write_bytes(
        _launcher() + f'#!"{sys.executable}" -I\n'.encode() + packed.getvalue()
    )
    return exe


def stand_in(path: Path, text: str) -> Path:
    """The sh script `text` as the program `path`; returns the file to start, on
    Windows <path>.exe. Writing it again replaces the script."""
    if not WINDOWS:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
        return path
    first, _, rest = text.partition("\n")
    path.write_bytes(f"{first}\n{ARGS}{rest}".encode())
    python: re.Match[str] | None = ONLY_PYTHON.fullmatch(text)
    return console_script(
        path,
        RUN_PYTHON % ([f for f in python.groups() if f],) if python
        else RUN_SCRIPT % BASH,
    )


def _lf_write_text(
    self: Path, data: str, encoding: str | None = None, errors: str | None = None,
    newline: str | None = None,
) -> int:
    """Path.write_text as on macOS and Linux: UTF-8 and \\n unless told otherwise."""
    with self.open("w", encoding=encoding or "utf-8", errors=errors,
                   newline="\n" if newline is None else newline) as f:
        return f.write(data)


if WINDOWS:
    setattr(Path, "write_text", _lf_write_text)


def unaged(text: str) -> str:
    """What rk shows, without the ages of its entries: the minute may turn between two
    calls. Tests that compare such texts use it; `unaged` is the same for .sh suites."""
    return re.sub(r" +\d+[mhd]\b", " <age>", text)


# ---- rk's modules -----------------------------------------------------------------

# Python keeps a loaded module in two places, sys.modules and a name in its package, and
# `from <package> import x` asks the package first: both change here. A module
# that took x at its top keeps the x it has.


def forget(name: str) -> ModuleType | None:
    """The next import of rk's module `name` reads its file anew; returns the module
    there was."""
    folder, _, last = f"{PACKAGE}.{name}".rpartition(".")
    package: ModuleType | None = sys.modules.get(folder)
    if package is not None:
        vars(package).pop(last, None)
    return sys.modules.pop(f"{folder}.{last}", None)


def put(name: str, module: ModuleType | None) -> ModuleType | None:
    """The next import of rk's module `name` gives `module` (None: it fails, as for a
    missing file); returns the module there was. rk.py is loaded before."""
    old: ModuleType | None = forget(name)
    if module is not None:
        folder, _, last = f"{PACKAGE}.{name}".rpartition(".")
        setattr(importlib.import_module(folder), last, module)
    sys.modules[f"{PACKAGE}.{name}"] = module  # type: ignore[assignment]  # Python's own
    return old


@contextlib.contextmanager
def swapped(**modules: ModuleType | None) -> Iterator[None]:
    """`put` for each of rk's modules named; afterwards they are as before."""
    old: dict[str, ModuleType | None] = {n: put(n, m) for n, m in modules.items()}
    try:
        yield
    finally:
        for name, module in old.items():
            forget(name)
            if module is not None:
                put(name, module)


# ---- the .sh suites ---------------------------------------------------------------

# eval "$(python3 -I test_stand_in.py sh)" defines
#   X               the ending of a program's file name: rk$X
#   runnable FILE   chmod +x; the script FILE, named with $X, becomes a program
#   native PATH     the path (it exists) as Python and git name it: C:/..., long names
#   unixy PATH      the path as an entry of PATH (no colon in it)
#   new_ledger DIR LINE...  a ledger in weekly files with these lines (ledger_lines.py)
#   TESTS, PKG, SCRIPTS, PLUGIN, HOOKS  the folders above, and the plugin's hooks
#   unaged          a filter that takes the ages of the entries out of rk's text
#   PATIENT         python3 -I "$PATIENT" rk.py ...: rk with longer time limits
#   fake ARGS...    starts a process with ARGS in its command line and prints its pid,
#                   the system's: $! in Git's bash is a number of its own, which rk
#                   and Windows do not know
#   unfake PID...   ends them: kill in Git's bash takes its own numbers only
# and, on Windows, a jq that writes \n and gets its arguments as they are (Git's bash
# would make C:/Program Files/Git/x of an argument /x; so name it files with native), an
# ln -s that makes links, not copies (to what is there, not to a missing file), and a git
# without the installer's core.autocrlf
SHELL_ALL: str = """\
new_ledger() { python3 -I "$TESTS/ledger_lines.py" "$@"; }
unaged() { sed -E 's/ +[0-9]+[mhd]([^[:alnum:]]|$)/ <age>\\1/g'; }
fake() {
  local f i=0
  f="$(mktemp)"  # it sleeps longer than a suite may take (ci_suites.py)
  python3 -c 'import os, time; os.write(1, str(os.getpid()).encode()); time.sleep(3600)' \\
    fake-claude "$@" </dev/null >"$f" 2>&1 &
  while [ $i -lt 600 ] && [ ! -s "$f" ]; do sleep 0.1; i=$((i + 1)); done
  case "$(cat "$f")" in
    ""|*[!0-9]*) echo "FAIL fake $*: no pid, but: $(cat "$f")" >&2;;
    *) cat "$f";;
  esac
}
unfake() {
  python3 -c 'import os, sys; [os.kill(int(p), 15) for p in sys.argv[1:]]' "$@"
}
"""
SHELL: str = """\
X=""
runnable() { chmod +x "$@"; }
native() { printf '%s\\n' "$1"; }
unixy() { printf '%s\\n' "$1"; }
"""
SHELL_WINDOWS: str = """\
X=.exe
runnable() { "$STAND_IN_PY" -I "$STAND_IN" exe "$@"; }
native() { cygpath -m -l "$1"; }
unixy() { cygpath -u "$1"; }
jq() { MSYS2_ARG_CONV_EXCL='*' command jq -b "$@"; }
export MSYS=winsymlinks:nativestrict GIT_CONFIG_NOSYSTEM=1
"""


def shell_lines() -> str:
    places: dict[str, Path] = {
        "TESTS": TESTS, "PKG": PKG, "SCRIPTS": SCRIPTS, "PLUGIN": PLUGIN,
        "HOOKS": PLUGIN / "hooks", "PATIENT": PATIENT,
    }
    head: str = "".join(
        f"{name}={shlex.quote(p.as_posix())}\n" for name, p in places.items()
    ) + SHELL_ALL
    if not WINDOWS:
        return head + SHELL
    py, me = (Path(p).as_posix() for p in (sys.executable, __file__))
    return f"{head}STAND_IN_PY='{py}'\nSTAND_IN='{me}'\n{SHELL_WINDOWS}"


def make_exe(file: str) -> None:
    """The sh script <name>.exe becomes the script <name> and the program beside it."""
    exe: Path = Path(file)
    assert exe.suffix == ".exe", f"{file}: name it with $X"
    stand_in(exe.with_suffix(""), exe.read_text(encoding="utf-8"))


# ---- tests ------------------------------------------------------------------------


def _run(
    cmd: list[str], env: dict[str, str], stdin: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=env, input=stdin, capture_output=True, text=True,
                          timeout=60, check=False)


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
                traceback.print_exc(limit=3, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["sh"]:
        sys.stdout.buffer.write(shell_lines().encode())
    elif sys.argv[1:2] == ["exe"]:
        for name in sys.argv[2:]:
            make_exe(name)
    else:
        sys.exit(main())
