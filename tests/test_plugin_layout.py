"""Layout checks for the shared plugin folder adapters/plugin/ (0.3.3 W1, D-457).

Walks the tree instead of calling git grep: the gate runs suites on a git
archive export that has no .git.
Run: python3 -I tests/test_plugin_layout.py
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

ROOT: Path = Path(__file__).resolve().parents[1]
PLUGIN: Path = ROOT / "adapters/plugin"
SUFFIXES: tuple[str, ...] = (".py", ".sh", ".md", ".json", ".txt")
SKIP: tuple[str, ...] = ("__pycache__", "node_modules", "ui/dist")


def _rows(path: Path) -> list[tuple[str, str, str, int]]:
    """(event, matcher or "", command, timeout) for every hook in a hooks file."""
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    rows: list[tuple[str, str, str, int]] = []
    for event, entries in data["hooks"].items():
        for entry in entries:
            for h in entry["hooks"]:
                rows.append(
                    (event, entry.get("matcher", ""), h["command"], h["timeout"])
                )
    return rows


def _text_files(path: Path) -> Iterator[Path]:
    """Text files under path, or path itself when it is a file."""
    if not path.exists():
        return
    if path.is_file():
        yield path
        return
    for p in sorted(path.rglob("*")):
        rel: str = p.relative_to(path).as_posix()
        if any(s in rel for s in SKIP):
            continue
        if p.is_file() and p.suffix in SUFFIXES:
            yield p


def _unignored(roots: tuple[str, ...]) -> list[Path]:
    """Text files under `roots` (relative to ROOT) that git does not ignore: the
    tracked ones and new ones not yet added (DB-271: a stale ignored build folder
    such as src/research_kit.egg-info is no hit). Without git, or outside a git
    repo, every text file under them (`_text_files`)."""
    try:
        res: subprocess.CompletedProcess[bytes] = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others",
             "--exclude-standard", "--", *roots],
            capture_output=True, check=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return [p for r in roots for p in _text_files(ROOT / r)]
    names: list[str] = sorted(
        {n for n in res.stdout.decode("utf-8", "replace").split("\0") if n}
    )
    return [
        ROOT / n for n in names
        if Path(n).suffix in SUFFIXES and not any(s in n for s in SKIP)
        and (ROOT / n).is_file()  # a tracked file deleted in the worktree: gone
    ]


def test_codex_hooks_run_the_launcher_as_codex() -> None:
    L: str = 'RK_HARNESS=codex bash "${PLUGIN_ROOT}/hooks/rk-hook.sh" '
    assert sorted(_rows(PLUGIN / "hooks/codex-hooks.json")) == sorted(
        [
            ("PreCompact", "", L + "pre-compact", 30),
            ("PreToolUse", "", L + "pre-tool", 30),
            ("SessionStart", "compact", L + "post-compact", 30),
            ("SessionStart", "startup|resume|clear|fork", L + "start", 30),
            ("SubagentStart", "", L + "subagent-start", 30),  # DB-265
            ("SubagentStop", "", L + "subagent-stop", 30),
            ("UserPromptSubmit", "", L + "prompt", 30),
        ]
    )


def test_no_script_steps_into_an_unchecked_temp_folder() -> None:
    """`cd "$(mktemp -d)"` stays in the current folder when mktemp fails (bash 3.2), and
    a trap that clears up then removes the checkout (T-537)."""
    needle: re.Pattern[str] = re.compile(r'^[^#\n]*\bcd "?\$\((command )?mktemp', re.M)
    assert needle.search('T="$(cd "$(mktemp -d)" && pwd -P)"')
    hits: list[str] = [
        f"{p}: {m[0]}" for p in _unignored(("scripts", "src", "tests", "adapters"))
        if p.suffix == ".sh"
        for m in needle.finditer(p.read_text(encoding="utf-8", errors="replace"))
    ]
    assert hits == [], hits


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
