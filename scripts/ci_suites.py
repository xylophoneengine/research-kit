#!/usr/bin/env python3
"""Run the test suites, each to its end or its time limit, and write a short list of
what failed (.github/workflows/tests.yml, T-572, T-579, D-688).

usage: ci_suites.py [<suite file>...]

Without a file: every suite the release gate runs (the same folder and names); on
Windows not the gate's own test, since the gate runs on macOS and Linux only.
The full output goes to stdout, the list to $GITHUB_STEP_SUMMARY (a code block, to
copy in one go) and to stdout. Exit 1 when a suite failed or none was found.
"""

from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from research_kit.scripts import windows  # noqa: E402

GATE_TEST: str = "tests/test-release-check.sh"
LIMIT_S: int = 3000  # a suite that hangs; the longest takes 1200 s on GitHub's Windows
# when all suites end: GitHub stops the job at 120 minutes (tests.yml), and then there
# would be no list
END: float = time.monotonic() + 110 * 60
LINES: int = 60  # the list's lines per suite
WIDTH: int = 500  # characters per line of an error: its start and its end
FENCE: str = "`" * 8  # longer than any fence in a suite's output
# Microsoft's MXC, the sandbox planned for Windows (D-692): functions of a Windows DLL
MXC_DLL: str = "processmodel.dll"
MXC: tuple[str, ...] = (
    "CreateProcessSecurityEnvironment", "QueryProcessSecurityEnvironmentSupport"
)
# what Git's bash runs for chain(): "$0" is Python, $1 CHAIN_PY, $2 the folder of rk's
# code. /proc/<pid>/winpid turns a pid of that shell into Windows' own
CHAIN_SH: str = (
    '"$0" -I -c "$1" "$2" "$PPID" "$$"'
    ' "$(cat "/proc/$PPID/winpid" 2>/dev/null || echo none)"'
    ' "$(cat "/proc/$$/winpid" 2>/dev/null || echo none)"'
)
# no slash in it: Git's bash rewrites an argument that looks like a path
CHAIN_PY: str = """\
import os, sys
sys.path.insert(0, sys.argv[1])
from research_kit.scripts import windows
up = windows.parents()
walk = [os.getpid()]
while up.get(walk[-1], walk[-1]) not in walk:
    walk.append(up[walk[-1]])
print('$PPID {}, $$ {}, winpid of $PPID {}, of $$ {};'.format(*sys.argv[2:]),
      'Python', os.getpid(), 'has parent', os.getppid(), 'and walks', *walk)
"""


def all_suites() -> list[str]:
    """Every suite the gate would find; on Windows without the gate's own test."""
    found: list[str] = [
        p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").rglob("*")
        if re.fullmatch(r"test-.*\.sh|test_.*\.py", p.name) and p.is_file()
    ]
    return sorted(set(found) - ({GATE_TEST} if sys.platform == "win32" else set()))


def bash() -> str:
    """Git's bash: a plain `bash` on Windows may be WSL's, in System32."""
    git: str | None = shutil.which("git")
    for d in Path(git).parents if git else ():
        if (d / "bin" / "bash.exe").is_file():
            return str(d / "bin" / "bash.exe")
    return "bash"


def run_suite(suite: str) -> tuple[str, int | None, int, str]:
    """(suite, exit code or None at the time limit, seconds, its whole output)."""
    # -u: what a suite printed is there also when it hangs and is stopped; utf8: before
    # 3.15 Python on Windows reads and prints in the code page. It is for the suite
    # alone: the programs it starts do not get it, so rk runs as at a user's.
    # RK_NO_TIME_LIMITS: the scenarios' seconds were measured on a known computer
    # and are checked there, by the release gate
    argv: list[str] = (
        [bash()] if suite.endswith(".sh")
        else [sys.executable, "-I", "-X", "utf8", "-u"]
    )
    start: float = time.monotonic()
    # a file, not a pipe: a process the suite leaves behind cannot hold it open
    with tempfile.TemporaryFile() as out:
        p: subprocess.Popen[bytes] = subprocess.Popen(
            [*argv, suite], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out,
            stderr=subprocess.STDOUT, env={**os.environ, "RK_NO_TIME_LIMITS": "1"},
        )
        rc: int | None
        try:
            rc = p.wait(max(0.0, min(LIMIT_S, END - time.monotonic())))
        except subprocess.TimeoutExpired:
            rc = None
            if sys.platform == "win32":  # with the programs it started
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                               capture_output=True)
            p.kill()
            p.wait()
        out.seek(0)
        text: str = out.read().decode("utf-8", errors="replace")
    return suite, rc, round(time.monotonic() - start), text


