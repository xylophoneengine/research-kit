"""A prompt of the session: what a hook adds to it, and recall, which looks up the
ledger for it.

A part of the hooks: __init__.py lists all of them. start.py handles the start of a
session, compact.py both ends of a compact, records.py keeps the record of a session.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from research_kit.scripts import hook

# a prompt that is nothing but the news of a compact: a text that says more may only
# speak of one ("is the index ready for compaction or does it need a vacuum")
COMPACT_RE: re.Pattern[str] = re.compile(
    r"(?:(?:ok|okay|yes|please)\W+)*"
    r"(?:(?:(?:get )?ready|prepare) for (?:a |the )?compact(?:ion)?"
    r"|prepare (?:a |the )?compact(?:ion)?"
    r"|(?:(?:it.?s )?time to |let.?s )compact|compact now"
    r"|i.?m stopping here(?: for (?:now|today|tonight))?)"
    r"(?:\W+(?:now|please|ok|okay|thanks))*\W*",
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
    """`rk pointers` (I5) for this session: the text it printed, or '' when rk
    fails or outlives the wait (R9: the child is ended, nothing printed;
    rk marks a pointer as shown only after it wrote it out, DB-131). rk runs in
    `root` and finds the ledger itself (a linked worktree's main checkout, crit1 F2).
    `text` (the prompt, or the file's repo path) goes on stdin, never in argv: cmd.exe
    reparses the arguments of a batch-file rk (DB-173)."""
    args: list[str] = ["pointers", "--kind", kind, "--budget", str(budget)]
    rc, out = call.rk(
        args, root, merge=False, sid=sid,
        # rk cuts recall at _wait() itself; the second more lets its cut decide, so a
        # pointer rk wrote and marked shown is read (DB-131; crit1 m2, blind9 F2)
        stdin=text, most=_wait() + 1,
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
            Path(hook.base.repo_of(root) or root, "pm", "config.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and str(cfg.get("recall", "")).lower() == "off"


# ---- prompt -------------------------------------------------------------------------


def prompt(call: hook.base.Call) -> int:
    """`rk hook prompt`: prints what the session is told with the user's prompt: how to
    get ready for a compact it announces, a new kit (R18), then the pointers to
    decisions."""
    data: dict[str, object] = call.stdin_json() or {}
    text: str = hook.base.field(data, "prompt")
    sid: str = hook.base.hook_sid(data)
    for x in (
        _announced(text), hook.kit_version.kit_notice(sid),
        _prompt_pointers(call, data, text, sid),
    ):
        if x:
            print(x)
    return 0


def _announced(text: str) -> str:
    """The line that asks for the handoff when prompt `text` announces a compact, else
    ''."""
    if not COMPACT_RE.fullmatch(text.strip()):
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
    root: str | None = hook.base.ledger_root(hook.base.project(data))
    typed: str = text.strip()
    short: bool = len(typed) < 12 and not KIT_CALL.match(typed)
    if (
        not typed or NOT_TYPED.match(typed) or (short and hook.base.is_codex())
        or not sid or root is None or recall_off(root) or call.teammate(data)
    ):
        return ""
    return pointers(call, root, sid, "prompt", 600, "" if short else text[:2000])
