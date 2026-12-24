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


def test_two_step_scenario_passes() -> None:
    with stub_plugin() as root:
        res: Any = play([
            {"do": "rk", "argv": ["echo", "hello"], "expect": {"out_has": ["hello"]}},
            {"do": "hook", "name": "prompt", "as": "A",
             "expect": {"out_has": ["mode=prompt", "sid="], "out_lacks": ["nope"]}},
        ], root)
        assert res.status == "pass", res.report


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


def test_exit_code_default_zero_and_explicit() -> None:
    with stub_plugin() as root:
        assert play([{"do": "rk", "argv": ["exit", "2"]}], root).status == "fail"
        res: Any = play([{"do": "rk", "argv": ["exit", "2"],
                          "expect": {"exit": 2}}], root)
        assert res.status == "pass", res.report


def test_unknown_expect_key_is_an_error() -> None:
    with stub_plugin() as root:
        res: Any = play([{"do": "rk", "argv": ["echo", "x"],
                          "expect": {"out_hass": ["x"]}}], root)
        assert res.status == "fail" and "out_hass" in res.report, res.report
        res = play([{"do": "rk", "argv": ["echo", "x"], "bogus": 1}], root)
        assert res.status == "fail" and "bogus" in res.report, res.report


def test_out_checks() -> None:
    with stub_plugin() as root:
        res: Any = play([
            {"do": "rk", "argv": ["echo", "abc", "def"],
             "expect": {"out_re": [r"^abc d.f$"], "out_max_chars": 20,
                        "out_max_lines": 1, "err_empty": True, "max_s": 20}},
            {"do": "rk", "argv": ["chars", "50"],
             "expect": {"out_max_chars": 40}},
        ], root)
        assert res.status == "fail" and "step 2 of 2" in res.report, res.report
        assert "out_max_chars" in res.report, res.report


def test_plan_names_for_size_and_time() -> None:
    with stub_plugin() as root:
        res: Any = play([{"do": "rk", "argv": ["echo", "abc"],
                          "expect": {"out_bytes_max": 10, "out_lines_max": 1,
                                     "ms_max": 20000}}], root)
        assert res.status == "pass", res.report
        res = play([{"do": "rk", "argv": ["chars", "50"],
                     "expect": {"out_bytes_max": 10}}], root)
        assert res.status == "fail" and "out_bytes_max" in res.report, res.report


def test_unknown_scenario_keys() -> None:
    with stub_plugin() as root:
        res: Any = play([{"do": "rk", "argv": ["echo", "a"]}], root, buget_s=1)
        assert res.status == "fail" and "buget_s" in res.report, res.report


def test_global_check_traceback() -> None:
    with stub_plugin() as root:
        res: Any = play([{"do": "hook", "name": "prompt", "as": "A",
                          "stdin": {"say": "trace"}}], root)
        assert res.status == "fail" and "Traceback" in res.report, res.report


def test_global_check_exit_code_of_a_hook() -> None:
    with stub_plugin() as root:
        res: Any = play([{"do": "hook", "name": "prompt", "stdin": {"say": "exit"}}],
                        root)
        assert res.status == "fail" and "exit 3" in res.report, res.report


def test_global_check_output_cap() -> None:
    with stub_plugin() as root:
        res: Any = play([{"do": "hook", "name": "handoff-post", "as": "A",
                          "stdin": {"say": "chars"}}], root)
        assert res.status == "fail" and "9500" in res.report, res.report


@contextlib.contextmanager
def home_at(home: Path) -> Iterator[None]:
    saved: dict[str, str | None] = {
        k: os.environ.get(k) for k in ("HOME", "USERPROFILE")
    }
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_global_check_home_prefix() -> None:
    # a home of its own: on Windows the temp dir lies under the real one
    with stub_plugin() as root, home_at(root.parent / "rk-leak-home"):
        res: Any = play([{"do": "hook", "name": "prompt", "stdin": {"say": "home"}}],
                        root)
        assert res.status == "fail" and "home" in res.report, res.report


def test_home_prefix_inside_the_plugin_path_is_exempt() -> None:
    """The rk() line prints the plugin path; a plugin under HOME is not a leak."""
    with stub_plugin() as root, home_at(root.parent):
        res: Any = play([{"do": "hook", "name": "prompt",
                          "stdin": {"say": "plug"}}], root)
        assert res.status == "pass", res.report