def digest(suite: str, rc: int | None, seconds: int, text: str) -> list[str]:
    """The list's lines for one suite: one when it passed, else also the names of
    the failed tests and the last lines of each error, at most LINES."""
    lines: list[str] = text.splitlines()
    skipped: int = sum(
        line.startswith(("SKIP ", "SKIP:", "left out: ")) for line in lines
    )
    more: str = f", {skipped} skipped" if skipped else ""
    if rc == 0:
        return [f"ok      {suite} ({seconds} s{more})"]
    why: str = f"stopped at {seconds} s" if rc is None else f"exit {rc}, {seconds} s"
    blocks: list[list[str]] = []  # a FAIL line and what follows it
    inside: bool = False
    ended: bool = suite.endswith(".sh") and rc is not None
    for line in lines:
        if line.startswith(("FAIL ", "FAIL:")):
            blocks.append([line])
            inside = True
        elif re.match(
            r"PASS |SKIP |left out: |\d+ of \d+ .*failed|test folder kept", line
        ):
            inside = False
            ended = ended or " failed" in line
        elif inside:
            blocks[-1].append(line)
    names: list[str] = [b[0][5:].strip().split(":")[0][:80] for b in blocks]
    end: list[str] = []
    if not blocks or not ended:  # it died on the way: what it said last
        end = ["(it did not run to its end; its last lines)", *lines[-20:]]
    room: int = LINES - 2 - len(end)
    each: int = max(1, room // max(1, len(blocks)))
    shown: list[str] = []
    for b in blocks:
        shown += [b[0], *(b[1:][-(each - 1):] if each > 1 else [])]
    return [f"FAILED  {suite} ({why}{more})",
            f"  {len(names)} failed: {', '.join(names) or '-'}"] + [
        f"  {line}" if len(line) <= WIDTH
        else f"  {line[:WIDTH // 2]} [...] {line[-WIDTH // 2:]}"
        for line in shown[:room] + end
    ]


def system() -> str:
    """Which system this is; Windows with the build's update number (MXC came with
    one)."""
    if sys.platform != "win32":
        return platform.platform()
    import winreg
    path: str = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    try:
        # pyrefly: ignore[missing-attribute] -- Windows only, see the return above
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            name, version, build, update = (
                # pyrefly: ignore[missing-attribute] -- Windows only
                winreg.QueryValueEx(key, v)[0]
                for v in ("ProductName", "DisplayVersion", "CurrentBuild", "UBR")
            )
    except OSError:  # a value an older Windows does not have
        return f"{platform.platform()}, {platform.machine()}"
    return f"{name} {version}, build {build}.{update}, {platform.machine()}"


def mxc() -> str:
    """Whether this Windows has MXC's functions; they are looked up, not called."""
    try:  # winmode: LOAD_LIBRARY_SEARCH_SYSTEM32
        # pyrefly: ignore[missing-attribute] -- WinDLL is Windows only, as this is
        dll: ctypes.WinDLL = ctypes.WinDLL(MXC_DLL, winmode=0x800)
    except OSError as e:
        return f"MXC: no, {MXC_DLL} does not load ({e})"
    missing: list[str] = [name for name in MXC if not hasattr(dll, name)]
    if missing:
        return f"MXC: no, {MXC_DLL} loads but has no {' and no '.join(missing)}"
    return f"MXC: yes, {MXC_DLL} has {' and '.join(MXC)} (not called)"


def temps() -> str:
    """The temp folders that Windows names, as rk asks for them (TEMP, TMP, the
    profile's), and the one Python uses; they differ on some machines (DB-368)."""
    try:
        named: str = ", ".join(windows.temp_folders()) or "nothing"
    except Exception as e:  # whatever it is, the list of the suites must come out
        named = f"no answer ({type(e).__name__}: {e})"
    return f"temp folders: Windows names {named}; Python uses {tempfile.gettempdir()}"


def chain() -> str:
    """The pids between this process and a Python that Git's bash starts, plainly and
    before a pipe: as the shell counts them, as Windows does, and how far
    windows.parents() leads upward (DB-361)."""
    found: list[str] = []
    for how, more in (("plain", ""), ("with | cat", " | cat")):
        try:  # a file, not a pipe: see run_suite
            with tempfile.TemporaryFile() as out:
                subprocess.run(
                    [bash(), "-c", CHAIN_SH + more, Path(sys.executable).as_posix(),
                     CHAIN_PY, (ROOT / "src").as_posix()],
                    stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                    timeout=60,
                )
                out.seek(0)
                text: str = out.read().decode("utf-8", errors="replace")
            said: str = " ".join(text.split())[-WIDTH:] or "nothing printed"
        except Exception as e:  # whatever it is, the list of the suites must come out
            said = f"no answer ({type(e).__name__})"
        found.append(f"{how}: {said}")
    return f"processes below {os.getpid()}: {'; '.join(found)}"


def main(argv: list[str]) -> int:
    """Runs the suites named, or all; prints the table; 1 when one failed."""
    if argv and argv[0].startswith("-"):
        print(__doc__)
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    suites: list[str] = argv or all_suites()
    body: list[str] = []
    failed: int = 0
    with ThreadPoolExecutor(os.cpu_count() or 1) as pool:
        for suite, rc, seconds, text in pool.map(run_suite, suites):
            print(f"\n===== {suite}\n{text}", flush=True)
            failed += rc != 0
            body += digest(suite, rc, seconds, text)
    report: str = "\n".join([
        system(), f"Python {platform.python_version()}",
        *([mxc(), temps(), chain()] if sys.platform == "win32" else []),
        f"{failed} of {len(suites)} suites failed", "", *body,
    ])
    print(f"\n===== the list\n{report}", flush=True)
    summary: str | None = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"{FENCE}text\n{report}\n{FENCE}\n")
    return int(failed > 0 or not suites)  # none found: red


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
