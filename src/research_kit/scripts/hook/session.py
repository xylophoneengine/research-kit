"""The session: start block, compaction, records, kit notice, prompt, recall.

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from research_kit.scripts import constants, hook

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


# ---- recall (v0.3 context injection, design 3.7) ------------------------------


def _pointers(root: str, sid: str, kind: str, budget: int, text: str) -> str:
    """`rk pointers` (I5) for this session: the text it printed, or '' when rk is
    missing, fails or outlives the wait (R9: the child is ended, nothing printed;
    rk marks a pointer as shown only after it wrote it out, DB-131). rk runs in
    `root` and finds the ledger itself (a linked worktree's main checkout, crit1 F2).
    `text` (the prompt, or the file's repo path) goes on stdin, never in argv: cmd.exe
    reparses the arguments of a batch-file rk (DB-173)."""
    args: list[str] = ["pointers", "--kind", kind, "--budget", str(budget)]
    rc, out = hook.base._rk_run(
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


# ---- handoff ------------------------------------------------------------------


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


def _version_line(root: str) -> str:
    """R7: one line when the plugin's version (its plugin.json) and `rk --version`
    differ; one line when rk fails --version or does not print `rk <version>` (not
    research-kit's rk, or too old, blind9 F4); '' when they match, the plugin's
    cannot be read, no plugin root is set (m15) or rk did not answer in time."""
    if not hook.base._plugin():
        return ""
    rc, out = hook.base._rk_run(["--version"], root, merge=False)
    m: re.Match[str] | None = re.fullmatch(r"rk (\S+)\n?", out)
    if hook.base._HUNG[0]:
        return ""
    if rc != 0 or m is None:
        return (
            f"[research-kit] rk at {hook.base._rk_bin()} is not research-kit's rk or "
            f"too old: ask the user to run {hook.constants.INSTALL_CMD}, then start a "
            "new "
            "session."
        )
    pv: str = hook.base._plugin_version()
    rv: str = m.group(1)
    if not pv or rv == pv:
        return ""
    plugin: str = (
        "the plugin: rk guide setup;"
        if hook.base._harness() in hook.constants.STDIN_CWD
        else (
            "the plugin with /plugin,"  # a Claude Code command
        )
    )
    return (
        f"[research-kit] the plugin is {pv} but rk is {rv}: ask the user to update "
        f'both ({plugin} rk with "uv tool upgrade research-kit"), then start a new '
        "session."
    )


def _compact_dir(root: str) -> Path:
    return Path(hook.base._pm_root(root)) / "pm" / "handoffs" / "compact"


# ---- session records (DB-265, D-532..D-535) ------------------------------------


def _session_record(data: dict[str, object], teammate: bool) -> dict[str, object]:
    """The pm/sessions/records.jsonl line of the hook input's session, named by
    (harness, sid) (D-535). A lead's transcript is its transcript_path (Claude Code,
    Codex: a file; Vibe: a folder). A teammate's sid is its agent_id, its parent the
    lead's id (parent_session_id, else session_id), its transcript
    agent_transcript_path (SubagentStop), else under Codex at SubagentStart (the
    child's rollout; at the stop it is the parent's) and under Vibe (a child's folder)
    its transcript_path: Claude Code's is the lead's file there, so its start gets
    <lead file without .jsonl>/subagents/agent-<agent_id>.jsonl (DB-274). Claude Code
    gives a named teammate's name as agent_type, agent_id `a<name>-<hex>`: that is
    its name (DB-275). opencode keeps no file: its export command instead."""
    harness: str = hook.base._harness()
    agent: str = hook.base._field(data, "agent_id").strip()
    sid: str = agent if teammate else hook.base._hook_sid(data)
    parent: str = hook.base._field(data, "parent_session_id") or hook.base._field(
        data, "session_id"
    )
    path: str = hook.base._field(data, "agent_transcript_path") if teammate else ""
    own: bool = harness == "vibe" or (  # transcript_path names the teammate's own
        harness == "codex"
        and hook.base._field(data, "hook_event_name") == "SubagentStart"
    )
    if not path and (not teammate or own):
        path = hook.base._field(data, "transcript_path")
    kind: str = hook.base._field(data, "agent_type")
    name: str = hook.base._field(data, "agent_name")
    if teammate and harness == "claude-code":
        lead_file: str = hook.base._field(data, "transcript_path")
        if not path and agent and lead_file.endswith(".jsonl") and (
            hook.base._field(data, "hook_event_name") == "SubagentStart"
        ):  # DB-274: its file sits beside the lead's, known at the start
            path = str(Path(lead_file[:-6]) / "subagents" / f"agent-{agent}.jsonl")
        if not name and kind and agent.startswith(f"a{kind}-"):
            name = kind  # DB-275: a named teammate's name arrives as agent_type
    return {
        "t": datetime.now().astimezone().isoformat(timespec="seconds"),
        "sid": sid, "harness": harness, "role": "teammate" if teammate else "lead",
        "parent": parent if teammate and parent and parent != sid else None,
        "agent_id": agent or None, "name": name or None,
        "agent_type": kind or None, "transcript": path or None,
        "export": f"opencode session export {sid}" if harness == "opencode" else None,
        "cwd": hook.base._field(data, "cwd") or os.getcwd(),
    }


def _note_session(
    data: dict[str, object], teammate: bool, once: bool = False
) -> None:
    """Append this session's (or teammate's) record to SESSIONS_REL where a ledger is
    (D-532, D-539). The folder's own .gitignore (`*`) is written first whenever it is
    missing, so no repo commits the records' home paths, synced or not. A marker
    <cache>/research-kit/seen/<harness>-<sid>.json keeps the transcript written: the
    same one, or none, writes nothing (a resume); a new one a new line (a teammate's
    at its stop). `once` (a tool call): an existing marker ends it, one stat, before
    any other file is read. The file is the one rk stage-sessions reads: the main
    checkout's when it holds the ledger (core.model.find_repo, also over a worktree's
    own pm/), else `_pm_root`'s. A failure is one line on stderr, never the hook's. A
    teammate that finds no ledger or fails gets a marker with "off" (DB-267): its later
    calls stop there, so it looks for the repo once and prints once. A lead tries again
    at its next start."""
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
        path: str = str(rec["transcript"] or "")
        seen: dict[str, object] = hook.base._cached(marker)
        if seen.get("off") or (seen and (not path or seen.get("transcript") == path)):
            return
        if (  # DB-273: Claude Code's prompt_suggestion helper only stops, typeless
            teammate and rec["harness"] == "claude-code" and not seen
            and not rec["agent_type"]
            and hook.base._field(data, "hook_event_name") == "SubagentStop"
        ):  # a real child always had its start (and marker) first
            return
        root: str = hook.base._kit_root(hook.base._project(data))
        main: str = hook.base._ledger_main(root)
        if not (main or hook.base._has_ledger(root)):
            if teammate:
                hook.base._write_json(marker, {"transcript": path, "off": "no ledger"})
            return
        store: Path = Path(main or hook.base._pm_root(root)) / constants.SESSIONS_REL
        store.parent.mkdir(exist_ok=True)
        ignore: Path = store.parent / ".gitignore"
        if not ignore.is_file():  # D-539: one mechanism, no rk sync needed
            ignore.write_text("*\n", encoding="utf-8")
        fd: int = os.open(  # one write of one line: appends do not interleave
            store, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600,
        )
        try:
            os.write(fd, (json.dumps(rec) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        hook.base._write_json(marker, {"transcript": path})
    except Exception as e:  # noqa: BLE001 - a record never fails the hook (spec B)
        print(f"[research-kit] session record not written: {e}", file=sys.stderr)
        if teammate and marker is not None:
            hook.base._write_json(
                marker, {"transcript": "", "off": str(e)[:200] or "failed"}
            )


def _token(root: str, sid: str) -> str:
    """This session's file token (`rk token`: its claimed stage's code, else its
    short token, `_sid_token`); the short token when rk cannot tell (no ledger, an
    older rk, rk missing); '' without an id."""
    if not sid:
        return ""
    rc, out = hook.base._rk_run(["token"], root, merge=False, sid=sid)
    tok: str = out.strip() if rc == 0 else ""
    return tok if re.fullmatch(r"[A-Za-z0-9_.-]+", tok) else hook.base._sid_token(sid)


def _files(root: str, pat: re.Pattern[str]) -> list[tuple[str, str, float]]:
    """(path, token or '', mtime) of each file whose name fully matches `pat`, in
    pm/handoffs/compact/ only when `root` has pm/ (DB-95); without pm/ within 4
    levels of `root` (the folder the project names), outside .git,
    node_modules, .build, .worktrees, .venv and WASTE; that walk ends after WALK_TIME
    with what it has found (a huge project, a slow disk). Symlinks skipped."""
    out: list[tuple[str, str, float]] = []
    if hook.base._has_pm(hook.base._pm_root(root)):
        d: Path = _compact_dir(root)
        try:
            found: list[str] = [str(d / n) for n in os.listdir(d)]
        except OSError:
            found = []
    else:
        found = []
        by: float = time.monotonic() + WALK_TIME
        for w, dirs, names in os.walk(root):
            if time.monotonic() > by:
                break
            depth: int = 0 if w == root else os.path.relpath(w, root).count(os.sep) + 1
            dirs[:] = [] if depth >= 3 else [x for x in dirs if x not in PRUNE]
            found += [os.path.join(w, n) for n in names]
    for p in found:
        m: re.Match[str] | None = pat.fullmatch(os.path.basename(p))
        if m is None or os.path.islink(p):
            continue
        try:
            out.append((p, m.group(1) or "", os.stat(p).st_mtime))
        except OSError:
            continue
    return out


def _pick(
    files: list[tuple[str, str, float]], mine: set[str], legacy: bool = True
) -> tuple[str, float]:
    """The newest (mtime; a tie: the later name) file tagged with a token in
    `mine`; none: when `legacy`, the newest without a token (an older kit's);
    ('', 0) when neither."""
    for keep in (lambda t: t in mine, lambda t: legacy and t == ""):
        hits: list[tuple[str, str, float]] = [x for x in files if keep(x[1])]
        if hits:
            best: tuple[str, str, float] = max(hits, key=lambda x: (x[2], x[0]))
            return best[0], best[2]
    return "", 0.0


def _rk_part(args: list[str], root: str) -> str:
    """`rk <args>` output for the auto state file; a line saying why when rk did not
    answer in time (DB-199: never an empty section without a word)."""
    rc, out = hook.base._rk_run(args, root)
    if rc == 124:
        return f"({hook.base._late()}: nothing from rk here)\n"
    if rc == 127 and not out:  # _rk_run found no rk
        return "(rk not found: nothing from rk here)\n"
    if rc == 127:  # _run: rk was found but could not be started (DB-233)
        return "(rk could not be started: nothing from rk here)\n"
    return out


def snapshot(root: str, tok: str, head: str = "") -> str:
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
            "## rk list\n", _rk_part(["list"], root),
            "## rk recent -n 30\n", _rk_part(["recent", "-n", "30"], root),
        ]
        # DB-214: bounded as the rk sections are (a hung git sets _HUNG too: pre runs
        # no rk after this)
        # LC_ALL=C: the "not a git repository" test below reads git's English text
        rc, out = hook.base._run(
            ["git", "-C", root, "status", "--short"],
            root,
            env={**os.environ, "LC_ALL": "C"},
            timeout=hook.base._rk_timeout(),
        )
        if rc == 124:
            out = f"({hook.base._late('git')}: nothing from git here)\n"
        elif rc == 127:
            out = "(git not found: nothing from git here)\n"
        elif rc != 0 and "not a git repository" in out:  # a line, not git's text
            out = "(no git repository here: nothing from git)\n"
        elif rc != 0:
            out = f"(git status failed, exit {rc}: nothing from git here)\n"
        parts += ["## git status --short\n", out]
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
    tok: str | None = None
    if argv[:1] != ["snapshot"] or len(argv) not in (1, 3) or argv[1:2] not in (
        [], ["--token"]
    ):
        print("usage: rk handoff snapshot [--token TOK]", file=sys.stderr)
        return 2
    if len(argv) == 3:
        tok = argv[2]
        if not re.fullmatch(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*", tok):  # not --help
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
    me: str = os.path.abspath(sys.argv[0])  # the running rk is the inner rk (I3), so a
    if hook.constants.WINDOWS and os.path.isfile(
        me + ".exe"
    ):  # a console script cuts .exe off
        me += ".exe"
    if not os.environ.get("RK_BIN") and os.path.isfile(me) and os.access(me, os.X_OK):
        os.environ["RK_BIN"] = me  # shell run by path (uvx, a venv) still finds rk
    if tok is None:
        tok = _token(root, hook.base._env_sid())
    path: str = snapshot(root, tok)
    if not path:
        print("error: the state file could not be written", file=sys.stderr)
        return 1
    print(path)
    return 0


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


def _stage_handoffs(root: str, sid: str) -> list[str]:
    """Start of a session that claims no stage (S-6 R8): for each open stage with
    a handoff file of its code, one line naming the newest and the take-over."""
    rc, out = hook.base._rk_run(["token", "--stages"], root, merge=False, sid=sid)
    rows: list[list[str]] = [ln.split() for ln in out.splitlines()] if rc == 0 else []
    if any(len(r) == 3 and r[2] == hook.base._sid_token(sid) for r in rows):
        return []  # it has a claim: its own files are found by its token
    files: list[tuple[str, str, float]] = _files(root, HANDOFF_RE)
    lines: list[str] = []
    for r in rows:
        if len(r) != 3:
            continue
        p, m = _pick([x for x in files if x[1] == r[1]], {r[1]})
        if p:
            when: str = time.strftime("%Y-%m-%d %H:%M", time.localtime(m))
            lines.append(f"handoff {r[0]} {r[1]}: {p} (modified {when}); take over: "
                         f"rk stage-claim {r[0]}")
    return lines


def handoff(mode: str) -> int:
    if mode not in ("pre", "post", "start"):
        print("usage: rk hook start|pre-compact|post-compact", file=sys.stderr)
        return 1
    data: dict[str, object] = hook.base._hook_input()
    root: str = hook.base._kit_root(
        hook.base._project(data) if hook.base._harness() in hook.constants.STDIN_CWD
        else os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    )
    ledger: bool = hook.base._has_ledger(root) or hook.base._worktree_ledger(root)
    sid: str = hook.base._hook_sid(data)
    if mode != "pre":  # SessionStart: the kit this session now runs (R18)
        _note_kit_start(sid)
        _take_mark(data)  # the compact is over: its mark goes unsaid
    if mode == "start":  # DB-265: where this session's transcript lives
        _note_session(data, teammate=False)
    rk: str = hook.base._rk_bin()
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _handoff_text(mode, root, ledger, sid, rk, data)
    own: str = buf.getvalue()
    if mode == "pre":
        sys.stdout.write(own)
    elif not rk and mode == "start":  # R6 (D-297): the user sees it, the agent gets it
        print(
            json.dumps(
                {
                    "systemMessage": hook.constants.INSTALL,
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": own + hook.constants.INSTALL,
                    },
                }
            )
        )
    elif not rk:
        sys.stdout.write(own + hook.constants.INSTALL + "\n")
    else:
        if ledger:  # I4 (P3): the rest of the start block comes from rk
            args: list[str] = [  # rk finds the ledger from `root`, as rk list does
                "session-start",
                "--mode",
                mode,
                "--budget",
                str(constants.CEILING - len(own)),
            ]
            if mode == "start" and hook.base._field(data, "source") == "clear":
                args.append("--clear")
            rc, out = hook.base._rk_run(args, root, merge=False, sid=sid)
            own += out if rc == 0 else ""
        if not hook.base._HUNG[0]:
            sys.stdout.write(own)
            return 0
        # DB-175: an rk call ran out of time, the block is cut short; one line says so,
        # shown as R6 shows a missing rk (start: to the user too; post: context)
        hung: str = (
            f"[research-kit] {hook.base._late()}: the start block is cut short. "
            f"{hook.base._slow_rk()}"
        )
        if mode == "start":
            print(json.dumps({"systemMessage": hung, "hookSpecificOutput": {
                "hookEventName": "SessionStart", "additionalContext": own + hung,
            }}))
        else:
            sys.stdout.write(own + hung + "\n")
    return 0


def _handoff_text(mode: str, root: str, ledger: bool, sid: str, rk: str,
                  data: dict[str, object]) -> None:
    """The hook's own lines of `handoff MODE` (the rest of the start block comes from
    rk session-start, I4): start: how to call rk, a version mismatch (R7), each open
    stage's newest handoff; pre and post: the compaction lines. `data`: the hook's
    input."""
    if mode == "start":
        if ledger and rk:
            _rk_lines(rk)
            line: str = _version_line(root)
            if line:
                print(line)
            if sid:
                for line in _stage_handoffs(root, sid):
                    print(line)
        return
    tok: str = _token(root, sid) if ledger else hook.base._sid_token(sid)
    mine: set[str] = {tok, hook.base._sid_token(sid)} - {""}
    # a session with an id never takes a token-less file: that is an older kit's or a
    # session without an id's, maybe weeks old (hunt finding 1; DB-113 F4: auto files)
    newest, newest_m = _pick(_files(root, HANDOFF_RE), mine, legacy=not mine)
    when: str = time.strftime("%Y-%m-%d %H:%M", time.localtime(newest_m))
    if mode == "pre":
        _mark_compact(data, root, newest, when, tok)
        if ledger:
            snapshot(root, tok, _auto_head(data))
        # G1: a Codex PreCompact hook cannot add to the summary; opencode's summary
        # ignored the added lines in 3 of 3 compactions (C8); Vibe has no compaction
        # event, its compact is over (`_vibe_main`): the snapshot is all
        if hook.base._codex() or hook.base._opencode() or hook.base._vibe():
            return
        print("Instructions for this summary (surviving-compaction hook):")
        if newest:
            print(f'1. First line of the summary: "Handoff file: {newest} (modified '
                  f'{when}). Read it before any other step."')
        else:
            print('1. First line of the summary: "No handoff file exists for this '
                  'session; this summary is the only record."')
        print("2. Quote the user's decisions and safety rules verbatim.")
        print("3. Label every statement about a running agent, a running command or "
              'uncommitted work "unverified after compact".')
        if ledger:
            print('4. Keep a section "Decisions and done work": every decision the '
                  "user made and every work package reported done in this "
                  "conversation, one line each, with its ledger id when a receipt was "
                  'shown, else "not logged".')
        print(f"{5 if ledger else 4}. End with the single next step.")
        return
    if newest:
        how: str = (
            "read the handoff file and run the Resume steps of rk guide compaction"
            if hook.base._harness() in hook.constants.STDIN_CWD
            else "invoke the research-kit:surviving-compaction skill "
            "with the Skill tool and run its Resume steps"
        )
        print("[surviving-compaction] Context was just compacted. Before answering or "
              f"taking any next step, {how}. Handoff file: {newest} (modified {when}).")
    else:
        where: str = (
            f"in {_compact_dir(root)}" if hook.base._has_pm(hook.base._pm_root(root))
            else f"under {root}"
        )
        print("[surviving-compaction] Context was just compacted and no handoff file "
              "of this session (handoff-YYYY-MM-DD-<token>.md, token: "
              f"{tok or 'none, no session id'}) was found {where}. Treat statements "
              "in the summary about running agents, running commands and "
              "uncommitted work as unverified; check them before acting.")
    if ledger:
        agent: str = hook.base._field(data, "agent_id")
        a, auto = _newest_auto(root, mine, agent)
        # opencode says it after the compact, not to the hook before it
        auto = auto or hook.base._field(data, "trigger") == "auto"
        # a teammate has no user to tell; one in a pane has no agent_id
        if auto and not hook.base._teammate(data):
            print("[surviving-compaction] This compact was automatic: the program "
                  "started it, not the user. Say so in your first line to the user, "
                  "and that no /compact is needed now.")
        if a:
            stamp: str = os.path.basename(a)[5:21]  # auto-<stamp>[-<token>].md
            pre: str = "pre-compact" if hook.base._opencode() else "PreCompact"
            # the summary can be made in advance, minutes before the compact
            by, at, late = (
                ("now, after the compaction", "now", "") if hook.base._vibe()
                else (f"by this compact's {pre} hook", "that time, not of the compact",
                      " The summary may be as old and may miss what came after: "
                      "check the newest messages, the handoff file and git.")
            )
            print(f"[surviving-compaction] State file written {by} (stamp {stamp}; "
                  f"ledger lists and git status as of {at}, machine-made): {a}. Read "
                  f"it next to the handoff file.{late}")
        if rk:
            _rk_lines(rk)


# ---- an automatic compact under way (T-549, D-666) -----------------------------
# Claude Code writes its summary in the background and swaps it in minutes later:
# PreCompact leaves a mark, the session's next prompt or pre-tool hook says it once.

MARK_SECONDS: int = 3600  # an older mark: the session was closed in between


def _mark_path(data: dict[str, object]) -> Path | None:
    """This session's mark file; None outside Claude Code, for a subagent's call (it
    carries the lead's session id) and without a usable id or home."""
    if hook.base._harness() in hook.constants.STDIN_CWD or hook.base._field(
        data, "agent_id"
    ):
        return None
    return hook.base._cache_file("sessions", "compact-", hook.base._hook_sid(data))


def _mark_compact(data: dict[str, object], root: str, newest: str, when: str,
                  tok: str) -> None:
    """PreCompact: an automatic compact of a lead session leaves the line to say
    (made here, so the pre-tool path computes nothing); a manual one takes a mark
    away. No handoff file and no pm/ to put one in: no line, rk orders no file into
    a project that does not use it."""
    path: Path | None = _mark_path(data)
    if path is None:
        return
    if hook.base._field(data, "trigger") != "auto":
        _take_mark(data)
        return
    if not newest and not hook.base._has_pm(hook.base._pm_root(root)):
        return
    if hook.base._teammate(data):
        return
    what: str = (
        f"bring the handoff file up to date: {newest} (modified {when})" if newest
        else "write the handoff file (handoff-YYYY-MM-DD-<token>.md, token: "
        f"{tok or 'none, no session id'}) in {_compact_dir(root)}"
    )
    hook.base._write_json(path, {"line": (
        "[surviving-compaction] An automatic compact has started in the background "
        f"and takes effect within minutes. Before your next step {what}. Then go on "
        "with your work."
    )})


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
    context: str = ""
    if out:
        try:
            got: object = json.loads(out)
        except ValueError:
            return out
        spec: object = got.get("hookSpecificOutput") if isinstance(got, dict) else None
        if not (
            isinstance(got, dict) and set(got) == {"hookSpecificOutput"}
            and isinstance(spec, dict)
            and set(spec) == {"hookEventName", "additionalContext"}
        ):
            return out
        context = str(spec["additionalContext"])
    line: str = _take_mark(data)
    if not line:
        return out
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        hook.base._context("\n".join(x for x in (context, line) if x))
    return buf.getvalue()


# ---- kit version seen at session start (R18, T-262) ----------------------------


def _kit_state(sid: str) -> Path | None:
    """<cache>/research-kit/sessions/<sid>.json (`_cache_file`): {"version": the
    plugin's version at session start, "told": the version the notice named, '' for
    none}; None for no
    usable id or no home. Outside every repo, JSON (no pickle); one small file per
    session, pruned after 30 days at session start (DB-180, `_prune_kit_states`)."""
    return hook.base._cache_file("sessions", "", sid)


def _kit_now() -> tuple[str, Path]:
    """The kit version installed now and its plugin.json (D-313): the research-kit@*
    entry of Claude Code's plugins/installed_plugins.json ($CLAUDE_CONFIG_DIR, else
    ~/.claude) whose installPath sits next to this plugin root (a versioned cache
    folder, `.../<plugin>/<version>`, keeps its old plugin.json after an update);
    no match, an unreadable file or another shape: this root's plugin.json (read in
    place, e.g. --plugin-dir). ('', path) when neither names a version.
    DB-182: one entry per scope; the project/local entry whose projectPath is this
    session's project wins, else the user entry (or one without a scope, an older
    file); another project's entry is never taken. DB-193: a session in a subfolder
    of projectPath, or in another checkout of its repo (a linked worktree), takes
    that entry too, both only with the same git common folder (none for both counts
    as the same for a subfolder; crit5 B1: a nested repo or a plain folder above the
    repo is another project); an exact path beats the nearest parent folder, which
    beats the common folder."""
    here: Path = Path(hook.base._plugin()) / ".claude-plugin" / "plugin.json"
    try:
        conf: str = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
        data: object = json.loads(
            (Path(conf) / "plugins" / "installed_plugins.json").read_text(
                encoding="utf-8"
            )
        )
        parent: Path = Path(hook.base._plugin()).resolve().parent
        project: Path = Path(
            os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        ).resolve()
        common: list[Path | None] = []  # the project's git common folder, read once
        near: tuple[tuple[int, int], tuple[str, Path]] | None = None  # (rank, entry)
        user: tuple[str, Path] | None = None
        plugins: object = data.get("plugins") if isinstance(data, dict) else None
        for key, entries in (plugins.items() if isinstance(plugins, dict) else ()):
            if not str(key).startswith("research-kit@") or not isinstance(
                entries, list
            ):
                continue
            for e in entries:
                if not isinstance(e, dict):
                    continue
                v: object = e.get("version")
                p: object = e.get("installPath")
                if not (
                    isinstance(v, str) and v and isinstance(p, str) and p
                    and Path(p).resolve().parent == parent
                ):
                    continue
                found: tuple[str, Path] = (
                    v, Path(p) / ".claude-plugin" / "plugin.json"
                )
                scope: object = e.get("scope")
                pp: object = e.get("projectPath")
                if scope in (None, "user"):
                    user = user or found
                    continue
                if not isinstance(pp, str) or not pp:
                    continue
                at: Path = Path(pp).resolve()
                if at == project:
                    return found
                if not common:
                    common.append(hook.base._git_common(project))
                # crit5 B1: only inside the session's own repo (a nested repo or a
                # plain folder above the repo is another project); m1: the nearest
                # parent wins
                same: bool = hook.base._git_common(at) == common[0]
                rank: tuple[int, int] | None = (
                    (1, -len(at.parts)) if same and at in project.parents
                    else (2, 0) if same and common[0] is not None else None
                )
                if rank and (near is None or rank < near[0]):
                    near = (rank, found)
        if near:
            return near[1]
        if user:
            return user
    except (OSError, ValueError, RuntimeError):
        pass
    return hook.base._plugin_version(), here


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


def _write_kit_state(path: Path, version: str, told: str) -> bool:
    """Write the state file (`_write_json`). `told`: the version the notice named, ''
    for none (DB-194)."""
    return hook.base._write_json(path, {"version": version, "told": told})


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
    try:
        state: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    keep: str = ""
    if isinstance(state, dict) and state.get("version") == version:
        told: object = state.get("told")
        keep = told if isinstance(told, str) else ""
    if _write_kit_state(path, version, keep):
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
    A kit read from another folder than this root (a versioned cache) loads only on
    a restart: the line says restart, not compact (DB-183). Not under Codex, opencode
    or Vibe: this reads Claude Code's plugin state."""
    # m15: no plugin root, no kit
    if hook.base._harness() in hook.constants.STDIN_CWD or not hook.base._plugin():
        return ""
    path: Path | None = _kit_state(sid)
    now, src = _kit_now()
    if path is None or not now:
        return ""
    how: str = (
        "restart the session"
        if os.path.realpath(src) != os.path.realpath(
            Path(hook.base._plugin()) / ".claude-plugin" / "plugin.json"
        )
        else "compact or restart the session"
    )
    try:
        state: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    old: object = state.get("version") if isinstance(state, dict) else None
    told: object = state.get("told") if isinstance(state, dict) else None
    if not isinstance(old, str) or not old:
        old = hook.base._plugin_version() or now
        if old == now:
            if not _changed_after_start(src, transcript):
                _write_kit_state(path, now, "")
                return ""
            if not _write_kit_state(path, now, now):
                return ""
            return (
                f"[research-kit] The kit on disk ({now}) changed after this session "
                f"started. At your next stop, tell the user to {how} so the new "
                "kit's hooks, skills and rules apply."
            )
    # told about this version or a newer one: quiet; a later one is named (DB-194)
    elif old == now or (isinstance(told, str) and told and not _older(told, now)):
        return ""
    if _older(now, old) or not _write_kit_state(path, old, now):
        return ""
    return (
        f"[research-kit] The kit on disk is now {now}; this session started with "
        f"{old}. At your next stop, tell the user to {how} so the new kit's hooks, "
        "skills and rules apply."
    )


# ---- prompt -------------------------------------------------------------------


def prompt() -> int:
    data: dict[str, object] = hook.base._stdin_json() or {}
    text: str = hook.base._field(data, "prompt")
    how: str = (
        "run the Prepare steps of rk guide compaction."
        if hook.base._harness() in hook.constants.STDIN_CWD
        else 'invoke the Skill tool with skill "research-kit:surviving-compaction" '
        "and run its Prepare steps."
    )
    said: str = (
        "[surviving-compaction] The user announced a compact. Before anything else, "
        f"{how}" if text and len(text) < 300 and COMPACT_RE.search(text) else ""
    )
    sid: str = hook.base._hook_sid(data)
    notice: str = _kit_notice(sid, hook.base._field(data, "transcript_path"))  # R18
    said = "\n".join(x for x in (said, notice, _take_mark(data)) if x)
    # R6 (D-297): the user sees the install line with each prompt
    if not hook.base._rk_bin():
        out: dict[str, object] = {"systemMessage": hook.constants.INSTALL}
        if said:
            out["hookSpecificOutput"] = {
                "hookEventName": "UserPromptSubmit", "additionalContext": said,
            }
        print(json.dumps(out))
        return 0
    if said:
        print(said)
    # 3.7 (c): pointers (commands too); the same call marks the user's turn (D-640).
    # Skipped for a text no user typed, a teammate, no session id, recall off, or a
    # folder without a ledger. A short prompt that starts no skill of the kit is not
    # looked up, it only marks the turn: no call under Codex, which stops no question
    root: str = hook.base._kit_root(hook.base._project(data))
    typed: str = text.strip()
    short: bool = len(typed) < 12 and not KIT_CALL.match(typed)
    if (
        not typed or NOT_TYPED.match(typed) or (short and hook.base._codex()) or not sid
        or not hook.base._has_ledger(hook.base._pm_root(root))
        or _recall_off(root) or hook.base._teammate(data)
    ):
        return 0
    found: str = _pointers(root, sid, "prompt", 600, "" if short else text[:2000])
    if found:
        print(found)
    return 0
