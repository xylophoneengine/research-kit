"""Both ends of a compact.

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import calendar
import contextlib
import io
import json
import os
import re
import time
from typing import NamedTuple

from research_kit.scripts import hook

# ---- which kind of compact it was (D-728) -------------------------------------------

# Claude Code compacts in two ways. In the old one the session stands still from the
# PreCompact hook to the SessionStart hook. In the new one the agent goes on working
# while the summary is made, and what it wrote meanwhile is kept word for word. The hook
# input does not name the kind, and the log's own word for it (compactMetadata.
# precomputed) is written only after the SessionStart hook has ended.

LOG_TAIL: int = 2_000_000  # bytes read at the end of a session log, which can be huge


def _went_on(log: str, state: str) -> bool:
    """Whether the agent of session log `log` answered after the PreCompact hook wrote
    the state file `state`; False when the log or the file's stamp cannot be read."""
    try:
        began: int = calendar.timegm(
            time.strptime(os.path.basename(state)[5:21], "%Y%m%dT%H%M%SZ")
        )
        with open(log, "rb") as fh:
            fh.seek(max(0, os.fstat(fh.fileno()).st_size - LOG_TAIL))
            lines: list[bytes] = fh.read().split(b"\n")
    except (OSError, ValueError):
        return False
    # the stamp has no fraction of its second: from the next one on it is surely later
    since: str = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(began + 1))
    return any(_answered(line, since) for line in lines)


def _answered(line: bytes, since: str) -> bool:
    """Whether log line `line` is the session agent's own (not a subagent's) and not
    older than the UTC time `since`; both times are ISO text, so they sort as text."""
    if b'"assistant"' not in line:
        return False
    try:
        got: object = json.loads(line)
    except (ValueError, RecursionError):
        return False
    return (
        isinstance(got, dict) and got.get("type") == "assistant"
        and not got.get("isSidechain") and str(got.get("timestamp") or "") >= since
    )


# ---- both ends of a compact ----------------------------------------------------------


class Compact(NamedTuple):
    """A compact of the session of one hook call, as `_look_up_compact` found it, and
    what the hook before and the hook after the compact print."""

    call: hook.base.Call
    data: dict[str, object]  # the hook's input
    root: str  # the repo folder
    ledger: bool  # `root` has one
    tok: str  # the session's file token
    mine: set[str]  # every token its files can have
    newest: str  # its newest handoff file, '' for none
    when: str  # the time of that file
    claude: bool  # a session of Claude Code
    # a helper: the handoff and state files, the newest entries and the decisions are
    # its lead's, not written for it, and may hold what its order keeps from it (DB-347,
    # DB-367)
    helper: bool

    def before(self) -> None:
        """PreCompact: prints what the summary must hold."""
        # G1: a Codex PreCompact hook cannot add to the summary; opencode's summary
        # ignored the added lines in 3 of 3 compactions (C8); Vibe has no compaction
        # event, its compact is over (`_vibe_main`): the snapshot is all
        if hook.base.is_codex() or hook.base.is_opencode() or hook.base.is_vibe():
            return
        rules: list[str] = [
            f'First line of the summary: "{self._first_line()}"',
            "Quote the user's decisions and safety rules verbatim.",
            "Label every statement about a running agent, a running command or "
            'uncommitted work "unverified after compact".',
        ]
        if self.ledger:
            rules.append(
                'Keep a section "Decisions and done work": every decision the '
                "user made and every work package reported done in this "
                "conversation, one line each, with its ledger id when a receipt was "
                'shown, else "not logged".'
            )
        rules.append("End with the single next step.")
        print("Instructions for this summary (surviving-compaction hook):")
        for n, rule in enumerate(rules, 1):
            print(f"{n}. {rule}")

    def _first_line(self) -> str:
        """What the summary begins with: what to read before going on."""
        if self.helper:
            return (
                "Read your own order (the brief you were started with) again before "
                "any other step."
            )
        if self.newest:
            return (
                f"Handoff file: {self.newest} (modified {self.when}). Read it before "
                "any other step."
            )
        return (
            "No handoff file exists for this session; this summary is the only record."
        )

    def after(self) -> None:
        """SessionStart compact: prints which files to read before the next step (none
        after a background compact; a helper reads its brief after either kind), and how
        to call rk."""
        if self.helper:
            print(self._brief_line())
        else:
            state, auto = (
                hook.handoff_files.newest_auto(self.root, self.mine)
                if self.ledger else ("", False)
            )
            if not (auto and self._in_background(state)):
                self._print_checks(state, auto)
        if self.ledger:
            hook.start.rk_lines()

    def _brief_line(self) -> str:
        """The line that sends a helper to its own brief, with the newest one under its
        name when that is known and has one: an earlier helper, or one of another
        session, can have had the name."""
        name: str = self.call.teammate_name(self.data) if self.claude else ""
        path: str = hook.handoff_files.brief_of(self.root, name) if name else ""
        who: str = f"You are {name or 'a helper of the main session'}"
        where: str = (
            f" The newest brief under your name: {path} (one with another task number "
            "than yours is not yours)."
        ) if path else ""
        return (
            f"[surviving-compaction] Context was just compacted. {who}; read your "
            f"brief again before your next step.{where} The lead's handoff file is not "
            "for you. Treat statements in the summary about running commands and "
            "uncommitted work as unverified; check them before acting."
        )

    def _in_background(self, state: str) -> bool:
        """Whether the automatic compact that wrote `state` was made while the session
        went on (`_went_on`). False outside Claude Code."""
        log: str = hook.base.field(self.data, "transcript_path")
        return self.claude and _went_on(log, state)

    def _print_checks(self, state: str, auto: bool) -> None:
        """Prints what to read and check after a compact that cost the session its
        messages; `state`: its state file or '', `auto`: that file's trigger."""
        print(self._handoff_line())
        # opencode says it after the compact, not to the hook before it
        auto = auto or (
            self.ledger and hook.base.field(self.data, "trigger") == "auto"
        )
        if auto:
            print("[surviving-compaction] This compact was automatic: the program "
                  "started it, not the user. Say so in your first line to the user, "
                  "and that no /compact is needed now.")
        if state:
            print(self._state_line(state))

    def _handoff_line(self) -> str:
        """The line that names the handoff file and how to resume, or says that none
        was found and where."""
        if self.newest:
            how: str = (
                "read the handoff file and run the Resume steps of rk guide compaction"
                if hook.base.harness_name() in hook.constants.STDIN_CWD
                else "invoke the research-kit:surviving-compaction skill "
                "with the Skill tool and run its Resume steps"
            )
            return (
                "[surviving-compaction] Context was just compacted. Before answering "
                f"or taking any next step, {how}. Handoff file: {self.newest} "
                f"(modified {self.when})."
            )
        where: str = (
            f"in {hook.handoff_files.compact_dir(self.root)}"
            if hook.handoff_files.has_pm(self.root)
            else f"under {self.root}"
        )
        return (
            "[surviving-compaction] Context was just compacted and no handoff file "
            "of this session (handoff-YYYY-MM-DD-<token>.md, token: "
            f"{self.tok or 'none, no session id'}) was found {where}. Treat statements "
            "in the summary about running agents, running commands and "
            "uncommitted work as unverified; check them before acting."
        )

    def _state_line(self, path: str) -> str:
        """The line that names the state file `path`, who wrote it and how old it is."""
        stamp: str = os.path.basename(path)[5:21]  # auto-<stamp>[-<token>].md
        pre: str = "pre-compact" if hook.base.is_opencode() else "PreCompact"
        # the summary can be made in advance, minutes before the compact
        by, at, late = (
            ("now, after the compaction", "now", "") if hook.base.is_vibe()
            else (f"by this compact's {pre} hook", "that time, not of the compact",
                  " The summary may be as old and may miss what came after: "
                  "check the newest messages, the handoff file and git.")
        )
        return (
            f"[surviving-compaction] State file written {by} (stamp {stamp}; "
            f"ledger lists and git status as of {at}, machine-made): {path}. Read "
            f"it next to the handoff file.{late}"
        )


