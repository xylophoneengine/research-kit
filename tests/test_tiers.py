#!/usr/bin/env python3
"""Tests for the tier map (W7, I6): the `Tier <role>: <cli>, <model>, effort <effort>`
lines of the AGENTS.md appendix. Run: python3 -I test_tiers.py (PASS/FAIL per test)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import test_stand_in as stand  # noqa: E402

RK_PY: Path = stand.SCRIPTS / "rk.py"
CAP: int = 24576  # the size cap of the core AGENTS.md of each setup (bytes)
ROLES: tuple[str, ...] = ("junior", "senior", "expert", "architect", "critic")
DEFAULTS: dict[str, str] = {
    "junior": "Tier junior: claude, sonnet, effort medium",
    "senior": "Tier senior: claude, opus, effort medium",
    "expert": "Tier expert: claude, opus, effort high",
    "architect": "Tier architect: claude, opus, effort xhigh",
    "critic": "Tier critic: claude, opus, effort xhigh",
}

spec = importlib.util.spec_from_file_location("rk_under_test", RK_PY)
assert spec is not None and spec.loader is not None
rk: ModuleType = importlib.util.module_from_spec(spec)
sys.modules["rk_under_test"] = rk
spec.loader.exec_module(rk)
kit_files: ModuleType = importlib.import_module("research_kit.scripts.kit.files")
kit_tiers: ModuleType = importlib.import_module("research_kit.scripts.kit.tiers")

APPENDIX: str = "Mode: full\nGit policy: user commits\n"


def cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(RK_PY), *args], capture_output=True, text=True,
        check=False, timeout=120,
    )


def tier_lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith("Tier ")]


def test_parse_a_line() -> None:
    app: str = APPENDIX + "Tier senior: codex, gpt-5.1, effort xhigh\n"
    assert kit_tiers.tier_of(app, "senior") == (("codex", "gpt-5.1", "xhigh"), "")
    assert kit_tiers.tier_of(app + "Tier critic: claude-2, Opus_4.x-a, effort low\n",
                      "critic")[0] == ("claude-2", "Opus_4.x-a", "low")


def test_the_tier_follows_the_harness_cli() -> None:
    app: str = APPENDIX + ("Tier senior: codex, gpt-5.1, effort xhigh\n"
                           "Tier senior: claude, opus, effort high\n")
    assert kit_tiers.tier_of(app, "senior", "codex")[0] == ("codex", "gpt-5.1", "xhigh")
    assert kit_tiers.tier_of(app, "senior", "claude-code")[0] == (
        "claude",
        "opus",
        "high",
    )
    assert kit_tiers.tier_of(app, "senior")[0] == (
        "codex",
        "gpt-5.1",
        "xhigh",
    )  # none: first
    assert kit_tiers.tier_of(APPENDIX, "senior", "codex") == (("codex", "", ""), "")
    assert kit_tiers.tier_of(APPENDIX, "senior", "claude-code") == (
        ("claude", "opus", "medium"), "")
    # a malformed line before the harness's own is skipped; one alone still warns
    both: str = APPENDIX + "Tier senior: junk\nTier senior: claude, opus, effort low\n"
    assert kit_tiers.tier_of(both, "senior", "claude-code") == (
        ("claude", "opus", "low"),
        "",
    )
    only_codex: str = APPENDIX + "Tier senior: codex, gpt-5.1, effort low\n"
    got, warn = kit_tiers.tier_of(
        only_codex + "Tier senior: junk\n", "senior", "claude-code"
    )
    assert got == ("claude", "opus", "medium") and warn.startswith("warning: "), warn
    # #24: under codex a malformed line alone warns too, and Codex picks the model
    bad: str = APPENDIX + "Tier senior: codex, gpt-5.1, effort max\n"
    got, warn = kit_tiers.tier_of(bad, "senior", "codex")
    assert got == ("codex", "", "") and warn.startswith("warning: "), warn
    assert "codex, gpt-5.1, effort max" in warn and "Codex picks the model" in warn


def test_opencode_tier_lines_take_provider_model() -> None:  # C18
    app: str = APPENDIX + ("Tier senior: opencode, opencode/deepseek-v4.1-flash-free, "
                           "effort high\nTier senior: claude, opus, effort high\n")
    assert kit_tiers.tier_of(app, "senior", "opencode")[0] == (
        "opencode", "opencode/deepseek-v4.1-flash-free", "high")
    assert kit_tiers.tier_of(app, "senior", "claude-code")[0] == (
        "claude",
        "opus",
        "high",
    )
    assert kit_tiers.tier_of(APPENDIX, "senior", "opencode") == (
        ("opencode", "", ""),
        "",
    )
    # provider ids of other routers: `:` (OpenRouter, Ollama, Bedrock) and `@`
    # (Vertex) parse under opencode; the line's own `,` and `: ` still separate
    for model in ("openrouter/deepseek/deepseek-v4:free", "ollama/qwen3:8b",
                  "amazon-bedrock/anthropic.claude-3-haiku-20240307-v1:0",
                  "google-vertex/claude-sonnet-4@20250514"):
        line: str = f"Tier senior: opencode, {model}, effort medium\n"
        assert kit_tiers.tier_of(APPENDIX + line, "senior", "opencode") == (
            ("opencode", model, "medium"), ""), model
    for bad in ("a#b", "a b", "a,b", "a;b", ""):  # still refused
        got, warn = kit_tiers.tier_of(
            APPENDIX + f"Tier senior: opencode, {bad}, effort low\n", "senior",
            "opencode")
        assert got == ("opencode", "", "") and warn.startswith("warning: "), bad
    # `/` is allowed for every CLI; a space or a second field is still refused
    assert kit_tiers.tier_of(
        APPENDIX + "Tier senior: codex, a/b, effort low\n", "senior", "codex"
    ) == (("codex", "a/b", "low"), "")
    got, warn = kit_tiers.tier_of(APPENDIX + "Tier senior: opencode, a b, effort low\n",
                           "senior", "opencode")
    assert got == ("opencode", "", "") and warn.startswith("warning: "), warn
    assert warn.endswith("; the subagent runs on the session's model"), warn


def test_vibe_tier_lines_name_the_agent_file() -> None:  # W7
    app: str = APPENDIX + ("Tier senior: vibe, rk-senior, effort high\n"
                           "Tier senior: claude, opus, effort high\n")
    assert kit_tiers.tier_of(app, "senior", "vibe") == (
        ("vibe", "rk-senior", "high"),
        "",
    )
    assert kit_tiers.tier_of(app, "senior", "claude-code")[0] == (
        "claude",
        "opus",
        "high",
    )
    no: str = "the worker runs on the session's model"
    assert kit_tiers.tier_of(APPENDIX, "senior", "vibe") == (("vibe", "", ""), "")
    bad: str = APPENDIX + "Tier senior: vibe, rk senior, effort high\n"
    got, warn = kit_tiers.tier_of(bad, "senior", "vibe")
    assert got == ("vibe", "", "") and warn.endswith(f"; {no}"), warn
    unk: str = APPENDIX + "Tier senior: claudee, opus, effort high\n"
    assert kit_tiers.tier_of(unk, "senior", "vibe")[1].endswith(f"; {no}")
    # a vibe line is silent for the other tools, and theirs for vibe
    assert kit_tiers.tier_of(app, "senior", "opencode") == (("opencode", "", ""), "")
    other: str = APPENDIX + "Tier senior: codex, gpt-5.1, effort high\n"
    assert kit_tiers.tier_of(other, "senior", "vibe") == (("vibe", "", ""), "")


def test_unknown_tier_cli_warns_once() -> None:  # DB-243
    app: str = APPENDIX + ("Tier senior: claude-code, opus, effort high\n"
                           "Tier senior: claudee, opus, effort high\n")
    tier, warn = kit_tiers.tier_of(app, "senior", "claude-code")
    assert tier == ("claude", "opus", "medium") and warn.count("\n") == 0
    assert warn.startswith(
        'warning: appendix line "Tier senior: claude-code, opus, effort high" '
        'names the CLI "claude-code", which rk does not know '
        "(claude, codex, opencode, vibe)"), warn
    assert warn.endswith("; the default (claude, opus, effort medium) is used"), warn
    other: str = APPENDIX + "Tier senior: codex, gpt-5.1, effort high\n"
    assert (
        kit_tiers.tier_of(other, "senior", "claude-code")[1] == ""
    )  # known CLI: silent
    assert kit_tiers.tier_of(other, "senior", "opencode") == (("opencode", "", ""), "")
    # under codex and opencode the warning ends with what the harness does instead
    unk: str = APPENDIX + "Tier senior: claudee, opus, effort high\n"
    assert kit_tiers.tier_of(unk, "senior", "codex")[1].endswith(
        "; Codex picks the model"
    )
    assert kit_tiers.tier_of(unk, "senior", "opencode")[1].endswith(
        "; the subagent runs on the session's model")
    # two unknown-CLI lines: the warning names the first, whatever their order
    for first, second in (("zed", "claudee"), ("claudee", "zed")):
        two: str = (APPENDIX + f"Tier senior: {first}, a, effort low\n"
                    f"Tier senior: {second}, b, effort low\n")
        warn = kit_tiers.tier_of(two, "senior", "claude-code")[1]
        assert f'"Tier senior: {first}, a, effort low"' in warn, warn
        assert f'names the CLI "{first}"' in warn and second not in warn, warn
    # the harness's own line wins: nothing skipped counts, no warning
    assert kit_tiers.tier_of(unk + "Tier senior: claude, opus, effort low\n", "senior",
                      "claude-code") == (("claude", "opus", "low"), "")
    # a malformed line takes precedence, with its unchanged text
    both: str = (APPENDIX + "Tier senior: claudee, opus, effort high\n"
                 "Tier senior: junk\n")
    got, warn = kit_tiers.tier_of(both, "senior", "claude-code")
    assert got == ("claude", "opus", "medium") and warn.count("\n") == 0, warn
    assert warn.startswith('warning: appendix line "Tier senior: junk" is not '), warn
    # no harness (none) takes the first line: nothing is skipped, nothing warns
    assert kit_tiers.tier_of(unk, "senior") == (("claudee", "opus", "high"), "")


def test_a_missing_role_falls_back_to_its_default_silently() -> None:
    for role in ROLES:
        got, warn = kit_tiers.tier_of(APPENDIX, role)
        assert warn == "" and DEFAULTS[role] == kit_tiers.tier_line(role, *got), role
    got, warn = kit_tiers.tier_of(
        APPENDIX + "Tier senior: a, b, effort low\n", "expert"
    )
    assert got == ("claude", "opus", "high") and warn == ""


def test_a_malformed_line_falls_back_and_warns_once() -> None:
    for bad in ("claude sonnet high", "claude, sonnet", "claude, sonnet, effort max",
                "Claude, sonnet, effort high", "claude, so net, effort high", ""):
        got, warn = kit_tiers.tier_of(APPENDIX + f"Tier senior: {bad}\n", "senior")
        assert got == ("claude", "opus", "medium"), (bad, got)
        assert warn.startswith("warning: ") and "Tier senior" in warn, (bad, warn)
        assert "\n" not in warn, warn


def test_set_tiers_adds_the_five_lines_after_git_policy_once() -> None:
    out: str = kit_tiers.set_tiers(APPENDIX)
    assert tier_lines(out) == [DEFAULTS[r] for r in ROLES], out
    lines: list[str] = out.splitlines()
    assert lines[:2] == APPENDIX.splitlines() and lines[2].startswith("Tier "), lines
    assert kit_tiers.set_tiers(out) == out  # a second call adds nothing
    edited: str = out.replace("Tier senior: claude, opus", "Tier senior: codex, gpt")
    assert edited != out  # else the next line proves nothing
    assert kit_tiers.set_tiers(edited) == edited  # an edited line stays
    part: str = APPENDIX + "Tier critic: claude, sonnet, effort low\n"
    got: list[str] = tier_lines(kit_tiers.set_tiers(part))
    assert "Tier critic: claude, sonnet, effort low" in got and len(got) == 5, got


def test_init_writes_the_five_lines_and_sync_keeps_them() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d) / "repo"
        repo.mkdir()
        p = cli("init", str(repo), "--kinds", "software", "--mode", "light")
        assert p.returncode == 0, (p.stdout, p.stderr)
        agents: Path = repo / "AGENTS.md"
        assert tier_lines(agents.read_text(encoding="utf-8")) == [
            DEFAULTS[r] for r in ROLES
        ]
        text: str = agents.read_text(encoding="utf-8")
        edited: str = text.replace(DEFAULTS["senior"], "Tier senior: codex, gpt-5, effort xhigh")
        edited = edited.replace(DEFAULTS["critic"] + "\n", "")  # a removed line
        agents.write_text(edited, encoding="utf-8")
        p = cli("sync", str(repo), "--write")
        assert p.returncode == 0, (p.stdout, p.stderr)
        got: list[str] = tier_lines(agents.read_text(encoding="utf-8"))
        assert "Tier senior: codex, gpt-5, effort xhigh" in got, got
        assert not any(ln.startswith("Tier critic") for ln in got), got
        assert len(got) == 4, got  # sync adds no line


def test_the_template_carries_no_tier_text_and_stays_under_the_cap() -> None:
    for setup, text in kit_files.core_variants().items():
        assert len(text.encode("utf-8")) <= CAP, (setup, len(text.encode("utf-8")))
        assert "Tier " not in text.replace("Tier-", ""), "tier text"


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:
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
    sys.exit(main())
