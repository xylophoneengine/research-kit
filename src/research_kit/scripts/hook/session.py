"""The session: start block, compaction, records, kit notice, prompt, recall.

A part of the hooks: __init__.py lists all of them. `handoff` handles the start of a
session and both ends of a compact, `prompt` a prompt, `_note_session` keeps the record
of a session, `snapshot_main` is `rk handoff snapshot`.
"""

from __future__ import annotations

import calendar
import contextlib
import io
import itertools
import json
import os
import re
import sys
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from research_kit.scripts import constants, hook
from research_kit.scripts.ledger import core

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
WALK_TIME: float = 2.0  # seconds _files looks through a project without pm/
# search.lookup.KIT_CALL's copy: a prompt that starts a skill of the kit, in any tool's
# form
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
# handoff-<date>[-<token>].md, auto-<UTC stamp>[-<token>].md (S-6 R7: token = the code
# of the session's claimed stage, else its short token, `_sid_token`; no token: an
# older kit's file)
HANDOFF_RE: re.Pattern[str] = re.compile(
    r"handoff-[0-9]{4}-[0-9]{2}-[0-9]{2}(?:-([A-Za-z0-9_.-]+))?\.md"
)
AUTO_RE: re.Pattern[str] = re.compile(
    r"auto-[0-9]{8}T[0-9]{6}Z(?:-([A-Za-z0-9_.-]+))?\.md"
)
PRUNE: frozenset[str] = frozenset(
    {".git", "node_modules", ".build", ".worktrees", ".venv", "WASTE"}
)


# ---- recall (v0.3 context injection, design 3.7) ------------------------------------


