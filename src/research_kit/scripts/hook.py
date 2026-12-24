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
`_harness` only; hook.py branches on RK_HARNESS codex (0.3.3 W3 ends 0.3.2's R5),
opencode (0.3.4 W3) and vibe (0.3.5 W2): the project is stdin cwd, the plugin root
PLUGIN_ROOT (opencode: RK_PLUGIN_ROOT), no kit notice, and the compaction texts name
rk guide compaction; under Codex and Vibe an ask becomes a deny. The hooks reach the
core only by running
the installed rk as a subprocess (I3, D-288: $RK_BIN, rk on PATH, ~/.local/bin/rk).
Hook input is JSON on stdin; unparsable input means no opinion (exit 0).
stdlib only, json instead of jq, PureWindowsPath for paths. Python 3.9 (macOS system).

The code stands in the parts below; each imports only parts named before it. This file
has the start, the dispatch and what follows a crash, and passes on the names that
others use:
  hook_base: what every part uses: harness, input and answer, rk and git calls, repo and
      cache files, the files only rk writes; all state of a call
  hook_shell: a shell line read as the shell reads it: words, commands, wrappers, Python
      code; it judges nothing
  hook_team: the rule for a teammate's shell line, and which commands only read
  hook_delete: the verdict on a shell line: deletes, lost work, ledger writes, a commit
  hook_session: start block, compaction, session records, kit notice, prompt, recall
  hook_files: the guards of a tool call: shell line, patch, spawn, ledger files, briefs
  hook_vibe: Mistral Vibe's input and output, its text typed into a process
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
    _kit.__path__ = [str(Path(__file__).resolve().parents[1])]
    sys.modules.setdefault("research_kit", _kit)

from research_kit.scripts import hook_base as base
from research_kit.scripts import hook_delete as delete
from research_kit.scripts import hook_files as files
from research_kit.scripts import hook_session, hook_shell
from research_kit.scripts import hook_vibe as vibe
from research_kit.scripts.hook_base import (  # noqa: F401 - passed on
    _HUNG,
    _SPENT,
    _START,
    CODEX_ASK,
    HOOK_BUDGET,
    HOOK_DETECT,
    INSTALL,
    OPENCODE_CODEMODE,
    OPENCODE_LOSES,
    RECALL_WAIT,
    RECALL_WAIT_MAX,
    SCRATCH_COPY,
    SID_CHAIN,
    STDIN_CWD,
    VIBE_ASK,
    _codex,
    _deny,
    _env_sid,
    _guarded_text,
    _harness,
    _opencode,
    _project,
    _prune_kit_states,
    _rk_timeout,
    _run,
    _sid_token,
    _slow_rk,
    guarded_file,
    shipped,
)
from research_kit.scripts.hook_delete import (  # noqa: F401 - passed on
    COMMIT_DENY,
    COMMIT_HINT,
    TO_WASTE,
    _cd_to,
    deletes,
    verdict,
)
from research_kit.scripts.hook_files import (  # noqa: F401 - passed on
    AUTOMATION_DENY,
    SPAWN_FORM,
)
from research_kit.scripts.hook_session import (  # noqa: F401 - passed on
    KIT_CALL,
    _compact_dir,
    _note_session,
    _rk_lines,
    _rk_part,
    _session_record,
    _wait,
    snapshot_main,
)
from research_kit.scripts.hook_shell import (  # noqa: F401 - passed on
    ASSIGN,
    MAX_CMD,
    _git_split,
)
from research_kit.scripts.hook_team import (  # noqa: F401 - passed on
    TEAM_DENY,
    _team_cut,
    _team_deny,
    _team_text,
    _team_why,
    _temp,
)
from research_kit.scripts.hook_vibe import (  # noqa: F401 - passed on
    VIBE_BYTES,
    VIBE_TOOLS,
    VIBE_TYPED,
)


def _vibe_main(event: str) -> int:
    """`rk hook <event> vibe`: reads Vibe's input once, records the session, runs the
    handlers on the translated input and prints one JSON object in Vibe's form, or
    nothing (V7): {"decision": "deny", "reason"} for a tool call; else {"hook_specific_
    output": {"additional_context"}, "system_message"}, each when there is one. A
    prompt after a compaction gets the state file and the compaction text first. Input
    that is no JSON object: no opinion. A crash prints nothing: the launcher refuses."""
    raw: dict[str, object] | None = base._stdin_json()
    if raw is None:
        return 0
    data: dict[str, object] = vibe._vibe_in(raw)
    base._GIVEN[:] = [data]
    sid: str = base._field(data, "session_id")
    lead: str = (
        base._field(data, "parent_session_id") if base._field(data, "agent_id") else sid
    )
    if lead.startswith("child-"):  # a worker's worker: its lead is not named here
        lead = ""
    given: str = os.environ.get("RK_SESSION_ID", "").strip()  # rk in Vibe's shell too
    # what the shell Vibe was started from left is no session or project of ours, for
    # the handlers and for each rk they run
    for var in (*base.SID_CHAIN, "CLAUDE_PROJECT_DIR"):
        os.environ.pop(var, None)
    if lead:
        os.environ["RK_SESSION_ID"] = lead
    if event == "start":
        # before the record: an old one of this process is written anew
        vibe._vibe_prune()
    kept: bool = vibe._vibe_record(data, lead)
    events: list[str] = [event]
    if event == "start":
        # says nothing: the next prompt does (D-524)
        vibe._vibe_compacted(data, start=True)
    elif event == "prompt" and vibe._vibe_compacted(data):
        events = ["pre-compact", "post-compact", "prompt"]
    elif event == "pre-tool":
        tool: str = vibe.VIBE_TOOLS.get(base._field(raw, "tool_name"), "")
        # a question is stopped only when a search in Vibe's shell counts for this
        # session: rk there takes an RK_SESSION_ID, else the record (`_counts_for`)
        if not tool or (
            tool == "AskUserQuestion" and not (given == lead if given else kept)
        ):
            return 0
    found: list[tuple[str, str, str]] = []
    for e in events:
        buf: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _dispatch(e)
        found.append(vibe._vibe_texts(buf.getvalue()))
    reason, context, message = (
        "\n".join(x for x in part if x) for part in zip(*found)
    )
    out: dict[str, object] = {}
    if event == "pre-tool":
        if reason:
            out = {"decision": "deny", "reason": reason}
    else:
        if context:
            out["hook_specific_output"] = {"additional_context": context}
        if event == "start" and context and not message:  # the visible sign (W2)
            name: str = f"research-kit {base._plugin_version()}".rstrip()
            message = f"{name}: session start block loaded"
        if message:
            out["system_message"] = message
    if out:
        print(json.dumps(out))
    return 0


# ---- main ---------------------------------------------------------------------


def _utf8_stdio() -> None:
    """Claude Code reads hook output as UTF-8; a Windows pipe defaults to the code page
    (cp1252), which cannot print most ledger titles (Python 3.14 and older), and to
    \\r\\n, whose \\r the launcher's bash would pass on."""
    for s in (sys.stdout, sys.stderr):
        if isinstance(s, io.TextIOWrapper):
            s.reconfigure(encoding="utf-8", errors="replace", newline="\n")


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


def main(argv: list[str]) -> int:
    """`rk hook <event>` (D-421): the hook's output, exit 0; exit 2 for an unknown
    event (the launcher then shows its notice and, for pre-tool, refuses on its own);
    after an exception CRASHED or CRASHED_REFUSED, and what _crashed prints.
    Under Codex, plain text whose first non-space character is `[` gets `# ` in front:
    Codex parses stdout starting with `[` or `{` as JSON and drops our text (T8 live
    run); our JSON output starts with `{` and passes untouched. `rk hook <event> vibe`
    is Mistral Vibe's call (K2), the only one with a second word; under RK_HARNESS=vibe
    a call without it exits 2 as well."""
    base._START[:] = [time.monotonic()]  # HOOK_BUDGET counts from here
    base._ANSWERED[0] = False
    _utf8_stdio()
    run: Callable[[str], int] = _dispatch
    event: str = argv[0] if len(argv) == 1 and not base._vibe() else ""
    if argv[1:] == ["vibe"] and argv[0] in EVENTS:
        os.environ["RK_HARNESS"] = "vibe"
        run, event = _vibe_main, argv[0]
    buf: io.StringIO = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc: int = run(event)
    except Exception as e:  # noqa: BLE001 - a fault of rk must not stop the user
        return _crashed(e, event)
    out: str = buf.getvalue()
    sys.stdout.write(
        "# " + out if base._codex() and out.lstrip().startswith("[") else out
    )
    return rc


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


def _crashed(error: Exception, event: str) -> int:
    """The hook of `event` ended in `error`: print which exception it was and where (one
    line, for the launcher's message; not its text, which may hold a path of the user),
    the traceback on stderr."""
    import traceback

    traceback.print_exception(type(error), error, error.__traceback__)
    # the last place in a hook file says more than the one in a library it called
    place: traceback.FrameSummary = [
        f for f in traceback.extract_tb(error.__traceback__)
        if re.fullmatch(r"hook(_\w+)?\.py", os.path.basename(f.filename))
    ][-1]
    file: str = os.path.basename(place.filename)
    print(f"{type(error).__name__} in {place.name}, {file} line {place.lineno}")
    if event != "pre-tool":
        return CRASHED
    try:
        refused: bool = _stays_refused()
    except Exception:  # noqa: BLE001 - what cannot be judged is not let through
        refused = True
    return CRASHED_REFUSED if refused else CRASHED


def _stays_refused() -> bool:
    """Whether a tool call must not go through after a crash of its guard: a teammate's,
    one the guard had already answered, a command with one of CRASH_WORDS,
    an edit of a file only rk writes, and one whose input could not be read. Every other
    call of the user or lead goes through, a team brief too."""
    data: list[dict[str, object]] = base._GIVEN if base._vibe() else base._INPUT
    if not data or base._ANSWERED[0] or base._teammate(data[0]):
        return True
    tool: str = base._field(data[0], "tool_name")
    if tool in LEDGER_TOOLS or tool in files.CODEX_TEAM_TOOLS:
        path: str = base._file_path(data[0])
        return bool(
            base.guarded_file(path) or base.guarded_file(os.path.realpath(path))
        )
    if files.AUTOMATION_RE.fullmatch(tool) or base._field(
        data[0], "tool_input", "bytesBase64"
    ):
        return True  # it runs later, or cannot be read
    text: str = "\n".join([tool, *base._strings(data[0].get("tool_input"))])
    if tool in ("apply_patch", "patch"):  # its headers, not the lines it writes
        text = "\n".join(" ".join(head) for head in files.PATCH_HEAD_RE.findall(text))
    bare: str = re.sub(r"\\\n|[\\'\"`]", "", text)  # r''m and r\m run rm
    return any(
        CRASH_WORDS.search(t)
        or any(
            hook_shell._hit(a, t) and hook_shell._hit(b, t) for a, b in delete.PS_PAIRS
        )
        for t in (text, bare)
    )


def _pre_tool(data: dict[str, object] | None) -> int:
    if (
        data is not None
        and (base._opencode() or base._vibe())
        and base._field(data, "agent_id")
    ):
        # a child's first call
        hook_session._note_session(data, teammate=True, once=True)
    tool: str = base._field(data, "tool_name") if data is not None else ""
    # C16: no prompt inside opencode's Code Mode, so every ask there is a deny
    base._NO_PROMPT[0] = (
        base._opencode() and data is not None and data.get("codemode") is True
    )
    if base._NO_PROMPT[0] and (
        tool == "opencode_worktree_remove" or files.AUTOMATION_RE.fullmatch(tool)
    ):
        return files.opencode_codemode_guard(data)
    if tool in LEDGER_TOOLS:
        return files.ledger_guard(data)
    if tool == "process.write" and data is not None and base._vibe():
        return vibe._vibe_write_guard(data)
    if tool == "apply_patch":
        return files.guard_patch(data)
    if tool == "patch":
        return files.opencode_patch_guard(data)
    if tool in files.CODEX_TEAM_TOOLS:
        return files.codex_team_guard(data)
    return files.guard_delete(data) if tool in SHELL_TOOLS else 0


def _dispatch(event: str) -> int:
    if event == "pre-tool":
        data: dict[str, object] | None = base._stdin_json()
        mark: Path | None = None if data is None else hook_session._mark_path(data)
        # no mark (one stat): the guards print as ever
        if data is None or mark is None or not os.path.exists(mark):
            return _pre_tool(data)
        buf: io.StringIO = io.StringIO()
        rc: int = 1
        try:
            with contextlib.redirect_stdout(buf):
                rc = _pre_tool(data)
        finally:  # a guard that ends early keeps its answer
            out: str = buf.getvalue()
            sys.stdout.write(hook_session._with_mark(out, data) if rc == 0 else out)
        return rc
    if event in HANDOFF_EVENTS:
        return hook_session.handoff(HANDOFF_EVENTS[event])
    if event == "prompt":
        return hook_session.prompt()
    if event in TEAMMATE_EVENTS:  # no output: the record only
        hook_session._note_session(base._hook_input(), teammate=True)
        return 0
    print("usage: rk hook " + "|".join(EVENTS) + " [vibe]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
