#!/usr/bin/env python3
"""Tests for guide.py (rk guide), the guide texts in guides/, the plugin's skill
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
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType

HERE: Path = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I drops it
import test_stand_in as stand  # noqa: E402

RK: Path = stand.SCRIPTS / "rk.py"
PKG: Path = stand.PKG
REPO: Path = stand.REPO
SKILLS: Path = stand.PLUGIN / "skills"
TMP: Path = Path(tempfile.mkdtemp(prefix="test_guide-"))
tempfile.tempdir = str(TMP)  # the folder of the opencode suite, loaded below, too
MODELS: re.Pattern[str] = re.compile(r"haiku|sonnet|opus|fable", re.I)


def _load_rk() -> ModuleType:
    spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk_main_t", RK)
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["rk_main_t"] = mod
    spec.loader.exec_module(mod)
    return mod


rkmod: ModuleType = _load_rk()
kit_files: ModuleType = importlib.import_module("research_kit.scripts.kit.files")
kit_tiers: ModuleType = importlib.import_module("research_kit.scripts.kit.tiers")
guide: ModuleType = importlib.import_module("research_kit.scripts.agents.guide")
caps: ModuleType = importlib.import_module("research_kit.scripts.harness")
base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
# the W9 denylist scan, one copy (spec W9, N4)
_plain: ModuleSpec | None = importlib.util.spec_from_file_location(
    "plainshell", stand.REPO / "scripts" / "plainshell.py"
)
assert _plain is not None and _plain.loader is not None
plain: ModuleType = importlib.util.module_from_spec(_plain)
_plain.loader.exec_module(plain)


def env(**extra: str) -> dict[str, str]:
    return stand.bare_env(**{
        "HOME": str(TMP), "XDG_CACHE_HOME": str(TMP / "c"),
        "RK_INDEX_DIR": str(TMP / "i"), **extra,
    })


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
    none and codex no denylist hit (G1, G4)."""
    topics: list[str] = guide.topics()
    assert {"setup", "sync", "close", "import", "ledger", "team", "brief", "architect",
            "compaction", "waste", "zotero", "browser", "harness"} <= set(topics), topics
    card: str = (guide.GUIDES / "browser.md").read_text(encoding="utf-8")
    assert len(card.splitlines()) <= 25, "a card: agents read it each time (DB-342)"
    for t in topics:
        for h in caps.known():
            rc, out, err = rk(["guide", t, "--for", h])
            where: str = f"{t} --for {h}"
            assert rc == 0 and out.strip(), (where, rc, err)
            assert len(out.encode("utf-8")) <= guide.LIMIT, (where, len(out.encode()))
            assert "{{" not in out, where
            assert not re.search(r"<!-- /?rk:for\b", out), where
            assert "CLAUDE_PLUGIN_ROOT" not in out, where
            if h != "claude-code":  # G1 and G4: none and codex name no Claude tool
                hits: list[str] = plain.scan_text(out)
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
    assert path == f"x {shlex.quote(base.shipped('waste.sh'))}\n", path


