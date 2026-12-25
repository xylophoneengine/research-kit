"""research-kit hooks: the one implementation of their rules (D-131), `rk hook EVENT`.

    rk hook pre-tool      PreToolUse, by tool_name: Agent, SendMessage, Edit, Write,
                          MultiEdit, AskUserQuestion: the ledger guard (and recall's
                          file pointers, its stop of a question before a search); Bash,
                          PowerShell: the delete guard (deny deletes, ask for some);
                          Codex's apply_patch (also run through
                          its shell): the patch guard; its spawn_agent, followup_task,
                          send_message: the task-name guard; opencode's edit, write,
                          subagent, question (ledger guard), shell (delete guard),
                          patch and Code Mode's own tools (their guards); any other
                          tool: no output; under opencode and Vibe a child's
                          first call writes its session record
    rk hook start         SessionStart startup|resume|clear|fork: the start block;
                          the session's record (pm/sessions/records.jsonl, DB-265)
    rk hook subagent-start, subagent-stop
                          SubagentStart / SubagentStop (Claude Code, Codex): the
                          teammate's record; no output
    rk hook pre-compact   PreCompact: the compaction instructions (Codex: the state
                          file only)
    rk hook post-compact  SessionStart compact: the compaction lines
    rk hook prompt        UserPromptSubmit: a compact was announced, pointers
    rk hook EVENT vibe    the same under Mistral Vibe: its input is translated once
                          into the shapes above and the answer once into its JSON
                          (`_vibe_main`)

Run by the plugin's launcher (adapters/plugin/hooks/rk-hook.sh, D-421, shared by
Claude Code, Codex, opencode and Mistral Vibe), which finds rk and, while rk is
missing, too old or broken, refuses on its own what a guard protects and says so
(D-284, D-297). The hooks file (opencode: its plugin) sets RK_HARNESS, read by
`harness_name` only; the hooks branch on RK_HARNESS codex (0.3.3 W3 ends 0.3.2's R5),
opencode (0.3.4 W3) and vibe (0.3.5 W2): the project is stdin cwd, the plugin root
PLUGIN_ROOT (opencode: RK_PLUGIN_ROOT), no kit notice, and the compaction texts name
rk guide compaction; under Codex and Vibe an ask becomes a deny. What the ledger holds
the hooks learn only by running the installed rk as a subprocess (I3, D-288: $RK_BIN, rk
on PATH, ~/.local/bin/rk): their time limit can end a program that hangs, not a part of
their own process. Three small things they import from the core: rk's version (T-716,
compact.py), whether the sandbox is off (D-692, guard/calls.py), the task line of a
commit (T-502, guard/commit.py). That is safe since rk itself runs the hooks (D-421):
the core is of the same package and version, and none of the three reads the ledger.
Hook input is JSON on stdin; unparsable input means no opinion (exit 0).
stdlib only, json instead of jq, PureWindowsPath for paths. Python 3.9 (macOS system).

This file has the start, the dispatch and what follows a crash; the package's
__init__.py lists the parts the code stands in.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

# started as a file, not as the installed command: Python then does not know the
# package this file is in. It is made known here, sys.path stays as it was
if not __package__:
    _kit: ModuleType = ModuleType("research_kit")
    _kit.__path__ = [str(Path(__file__).resolve().parents[2])]
    sys.modules.setdefault("research_kit", _kit)

from research_kit.scripts import constants, hook
from research_kit.scripts.hook import guard

# ---- the tools and events -----------------------------------------------------------
# PreToolUse, by tool_name (m14, arch4 I5): the tools of the ledger guard's matcher;
# Bash, PowerShell or none named (the 0.3.1 guard rows send none) go to the delete
# guard; Codex's apply_patch and CODEX_TEAM_TOOLS to theirs (W3); opencode's tools
# (0.3.4 W3: its names never collide with the other two's): edit, write, subagent and
# question to the ledger guard, shell to the delete guard, patch and Code Mode's own
# tools to theirs; any other tool: no output
LEDGER_TOOLS: frozenset[str] = frozenset({
    "Agent", "SendMessage", "Edit", "Write", "MultiEdit", "AskUserQuestion",
    "edit", "write", "subagent", "question",
})
SHELL_TOOLS: frozenset[str] = frozenset({"", "Bash", "PowerShell", "shell"})
HANDOFF_EVENTS: dict[str, str] = {
    "start": "start", "pre-compact": "pre", "post-compact": "post",
}
# Claude Code's and Codex's SubagentStart / SubagentStop: a teammate's session record
TEAMMATE_EVENTS: tuple[str, ...] = ("subagent-start", "subagent-stop")
EVENTS: tuple[str, ...] = (
    "start", "pre-compact", "post-compact", "prompt", "pre-tool", *TEAMMATE_EVENTS
)


# ---- one event ----------------------------------------------------------------------


def _dispatch(call: hook.base.Call, event: str) -> int:
    """Runs the handler of `event`, which prints its answer; 2 for an unknown one."""
    if event == "pre-tool":
        return _tool_call(call, call.stdin_json())
    if event in HANDOFF_EVENTS:
        return hook.compact.handoff(call, HANDOFF_EVENTS[event])
    if event == "prompt":
        return hook.session.prompt(call)
    if event in TEAMMATE_EVENTS:  # no output: the record only
        hook.records.note_session(call.hook_input(), teammate=True)
        return 0
    print("usage: rk hook " + "|".join(EVENTS) + " [vibe]", file=sys.stderr)
    return 2


def _tool_call(call: hook.base.Call, data: dict[str, object] | None) -> int:
    """Prints the guard's answer to a tool call, with the line of a compact under way
    when this session has a mark of one."""
    mark: Path | None = None if data is None else hook.session.mark_path(data)
    # no mark (one stat): the guards print as ever
    if data is None or mark is None or not os.path.exists(mark):
        return _pre_tool(call, data)
    buf: io.StringIO = io.StringIO()
    rc: int = 1
    try:
        with contextlib.redirect_stdout(buf):
            rc = _pre_tool(call, data)
    finally:  # a guard that ends early keeps its answer
        out: str = buf.getvalue()
        sys.stdout.write(hook.session.with_mark(out, data) if rc == 0 else out)
    return rc


def _pre_tool(call: hook.base.Call, data: dict[str, object] | None) -> int:
    """Hands a tool call to the guard of its tool; input that is no JSON object goes to
    the delete guard, a tool without a guard gets no answer."""
    if data is None:
        return guard.calls.guard_delete(call, data)
    opencode, vibe = hook.base.is_opencode(), hook.base.is_vibe()
    if (opencode or vibe) and hook.base.field(data, "agent_id"):
        # a child's first call
        hook.records.note_session(data, teammate=True, once=True)
    tool: str = hook.base.field(data, "tool_name")
    # C16: no prompt inside opencode's Code Mode, so every ask there is a deny
    call.no_prompt = opencode and data.get("codemode") is True
    if call.no_prompt and (
        tool == "opencode_worktree_remove"
        or hook.constants.AUTOMATION_RE.fullmatch(tool)
    ):
        return guard.calls.opencode_codemode_guard(call, data)
    if tool == "process.write" and vibe:
        return hook.vibe.write_guard(call, data)
    return _by_tool(call, tool, data)


def _by_tool(call: hook.base.Call, tool: str, data: dict[str, object]) -> int:
    """The guard's answer for a tool whose name alone says which guard it is."""
    # no table of the guards: to build it would load them for a tool that has none
    if tool in LEDGER_TOOLS:
        return guard.calls.ledger_guard(call, data)
    if tool == "apply_patch":
        return guard.calls.guard_patch(call, data)
    if tool == "patch":
        return guard.calls.opencode_patch_guard(call, data)
    if tool in hook.constants.CODEX_TEAM_TOOLS:
        return guard.calls.codex_team_guard(call, data)
    return guard.calls.guard_delete(call, data) if tool in SHELL_TOOLS else 0


