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
  forget(name)          rk's module `name` ("harness", "ledger.core.model") is loaded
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
#   TESTS, PKG, SCRIPTS, PLUGIN, HOOKS  the folders above, and the plugin's hooks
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


def test_a_stand_in_gets_arguments_input_and_folder() -> None:
    with tempfile.TemporaryDirectory() as d:
        rk: Path = stand_in(
            Path(d) / "rk",
            '#!/bin/sh\nfor a; do printf "<%s>" "$a"; done\ncat\n'
            f'echo x >> "{Path(d) / "log"}"\nexit 3\n',
        )
        args: list[str] = ["a b", "", "it's", 'say "hi"', "*", "/root/x", "C:\\x\\",
                           "$HOME", "ü", "two\nlines"]
        for _ in range(2):
            p: subprocess.CompletedProcess[str] = _run(
                [str(rk), *args], bare_env(HOME=d), "from stdin"
            )
            want: str = "".join(f"<{a}>" for a in args) + "from stdin"
            assert (p.returncode, p.stdout, p.stderr) == (3, want, ""), p
        assert (Path(d) / "log").read_bytes() == b"x\nx\n"


def test_a_stand_in_is_found_on_path_and_can_change() -> None:
    with tempfile.TemporaryDirectory() as d:
        for word in ("one", "two"):
            made: Path = stand_in(Path(d) / "git", f"#!/bin/sh\necho {word}\n")
            found: str | None = shutil.which("git", path=bare_path(d))
            assert found and Path(found).samefile(made), (found, made)
            assert _run([found], bare_env(HOME=d)).stdout == word + "\n"


def test_a_stand_in_for_python_runs_the_file() -> None:
    with tempfile.TemporaryDirectory() as d:
        py: Path = Path(d) / "main.py"
        py.write_text("import sys\nprint(__name__, sys.argv[1:])\nsys.exit(4)\n",
                      encoding="utf-8")
        rk: Path = stand_in(
            Path(d) / "rk", f'#!/bin/sh\nexec "{sys.executable}" -I "{py}" "$@"\n'
        )
        p: subprocess.CompletedProcess[str] = _run([str(rk), "a b"], bare_env(HOME=d))
        assert (p.returncode, p.stdout) == (4, "__main__ ['a b']\n"), p


def test_a_patient_program_waits_longer() -> None:
    """Each wait has 1 s: what needs 1.5 s ends on the slow clock, and with REAL_LIMITS
    what needs 60 s is cut. The file and its arguments are what they are without."""
    with tempfile.TemporaryDirectory() as d:
        py: Path = Path(d) / "main.py"
        py.write_text(
            "import os, select, subprocess, sys, threading, time\n"
            "needs = float(sys.argv[2])\n"
            "sleep = [sys.executable, '-c', f'import time; time.sleep({needs})']\n"
            "try:\n"
            "    subprocess.run(sleep, stdout=subprocess.PIPE, timeout=1)\n"
            "    print('ended', end=' ')\n"
            "except subprocess.TimeoutExpired:\n"
            "    print('cut', end=' ')\n"
            "t = threading.Thread(target=time.sleep, args=(needs,), daemon=True)\n"
            "t.start()\n"
            "t.join(1)\n"
            "print('cut' if t.is_alive() else 'ended', end=' ')\n"
            "if os.name != 'nt':  # there select takes no pipe\n"
            "    r, w = os.pipe()\n"
            "    t = threading.Timer(needs, os.write, (w, b'x'))\n"
            "    t.daemon = True\n"
            "    t.start()\n"
            "    print('ended' if select.select([r], [], [], 1)[0] else 'cut', end=' ')\n"
            "print(__name__, os.path.basename(__file__), sys.argv[1:])\n",
            encoding="utf-8",
        )
        rk: Path = stand_in(
            Path(d) / "rk",
            f'#!/bin/sh\nexec "{sys.executable}" -I "{PATIENT}" "{py}" "$@"\n',
        )
        n: int = 2 if WINDOWS else 3
        for real, needs, word in (("", "1.5", "ended"), ("1", "60", "cut")):
            p: subprocess.CompletedProcess[str] = _run(
                [str(rk), "a b", needs], bare_env(HOME=d, REAL_LIMITS=real)
            )
            want: str = f"{word} " * n + f"__main__ main.py ['a b', '{needs}']\n"
            assert (p.returncode, p.stdout) == (0, want), p


def test_after_a_hang_the_limits_are_the_real_ones() -> None:
    """A wait of 0.1 s for 60 s is cut, one of 1.5 s for 2 s ends on the slow clock: also
    after one hang, and no more after the third, in the same program and in the next."""
    with tempfile.TemporaryDirectory() as d:
        py: Path = Path(d) / "main.py"
        py.write_text(
            "import subprocess, sys\n"
            "for needs in sys.argv[1:]:\n"
            "    limit = 0.1 if needs == '60' else 1.5\n"
            "    sleep = [sys.executable, '-c', f'import time; time.sleep({needs})']\n"
            "    try:\n"
            "        subprocess.run(sleep, stdout=subprocess.PIPE, timeout=limit)\n"
            "        print('ended')\n"
            "    except subprocess.TimeoutExpired:\n"
            "        print('cut')\n",
            encoding="utf-8",
        )
        hung: Path = Path(d) / "hung"
        for name, args, want in (
            (str(hung), ["60", "2"], ["cut", "ended"]),
            (str(hung), ["2", "60", "60", "2"], ["ended", "cut", "cut", "cut"]),
            (str(hung), ["2"], ["cut"]),
            ("", ["60", "60", "60", "2"], ["cut", "cut", "cut", "ended"]),
        ):
            p: subprocess.CompletedProcess[str] = _run(
                [sys.executable, "-I", str(PATIENT), str(py), *args],
                bare_env(HOME=d, HUNG=name),
            )
            assert (p.returncode, p.stdout.split()) == (0, want), (name, args, p)


