"""Mistral Vibe: its input and output, its text typed into a process.

`_vibe_main`, which runs the other parts, is in main.py.
A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path

from research_kit.scripts import hook

# ---- Mistral Vibe (0.3.5 W2, W3, W5) --------------------------------------------
# One translation in, one out: the rules above see Claude Code's shapes and know
# nothing of Vibe's. The plugin's hooks file names exactly the tools of VIBE_TOOLS

# Vibe's tool -> the tool whose rules apply (process.write has its own)
VIBE_TOOLS: dict[str, str] = {
    "file_system.bash": "Bash",
    "process.start": "Bash",
    "process.write": "process.write",
    "file_system.write_file": "Write",
    "file_system.edit": "Edit",
    "agents.spawn": "Agent",
    "agents.send_message": "SendMessage",
    "ui.ask_user_question": "AskUserQuestion",
}
VIBE_TYPED: str = (
    "Hand it to the lead: a teammate types no text into a running process, the guards "
    "cannot follow it there. Put the text as a plain line in a file, say which process "
    "it is for, send the path, go on with what does not wait. A control key passes."
)
VIBE_BYTES: str = (
    "process.write with bytesBase64: this is no base64 of a UTF-8 text, so the guard "
    "cannot read what it types. Send it as text."
)


def _vibe_in(data: dict[str, object]) -> dict[str, object]:
    """Vibe's hook input in Claude Code's shape: tool_name by VIBE_TOOLS (another tool
    keeps its name); agent_id = session_id for a worker, which is a `child-` session
    and nothing else (V24: a forked or rewound lead has a parent_session_id too);
    process.start's cwd as `workdir` (K3), file_path absolute (both as Vibe resolves
    them; it strips the path of an edit only, here write_file's too), a spawn's
    instructions and message as the one `prompt` a brief is looked for in. The keys
    Vibe sends stay."""
    tool: str = hook.base._field(data, "tool_name")
    sid: str = hook.base._field(data, "session_id")
    given: object = data.get("tool_input")
    inp: dict[str, object] = dict(given) if isinstance(given, dict) else {}
    cwd: str = hook.base._field(data, "cwd") or os.getcwd()
    if tool == "process.start":
        inp["workdir"] = os.path.expanduser(
            hook.base._field(data, "tool_input", "cwd").strip()
        )
    elif tool in ("file_system.write_file", "file_system.edit"):
        path: str = hook.base._field(data, "tool_input", "file_path").strip()
        inp["file_path"] = (
            os.path.join(cwd, os.path.expanduser(path)) if path else ""
        )
    elif tool == "agents.spawn":
        inp["prompt"] = "\n".join(
            x for x in (hook.base._field(data, "tool_input", "instructions"),
                        hook.base._field(data, "tool_input", "message")) if x
        )
    out: dict[str, object] = {
        **data, "tool_name": VIBE_TOOLS.get(tool, tool), "tool_input": inp,
        "agent_id": sid if sid.startswith("child-") else "",
    }
    return out


def _vibe_texts(raw: str) -> tuple[str, str, str]:
    """(deny reason, context for the model, message for the user) of what one handler
    printed: its JSON object, or plain text, which is context. `_deny` leaves no ask
    under Vibe; one would count as a deny."""
    data: dict[str, object] | None = (
        hook.base._json_obj(raw.encode("utf-8", "replace"))
        if raw.startswith("{")
        else None
    )
    if data is None:
        return "", raw.strip("\n"), ""
    reason: str = hook.base._field(
        data, "hookSpecificOutput", "permissionDecisionReason"
    )
    return (
        reason, hook.base._field(data, "hookSpecificOutput", "additionalContext"),
        hook.base._field(data, "systemMessage"),
    )


def _vibe_write_guard(data: dict[str, object]) -> int:
    """process.write: text typed into a running background process, a way around every
    shell rule (C6). A worker in a ledger repo types none (VIBE_TYPED). Else the text,
    or the decoded bytesBase64, is judged as a shell line in an unknown folder: a
    delete, a ledger write and an ask are refused. Text the guard cannot read (an open
    quote) is judged by delete words alone, as a line over MAX_CMD: `it's done` passes,
    `rm x; echo it's` does not, nor does the harmless `it's clean` (the cost). Bytes
    that are no text are refused. A control key passes, and one typed before a word is
    a space, as is a terminal escape sequence (an arrow key, the marks of a bracketed
    paste), so it hides no `rm` (Enter, \\r, ends a line). Ceilings: a line split over
    two calls; editing keys are not played; an unreadable ledger write or ask; a
    worker's waste.sh line outside a ledger repo; code typed into a running Python
    (`os.remove('x')`, `open('pm/ledger.jsonl', 'w')`), as for code on stdin."""
    raw: str = hook.base._field(data, "tool_input", "bytesBase64")
    text: str = hook.base._field(data, "tool_input", "text")
    if not raw and not text:
        return 0
    ledger: bool = hook.base._ledger_root(hook.base._project(data)) is not None
    if ledger and hook.base._teammate(data):
        return hook.base._deny(VIBE_TYPED)
    if raw:
        import base64  # only this call pays for it

        try:
            text += base64.b64decode(raw, validate=True).decode("utf-8")
        except ValueError:  # no base64 (binascii.Error), or no UTF-8
            return hook.base._deny(VIBE_BYTES)
    line: str = re.sub(
        r"\x1b(?:\[[0-?]*[A-Z~]|O[A-Z])|[\x00-\x08\x0b-\x1f\x7f]", " ",
        text.replace("\r", "\n"),
    )
    kind, why, _, loses = hook.delete._verdict(line, False, ledger)
    if kind == "ledger":
        return hook.base._deny(hook.base._guarded_reason(why))
    if kind == "deny" or (
        kind == "unread" and re.search(hook.delete.BIG_DEL, line, re.A)
    ):
        return hook.delete._delete_deny()
    return hook.base._deny(why, "ask", loses) if kind == "ask" else 0


def _vibe_count(data: dict[str, object]) -> int | None:
    """How often Vibe compacted this session (V17): `compaction_count` in <transcript_
    path>/generations/<generation of CURRENT>/checkpoint.json. An internal format of
    Vibe 3.2.3 (V20): None when anything there is missing or looks different."""
    store: str = hook.base._field(data, "transcript_path")
    if not store:
        return None
    try:
        now: dict[str, object] | None = hook.base._json_obj(
            Path(store, "CURRENT").read_bytes()
        )
        name: str = hook.base._field(now or {}, "generation")
        if not re.fullmatch(r"[0-9]+", name):
            return None
        state: dict[str, object] | None = hook.base._json_obj(
            Path(store, "generations", name, "checkpoint.json").read_bytes()
        )
    except OSError:
        return None
    n: object = (state or {}).get("compaction_count")
    return n if type(n) is int and n >= 0 else None  # a bool is an int too


def _vibe_compacted(data: dict[str, object], start: bool = False) -> bool:
    """The session was compacted since the last call (W5, D-511: Vibe has no event for
    it). The count is kept in <cache>/research-kit/vibe/count-<session id>.json; none
    kept (an old session) or a lower one now (a rewind) only stores it. At `start` a
    kept count below Vibe's stays as it is: compacted, quit and resumed, the session
    is told with its next prompt, once (D-524). Every prompt writes the count, so a
    session in use is not pruned; one resumed after 30 days counts as old. A count
    that cannot be stored is no news: better silent than the same text with every
    prompt."""
    n: int | None = _vibe_count(data)
    path: Path | None = hook.base._cache_file(
        "vibe", "count-", hook.base._field(data, "session_id")
    )
    if n is None or path is None:
        return False
    kept: object = hook.base._cached(path).get("count")
    news: bool = isinstance(kept, int) and n > kept
    if (start and news) or not hook.base._write_json(path, {"count": n}):
        return False
    return news


def _vibe_record(data: dict[str, object], lead: str) -> bool:
    """K1: <cache>/research-kit/vibe/<RK_VIBE_PID>.json = {"session": `lead`}, written
    when it differs: ledger.model.vibe_session finds it from Vibe's shell, whose parent
    the same process is (V15). True when the file names `lead` now."""
    pid: str = os.environ.get("RK_VIBE_PID", "")
    path: Path | None = hook.base._cache_file("vibe", "", pid)
    if not (lead and path and re.fullmatch(r"[1-9][0-9]*", pid)):
        return False
    return hook.base._cached(path).get("session") == lead or hook.base._write_json(
        path, {"session": lead}
    )


def _vibe_prune() -> None:
    """At session start: the records of processes that no longer run go, and what is
    older than 30 days (`_prune_kit_states`, which the other start path never reaches
    for this folder)."""
    path: Path | None = hook.base._cache_file("vibe", "", "0")
    if path is None:
        return
    hook.base._prune_kit_states(path.parent)
    if hook.base.WINDOWS:  # os.kill(pid, 0) is no test there: it signals the process
        return
    for f in path.parent.glob("*.json"):
        if not re.fullmatch(r"[0-9]+", f.stem):
            continue
        try:
            os.kill(int(f.stem), 0)
        except (ProcessLookupError, OverflowError, ValueError):  # gone, or no pid
            with contextlib.suppress(OSError):
                f.unlink()
        except OSError:  # it runs, under another user
            continue
