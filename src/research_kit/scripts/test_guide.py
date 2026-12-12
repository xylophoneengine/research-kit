#!/usr/bin/env python3
"""Tests for guide.py (rk guide), the guide texts in guides/, the Claude Code skill
stubs and the one waste.sh path (0.3.2 W5; arch4 R7, R8, R13, I2).
Run: python3 -I test_guide.py (PASS/FAIL per test).

Every process that runs rk gets a clean environment: no RK_HARNESS, no
CLAUDE_CODE_SESSION_ID, no RK_SESSION_ID, HOME and the cache folders in a temp dir."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import shlex
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType

HERE: Path = Path(__file__).resolve().parent
RK: Path = HERE / "rk.py"
PKG: Path = HERE.parent
REPO: Path = HERE.parents[2]
SKILLS: Path = REPO / "adapters" / "claude-code" / "skills"
TMP: Path = Path(tempfile.mkdtemp(prefix="test_guide-"))
# the plain-shell denylist of spec W9 (provisional here until the W9 scan exists):
# Claude Code tool names, the mcp__ prefix, plugin skill names, slash commands as
# tokens, the plugin-root variable and the hook event name
DENY: re.Pattern[str] = re.compile(
    r"AskUserQuestion|SendMessage|ListAgents|TaskStop|TaskCreate|TeamCreate"
    r"|subagent_type|Agent tool|Skill tool|mcp__|superpowers:|CLAUDE_PLUGIN_ROOT"
    r"|SessionStart|research-kit(-lit)?:[a-z]"
    r"|(^|[^A-Za-z0-9_./<>-])/(team|rk-[a-z-]+)\b",
    re.M,
)
MODELS: re.Pattern[str] = re.compile(r"haiku|sonnet|opus|fable", re.I)


def _load_rk() -> ModuleType:
    spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk_main_t", RK)
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["rk_main_t"] = mod
    spec.loader.exec_module(mod)
    return mod


rkmod: ModuleType = _load_rk()
guide: ModuleType = rkmod._load_sibling("rk_guide", "guide.py")
caps: ModuleType = rkmod._load_sibling("rk_caps", "caps.py")
hook: ModuleType = rkmod._load_sibling("rk_hook", "hook.py")


def env(**extra: str) -> dict[str, str]:
    e: dict[str, str] = {
        "PATH": "/usr/bin:/bin", "HOME": str(TMP), "XDG_CACHE_HOME": str(TMP / "c"),
        "RK_INDEX_DIR": str(TMP / "i"),
    }
    e.update(extra)
    return e


def rk(args: list[str], stdin: str = "", **extra: str) -> tuple[int, str, str]:
    p: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(RK), *args], cwd=TMP, env=env(**extra),
        input=stdin, capture_output=True, text=True, timeout=60, check=False,
    )
    return p.returncode, p.stdout, p.stderr


def _forms(harness: str) -> dict[str, dict[str, str]]:
    verbs: object = caps.load(harness)["verbs"]
    assert isinstance(verbs, dict)
    return verbs


# ---- R7: every topic, every harness ---------------------------------------------


def test_every_topic_prints_for_every_harness() -> None:
    """R7: at most 20,000 bytes, no {{, no marker line, no CLAUDE_PLUGIN_ROOT; under
    none no denylist hit (G1)."""
    topics: list[str] = guide.topics()
    assert {"setup", "sync", "close", "import", "ledger", "team", "brief", "architect",
            "compaction", "waste", "zotero", "harness"} <= set(topics), topics
    for t in topics:
        for h in caps.known():
            rc, out, err = rk(["guide", t, "--for", h])
            where: str = f"{t} --for {h}"
            assert rc == 0 and out.strip(), (where, rc, err)
            assert len(out.encode("utf-8")) <= guide.LIMIT, (where, len(out.encode()))
            assert "{{" not in out, where
            assert not guide.MARK_RE.search(out), where
            assert "CLAUDE_PLUGIN_ROOT" not in out, where
            if h == caps.FALLBACK:
                hits: list[str] = [m.group(0) for m in DENY.finditer(out)]
                assert not hits, (where, hits)


def test_every_guide_file_renders_in_process() -> None:
    """Each guides/*.md file is a valid I2 text for every known harness (a broken
    marker or an unknown placeholder fails here with its line)."""
    files: list[Path] = sorted(guide.GUIDES.glob("*.md"))
    assert files
    for f in files:
        assert guide.TOPIC_RE.fullmatch(f.stem), f.name
        for h in caps.known():
            guide.render(f.read_text(encoding="utf-8"), h)


# ---- I2: the renderer -----------------------------------------------------------


def test_render_selects_parts_and_fills_placeholders() -> None:
    text: str = (
        "all {{ASK}}\n"
        "<!-- rk:for claude-code -->\n"
        "cc only\n"
        "<!-- /rk:for -->\n"
        "<!-- rk:for none -->\n"
        "shell only\n"
        "<!-- /rk:for -->\n"
        "<!-- rk:for claude-code none -->\n"
        "both {{WAIT}}\n"
        "<!-- /rk:for -->\n"
        "tail\n"
    )
    for h in ("claude-code", "none"):
        f: dict[str, dict[str, str]] = _forms(h)
        out: str = guide.render(text, h)
        assert out.startswith(f"all {f['ASK']['form']}\n"), out
        assert ("cc only" in out) == (h == "claude-code"), out
        assert ("shell only" in out) == (h == "none"), out
        assert f"both {f['WAIT']['form']}\n" in out and out.endswith("tail\n"), out
        assert "rk:for" not in out, out
    path: str = guide.render("x {{PATH:waste.sh}}\n", "none")
    assert path == f"x {shlex.quote(hook.shipped('waste.sh'))}\n", path


def test_render_refuses_a_broken_text() -> None:
    bad: dict[str, str] = {
        "unknown harness in a marker": "<!-- rk:for codex -->\nx\n<!-- /rk:for -->\n",
        "unclosed part": "<!-- rk:for none -->\nx\n",
        "nested part": "<!-- rk:for none -->\n<!-- rk:for none -->\n<!-- /rk:for -->\n",
        "stray close": "x\n<!-- /rk:for -->\n",
        "marker not alone": "  <!-- rk:for none -->\nx\n<!-- /rk:for -->\n",
        "unknown placeholder": "x {{FOO}}\n",
        "a script not shipped": "x {{PATH:nope.sh}}\n",
    }
    for name, text in bad.items():
        try:
            guide.render(text, "none")
        except ValueError:
            continue
        raise AssertionError(f"{name}: rendered")
    try:
        guide.render("x\n", "codex")
    except ValueError:
        pass
    else:
        raise AssertionError("an unknown harness argument rendered")


# ---- I2: the command ------------------------------------------------------------


def test_cli_lists_and_refuses() -> None:
    rc, out, _ = rk(["guide"])
    assert rc == 0, out
    for t in guide.topics():
        assert re.search(rf"(?m)^  {re.escape(t)} ", out), (t, out)
    rc, out, _ = rk(["guide", "nope"])
    assert rc == 2 and "unknown topic" in out and "  setup " in out, out
    rc, out, err = rk(["guide", "setup", "--for", "zz"])
    assert rc == 2 and not out, out
    assert all(h in err for h in caps.known()), err
    rc, _, err = rk(["guide", "team", "roster"])  # no section argument (I2)
    assert rc == 2, err
    rc, out, _ = rk(["--help"])
    assert rc == 0 and "rk guide" in out, out


def test_cli_broken_install_is_one_line() -> None:
    """crit14 m5: a script the package lost or a broken capability file gives one
    stderr line and exit 1, no traceback (guide.main in-process)."""
    def run(argv: list[str]) -> tuple[int, str, str]:
        out: io.StringIO = io.StringIO()
        err: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc: int = guide.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def lost(name: str) -> str:
        return str(TMP / "lost" / name)

    def broken(harness: str) -> dict[str, object]:
        raise ValueError(f"adapters/{harness}.json: Expecting property name")

    shipped: Callable[[str], str] = hook.shipped
    load: Callable[[str], dict[str, object]] = caps.load
    try:
        hook.shipped = lost
        rc, out, err = run(["waste", "--for", "none"])
        assert rc == 1 and not out, (rc, out)
        want: str = "rk guide: {{PATH:waste.sh}}: the package ships no waste.sh\n"
        assert err == want, err
        hook.shipped = shipped
        caps.load = broken
        rc, out, err = run(["team", "--for", "none"])
        assert rc == 1 and not out, (rc, out)
        assert err == "rk guide: adapters/none.json: Expecting property name\n", err
    finally:
        hook.shipped = shipped
        caps.load = load


def test_cli_detects_the_harness() -> None:
    """Without --for the detected harness picks the parts (caps.detect)."""
    marker: str = "PreToolUse hook"  # the waste guide's claude-code part
    rc, cc, _ = rk(["guide", "waste"], CLAUDE_CODE_SESSION_ID="s1")
    assert rc == 0 and marker in cc, cc
    rc, plain, _ = rk(["guide", "waste"])
    assert rc == 0 and marker not in plain, plain
    rc, named, _ = rk(
        ["guide", "waste"], RK_HARNESS="none", CLAUDE_CODE_SESSION_ID="s1"
    )
    assert rc == 0 and named == plain


# ---- R8: one copy of the verb forms; the team guide names no model --------------


def test_harness_topic_is_the_capability_files() -> None:
    rc, out, _ = rk(["guide", "harness", "--for", "claude-code"])
    assert rc == 0, out
    for h in caps.known():
        for v, ent in _forms(h).items():
            assert ent["form"].replace("|", "\\|") in out, (h, v)
            assert f"`{ent['short']}`" in out, (h, v)
    rc, out, _ = rk(["guide", "harness", "--for", "none"])
    assert rc == 0, out
    for ent in _forms("none").values():
        assert ent["form"] in out
    assert "claude-code" not in out, out  # G1: a plain shell names no other tool


def test_team_guides_name_no_model() -> None:
    for t in ("team", "brief", "architect"):
        for h in caps.known():
            _, out, _ = rk(["guide", t, "--for", h])
            assert not MODELS.findall(out), (t, h, MODELS.findall(out))


# ---- R13: one waste.sh path -----------------------------------------------------


def test_deny_text_and_guide_name_one_waste_path() -> None:
    path: str = hook.shipped("waste.sh")
    assert Path(path).is_file() and path == str(PKG.joinpath("tools", "waste.sh")), path
    named: str = f"bash {shlex.quote(path)} <who>"
    data: str = json.dumps({"tool_name": "Bash", "tool_input": {"command": "rm x"}})
    rc, out, err = rk(["hook", "pre-tool"], stdin=data)
    assert rc == 0, (out, err)
    why: str = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
    assert f"(bash {shlex.quote(path)} <who> " in why, why
    for h in caps.known():
        _, text, _ = rk(["guide", "waste", "--for", h])
        assert named in text, (h, text[:400])
        _, text, _ = rk(["guide", "zotero", "--for", h])
        assert f"python3 -I {shlex.quote(hook.shipped('preflight.py'))}" in text, h
    assert Path(hook.shipped("preflight.py")).is_file()


def test_shipped_scripts_are_named_package_data() -> None:
    """Each {{PATH:<name>}} of the guides is a file in tools/ and named in pyproject's
    package-data by itself, so the tests beside it never ship."""
    names: set[str] = {
        m for f in guide.GUIDES.glob("*.md")
        for m in re.findall(r"\{\{PATH:([^}]+)\}\}", f.read_text(encoding="utf-8"))
    }
    assert names == {"waste.sh", "preflight.py"}, names
    text: str = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    for n in names:
        assert (PKG / "tools" / n).is_file(), n
        assert f'"tools/{n}"' in text, n
    assert '"guides/*.md"' in text and "research_kit.scripts.guide" in text


# ---- skill stubs ----------------------------------------------------------------


def test_skill_stubs_point_at_existing_topics() -> None:
    """W5: each skill is a stub: frontmatter, `rk guide <topic>` lines naming existing
    topics, and the install line for an rk without `rk guide` (m10)."""
    stubs: list[Path] = sorted(SKILLS.glob("*/SKILL.md"))
    assert {p.parent.name for p in stubs} >= {
        "research-kit", "team", "surviving-compaction", "waste", "zotero"
    }, stubs
    for p in stubs:
        text: str = p.read_text(encoding="utf-8")
        assert len(text.encode("utf-8")) <= 1500, (p, len(text.encode()))
        assert re.match(r"---\nname: [a-z-]+\ndescription: .+\n---\n", text), p
        named: list[str] = re.findall(r"`rk guide ([a-z][a-z0-9-]*)", text)
        assert named, p
        missing: list[str] = [t for t in named if t not in guide.topics()]
        assert not missing, (p, missing)
        assert "uv tool install" in text and "CLAUDE_PLUGIN_ROOT" not in text, p
    leftovers: list[str] = sorted(
        str(f.relative_to(SKILLS)) for f in SKILLS.rglob("*")
        if f.is_file() and f.name != "SKILL.md"
    )
    assert not leftovers, leftovers  # the scripts and texts moved into the package
    agent: str = (REPO / "adapters/claude-code/agents/zotero-worker.md").read_text()
    assert "`rk guide zotero`" in agent and "CLAUDE_PLUGIN_ROOT" not in agent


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
        except BaseException as e:  # SystemExit from argparse too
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
