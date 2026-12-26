"""The start block of a session: how to call rk, and rk session-start.

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import contextlib
import io
import itertools
import json
import sys

from research_kit.scripts import constants, hook, ledger

# ---- the start block -----------------------------------------------------------------


def rk_lines() -> None:
    """The start block's first line(s), I3: how the session calls rk, `rk <cmd>`
    when it is on PATH, else a shell function with its path."""
    words: list[str] = hook.base.rk_words()
    if hook.base.on_path(words[-1]):
        print(
            '# [research-kit] Ledger tool: rk is on PATH; run "rk <cmd>" from the repo '
            "root, teammates add --who <name>"
        )
        return
    # The function line ends at "}" (a trailing comment would swallow a joined command).
    # Each word in single quotes, a ' in it as '\'' (crit1 m6: " $ ` stay literal).
    quoted: str = " ".join("'" + w.replace("'", "'\\''") + "'" for w in words)
    print(f'rk() {{ {quoted} "$@"; }}')
    call: str = "shell" if hook.base.is_opencode() or hook.base.is_vibe() else "Bash"
    print(
        f"# [research-kit] Ledger tool: a {call} call keeps no shell state; start "
        f'each {call} call that uses "rk" with the line above joined to the command '
        'by ";" '
        "(rk() {...}; rk list); zsh does not word-split a $RK variable; run from the "
        "repo root, teammates add --who <name>"
    )


def _version_line() -> str:
    """R7: one line when the plugin's version (its plugin.json) and that of the running
    rk differ; '' when they match, the plugin's cannot be read or no plugin root is set
    (m15)."""
    pv: str = hook.base.plugin_version()
    rv: str = ledger.errors.kit_version()
    if not pv or rv == pv:
        return ""
    plugin: str = (
        "the plugin: rk guide setup;"
        if hook.base.harness_name() in hook.constants.STDIN_CWD
        else "the plugin with /plugin,"  # a Claude Code command
    )
    return (
        f"[research-kit] the plugin is {pv} but rk is {rv}: ask the user to update "
        f'both ({plugin} rk with "uv tool upgrade research-kit"), then start a new '
        "session."
    )


def start_lines() -> None:
    """Prints the hook's own lines of a start: how to call rk, a version mismatch (R7).
    The rest of the start block comes from rk (I4)."""
    rk_lines()
    line: str = _version_line()
    if line:
        print(line)


def with_notice(mode: str, own: str, notice: str) -> None:
    """Prints `own` and a notice about rk; at a start in the form that shows the notice
    to the user too (R6, D-297)."""
    if mode != "start":
        sys.stdout.write(own + notice + "\n")
        return
    print(json.dumps({"systemMessage": notice, "hookSpecificOutput": {
        "hookEventName": "SessionStart", "additionalContext": own + notice,
    }}))


# how the lines begin that rk session-start writes out at once: the list of corrections
# (core/entry_types/corrections.py: its head, a rule, the user's words, what had no
# room), handoffs
FIRST_LINES: tuple[str, ...] = (
    "[rk corrections] ", "- D-", "  user, ", "no room for D-", "handoff "
)


def rk_start(
    call: hook.base.Call, mode: str, root: str, sid: str, clear: bool, room: int
) -> str:
    """I4 (P3): the rest of the start block, from rk session-start, at most `room`
    characters; rk finds the ledger from `root`, as rk list does. When rk fails or is
    too slow, only what it writes before all others: the list of the user's corrections
    and the lines on handoff files (FIRST_LINES)."""
    args: list[str] = ["session-start", "--mode", mode, "--budget", str(room)]
    if clear:
        args.append("--clear")
    rc, out = call.rk(args, root, merge=False, sid=sid)
    if rc == 0:
        return out
    return "".join(itertools.takewhile(
        lambda x: x.startswith(FIRST_LINES) and x.endswith("\n"), out.splitlines(True)
    ))


def session_of(call: hook.base.Call) -> tuple[dict[str, object], str, bool, str]:
    """(input, the project's folder, whether it has a ledger, session id) of a hook
    call at a start or a compact."""
    data: dict[str, object] = call.hook_input()
    start_in: str = hook.base.project(data)
    found: str | None = hook.base.ledger_root(start_in)
    return data, found or start_in, found is not None, hook.base.hook_sid(data)


def tell_start(
    call: hook.base.Call, mode: str, data: dict[str, object], root: str,
    has_ledger_file: bool, sid: str, own: str,
) -> int:
    """Prints `own`, the start block of rk after it, and that rk was too slow."""
    if has_ledger_file:
        clear: bool = mode == "start" and hook.base.field(data, "source") == "clear"
        own += rk_start(call, mode, root, sid, clear, constants.CEILING - len(own))
    if call.hung:  # DB-175: an rk call ran out of time, one line says so
        with_notice(mode, own, (
            "[research-kit] rk did not answer in time: the start block is cut short. "
            f"{hook.base.slow_rk()}"
        ))
    else:
        sys.stdout.write(own)
    return 0


def start(call: hook.base.Call) -> int:
    """`rk hook start`: prints what the session is told at its start."""
    data, root, has_ledger_file, sid = session_of(call)
    # SessionStart: the kit this session now runs (R18)
    hook.kit_version.note_kit_start(sid, compacted=False)
    # DB-265: where its transcript is
    hook.records.note_session(data, teammate=False, start=call)
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        if has_ledger_file:
            start_lines()
    return tell_start(
        call, "start", data, root, has_ledger_file, sid, buf.getvalue()
    )