def test_a_slow_stand_in_ends_with_its_caller() -> None:
    with tempfile.TemporaryDirectory() as d:
        # far apart, for a slow machine: about 2 s when it ends, 300 s when it does not
        slow: Path = stand_in(Path(d) / "rk", "#!/bin/sh\nexec sleep 300\n")
        t0: float = time.monotonic()
        try:
            subprocess.run([str(slow)], env=bare_env(HOME=d), capture_output=True,
                           timeout=2, check=False)
        except subprocess.TimeoutExpired:
            assert time.monotonic() - t0 < 150, "the wait went on after the kill"
        else:
            raise AssertionError("it did not wait")


def test_a_bare_child_has_git_a_home_and_no_rk() -> None:
    assert shutil.which("rk", path=bare_path()) is None
    with tempfile.TemporaryDirectory() as d:
        code: str = (
            "import pathlib, shutil, socket, subprocess\n"
            "socket.socket().close()\n"
            "subprocess.run([shutil.which('git'), '--version'], check=True,\n"
            "               stdout=subprocess.DEVNULL)\n"
            "print(pathlib.Path.home())\n"
        )
        p: subprocess.CompletedProcess[str] = _run(
            [sys.executable, "-I", "-c", code], bare_env(HOME=d)
        )
        assert (p.returncode, p.stdout) == (0, d + "\n"), p


def test_bash_runs_a_script_file() -> None:
    with tempfile.TemporaryDirectory() as d:
        sh: Path = Path(d) / "a.sh"
        sh.write_text('v="$(cat)"\nprintf "%s %s" "$1" "$v"\n', encoding="utf-8")
        p: subprocess.CompletedProcess[str] = _run(
            [BASH, str(sh), "a"], bare_env(HOME=d), "in"
        )
        assert (p.returncode, p.stdout) == (0, "a in"), p


def test_write_text_writes_lf() -> None:
    with tempfile.TemporaryDirectory() as d:
        f: Path = Path(d) / "a"
        for write in (Path.write_text, _lf_write_text):
            write(f, "ü\nb\n", encoding="utf-8")
            assert f.read_bytes() == "ü\nb\n".encode(), write


def test_a_module_is_forgotten_and_replaced_in_both_places() -> None:
    """In a process of its own: rk's start lines, then the imports a module does."""
    code: str = (
        "import importlib.util, sys, types\n"
        "def load(name, path):\n"
        "    s = importlib.util.spec_from_file_location(name, path)\n"
        "    m = importlib.util.module_from_spec(s)\n"
        "    s.loader.exec_module(m)\n"
        "    return m\n"
        "stand = load('stand', sys.argv[1])\n"
        "load('hook', sys.argv[2])\n"  # it makes the package known
        "def harness():\n"
        "    from research_kit.scripts import harness\n"
        "    return harness\n"
        "first = harness()\n"
        "assert harness() is first\n"
        "assert stand.forget('harness') is first\n"
        "second = harness()\n"
        "assert second is not first and second.__file__ == first.__file__\n"
        "fake = types.ModuleType('fake')\n"
        "assert stand.put('harness', fake) is second and harness() is fake\n"
        "import research_kit.scripts.harness\n"
        "assert research_kit.scripts.harness is fake\n"
        "assert stand.put('harness', first) is fake and harness() is first\n"
        "with stand.swapped(harness=None):\n"
        "    try:\n"
        "        harness()\n"
        "    except ImportError:\n"
        "        pass\n"
        "    else:\n"
        "        raise AssertionError('a missing module was imported')\n"
        "assert harness() is first\n"
        "stand.forget('harness')\n"
        "with stand.swapped(harness=fake):\n"
        "    assert harness() is fake\n"
        "assert harness() not in (fake, first)\n"  # there was none: read anew
        "def model():\n"  # a module in a folder of its own
        "    from research_kit.scripts.ledger.core import model\n"
        "    return model\n"
        "first = model()\n"
        "assert stand.forget('ledger.core.model') is first and model() is not first\n"
        "stand.put('ledger.core.model', fake)\n"
        "assert model() is fake\n"
    )
    p: subprocess.CompletedProcess[str] = _run(
        [sys.executable, "-I", "-c", code, __file__,
         str(SCRIPTS / "hook" / "main.py")], bare_env()
    )
    assert (p.returncode, p.stderr) == (0, ""), p


def test_the_shell_lines_make_a_program() -> None:
    """As a .sh suite does: a fake rk$X that a Python started from bash can start."""
    with tempfile.TemporaryDirectory() as d:
        script: str = shell_lines() + (
            'D="$(native "$1")"\n'
            "printf '#!/bin/sh\\necho \"ok $*\"\\n' > \"$D/rk$X\"\n"
            'runnable "$D/rk$X"\n'
            '"$2" -I -c "import subprocess, sys; subprocess.run(sys.argv[1:])" '
            '"$D/rk$X" "a b"\n'
            'PATH="$(unixy "$D"):$PATH"; rk c\n'
        )
        sh: Path = Path(d) / "suite.sh"
        sh.write_text(script, encoding="utf-8")
        p: subprocess.CompletedProcess[str] = _run(
            [BASH, str(sh), d, sys.executable], bare_env(HOME=d)
        )
        assert (p.returncode, p.stdout, p.stderr) == (0, "ok a b\nok c\n", ""), p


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
