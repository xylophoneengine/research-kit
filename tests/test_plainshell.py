#!/usr/bin/env python3
"""Tests for plainshell.py, the plain-shell proof of 0.3.2 W9 (gate part 1, the
scenario; gate part 2, the denylist scan; spec W9 with N4; gate part 3, the size).
Run: python3 -I test_plainshell.py (PASS/FAIL per test).

Every process gets a clean environment: no RK_HARNESS but the one the proof sets, no
CLAUDE_CODE_SESSION_ID, no RK_SESSION_ID, HOME and the caches in a temp dir."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import test_stand_in as stand  # noqa: E402

PKG: Path = stand.PKG
PLAIN: Path = stand.REPO / "scripts" / "plainshell.py"
TMP: Path = Path(tempfile.mkdtemp(prefix="test_plainshell-"))


def _load(name: str, file: str) -> ModuleType:
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, stand.SCRIPTS / file
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ps: ModuleType = _load("plainshell_t", str(PLAIN))  # makes the package known
guide: ModuleType = importlib.import_module("research_kit.scripts.agents.guide")


def run(script: Path, *args: str) -> tuple[int, str]:
    """`python3 -I <script> <args>` with a clean environment."""
    e: dict[str, str] = stand.bare_env(
        HOME=str(TMP), XDG_CACHE_HOME=str(TMP / "c")
    )
    p: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(script), *args], env=e, capture_output=True,
        text=True, timeout=300, check=False,
    )
    return p.returncode, p.stdout + p.stderr


def copy_pkg() -> Path:
    """A copy of research_kit/ to plant hits in (its own rk and plainshell run)."""
    root: Path = Path(tempfile.mkdtemp(dir=TMP))
    dst: Path = root / "src" / "research_kit"
    (root / "scripts").mkdir()
    shutil.copy(PLAIN, root / "scripts")
    shutil.copytree(PKG, dst, ignore=shutil.ignore_patterns(
        "ui", "scenarios", "__pycache__", "node_modules", "test_*", "test-*"
    ))
    return dst


# ---- scan_text: the denylist and the token rules (N4) ---------------------------


def test_every_denylist_name_hits() -> None:
    names: list[str] = [
        "AskUserQuestion", "SendMessage", "ListAgents", "TaskStop", "TaskCreate",
        "TeamCreate", "subagent_type", "Agent tool", "Skill tool", "Bash tool",
        "mcp__zotero", "superpowers:brainstorming", "CLAUDE_PLUGIN_ROOT",
        "SessionStart",
    ]
    for name in names:
        hits: list[str] = ps.scan_text(f"use the {name} here\n")
        assert len(hits) == 1 and hits[0].startswith("1: "), (name, hits)
        assert hits[0][3:] in name, (name, hits)


def test_two_word_names_hit_across_one_line_break() -> None:
    # the guides are hard-wrapped, so "the Agent" / "tool" is a real form (crit14 m1)
    wrapped: dict[str, list[str]] = {
        "spawn it via the Agent\ntool with a name": ["1: Agent tool"],
        "x\nload the Skill  \n   tool first": ["2: Skill tool"],
        "run it with the Bash\n\ttool": ["1: Bash tool"],
        "SendMessage, then the Agent\ntool": ["1: SendMessage", "1: Agent tool"],
        "the Agent tool and\nthe Bash tool": ["1: Agent tool", "2: Bash tool"],
    }
    for text, want in wrapped.items():
        assert ps.scan_text(text) == want, (text, ps.scan_text(text))
    clean: tuple[str, ...] = (
        "the Agent\n\ntool", "Bash tools", "Agenttool", "the Bash\ntooling",
        "a Skill\nset", "<!-- /rk:kinds -->", "<!-- /rk:for -->",
    )
    for text in clean:
        assert ps.scan_text(text) == [], (text, ps.scan_text(text))


def test_skill_names_and_slash_commands_match_only_as_tokens() -> None:
    hit: dict[str, str] = {
        "load research-kit:team first": "research-kit:t",
        "the research-kit-lit:zotero skill": "research-kit-lit:z",
        "run /team now": "/team",
        "type `/rk-close`": "/rk-close",
        "(/rk-init) sets it up": "/rk-init",
        "/team at line start": "/team",
    }
    for text, tok in hit.items():
        assert ps.scan_text(text) == [f"1: {tok}"], (text, ps.scan_text(text))
    clean: tuple[str, ...] = (
        "pm/logs/team/2026-12-12-1200-abcd/", "notes/team/exp1-r1.md",
        "<REPORTS>/team-reports/", "./rk-hook.sh",
        "adapters/plugin/hooks/rk-hook.sh",
        "the research-kit: kit", "from research-kit, the kit", "`rk guide team`",
        "a team of agents", "Agent tools", "SessionStarted", "x/team",
        "<!-- research-kit: 2026-12-12c -->",
        "<!-- research-kit-kind software: 2026-12-12c -->",
    )
    for text in clean:
        assert ps.scan_text(text) == [], (text, ps.scan_text(text))


def test_vibe_texts_also_deny_codex_and_opencode_names() -> None:  # G5
    names: tuple[str, ...] = (
        "followup_task", "spawn_agent", "apply_patch", "wait_agent", "sessionID",
        "opencode",
    )
    for name in names:
        assert ps.scan_text(f"use {name} here\n", "vibe") == [f"1: {name}"], name
        assert ps.scan_text(f"use {name} here\n") == [], name  # not for the others
        assert ps.scan_text(f"use {name} here\n", "codex") == [], name
    assert ps.scan_text("opencode\nSendMessage\n", "vibe") == [
        "1: opencode", "2: SendMessage"]
    for clean in ("opencodes", "my_apply_patch", "the session id", "agents.spawn"):
        assert ps.scan_text(clean, "vibe") == [], clean


def test_hits_carry_line_numbers_in_order() -> None:
    text: str = "clean\nSendMessage and /team\n<!-- research-kit: 1a -->\nmcp__x\n"
    assert ps.scan_text(text) == ["2: SendMessage", "2: /team", "4: mcp__"]


# ---- gate part 2 on this tree and on a planted copy ------------------------------


def test_scan_passes_on_this_tree() -> None:
    rc, out = run(PLAIN, "scan")
    assert rc == 0 and out.strip() == "plain-shell scan: ok", out


def test_scan_covers_template_kinds_and_every_guide_topic() -> None:
    home: Path = Path(tempfile.mkdtemp(dir=TMP))
    labels: list[str] = [label for label, _ in ps.texts(home)]
    assert "template/AGENTS.md" in labels and "template/pm/README.md" in labels
    kinds: list[str] = sorted(p.name for p in (PKG / "template/kinds").glob("*.md"))
    assert [f"template/kinds/{k}" for k in kinds] == [
        x for x in labels if x.startswith("template/kinds/")
    ], labels
    guides: list[str] = [x for x in labels if x.startswith("rk guide ")]
    want: list[str] = [
        f"rk guide {t} --for {h}" for h in ("none", "codex", "opencode", "vibe")
        for t in guide.topics()
    ]
    assert sorted(guides) == sorted(want), (guides, want)  # no topic dropped
    assert "template/pm/living/GOALS.md" in labels, labels  # DB-240 m4
    assert "template/compact-instructions.md" in labels, labels
    assert not any("global-claude" in x for x in labels), labels


def test_scan_fails_on_a_planted_hit() -> None:
    pkg: Path = copy_pkg()
    core: Path = pkg / "template" / "AGENTS.md"
    lines: list[str] = core.read_text(encoding="utf-8").splitlines(keepends=True)
    lines.insert(3, "Ask the user via AskUserQuestion.\n")  # becomes line 4
    core.write_text("".join(lines), encoding="utf-8")
    guide: Path = pkg / "guides" / "waste.md"
    guide.write_text(
        guide.read_text(encoding="utf-8")
        + "\nRun /team for help.\n"
        + "<!-- rk:for claude-code -->\nOnly here: SendMessage.\n<!-- /rk:for -->\n",
        encoding="utf-8",
    )
    rc, out = run(pkg.parents[1] / "scripts" / "plainshell.py", "scan")
    assert rc == 1, out
    hits: list[str] = out.splitlines()
    assert "plain-shell scan: template/AGENTS.md:4: AskUserQuestion" in hits, out
    assert any(h.startswith("plain-shell scan: rk guide waste --for none:")
               and h.endswith(": /team") for h in hits), out
    assert any(h.startswith("plain-shell scan: rk guide waste --for codex:")
               and h.endswith(": /team") for h in hits), out  # G4
    assert any(h.startswith("plain-shell scan: rk guide waste --for opencode:")
               and h.endswith(": /team") for h in hits), out  # G4
    assert any(h.startswith("plain-shell scan: rk guide waste --for vibe:")
               and h.endswith(": /team") for h in hits), out  # G4, G5
    assert "SendMessage" not in out, out  # a claude-code part never prints for none
    assert len(hits) == 5, out
    # G5: a Codex or opencode name planted in a Vibe-only part hits for Vibe alone
    guide.write_text(
        guide.read_text(encoding="utf-8")
        + "<!-- rk:for vibe -->\nPlanted: apply_patch and sessionID.\n<!-- /rk:for -->\n"
        + "<!-- rk:for none -->\nOnly none: apply_patch.\n<!-- /rk:for -->\n",
        encoding="utf-8",
    )
    rc, out = run(pkg.parents[1] / "scripts" / "plainshell.py", "scan")
    vibe: list[str] = [h for h in out.splitlines() if "waste --for vibe:" in h]
    assert any(h.endswith(": apply_patch") for h in vibe), out
    assert any(h.endswith(": sessionID") for h in vibe), out
    assert not any("apply_patch" in h and "--for none" in h for h in out.splitlines())


# ---- gate part 1 -----------------------------------------------------------------


def test_scenario_passes_on_this_tree() -> None:
    rc, out = run(PLAIN, "scenario")
    assert rc == 0 and out.strip() == "plain-shell scenario (RK_HARNESS=none): ok", out


def test_scenario_fails_when_a_guard_is_enforced_under_none() -> None:
    pkg: Path = copy_pkg()
    f: Path = pkg / "adapters" / "none.json"
    data: dict[str, dict[str, dict[str, object]]] = json.loads(f.read_text())
    data["guards"]["delete"]["event"] = "pre-tool"
    f.write_text(json.dumps(data), encoding="utf-8")
    rc, out = run(pkg.parents[1] / "scripts" / "plainshell.py", "scenario")
    assert rc == 1 and "plain-shell scenario: rk caps: want 5 advisory" in out, out


# ---- gate part 3 -----------------------------------------------------------------


def test_size_holds_for_every_setup_and_names_the_one_over() -> None:
    rc, out = run(PLAIN, "size")
    assert rc == 0 and out.strip() == "plain-shell size: ok", out
    core: Path = copy_pkg() / "template" / "AGENTS.md"
    text: str = core.read_text(encoding="utf-8")
    pad: str = "x" * 24_576
    core.write_text(text.replace(
        "\n## Project appendix",
        f"\n<!-- rk:when integrator local -->\n{pad}\n<!-- /rk:when -->\n"
        "\n## Project appendix", 1), encoding="utf-8")
    rc, out = run(core.parents[3] / "scripts" / "plainshell.py", "size")
    lines: list[str] = out.splitlines()
    assert rc == 1 and len(lines) == 2, out  # full and light, no other setup
    for line, mode in zip(lines, ("full", "light")):
        assert line.startswith("plain-shell size: template/AGENTS.md for "
                               f"git=integrator mode={mode} pm=local is "), line
        assert line.endswith(" bytes, over 24576"), line


def test_usage() -> None:
    rc, out = run(PLAIN)
    assert rc == 2 and "usage: plainshell.py scan | scenario | size" in out, out
    rc, out = run(PLAIN, "scan", "extra")
    assert rc == 2, out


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
        except BaseException as e:  # SystemExit too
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
    rc: int = 1
    try:
        rc = main()
    finally:  # a green run removes its one folder, any other keeps it (DB-297)
        if rc:
            print(f"test folder kept: {TMP}")
        else:
            # Windows does not delete git's read-only object files
            shutil.rmtree(TMP, ignore_errors=stand.WINDOWS)
    sys.exit(rc)
