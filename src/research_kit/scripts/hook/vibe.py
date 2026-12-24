"""Mistral Vibe: its input and output, its text typed into a process.

One translation in, one out: the rules of the other parts see Claude Code's shapes and
know nothing of Vibe's. The plugin's hooks file names exactly the tools of VIBE_TOOLS.
`_vibe_main`, which runs the other parts, is in main.py.
A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path

from research_kit.scripts import hook
from research_kit.scripts.hook import guard

VIBE_TYPED: str = (
    "Hand it to the lead: a teammate types no text into a running process, the guards "
    "cannot follow it there. Put the text as a plain line in a file, say which process "
    "it is for, send the path, go on with what does not wait. A control key passes."
)
VIBE_BYTES: str = (
    "process.write with bytesBase64: this is no base64 of a UTF-8 text, so the guard "
    "cannot read what it types. Send it as text."
)


# ---- the input ----------------------------------------------------------------------


def _vibe_in(data: dict[str, object]) -> dict[str, object]:
    """Vibe's hook input in Claude Code's shape: tool_name by VIBE_TOOLS (another tool
    keeps its name), tool_input by `_vibe_tool_input`; agent_id = session_id for a
    worker, which is a `child-` session and nothing else (V24: a forked or rewound lead
    has a parent_session_id too). The keys Vibe sends stay."""
    tool: str = hook.base._field(data, "tool_name")
    sid: str = hook.base._field(data, "session_id")
    return {
        **data,
        "tool_name": hook.constants.VIBE_TOOLS.get(tool, tool),
        "tool_input": _vibe_tool_input(data, tool),
        "agent_id": sid if sid.startswith("child-") else "",
    }


def _vibe_tool_input(data: dict[str, object], tool: str) -> dict[str, object]:
    """The tool_input with the keys the guards read: process.start's cwd as `workdir`
    (K3), file_path absolute (both as Vibe resolves them; it strips the path of an edit
    only, here write_file's too), a spawn's instructions and message as the one
    `prompt` a brief is looked for in."""
    given: object = data.get("tool_input")
    inp: dict[str, object] = dict(given) if isinstance(given, dict) else {}
    if tool == "process.start":
        inp["workdir"] = os.path.expanduser(
            hook.base._field(data, "tool_input", "cwd").strip()
        )
    elif tool in ("file_system.write_file", "file_system.edit"):
        path: str = hook.base._field(data, "tool_input", "file_path").strip()
        cwd: str = hook.base._field(data, "cwd") or os.getcwd()
        inp["file_path"] = os.path.join(cwd, os.path.expanduser(path)) if path else ""
    elif tool == "agents.spawn":
        texts: list[str] = [
            hook.base._field(data, "tool_input", k) for k in ("instructions", "message")
        ]
        inp["prompt"] = "\n".join(x for x in texts if x)
    return inp


def lead_of(data: dict[str, object]) -> str:
    """The id of the lead's session, for a worker its parent's; '' for a worker's
    worker, whose lead is not named here."""
    worker: str = hook.base._field(data, "agent_id")
    sid: str = hook.base._field(data, "parent_session_id" if worker else "session_id")
    return "" if sid.startswith("child-") else sid


def events(event: str, data: dict[str, object]) -> list[str]:
    """The events to handle for Vibe's `event`: a prompt after a compaction gets the
    state file and the compaction text first."""
    if event == "start":
        _vibe_compacted(data, start=True)  # says nothing: the next prompt does (D-524)
    elif event == "prompt" and _vibe_compacted(data):
        return ["pre-compact", "post-compact", "prompt"]
    return [event]


def judged(raw: dict[str, object], counted: bool) -> bool:
    """Whether the guards have a rule for the tool call `raw`. A question is stopped
    only when a search in Vibe's shell counts for this session (`counted`)."""
    tool: str = hook.constants.VIBE_TOOLS.get(hook.base._field(raw, "tool_name"), "")
    return counted if tool == "AskUserQuestion" else bool(tool)


# ---- the answer ---------------------------------------------------------------------


def _vibe_texts(raw: str) -> tuple[str, str, str]:
    """(deny reason, context for the model, message for the user) of what one handler
    printed: its JSON object, or plain text, which is context. `Call.deny` leaves no ask
    under Vibe; one would count as a deny."""
    data: dict[str, object] | None = None
    if raw.startswith("{"):
        data = hook.base._json_obj(raw.encode("utf-8", "replace"))
    if data is None:
        return "", raw.strip("\n"), ""
    return (
        hook.base._field(data, "hookSpecificOutput", "permissionDecisionReason"),
        hook.base._field(data, "hookSpecificOutput", "additionalContext"),
        hook.base._field(data, "systemMessage"),
    )


def answer(event: str, printed: list[str]) -> dict[str, object]:
    """What the handlers of `event` printed as one object in Vibe's form (V7), {} for
    nothing to say: {"decision": "deny", "reason"} for a tool call; else
    {"hook_specific_output": {"additional_context"}, "system_message"}, each when there
    is one."""
    reason, context, message = (
        "\n".join(x for x in part if x) for part in zip(*map(_vibe_texts, printed))
    )
    if event == "pre-tool":
        return {"decision": "deny", "reason": reason} if reason else {}
    if event == "start" and context and not message:  # the visible sign (W2)
        name: str = f"research-kit {hook.base._plugin_version()}".rstrip()
        message = f"{name}: session start block loaded"
    out: dict[str, object] = {}
    if context:
        out["hook_specific_output"] = {"additional_context": context}
    if message:
        out["system_message"] = message
    return out


# ---- text typed into a process ------------------------------------------------------


def _vibe_write_guard(call: hook.base.Call, data: dict[str, object]) -> int:
    """process.write: text typed into a running background process, a way around every
    shell rule (C6). A worker in a ledger repo types none (VIBE_TYPED). Else the text,
    or the decoded bytesBase64, is judged as a shell line in an unknown folder: a
    delete, a ledger write and an ask are refused. Text the guard cannot read (an open
    quote) is judged by delete words alone, as a line over MAX_CMD: `it's done` passes,
    `rm x; echo it's` does not, nor does the harmless `it's clean` (the cost). Bytes
    that are no text are refused. A control key passes. Ceilings: a line split over
    two calls; editing keys are not played; an unreadable ledger write or ask; a
    worker's waste.sh line outside a ledger repo; code typed into a running Python
    (`os.remove('x')`, `open('pm/ledger.jsonl', 'w')`), as for code on stdin."""
    raw: str = hook.base._field(data, "tool_input", "bytesBase64")
    text: str = hook.base._field(data, "tool_input", "text")
    if not raw and not text:
        return 0
    ledger: bool = hook.base._ledger_root(hook.base._project(data)) is not None
    if ledger and call.teammate(data):
        return call.deny(VIBE_TYPED)
    if raw:
        import base64  # only this call pays for it

        try:
            text += base64.b64decode(raw, validate=True).decode("utf-8")
        except ValueError:  # no base64 (binascii.Error), or no UTF-8
            return call.deny(VIBE_BYTES)
    line: str = _typed_line(text)
    kind, why, _, loses = guard.delete._verdict(call, line, False, ledger)
    if kind == "ledger":
        return call.deny(hook.base._guarded_reason(why))
    if kind == "deny" or (
        kind == "unread" and re.search(hook.constants.BIG_DEL, line, re.A)
    ):
        return guard.delete._delete_deny(call)
    return call.deny(why, "ask", loses) if kind == "ask" else 0


def _typed_line(text: str) -> str:
    """`text` as the shell gets it. A control key typed before a word is a space, as is
    a terminal escape sequence (an arrow key, the marks of a bracketed paste), so it
    hides no `rm`; Enter (\\r) ends a line."""
    return re.sub(
        r"\x1b(?:\[[0-?]*[A-Z~]|O[A-Z])|[\x00-\x08\x0b-\x1f\x7f]", " ",
        text.replace("\r", "\n"),
    )


# ---- a compaction, and the session's record -----------------------------------------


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
    when it differs: core.model.vibe_session finds it from Vibe's shell, whose parent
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
    if hook.constants.WINDOWS:  # os.kill(pid, 0) is no test there: it signals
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