def _pointers(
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
    """RECALL_WAIT, or RK_RECALL_WAIT (`_seconds`)."""
    return hook.base._seconds("RK_RECALL_WAIT", hook.constants.RECALL_WAIT)


def _recall_off(root: str) -> bool:
    """RK_RECALL=off, or pm/config.json "recall": "off": no prompt or file pointers,
    no stop of a question."""
    if os.environ.get("RK_RECALL", "").strip().lower() == "off":
        return True
    try:
        cfg: object = json.loads(
            (Path(hook.base._pm_root(root)) / "pm" / "config.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and str(cfg.get("recall", "")).lower() == "off"


# ---- session records (DB-265, D-532..D-535) -----------------------------------------


def _session_record(data: dict[str, object], teammate: bool) -> dict[str, object]:
    """The pm/sessions/records.jsonl line of the hook input's session, named by
    (harness, sid) (D-535). A teammate's sid is its agent_id, its parent the
    lead's id (parent_session_id, else session_id). Claude Code
    gives a named teammate's name as agent_type, agent_id `a<name>-<hex>`: that is
    its name (DB-275). opencode keeps no file: its export command instead."""
    harness: str = hook.base._harness()
    agent: str = hook.base._field(data, "agent_id").strip()
    sid: str = agent if teammate else hook.base._hook_sid(data)
    parent: str = hook.base._field(data, "parent_session_id") or hook.base._field(
        data, "session_id"
    )
    kind: str = hook.base._field(data, "agent_type")
    name: str = hook.base._field(data, "agent_name")
    named: bool = bool(kind) and agent.startswith(f"a{kind}-")
    if teammate and harness == "claude-code" and named:
        name = name or kind
    return {
        "t": datetime.now().astimezone().isoformat(timespec="seconds"),
        "sid": sid, "harness": harness, "role": "teammate" if teammate else "lead",
        "parent": parent if teammate and parent and parent != sid else None,
        "agent_id": agent or None, "name": name or None,
        "agent_type": kind or None,
        "transcript": _transcript(data, teammate) or None,
        "export": f"opencode session export {sid}" if harness == "opencode" else None,
        "cwd": hook.base._field(data, "cwd") or os.getcwd(),
    }


def _transcript(data: dict[str, object], teammate: bool) -> str:
    """Where the session's transcript is, '' when the input does not say. A lead's is
    its transcript_path (Claude Code, Codex: a file; Vibe: a folder). A teammate's is
    agent_transcript_path (SubagentStop), else under Codex at SubagentStart (the
    child's rollout; at the stop it is the parent's) and under Vibe (a child's folder)
    its transcript_path: Claude Code's is the lead's file there, so its start gets
    <lead file without .jsonl>/subagents/agent-<agent_id>.jsonl (DB-274)."""
    path: str = hook.base._field(data, "transcript_path")
    if not teammate:
        return path
    own: str = hook.base._field(data, "agent_transcript_path")
    harness: str = hook.base._harness()
    starts: bool = hook.base._field(data, "hook_event_name") == "SubagentStart"
    if own or harness == "vibe" or (harness == "codex" and starts):
        return own or path
    agent: str = hook.base._field(data, "agent_id").strip()
    if harness == "claude-code" and starts and agent and path.endswith(".jsonl"):
        return str(Path(path[:-6]) / "subagents" / f"agent-{agent}.jsonl")
    return ""


def _note_session(
    data: dict[str, object], teammate: bool, once: bool = False
) -> None:
    """Append this session's (or teammate's) record to SESSIONS_REL where a ledger is
    (D-532, D-539). A marker <cache>/research-kit/seen/<harness>-<sid>.json keeps the
    transcript written, so that nothing is written twice (`_is_noted`). `once` (a tool
    call): an existing marker ends it, one stat, before any other file is read. A
    failure is one line on stderr, never the hook's. A teammate that finds no ledger or
    fails gets a marker with "off" (DB-267): its later calls stop there, so it looks for
    the repo once and prints once. A lead tries again at its next start."""
    marker: Path | None = None
    try:
        rec: dict[str, object] = _session_record(data, teammate)
        if not rec["sid"]:  # no id: nothing to name the record by
            return
        marker = hook.base._cache_file("seen", "", f"{rec['harness']}-{rec['sid']}")
        if marker is None:
            raise ValueError(f"no plain file name or no home for id {rec['sid']!r}")
        if once and marker.exists():
            return
        if not teammate:  # a lead's start prunes markers older than 30 days
            hook.base._prune_kit_states(marker.parent)
        if _is_noted(data, rec, hook.base._cached(marker)):
            return
        seen: dict[str, object] = {"transcript": rec["transcript"] or ""}
        store: Path | None = _records_file(data)
        if store is not None:
            _append_record(store, rec)
            hook.base._write_json(marker, seen)
        elif teammate:
            hook.base._write_json(marker, {**seen, "off": "no ledger"})
    except Exception as e:  # noqa: BLE001 - a record never fails the hook (spec B)
        print(f"[research-kit] session record not written: {e}", file=sys.stderr)
        if teammate and marker is not None:
            hook.base._write_json(
                marker, {"transcript": "", "off": str(e)[:200] or "failed"}
            )


def _is_noted(
    data: dict[str, object], rec: dict[str, object], seen: dict[str, object]
) -> bool:
    """Whether record `rec` needs no line, given the marker `seen`: the transcript is
    the one written, or none (a resume); a new one is a new line (a teammate's at its
    stop). Nor does Claude Code's prompt_suggestion helper, which only stops, typeless
    (DB-273): a real child always had its start (and marker) first."""
    if seen:
        path: object = rec["transcript"]
        return bool(seen.get("off")) or not path or seen.get("transcript") == path
    return (
        rec["role"] == "teammate" and rec["harness"] == "claude-code"
        and not rec["agent_type"]
        and hook.base._field(data, "hook_event_name") == "SubagentStop"
    )


def _records_file(data: dict[str, object]) -> Path | None:
    """The file rk stage-sessions reads: the main checkout's when it holds the ledger
    (core.model.find_repo, also over a worktree's own pm/), else `_pm_root`'s; None
    without a ledger."""
    root: str = hook.base._kit_root(hook.base._project(data))
    main: str = hook.base._ledger_main(root)
    if not (main or hook.base._has_ledger(root)):
        return None
    return Path(main or hook.base._pm_root(root)) / constants.SESSIONS_REL


def _append_record(store: Path, rec: dict[str, object]) -> None:
    """Adds the line of `rec` to `store`. The folder's own .gitignore (`*`) is written
    first whenever it is missing, so no repo commits the records' home paths, synced or
    not (D-539: one mechanism, no rk sync needed)."""
    store.parent.mkdir(exist_ok=True)
    ignore: Path = store.parent / ".gitignore"
    if not ignore.is_file():
        ignore.write_text("*\n", encoding="utf-8")
    fd: int = os.open(  # one write of one line: appends do not interleave
        store, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600,
    )
    try:
        os.write(fd, (json.dumps(rec) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


# ---- handoff and state files --------------------------------------------------------


def _compact_dir(root: str) -> Path:
    """The folder of the handoff and state files of the session's repo."""
    return Path(hook.base._pm_root(root)) / "pm" / "handoffs" / "compact"


def _token(call: hook.base.Call, root: str, sid: str) -> str:
    """This session's file token (`rk token`: its claimed stage's code, else its
    short token, `_sid_token`); the short token when rk cannot tell (no ledger, an
    older rk, rk missing); '' without an id."""
    if not sid:
        return ""
    rc, out = call.rk(["token"], root, merge=False, sid=sid)
    tok: str = out.strip() if rc == 0 else ""
    return tok if re.fullmatch(r"[A-Za-z0-9_.-]+", tok) else hook.base._sid_token(sid)


def _files(root: str, pat: re.Pattern[str]) -> list[tuple[str, str, float]]:
    """(path, token or '', mtime) of each file whose name fully matches `pat`, in
    pm/handoffs/compact/ only when `root` has pm/ (DB-95), else anywhere near `root`
    (`_walk`). Symlinks skipped."""
    found: list[str] = []
    if hook.base._has_pm(hook.base._pm_root(root)):
        d: Path = _compact_dir(root)
        with contextlib.suppress(OSError):
            found = [str(d / n) for n in os.listdir(d)]
    else:
        found = _walk(root)
    out: list[tuple[str, str, float]] = []
    for p in found:
        m: re.Match[str] | None = pat.fullmatch(os.path.basename(p))
        if m is None or os.path.islink(p):
            continue
        with contextlib.suppress(OSError):
            out.append((p, m.group(1) or "", os.stat(p).st_mtime))
    return out


def _walk(root: str) -> list[str]:
    """The files within 4 levels of `root` (the folder the project names), outside
    PRUNE; it ends after WALK_TIME with what it has found (a huge project, a slow
    disk)."""
    found: list[str] = []
    by: float = time.monotonic() + WALK_TIME
    for w, dirs, names in os.walk(root):
        if time.monotonic() > by:
            break
        depth: int = 0 if w == root else os.path.relpath(w, root).count(os.sep) + 1
        dirs[:] = [] if depth >= 3 else [x for x in dirs if x not in PRUNE]
        found += [os.path.join(w, n) for n in names]
    return found


def _pick(
    files: list[tuple[str, str, float]], mine: set[str], legacy: bool = True
) -> tuple[str, float]:
    """The newest (mtime; a tie: the later name) file tagged with a token in
    `mine`; none: when `legacy`, the newest without a token (an older kit's);
    ('', 0) when neither."""
    hits: list[tuple[str, str, float]] = [x for x in files if x[1] in mine]
    if not hits and legacy:
        hits = [x for x in files if x[1] == ""]
    if not hits:
        return "", 0.0
    best: tuple[str, str, float] = max(hits, key=lambda x: (x[2], x[0]))
    return best[0], best[2]


def _minute(t: float) -> str:
    """Time `t` as a text names it, to the minute."""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def _auto_head(data: dict[str, object]) -> str:
    """What the post lines need to know of a PreCompact input: `trigger: auto|manual`
    and, for a teammate's compact, `agent: <its id>`; '' when it names neither."""
    trigger: str = hook.base._field(data, "trigger")
    agent: str = hook.base._field(data, "agent_id")
    return (f"trigger: {trigger}\n" if trigger in ("auto", "manual") else "") + (
        f"agent: {agent}\n" if re.fullmatch(r"[A-Za-z0-9_-]+", agent) else ""
    )


def _newest_auto(root: str, mine: set[str], agent: str) -> tuple[str, bool]:
    """The newest auto-*.md of this session (`_pick`), only if written within the
    hour (by this compact's pre), and whether that compact was automatic; else
    ("", False). A session with an id takes only a file with its token: a token-less
    one is a session without an id's (DB-113 F4). A teammate's compact writes under
    the lead's token: only a file of the same `agent` ("" = the lead) counts."""
    fresh: list[tuple[str, str, float]] = []
    auto: set[str] = set()
    for f in _files(root, AUTO_RE):
        if time.time() - f[2] >= 3600:
            continue
        try:
            with open(f[0], encoding="utf-8", errors="replace") as fh:
                head: list[str] = [fh.readline().rstrip("\n") for _ in range(3)][1:]
        except OSError:
            continue
        whose: list[str] = [ln[7:] for ln in head if ln.startswith("agent: ")]
        if (whose or [""])[0] == agent:
            fresh.append(f)
            auto |= {f[0]} if "trigger: auto" in head else set()
    p, _ = _pick(fresh, mine, legacy=not mine)
    return p, p in auto


def _stage_handoffs(stages: str, root: str, sid: str) -> list[str]:
    """Start of a session that claims no stage (S-6 R8): for each open stage with
    a handoff file of its code, one line naming the newest and the take-over. `stages`:
    what `rk token --stages` prints. rk session-start calls this (start_text.py)."""
    rows: list[list[str]] = [ln.split() for ln in stages.splitlines()]
    rows = [r for r in rows if len(r) == 3]  # stage, its code, who claims it
    if any(who == hook.base._sid_token(sid) for _, _, who in rows):
        return []  # it has a claim: its own files are found by its token
    files: list[tuple[str, str, float]] = _files(root, HANDOFF_RE)
    lines: list[str] = []
    for stage, code, _ in rows:
        p, m = _pick(files, {code}, legacy=False)
        if p:
            lines.append(
                f"handoff {stage} {code}: {p} (modified {_minute(m)}); take over: "
                f"rk stage-claim {stage}"
            )
    return lines


# ---- the state file: rk handoff snapshot --------------------------------------------


def _rk_part(call: hook.base.Call, args: list[str], root: str) -> str:
    """`rk <args>` output for the auto state file; a line saying why when rk did not
    answer in time (DB-199: never an empty section without a word)."""
    rc, out = call.rk(args, root)
    if rc == 124:
        return f"({call.late()}: nothing from rk here)\n"
    if rc == 127 and not out:  # Call.rk found no rk
        return "(rk not found: nothing from rk here)\n"
    if rc == 127:  # Call.run: rk was found but could not be started (DB-233)
        return "(rk could not be started: nothing from rk here)\n"
    return out


def _git_part(call: hook.base.Call, root: str) -> str:
    """`git status --short` for the auto state file, or a line that says why there is
    none, not git's text."""
    # DB-214: bounded as the rk sections are (a hung git sets call.hung too: pre runs
    # no rk after this)
    # LC_ALL=C: the "not a git repository" test below reads git's English text
    rc, out = call.run(
        ["git", "-C", root, "status", "--short"],
        root,
        env={**os.environ, "LC_ALL": "C"},
        timeout=hook.base._rk_timeout(),
    )
    if rc == 0:
        return out
    if rc == 124:
        return f"({call.late('git')}: nothing from git here)\n"
    if rc == 127:
        return "(git not found: nothing from git here)\n"
    if "not a git repository" in out:
        return "(no git repository here: nothing from git)\n"
    return f"(git status failed, exit {rc}: nothing from git here)\n"


def snapshot(call: hook.base.Call, root: str, tok: str, head: str = "") -> str:
    """`rk handoff snapshot` (W3), also what `rk hook pre-compact` runs in this process:
    pm/handoffs/compact/auto-<UTC stamp>[-<token>].md with rk list, rk recent -n 30
    (the inner rk, I3, each bounded) and git status --short; its path, or '' when the
    file could not be written (a hook ignores that: any failure is silent). `head`:
    lines for `_newest_auto` right under the title (`_auto_head`)."""
    try:
        d: Path = _compact_dir(root)
        d.mkdir(parents=True, exist_ok=True)
        now: time.struct_time = time.gmtime()
        parts: list[str] = [
            f"# Auto state {time.strftime('%Y-%m-%d %H:%M:%S', now)} UTC (written by "
            "rk handoff snapshot, not hand-kept)\n", head,
            "## rk list\n", _rk_part(call, ["list"], root),
            "## rk recent -n 30\n", _rk_part(call, ["recent", "-n", "30"], root),
            "## git status --short\n", _git_part(call, root),
        ]
        tail: str = f"-{tok}" if tok else ""
        f: Path = d / f"auto-{time.strftime('%Y%m%dT%H%M%SZ', now)}{tail}.md"
        with f.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write("".join(parts))
        return str(f)
    except OSError:
        return ""


def snapshot_main(argv: list[str]) -> int:
    """`rk handoff snapshot [--token TOK]`: write the state file of this repo (the
    ledger repo found from CLAUDE_PROJECT_DIR or the current folder; in a Codex,
    opencode or Vibe session, `_harness(cli=True)`, from the current folder only),
    print its path; TOK defaults to this session's token (`rk token` for the first of
    RK_SESSION_ID, OPENCODE_SESSION_ID, CODEX_THREAD_ID, CLAUDE_CODE_SESSION_ID), none
    without a session id. Exit 1 when there is no ledger or the file cannot be
    written, 2 for a bad call."""
    if argv != ["snapshot"] and not (
        len(argv) == 3 and argv[:2] == ["snapshot", "--token"]
    ):
        print("usage: rk handoff snapshot [--token TOK]", file=sys.stderr)
        return 2
    if argv[2:] and not re.fullmatch(  # not --help
        r"[A-Za-z0-9_.][A-Za-z0-9_.-]*", argv[2]
    ):
        print("error: --token takes letters, digits, . _ - (not first)",
              file=sys.stderr)
        return 2
    # a Codex, opencode or Vibe tool shell inherits a Claude Code shell's
    # CLAUDE_PROJECT_DIR (F5, S31)
    root: str = hook.base._kit_root(
        os.getcwd() if hook.base._harness(cli=True) in hook.constants.STDIN_CWD
        else os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    )
    if not (hook.base._has_ledger(root) or hook.base._worktree_ledger(root)):
        print("error: no ledger here (pm/ledger.jsonl): nothing written",
              file=sys.stderr)
        return 1
    _use_this_rk()
    call: hook.base.Call = hook.base.Call()  # no hook: no budget its programs share
    tok: str = argv[2] if argv[2:] else _token(call, root, hook.base._env_sid())
    path: str = snapshot(call, root, tok)
    if not path:
        print("error: the state file could not be written", file=sys.stderr)
        return 1
    print(path)
    return 0


def _this_rk() -> str:
    """The program that the running rk was started as; '' when it is no file that can
    run (python3 rk.py)."""
    me: str = os.path.abspath(sys.argv[0])
    # a console script cuts .exe off
    if hook.constants.WINDOWS and os.path.isfile(me + ".exe"):
        me += ".exe"
    return me if os.path.isfile(me) and os.access(me, os.X_OK) else ""


def _use_this_rk() -> None:
    """Makes the running rk the inner rk (I3) unless RK_BIN names one, so a shell that
    ran it by path (uvx, a venv) still finds rk."""
    me: str = _this_rk()
    if me and not os.environ.get("RK_BIN"):
        os.environ["RK_BIN"] = me


# ---- a mark of an older rk (T-549, ended by D-728) ----------------------------------
# rk 0.3.9's PreCompact left a mark with a line that the next prompt or tool call says
# once. Nothing writes one now: a background compact loses nothing that needs the line.

MARK_SECONDS: int = 3600  # an older mark: the session was closed in between


def _mark_path(data: dict[str, object]) -> Path | None:
    """This session's mark file; None outside Claude Code, for a subagent's call (it
    carries the lead's session id) and without a usable id or home."""
    if hook.base._harness() in hook.constants.STDIN_CWD or hook.base._field(
        data, "agent_id"
    ):
        return None
    return hook.base._cache_file("sessions", "compact-", hook.base._hook_sid(data))


def _take_mark(data: dict[str, object]) -> str:
    """Remove this session's mark and give its line, so it is said once; '' for none,
    an old one or any error."""
    path: Path | None = _mark_path(data)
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


def _with_mark(out: str, data: dict[str, object]) -> str:
    """The pre-tool output with the mark's line. Anything but no output or a pure
    additionalContext (a refusal, a question) stays as it is, and so does the mark."""
    context: str | None = _pure_context(out) if out else ""
    line: str = "" if context is None else _take_mark(data)
    if not line:
        return out
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        hook.base._context("\n".join(x for x in (context, line) if x))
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


# ---- the start of a session and both ends of a compact ------------------------------


def _rk_lines(rk: str) -> None:
    """The start block's first line(s), I3: how the session calls rk, `rk <cmd>`
    when it is on PATH, else a shell function with the found path."""
    if hook.base._on_path(rk):
        print(
            '# [research-kit] Ledger tool: rk is on PATH; run "rk <cmd>" from the repo '
            "root, teammates add --who <name>"
        )
        return
    # The function line ends at "}" (a trailing comment would swallow a joined command).
    # The path in single quotes, a ' in it as '\'' (crit1 m6: " $ ` stay literal).
    quoted: str = "'" + rk.replace("'", "'\\''") + "'"
    print(f'rk() {{ {quoted} "$@"; }}')
    call: str = "shell" if hook.base._opencode() or hook.base._vibe() else "Bash"
    print(
        f"# [research-kit] Ledger tool: a {call} call keeps no shell state; start "
        f'each {call} call that uses "rk" with the line above joined to the command '
        'by ";" '
        "(rk() {...}; rk list); zsh does not word-split a $RK variable; run from the "
        "repo root, teammates add --who <name>"
    )


def _rk_version(call: hook.base.Call, root: str) -> tuple[int, str]:
    """(exit code, output) of `rk --version`. The rk that the hooks start is nearly
    always the one that runs this hook, which knows its version: no launch then
    (T-716)."""
    me: str = _this_rk()
    if me and os.path.realpath(me) == os.path.realpath(hook.base._rk_bin()):
        return 0, f"rk {core.model.kit_version()}\n"
    return call.rk(["--version"], root, merge=False)


def _version_line(call: hook.base.Call, root: str) -> str:
    """R7: one line when the plugin's version (its plugin.json) and `rk --version`
    differ; one line when rk fails --version or does not print `rk <version>` (not
    research-kit's rk, or too old, blind9 F4); '' when they match, the plugin's
    cannot be read, no plugin root is set (m15) or rk did not answer in time."""
    if not hook.base._plugin():
        return ""
    rc, out = _rk_version(call, root)
    m: re.Match[str] | None = re.fullmatch(r"rk (\S+)\n?", out)
    if call.hung:
        return ""
    if rc != 0 or m is None:
        return (
            f"[research-kit] rk at {hook.base._rk_bin()} is not research-kit's rk or "
            f"too old: ask the user to run {hook.constants.INSTALL_CMD}, then start a "
            "new session."
        )
    pv: str = hook.base._plugin_version()
    rv: str = m.group(1)
    if not pv or rv == pv:
        return ""
    plugin: str = (
        "the plugin: rk guide setup;"
        if hook.base._harness() in hook.constants.STDIN_CWD
        else "the plugin with /plugin,"  # a Claude Code command
    )
    return (
        f"[research-kit] the plugin is {pv} but rk is {rv}: ask the user to update "
        f'both ({plugin} rk with "uv tool upgrade research-kit"), then start a new '
        "session."
    )


def _start_lines(call: hook.base.Call, root: str, rk: str) -> None:
    """Prints the hook's own lines of a start: how to call rk, a version mismatch (R7).
    The rest of the start block comes from rk (I4)."""
    _rk_lines(rk)
    line: str = _version_line(call, root)
    if line:
        print(line)


class Compact:
    """A compact of the session of one hook call: its handoff file, and what the hook
    before and the hook after the compact print."""

    def __init__(
        self, call: hook.base.Call, data: dict[str, object], root: str, sid: str,
        ledger: bool,
    ) -> None:
        """Looks for the newest handoff file of session `sid`; `data`: the hook's
        input, `ledger`: the repo folder `root` has one."""
        self.call: hook.base.Call = call
        self.data: dict[str, object] = data
        self.root: str = root
        self.ledger: bool = ledger
        short: str = hook.base._sid_token(sid)
        self.tok: str = _token(call, root, sid) if ledger else short
        self.mine: set[str] = {self.tok, short} - {""}
        # a session with an id never takes a token-less file: that is an older kit's or
        # a session without an id's, maybe weeks old (hunt finding 1; DB-113 F4: auto
        # files)
        self.newest, at = _pick(
            _files(root, HANDOFF_RE), self.mine, legacy=not self.mine
        )
        self.when: str = _minute(at)
        self.claude: bool = hook.base._harness() not in hook.constants.STDIN_CWD
        self.teammate: bool = call.teammate(data)
        # a helper of a Claude Code session: the handoff file is its lead's, not written
        # for it, and may hold what its order keeps from it (DB-347)
        self.helper: bool = self.claude and self.teammate

    def before(self) -> None:
        """PreCompact: writes the state file, prints what the summary must hold."""
        _take_mark(self.data)
        if self.ledger:
            snapshot(self.call, self.root, self.tok, _auto_head(self.data))
        # G1: a Codex PreCompact hook cannot add to the summary; opencode's summary
        # ignored the added lines in 3 of 3 compactions (C8); Vibe has no compaction
        # event, its compact is over (`_vibe_main`): the snapshot is all
        if hook.base._codex() or hook.base._opencode() or hook.base._vibe():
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

    def after(self, rk: str) -> None:
        """SessionStart compact: prints which files to read before the next step (none
        after a background compact), and how to call `rk`."""
        state, auto = _newest_auto(
            self.root, self.mine, hook.base._field(self.data, "agent_id")
        ) if self.ledger else ("", False)
        if not (auto and self._in_background(state)):
            self._print_checks(state, auto)
        if self.ledger and rk:
            _rk_lines(rk)

    def _in_background(self, state: str) -> bool:
        """Whether the automatic compact that wrote `state` was made while the session
        went on (`_went_on`). False for a helper, which is told to read its order after
        either kind (a subagent's input names the lead's log), and outside Claude
        Code."""
        log: str = hook.base._field(self.data, "transcript_path")
        return self.claude and not self.helper and _went_on(log, state)

    def _print_checks(self, state: str, auto: bool) -> None:
        """Prints what to read and check after a compact that cost the session its
        messages; `state`: its state file or '', `auto`: that file's trigger."""
        print(self._handoff_line())
        # opencode says it after the compact, not to the hook before it
        auto = auto or (
            self.ledger and hook.base._field(self.data, "trigger") == "auto"
        )
        # a teammate has no user to tell; one in a pane has no agent_id
        if auto and not self.teammate:
            print("[surviving-compaction] This compact was automatic: the program "
                  "started it, not the user. Say so in your first line to the user, "
                  "and that no /compact is needed now.")
        if state:
            print(self._state_line(state))

    def _handoff_line(self) -> str:
        """The line that names the handoff file and how to resume, or says that none
        was found and where; a helper is sent to its own order instead."""
        if self.helper:
            return (
                "[surviving-compaction] Context was just compacted. Read your own "
                "order (the brief you were started with) again before your next step; "
                "the lead's handoff file is not for you. Treat statements in the "
                "summary about running commands and uncommitted work as unverified; "
                "check them before acting."
            )
        if self.newest:
            how: str = (
                "read the handoff file and run the Resume steps of rk guide compaction"
                if hook.base._harness() in hook.constants.STDIN_CWD
                else "invoke the research-kit:surviving-compaction skill "
                "with the Skill tool and run its Resume steps"
            )
            return (
                "[surviving-compaction] Context was just compacted. Before answering "
                f"or taking any next step, {how}. Handoff file: {self.newest} "
                f"(modified {self.when})."
            )
        where: str = (
            f"in {_compact_dir(self.root)}"
            if hook.base._has_pm(hook.base._pm_root(self.root))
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
        pre: str = "pre-compact" if hook.base._opencode() else "PreCompact"
        beside, newer = (
            ("your own order", "the newest messages") if self.helper
            else ("the handoff file", "the newest messages, the handoff file")
        )
        # the summary can be made in advance, minutes before the compact
        by, at, late = (
            ("now, after the compaction", "now", "") if hook.base._vibe()
            else (f"by this compact's {pre} hook", "that time, not of the compact",
                  " The summary may be as old and may miss what came after: "
                  f"check {newer} and git.")
        )
        return (
            f"[surviving-compaction] State file written {by} (stamp {stamp}; "
            f"ledger lists and git status as of {at}, machine-made): {path}. Read "
            f"it next to {beside}.{late}"
        )


def _with_notice(mode: str, own: str, notice: str) -> None:
    """Prints `own` and a notice about rk; at a start in the form that shows the notice
    to the user too (R6, D-297)."""
    if mode != "start":
        sys.stdout.write(own + notice + "\n")
        return
    print(json.dumps({"systemMessage": notice, "hookSpecificOutput": {
        "hookEventName": "SessionStart", "additionalContext": own + notice,
    }}))


def _rk_start(
    call: hook.base.Call, mode: str, root: str, sid: str, clear: bool, room: int
) -> str:
    """I4 (P3): the rest of the start block, from rk session-start, at most `room`
    characters; rk finds the ledger from `root`, as rk list does. When rk fails or is
    too slow, only the lines on handoff files, which it writes before all others."""
    args: list[str] = ["session-start", "--mode", mode, "--budget", str(room)]
    if clear:
        args.append("--clear")
    rc, out = call.rk(args, root, merge=False, sid=sid)
    if rc == 0:
        return out
    return "".join(itertools.takewhile(
        lambda x: x.startswith("handoff ") and x.endswith("\n"), out.splitlines(True)
    ))


def handoff(call: hook.base.Call, mode: str) -> int:
    """`rk hook start` (`mode` start), pre-compact (pre) and post-compact (post): prints
    what the session is told then, and that rk is missing or was too slow."""
    data: dict[str, object] = call.hook_input()
    root: str = hook.base._kit_root(
        hook.base._project(data) if hook.base._harness() in hook.constants.STDIN_CWD
        else os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    )
    ledger: bool = hook.base._has_ledger(root) or hook.base._worktree_ledger(root)
    sid: str = hook.base._hook_sid(data)
    if mode == "pre":
        Compact(call, data, root, sid, ledger).before()
        return 0
    _note_kit_start(sid)  # SessionStart: the kit this session now runs (R18)
    _take_mark(data)  # the compact is over: its mark goes unsaid
    if mode == "start":  # DB-265: where this session's transcript lives
        _note_session(data, teammate=False)
    rk: str = hook.base._rk_bin()
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        if mode == "post":
            Compact(call, data, root, sid, ledger).after(rk)
        elif ledger and rk:
            _start_lines(call, root, rk)
    own: str = buf.getvalue()
    if not rk:
        _with_notice(mode, own, hook.constants.INSTALL)
        return 0
    if ledger:
        clear: bool = mode == "start" and hook.base._field(data, "source") == "clear"
        own += _rk_start(call, mode, root, sid, clear, constants.CEILING - len(own))
    if call.hung:  # DB-175: an rk call ran out of time, one line says so
        _with_notice(mode, own, (
            f"[research-kit] {call.late()}: the start block is cut short. "
            f"{hook.base._slow_rk()}"
        ))
    else:
        sys.stdout.write(own)
    return 0


# ---- kit version seen at session start (R18, T-262) ---------------------------------


def _kit_state(sid: str) -> Path | None:
    """<cache>/research-kit/sessions/<sid>.json (`_cache_file`): {"version": the
    plugin's version at session start, "told": the version the notice named, '' for
    none}; None for no
    usable id or no home. Outside every repo, JSON (no pickle); one small file per
    session, pruned after 30 days at session start (DB-180, `_prune_kit_states`)."""
    return hook.base._cache_file("sessions", "", sid)


def _write_kit_state(path: Path, version: str, told: str) -> bool:
    """Write the state file (`_write_json`). `told`: the version the notice named, ''
    for none (DB-194)."""
    return hook.base._write_json(path, {"version": version, "told": told})


def _plugin_json(folder: str) -> Path:
    """The plugin.json of a plugin root, which names its version."""
    return Path(folder) / ".claude-plugin" / "plugin.json"


def _kit_now() -> tuple[str, Path]:
    """The kit version installed now and its plugin.json (D-313): what Claude Code has
    installed for this session (`_installed_kit`); no match, an unreadable file or
    another shape: this root's plugin.json (read in place, e.g. --plugin-dir). ('',
    path) when neither names a version."""
    try:
        found: tuple[str, Path] | None = _installed_kit()
    except (OSError, ValueError, RuntimeError):
        found = None
    return found or (hook.base._plugin_version(), _plugin_json(hook.base._plugin()))


def _installed_kit() -> tuple[str, Path] | None:
    """The installed kit that this session's project uses. DB-182: one entry per scope;
    the project/local entry whose projectPath is this session's project wins, else the
    nearest one (`_nearness`), else the user entry (or one without a scope, an older
    file); another project's entry is never taken."""
    entries: Iterator[dict[str, object]] = _kit_entries()
    project: Path = Path(
        os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    ).resolve()
    user: tuple[str, Path] | None = None
    near: tuple[tuple[int, int], tuple[str, Path]] | None = None  # (rank, kit)
    for e in entries:
        kit: tuple[str, Path] = str(e["version"]), _plugin_json(str(e["installPath"]))
        where: object = e.get("projectPath")
        if e.get("scope") in (None, "user"):
            user = user or kit
            continue
        if not isinstance(where, str) or not where:
            continue
        at: Path = Path(where).resolve()
        if at == project:
            return kit
        rank: tuple[int, int] | None = _nearness(at, project)
        if rank and (near is None or rank < near[0]):
            near = rank, kit
    return near[1] if near else user


def _kit_entries() -> Iterator[dict[str, object]]:
    """The research-kit@* entries of Claude Code's plugins/installed_plugins.json
    ($CLAUDE_CONFIG_DIR, else ~/.claude) with a version and an installPath next to this
    plugin root (a versioned cache folder, `.../<plugin>/<version>`, keeps its old
    plugin.json after an update)."""
    conf: str = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    data: object = json.loads(
        (Path(conf) / "plugins" / "installed_plugins.json").read_text(encoding="utf-8")
    )
    parent: Path = Path(hook.base._plugin()).resolve().parent
    plugins: object = data.get("plugins") if isinstance(data, dict) else None
    for key, entries in (plugins.items() if isinstance(plugins, dict) else ()):
        if not str(key).startswith("research-kit@") or not isinstance(entries, list):
            continue
        for e in entries:
            if not isinstance(e, dict):
                continue
            v, p = e.get("version"), e.get("installPath")
            if (
                isinstance(v, str) and v and isinstance(p, str) and p
                and Path(p).resolve().parent == parent
            ):
                yield e


def _nearness(at: Path, project: Path) -> tuple[int, int] | None:
    """How near the project folder `at` of an entry is to `project`, the lowest is the
    nearest; None for another project. DB-193: a session in a subfolder of `at`, or in
    another checkout of its repo (a linked worktree), takes that entry too, both only
    with the same git common folder (none for both counts as the same for a subfolder;
    crit5 B1: a nested repo or a plain folder above the repo is another project); the
    nearest parent folder (m1) beats the common folder."""
    common: Path | None = hook.base._git_common(project)
    if hook.base._git_common(at) != common:
        return None
    if at in project.parents:
        return 1, -len(at.parts)
    return (2, 0) if common is not None else None


def _changed_after_start(plugin_json: Path, transcript: str) -> bool:
    """D-314: plugin.json changed after the session began (the creation time of its
    transcript); False when either time cannot be read (Linux has no creation time,
    and its ctime moves with every transcript write)."""
    if not transcript:
        return False
    try:
        st: os.stat_result = os.stat(transcript)
        born: float | None = getattr(st, "st_birthtime", None)
        if born is None and os.name == "nt":
            born = st.st_ctime  # creation time on Windows
        return born is not None and os.stat(plugin_json).st_mtime > born
    except (OSError, ValueError):
        return False


def _note_kit_start(sid: str) -> None:
    """SessionStart (start, resume, clear, fork, after a compact): this session now
    runs the kit of plugin.json on disk; a later prompt compares against it. The
    same version as recorded keeps what it was told (DB-183: a compact in a
    versioned-cache folder still runs the old kit, the notice is not given again).
    A /clear starts a new session id (DB-194): the new conversation has no record
    and is told once, as it never saw the notice. Not under Codex, opencode or Vibe:
    this reads Claude Code's plugin state."""
    if hook.base._harness() in hook.constants.STDIN_CWD:
        return
    path: Path | None = _kit_state(sid)
    version: str = hook.base._plugin_version()
    if path is None or not version:
        return
    state: dict[str, object] = hook.base._cached(path)
    told: object = state.get("told") if state.get("version") == version else ""
    if _write_kit_state(path, version, told if isinstance(told, str) else ""):
        hook.base._prune_kit_states(path.parent)


def _older(a: str, b: str) -> bool:
    """Version `a` is older than `b`, by their numbers in order (0.2.10+hotfix2 is
    0.2.10.2)."""
    # ponytail: no semver pre-release order (0.3.0-rc1 counts as newer than 0.3.0)
    try:
        return [int(x) for x in re.findall(r"\d+", a)] < [
            int(x) for x in re.findall(r"\d+", b)
        ]
    except ValueError:  # a number too long for int() (Python 3.11+)
        return False


def _kit_notice(sid: str, transcript: str) -> str:
    """R18: once per session and installed version (DB-194: told about 0.5.1, a later
    0.5.2 is named too), a line when the kit installed now (`_kit_now`, D-313)
    names another version than the session saw at its start; '' otherwise. A session
    with no record yet (started before this kit) takes its own plugin root's version
    as its start; when that equals the installed one, it is told only if plugin.json
    changed after its transcript was created (D-314), else recorded silently. Quiet
    when nothing can be read or the state cannot be written (no notice rather than
    one per prompt), and when the installed kit is older than the start (DB-182).
    Not under Codex, opencode or Vibe: this reads Claude Code's plugin state."""
    # m15: no plugin root, no kit
    if hook.base._harness() in hook.constants.STDIN_CWD or not hook.base._plugin():
        return ""
    path: Path | None = _kit_state(sid)
    now, src = _kit_now()
    if path is None or not now:
        return ""
    state: dict[str, object] = hook.base._cached(path)
    old: object = state.get("version")
    told: object = state.get("told")
    if not isinstance(old, str) or not old:
        old = hook.base._plugin_version() or now
        if old == now:
            changed: bool = _changed_after_start(src, transcript)
            if not _write_kit_state(path, now, now if changed else "") or not changed:
                return ""
            return _new_kit_line(
                f"The kit on disk ({now}) changed after this session started", src
            )
    # told about this version or a newer one: quiet; a later one is named (DB-194)
    elif old == now or (isinstance(told, str) and told and not _older(told, now)):
        return ""
    if _older(now, old) or not _write_kit_state(path, old, now):
        return ""
    return _new_kit_line(
        f"The kit on disk is now {now}; this session started with {old}", src
    )


def _new_kit_line(what: str, src: Path) -> str:
    """The notice for `what`. A kit read from another folder than this root (`src`, a
    versioned cache) loads only on a restart: the line says restart, not compact
    (DB-183)."""
    here: Path = _plugin_json(hook.base._plugin())
    how: str = (
        "compact or restart the session"
        if os.path.realpath(src) == os.path.realpath(here)
        else "restart the session"
    )
    return (
        f"[research-kit] {what}. At your next stop, tell the user to {how} so the new "
        "kit's hooks, skills and rules apply."
    )


# ---- prompt -------------------------------------------------------------------------


def prompt(call: hook.base.Call) -> int:
    """`rk hook prompt`: prints what the session is told with the user's prompt: how to
    get ready for a compact it announces, a new kit (R18), a compact under way, then
    the pointers to decisions."""
    data: dict[str, object] = call.stdin_json() or {}
    text: str = hook.base._field(data, "prompt")
    sid: str = hook.base._hook_sid(data)
    lines: tuple[str, ...] = (
        _announced(text),
        _kit_notice(sid, hook.base._field(data, "transcript_path")),
        _take_mark(data),
    )
    said: str = "\n".join(x for x in lines if x)
    # R6 (D-297): the user sees the install line with each prompt
    if not hook.base._rk_bin():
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
        if hook.base._harness() in hook.constants.STDIN_CWD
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
    root: str = hook.base._kit_root(hook.base._project(data))
    typed: str = text.strip()
    short: bool = len(typed) < 12 and not KIT_CALL.match(typed)
    if (
        not typed or NOT_TYPED.match(typed) or (short and hook.base._codex()) or not sid
        or not hook.base._has_ledger(hook.base._pm_root(root))
        or _recall_off(root) or call.teammate(data)
    ):
        return ""
    return _pointers(call, root, sid, "prompt", 600, "" if short else text[:2000])
