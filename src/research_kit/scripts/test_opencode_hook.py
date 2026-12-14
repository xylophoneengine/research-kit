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
emptied, the long prompt text is cut as recorded.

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
import json
import os
import re
import sys
import tempfile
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
plainshell: ModuleType = cx.load("rk_plainshell", "plainshell.py")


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
    "pre-compact", "post-compact",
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
OPENCODE_VERBS: str = (
    "verbs (opencode): ASK=question SPAWN=subagent MESSAGE=subagent:sessionID "
    "ROSTER=rk-list DONE=report-file WAIT=background-result; forms: rk caps")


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


def _fill_cwd(v: Any, cwd: str) -> Any:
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
    out: dict[str, Any] = _fill_cwd(stdin, str(cwd))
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
    "start": ["source"], "post-compact": ["source"], "prompt": ["prompt"],
    "pre-compact": [],
}
FIXED: dict[str, dict[str, str]] = {  # the stdin fields no recording gives
    "pre-tool": {"hook_event_name": "PreToolUse"},
    "start": {"hook_event_name": "SessionStart", "source": "startup"},
    "prompt": {"hook_event_name": "UserPromptSubmit"},
    "pre-compact": {"hook_event_name": "PreCompact"},
    "post-compact": {"hook_event_name": "SessionStart", "source": "compact"},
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
        assert r["hook"]["kind"] == KIND[r["event"]], name
        assert "info" not in r["hook"]["input"], name
        if r["session"]:  # a child: the session of ctx.session.get names its parent
            assert r["session"]["parentID"] in parents, name
            assert r["session"]["parentID"] != r["hook"]["input"]["sessionID"], name
        if r["event"] is None:
            assert r["stdin"] is None and r["session"], name
            continue
        order: list[str] = ["hook_event_name", "session_id", "cwd"]
        order += ["agent_id", "agent_type"] if r["session"] else []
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
    assert d["cwd"] == "/x y" and list(d) == list(FIXTURES["child-shell"]["stdin"])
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


def test_launcher_db251_tails_are_the_hook_tails() -> None:
    """The launcher's fallback ledger text ends as rk's does, by harness (I4): each
    tail sits whole on one source line of rk-hook.sh (D4: compared by value)."""
    text: str = (cx.ROOT / "adapters/plugin/hooks/rk-hook.sh").read_text(
        encoding="utf-8")
    for tail in ("the fix is by hand, outside the agent, so ask the user.",
                 "the fix is by hand, outside the agent: ask the user first "
                 "(numbered options).",
                 "the fix is by hand outside Claude, so ask the user."):
        assert tail in text, tail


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
