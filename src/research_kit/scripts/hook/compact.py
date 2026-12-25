"""The start of a session and both ends of a compact, with the handoff and state files.

A part of the hooks: __init__.py lists all of them. `handoff` is what the hooks call,
`snapshot_main` is `rk handoff snapshot`.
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
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import constants, hook
from research_kit.scripts.ledger import core

WALK_TIME: float = 2.0  # seconds _files looks through a project without pm/
# handoff-<date>[-<token>].md, auto-<UTC stamp>[-<token>].md (S-6 R7: token = the code
# of the session's claimed stage, else its short token, `sid_token`; no token: an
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

# ---- handoff and state files --------------------------------------------------------


def _compact_dir(root: str) -> Path:
    """The folder of the handoff and state files of the session's repo."""
    return Path(hook.base.pm_root(root)) / "pm" / "handoffs" / "compact"


def _token(call: hook.base.Call, root: str, sid: str) -> str:
    """This session's file token (`rk token`: its claimed stage's code, else its
    short token, `sid_token`); the short token when rk cannot tell (no ledger, an
    older rk, rk missing); '' without an id."""
    if not sid:
        return ""
    rc, out = call.rk(["token"], root, merge=False, sid=sid)
    tok: str = out.strip() if rc == 0 else ""
    return tok if re.fullmatch(r"[A-Za-z0-9_.-]+", tok) else hook.base.sid_token(sid)


def _files(root: str, pat: re.Pattern[str]) -> list[tuple[str, str, float]]:
    """(path, token or '', mtime) of each file whose name fully matches `pat`, in
    pm/handoffs/compact/ only when `root` has pm/ (DB-95), else anywhere near `root`
    (`_walk`). Symlinks skipped."""
    found: list[str] = []
    if hook.base.has_pm(hook.base.pm_root(root)):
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
    trigger: str = hook.base.field(data, "trigger")
    agent: str = hook.base.field(data, "agent_id")
    return (f"trigger: {trigger}\n" if trigger in ("auto", "manual") else "") + (
        f"agent: {agent}\n" if re.fullmatch(r"[A-Za-z0-9_-]+", agent) else ""
    )


def _newest_auto(root: str, mine: set[str]) -> tuple[str, bool]:
    """The newest auto-*.md of this session (`_pick`), only if written within the
    hour (by this compact's pre), and whether that compact was automatic; else
    ("", False). A session with an id takes only a file with its token: a token-less
    one is a session without an id's (DB-113 F4). A teammate's compact writes under
    the lead's token: a file that names its agent does not count."""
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
        if not any(ln.startswith("agent: ") for ln in head):
            fresh.append(f)
            auto |= {f[0]} if "trigger: auto" in head else set()
    p, _ = _pick(fresh, mine, legacy=not mine)
    return p, p in auto


def _brief_of(root: str, name: str) -> str:
    """The newest brief that rk task-brief wrote for teammate `name`, '' for none: in
    the report folder of a stage or, for a task without one, of a session (`reports_dir`
    in agents/brief.py)."""
    # rk task-brief writes beside the ledger: in a linked worktree that is the main
    # checkout, also when the worktree has a pm/ with the briefs of its last commit
    pm: Path = Path(hook.base.ledger_main(root) or hook.base.pm_root(root)) / "pm"
    found: list[tuple[float, str]] = []
    for folder in ("stages/*/notes/team", "logs/team/*"):
        for p in pm.glob(f"{folder}/{name}-brief-*.md"):
            with contextlib.suppress(OSError):
                found.append((p.stat().st_mtime, str(p)))
    return max(found)[1] if found else ""


def stage_handoffs(stages: str, root: str, sid: str) -> list[str]:
    """Start of a session that claims no stage (S-6 R8): for each open stage with
    a handoff file of its code, one line naming the newest and the take-over. `stages`:
    what `rk token --stages` prints. rk session-start calls this (start_text.py)."""
    rows: list[list[str]] = [ln.split() for ln in stages.splitlines()]
    rows = [r for r in rows if len(r) == 3]  # stage, its code, who claims it
    if any(who == hook.base.sid_token(sid) for _, _, who in rows):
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
        timeout=hook.base.rk_timeout(),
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
    opencode or Vibe session, `harness_name(cli=True)`, from the current folder only),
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
    root: str = hook.base.kit_root(
        os.getcwd() if hook.base.harness_name(cli=True) in hook.constants.STDIN_CWD
        else os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    )
    if not (hook.base.has_ledger(root) or hook.base.worktree_ledger(root)):
        print("error: no ledger here (pm/ledger.jsonl): nothing written",
              file=sys.stderr)
        return 1
    _use_this_rk()
    call: hook.base.Call = hook.base.Call()  # no hook: no budget its programs share
    tok: str = argv[2] if argv[2:] else _token(call, root, hook.base.env_sid())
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
    if hook.base.on_path(rk):
        print(
            '# [research-kit] Ledger tool: rk is on PATH; run "rk <cmd>" from the repo '
            "root, teammates add --who <name>"
        )
        return
    # The function line ends at "}" (a trailing comment would swallow a joined command).
    # The path in single quotes, a ' in it as '\'' (crit1 m6: " $ ` stay literal).
    quoted: str = "'" + rk.replace("'", "'\\''") + "'"
    print(f'rk() {{ {quoted} "$@"; }}')
    call: str = "shell" if hook.base.is_opencode() or hook.base.is_vibe() else "Bash"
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
    if me and os.path.realpath(me) == os.path.realpath(hook.base.rk_bin()):
        return 0, f"rk {core.model.kit_version()}\n"
    return call.rk(["--version"], root, merge=False)