def _vibe_main(call: hook.base.Call, event: str) -> int:
    """`rk hook <event> vibe`: reads Vibe's input once, records the session, runs the
    handlers on the translated input and prints one JSON object in Vibe's form, or
    nothing (V7). Input that is no JSON object: no opinion. A crash prints nothing: the
    launcher refuses."""
    raw: dict[str, object] | None = call.stdin_json()
    if raw is None:
        return 0
    data: dict[str, object] = hook.vibe.as_claude(raw)
    call.given = data
    lead: str = hook.vibe.lead_of(data)
    given: str = os.environ.get("RK_SESSION_ID", "").strip()  # rk in Vibe's shell too
    # what the shell Vibe was started from left is no session or project of ours, for
    # the handlers and for each rk they run
    for var in (*constants.SID_CHAIN, "CLAUDE_PROJECT_DIR"):
        os.environ.pop(var, None)
    if lead:
        os.environ["RK_SESSION_ID"] = lead
    if event == "start":
        # before the record: an old one of this process is written anew
        hook.vibe.prune()
    kept: bool = hook.vibe.record(data, lead)
    # rk in Vibe's shell takes an RK_SESSION_ID, else the record (`_counts_for`)
    if event == "pre-tool" and not hook.vibe.judged(
        raw, given == lead if given else kept
    ):
        return 0
    printed: list[str] = []
    for e in hook.vibe.events(event, data):
        buf: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _dispatch(call, e)
        printed.append(buf.getvalue())
    out: dict[str, object] = hook.vibe.answer(event, printed)
    if out:
        print(json.dumps(out))
    return 0


# ---- after a crash ------------------------------------------------------------------
# The exit codes of a hook that crashed, which the launcher (rk-hook.sh) knows: the tool
# call goes through unchecked, or it stays refused. An older launcher refuses at both
CRASHED: int = 70
CRASHED_REFUSED: int = 71
# After a crash only the text of a command is left to judge it by: the words of what
# the guard refuses or asks about, and the files only rk writes. Rather too many
CRASH_WORDS: re.Pattern[str] = re.compile(
    r"\b(rm|rd|ri|del|erase)(Sync)?\b|rmdir|rmtree|unlink|rimraf|srm|remove|delete|clean|prune"
    r"|teardown|reset|stash|checkout|restore|switch|branch|waste\.sh"
    r"|ledger|status\.md|viewer|inbox", re.I,
)