def test_global_checks_can_be_opted_out_per_step() -> None:
    with stub_plugin() as root:
        res: Any = play([{"do": "hook", "name": "prompt", "global": False,
                          "stdin": {"say": "exit"}, "expect": {"exit": 3}}], root)
        assert res.status == "pass", res.report


def test_env_index_dir_and_session() -> None:
    with stub_plugin() as root:
        os.environ["CLAUDE_CODE_SESSION_ID"] = "leaked-from-the-runner"
        try:
            res: Any = play([
                {"do": "rk", "argv": ["env"],
                 "expect": {"out_has": ["SID=-"], "out_re": [r"INDEX=.*index"],
                            "out_lacks": ["INDEX=-", "leaked"]}},
                {"do": "rk", "as": "A", "argv": ["env"],
                 "expect": {"out_has": ["SID={sid_A}"], "out_lacks": ["SID=-"]}},
            ], root)
        finally:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        assert res.status == "pass", res.report


def test_hook_gets_session_id_and_project_dir() -> None:
    with stub_plugin() as root:
        res: Any = play([
            {"do": "hook", "name": "handoff-start", "as": "B",
             "stdin": {"source": "startup"},
             "expect": {"out_has": ["mode=start sid={sid_B}",
                                    "project={repo}"]}},
        ], root)
        assert res.status == "pass", res.report


def test_guard_decision_and_reason() -> None:
    with stub_plugin() as root:
        res: Any = play([
            {"do": "hook", "name": "ledger-guard", "stdin": {"say": "deny"},
             "expect": {"decision": "deny", "reason_has": ["no way"]}},
            {"do": "hook", "name": "ledger-guard", "stdin": {},
             "expect": {"decision": "none"}},
        ], root)
        assert res.status == "pass", res.report
        res = play([{"do": "hook", "name": "ledger-guard", "stdin": {},
                     "expect": {"decision": "deny"}}], root)
        assert res.status == "fail", res.report


def test_ledger_checks_and_edit_step() -> None:
    line: str = json.dumps({"ev": "add", "id": "T-1", "sid": "x", "f": {}})
    with stub_plugin() as root:
        res: Any = play([
            {"do": "edit", "path": "pm/ledger.jsonl", "append": line + "\n"},
            {"do": "check", "expect": {"ledger": {
                "lines": 1, "parses": True, "ids": ["T-1"], "unique_ids": True,
                "events": {"add": 1}, "no_event": {"ev": "close"}}}},
            {"do": "rk", "argv": ["echo", "x"],
             "expect": {"ledger": {"unchanged": True}}},
            {"do": "edit", "path": "pm/ledger.jsonl", "append": "{not json\n"},
            {"do": "check", "expect": {"ledger": {"parses": False}}},
            {"do": "edit", "path": "pm/ledger.jsonl", "replace": ["not json", "ok"]},
            {"do": "check", "expect": {"files": {"pm/ledger.jsonl": "has:{ok"}}},
        ], root)
        assert res.status == "pass", res.report
        res = play([
            {"do": "edit", "path": "pm/ledger.jsonl", "append": line + "\n" + line + "\n"},
            {"do": "check", "expect": {"ledger": {"unique_ids": True}}},
        ], root)
        assert res.status == "fail" and "unique_ids" in res.report, res.report
        res = play([
            {"do": "rk", "argv": ["append", "{repo}/pm/ledger.jsonl", "{}"],
             "expect": {"ledger": {"unchanged": True}}},
        ], root)
        assert res.status == "fail" and "unchanged" in res.report, res.report


def test_no_event_matches_session() -> None:
    ev: str = json.dumps({"ev": "add", "id": "D-1", "f": {"type": "decision"},
                          "sid": R.session_id("A")})
    with stub_plugin() as root:
        res: Any = play([
            {"do": "edit", "path": "pm/ledger.jsonl", "append": ev + "\n"},
            {"do": "check", "expect": {"ledger": {"no_event": {
                "ev": "add", "type": "decision", "sid": "B"}}}},
            {"do": "check", "expect": {"ledger": {"no_event": {
                "ev": "add", "type": "decision", "sid": "A"}}}},
        ], root)
        assert res.status == "fail" and "step 3 of 3" in res.report, res.report