def test_render_refuses_a_broken_text() -> None:
    bad: dict[str, str] = {
        "unknown harness in a marker": (
            "<!-- rk:for no-such-tool -->\nx\n<!-- /rk:for -->\n"
        ),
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
        guide.render("x\n", "no-such-tool")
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

    shipped: Callable[[str], str] = base.shipped
    load: Callable[[str], dict[str, object]] = caps.load
    try:
        base.shipped = lost
        rc, out, err = run(["waste", "--for", "none"])
        assert rc == 1 and not out, (rc, out)
        want: str = "rk guide: {{PATH:waste.sh}}: the package ships no waste.sh\n"
        assert err == want, err
        base.shipped = shipped
        caps.load = broken
        rc, out, err = run(["team", "--for", "none"])
        assert rc == 1 and not out, (rc, out)
        assert err == "rk guide: adapters/none.json: Expecting property name\n", err
    finally:
        base.shipped = shipped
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


# ---- 0.3.3 W4: the Codex and plain-shell parts (G4, DB-235, DB-240) ---------------


def test_codex_parts_name_the_codex_way() -> None:
    setup: str = rk(["guide", "setup", "--for", "codex"])[1]
    for s in (
        "codex plugin marketplace add", "codex plugin add research-kit@research-kit",
        "/hooks", "Tier senior: codex, ", "list_agent_models", "GOALS.md",
    ):
        assert s in setup, s
    assert "CLAUDE.md" not in setup, "CLAUDE.md is written only under Claude Code"
    cc: str = rk(["guide", "setup", "--for", "claude-code"])[1]
    assert "CLAUDE.md" in cc and "/hooks" not in cc
    assert "\n\n\n" not in cc, "G3: no extra blank line in the claude-code render"
    team: str = rk(["guide", "team", "--for", "codex"])[1]
    assert "t_<n>_<name>" in team and "followup_task" in team
    assert "asked once" not in team, "Codex cannot ask (DB-240 m5)"
    assert "Codex cannot ask" in team
    assert team.count("message a teammate only while its") == 1, "step 4 part"
    assert "needs a new `crit1` spawn" in team and "`DONE <review path>`" in team
    assert "refused delete" in team  # the narrowed Refused calls part
    assert "asked once" in rk(["guide", "team", "--for", "claude-code"])[1]
    comp: str = rk(["guide", "compaction", "--for", "codex"])[1]
    assert "/compact" in comp and "Skill tool" not in comp
    for name in ("claude-code", "codex", "opencode", "vibe"):  # after Prepare (DB-292)
        text: str = rk(["guide", "compaction", "--for", name])[1]
        between: str = text.split("## Prepare")[1].split("## Resume")[0]
        assert "an agent's message is normal work" in between, name
        assert "give the user the compact line again" in between, name
        assert "a break or a new session is another case" in between, name
    assert "compare `rk recent` with the handoff file" in comp  # Resume on Codex
    assert "Instructions for this summary" not in comp
    assert "numbered options" in rk(["guide", "waste", "--for", "codex"])[1]
    for topic in ("zotero", "close", "sync"):
        out: str = rk(["guide", topic, "--for", "codex"])[1]
        assert "Claude Code" not in out and "`/rk" not in out, topic


# ---- 0.3.4 W4: the opencode parts (G4, R8, R12, D-485, DB-245, DB-253) -----------


def _codex_words() -> tuple[str, ...]:
    """The one Codex word list: test_opencode_hook builds it from codex.json (crit1
    m3); the guide-only words of 0.3.3 ride along."""
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        "test_opencode_hook_t", HERE / "test_opencode_hook.py"
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["test_opencode_hook_t"] = mod
    spec.loader.exec_module(mod)
    words: tuple[str, ...] = mod.CODEX_WORDS
    return words + ("numbered options", "t_<n>_<name>", "/hooks", "list_agent_models")


def test_opencode_parts_name_the_opencode_way() -> None:
    setup: str = rk(["guide", "setup", "--for", "opencode"])[1]
    for s in (
        "~/.config/opencode", "research-kit.js", "OPENCODE_DISABLE_CLAUDE_CODE 1",
        "--auto", "Tier senior: opencode, ", "GOALS.md", "the command, not rk's reason",
        "opencode service restart", "the terminal that started opencode", '"skills": [',
    ):
        assert s in setup, s
    team: str = rk(["guide", "team", "--for", "opencode"])[1]
    for s in ("with the description `T-<n> <name>`", "the same call with the worker's `sessionID`",
              "--auto", "the subagent runs on the session's model",
              "`DONE <review path>`, which reaches you as a background result",
              "ends with `BLOCKED <file path>`", "follow up by `sessionID`",
              "a closed task is denied: new work needs a new task",
              "a delete line rk cannot read", "a line mixing a denied and a prompt ask",
              "`automation_create`", "every ask of a worker",
              "`opencode run`", "each worker's `DONE` or `BLOCKED` arrives",
              "(no such line: skip this)"):
        assert s in team, s
    assert "asked once" not in team and "Codex cannot ask" not in team
    assert "a line rk cannot read" not in team and "idle notice" not in team
    assert "background-result" not in team and "needs a new spawn" not in team
    comp: str = rk(["guide", "compaction", "--for", "opencode"])[1]
    assert "/compact" in comp and "Skill tool" not in comp
    assert "with words after it" in comp and "Instructions for this summary" not in comp
    waste: str = rk(["guide", "waste", "--for", "opencode"])[1]
    assert "approval prompt" in waste and "--auto" in waste
    assert "no prompt is possible (`opencode run`)" in waste, "M6"
    # M5, DB-265: each session's id and export line come from rk stage-sessions
    assert "rk stage-sessions S-<n>" in rk(["guide", "close", "--for", "opencode"])[1]
    assert "<provider>/<model>" in setup and "opencode/<model>" not in setup, "M8"
    for topic, word in (("zotero", "Zotero MCP tools opencode shows"),
                        ("close", "opencode session export"),
                        ("sync", "opencode plugin update")):
        assert word in rk(["guide", topic, "--for", "opencode"])[1], topic


def test_close_says_what_no_record_means() -> None:  # T-516: only there a search runs
    for tool in ("claude-code", "codex", "opencode", "vibe"):
        close: str = rk(["guide", "close", "--for", tool])[1]
        assert '"no record" row (nothing recorded)' in close, tool
        assert ("nothing found" in close) == (tool == "claude-code"), tool


def test_opencode_renders_name_no_codex_mechanism() -> None:  # G4, R8
    words: tuple[str, ...] = _codex_words()
    for t in guide.topics():
        out: str = rk(["guide", t, "--for", "opencode"])[1]
        assert len(out.encode("utf-8")) <= guide.LIMIT, (t, len(out.encode("utf-8")))
        found: list[str] = [w for w in words if w in out]
        assert not found, (t, found)
        assert not re.search(r"\b(?:Claude|Codex)\b", out), t
    # opencode parts replace text: the codex team render is not larger than at 0.3.3
    codex: str = rk(["guide", "team", "--for", "codex"])[1]
    assert len(codex.encode("utf-8")) <= 19_917, len(codex.encode("utf-8"))


# ---- 0.3.5 W7, W8, W9: the Vibe parts (G5, DB-260) --------------------------------

VIBE_ASK: str = (
    "Vibe hooks cannot ask: the user runs this line in their own terminal."  # K5
)
ROSTER: dict[str, tuple[str, str, str]] = {  # spec W7: file -> (model id, thinking)
    "rk-expert.toml": ("zai-glm-5-3", "max", "xhigh"),
    "rk-senior.toml": ("deepseek-v4-1-flash-1017", "max", "xhigh"),
    "rk-junior.toml": ("deepseek-v4-1-flash-1017", "high", "high"),
}
TIER_FILE: dict[str, str] = {  # role -> agent file (spec W7 table, D-517)
    "architect": "rk-expert.toml", "expert": "rk-expert.toml",
    "critic": "rk-expert.toml", "senior": "rk-senior.toml", "junior": "rk-junior.toml",
}


def _flat(text: str) -> str:
    return " ".join(text.split())  # the guides are hard-wrapped


def test_vibe_parts_name_the_vibe_way() -> None:
    setup: str = _flat(rk(["guide", "setup", "--for", "vibe"])[1])
    for s in (
        "mkdir -p ~/.vibe/plugins",
        "ln -sfn <absolute path of the clone>/adapters/plugin ~/.vibe/plugins/research-kit",
        "research-kit <version>: session start block loaded", "--auto-approve",
        "`verbs (vibe): ...`", "may show only once the first message is sent",
        "the user adds the three files", "only when the user asks you to",
        "rk's refusals still hold", "keeps the plugin files it started with",
        "~/.local/bin/rk", "no vibe tier line for <role>", "GOALS.md",
    ):
        assert s in setup, s
    assert "CLAUDE.md" not in setup, "CLAUDE.md is written only under Claude Code"
    team: str = _flat(rk(["guide", "team", "--for", "vibe"])[1])
    for s in (
        "agents.spawn", "agents.send_message", "/root/<name>", "config_name",
        "no vibe tier line for <role>: the worker runs on the session's model",
        "another model family", "`rk-senior`", "`DONE <review path>`",
        "reaches you by itself", "a closed task is denied: new work needs a new task",
        VIBE_ASK, "git reset --hard", "git stash drop", "git checkout <path>",
        "git checkout -f", "git restore", "git switch -f",
        "overwrite uncommitted changes", "delete line rk cannot read is refused too",
        "every ask of a worker", "BLOCKED <file path>", "git worktree remove",
        "git branch -d", "`rk teardown --run`", "every ask of rk is a refusal there",
    ):
        assert s in team, s
    assert "Denied outright" not in team, "on Vibe every ask is a refusal"
    assert "asked once" not in team and "Codex cannot ask" not in team
    assert "idle notice" not in team and "sessionID" not in team
    comp: str = _flat(rk(["guide", "compaction", "--for", "vibe"])[1])
    for s in ("`/compact`", "compact_context", "`extra_instructions`",
              "never on your own initiative", "no hook runs at a compact",
              "at the user's next message",
              "cannot tell whether a compact was automatic",
              "starts with a summary before that (a compact in the middle of a turn), "
              "run `rk session-start --mode post` at once"):
        assert s in comp, s
    assert "Skill tool" not in comp and "Instructions for this summary" not in comp
    waste: str = _flat(rk(["guide", "waste", "--for", "vibe"])[1])
    assert "cannot ask" in waste and "--auto-approve" in waste
    assert "the lead asks the user first" in waste
    close: str = _flat(rk(["guide", "close", "--for", "vibe"])[1])
    # DB-265: the records name the folders; the guide names no path pattern
    assert "copies the listed folders whole" in close and "~/.vibe" not in close
    for h in caps.known():  # 0.3.8 A3: the plan's last line names the yes, per harness
        step9: str = _flat(rk(["guide", "close", "--for", h])[1])
        assert "whose yes as the plan's last line says" in step9, h
        assert "asked once" not in step9 and "cannot ask" not in step9, h
    waste_cc: str = _flat(rk(["guide", "waste", "--for", "claude-code"])[1])
    assert 'git checkout -- "$f"' in waste_cc and "after a `cd` it cannot follow" in waste_cc
    for topic, word in (("zotero", "Zotero MCP tools Vibe shows"),
                        ("sync", "Vibe plugin update")):
        assert word in _flat(rk(["guide", topic, "--for", "vibe"])[1]), topic


def test_vibe_renders_name_no_other_mechanism() -> None:  # G5
    for t in guide.topics():
        out: str = rk(["guide", t, "--for", "vibe"])[1]
        assert len(out.encode("utf-8")) <= guide.LIMIT, (t, len(out.encode("utf-8")))
        hits: list[str] = plain.scan_text(out, "vibe")
        assert not hits, (t, hits)
        assert not re.search(r"\b(?:Claude|Codex)\b", out), t
        assert "CLAUDE_PLUGIN_ROOT" not in out and "{{" not in out, t
    # the common text of every harness names no other tool's token rule (G5)
    for t in ("compaction", "ledger", "brief"):
        assert "an opencode id" in _flat(rk(["guide", t, "--for", "opencode"])[1]), t
        assert "an opencode id" not in _flat(rk(["guide", t, "--for", "vibe"])[1]), t


def test_compaction_asks_nobody_to_compact_in_claude_code() -> None:  # T-696, D-728
    """Claude Code compacts by itself: its guide orders no typed line and no check
    after a compact in the background; the other tools' guides say nothing of it."""
    comp: str = _flat(rk(["guide", "compaction", "--for", "claude-code"])[1])
    assert "nobody has to type `/compact`" in comp
    assert "An automatic compact has started" not in comp
    assert "Not after a compact in the background" in comp.split("## Resume")[1]
    assert "never the lead's handoff file" in comp  # a helper, DB-347
    for h in ("codex", "opencode", "vibe", "none"):
        other: str = _flat(rk(["guide", "compaction", "--for", h])[1])
        assert "nobody has to type" not in other, h
        assert "compact in the background" not in other, h


def test_setup_shows_the_vibe_roster() -> None:  # W7, D-517
    out: str = rk(["guide", "setup", "--for", "vibe"])[1]
    parts: list[str] = re.split(r"(?m)^`~/\.vibe/agents/(rk-[a-z]+\.toml)`:\n", out)
    files: dict[str, str] = {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}
    assert sorted(files) == sorted(ROSTER), sorted(files)
    for name, (model, think, _) in ROSTER.items():
        body: str = files[name]
        assert 'agent_type = "subagent"' in body and "description = " in body, name
        assert re.search(rf'(?m)^    active_model = "{model}"$', body), name
        assert re.search(r'(?m)^    instructions = ".+"$', body), name
        assert re.search(
            rf'(?m)^    \[\[models\]\]\n    alias = "{model}"\n'
            rf'    thinking = "{think}"$', body), name
    lines: list[str] = [
        x.strip() for x in out.splitlines() if re.match(r"    Tier [a-z]+: ", x)
    ]  # not the form line `Tier <role>: ...`
    assert len(lines) == 5, lines
    app: str = "Mode: full\nGit policy: user commits\n" + "\n".join(lines) + "\n"
    for role, fname in TIER_FILE.items():
        got, warn = kit_tiers.tier_of(app, role, "vibe")
        assert warn == "", (role, warn)
        assert got == ("vibe", fname[:-5], ROSTER[fname][2]), (role, got)
    flat: str = _flat(out)
    for s in ("an example of 2026-12-15", "an unknown model id makes the spawn fail",
              "rk writes nothing into `~/.vibe`", "from the next session on",
              "ask the user once", "`xhigh` stands for `max`"):
        assert s in flat, s


def test_denied_git_lines_are_listed_for_opencode_and_vibe() -> None:  # DB-260
    for h in ("opencode", "vibe"):
        team: str = _flat(rk(["guide", "team", "--for", h])[1])
        for s in ("git checkout <path>", "git checkout -f", "git restore",
                  "git switch -f", "overwrite uncommitted changes"):
            assert s in team, (h, s)
    waste: str = _flat(rk(["guide", "waste", "--for", "claude-code"])[1])
    assert "does not catch git checkout" not in waste, "DB-260 closed that gap"
    assert "git checkout" in waste and "git restore" in waste


def test_skill_descriptions_name_no_slash_command() -> None:  # DB-258
    for name in ("research-kit", "team"):
        text: str = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
        m: re.Match[str] | None = re.search(r"(?m)^description: (.+)$", text)
        assert m is not None, name
        desc: str = m.group(1)
        assert "/rk-" not in desc and "/team" not in desc, (name, desc)
        assert "/rk" not in desc and len(desc) > 80, (name, desc)


def test_install_and_dev_docs_name_vibe_and_three_manifests() -> None:  # W8
    install: str = (REPO / "guide" / "install.md").read_text(encoding="utf-8")
    assert install.count("Optional: `opencode service set env") == 1, "doubled"
    for s in ("In Mistral Vibe (3.2.3 or later)", "mkdir -p ~/.vibe/plugins",
              "--auto-approve", "~/.local/bin/rk"):
        assert s in install, s
    # a relative link points nowhere and Vibe says nothing: the absolute path, in the
    # three places that give the line (and for the opencode link, which is the same)
    abs_: str = "<absolute path of the clone>"
    setups: str = "".join(
        _flat(rk(["guide", "setup", "--for", h])[1]) for h in ("vibe", "opencode"))
    readme_text: str = (REPO / "README.md").read_text(encoding="utf-8")
    for where, text in (("install.md", install), ("README.md", readme_text),
                        ("setup", setups)):
        assert f"ln -sfn {abs_}/adapters/plugin ~/.vibe/plugins/research-kit" in text, where
        assert "without it Vibe does not read `AGENTS.md`" in _flat(text), where
        assert f"ln -s {abs_}/adapters/plugin/opencode/research-kit.js" in text, where
        assert "ln -s <clone>" not in text, where
    # T-571: the check stands once, in the guide; the README links to its section
    assert ("If neither that line nor a `[research-kit]` notice about `rk` shows "
            "there, the plugin is not loaded: check the link") in _flat(install)
    assert "(guide/install.md#mistral-vibe)" in readme_text
    dev: str = (REPO / "guide" / "development.md").read_text(encoding="utf-8")
    flat: str = _flat(dev)
    assert "all three manifests" in flat and "`vibe.json`" in flat, flat
    assert "adapters/plugin/plugin.json" in flat, "the root manifest is named"
    assert "ai.mistral.vibe/hooks.toml" in flat
    assert "`command -v rk`" in flat and "the hooks" in flat, "the hooks only"
    assert "both manifests" not in flat and "and both `adapters" not in flat
    readme: str = _flat((REPO / "README.md").read_text(encoding="utf-8"))
    assert "Claude Code, Codex, opencode and Mistral Vibe" in readme
    assert "~/.vibe/plugins/research-kit" in readme


def test_template_line_32_holds_without_an_expert_tier_line() -> None:  # DB-245
    tpl: Path = PKG / "template" / "AGENTS.md"
    text: str = tpl.read_text(encoding="utf-8")
    line: str = next(x for x in text.splitlines() if x.startswith("- **Teamlead**"))
    assert "expert tier line for this tool (no such line: skip this)" in line, line
    assert "this tool's expert tier line" not in line and "Tier " not in line, line
    for setup, written in kit_files.core_variants().items():
        assert line in written.splitlines(), setup
        n: int = len(written.encode("utf-8"))
        assert n <= 24_576, (setup, n)


def test_no_text_lets_an_agent_install() -> None:
    """Core 6: agents never install, not after a yes either. Before each install
    command in a guide or template stands that the user runs it."""
    command: re.Pattern[str] = re.compile(
        r"`(?:uv (?:sync|add|pip|tool (?:install|upgrade))|pipx? install|npm (?:ci|install))")
    by_user: re.Pattern[str] = re.compile(
        r"\busers?\b (?:to |first )*(?:runs?|installs?|updates?)\b")
    for wrong in ("ask the user for a yes, then run ", "ask the user, then the lead runs "):
        assert not by_user.search(wrong), wrong
    hits: int = 0
    for f in sorted([*(PKG / "guides").glob("*.md"), *(PKG / "template").rglob("*.md")]):
        text: str = _flat(f.read_text(encoding="utf-8"))
        for m in command.finditer(text):
            hits += 1
            before: str = text[max(0, m.start() - 80):m.start()]
            assert by_user.search(before), (f.name, before + m.group())
    assert hits >= 3, hits  # brief, setup, sync


def test_development_guide_names_a_dev_rk_under_codex_and_opencode() -> None:  # DB-253
    text: str = (REPO / "guide" / "development.md").read_text(encoding="utf-8")
    for s in ("login-shell", "uv tool install", "RK_BIN", "opencode service restart"):
        assert s in text, s


def test_none_setup_tells_parallel_shells_to_set_a_session_id() -> None:  # DB-235
    assert "RK_SESSION_ID" in rk(["guide", "setup", "--for", "none"])[1]
    assert "RK_SESSION_ID" not in rk(["guide", "setup", "--for", "claude-code"])[1]
    assert "asked once" not in rk(["guide", "team", "--for", "none"])[1]  # DB-240 m5


def test_harness_table_shows_only_its_own_column_off_claude_code() -> None:
    for h in ("codex", "none", "opencode", "vibe"):
        out: str = rk(["guide", "harness", "--for", h])[1]
        others: list[str] = [k for k in caps.known() if k != h]
        assert not any(f"| {k} " in out or f" {k} |" in out for k in others), (h, out)
        assert f"| {h} |" in out, (h, out)
    cc: str = rk(["guide", "harness", "--for", "claude-code"])[1]
    assert all(f" {k} " in cc for k in caps.known()), cc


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
    path: str = base.shipped("waste.sh")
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
        assert f"python3 -I {shlex.quote(base.shipped('preflight.py'))}" in text, h
    assert Path(base.shipped("preflight.py")).is_file()


def test_shipped_scripts_are_named_package_data() -> None:
    """Each {{PATH:<name>}} of the guides is a file in tools/ and named in pyproject's
    package-data by itself."""
    names: set[str] = {
        m for f in guide.GUIDES.glob("*.md")
        for m in re.findall(r"\{\{PATH:([^}]+)\}\}", f.read_text(encoding="utf-8"))
    }
    assert names == {"waste.sh", "preflight.py"}, names
    text: str = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    for n in names:
        assert (PKG / "tools" / n).is_file(), n
        assert f'"tools/{n}"' in text, n
    assert '"guides/*.md"' in text and '"research_kit.scripts"' in text


# ---- skill stubs ----------------------------------------------------------------


# the former slash command files, and what each one's skill runs
ENTRIES: dict[str, str] = {
    "rk": "rk guide menu", "rk-init": "rk guide setup",
    "rk-add-kind": "rk guide setup", "rk-upgrade": "rk guide setup",
    "rk-sync": "rk guide sync", "rk-close": "rk guide close",
    "rk-migrate": "rk guide migrate",  # new in 0.3.9, never a command file
    "rk-doctor": "rk doctor", "rk-viewer": "rk guide viewer",
    "s-comp": "rk guide compaction",
}
USER_ONLY: tuple[str, ...] = ("rk-close", "rk-init", "rk-upgrade", "rk-viewer")
ASKED: str = "Only when the user asks"


def _skill(name: str) -> tuple[dict[str, str], str]:
    """(frontmatter, body) of a skill file: one `key: value` per line."""
    text: str = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    m: re.Match[str] | None = re.fullmatch(
        r"---\n((?:[a-z-]+: \S.*\n)+)---\n\n(.+)", text, re.DOTALL)
    assert m is not None, name
    head: dict[str, str] = dict(
        x.split(": ", 1) for x in m.group(1).splitlines())
    return head, m.group(2)


def _skill_names() -> list[str]:
    return sorted(p.name for p in SKILLS.iterdir() if p.is_dir())


def test_skill_stubs_point_at_existing_topics() -> None:
    """W5: each skill is a stub: frontmatter, `rk guide <topic>` lines naming existing
    topics, and the install line for an rk without `rk guide` (m10)."""
    names: list[str] = _skill_names()
    assert set(names) >= {
        "research-kit", "team", "surviving-compaction", "waste", "zotero"
    }, names
    for name in names:
        text: str = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
        assert len(text.encode("utf-8")) <= 1500, (name, len(text.encode()))
        named: list[str] = re.findall(r"`rk guide ([a-z][a-z0-9-]*)", text)
        assert named or name == "rk-doctor", name
        missing: list[str] = [t for t in named if t not in guide.topics()]
        assert not missing, (name, missing)
        assert 'ask the user to run "uv tool install' in text, name  # never the agent
        assert "CLAUDE_PLUGIN_ROOT" not in text, name
        assert not named or (  # an older rk has rk guide, but not every topic
            "(no `rk guide`, or it does not know this topic)" in text
        ), name
    leftovers: list[str] = sorted(
        f.relative_to(SKILLS).as_posix() for f in SKILLS.rglob("*")
        if f.is_file() and f.name != "SKILL.md"
    )  # the scripts and texts moved into the package; the switch file stays
    assert leftovers == [f"{n}/agents/openai.yaml" for n in USER_ONLY], leftovers
    agent: str = (REPO / "adapters/plugin/agents/zotero-worker.md").read_text()
    assert "`rk guide zotero`" in agent and "CLAUDE_PLUGIN_ROOT" not in agent


def test_every_skill_is_complete_and_neutral() -> None:  # DB-288
    """What all four tools load: the name is the folder's (opencode goes by the
    folder, the others by the name), the description is plain YAML within Vibe's
    1,024 characters, and no text names one tool's mechanism."""
    for name in _skill_names():
        head, body = _skill(name)
        assert head["name"] == name and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)
        desc: str = head["description"]
        assert len(desc) <= 1024 and ": " not in desc and " #" not in desc, name
        assert set(head) <= {
            "name", "description", "argument-hint", "disable-model-invocation"
        }, (name, head)
        text: str = f"{desc}\n{body}"
        assert not plain.scan_text(text, "vibe"), (name, plain.scan_text(text, "vibe"))
        assert not re.search(r"\b(?:Claude|Codex|Vibe)\b", body), name
        assert "$ARGUMENTS" not in text and text.isascii(), name


