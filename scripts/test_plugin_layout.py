"""Layout checks for the shared plugin folder adapters/plugin/ (0.3.3 W1, D-457).

Walks the tree instead of calling git grep: the gate runs suites on a git
archive export that has no .git.
Run: python3 -I scripts/test_plugin_layout.py
"""

from __future__ import annotations

import json
import re
import sys
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

ROOT: Path = Path(__file__).resolve().parents[1]
PLUGIN: Path = ROOT / "adapters/plugin"
OC: Path = PLUGIN / "opencode" / "research-kit.js"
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


def test_manifests_carry_the_core_version() -> None:
    v: str = (ROOT / "src/research_kit/VERSION").read_text(encoding="utf-8").strip()
    for m in (".claude-plugin", ".codex-plugin"):
        data: dict[str, Any] = json.loads(
            (PLUGIN / m / "plugin.json").read_text(encoding="utf-8")
        )
        assert data["name"] == "research-kit" and data["version"] == v, (m, data)


def test_codex_manifest_points_at_skills_and_codex_hooks() -> None:
    data: dict[str, Any] = json.loads(
        (PLUGIN / ".codex-plugin/plugin.json").read_text(encoding="utf-8")
    )
    assert data["skills"] == "./skills/" and data["hooks"] == "./hooks/codex-hooks.json"
    assert data["description"] and data["interface"]["displayName"]


def test_codex_hooks_run_the_launcher_as_codex() -> None:
    L: str = 'RK_HARNESS=codex bash "${PLUGIN_ROOT}/hooks/rk-hook.sh" '
    assert sorted(_rows(PLUGIN / "hooks/codex-hooks.json")) == sorted(
        [
            ("PreCompact", "", L + "pre-compact", 30),
            ("PreToolUse", "", L + "pre-tool", 30),
            ("SessionStart", "compact", L + "post-compact", 30),
            ("SessionStart", "startup|resume|clear|fork", L + "start", 30),
            ("UserPromptSubmit", "", L + "prompt", 30),
        ]
    )


def test_claude_hooks_name_their_harness() -> None:
    rows: list[tuple[str, str, str, int]] = _rows(PLUGIN / "hooks/hooks.json")
    assert len(rows) == 6
    for _e, _m, cmd, t in rows:
        assert (
            cmd.startswith(
                'RK_HARNESS=claude-code bash "${CLAUDE_PLUGIN_ROOT}/hooks/rk-hook.sh" '
            )
            and t == 30
        ), cmd


def test_both_marketplaces_point_at_the_one_plugin_folder() -> None:
    cc: dict[str, Any] = json.loads(
        (ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8")
    )
    cx: dict[str, Any] = json.loads(
        (ROOT / ".agents/plugins/marketplace.json").read_text(encoding="utf-8")
    )
    assert [p["source"] for p in cc["plugins"]] == ["./adapters/plugin"]
    assert [(p["name"], p["source"]) for p in cx["plugins"]] == [
        ("research-kit", {"source": "local", "path": "./adapters/plugin"})
    ]


def test_no_reference_to_the_old_folder() -> None:
    needle: str = "adapters/" + "claude-code"  # split: this file is no hit
    roots: tuple[str, ...] = (
        "README.md",
        "guide",
        "scripts",
        "src",
        "adapters",
        ".claude-plugin",
        ".agents",
    )
    hits: list[str] = [
        str(p)
        for r in roots
        for p in _text_files(ROOT / r)
        if needle in p.read_text(encoding="utf-8", errors="replace")
    ]
    assert hits == [], hits


def test_opencode_plugin_is_one_v2_file() -> None:  # W6, RF 3
    js: str = OC.read_text(encoding="utf-8")
    specs: list[str] = re.findall(
        r"""\bfrom\s+["']([^"']+)["']""", js
    ) + re.findall(r"""\brequire\(\s*["']([^"']+)["']""", js)
    assert specs and all(s.startswith("node:") for s in specs), specs
    assert re.search(r'export default \{\s*id: "research-kit",\s*setup\b', js)
    for bad in ("spawnSync", "execSync", '"allow"', "'allow'", "package.json"):
        assert bad not in js, bad
    for need in (
        "import.meta.url",
        '"rk-hook.sh"',
        'RK_HARNESS: "opencode"',
        "RK_PLUGIN_ROOT",
    ):
        assert need in js, need
    assert not (PLUGIN / "opencode" / "package.json").exists()


def test_opencode_test_files_are_found_by_the_gate() -> None:  # R13
    assert (PLUGIN / "opencode" / "test-opencode-plugin.sh").is_file()
    suite: str = r"test[-_].*\.(sh|py)"
    for name in ("research-kit.test.mjs", "test_opencode_fixtures-2.5.1.jsonl"):
        assert not re.fullmatch(suite, name), name
    assert (PLUGIN / "opencode" / "research-kit.test.mjs").is_file()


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