def _version_line(call: hook.base.Call, root: str) -> str:
    """R7: one line when the plugin's version (its plugin.json) and `rk --version`
    differ; one line when rk fails --version or does not print `rk <version>` (not
    research-kit's rk, or too old, blind9 F4); '' when they match, the plugin's
    cannot be read, no plugin root is set (m15) or rk did not answer in time."""
    if not hook.base.plugin_root():
        return ""
    rc, out = _rk_version(call, root)
    m: re.Match[str] | None = re.fullmatch(r"rk (\S+)\n?", out)
    if call.hung:
        return ""
    if rc != 0 or m is None:
        return (
            f"[research-kit] rk at {hook.base.rk_bin()} is not research-kit's rk or "
            f"too old: ask the user to run {hook.constants.INSTALL_CMD}, then start a "
            "new session."
        )
    pv: str = hook.base.plugin_version()
    rv: str = m.group(1)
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


def _start_lines(call: hook.base.Call, root: str, rk: str) -> None:
    """Prints the hook's own lines of a start: how to call rk, a version mismatch (R7).
    The rest of the start block comes from rk (I4)."""
    _rk_lines(rk)
    line: str = _version_line(call, root)
    if line:
        print(line)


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
        """PreCompact: writes the state file, prints what the summary must hold."""
        hook.session.take_mark(self.data)
        if self.ledger:
            snapshot(self.call, self.root, self.tok, _auto_head(self.data))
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

    def after(self, rk: str) -> None:
        """SessionStart compact: prints which files to read before the next step (none
        after a background compact; a helper reads its brief after either kind), and how
        to call `rk`."""
        if self.helper:
            print(self._brief_line())
        else:
            state, auto = (
                _newest_auto(self.root, self.mine) if self.ledger else ("", False)
            )
            if not (auto and self._in_background(state)):
                self._print_checks(state, auto)
        if self.ledger and rk:
            _rk_lines(rk)

    def _brief_line(self) -> str:
        """The line that sends a helper to its own brief, with the newest one under its
        name when that is known and has one: an earlier helper, or one of another
        session, can have had the name."""
        name: str = self.call.teammate_name(self.data) if self.claude else ""
        path: str = _brief_of(self.root, name) if name else ""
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
            f"in {_compact_dir(self.root)}"
            if hook.base.has_pm(hook.base.pm_root(self.root))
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
    call: hook.base.Call, data: dict[str, object], root: str, sid: str, ledger: bool
) -> Compact:
    """The compact of session `sid` with its newest handoff file. This takes time: it
    runs rk for the token, looks through the folders of the handoff files, and can wait
    two seconds for ps (`Call.teammate`)."""
    short: str = hook.base.sid_token(sid)
    tok: str = _token(call, root, sid) if ledger else short
    mine: set[str] = {tok, short} - {""}
    # a session with an id never takes a token-less file: that is an older kit's or a
    # session without an id's, maybe weeks old (hunt finding 1; DB-113 F4: auto files)
    newest, at = _pick(_files(root, HANDOFF_RE), mine, legacy=not mine)
    return Compact(
        call, data, root, ledger, tok, mine, newest, _minute(at),
        claude=hook.base.harness_name() not in hook.constants.STDIN_CWD,
        helper=call.teammate(data),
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


# how the lines begin that rk session-start writes out at once: the list of corrections
# (core/corrections.py: its head, a rule, the user's words, what had no room), handoffs
FIRST_LINES: tuple[str, ...] = (
    "[rk corrections] ", "- D-", "  user, ", "no room for D-", "handoff "
)


def _rk_start(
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


def handoff(call: hook.base.Call, mode: str) -> int:
    """`rk hook start` (`mode` start), pre-compact (pre) and post-compact (post): prints
    what the session is told then, and that rk is missing or was too slow."""
    data: dict[str, object] = call.hook_input()
    root: str = hook.base.kit_root(
        hook.base.project(data) if hook.base.harness_name() in hook.constants.STDIN_CWD
        else os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    )
    ledger: bool = hook.base.has_ledger(root) or hook.base.worktree_ledger(root)
    sid: str = hook.base.hook_sid(data)
    if mode == "pre":
        _look_up_compact(call, data, root, sid, ledger).before()
        return 0
    # SessionStart: the kit this session now runs (R18)
    hook.kit_version.note_kit_start(sid)
    hook.session.take_mark(data)  # the compact is over: its mark goes unsaid
    if mode == "start":  # DB-265: where this session's transcript lives
        hook.records.note_session(data, teammate=False)
    rk: str = hook.base.rk_bin()
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        if mode == "post":
            compact: Compact = _look_up_compact(call, data, root, sid, ledger)
            compact.after(rk)
            if compact.helper:
                mode = "helper"
        elif ledger and rk:
            _start_lines(call, root, rk)
    own: str = buf.getvalue()
    if not rk:
        _with_notice(mode, own, hook.constants.INSTALL)
        return 0
    if ledger:
        clear: bool = mode == "start" and hook.base.field(data, "source") == "clear"
        own += _rk_start(call, mode, root, sid, clear, constants.CEILING - len(own))
    if call.hung:  # DB-175: an rk call ran out of time, one line says so
        _with_notice(mode, own, (
            f"[research-kit] {call.late()}: the start block is cut short. "
            f"{hook.base.slow_rk()}"
        ))
    else:
        sys.stdout.write(own)
    return 0