def test_every_former_command_has_its_skill() -> None:  # DB-288
    for name, runs in ENTRIES.items():
        head, body = _skill(name)
        assert f"`{runs}`" in body, (name, runs)
        assert len(head["description"]) <= 100, (name, "every session pays for it")
        # the words after the name reach each tool's session in another way
        assert "after this skill's name" in body, name
        assert re.search(r"(?i)\bnone\b", body), (name, "without words")
        assert re.fullmatch(r'"\[.+\]"', head["argument-hint"]), name
    head, body = _skill("rk-sync")  # every option the sync guide's first step has
    for opt in ("--write", "--git user|orchestrator|integrator", "--pm local|tracked"):
        assert opt in body and opt in head["argument-hint"], opt


def test_skills_that_only_the_user_starts() -> None:  # DB-288
    """The switch of each tool: the frontmatter key (Claude Code, opencode, Vibe) and
    agents/openai.yaml (Codex). `rk` never has it: a user's own /rk alias file has
    the model start that skill."""
    on: list[str] = []
    for name in _skill_names():
        head, _ = _skill(name)
        switch: Path = SKILLS / name / "agents" / "openai.yaml"
        if name not in USER_ONLY:
            assert "disable-model-invocation" not in head, name
            continue
        on.append(name)
        assert head["disable-model-invocation"] == "true", name
        assert head["description"].startswith(ASKED), name
        assert switch.read_text(encoding="utf-8") == (
            "policy:\n  allow_implicit_invocation: false\n"), name
    assert on == list(USER_ONLY), on