def test_par_runs_all_and_checks_each() -> None:
    with stub_plugin() as root:
        res: Any = play([
            {"do": "par", "expect": {"all_exit": 0}, "steps": [
                {"do": "rk", "as": "A", "argv": ["echo", "a"],
                 "expect": {"out_has": ["a"]}},
                {"do": "rk", "as": "B", "argv": ["echo", "b"],
                 "expect": {"out_has": ["b"]}},
                {"do": "hook", "name": "prompt", "as": "C"},
            ]},
        ], root)
        assert res.status == "pass", res.report
        res = play([
            {"do": "par", "expect": {"all_exit": 0}, "steps": [
                {"do": "rk", "argv": ["exit", "1"], "expect": {"exit": 1}},
                {"do": "rk", "argv": ["echo", "b"]},
            ]},
        ], root)
        assert res.status == "fail" and "all_exit" in res.report, res.report
        res = play([
            {"do": "par", "steps": [
                {"do": "rk", "argv": ["echo", "a"], "expect": {"out_has": ["zzz"]}},
                {"do": "rk", "argv": ["echo", "b"]},
            ]},
        ], root)
        assert res.status == "fail" and "step 1.1" in res.report, res.report


def test_repeat_collects_prompt_times_and_substitutes_n() -> None:
    with stub_plugin() as root:
        res: Any = play([
            {"do": "hook", "name": "prompt", "as": "A", "repeat": 4,
             "stdin": {"prompt": "run {n}"}, "expect": {"out_has": ["mode=prompt"]}},
        ], root)
        assert res.status == "pass", res.report
        assert len(res.prompt_times) == 4, res.prompt_times


def test_save_and_reuse_a_value() -> None:
    with stub_plugin() as root:
        res: Any = play([
            {"do": "rk", "argv": ["echo", "logged T-7: x"],
             "save": {"id": r"logged (\S+):"}},
            {"do": "rk", "argv": ["echo", "got {id}"],
             "expect": {"out_has": ["got T-7"]}},
        ], root)
        assert res.status == "pass", res.report


def test_same_as_earlier_step() -> None:
    with stub_plugin() as root:
        steps: list[dict[str, Any]] = [
            {"do": "rk", "argv": ["echo", "one"]},
            {"do": "rk", "argv": ["echo", "one"], "expect": {"same_as": 1}},
            {"do": "rk", "argv": ["echo", "two"], "expect": {"same_as": 1}},
        ]
        res: Any = play(steps, root)
        assert res.status == "fail" and "step 3 of 3" in res.report, res.report


def test_hung_step_is_killed_and_reported() -> None:
    with stub_plugin() as root:
        # far apart, for a slow machine: about 1 s when it is killed, else 300 s
        res: Any = play([{"do": "rk", "argv": ["sleep", "300"], "timeout_s": 1}], root)
        assert res.status == "fail" and "hung" in res.report, res.report
        assert res.elapsed < 150, res.elapsed


def test_max_s_budget() -> None:
    """A step or a scenario over its time fails, but not where the limits are off
    (ci_suites.py)."""
    before: str | None = os.environ.pop("RK_NO_TIME_LIMITS", None)
    try:
        for status in ("fail", "pass"):
            for limit, whole in (("max_s", 30), ("ms_max", 30), ("budget_s", 0.1)):
                step: dict[str, Any] = {"do": "rk", "argv": ["sleep", "0.5"]}
                if limit != "budget_s":
                    step["expect"] = {limit: 0.1}
                with stub_plugin() as root:
                    res: Any = play([step], root, budget_s=whole)
                assert res.status == status, (limit, status, res.report)
                assert (limit in res.report) == (status == "fail"), res.report
            os.environ["RK_NO_TIME_LIMITS"] = "1"
    finally:
        os.environ.pop("RK_NO_TIME_LIMITS", None)
        if before is not None:
            os.environ["RK_NO_TIME_LIMITS"] = before


def test_target_scenarios_xfail_and_xpass() -> None:
    with stub_plugin() as root:
        bad: list[dict[str, Any]] = [{"do": "rk", "argv": ["echo", "a"],
                                      "expect": {"out_has": ["b"]}}]
        good: list[dict[str, Any]] = [{"do": "rk", "argv": ["echo", "a"],
                                       "expect": {"out_has": ["a"]}}]
        assert play(bad, root, tags=["target"]).status == "xfail"
        assert play(good, root, tags=["target"]).status == "xpass"
        assert play(good, root, tags=["current"]).status == "pass"
        assert play(bad, root, tags=["current"]).status == "fail"
        assert play(good, root, tags=[]).status == "fail"  # a tag is required


def test_needs_missing_skips() -> None:
    with stub_plugin() as root:
        res: Any = play([{"do": "rk", "argv": ["exit", "1"]}], root,
                        needs=["no-such-tool-anywhere"])
        assert res.status == "skip" and "no-such-tool-anywhere" in res.reason


