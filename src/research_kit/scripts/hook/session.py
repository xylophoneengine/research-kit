"""A prompt of the session: what a hook adds to it, and recall, which looks up the
ledger for it.

A part of the hooks: __init__.py lists all of them. compact.py handles the start of a
session and both ends of a compact, records.py keeps the record of a session.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import time
from pathlib import Path

from research_kit.scripts import hook

# "compact" before a noun is an adjective ("prepare a compact table": hunt finding 8):
# without "for", the word must end the clause or be followed by now / soon / the session
_CLAUSE_END: str = (
    r"(?=\s*(?:[.,;:!?]|$)|\s+(?:now|soon|the (?:session|context|chat)\b))"
)
# "Is the layout compact now?" and "I'm stopping here to ask why" announce nothing:
# "compact now" starts a clause or follows a word that makes it a verb
COMPACT_RE: re.Pattern[str] = re.compile(
    r"get ready for (a |the )?compact|ready for compaction"
    r"|prepare for (a |the )?compact"
    r"|\bi.?m stopping here(?=\s*(?:[-.,;:!?)\n–—]|$)"
    r"|\s+(?:now|today|tonight|and|until|till|for (?:now|today|tonight|the)"
    r"|because|since|so|please|then)\b)"
    r"|prepare (a |the )?compact(ion)?" + _CLAUSE_END
    + r"|\b(?:time to|let.?s|going to|about to|ready to) compact" + _CLAUSE_END
    + r"|(?:^\s*|[-.,;:!?(&\n–—]\s*|\b(?:please|ok|okay|yes|so|then|now|let.?s|to|i|we"
    r"|you|i.?ll|we.?ll|i.?m|we.?re|will|should|must|can|and|me|just|gonna)\s+)"
    r"compact(?:ing)? (?:now|soon)\b|\b(?:am|are) compacting (?:now|soon)\b",
    re.I,
)
# search.hook_texts.KIT_CALL's copy: a prompt that starts a skill of the kit, in any
# tool's form
KIT_CALL: re.Pattern[str] = re.compile(
    r"[/@$](?:research-kit:)?(?:rk(?:-[a-z]+)*|research-kit|s-comp"
    r"|surviving-compaction|browser|team|waste|zotero)(?!\S)"
)
# how a prompt starts that no user typed (D-640): Claude Code's message of another agent
# or session (with or without its first line), its notice of a finished background task,
# its own go-on after a usage limit; Vibe's message of another session. Only these: a
# user's text may start with a tag as well (a pasted text, a command)
NOT_TYPED: re.Pattern[str] = re.compile(
    r"(?:(?:Another Claude|A peer) session sent a message[^\n]*\n\s*)?"
    r"<(?:agent-message|cross-session-message|teammate-message|task-notification"
    r"|session_message)[\s>]"
    r"|\[SYSTEM NOTIFICATION - NOT USER INPUT\]"
    r"|Your claude\.ai usage limit has reset\. Continue the task"
)

# ---- recall (v0.3 context injection, design 3.7) ------------------------------------


def pointers(
    call: hook.base.Call, root: str, sid: str, kind: str, budget: int, text: str
) -> str:
    """`rk pointers` (I5) for this session: the text it printed, or '' when rk is
    missing, fails or outlives the wait (R9: the child is ended, nothing printed;
    rk marks a pointer as shown only after it wrote it out, DB-131). rk runs in
    `root` and finds the ledger itself (a linked worktree's main checkout, crit1 F2).
    `text` (the prompt, or the file's repo path) goes on stdin, never in argv: cmd.exe
    reparses the arguments of a batch-file rk (DB-173)."""
    args: list[str] = ["pointers", "--kind", kind, "--budget", str(budget)]
    rc, out = call.rk(
        args, root, merge=False, sid=sid,
        # rk cuts recall at _wait() itself; the second more lets its cut decide, so a
        # pointer rk wrote and marked shown is read (DB-131; crit1 m2, blind9 F2)
        stdin=text, timeout=_wait() + 1,
    )
    return out.rstrip("\n") if rc == 0 else ""


def _wait() -> float:
    """RECALL_WAIT, or RK_RECALL_WAIT (`seconds`)."""
    return hook.base.seconds("RK_RECALL_WAIT", hook.constants.RECALL_WAIT)


def recall_off(root: str) -> bool:
    """RK_RECALL=off, or pm/config.json "recall": "off": no prompt or file pointers,
    no stop of a question. rk asks the same itself (`_recall_off` in
    search/hook_texts.py): one function for both would make each tool call load a part
    of the ledger, or each rk pointers this file."""
    if os.environ.get("RK_RECALL", "").strip().lower() == "off":
        return True
    try:
        cfg: object = json.loads(
            (Path(hook.base.pm_root(root)) / "pm" / "config.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and str(cfg.get("recall", "")).lower() == "off"


# ---- prompt -------------------------------------------------------------------------


def prompt(call: hook.base.Call) -> int:
    """`rk hook prompt`: prints what the session is told with the user's prompt: how to
    get ready for a compact it announces, a new kit (R18), a compact under way, then
    the pointers to decisions."""
    data: dict[str, object] = call.stdin_json() or {}
    text: str = hook.base.field(data, "prompt")
    sid: str = hook.base.hook_sid(data)
    lines: tuple[str, ...] = (
        _announced(text),
        hook.kit_version.kit_notice(sid, hook.base.field(data, "transcript_path")),
        take_mark(data),
    )
    said: str = "\n".join(x for x in lines if x)
    # R6 (D-297): the user sees the install line with each prompt
    if not hook.base.rk_bin():
        out: dict[str, object] = {"systemMessage": hook.constants.INSTALL}
        if said:
            out["hookSpecificOutput"] = {
                "hookEventName": "UserPromptSubmit", "additionalContext": said,
            }
        print(json.dumps(out))
        return 0
    for x in (said, _prompt_pointers(call, data, text, sid)):
        if x:
            print(x)
    return 0


def _announced(text: str) -> str:
    """The line that asks for the handoff when prompt `text` announces a compact, else
    ''; a long text only mentions one."""
    if not text or len(text) >= 300 or not COMPACT_RE.search(text):
        return ""
    how: str = (
        "run the Prepare steps of rk guide compaction."
        if hook.base.harness_name() in hook.constants.STDIN_CWD
        else 'invoke the Skill tool with skill "research-kit:surviving-compaction" '
        "and run its Prepare steps."
    )
    return (
        "[surviving-compaction] The user announced a compact. Before anything else, "
        f"{how}"
    )


def _prompt_pointers(
    call: hook.base.Call, data: dict[str, object], text: str, sid: str
) -> str:
    """3.7 (c): the pointers for prompt `text` (commands too); the same call marks the
    user's turn (D-640). '' for a text no user typed, a teammate, no session id, recall
    off, or a folder without a ledger. A short prompt that starts no skill of the kit is
    not looked up, it only marks the turn: no call under Codex, which stops no
    question."""
    root: str = hook.base.kit_root(hook.base.project(data))
    typed: str = text.strip()
    short: bool = len(typed) < 12 and not KIT_CALL.match(typed)
    if (
        not typed or NOT_TYPED.match(typed) or (short and hook.base.is_codex())
        or not sid
        or not hook.base.has_ledger(hook.base.pm_root(root))
        or recall_off(root) or call.teammate(data)
    ):
        return ""
    return pointers(call, root, sid, "prompt", 600, "" if short else text[:2000])


# ---- a mark of an older rk (T-549, ended by D-728) ----------------------------------

# rk 0.3.9's PreCompact left a mark with a line that the next prompt or tool call says
# once. Nothing writes one now: a background compact loses nothing that needs the line.

MARK_SECONDS: int = 3600  # an older mark: the session was closed in between


def mark_path(data: dict[str, object]) -> Path | None:
    """This session's mark file; None outside Claude Code, for a subagent's call (it
    carries the lead's session id) and without a usable id or home."""
    if hook.base.harness_name() in hook.constants.STDIN_CWD or hook.base.field(
        data, "agent_id"
    ):
        return None
    return hook.base.cache_file("sessions", "compact-", hook.base.hook_sid(data))


def take_mark(data: dict[str, object]) -> str:
    """Remove this session's mark and give its line, so it is said once; '' for none,
    an old one or any error."""
    path: Path | None = mark_path(data)
    if path is None:
        return ""
    mine: Path = path.with_name(f".{path.name}.{os.getpid()}.tmp")  # pruned if left
    try:
        # parallel calls: only one rename works, while on macOS each unlink may
        os.rename(path, mine)
        age: float = time.time() - mine.stat().st_mtime
        raw: str = mine.read_text(encoding="utf-8")
        mine.unlink()
        got: object = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return ""
    line: object = got.get("line") if isinstance(got, dict) else None
    return line if isinstance(line, str) and age <= MARK_SECONDS else ""


def with_mark(out: str, data: dict[str, object]) -> str:
    """The pre-tool output with the mark's line. Anything but no output or a pure
    additionalContext (a refusal, a question) stays as it is, and so does the mark."""
    context: str | None = _pure_context(out) if out else ""
    line: str = "" if context is None else take_mark(data)
    if not line:
        return out
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        hook.base.add_context("\n".join(x for x in (context, line) if x))
    return buf.getvalue()


def _pure_context(out: str) -> str | None:
    """The additionalContext of pre-tool output that holds nothing else, else None."""
    try:
        got: object = json.loads(out)
    except ValueError:
        return None
    if not isinstance(got, dict) or set(got) != {"hookSpecificOutput"}:
        return None
    spec: object = got["hookSpecificOutput"]
    if not isinstance(spec, dict) or set(spec) != {
        "hookEventName", "additionalContext"
    }:
        return None
    return str(spec["additionalContext"])
