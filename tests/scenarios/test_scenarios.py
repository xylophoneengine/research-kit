#!/usr/bin/env python3
"""Gate entry of the scenario suite: the runner's own self-test, then every scenario
under this folder. Run: python3 -I test_scenarios.py [--only ID[,ID]] [--list] [--keep]
[--timing] [--plugin-root DIR] [--via py|sh] [--strict-xpass]. Output like the sibling
suites: PASS / FAIL per test, `all ok`, exit 0 or 1. See README.md."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    class Result(Protocol):
        """What a test reads of runner.py's Result (loaded by path below)."""

        status: str
        report: str

HERE: Path = Path(__file__).resolve().parent

# -I drops the script dir from sys.path: load the runner by path.
_spec: ModuleSpec | None = importlib.util.spec_from_file_location(
    "scn_runner", HERE / "runner.py"
)
assert _spec is not None and _spec.loader is not None
R: ModuleType = importlib.util.module_from_spec(_spec)
sys.modules["scn_runner"] = R  # dataclasses look their module up here (Python 3.9)
_spec.loader.exec_module(R)

STUB_RK: str = '''\
import os
import runpy
import sys
import time

a = [x for x in sys.argv[1:]]
for flag in ("--repo", "--who"):
    if flag in a:
        i = a.index(flag)
        del a[i:i + 2]
cmd = a[0] if a else ""
if cmd == "hook":  # rk hook <event>: the stub hook/main.py beside this file
    here = os.path.dirname(os.path.abspath(__file__))
    hook = os.path.join(here, "hook", "main.py")
    sys.argv = [hook, *a[1:]]
    runpy.run_path(hook, run_name="__main__")
elif cmd == "echo":
    print(" ".join(a[1:]))
elif cmd == "exit":
    sys.exit(int(a[1]))
elif cmd == "sleep":
    time.sleep(float(a[1]))
elif cmd == "env":
    print("INDEX=" + os.environ.get("RK_INDEX_DIR", "-"))
    print("SID=" + os.environ.get("CLAUDE_CODE_SESSION_ID", "-"))
elif cmd == "chars":
    print("x" * int(a[1]))
elif cmd == "trace":
    print("Traceback (most recent call last):")
elif cmd == "home":
    print(os.path.expanduser("~") + "/leak")
elif cmd == "plug":
    print(os.path.abspath(__file__))
elif cmd == "append":
    with open(a[1], "a", encoding="utf-8") as f:
        f.write(a[2] + "\\n")
'''

STUB_HOOK: str = '''\
import json
import os
import sys

raw = sys.stdin.buffer.read().decode("utf-8", "replace")
try:
    data = json.loads(raw) if raw.strip() else {}
except ValueError:
    data = {}
print("mode=" + " ".join(sys.argv[1:]) + " sid=" + str(data.get("session_id", "-")))
print("project=" + os.environ.get("CLAUDE_PROJECT_DIR", "-"))
say = data.get("say", "")
if say == "trace":
    print("Traceback (most recent call last):")
elif say == "chars":
    print("y" * 9600)
elif say == "home":
    print(os.path.expanduser("~") + "/leak")
elif say == "plug":
    print(os.environ.get("CLAUDE_PLUGIN_ROOT", "-"))
elif say == "deny":
    print(json.dumps({"hookSpecificOutput": {
        "permissionDecision": "deny", "permissionDecisionReason": "no way"}}))
elif say == "exit":
    sys.exit(3)
'''


@contextlib.contextmanager
def stub_plugin() -> Iterator[Path]:
    """A plugin root whose core rk.py and hook/main.py are the stubs above (0.3.2 layout:
    <clone>/adapters/<harness>, the hooks beside rk.py), with the real launcher."""
    with tempfile.TemporaryDirectory() as d:
        root: Path = Path(d).resolve() / "adapters" / "plugin"
        core: Path = Path(d).resolve() / "src" / "research_kit" / "scripts"
        (core / "hook").mkdir(parents=True)
        (root / "hooks").mkdir(parents=True)
        (core / "rk.py").write_text(STUB_RK)
        (core / "hook" / "main.py").write_text(STUB_HOOK)
        launcher: Path = R.resolve_plugin_root(None, {}) / "hooks" / "rk-hook.sh"
        (root / "hooks" / "rk-hook.sh").write_bytes(launcher.read_bytes())
        yield root


def play(steps: list[dict[str, Any]], root: Path, **extra: object) -> Result:
    scn: dict[str, Any] = {
        "id": "T-1", "title": "self-test", "tags": ["current"], "steps": steps,
        **extra,
    }
    return R.run_scenario(scn, root)


def test_wrong_expectation_fails_and_names_the_step() -> None:
    with stub_plugin() as root:
        res: Any = play([
            {"do": "rk", "argv": ["echo", "hello"], "expect": {"out_has": ["hello"]}},
            {"do": "rk", "argv": ["echo", "bye"], "expect": {"out_has": ["hello"]}},
            {"do": "rk", "argv": ["echo", "never"]},
        ], root)
        assert res.status == "fail", res.status
        assert "step 2 of 3" in res.report and "out_has" in res.report, res.report
        assert "step 3" not in res.report, res.report  # stops at the first failure


def _own_tests() -> list[tuple[str, Callable[[], None]]]:
    return [(n, f) for n, f in globals().items()
            if n.startswith("test_") and callable(f)]


def main(argv: list[str]) -> int:
    opts: Any = R.parse_args(argv)
    failed: list[str] = []
    tests: list[tuple[str, Callable[[], None]]] = _own_tests()
    if not (opts.only or opts.list or opts.scenarios_dir):
        # DB-297: the self-tests' folders lie in one, removed when all of them pass; a
        # real scenario that fails (run_all below) still keeps its repo, for a look
        own: str = tempfile.mkdtemp(prefix="test_scenarios-")
        tempfile.tempdir = own
        for name, fn in tests:
            try:
                fn()
                print(f"PASS {name}")
            except KeyboardInterrupt:
                print(f"test folder kept: {own}")
                raise
            except BaseException as e:
                failed.append(name)
                print(f"FAIL {name}: {type(e).__name__}: {e}")
                if not isinstance(e, AssertionError):
                    traceback.print_exc(limit=3, file=sys.stdout)
        tempfile.tempdir = None  # the system's again
        if failed:
            print(f"test folder kept: {own}")
        else:
            R.remove_tree(Path(own))
    bad: int = R.run_all(HERE, opts)
    if failed:
        print(f"{len(failed)} of {len(tests)} self-tests failed: {', '.join(failed)}")
    return 1 if (failed or bad) else 0


if __name__ == "__main__":
    rc: int = main(sys.argv[1:])
    if rc == 0:
        print("all ok")
    sys.exit(rc)
