#!/usr/bin/env python3
"""Replay suite for `rk hook` under opencode (0.3.4 W7). Run: python3 -I
test_opencode_hook.py (PASS/FAIL per test).

The fixture test_opencode_fixtures-2.5.1.jsonl is the one contract of the opencode
plugin and of `rk hook`. Per record: the recorded opencode 2.5.1 hook object (`hook`),
what `ctx.session.get` returns for a child (`session`, else null), the launcher event
the plugin calls (`event`, null = none) and the stdin it must hand the launcher
(`stdin`, null when `event` is null). The stdin follows from (`event`, `hook`,
`session`); the start decision itself (the `start` and `prompt` rows carry the same
hook object) is the plugin task's contract, not a row here. The plugin's node test
builds each `stdin` and compares the serialized text; later tests of this suite feed
each `stdin` through `oc()` to `rk hook <event>`. No opencode runs.

The `hook` objects are recorded ones (spike runs r1-r5, notes/recon/
opencode-fixtures-2.5.1.jsonl; the second run's log, notes/recon/
opencode-measure-2-events_2026-12-14.jsonl), ids and paths made neutral; the
recorder's `info` and `keys` are dropped, the `system` and `messages` of pre-compact
emptied, the long prompt text is cut as recorded. One record is composed:
`permission-shell-echo` has the recorded shape of measure-2 log :33, ids of shell-echo.

Placeholders, in string values only: `{ses<n>}`, `{msg<n>}`, `{call<n>}` -> `<kind>_`
and <n> as 26 digits (resolved at load, the same rule in the JS test); `{cwd}` -> the
test's folder (resolved per call of `rec`).

Reuses the helpers of test_codex_hook.py (`cx`). Each run gets a clean environment and
the variables an opencode started from a Claude Code or Codex shell inherits
(OC_INHERITED). `oc` sweeps every output for words of another harness (D3)."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any

HERE: Path = Path(__file__).resolve().parent
FIXTURE: Path = HERE / "test_opencode_fixtures-2.5.1.jsonl"


def _load_codex() -> ModuleType:
    """test_codex_hook.py as a module (its helpers are the replay suite's)."""
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        "test_codex_hook", HERE / "test_codex_hook.py"
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["test_codex_hook"] = mod
    spec.loader.exec_module(mod)
    return mod


cx: ModuleType = _load_codex()
base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
hook_files: ModuleType = importlib.import_module(
    "research_kit.scripts.hook.guard.calls"
)
hook_compact: ModuleType = importlib.import_module("research_kit.scripts.hook.compact")
hook_shell: ModuleType = importlib.import_module(
    "research_kit.scripts.hook.guard.shell"
)
team: ModuleType = importlib.import_module("research_kit.scripts.hook.guard.team")
plainshell: ModuleType = cx.load(
    "plainshell_t", str(cx.stand.REPO / "scripts" / "plainshell.py")
)
caps: ModuleType = cx.load("caps_t", "harness.py")
hook_const: ModuleType = importlib.import_module("research_kit.scripts.hook.constants")


def _recorded_id(m: re.Match[str]) -> str:
    """A recorded id made neutral ({ses3}, {msg7}, {call9}): `ses_` + 26 digits."""
    return f"{m[1]}_{int(m[2]):026d}"


def parse(raw: str) -> dict[str, dict[str, Any]]:
    """The records of fixture text `raw`, by name, placeholders resolved but `{cwd}`."""
    return {
        r["name"]: r for r in map(json.loads, re.sub(
            r"\{(ses|msg|call)([0-9]+)\}", _recorded_id, raw).splitlines())
    }


FIXTURES: dict[str, dict[str, Any]] = parse(FIXTURE.read_text(encoding="utf-8"))
NAMES: tuple[str, ...] = (
    "start", "prompt", "shell-echo", "edit-notes", "write-new", "skill", "read-dir",
    "question", "subagent-spawn", "subagent-followup", "subagent-model",
    "child-prompt", "child-shell", "execute", "codemode-worktree-list",
    "pre-compact", "post-compact", "permission-shell-echo",
)


def _inherited_repo() -> str:
    """A ledger repo of its own (not the test's), in a folder the sweep refuses by name
    (`inherited-repo`); its ledger holds a marker row, so an output that names it
    shows the hook read this project, and `oc` asserts no file of it changes."""
    r: Path = cx.ledger_repo().rename(cx.TMP / "inherited-repo")
    with (r / "pm" / "ledger.jsonl").open("a", encoding="utf-8") as f:
        f.write(cx.event(2, "T-2", "task", "INHERITED-REPO") + "\n")
    return str(r)


def _inherited_claude_config() -> str:
    """A CLAUDE_CONFIG_DIR whose installed_plugins.json names the 7.7.7 kit."""
    kit: Path = cx.TMP / "kit777"
    conf: Path = cx.TMP / "claudeconf" / "plugins" / "installed_plugins.json"
    conf.parent.mkdir(parents=True)
    conf.write_text(json.dumps({"version": 2, "plugins": {"research-kit@rk": [{
        "scope": "user", "installPath": str(kit), "version": "7.7.7",
    }]}}), encoding="utf-8")
    return str(cx.TMP / "claudeconf")


# the stale id of D5: every short token of it (`ses_QZXQ`) holds the marker QZX
STALE: str = "ses_" + "QZX" * 8 + "QZ"
# what an opencode started from a Claude Code or Codex shell, or restarted from an
# opencode shell, inherits (Review Focus 1, D5, B1): the roots name a kit of 7.7.7
OC_INHERITED: dict[str, str] = {
    **cx.INHERITED,
    "CODEX_THREAD_ID": "codex-parent",
    "CLAUDE_PROJECT_DIR": _inherited_repo(),
    "OPENCODE_SESSION_ID": STALE,
    "CLAUDE_PLUGIN_ROOT": str(cx.kit_copy(cx.TMP / "kit777", "7.7.7")),
    "PLUGIN_ROOT": str(cx.TMP / "kit777"),
    "CLAUDE_CONFIG_DIR": _inherited_claude_config(),
}
# checkout and temp paths are cut from a text before the sweep (a folder name must not
# fail it)
CUT: tuple[str, ...] = tuple(sorted({
    p for d in (cx.ROOT, cx.TMP, Path(tempfile.gettempdir()))
    for p in (str(d), str(d.resolve()))
}, key=len, reverse=True))


def _codex_words() -> tuple[str, ...]:
    """The Codex mechanisms of codex.json: each verb's short and the snake_case tool
    names of its form, plus apply_patch. DONE is left out: `report-file` is every
    harness's short."""
    verbs: dict[str, dict[str, str]] = json.loads(
        (cx.ROOT / "src" / "research_kit" / "adapters" / "codex.json").read_text(
            encoding="utf-8"))["verbs"]
    words: set[str] = {"apply_patch"}
    for verb, v in verbs.items():
        if verb != "DONE":
            words.add(v["short"])
            words.update(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", v["form"]))
    return tuple(sorted(words))


# opencode's verb line (I6): a word it uses is no foreign word
OPENCODE_VERBS: str = caps.verb_line("opencode")
assert OPENCODE_VERBS, "caps.verb_line('opencode') is empty"


def _claude_words() -> tuple[str, ...]:
    """The Claude Code mechanisms of claude-code.json: each verb's short that has an
    inner capital or a hyphen (a bare `Agent` is left to plainshell's `Agent tool`),
    the CamelCase tool names of its forms, `Monitor` and the hook event names; a word
    opencode's verb line uses is left out."""
    verbs: dict[str, dict[str, str]] = json.loads(
        (cx.ROOT / "src" / "research_kit" / "adapters" / "claude-code.json").read_text(
            encoding="utf-8"))["verbs"]
    words: set[str] = {"Monitor", "PreToolUse", "PostToolUse", "UserPromptSubmit",
                       "PreCompact", "SessionStart", "hookSpecificOutput"}
    for v in verbs.values():
        if re.search(r"[a-z][A-Z]|-", v["short"]):
            words.add(v["short"])
        words.update(re.findall(r"\b[A-Z][a-z]+(?:[A-Z][a-z]+)+\b", v["form"]))
    return tuple(sorted(w for w in words if w not in OPENCODE_VERBS))


CODEX_WORDS: tuple[str, ...] = _codex_words()
CLAUDE_WORDS: tuple[str, ...] = _claude_words()
FOREIGN_CI: re.Pattern[str] = re.compile(r"(?i)\b(?:claude|codex)\b")
FOREIGN_CS: re.Pattern[str] = re.compile(
    r"\bBash\b|\b(?:Edit|Write|Read|Grep|Glob)[ \t]+tool\b|CLAUDE[._A-Z]"
    r"|(?<![\w-])(?:" + "|".join(
        map(re.escape, CODEX_WORDS + CLAUDE_WORDS)) + r")(?![\w-])")
SLASH_PLUGIN: re.Pattern[str] = re.compile(r"(?:^|[^A-Za-z0-9_./<>-])/plugin\b", re.M)
# a text must not name the inherited kit (version, folder), the inherited repo (marker
# row, folder) or the stale session id
LEAKS: tuple[str, ...] = ("7.7.7", "kit777", "INHERITED-REPO", "inherited-repo", "QZX")


@contextlib.contextmanager
def env(**kv: str | None) -> Iterator[None]:
    """os.environ with `kv` set (None = unset), restored afterwards."""
    old: dict[str, str | None] = {k: os.environ.get(k) for k in kv}
    try:
        for k, v in kv.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _fill_cwd(v: object, cwd: str) -> object:
    """`v` with `{cwd}` replaced in every string (a new object, key order kept)."""
    if isinstance(v, str):
        return v.replace("{cwd}", cwd)
    if isinstance(v, list):
        return [_fill_cwd(x, cwd) for x in v]
    if isinstance(v, dict):
        return {k: _fill_cwd(x, cwd) for k, x in v.items()}
    return v


def rec(name: str, cwd: Path) -> dict[str, Any]:
    """The stdin of record `name`, `{cwd}` filled in (a fresh copy)."""
    stdin: dict[str, Any] | None = FIXTURES[name]["stdin"]
    assert stdin is not None, f"{name}: the plugin must not call the launcher"
    out: Any = _fill_cwd(stdin, str(cwd))
    return out


def texts(out: str) -> list[str]:
    """What a model or user gets of a hook output: plain stdout, or the strings of the
    JSON's permissionDecisionReason, additionalContext and systemMessage; never the
    envelope (its hookEventName may be `SessionStart`, a denylist token)."""
    if not out.strip():
        return []
    if not out.lstrip().startswith("{"):
        return [out]
    d: dict[str, Any] = json.loads(out)
    hso: dict[str, Any] = d.get("hookSpecificOutput") or {}
    found: list[Any] = [
        hso.get("permissionDecisionReason"), hso.get("additionalContext"),
        d.get("systemMessage"),
    ]
    return [t for t in found if isinstance(t, str)]


def sweep(out: str) -> None:
    """D3: no text of `out` names another harness's mechanism or the inherited
    environment (kit, repo)."""
    for text in texts(out):
        for p in CUT:
            text = text.replace(p, "<path>")
        for pat in (FOREIGN_CI, FOREIGN_CS):
            m: re.Match[str] | None = pat.search(text)
            assert m is None, f"foreign word {m and m[0]!r} in {text!r}"
        hits: list[str] = plainshell.scan_text(text)
        assert hits == [], f"plain-shell scan {hits} in {text!r}"
        assert SLASH_PLUGIN.search(text) is None, f"/plugin in {text!r}"
        for leak in LEAKS:
            assert leak not in text, f"the inherited {leak} leaked into {text!r}"


def snapshot(root: Path) -> dict[str, tuple[int, str]]:
    """Relative path -> (size, sha1) of every file under `root` but `.git`."""
    found: dict[str, tuple[int, str]] = {}
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x != ".git"]
        for f in files:
            p: Path = Path(d) / f
            data: bytes = p.read_bytes()
            found[str(p.relative_to(root))] = (
                len(data), hashlib.sha1(data).hexdigest())
    return found


def oc(event: str, stdin: dict[str, Any], **extra: str) -> str:
    """stdout of `rk hook <event>` under RK_HARNESS=opencode with the inherited
    variables of OC_INHERITED (and `extra` over them), run in stdin["cwd"]; asserts
    exit 0, that no file of the inherited repo changed (the hook read the project of
    stdin `cwd`, not the inherited one) and the sweep of every text it returns."""
    repo: Path = Path(OC_INHERITED["CLAUDE_PROJECT_DIR"])
    before: dict[str, tuple[int, str]] = snapshot(repo)
    out: str = cx.hook(event, stdin, "opencode", **{**OC_INHERITED, **extra})
    after: dict[str, tuple[int, str]] = snapshot(repo)
    changed: list[str] = sorted(
        k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    assert not changed, f"{event} changed the inherited repo: {changed}"
    sweep(out)
    return out


# ---- tests ---------------------------------------------------------------------

KIND: dict[str | None, str] = {  # the hook each event is built from
    "pre-tool": "tool.execute.before", "start": "session.prompt",
    "prompt": "session.prompt", None: "session.prompt",
    "pre-compact": "session.compaction",
    "post-compact": "event.session.compaction.ended",
}
TAIL: dict[str, list[str]] = {  # D2: the order the plugin serializes
    "pre-tool": ["tool_name", "tool_input", "codemode"],
    "start": ["source"], "post-compact": ["source", "trigger"], "prompt": ["prompt"],
    "pre-compact": [],
}
FIXED: dict[str, dict[str, str]] = {  # the stdin fields no recording gives
    "pre-tool": {"hook_event_name": "PreToolUse"},
    "start": {"hook_event_name": "SessionStart", "source": "startup"},
    "prompt": {"hook_event_name": "UserPromptSubmit"},
    "pre-compact": {"hook_event_name": "PreCompact"},
    "post-compact": {"hook_event_name": "SessionStart", "source": "compact",
                     "trigger": "manual"},
}


def test_fixture_is_neutral_and_complete() -> None:
    raw: str = FIXTURE.read_text(encoding="utf-8")
    for bad in ("/Users/", "/private/", "/var/", "/tmp/", "/HOME", "/REPO"):
        assert bad not in raw, bad
    # a recorded id of any shape stays a placeholder; the one neutral event id
    assert re.findall(r"\b(?:ses|msg|call|evt)_\w+", raw) == ["evt_fixture"]
    fx: dict[str, dict[str, Any]] = parse(raw)
    assert sorted(fx) == sorted(NAMES), sorted(fx)
    assert len(raw.splitlines()) == len(NAMES)
    assert all(re.fullmatch(r"[a-z0-9-]+", n) for n in NAMES), NAMES
    assert re.search(r"\{(?:ses|msg|call)[0-9]+\}", json.dumps(fx)) is None
    parents: set[str] = {
        r["hook"]["input"]["sessionID"] for r in fx.values()
        if r["hook"]["kind"] != "event.session.compaction.ended" and not r["session"]
    }
    for name, r in fx.items():
        assert list(r) == ["name", "event", "hook", "session", "stdin"], name
        if r["hook"]["kind"] == "permission.evaluate":  # the plugin's ask path: no
            # launcher call; the source names one recorded call of the same session
            pe: dict[str, Any] = r["hook"]["input"]
            assert (r["event"], r["session"], r["stdin"]) == (None, None, None), name
            assert [(p["hook"]["input"]["sessionID"], p["hook"]["input"]["messageID"])
                    for p in fx.values() if p["event"] == "pre-tool"
                    and p["hook"]["input"]["id"] == pe["source"]["id"]] == [
                (pe["sessionID"], pe["source"]["messageID"])], name
            continue
        assert r["hook"]["kind"] == KIND[r["event"]], name
        assert "info" not in r["hook"]["input"], name
        if r["session"]:  # a child: the session of ctx.session.get names its parent
            assert r["session"]["parentID"] in parents, name
            assert r["session"]["parentID"] != r["hook"]["input"]["sessionID"], name
        if r["event"] is None:
            assert r["stdin"] is None and r["session"], name
            continue
        order: list[str] = ["hook_event_name", "session_id", "cwd"]
        order += ["agent_id", "agent_type", "parent_session_id"] if r["session"] else []
        assert list(r["stdin"]) == order + TAIL[r["event"]], name
        s: dict[str, Any] = r["stdin"]
        i: dict[str, Any] = r["hook"]["input"]
        assert s["cwd"] == "{cwd}", name
        assert {k: s[k] for k in FIXED[r["event"]]} == FIXED[r["event"]], name
        if r["event"] == "pre-tool":
            assert (s["tool_name"], s["session_id"]) == (
                i["tool"], i["sessionID"]), name
            # serialized: the JS test compares text, so key order counts (D2)
            assert json.dumps(s["tool_input"]) == json.dumps(i["input"]), name
            assert s["codemode"] is i["codemode"] and isinstance(
                s["codemode"], bool), name
        elif r["event"] == "post-compact":
            assert s["session_id"] == i["data"]["sessionID"], name
            assert i["location"]["directory"] == "{cwd}", name
        else:
            assert s["session_id"] == i["sessionID"], name
        if r["event"] == "prompt":
            assert s["prompt"] == i["prompt"]["text"], name
        if r["session"]:  # a child's call: agent_id = session_id, agent_type = agent
            assert s["agent_id"] == s["session_id"], name
            assert s["agent_type"] == r["session"]["agent"] == i["agent"], name
            assert s["parent_session_id"] == r["session"]["parentID"], name  # DB-265
    assert fx["start"]["hook"] == fx["prompt"]["hook"]  # the plugin decides start
    assert fx["child-shell"]["session"]  # a child's call, as the plan's Step 2
    assert fx["child-shell"]["stdin"]["agent_id"] == fx["child-shell"]["hook"][
        "input"]["sessionID"]
    # the follow-up names the recorded child
    assert fx["subagent-followup"]["stdin"]["tool_input"]["sessionID"] == fx[
        "child-shell"]["hook"]["input"]["sessionID"]
    assert "model" in fx["subagent-model"]["stdin"]["tool_input"]
    assert fx["codemode-worktree-list"]["stdin"]["codemode"] is True
    assert fx["start"]["stdin"]["session_id"] == "ses_" + "0" * 25 + "1"
    d: dict[str, Any] = rec("child-shell", Path("/x y"))  # `{cwd}` fills per call
    assert d["cwd"] == str(Path("/x y"))
    assert list(d) == list(FIXTURES["child-shell"]["stdin"])
    assert FIXTURES["child-shell"]["stdin"]["cwd"] == "{cwd}"  # a copy is filled


def test_sweep_and_inherited_env_helpers() -> None:
    """The helpers later tasks build on: the sweep can fail, OC_INHERITED is set."""
    clean: str = json.dumps({"hookSpecificOutput": {
        "hookEventName": "SessionStart", "additionalContext": "Run rk guide setup.",
    }})
    sweep(clean)
    sweep(f"started in {cx.ROOT} and {cx.TMP}\n")
    repo: Path = cx.ledger_repo()
    codex_banner: str = cx.hook("start", cx.rec("start", repo))  # the real Codex text
    assert "verbs (codex)" in codex_banner, codex_banner
    bad_texts: list[str] = [
        "run Claude now", "ask CLAUDE", "ask Codex", "ask codex", "use the Skill tool",
        "load research-kit:rk", "type /plugin install", "kit 7.7.7",
        "see CLAUDE.md", "set CLAUDE_PROJECT_DIR", "edit ~/.claude/settings.json",
        "a Bash call keeps no shell state", "apply_patch the file",
        "use spawn_agent", "then send_message", "then followup_task",
        "wait_agent now", "list_agents lists", "call request_user_input",
        "ASK=numbered-options", f"kit in {OC_INHERITED['PLUGIN_ROOT']}/x",
        "repo INHERITED-REPO", f"handoffs in {OC_INHERITED['CLAUDE_PROJECT_DIR']}/pm",
        f"session {STALE[:8]}", f"token {STALE}", "the AskUserQuestion tool",
        "to SendMessage", "WAIT=background-watch", "a Monitor on it", "the Edit tool",
        "the Read tool", "PreToolUse hook", "UserPromptSubmit", codex_banner,
    ]
    for bad in bad_texts:
        for out in (bad, json.dumps({"hookSpecificOutput": {
                "permissionDecision": "deny", "permissionDecisionReason": bad}})):
            try:
                sweep(out)
            except AssertionError:
                continue
            raise AssertionError(f"the sweep let through {bad!r}")
    assert {"spawn_agent", "send_message", "followup_task", "list_agents",
            "wait_agent", "request_user_input", "apply_patch"} <= set(CODEX_WORDS)
    sweep(OPENCODE_VERBS)  # opencode's own verb line is clean
    snap: Path = cx.TMP / "snap"
    (snap / ".git").mkdir(parents=True)
    before: dict[str, tuple[int, str]] = snapshot(snap)
    (snap / ".git" / "index").write_text("x", encoding="utf-8")
    assert snapshot(snap) == before  # .git is not read
    (snap / "a.txt").write_text("x", encoding="utf-8")
    assert snapshot(snap) != before  # a new file shows
    assert OC_INHERITED["OPENCODE_SESSION_ID"] == STALE
    assert OC_INHERITED["CODEX_THREAD_ID"] == "codex-parent"
    inherited: Path = Path(OC_INHERITED["CLAUDE_PROJECT_DIR"])
    assert inherited != Path(cx.INHERITED["CLAUDE_PROJECT_DIR"])
    assert "INHERITED-REPO" in (inherited / "pm" / "ledger.jsonl").read_text(
        encoding="utf-8")
    for k in ("CLAUDE_PLUGIN_ROOT", "PLUGIN_ROOT"):
        m: dict[str, Any] = json.loads(
            (Path(OC_INHERITED[k]) / ".claude-plugin" / "plugin.json").read_text(
                encoding="utf-8"))
        assert m["version"] == "7.7.7", k
    conf: dict[str, Any] = json.loads((
        Path(OC_INHERITED["CLAUDE_CONFIG_DIR"]) / "plugins" / "installed_plugins.json"
    ).read_text(encoding="utf-8"))
    assert conf["plugins"]["research-kit@rk"][0]["version"] == "7.7.7"


def test_launcher_without_rk_refuses_edits_and_shell_lines() -> None:  # D-537
    """opencode's launcher call with no rk anywhere: an edit and a shell line that is
    no plain read are denied with the install line, a plain read and a read pass."""
    r: Path = cx.ledger_repo()
    none: dict[str, str] = {"RK_BIN": "", "HOME": str(cx.TMP / "nohome")}
    for tool, inp, want in (
        ("edit", {"path": "README.md", "oldString": "a", "newString": "b"}, "deny"),
        ("shell", {"command": "rm notes.txt"}, "deny"),
        ("shell", {"command": "git status"}, "none"),
        ("read", {"filePath": "pm/ledger.jsonl"}, "none"),
    ):
        p: subprocess.CompletedProcess[str] = subprocess.run(
            [cx.BASH, str(cx.PLUGIN / "hooks" / "rk-hook.sh"), "pre-tool"],
            cwd=str(r), input=json.dumps(oc_tool(r, tool, inp)),
            env=cx.base_env(RK_HARNESS="opencode", **none),
            capture_output=True, text=True, timeout=60, check=False,
        )
        assert p.returncode == 0 and cx.decision(p.stdout) == want, (tool, p.stdout)
        if want == "deny":
            # D-555: the install line, then the way to turn the plugin off, then rk's tail
            why: str = cx.reason(p.stdout)
            head, _, tail = hook_const.INSTALL.partition(" Until then")
            assert head in why and why.endswith(" Until then" + tail), p.stdout
            assert "turn research-kit off: delete the link ~/.config/opencode/plugins" in why


# ---- T3: harness reader, opencode texts, project and session token -------------


def autos(r: Path) -> set[Path]:
    """The state files (auto-*.md) in r's compact folder."""
    d: Path = cx.compact_dir(r)
    return set(d.glob("auto-*.md")) if d.exists() else set()


def token(r: Path, sid: str) -> str:
    """`rk token` of session `sid` in `r`, from a plain shell."""
    tok: str = cx.run_rk(["token"], r, RK_SESSION_ID=sid).stdout.strip()
    assert tok, f"rk token printed nothing for {sid}"
    return tok


def handoff_file(r: Path, tok: str) -> Path:
    """A handoff file of token `tok`, dated today, in r's compact folder."""
    d: Path = cx.compact_dir(r)
    d.mkdir(parents=True, exist_ok=True)
    f: Path = d / f"handoff-{time.strftime('%Y-%m-%d')}-{tok}.md"
    f.write_text("# handoff\n", encoding="utf-8")
    return f


def test_start_and_compaction_under_opencode() -> None:
    r: Path = cx.ledger_repo()
    start: dict[str, Any] = rec("start", r)
    handoff_file(r, token(r, start["session_id"]))  # this session's (0.3.3 ruling F2)
    out: str = oc("start", start)
    assert "verbs (opencode): ASK=question SPAWN=subagent" in out, out
    assert "a shell call keeps no shell state" in out, out  # rk off PATH: the banner
    before: set[Path] = autos(r)
    pre: str = oc("pre-compact", rec("pre-compact", r))
    assert len(autos(r) - before) == 1
    assert pre == "", pre  # C8: opencode's summary ignores added lines; state file only
    post: str = oc("post-compact", rec("post-compact", r))
    assert post.startswith("[surviving-compaction]"), post  # no "# " (row 14)
    assert "Instructions for this summary" not in post, post
    assert "rk guide compaction" in post and "Skill tool" not in post, post
    assert "written by this compact's pre-compact hook" in post, post
    assert "This compact was automatic" not in post, post
    # opencode names it at the end of the compact, not before it (its event's `reason`)
    post = oc("post-compact", {**rec("post-compact", r), "trigger": "auto"})
    assert "This compact was automatic" in post, post
    said: str = oc("prompt", {**rec("prompt", r), "prompt": "get ready for compact"})
    assert said.startswith("[surviving-compaction]"), said
    assert "Prepare steps of rk guide compaction" in said and "Skill tool" not in said


def test_inherited_env_changes_nothing_for_start_and_snapshot() -> None:  # RF 1
    other: Path = cx.ledger_repo()
    bare: Path = Path(tempfile.mkdtemp(dir=cx.TMP))
    assert oc("start", rec("start", bare), CLAUDE_PROJECT_DIR=str(other)) == ""
    assert cx.hook("start", rec("start", bare), "claude-code",
                   CLAUDE_PROJECT_DIR=str(other)) != ""  # control
    r: Path = cx.ledger_repo()
    p: subprocess.CompletedProcess[str] = cx.run_rk(
        ["handoff", "snapshot"], r, RK_HARNESS="", OPENCODE_SESSION_ID="ses_x",
        CLAUDE_PROJECT_DIR=str(other))  # an opencode shell (row 15)
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert Path(p.stdout.strip()).parent.resolve() == cx.compact_dir(r).resolve()


def test_version_line_and_kit_notice_under_opencode() -> None:
    r: Path = cx.ledger_repo()
    old: Path = cx.kit_copy(Path(tempfile.mkdtemp(dir=cx.TMP)), "0.0.1")
    out: str = oc("start", rec("start", r), RK_PLUGIN_ROOT=str(old))
    assert "the plugin is 0.0.1 but rk is" in out and "rk guide setup" in out, out
    assert "/plugin" not in out, out
    cc: str = cx.hook("start", rec("start", r), "claude-code",
                      CLAUDE_PLUGIN_ROOT=str(old), CLAUDE_PROJECT_DIR=str(r))
    assert "the plugin is 0.0.1 but rk is" in cc and "/plugin" in cc, cc  # control
    # Claude Code's plugin state names an installed 9.9.9 beside the inherited root
    # (CLAUDE_CONFIG_DIR, which OC_INHERITED sets, wins over HOME/.claude)
    conf: Path = cx.TMP / "conf999"
    (conf / "plugins").mkdir(parents=True)
    (conf / "plugins" / "installed_plugins.json").write_text(json.dumps({
        "version": 2, "plugins": {"research-kit@rk": [{
            "scope": "user", "installPath": str(cx.TMP / "kit999"),
            "version": "9.9.9",
        }]},
    }), encoding="utf-8")
    out = oc("prompt", rec("prompt", r), CLAUDE_CONFIG_DIR=str(conf))
    assert "9.9.9" not in out, out
    cc = cx.hook("prompt", rec("prompt", r), "claude-code", CLAUDE_CONFIG_DIR=str(
        conf), CLAUDE_PLUGIN_ROOT=OC_INHERITED["CLAUDE_PLUGIN_ROOT"],
        XDG_CACHE_HOME=str(cx.TMP / "c-oc-kit"))
    assert "9.9.9" in cc, cc  # control: the same state under Claude Code


def test_opencode_texts_name_no_other_tool() -> None:  # DB-251, slow_rk; in-process
    with env(RK_HARNESS="opencode"):
        t: str = base._guarded_text("ledger", "rk")
        assert t.endswith("the fix is by hand, outside the agent, so ask the user."
                          + base.SCRATCH_COPY) and "Claude" not in t, t
        slow: str = base.slow_rk()
        assert "opencode service restart" in slow and "Claude" not in slow, slow
    with env(RK_HARNESS="codex"):
        t = base._guarded_text("ledger", "rk")
        assert "outside the agent: ask the user first (numbered options)." in t, t
        assert "Claude" not in t, t
    with env(RK_HARNESS="claude-code"):
        assert "the fix is by hand outside Claude, so ask the user." in (
            base._guarded_text("ledger", "rk"))  # G3
    for h, banner in (("opencode", "a shell call keeps no shell state; start each "
                       'shell call that uses "rk"'),
                      ("codex", "a Bash call keeps no shell state"),
                      ("claude-code", "a Bash call keeps no shell state")):
        buf: io.StringIO = io.StringIO()
        with env(RK_HARNESS=h), contextlib.redirect_stdout(buf):
            hook_compact._rk_lines(str(cx.TMP / "nowhere" / "rk"))  # rk off PATH
        assert banner in buf.getvalue(), (h, buf.getvalue())


def test_slow_rk_text_names_the_tool() -> None:  # DB-255; in-process
    for h, where in (
        ("codex", "environment Codex starts from."),
        ("vibe", "environment Vibe starts from."),
        ("claude-code", "environment Claude Code starts from."),
        ("", "environment Claude Code starts from."),
        ("opencode", "environment opencode's background service starts from, then run "
                     "opencode service restart."),
    ):
        with env(RK_HARNESS=h):
            slow: str = base.slow_rk()
        assert slow.endswith(f"(seconds, at most 12) in the {where}"), (h, slow)


def test_harness_reader_mirrors_caps_detect() -> None:  # R9, I3
    cp: ModuleType = cx.load("caps_rd", "harness.py")
    assert base.HOOK_DETECT == cp.DETECT  # drift: the hooks keep a copy (D-288)
    assert hook_const.STDIN_CWD == frozenset({"codex", "opencode", "vibe"})
    with env(RK_HARNESS=None, OPENCODE_SESSION_ID="ses_x", CODEX_THREAD_ID="t",
             VIBE_SESSION=None):
        assert base.harness_name() == "" and base.harness_name(cli=True) == "opencode"
    with env(RK_HARNESS=None, OPENCODE_SESSION_ID="ses_x", CODEX_THREAD_ID="t",
             VIBE_SESSION="1"):  # a Vibe shell carries the others: vibe first
        assert base.harness_name(cli=True) == "vibe"
    with env(RK_HARNESS="", OPENCODE_SESSION_ID=None, CODEX_THREAD_ID="t",
             VIBE_SESSION=None):
        assert base.harness_name(cli=True) == "codex"
    with env(RK_HARNESS=None, OPENCODE_SESSION_ID=None, CODEX_THREAD_ID=None,
             CLAUDE_CODE_SESSION_ID=None, VIBE_SESSION=None):
        assert base.harness_name(cli=True) == ""
    with env(RK_HARNESS="claude-code", OPENCODE_SESSION_ID="ses_x"):
        assert base.harness_name(cli=True) == "claude-code"
        assert not base.is_codex() and not base.is_opencode()
    with env(RK_HARNESS="opencode", CLAUDE_PROJECT_DIR="/other"):  # I3's example
        assert (
            base.harness_name() == "opencode" and base.is_opencode()
            and not base.is_codex()
        )
        assert base.project({"cwd": "/r"}) == "/r"
    with env(RK_HARNESS="codex", CLAUDE_PROJECT_DIR="/other"):
        assert base.is_codex() and base.project({"cwd": "/r"}) == "/r"
    with env(RK_HARNESS="claude-code", CLAUDE_PROJECT_DIR="/other"):
        assert base.project({"cwd": "/r"}) == "/other"  # G3


def test_two_opencode_sessions_have_their_own_token() -> None:  # R15, I9, DB-256
    r: Path = cx.ledger_repo()
    a: dict[str, Any] = rec("start", r)
    b: dict[str, Any] = {**a, "session_id": FIXTURES["question"]["stdin"][
        "session_id"]}
    assert a["session_id"][:8] == b["session_id"][:8] != ""  # one `ses_0000` head
    ta: str = token(r, a["session_id"])
    tb: str = token(r, b["session_id"])
    assert ta != tb, (ta, tb)
    a_free: Path = handoff_file(r, ta)  # A's file from before its claim
    p: subprocess.CompletedProcess[str] = cx.run_rk(
        ["stage-claim", "S-1"], r, RK_SESSION_ID=a["session_id"])
    assert p.returncode == 0, (p.stdout, p.stderr)
    a_claim: Path = handoff_file(r, token(r, a["session_id"]))  # by the stage code
    assert a_claim.name.endswith("-01.md"), a_claim
    b_own: Path = handoff_file(r, tb)
    out: str = oc("start", b)  # B sees A's claim as another session's
    assert re.search(r"^handoff S-1 01: \S+[\\/]" + re.escape(a_claim.name)
                     + r" \(modified .*\); take over: rk stage-claim S-1$", out,
                     re.M), out
    assert "(claimed by this session)" not in out, out
    post: str = oc("post-compact", {**rec("post-compact", r),
                                    "session_id": b["session_id"]})
    assert b_own.name in post, post
    assert a_claim.name not in post and a_free.name not in post, post
    assert "(claimed by this session)" in oc("start", a)  # A keeps its claim


def test_token_rule_texts_name_the_opencode_tail() -> None:  # D-497, blind9 B1, m1
    """The token rule an agent follows without a ledger (the compaction, ledger and
    brief guides, `rk --help`, `rk token --help`) says what ledger.model.sid_token does:
    an opencode id gives its last 8 characters."""
    rule: str = (
        "first 8 characters of {} (an opencode id, {}ses_...{}, gives its last 8)")
    for args, who, tick in (
        (["guide", "compaction", "--for", "opencode"], "its session id", "`"),
        (["guide", "ledger", "--for", "opencode"], "its session id", "`"),
        (["guide", "brief", "--for", "opencode"], "the session id", "`"),
        (["--help"], "the session id", ""),
        (["token", "--help"], "RK_SESSION_ID, OPENCODE_SESSION_ID, CODEX_THREAD_ID "
         "or CLAUDE_CODE_SESSION_ID", ""),
    ):
        p: subprocess.CompletedProcess[str] = cx.run_rk(args, cx.TMP)
        assert p.returncode == 0, (args, p.stderr)
        text: str = " ".join(p.stdout.split())  # argparse rewraps its description
        assert rule.format(who, tick, tick) in text, (
            args, re.findall(r".{0,40}first 8.{0,80}", text))


# ---- T4: opencode guards, the ask split, DB-242 ---------------------------------

# a quote that stays open: the guard cannot read it
UNREAD: str = 'echo "x'
# T-781: asks about more than the user can read. A text that names a command, a line over
# MAX_CMD, a bundle on one line, a bundle on two
LONG_ASKS: tuple[str, ...] = (
    "cat > n.txt <<'E'\nrk teardown T-1 --run\nE\nmake",
    "echo " + "a" * hook_const.MAX_CMD,
    "git reset --hard; echo " + "a" * 500,
    "ls\ngit worktree remove x",
)


def oc_tool(r: Path, tool: str, inp: dict[str, Any], child: bool = False,
            codemode: bool = False) -> dict[str, Any]:
    """A pre-tool stdin of the recorded shape (`shell-echo`; a child's: `child-shell`)
    calling `tool` with `inp`."""
    d: dict[str, Any] = rec("child-shell" if child else "shell-echo", r)
    d.update(tool_name=tool, tool_input=inp, codemode=codemode)
    return d


def cc_tool(r: Path, tool: str, inp: dict[str, Any]) -> dict[str, Any]:
    """The same call in Claude Code's shape (file_path, Bash, Edit, Write)."""
    return {"session_id": "cc-session", "cwd": str(r), "hook_event_name": "PreToolUse",
            "tool_name": tool, "tool_input": inp}


def cc(stdin: dict[str, Any]) -> str:
    """`rk hook pre-tool` under Claude Code, the project being stdin cwd (control)."""
    return cx.hook("pre-tool", stdin, "claude-code", CLAUDE_PROJECT_DIR=stdin["cwd"])


def brief(task: str) -> str:
    return f"DELIVERABLE: x\nTASK: {task}\n"


def spawn_in(r: Path, task: str, extra: str = "", child: bool = False,
             **inp: str) -> dict[str, Any]:
    """A `subagent` call whose prompt is the brief of `task` (plus `extra`)."""
    return oc_tool(r, "subagent", {"agent": "general", "description": f"{task} jr1",
                                   "prompt": brief(task) + extra, **inp}, child)


def add_rows(r: Path, *rows: str) -> None:
    with (r / "pm" / "ledger.jsonl").open("a", encoding="utf-8") as f:
        f.write("".join(x + "\n" for x in rows))


def status(r: Path, eid: str) -> str:
    out: str = cx.run_rk(["show", eid], r).stdout
    m: re.Match[str] | None = re.search(r"^status: (\S+)", out, re.M)
    assert m is not None, out
    return m[1]


def test_replay_recorded_inputs() -> None:
    for where in (cx.ledger_repo(), cx.NOLEDGER):
        for name in NAMES:
            if FIXTURES[name]["event"] == "pre-tool":
                assert oc("pre-tool", rec(name, where)) == "", (name, where)


def test_opencode_guards_match_claude_code() -> None:  # anti-goal: parity; R2
    r: Path = cx.ledger_repo()
    rows: list[tuple[str, dict[str, Any], str, dict[str, Any], str]] = [
        ("shell", {"command": "rm x"}, "Bash", {"command": "rm x"}, "deny"),
        ("edit", {"path": "pm/ledger.jsonl", "oldString": "a", "newString": "b"},
         "Edit", {"file_path": "pm/ledger.jsonl"}, "deny"),
        ("write", {"path": "pm/STATUS.md", "content": "x"},
         "Write", {"file_path": "pm/STATUS.md"}, "deny"),
        ("write", {"path": "new.txt", "content": "x"},
         "Write", {"file_path": "new.txt"}, "none"),
    ]
    for t, i, ct, ci, want in rows:
        assert cx.decision(oc("pre-tool", oc_tool(r, t, i))) == want, (t, i)
        assert cx.decision(cc(cc_tool(r, ct, ci))) == want, (ct, ci)  # control
    out: str = oc("pre-tool", oc_tool(r, "shell", {"command": "rm x"}))
    assert "it asks the user." in cx.reason(out), out  # C5
    assert "write that file with the write or edit tool" in cx.reason(out), out
    (r / "lnk").symlink_to("pm")  # only its realpath shows the guarded file (R2)
    assert cx.decision(oc("pre-tool", oc_tool(r, "edit", {
        "path": "lnk/ledger.jsonl", "oldString": "a", "newString": "b"}))) == "deny"
    assert cx.decision(oc("pre-tool", oc_tool(r, "edit", {  # the key opencode documents
        "filePath": "pm/ledger.jsonl", "oldString": "a", "newString": "b"}))) == "deny"
    patch: str = "*** Begin Patch\n*** Delete File: b.txt\n*** End Patch"
    for key in ("patchText", "input"):  # the input's key is unknown (S13)
        out = oc("pre-tool", oc_tool(r, "patch", {key: patch}))
        assert cx.decision(out) == "deny" and "write or edit tool" in cx.reason(out)
    assert oc("pre-tool", oc_tool(r, "patch", {"foo": "bar"})) == ""
    up: str = "*** Begin Patch\n*** Update File: pm/ledger.jsonl\n@@\n-x\n+y\n"
    ok: str = "*** Begin Patch\n*** Add File: ok.txt\n+x\n*** End Patch"  # harmless
    for inp in ({"patchText": up + "*** End Patch"},
                {"a": "x", "b": [{"c": up + "*** End Patch"}]},  # any string of it
                {"first": ok, "second": up + "*** End Patch"}):  # not only the first
        assert cx.decision(oc("pre-tool", oc_tool(r, "patch", inp))) == "deny", inp
    assert oc("pre-tool", oc_tool(r, "patch", {"patchText": ok})) == ""
    assert cx.decision(oc("pre-tool", oc_tool(cx.NOLEDGER, "shell", {
        "command": "rm x"}))) == "deny"
    for t, i, _, _, _ in rows[1:]:  # no ledger, no ledger rule
        assert oc("pre-tool", oc_tool(cx.NOLEDGER, t, i)) == "", (t, i)


def plain_way(why: str, cmd: str) -> bool:
    """`why` refuses the ask about `cmd` and names the plain way, not a run by the user
    in their own terminal."""
    size: str = f"({cmd.count(chr(10)) + 1} lines, {len(cmd)} characters)"
    return size in why and "Nothing ran: rk does not ask the user" in why and (
        why.endswith("Never put these steps together in a script.")
    )


def test_a_long_ask_is_refused_with_the_plain_way() -> None:  # T-781, DB-341
    """The lead's call that would ask the user is refused when it is over one line or
    500 characters, alike in each tool; at 500 the user is asked."""
    r: Path = cx.ledger_repo()
    for cmd in LONG_ASKS:
        for out in (oc("pre-tool", oc_tool(r, "shell", {"command": cmd})),
                    cx.hook("pre-tool", cx.bash(r, cmd), "claude-code"),
                    cx.hook("pre-tool", cx.bash(r, cmd))):
            assert cx.decision(out) == "deny" and plain_way(cx.reason(out), cmd), out
    edge: str = "git worktree remove x; echo "
    edge += "a" * (500 - len(edge))
    for cmd, want in ((edge, "ask"), (edge + "\n", "ask"), (edge + "a", "deny"),
                      ("git branch -d x\n", "ask")):
        out = cx.hook("pre-tool", cx.bash(r, cmd), "claude-code")
        assert cx.decision(out) == want, (len(cmd), out)
    # opencode's own ask for the waste helper, also where a text only names it
    waste: str = f'bash {shlex.quote(base.shipped("waste.sh"))} lead "old" '
    for cmd in (waste + "a" * 500, "cat > n.md <<'E'\nuse waste.sh for it\nE\nmake"):
        out = oc("pre-tool", oc_tool(r, "shell", {"command": cmd}))
        assert cx.decision(out) == "deny" and plain_way(cx.reason(out), cmd), out
    # what asks nobody passes, however long: D-707
    for cmd in ("cat > /tmp/x.md <<'E'\n" + "text\n" * 400 + "E", "ls\n" * 50):
        assert cx.hook("pre-tool", cx.bash(r, cmd), "claude-code") == "", cmd[:60]


def test_ask_split_under_opencode() -> None:  # RF 2, R3, D-485, C5, C16, C17
    r: Path = cx.ledger_repo()
    rows: list[tuple[str, str, str, str]] = [  # command, opencode, claude-code, codex
        ("git worktree remove x", "ask", "ask", "deny"),
        ("git branch -d x", "ask", "ask", "deny"),
        ("rk teardown T-1 --base main --run", "ask", "ask", "deny"),
        ("git reset --hard", "deny", "ask", "deny"),
        ("git stash drop", "deny", "ask", "deny"),
        ("git stash clear", "deny", "ask", "deny"),
        ("git worktree remove x && git reset --hard", "deny", "ask", "deny"),
        (UNREAD, "deny", "ask", "deny"),
    ]
    for cmd, o, c, x in rows:
        out: str = oc("pre-tool", oc_tool(r, "shell", {"command": cmd}))
        assert cx.decision(out) == o, (cmd[:60], out[:300])
        if o == "deny":
            assert cx.reason(out).endswith(" " + base.OPENCODE_LOSES), out[-300:]
        assert cx.decision(cx.hook("pre-tool", cx.bash(r, cmd), "claude-code")) == c
        assert cx.decision(cx.hook("pre-tool", cx.bash(r, cmd))) == x, cmd[:60]
    # the unread deny drops the ask's "approve it" clause on opencode (Codex keeps it)
    approve: str = "approve it only if it deletes nothing"
    out = oc("pre-tool", oc_tool(r, "shell", {"command": UNREAD}))
    assert approve not in cx.reason(out), cx.reason(out)[-300:]
    assert approve in cx.reason(cx.hook("pre-tool", cx.bash(r, UNREAD)))
    waste: str = (
        f'bash {shlex.quote(base.shipped("waste.sh"))} lead "old" notes.txt')
    out = oc("pre-tool", oc_tool(r, "shell", {"command": waste}))
    assert cx.decision(out) == "ask" and cx.reason(out) == (
        f"runs the waste helper ({waste}); approve to move its paths to the repo's "
        "waste folder."), out
    assert cx.hook("pre-tool", cx.bash(r, waste), "claude-code") == ""  # G3
    assert oc("pre-tool", oc_tool(r, "shell", {"command": f"grep x {waste[5:]}"}
                                  )) == ""  # a line that only reads it
    wt: dict[str, Any] = oc_tool(r, "opencode_worktree_remove", {"directory": "/tmp/w"},
                                 codemode=True)
    for where in (r, cx.NOLEDGER):
        out = oc("pre-tool", {**wt, "cwd": str(where)})
        assert cx.decision(out) == "deny" and "removes worktree /tmp/w" in cx.reason(
            out) and cx.reason(out).endswith(" " + base.OPENCODE_CODEMODE), out
    out = oc("pre-tool", oc_tool(r, "shell", {"command": "git branch -d x"},
                                 codemode=True))  # any ask of a Code Mode call
    assert cx.decision(out) == "deny" and cx.reason(out).endswith(
        base.OPENCODE_CODEMODE), out
    auto: dict[str, Any] = oc_tool(r, "automation_create", {"prompt": "x"},
                                   codemode=True)
    out = oc("pre-tool", auto)
    assert cx.decision(out) == "deny" and cx.reason(out) == hook_files.AUTOMATION_DENY
    assert oc("pre-tool", {**auto, "cwd": str(cx.NOLEDGER)}) == ""
    assert oc("pre-tool", rec("codemode-worktree-list", r)) == ""
    assert oc("pre-tool", {**wt, "codemode": False}) == ""  # not Code Mode: no rule


def test_git_rule_refused_under_opencode() -> None:  # DB-260
    r: Path = cx.changed_repo()
    why: str = ("overwrites the uncommitted changes in a.txt for good; keeps the "
                "commits.")
    out: str = oc("pre-tool", oc_tool(r, "shell", {"command": "git checkout -- a.txt"}))
    assert cx.decision(out) == "deny" and cx.reason(out) == (
        f"{why} {base.OPENCODE_LOSES}"), out
    out = cc(cc_tool(r, "Bash", {"command": "git checkout -- a.txt"}))
    assert (cx.decision(out), cx.reason(out)) == ("ask", why), out


def test_git_rule_silent_rows() -> None:  # DB-260, Review Focus 5: daily branch work
    r: Path = cx.changed_repo()
    for cmd in ("git checkout topic", "git checkout -b docs", "git switch -c docs",
                "git checkout -- b.txt", "git checkout b.txt"):
        assert oc("pre-tool", oc_tool(r, "shell", {"command": cmd})) == "", cmd
        assert cx.hook("pre-tool", cx.bash(r, cmd)) == "", cmd
        assert cc(cc_tool(r, "Bash", {"command": cmd})) == "", cmd


def test_child_and_followup_under_opencode() -> None:  # RF 4, R7, DB-242, C12, D-499
    r: Path = cx.ledger_repo()  # T-1 open
    add_rows(r, cx.event(2, "T-2", "task", "staged work", "staged", "S-1"),
             cx.event(3, "T-3", "task", "closed work", "done", "S-1"),
             cx.event(4, "T-4", "task", "new work", "open", "S-1"),
             cx.event(5, "S-2", "stage", "paper-later", "planned"),
             cx.event(6, "T-5", "task", "later work", "open", "S-2"))
    assert oc("pre-tool", spawn_in(r, "T-1")) == ""
    ev: dict[str, Any] = cx.last_event(r)
    assert (ev["id"], ev["f"]["status"]) == ("T-1", "running"), ev
    assert ev["sid"] == rec("shell-echo", r)["session_id"], ev  # not inherited
    assert cx.decision(oc("pre-tool", spawn_in(r, "T-999"))) == "deny"
    child: str = rec("child-shell", r)["agent_id"]
    before: bytes = (r / "pm" / "ledger.jsonl").read_bytes()
    out: str = oc("pre-tool", spawn_in(r, "T-2", sessionID=child))  # a follow-up
    assert "permissionDecision" not in out and "note: T-2 was staged" in out, out
    assert status(r, "T-2") == "staged", status(r, "T-2")  # not started (DB-242)
    assert (r / "pm" / "ledger.jsonl").read_bytes() == before
    out = oc("pre-tool", spawn_in(r, "T-3", sessionID=child))
    assert cx.decision(out) == "deny" and "T-3 is done" in cx.reason(out), out
    # D-499: an open task named in a follow-up starts as usual, with the stage check
    assert oc("pre-tool", spawn_in(r, "T-4", sessionID=child)) == ""
    assert status(r, "T-4") == "running", status(r, "T-4")
    out = oc("pre-tool", spawn_in(r, "T-5", sessionID=child))
    assert cx.decision(out) == "deny" and "stage S-2 is planned" in cx.reason(out), out
    out = oc("pre-tool", oc_tool(r, "shell", {"command": "touch notes.txt"},
                                 child=True))
    assert cx.reason(out) == team.refusal(
        "`touch notes.txt` (a write outside the temp folder)"
    ), out
    # workdir is the line's folder: git reads there only inside the repo (F2)
    out = oc("pre-tool", oc_tool(r, "shell", {"command": "git status"}, child=True))
    assert out == "", out
    tmp: str = tempfile.mkdtemp(dir=cx.TMP)
    out = oc("pre-tool", oc_tool(r, "shell", {"command": "git status",
                                              "workdir": tmp}, child=True))
    assert cx.reason(out) == team.refusal("`git status`"), out
    # DB-244: a relative write target is read in workdir (blind10 F8's form)
    out = oc("pre-tool", oc_tool(r, "shell", {"command": "echo x > ledger.jsonl",
                                              "workdir": "pm"}))
    assert cx.reason(out).startswith("pm/ledger.jsonl and pm/STATUS.md"), out
    out = oc("pre-tool", spawn_in(r, "T-999", child=True))  # a child's: no check
    assert out == "", out
    out = oc("pre-tool", spawn_in(r, "T-1", "write REPORT.md"))  # advisory
    assert out == "", out


def test_a_claude_code_message_leaves_a_staged_task() -> None:  # DB-365
    r: Path = cx.ledger_repo()  # T-1 open
    add_rows(r, cx.event(2, "T-2", "task", "staged work", "staged", "S-1"))
    out: str = cc(cc_tool(r, "SendMessage", {"to": "jr1", "message": brief("T-2")}))
    assert "permissionDecision" not in out and "note: T-2 was staged" in out, out
    assert status(r, "T-2") == "staged", status(r, "T-2")
    assert cc(cc_tool(r, "SendMessage", {"to": "jr1", "message": brief("T-1")})) == ""
    assert status(r, "T-1") == "running", status(r, "T-1")
    out = cc(cc_tool(r, "Agent", {"prompt": brief("T-2")}))  # new work: starts, said
    assert "note: T-2 was staged" in out and status(r, "T-2") == "running", out


def test_team_guide_states_the_follow_up_rule() -> None:  # D-499, ADDENDUM v5
    p: subprocess.CompletedProcess[str] = cx.run_rk(
        ["guide", "team", "--for", "opencode"], cx.TMP)
    text: str = " ".join(p.stdout.split())
    assert p.returncode == 0 and "without starting" not in text, p.stderr
    want: str = ("rk checks the task: an open one starts, a staged or running one is "
                 "not moved; a closed task is denied")
    assert want in text, re.findall(r".{0,80}sessionID.{0,200}", text)


def test_a_question_waits_for_a_search() -> None:  # D-640
    r: Path = cx.ledger_repo()
    add_rows(r, cx.event(2, "D-1", "decision", "the button is red", "done"))
    ask: dict[str, Any] = rec("question", r)
    sid: str = ask["session_id"]

    def go() -> None:  # the user writes
        d: dict[str, Any] = {**rec("prompt", r), "session_id": sid, "prompt": "go"}
        assert oc("prompt", d) == ""

    assert oc("pre-tool", ask) == ""  # no message seen yet
    go()
    out: str = oc("pre-tool", ask)
    assert cx.decision(out) == "deny" and cx.reason(out).startswith(
        "[rk lookup] The user has NOT seen this question:"), out
    assert oc("pre-tool", ask) == ""  # the same call passes
    go()
    # opencode's shell: its own id, and those of the shell opencode was started from
    p: subprocess.CompletedProcess[str] = cx.run_rk(
        ["find", "button"], r, OPENCODE_SESSION_ID=sid, CODEX_THREAD_ID="codex-parent",
        CLAUDE_CODE_SESSION_ID="claude-parent")
    assert p.returncode == 0 and "D-1" in p.stdout, p
    assert oc("pre-tool", ask) == ""
    go()
    child: dict[str, Any] = oc_tool(r, "question", ask["tool_input"], child=True)
    assert oc("pre-tool", child) == ""
    assert oc("pre-tool", ask, RK_SESSION_ID="other") == ""  # searches are `other`'s
    assert oc("pre-tool", ask)  # control: neither used it up


def test_inherited_env_changes_nothing_for_guards() -> None:  # RF 1, R1
    r: Path = cx.ledger_repo()
    bare: Path = Path(tempfile.mkdtemp(dir=cx.TMP))
    edit_ledger: dict[str, str] = {
        "path": "pm/ledger.jsonl", "oldString": "a", "newString": "b"}
    assert oc("pre-tool", oc_tool(bare, "edit", edit_ledger)) == ""  # repo of the env
    assert cx.decision(oc("pre-tool", oc_tool(r, "edit", edit_ledger),
                          CLAUDE_PROJECT_DIR=str(bare))) == "deny"
    assert cx.decision(oc("pre-tool", spawn_in(r, "T-999"),
                          CLAUDE_PROJECT_DIR=str(bare))) == "deny"
    assert oc("pre-tool", spawn_in(bare, "T-999")) == ""  # no ledger at stdin cwd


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
    sys.exit(cx.run_suite(main))
