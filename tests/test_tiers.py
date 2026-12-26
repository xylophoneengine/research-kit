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
