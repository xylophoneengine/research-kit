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
def _load_rk() -> ModuleType:
    spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk_main_t", RK)
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["rk_main_t"] = mod
    spec.loader.exec_module(mod)
    return mod


rkmod: ModuleType = _load_rk()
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
            if t == "ledger":  # a session with a clash searches for these words
                (part,) = [x for x in out.split("\n## ") if x.startswith("Two comp")]
                for word in ("merge", "pull", "same number", "renumbered"):
                    assert word in part, (where, word)
            if t == "harness":
                assert all(f"| {v} |" in out for v in guide.constants.VERBS), where
            if h != "claude-code":  # G1 and G4: none and codex name no Claude tool
                hits: list[str] = plain.scan_text(out)
                assert not hits, (where, hits)


# ---- I2: the renderer -----------------------------------------------------------


# ---- I2: the command ------------------------------------------------------------


# ---- 0.3.3 W4: the Codex and plain-shell parts (G4, DB-235, DB-240) ---------------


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


# ---- 0.3.5 W7, W8, W9: the Vibe parts (G5, DB-260) --------------------------------

VIBE_ASK: str = (
    "Vibe hooks cannot ask: the user runs this line in their own terminal."  # K5
)
def _flat(text: str) -> str:
    return " ".join(text.split())  # the guides are hard-wrapped


# ---- R8: one copy of the verb forms; the team guide names no model --------------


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


# ---- skill stubs ----------------------------------------------------------------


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


def test_migrate_guide_in_every_tool() -> None:  # T-566
    """What keeps an old record safe stands in the guide of every tool, and each `rk`
    command it names exists."""
    _, usage, _ = rk(["--help"])
    known: set[str] = set(re.findall(r"^[a-z ]{8}([a-z][a-z-]*) {2,}", usage, re.M))
    for h in caps.known():
        first: str = rk(["guide", "migrate", "--for", h])[1]
        agents: str = rk(["guide", "migrate-agents", "--for", h])[1]
        links: str = rk(["guide", "migrate-links", "--for", h])[1]
        assert "`rk guide migrate-agents`" in first and "`rk guide migrate`" in agents, h
        assert "`rk guide migrate-links`" in first and "`rk guide migrate`" in links, h
        out: str = first + agents + links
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
        # all five briefs carry the common end: --repo, refused commands, cut entries
        for page in (agents, links):
            assert "Every rk call except `rk guide` ends in `--repo <wt>`" in page, h
        assert len(re.findall(r"<end>\n *```", out)) == 5, h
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