def test_fence_refuses_a_cwd_outside_the_temp_dir() -> None:
    with stub_plugin() as root:
        res: Any = play([{"do": "rk", "argv": ["echo", "x"],
                          "cwd": str(Path(root).anchor or "/")}], root)
        assert res.status == "fail" and "outside" in res.report, res.report


def test_repo_is_kept_on_failure_only() -> None:
    with stub_plugin() as root:
        ok: Any = play([{"do": "rk", "argv": ["echo", "x"]}], root)
        assert ok.status == "pass" and ok.kept is None
        bad: Any = play([{"do": "rk", "argv": ["exit", "1"]}], root)
        try:
            assert bad.kept is not None and Path(bad.kept).is_dir(), bad.kept
        finally:
            if bad.kept:
                R.remove_tree(Path(bad.kept))
        seen: Any = play([{"do": "rk", "argv": ["exit", "1"]}], root, tags=["target"])
        assert seen.status == "xfail" and seen.kept is None, seen.kept


def test_discard_removes_a_failed_repo() -> None:
    with stub_plugin() as root:
        scn: dict[str, Any] = {"id": "T-3", "title": "d", "tags": ["current"],
                               "steps": [{"do": "rk", "argv": ["exit", "1"]}]}
        res: Any = R.run_scenario(scn, root, discard=True)
        assert res.status == "fail" and res.kept is None, res.kept
        assert "repo kept" not in res.report


def test_variants_expand_into_scenarios() -> None:
    base: dict[str, Any] = {"id": "V", "title": "t", "tags": ["current"],
                            "steps": [], "variants": [
                                {"id": "V-a", "title": "a"},
                                {"id": "V-b", "tags": ["target"]}]}
    got: list[dict[str, Any]] = R.expand(base)
    assert [s["id"] for s in got] == ["V-a", "V-b"], got
    assert got[1]["tags"] == ["target"] and got[0]["title"] == "a", got
    assert "variants" not in got[0]


def test_plugin_root_option_and_env() -> None:
    with stub_plugin() as root:
        assert R.resolve_plugin_root(str(root), {}) == root
        assert R.resolve_plugin_root(None, {"RK_SCENARIO_PLUGIN_ROOT": str(root)}) == root
        default: Path = R.resolve_plugin_root(None, {})
        assert (default / "hooks" / "rk-hook.sh").is_file(), default
        assert (R.core_scripts(default) / "hook" / "main.py").is_file(), default
        try:
            R.resolve_plugin_root(str(root / "missing"), {})
        except SystemExit:
            return
        raise AssertionError("a plugin root without the tools must be refused")


def test_big_preset_is_valid_jsonl() -> None:
    with tempfile.TemporaryDirectory() as d:
        p: Path = Path(d) / "ledger.jsonl"
        R.write_big_ledger(p, 300)
        lines: list[str] = p.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 300
        ids: list[str] = [json.loads(x)["id"] for x in lines]
        assert len(set(ids)) == 300 and ids[0] == "T-1", ids[:3]


def _events(*stamps: str) -> str:
    return "".join(json.dumps({"ts": ts, "ev": "add", "id": f"T-{i}", "f": {}}) + "\n"
                   for i, ts in enumerate(stamps, 1))


def test_ledger_file_cut_at_a_time() -> None:
    """exp1's replay rule: keep the events with ts <= cut_at, other offsets compared
    as instants (10:30+01:00 is 09:30 UTC)."""
    with stub_plugin() as root, tempfile.TemporaryDirectory() as d:
        src: Path = Path(d) / "ledger.jsonl"
        src.write_text(_events("2026-01-01T10:00:00+01:00", "2026-01-01T10:30:00+01:00",
                               "2026-01-01T10:30:01+01:00", "2026-01-02T00:00:00+01:00"))
        before: bytes = src.read_bytes()
        res: Any = play([{"do": "check", "expect": {"ledger": {"lines": 4}}}], root,
                        setup={"preset": {"ledger_file": str(src)}})
        assert res.status == "pass", res.report  # no cut: everything
        for cut, n in (("2026-01-01T10:30:00+01:00", 2),
                       ("2026-01-01T09:30:00+00:00", 2),
                       ("2026-01-01T09:30:00Z", 2),
                       ("2026-01-01T09:15:00+00:00", 1),
                       ("2026-01-01T09:30:01+00:00", 3),
                       ("2025-12-31T00:00:00+01:00", 0)):
            res = play([{"do": "check", "expect": {"ledger": {"lines": n}}}],
                       root, setup={"preset": {"ledger_file": str(src),
                                               "cut_at": cut}})
            assert res.status == "pass", (cut, n, res.report)
        assert src.read_bytes() == before  # the source is only read


