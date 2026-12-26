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
ledger_lines: ModuleType = importlib.import_module("ledger_lines")  # cx put it on path
base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
hook_files: ModuleType = importlib.import_module(
    "research_kit.scripts.hook.guard.calls"
)
hook_compact: ModuleType = importlib.import_module("research_kit.scripts.hook.handoff_files")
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
    row: str = cx.event(2, "T-2", "task", "INHERITED-REPO")
    ledger_lines.append(r, *ledger_lines.in_weeks([row], ledger_lines.read(r)))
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
    """Hand-written rows of the old form, appended where the repo keeps its lines."""
    ledger_lines.append(r, *ledger_lines.in_weeks(list(rows), ledger_lines.read(r)))


def status(r: Path, eid: str) -> str:
    out: str = cx.run_rk(["show", eid], r).stdout
    m: re.Match[str] | None = re.search(r"^status: (\S+)", out, re.M)
    assert m is not None, out
    return m[1]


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
        ("rk migrate", "deny", "ask", "deny"),  # DB-408: no way back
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
    before: dict[str, bytes] = ledger_lines.files(r)
    out: str = oc("pre-tool", spawn_in(r, "T-2", sessionID=child))  # a follow-up
    assert "permissionDecision" not in out and "note: T-2 was staged" in out, out
    assert ledger_lines.files(r) == before  # before status: rk clears the marker
    assert status(r, "T-2") == "staged", status(r, "T-2")  # not started (DB-242)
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