def _crashed(call: hook.base.Call, error: Exception, event: str) -> int:
    """The hook of `event` ended in `error`: print which exception it was and where (one
    line, for the launcher's message; not its text, which may hold a path of the user),
    the traceback on stderr."""
    import traceback

    traceback.print_exception(type(error), error, error.__traceback__)
    # the last place in a hook file says more than the one in a library it called
    hooks: re.Pattern[str] = re.compile(r"[/\\](hook(?:[/\\]guard)?[/\\][^/\\]+)$")
    place, at = [
        (f, m[1]) for f in traceback.extract_tb(error.__traceback__)
        for m in [hooks.search(f.filename)] if m
    ][-1]
    file: str = at.replace("\\", "/")
    print(f"{type(error).__name__} in {place.name}, {file} line {place.lineno}")
    if event != "pre-tool":
        return CRASHED
    try:
        refused: bool = _stays_refused(call)
    except Exception:  # noqa: BLE001 - what cannot be judged is not let through
        refused = True
    return CRASHED_REFUSED if refused else CRASHED


def _stays_refused(call: hook.base.Call) -> bool:
    """Whether a tool call must not go through after a crash of its guard: a teammate's,
    one the guard had already answered, a command with one of CRASH_WORDS,
    an edit of a file only rk writes, and one whose input could not be read. Every other
    call of the user or lead goes through, a team brief too."""
    data: dict[str, object] | None = call.given if hook.base.is_vibe() else call.input
    if data is None or call.answered or call.teammate(data):
        return True
    tool: str = hook.base.field(data, "tool_name")
    if tool in LEDGER_TOOLS or tool in hook.constants.CODEX_TEAM_TOOLS:
        path: str = hook.base.file_path(data)
        return bool(
            hook.base.guarded_file(path)
            or hook.base.guarded_file(os.path.realpath(path))
        )
    if hook.constants.AUTOMATION_RE.fullmatch(tool) or hook.base.field(
        data, "tool_input", "bytesBase64"
    ):
        return True  # it runs later, or cannot be read
    text: str = "\n".join([tool, *hook.base.strings(data.get("tool_input"))])
    if tool in ("apply_patch", "patch"):  # its headers, not the lines it writes
        text = "\n".join(
            " ".join(head) for head in hook.constants.PATCH_HEAD_RE.findall(text)
        )
    return _may_harm(text)


def _may_harm(text: str) -> bool:
    """Whether a command holds one of CRASH_WORDS or a delete of Windows (PS_PAIRS), as
    it stands or without its quotes: r''m and r\\m run rm."""
    bare: str = re.sub(r"\\\n|[\\'\"`]", "", text)
    return any(
        CRASH_WORDS.search(t)
        or any(
            guard.shell.hit(a, t) and guard.shell.hit(b, t)
            for a, b in hook.constants.PS_PAIRS
        )
        for t in (text, bare)
    )


# ---- rk hook ------------------------------------------------------------------------


def _utf8_stdio() -> None:
    """Claude Code reads hook output as UTF-8; a Windows pipe defaults to the code page
    (cp1252), which cannot print most ledger titles (Python 3.14 and older), and to
    \\r\\n, whose \\r the launcher's bash would pass on."""
    for s in (sys.stdout, sys.stderr):
        if isinstance(s, io.TextIOWrapper):
            s.reconfigure(encoding="utf-8", errors="replace", newline="\n")


def main(argv: list[str]) -> int:
    """`rk hook <event>` (D-421): the hook's output, exit 0; exit 2 for an unknown
    event (the launcher then shows its notice and, for pre-tool, refuses on its own);
    after an exception CRASHED or CRASHED_REFUSED, and what _crashed prints.
    Under Codex, plain text whose first non-space character is `[` gets `# ` in front:
    Codex parses stdout starting with `[` or `{` as JSON and drops our text (T8 live
    run); our JSON output starts with `{` and passes untouched. `rk hook <event> vibe`
    is Mistral Vibe's call (K2), the only one with a second word; under RK_HARNESS=vibe
    a call without it exits 2 as well."""
    start: float = time.monotonic()  # before hook.base loads: that counts too
    call: hook.base.Call = hook.base.Call(start)
    _utf8_stdio()
    run: Callable[[hook.base.Call, str], int] = _dispatch
    event: str = argv[0] if len(argv) == 1 and not hook.base.is_vibe() else ""
    if argv[1:] == ["vibe"] and argv[0] in EVENTS:
        os.environ["RK_HARNESS"] = "vibe"
        run, event = _vibe_main, argv[0]
    buf: io.StringIO = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc: int = run(call, event)
    except Exception as e:  # noqa: BLE001 - a fault of rk must not stop the user
        return _crashed(call, e, event)
    out: str = buf.getvalue()
    sys.stdout.write(
        "# " + out if hook.base.is_codex() and out.lstrip().startswith("[") else out
    )
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