def test_ledger_file_missing_or_bad_cut_is_a_setup_error() -> None:
    with stub_plugin() as root:
        res: Any = play([], root, setup={"preset": {"ledger_file": "/no/such/file"}})
        assert res.status == "fail" and "ledger_file" in res.report, res.report
        with tempfile.TemporaryDirectory() as d:
            src: Path = Path(d) / "l.jsonl"
            src.write_text(_events("2026-01-01T10:00:00+01:00"))
            res = play([], root, setup={"preset": {"ledger_file": str(src),
                                                   "cut_at": "yesterday"}})
            assert res.status == "fail" and "cut_at" in res.report, res.report


def test_ledger_file_relative_to_the_scenario_file() -> None:
    with stub_plugin() as root, tempfile.TemporaryDirectory() as d:
        (Path(d) / "l.jsonl").write_text(_events("2026-01-01T10:00:00+01:00"))
        scn: dict[str, Any] = {
            "id": "T-9", "title": "rel", "tags": ["current"],
            "setup": {"preset": {"ledger_file": "l.jsonl"}},
            "steps": [{"do": "check", "expect": {"ledger": {"lines": 1}}}]}
        res: Any = R.run_scenario(scn, root, source=Path(d) / "i01_x.py")
        assert res.status == "pass", res.report


def test_scenarios_dir_loads_external_files() -> None:
    body: str = ('SCENARIO = {"id": "X-1", "title": "t", "tags": ["current"], '
                 '"steps": [{"do": "rk", "argv": ["echo", "hi"], '
                 '"expect": {"out_has": ["hi"]}}]}\n')
    with stub_plugin() as root, tempfile.TemporaryDirectory() as d:
        (Path(d) / "helper_x.py").write_text("WORD = 'hi'\n")  # a sibling to import
        (Path(d) / "i01_x.py").write_text(
            "import helper_x\n" + body.replace('["hi"]', "[helper_x.WORD]"))
        (Path(d) / "notes.py").write_text("raise SystemExit('not a scenario')\n")
        found: list[tuple[dict[str, Any], Path]] = R.load_scenarios_dir(Path(d))
        assert [s["id"] for s, _ in found] == ["X-1"], found
        opts: Any = R.parse_args(["--scenarios-dir", d, "--plugin-root", str(root)])
        assert opts.scenarios_dir == [d] and not opts.builtin
        assert R.run_all(HERE, opts) == 0  # only X-1 ran (the stub has no real rk)
        both: Any = R.parse_args(["--scenarios-dir", d, "--builtin",
                                  "--plugin-root", str(root), "--list"])
        assert both.builtin


def test_trace_option_prints_every_step() -> None:
    import contextlib as cl
    import io
    body: str = ('SCENARIO = {"id": "X-2", "title": "t", "tags": ["current"], '
                 '"steps": [{"do": "rk", "argv": ["echo", "line one"]}, '
                 '{"do": "hook", "name": "prompt", "as": "A"}]}\n')
    with stub_plugin() as root, tempfile.TemporaryDirectory() as d:
        (Path(d) / "i02_x.py").write_text(body)
        buf: io.StringIO = io.StringIO()
        opts: Any = R.parse_args(["--scenarios-dir", d, "--plugin-root", str(root),
                                  "--trace", "3"])
        with cl.redirect_stdout(buf):
            assert R.run_all(HERE, opts) == 0
        text: str = buf.getvalue()
        assert "step 1 [rk echo line one]" in text and "line one" in text, text
        assert "step 2 [hook prompt as A]" in text and "mode=prompt" in text, text


def test_scenario_files_are_well_formed() -> None:
    """Every scenario file imports and carries the required keys (a typo here would
    otherwise show up as one cryptic FAIL, or not at all)."""
    found: list[tuple[dict[str, Any], Path]] = R.load_scenarios(HERE)
    ids: list[str] = [s["id"] for s, _ in found]
    assert len(ids) == len(set(ids)), f"duplicate scenario ids: {ids}"
    for scn, path in found:
        assert not R.validate(scn), (path.name, R.validate(scn))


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
