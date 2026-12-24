"""The one process of test-guard-delete.sh (T-584): `rk hook pre-tool` for its rows,
without a jq, bash, Python and jq started for each. `python3 -I test-guard-server.py
<rk.py>`, in the environment of the suite. A request on stdin is six fields, each
ended by a NUL byte: tool_name, agent_id, cwd, CLAUDE_PROJECT_DIR, both, command. The
answer is four: verdict, reason, CPU milliseconds, the hook's output (empty unless
`both`: bash reads a pipe byte by byte, which is slow on Windows). Each request loads
the hook's files anew, so it starts as a new process does: no module variable stays from
the row before, and the environment is the start's plus this row's CLAUDE_PROJECT_DIR."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
from collections.abc import Iterator
from importlib.machinery import ModuleSpec, SourceFileLoader
from pathlib import Path
from types import CodeType, ModuleType, SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the tests' folder
import test_stand_in as stand  # noqa: E402


def keep_code() -> None:
    """Compile each module's file once: /usr/bin/python3 writes no byte code, so every
    request would compile the hook's files anew, 20 to 40 ms each. Code holds
    no state; the module run from it is new each time."""
    compiled = SourceFileLoader.get_code
    codes: dict[str, CodeType | None] = {}

    def get_code(self: SourceFileLoader, fullname: str) -> CodeType | None:
        if self.path not in codes:
            codes[self.path] = compiled(self, fullname)
        return codes[self.path]

    SourceFileLoader.get_code = get_code  # type: ignore[method-assign]


def requests() -> Iterator[list[str]]:
    """The requests on stdin, up to its end."""
    buf: bytes = b""
    while True:
        while buf.count(b"\0") < 6:
            chunk: bytes = os.read(0, 1 << 16)
            if not chunk:
                return
            buf += chunk
        *fields, buf = buf.split(b"\0", 6)
        yield [f.decode("utf-8", "replace") for f in fields]


def cpu() -> float:
    """CPU seconds of this process and of the programs the hook started."""
    t: os.times_result = os.times()
    return time.process_time() + t.children_user + t.children_system


def main(rk_py: str) -> None:
    keep_code()
    sys.argv = [rk_py, "hook", "pre-tool"]  # as the hook's process: rk loads no ledger
    spec: ModuleSpec | None = importlib.util.spec_from_file_location("rkpy", rk_py)
    assert spec is not None and spec.loader is not None, rk_py
    rk: ModuleType = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rk)  # it makes the package research_kit known
    last: tuple[ModuleType, ...] = ()  # the hook and its state of the row before
    start_env: dict[str, str] = dict(os.environ)
    start_env.setdefault("RK_HARNESS", "claude-code")  # the launcher's default
    answers = sys.stdout.buffer
    with tempfile.TemporaryFile(buffering=0) as given:  # the hook reads a real fd
        for tool, agent, cwd, project, both, command in requests():
            data: dict[str, object] = {"tool_input": {"command": command}}
            data.update({"tool_name": tool} if tool else {"cwd": cwd})
            if agent:
                data["agent_id"] = agent
            given.seek(0)
            given.truncate()
            given.write(json.dumps(data, ensure_ascii=False).encode())
            given.seek(0)
            os.environ.clear()
            os.environ.update(start_env, CLAUDE_PROJECT_DIR=project)
            for name in [m for m in sys.modules if m.startswith(f"{stand.PACKAGE}.")]:
                stand.forget(name[len(stand.PACKAGE) + 1:])
            sys.stdin = SimpleNamespace(  # type: ignore[assignment]  # all the hook uses
                buffer=given, fileno=given.fileno, isatty=lambda: False
            )
            said: io.StringIO = io.StringIO()
            before: float = cpu()
            with contextlib.redirect_stdout(said):
                from research_kit.scripts.hook import main as hook

                rc: int = hook.main(["pre-tool"])
            ms: int = round(1000 * (cpu() - before))
            now: tuple[ModuleType, ...] = (hook, hook.hook.base)
            # the suite then says that this process is gone
            if any(a is b for a, b in zip(now, last)):
                sys.exit("two rows got the same hook module: one row's state in the next")
            last = now
            out: str = said.getvalue().rstrip("\n")
            verdict: str = "none"
            reason: str = ""
            if rc:  # a crash: the launcher would refuse or pass it, a row must not
                verdict, reason = f"exit-{rc}", out
            elif out:
                hook: dict[str, str] = json.loads(out).get("hookSpecificOutput", {})
                verdict = hook.get("permissionDecision", "none")
                reason = hook.get("permissionDecisionReason", "")
            for part in (verdict, reason, str(ms), out if both else ""):
                answers.write(part.encode("utf-8", "replace") + b"\0")
            answers.flush()


if __name__ == "__main__":
    main(sys.argv[1])
