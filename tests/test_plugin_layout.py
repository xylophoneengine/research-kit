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


def _scalar(raw: str) -> str | float | bool:
    """One TOML value of the shapes hooks.toml uses (fallback parser)."""
    if raw.startswith("'"):
        return raw[1:-1]
    if raw.startswith('"'):
        return json.loads(raw)
    if raw in ("true", "false"):
        return raw == "true"
    return float(raw)


def _hooks_by_pattern(text: str) -> list[dict[str, Any]]:
    """The [[hooks]] tables of text by line pattern: Python 3.9 has no tomllib."""
    hooks: list[dict[str, Any]] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line: str = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "[[hooks]]":
            hooks.append({})
            continue
        m: re.Match[str] | None = re.fullmatch(r"(\w+) = (.+)", line)
        # Vibe drops every hook on a stray root key or table (extra="forbid")
        assert m and hooks, f"hooks.toml:{n}: only [[hooks]] and key = value: {line}"
        hooks[-1][m.group(1)] = _scalar(m.group(2))
    return hooks


def _vibe_hooks() -> list[dict[str, Any]]:
    """The hooks of ai.mistral.vibe/hooks.toml; tomllib and the pattern must agree."""
    text: str = (PLUGIN / "ai.mistral.vibe/hooks.toml").read_text(encoding="utf-8")
    by_pattern: list[dict[str, Any]] = _hooks_by_pattern(text)
    try:
        import tomllib
    except ImportError:  # Python 3.9, 3.10
        return by_pattern
    parsed: list[dict[str, Any]] = tomllib.loads(text)["hooks"]
    assert parsed == by_pattern, (parsed, by_pattern)
    return parsed


def test_manifests_carry_the_core_version() -> None:
    v: str = (ROOT / "src/research_kit/VERSION").read_text(encoding="utf-8").strip()
    for m in (".claude-plugin", ".codex-plugin", ""):  # "" = the root manifest
        data: dict[str, Any] = json.loads(
            (PLUGIN / m / "plugin.json").read_text(encoding="utf-8")
        )
        assert data["name"] == "research-kit" and data["version"] == v, (m, data)


def test_root_manifest_serves_vibe_and_codex() -> None:  # W1
    data: dict[str, Any] = json.loads(
        (PLUGIN / "plugin.json").read_text(encoding="utf-8")
    )
    assert data["$schema"] == (
        "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    )
    assert data["name"] == "research-kit" and data["description"]
    assert data["extensions"]["ai.mistral.vibe"]["schemaVersion"] == 1
    hooks: str = data["extensions"]["com.openai"]["hooks"]
    assert hooks == "./hooks/codex-hooks.json"
    assert (PLUGIN / hooks).is_file()
    assert "hooks" not in data, "a top-level hooks key would be Claude Code's"


def test_vibe_hooks_file() -> None:  # W1
    L: str = 'RK_HARNESS=vibe RK_VIBE_PID=$PPID bash "$PLUGIN_ROOT/hooks/rk-hook.sh" '
    guard: str = (
        r"re:file_system\.(bash|write_file|edit)"
        r"|process\.(start|write)|agents\.(spawn|send_message)"
        r"|ui\.ask_user_question"
    )
    assert _vibe_hooks() == [
        {
            "name": "start",
            "type": "session_start",
            "command": L + "start",
            "timeout": 30.0,
        },
        {
            "name": "prompt",
            "type": "pre_agent",
            "match": "main",
            "command": L + "prompt",
            "timeout": 30.0,
        },
        {
            "name": "guard",
            "type": "pre_tool",
            "match": guard,
            "strict": True,
            "command": L + "pre-tool",
            "timeout": 30.0,
        },
    ]
    rx: re.Pattern[str] = re.compile(guard.removeprefix("re:"), re.IGNORECASE)
    # Vibe uses fullmatch (vibe/core/utils/matching.py)
    for tool in (
        "file_system.bash",
        "file_system.write_file",
        "file_system.edit",
        "process.start",
        "process.write",
        "agents.spawn",
        "agents.send_message",
        "ui.ask_user_question",
    ):
        assert rx.fullmatch(tool), tool
    for tool in (
        "vibe.todo",
        "file_system.read_file",
        "process.output",
        "agents.list",
        "self.wait",
    ):
        assert not rx.fullmatch(tool), tool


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
            ("SubagentStart", "", L + "subagent-start", 30),  # DB-265
            ("SubagentStop", "", L + "subagent-stop", 30),
            ("UserPromptSubmit", "", L + "prompt", 30),
        ]
    )


def test_claude_hooks_name_their_harness() -> None:
    rows: list[tuple[str, str, str, int]] = _rows(PLUGIN / "hooks/hooks.json")
    assert len(rows) == 8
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
        "tests",
        "adapters",
        ".claude-plugin",
        ".agents",
    )
    hits: list[str] = [  # DB-271: files git ignores (stale build output) are none
        str(p)
        for p in _unignored(roots)
        if needle in p.read_text(encoding="utf-8", errors="replace")
    ]
    assert hits == [], hits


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


def test_shell_scripts_keep_lf_in_a_windows_clone() -> None:  # T-574
    """bash cannot run waste.sh, the launcher or the commit hook with CRLF line ends."""
    for folder, pattern in (("src", "*.sh"), ("adapters/plugin", "*.sh"),
                            ("scripts", "*.sh"), ("scripts", "githooks/*"),
                            ("tests", "*.sh")):
        rules: str = (ROOT / folder / ".gitattributes").read_text(encoding="utf-8")
        assert f"{pattern} text eol=lf" in rules.splitlines(), (folder, pattern)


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
    folder: Path = ROOT / "tests" / "opencode"
    assert (folder / "test-opencode-plugin.sh").is_file()
    suite: str = r"test[-_].*\.(sh|py)"
    for name in ("research-kit.test.mjs", "test_opencode_fixtures-2.5.1.jsonl"):
        assert not re.fullmatch(suite, name), name
    assert (folder / "research-kit.test.mjs").is_file()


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