def test_viewer_guide_in_every_tool() -> None:  # DB-288, A6
    start: dict[str, tuple[str, ...]] = {
        "claude-code": ("`run_in_background: true`", "TaskStop"),
        "codex": ("`exec_command`", "`tty: true`", "`require_escalated`",
                  "`write_stdin`", "inside it the answer is always `no viewer runs`"),
        "opencode": ("`background: true`", 'echo "viewer pid $$"; exec rk ui',
                     "`exec` runs no shell function", "`ps -p <pid> -o command=`",
                     "kill <pid>"),
        "vibe": ("`process.start`", "`process.stop`"),
        "none": ("Ctrl-C",),
    }
    assert set(start) == set(caps.known()), "a new tool needs its own way to start it"
    for h, words in start.items():
        flat: str = _flat(rk(["guide", "viewer", "--for", h])[1])
        for s in (*words, "127.0.0.1 only", "no login", "never writes the ledger",
                  "in single quotes", "must be a plain number", "as data",
                  "a leading `~` written out as the home folder",
                  "rk ui --status", "`stop`", "in their own terminal",
                  "Never kill a process by port or by name",
                  "Only when the user asks"):
            assert s in flat, (h, s)


def test_migrate_guide_in_every_tool() -> None:  # T-566
    """What keeps an old record safe stands in the guide of every tool, and each `rk`
    command it names exists."""
    _, usage, _ = rk(["--help"])
    known: set[str] = set(re.findall(r"\{([a-z,-]+)\}", usage)[0].split(","))
    for h in caps.known():
        first: str = rk(["guide", "migrate", "--for", h])[1]
        agents: str = rk(["guide", "migrate-agents", "--for", h])[1]
        assert max(len(first.encode()), len(agents.encode())) <= 14_000, h
        assert "`rk guide migrate-agents`" in first and "`rk guide migrate`" in agents, h
        out: str = first + agents
        flat: str = _flat(out)
        # the user wants no word on cost in it
        assert not re.search(r"\b(tokens?|costs?|dear(est)?|cheap(er)?|expensive)\b", flat), h
        for s in (
            "each only with the user's yes", "Nothing is guessed", "0.3.9 or later",
            "no copy directly into `pm/`", "They may stop after any part",
            "nothing was written",
            "git revert --no-edit -m 1", "are committed first. Else the branch lacks them",
            "guard refuses a commit of the ledger alone", "git cannot tell: sort by hand",
            "these three can never be changed later",
            "never guess a task from a date or a file", "no mass rewriting",
            "Never edit `pm/ledger.jsonl` by hand",
            # the two ways and the way back
            "each one ends in `--repo <wt>`", "or it writes into the project's own ledger",
            "stop and show it to the user", "Never check out the whole project",
            "lines and checksums are equal", "after the user's yes, in the project's",
            "After a later line never run it",
            "Every entry made since the backup is lost",
            "without a `TASK:` or `DELIVERABLE:` line",
        ):
            assert s in flat, (h, s)
        # a team only on a yes (D-683), and no such question where there are no agents
        team: bool = "**A team?** Only when the picked parts take more than three" in flat
        assert team == ("Only on a yes: `rk guide team`" in flat) == (h != "none"), h
        # the two greps it gives print the whole question and the whole set-up
        setup: list[str] = rk(["guide", "setup", "--for", h])[1].splitlines()
        for words, last, n in (("search model:", "in the question.", 10),
                               ("Search model yes", "upgrade keeps the extra.", 5)):
            assert f'rk guide setup | grep -A {n} "{words}"' in flat, (h, words)
            at: int = next(i for i, x in enumerate(setup) if words in x)
            assert last in "\n".join(setup[at:at + n + 1]), (h, words)
        # both briefs carry the common end: --repo, refused commands, cut entries
        assert "Every rk call except `rk guide` ends in `--repo <wt>`" in out, h
        assert len(re.findall(r"<end>\n *```", out)) == 2, h
        for s in ("report its exact line and leave it",
                  "Never judge an entry you saw only in part",
                  "In doubt `stays`", "An event is what both call one",
                  "`rk guide ledger`, \"Sorting old decisions\""):
            assert s in flat, (h, s)
        # the rules of the sorting stand in one place, the ledger guide
        rules: str = _flat(rk(["guide", "ledger", "--for", h])[1])
        for s in ("The first list wins over the second",
                  "in doubt, when old ones are sorted (a new one is then an event)",
                  "`rk guide migrate-agents`, part 3"):
            assert s in rules, (h, s)
            assert s not in flat, (h, s)
        named: set[str] = set(re.findall(r"(?:`|xargs )rk ([a-z][a-z-]*)", out))
        assert named and named <= known, (h, named - known)
        assert ("`/rk-migrate`" in out) == (h == "claude-code"), h


def test_menu_guide_in_every_tool() -> None:  # DB-288
    alias: str = (
        "Invoke the Skill tool with skill `research-kit:rk` and args: $ARGUMENTS")
    for h in caps.known():
        out: str = rk(["guide", "menu", "--for", h])[1]
        for s in ("init", "add-kind", "upgrade", "sync", "close", "prepare", "resume",
                  "doctor", "viewer", "migrate"):
            assert f"`{s}`" in out, (h, s)
        for t in ("setup", "sync", "migrate", "close", "compaction", "viewer"):
            assert f"`rk guide {t}`" in out, (h, t)
        assert "(hide it when `Mode: light` and no stage is open)" in out, h
        for s in (alias, "~/.claude/commands/rk.md", ".rk-alias-declined"):
            assert (s in out) == (h == "claude-code"), (h, s)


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