def _look_up_compact(
    call: hook.base.Call,
    data: dict[str, object],
    root: str,
    sid: str,
    has_ledger_file: bool,
    tok: str = "",
) -> Compact:
    """The compact of session `sid` with its newest handoff file. This takes time: it
    runs rk for the token when `tok` does not give it, looks through the folders of the
    handoff files, and can wait two seconds for ps (`Call.teammate`)."""
    short: str = hook.base.sid_token(sid)
    if not tok:
        tok = (
            hook.handoff_files.file_token(call, root, sid)
            if has_ledger_file else short
        )
    mine: set[str] = {tok, short} - {""}
    # a session with an id never takes a token-less file: that is an older kit's or a
    # session without an id's, maybe weeks old (hunt finding 1; DB-113 F4: auto files)
    files: list[tuple[str, str, float]] = hook.handoff_files.find_files(
        root, hook.handoff_files.HANDOFF_RE
    )
    newest, at = hook.handoff_files.pick(files, mine, legacy=not mine)
    return Compact(
        call, data, root, has_ledger_file, tok, mine, newest,
        hook.handoff_files.minute(at),
        claude=hook.base.harness_name() not in hook.constants.STDIN_CWD,
        helper=call.teammate(data),
    )


def before_compact(call: hook.base.Call) -> int:
    """`rk hook pre-compact`: writes the state file, prints what the summary must
    hold."""
    data, root, has_ledger_file, sid = hook.start.session_of(call)
    tok: str = hook.base.sid_token(sid)
    if has_ledger_file:  # rk starts once: the file's name has the token
        head: str = hook.handoff_files.auto_head(data)
        state: str = hook.handoff_files.state_file(call, root, sid, head)
        m: re.Match[str] | None = hook.handoff_files.AUTO_RE.fullmatch(
            os.path.basename(state)
        )
        tok = m[1] if m is not None and m[1] else tok
    _look_up_compact(call, data, root, sid, has_ledger_file, tok).before()
    return 0


def after_compact(call: hook.base.Call) -> int:
    """`rk hook post-compact`: prints what to read now, and the start block."""
    data, root, has_ledger_file, sid = hook.start.session_of(call)
    # SessionStart: the kit this session now runs (R18)
    hook.kit_version.note_kit_start(sid, compacted=True)
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        compact: Compact = _look_up_compact(call, data, root, sid, has_ledger_file)
        compact.after()
    return hook.start.tell_start(
        call, "helper" if compact.helper else "post", data, root, has_ledger_file,
        sid, buf.getvalue(),
    )
