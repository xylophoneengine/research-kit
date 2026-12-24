"""The base of the hooks: what every part of them uses.

The harness, a hook's input and its answer, the calls of rk and git, repo and cache
files, and which files only rk writes. All state of a call (`_START`, `_HUNG`, `_SPENT`,
`_GIVEN`, `_INPUT`, `_ANSWERED`, `_NO_PROMPT`) is here, once, however main.py is loaded.
A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import json
import ntpath
import os
import re
import select
import shlex
import sys
import time
from pathlib import Path, PureWindowsPath

# The hook's Python runs on Windows: native (win32), or MSYS / Cygwin under Git Bash
# (their sys.platform is "msys" / "cygwin" and os.name is "posix").
WINDOWS: bool = sys.platform.startswith(("win", "cygwin", "msys")) or os.name == "nt"
# the session id lookup order: this module may not import ledger (D-288), so it keeps
# its own copy of ledger.model.SID_CHAIN; test_ledger compares the two
SID_CHAIN: tuple[str, ...] = (
    "RK_SESSION_ID", "OPENCODE_SESSION_ID", "CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID"
)
# the harness detection order of a CLI verb (`_harness(cli=True)`): its own copy of
# caps.DETECT (D-288); test_opencode_hook compares the two
HOOK_DETECT: tuple[tuple[str, str], ...] = (
    ("vibe", "VIBE_SESSION"),
    ("opencode", "OPENCODE_SESSION_ID"),
    ("codex", "CODEX_THREAD_ID"),
    ("claude-code", "CLAUDE_CODE_SESSION_ID"),
)
# the harnesses whose project is the hook input's cwd: a CLAUDE_PROJECT_DIR there is
# inherited from the shell the tool was started from (S13, S31). It also means: no
# Claude Code plugin state (no kit notice) and no Skill tool (the texts name rk guide
# compaction and rk guide setup); a harness with a Skill tool needs its own name
STDIN_CWD: frozenset[str] = frozenset({"codex", "opencode", "vibe"})


# ---- shared -------------------------------------------------------------------


def _harness(cli: bool = False) -> str:
    """The harness, the one reader (spec W3, 9): RK_HARNESS (a hook always has it:
    the hooks file or the plugin sets it, the launcher exports a default); with `cli`
    (a CLI verb: rk handoff snapshot) and RK_HARNESS empty, the first HOOK_DETECT
    harness whose variable is non-empty; else ''."""
    named: str = os.environ.get("RK_HARNESS", "")
    if named or not cli:
        return named
    return next((h for h, var in HOOK_DETECT if os.environ.get(var)), "")


def _codex() -> bool:
    """The hook runs under Codex: codex-hooks.json sets RK_HARNESS=codex (W1)."""
    return _harness() == "codex"


def _opencode() -> bool:
    """The hook runs under opencode: its plugin sets RK_HARNESS=opencode (I2)."""
    return _harness() == "opencode"


def _vibe() -> bool:
    """The hook runs under Mistral Vibe: `rk hook <event> vibe` (K2)."""
    return _harness() == "vibe"


def _project(data: dict[str, object]) -> str:
    """The session's project folder: under Codex, opencode and Vibe (STDIN_CWD) stdin
    cwd (a CLAUDE_PROJECT_DIR is inherited from a Claude Code shell, S13, S31); else
    CLAUDE_PROJECT_DIR, then stdin cwd; else the current folder."""
    if _harness() in STDIN_CWD:
        return _field(data, "cwd") or os.getcwd()
    return os.environ.get("CLAUDE_PROJECT_DIR") or _field(data, "cwd") or os.getcwd()


def _plugin() -> str:
    """The plugin root the harness exports to its hooks (Claude Code:
    CLAUDE_PLUGIN_ROOT; Codex: PLUGIN_ROOT first, S17; opencode: RK_PLUGIN_ROOT from
    its plugin and no other, C6; Vibe: PLUGIN_ROOT and no other); '' when unset (m15:
    this file lives in the rk package, its own path names no plugin; the kit notice and
    R7 are then skipped)."""
    harness: str = _harness()
    if harness == "opencode":
        return os.environ.get("RK_PLUGIN_ROOT", "")
    if harness == "vibe":
        return os.environ.get("PLUGIN_ROOT", "")
    if harness == "codex":
        return os.environ.get("PLUGIN_ROOT") or os.environ.get("CLAUDE_PLUGIN_ROOT", "")
    return os.environ.get("CLAUDE_PLUGIN_ROOT", "")


def shipped(name: str) -> str:
    """The absolute path of a script the package ships in research_kit/tools/
    (waste.sh, preflight.py): the one source of the path the delete refusal and
    `rk guide` name (W5, D-427, arch4 R13)."""
    return str(Path(__file__).resolve().parents[2] / "tools" / name)


def _plugin_version() -> str:
    """`version` of this plugin's plugin.json on disk; '' when it cannot be read or
    no plugin root is set."""
    if not _plugin():
        return ""
    try:
        v: object = json.loads(
            (Path(_plugin()) / ".claude-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        ).get("version")
    except (OSError, ValueError, AttributeError):
        return ""
    return v if isinstance(v, str) else ""


INSTALL_CMD: str = (
    '"uv tool install git+https://github.com/xylophoneengine/research-kit" (or pipx '
    "install with the same address)"
)
# I7 (D-284, D-297): what the user and the session are told while rk is missing.
# Deletes and ledger-file writes are refused with or without rk (blind9 F3).
INSTALL: str = (
    f"[research-kit] rk is not installed: ask the user to run {INSTALL_CMD}, then "
    "start a new session. Until then team briefs are refused and the start block and "
    "decision pointers are off."
)


def _rk_bin() -> str:
    """I3: the installed rk the hooks run, the first that is an executable file of
    $RK_BIN, rk on PATH, ~/.local/bin/rk (rk.exe on Windows); '' when none is (rk
    missing; a file that cannot run counts as missing, crit1 m3). The hooks never run
    or import a core file by path (D-288)."""
    import shutil

    exe: str = "rk.exe" if WINDOWS else "rk"
    for c in (
        os.environ.get("RK_BIN", ""), shutil.which(exe) or "",
        str(Path.home() / ".local" / "bin" / exe),
    ):
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return ""


def _on_path(rk: str) -> bool:
    """`rk` is what a plain `rk` in the session's shell runs."""
    import shutil

    found: str | None = shutil.which("rk.exe" if WINDOWS else "rk")
    return bool(rk and found) and os.path.realpath(rk) == os.path.realpath(found or "")


def _rk_cmd() -> str:
    """The rk command words agents paste in a deny text: `rk` when that runs the
    installed rk (or none is found: the text then names the install line), else its
    quoted path."""
    rk: str = _rk_bin()
    return f'"{rk}"' if rk and not _on_path(rk) else "rk"


# D-450: Codex shows a hook's "ask" no prompt, so under Codex every ask is denied with
# this line (the launcher's own refusal carries a copy, W3)
CODEX_ASK: str = "Codex cannot ask: the user runs this line in their own terminal."
# D-485, C16 (I8): on opencode an ask that can lose work, and any ask of a Code Mode
# call (no prompt there, S48), is denied with one of these lines; the rest stay prompts
OPENCODE_LOSES: str = (
    "On opencode rk refuses a line that can lose work: a run with --auto would "
    "approve it unasked. The user runs it in their own terminal."
)
OPENCODE_CODEMODE: str = (
    "opencode shows no prompt inside Code Mode: make the call outside execute (for a "
    "worktree: git worktree remove in the shell), where opencode asks the user."
)
_NO_PROMPT: list[bool] = [False]  # set by _dispatch: an opencode Code Mode call
_ANSWERED: list[bool] = [False]  # _deny has answered this call, for _stays_refused
# C3: a Vibe hook can deny, not ask (V6). K5: the launcher carries a copy
VIBE_ASK: str = "Vibe hooks cannot ask: the user runs this line in their own terminal."


def _deny(reason: str, decision: str = "deny", loses: bool = False) -> int:
    """The PreToolUse decision JSON. An ask becomes a deny under Codex (CODEX_ASK) and
    Vibe (VIBE_ASK), and under opencode when it `loses` work or no prompt can show
    (`_NO_PROMPT`)."""
    _ANSWERED[0] = True
    if decision == "ask" and _codex():
        reason, decision = f"{reason} {CODEX_ASK}", "deny"
    elif decision == "ask" and _vibe():
        reason, decision = f"{reason} {VIBE_ASK}", "deny"
    elif decision == "ask" and _opencode() and (loses or _NO_PROMPT[0]):
        tail: str = OPENCODE_LOSES if loses else OPENCODE_CODEMODE
        reason, decision = f"{reason} {tail}", "deny"
    out: dict[str, object] = {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}
    print(json.dumps(out))
    return 0


STDIN_WAIT: float = 2.0  # seconds a hook waits on a stdin that has sent nothing yet
_GIVEN: list[dict[str, object]] = []  # the translated input, set by _vibe_main
_INPUT: list[dict[str, object]] = []  # the input as read, for _stays_refused


def _stdin_json() -> dict[str, object] | None:
    """The hook input object, else None. DB-197: stdin is read to its end; a silence
    of STDIN_WAIT seconds ends the read only while no byte has come or the bytes so
    far parse (a hook started with an open, silent stdin returns instead of hanging;
    a writer that pauses mid-input is waited for, as before: crit8 B1). On Windows,
    where select takes no pipe, to its end. Under Vibe the input `_vibe_main` already
    read and translated (several handlers run on one input)."""
    if _GIVEN:
        return _GIVEN[0]
    raw: bytearray = bytearray()
    try:
        if WINDOWS:
            raw += sys.stdin.buffer.read()
        else:
            fd: int = sys.stdin.fileno()
            while True:
                if select.select([fd], [], [], STDIN_WAIT)[0]:
                    chunk: bytes = os.read(fd, 1 << 16)
                    if not chunk:
                        break
                    raw += chunk
                elif not raw or _json_obj(raw) is not None:
                    break
    except OSError:
        return None
    data: dict[str, object] | None = _json_obj(raw)
    _INPUT[:] = [] if data is None else [data]
    return data


def _json_obj(raw: bytes | bytearray) -> dict[str, object] | None:
    """`raw` parsed as a JSON object, else None."""
    try:
        data: object = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _field(data: dict[str, object], *keys: str) -> str:
    """data[k1][k2]... when it is a string, else "" (jq's `// empty` / `strings`)."""
    v: object = data
    for k in keys:
        v = v.get(k) if isinstance(v, dict) else None
    return v if isinstance(v, str) else ""


def _command(data: dict[str, object]) -> str:
    """tool_input.command; a list (an exec form, ["bash", "-lc", ...]) is joined with
    shlex.join, so it is judged rather than passed (M1: fails closed)."""
    v: object = data.get("tool_input")
    v = v.get("command") if isinstance(v, dict) else None
    if isinstance(v, list):
        return shlex.join(str(x) for x in v)
    return v if isinstance(v, str) else ""


def _file_path(data: dict[str, object]) -> str:
    """tool_input.file_path (Claude Code), else filePath (opencode's documented key),
    else path (opencode 2.5.1's edit and write, as recorded)."""
    for key in ("file_path", "filePath", "path"):
        path: str = _field(data, "tool_input", key)
        if path:
            return path
    return ""


def _drive(path: str) -> str:
    """On Windows C:/a for the /c/a of Git Bash: Python would join it to C:\\c\\a."""
    if WINDOWS and re.match(r"/[A-Za-z](?:/|\Z)", path):
        return f"{path[1].upper()}:/{path[3:]}"
    return path


def _shell_cwd(data: dict[str, object]) -> str:
    """The folder a shell call runs in: stdin cwd (else the current folder), joined
    with tool_input.workdir when it is a string (Codex, opencode; K3)."""
    cwd: str = _field(data, "cwd") or os.getcwd()
    wd: str = _field(data, "tool_input", "workdir")
    return os.path.join(cwd, _drive(wd)) if wd else cwd


def _run(args: list[str], cwd: str, stdin: str = "", merge: bool = True,
         env: dict[str, str] | None = None,
         timeout: float | None = None) -> tuple[int, str]:
    """(exit code, stdout[+stderr]) of a command; (127, message) if it cannot start;
    (124, '') when it outlives `timeout` seconds (it is killed)."""
    # imported here: a call that starts nothing never pays for it. _teammate starts
    # ps on every lead Bash, Edit, Write and prompt call: +8 ms with the PATH python,
    # +15-17 ms with /usr/bin/python3 (crit12; a per-session cache could save it)
    import subprocess

    cut: bool = False  # the budget, not `timeout`, bounds this call (DB-229)
    if _START:  # the run's shared budget (HOOK_BUDGET) bounds this call too
        left: float = HOOK_BUDGET - (time.monotonic() - _START[0])
        if left <= 0:
            _HUNG[0] = _SPENT[0] = True
            return 124, ""
        cut = timeout is None or left < timeout
        timeout = left if cut else timeout
    try:
        r: subprocess.CompletedProcess[bytes] = subprocess.run(
            # "replace": a lone surrogate in the text must not crash the hook
            args, cwd=cwd, input=stdin.encode("utf-8", "replace"), env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if merge else subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        _HUNG[0] = True
        _SPENT[0] = _SPENT[0] or cut
        return 124, ""
    except OSError as e:
        return 127, f"{args[0]}: {e.strerror}\n"
    return r.returncode, r.stdout.decode("utf-8", "replace")


def _rk_run(
    args: list[str], cwd: str, merge: bool = True, sid: str = "", stdin: str = "",
    timeout: float | None = None,
) -> tuple[int, str]:
    """`rk <args>` through I3, in `cwd`, the session id `sid` (when there is one) in
    RK_SESSION_ID and CLAUDE_CODE_SESSION_ID; (127, '') when rk is missing. Each call
    is bounded (`timeout`, default `_rk_timeout()`, crit1 m1): once one ran out, the
    hook runs rk no more, (124, '') (a hung rk never holds a session for long).
    RK_HOOK_CALL: rk does not take what it says on stderr for read (rk.py's `_tell`)."""
    rk: str = _rk_bin()
    if not rk:
        return 127, ""
    if _HUNG[0]:
        return 124, ""
    if timeout is None:
        timeout = _rk_timeout()
    env: dict[str, str] = {**os.environ, "RK_HOOK_CALL": "1"}
    if sid:
        env.update(RK_SESSION_ID=sid, CLAUDE_CODE_SESSION_ID=sid)
    return _run([rk, *args], cwd, stdin, merge, env, timeout)


def _teammate(data: dict[str, object]) -> bool:
    """True for a call from a subagent (its input carries agent_id) or from a pane
    teammate (DB-218, D-399). A pane teammate is its own session, so its input has no
    agent_id; its Claude Code process (CLAUDE_PID) was started with --team-name and
    --agent-id (both, D-403; ps gives it two seconds, a timeout is the lead's rules). A
    lead started with --agent carries agent_type as a teammate does, never those flags.
    CLAUDE_PID counts only while CLAUDE_CODE_SESSION_ID is the input's session_id
    (Claude Code sets both for its hooks; a test run from inside a session inherits
    them, without that id). No ps (Windows) or no match: False, the lead's rules."""
    if _field(data, "agent_id"):
        return True
    sid: str = _field(data, "session_id")
    pid: str = os.environ.get("CLAUDE_PID", "")
    if not sid or sid != os.environ.get("CLAUDE_CODE_SESSION_ID") or not pid.isdigit():
        return False
    hung: bool = _HUNG[0]
    # -ww: procps may cut the line at 80 columns when piped, and the flags sit far right
    rc, out = _run(
        ["ps", "-ww", "-o", "args=", "-p", pid], "/", merge=False, timeout=2.0
    )
    _HUNG[0] = hung  # a slow ps is not a hung rk
    # both flags (they go together): a prompt that mentions one makes no teammate
    return rc == 0 and " --team-name " in out and " --agent-id " in out


def _has_ledger(folder: str | Path) -> bool:
    """`folder` holds pm/ledger.jsonl. False too for a folder that may not be entered or
    cannot exist, where Path.is_file raises on Python 3.9 (_has_pm the same)."""
    return os.path.isfile(os.path.join(folder, "pm", "ledger.jsonl"))


def _has_pm(folder: str | Path) -> bool:
    """`folder` holds a pm/ folder."""
    return os.path.isdir(os.path.join(folder, "pm"))


def _worktree_ledger(root: str) -> bool:
    """A linked worktree (a .git file naming <main>/.git/worktrees/, not a
    submodule) whose main checkout holds pm/ledger.jsonl (pm/ local-only: none of
    its own). Read from the .git file, so it holds while rk is missing (R5)."""
    return bool(_ledger_main(root))


def _ledger_main(root: str) -> str:
    """The main checkout of linked worktree `root` when it holds pm/ledger.jsonl, the
    ledger rk uses then (ledger.model.find_repo), also over a pm/ of the worktree's own;
    else ''."""
    try:
        text: str = (Path(root) / ".git").read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):  # a .git folder, none, or no possible path
        return ""
    m: re.Match[str] | None = re.search(
        r"^gitdir: (.*[/\\]worktrees[/\\][^/\\\r\n]+)[ \t]*$", text, re.M
    )
    if m is None:
        return ""
    gitdir: Path = Path(root, m.group(1))  # an absolute gitdir wins over root
    main: Path = gitdir.parent.parent.parent
    ok: bool = gitdir.parent.parent.name == ".git" and _has_ledger(main)
    return str(main) if ok else ""


def _kit_root(root: str) -> str:
    """The session's repo folder: `root` or the nearest parent holding
    pm/ledger.jsonl (a session started in a subfolder, hunt finding 3; rk finds the
    ledger the same way). The walk stops at the nearest git top level (a .git file or
    folder): a submodule or nested repo is not the kit repo. Else `root`."""
    start: Path = Path(os.path.abspath(root))
    for d in (start, *start.parents):
        if _has_ledger(d):
            return root if d == start else str(d)
        if os.path.lexists(d / ".git"):
            break
    return root


CEILING: int = 9500  # characters of one hook's output (Claude Code cuts at 10,000)
RECALL_WAIT: float = 3.0  # seconds a hook waits for rk pointers; then it says nothing
# RK_RECALL_WAIT and RK_HOOK_TIMEOUT are cut here (rk session-start cuts
# RK_RECALL_WAIT the same). hooks.json gives each launcher call 30 s (N1; Claude Code's
# default would be 600 s), and the calls of one run share HOOK_BUDGET: the longest
# path of every event (pre-compact: four bounded calls, start: three) ends within
# HOOK_BUDGET plus Python's start plus the launcher's 2 s stdin wait, under 28 s at
# any setting (crit13 m2)
RECALL_WAIT_MAX: float = 12.0
HOOK_BUDGET: float = 24.0  # seconds all rk, git and ps calls of one `rk hook` run share
# set by main(); a direct call (the tests) has no shared budget
_START: list[float] = []
RK_TIMEOUT: float = 10.0  # seconds any other rk call may take (RK_HOOK_TIMEOUT)
_HUNG: list[bool] = [False]  # an rk call ran out of time: no further rk call
_SPENT: list[bool] = [False]  # HOOK_BUDGET, not a call's own timeout, ran out (DB-229)


def _seconds(name: str, default: float) -> float:
    """$name (seconds, at most RECALL_WAIT_MAX) when it is a finite number above
    zero; else `default` (nan, inf, 0, a negative number or text)."""
    try:
        wait: float = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return min(wait, RECALL_WAIT_MAX) if 0 < wait < float("inf") else default


def _rk_timeout() -> float:
    """RK_TIMEOUT, or RK_HOOK_TIMEOUT (`_seconds`): the bound of an rk call other
    than the pointers."""
    return _seconds("RK_HOOK_TIMEOUT", RK_TIMEOUT)


def _late(what: str = "rk") -> str:
    """Why `what` gave nothing: it did not answer in its own timeout, or the run's
    shared HOOK_BUDGET ran out first (DB-229)."""
    if _SPENT[0]:
        return (
            f"this hook run's {HOOK_BUDGET:g} s budget ran out before {what} answered"
        )
    return f"{what} did not answer in {_rk_timeout():g} s"


def _slow_rk() -> str:
    """What to do when rk is installed but ran out of time (DB-174, DB-175); it names
    the tool that runs (DB-255)."""
    where: str = {
        "opencode": "environment opencode's background service starts from, then run "
                    "opencode service restart",
        "codex": "environment Codex starts from",
        "vibe": "environment Vibe starts from",
    }.get(_harness(), "environment Claude Code starts from")
    return (
        f"Check that {_rk_cmd()} --version answers in a terminal; if rk is only "
        f"slow, set RK_HOOK_TIMEOUT (seconds, at most {RECALL_WAIT_MAX:g}) in the "
        f"{where}."
    )


def _context(text: str) -> int:
    """PreToolUse output that adds `text` and decides nothing."""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "additionalContext": text,
    }}))
    return 0


def _strings(v: object) -> list[str]:
    """Every string in a JSON value, in order."""
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for x in v.values() for s in _strings(x)]
    if isinstance(v, list):
        return [s for x in v for s in _strings(x)]
    return []


def guarded_file(file_path: str, team: bool = False) -> str | None:
    """"ledger" for pm/ledger.jsonl or pm/STATUS.md, "notes" for the viewer
    stores pm/viewer-notes.jsonl and pm/inbox.jsonl (DF-3), "record" for
    pm/stages/<one folder>/LEDGER.md; when `team` (a teammate's file tool, D-692)
    also "config" for pm/config.json and "gitfile" for a worktree's .git file, which
    leads rk to that config; else None. Any case, / or \\, doubled
    separators, . and .. components (ntpath.normpath, PureWindowsPath reads both
    separators), and the spellings Win32 resolves to the same file: trailing dots and
    spaces on a part, an NTFS stream suffix (::$DATA), the 8.3 short name
    LEDGER~1.JSO; a \\\\?\\ prefix is read as the drive it names."""
    parts: list[str] = [
        p.lower() for p in PureWindowsPath(ntpath.normpath(file_path)).parts
    ]
    if parts:
        parts[-1] = parts[-1].split(":")[0]  # a stream suffix (the drive has no name)
    parts = [p.rstrip(". ") or p for p in parts]
    for name in ("ledger", "viewer", "inbox"):  # the 8.3 short names of the stores
        if parts and re.fullmatch(rf"{name}~\d+\.jso", parts[-1]):
            parts[-1] = "viewer-notes.jsonl" if name == "viewer" else f"{name}.jsonl"
    if parts[-2:] in (["pm", "ledger.jsonl"], ["pm", "status.md"]):
        return "ledger"
    if parts[-2:] in (["pm", "viewer-notes.jsonl"], ["pm", "inbox.jsonl"]):
        return "notes"
    if team and parts[-2:] == ["pm", "config.json"]:
        return "config"
    if team and parts and re.fullmatch(r"\.git|git~\d+", parts[-1]):
        return "gitfile"
    if len(parts) >= 4 and parts[-4:-2] == ["pm", "stages"]:
        return "record" if parts[-1] == "ledger.md" else None
    return None


# DB-160 (D-263): a target is judged by its path text, inside the repo or not, so the
# copy's files stay guarded too (DB-164)
SCRATCH_COPY: str = (
    " A scratch copy for a test: copy the whole pm folder into a folder outside the "
    "repo (cp -R pm <dir>/). The copy is guarded by its file names too: change it "
    "only through rk with --repo <dir>, never by hand."
)


def _guarded_reason(what: str) -> str:
    """The deny text for a write to a file guarded_file names `what`; while rk is
    missing it ends with the install line (R6)."""
    return _with_install(_guarded_text(what, _rk_cmd()))


def _with_install(text: str) -> str:
    """`text`, and the install line when rk is missing (a refusal it causes, R6)."""
    return f"{text} {INSTALL}" if not _rk_bin() else text


def _guarded_text(what: str, rk: str) -> str:
    if what == "config":
        return (
            "pm/config.json holds the user's settings (rk's sandbox switch is one), so "
            "a teammate or subagent never writes it: tell the lead what should change; "
            "the user decides."
        )
    if what == "gitfile":
        return (
            "A worktree's .git file says which repo it belongs to, and rk finds the "
            "user's settings through it, so a teammate or subagent never writes it: "
            "tell the lead what is wrong with it."
        )
    if what == "notes":
        return (
            "pm/viewer-notes.jsonl and pm/inbox.jsonl are written only through "
            f'rk: {rk} note add "<text>" [--link ID]... --who <your name> (agents '
            f"add notes, never edit or remove one; read with {rk} note list), "
            f"{rk} inbox [take|dismiss] ... for the inbox. The viewer writes the "
            "user's notes and suggestions." + SCRATCH_COPY
        )
    if what == "record":
        return (
            "pm/stages/<stage>/LEDGER.md is generated and written once by "
            f"stage-close ({rk} stage-close <S-n> ...), never by hand: an edit "
            "would make it differ from the ledger it records. A correction is a "
            "new ledger entry in the current stage (rk add, rk set), not a change "
            "to this file." + SCRATCH_COPY
        )
    # I4 (DB-251): the launcher (rk-hook.sh) holds byte-equal copies of these tails
    fix: str = {
        "opencode": "the fix is by hand, outside the agent, so ask the user.",
        "vibe": "the fix is by hand, outside the agent, so ask the user.",  # K6
        "codex": (
            "the fix is by hand, outside the agent: ask the user first (numbered "
            "options)."
        ),
    }.get(_harness(), "the fix is by hand outside Claude, so ask the user.")
    return (
        "pm/ledger.jsonl and pm/STATUS.md are written only by the ledger tool: "
        f"{rk} <add|start|close|drop|shelve|reopen|set|supersede|reref|"
        "stage-close|import> ... STATUS.md is regenerated after every write "
        "(render rebuilds it). A broken ledger line: run doctor "
        f"({rk} doctor), it names the line; {fix}" + SCRATCH_COPY
    )


def _ledger_root(root: str) -> str | None:
    """The session's repo folder (_kit_root) when it has a ledger or is a linked
    worktree whose rk finds one; else None: the ledger rules are off."""
    root = _kit_root(root)
    if _has_ledger(root) or _worktree_ledger(root):
        return root
    return None


def _hook_input() -> dict[str, object]:
    """The hook input (stdin JSON); {} for none. A terminal on stdin is not read."""
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    return _stdin_json() or {}


def _env_sid() -> str:
    """The first non-blank variable of SID_CHAIN, else '' (a copy of
    ledger.model.session_id)."""
    for var in SID_CHAIN:
        sid: str = os.environ.get(var, "").strip()
        if sid:
            return sid
    return ""


def _sid_token(sid: str) -> str:
    """ledger.model.sid_token's copy (D-288, D-497; test_ledger compares the two): an
    opencode id's last 8 characters (its random tail), any other id's first 8."""
    return sid[-8:] if re.fullmatch(r"ses_[0-9A-Za-z]{8,}", sid) else sid[:8]


def _hook_sid(data: dict[str, object]) -> str:
    """The session id of the hook input (`session_id`), else `_env_sid()`; '' for
    neither."""
    return _field(data, "session_id").strip() or _env_sid()


def _pm_root(root: str) -> str:
    """The folder whose pm/ holds this session's files: `root` when it has a pm/;
    a linked worktree without one (pm/ local-only: its ledger is the main
    checkout's) takes the main checkout's (DB-113 F3, `.git` file: `gitdir:
    <main>/.git/worktrees/<name>`); else `root`."""
    if _has_pm(root):
        return root
    try:
        text: str = (Path(root) / ".git").read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return root
    m: re.Match[str] | None = re.search(
        r"^gitdir: (.*[/\\]worktrees[/\\][^/\\\r\n]+)[ \t]*$", text, re.M
    )
    if m is None:
        return root
    gitdir: Path = Path(root, m.group(1))  # an absolute gitdir wins over root
    main: Path = gitdir.parent.parent.parent
    return str(main) if gitdir.parent.parent.name == ".git" and _has_pm(main) else root


def _cache_file(folder: str, prefix: str, key: str) -> Path | None:
    """<cache>/research-kit/<folder>/<prefix><key>.json, <cache> = $XDG_CACHE_HOME when
    it is absolute (a relative one is ignored, XDG spec), else ~/.cache; None for a
    `key` (an id) that is no plain file name, or no home."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key):
        return None
    xdg: str = os.environ.get("XDG_CACHE_HOME", "")
    try:
        cache: Path = Path(xdg) if os.path.isabs(xdg) else Path.home() / ".cache"
    except RuntimeError:  # no HOME and no passwd entry (crit1 f4)
        return None
    return cache / "research-kit" / folder / f"{prefix}{key}.json"


def _git_common(d: Path) -> Path | None:
    """The git common folder of the checkout holding `d` (DB-193): the nearest .git
    folder; for a .git file (a linked worktree) the folder its gitdir's commondir
    names, else the gitdir; None outside git or when it cannot be read. Read from the
    files, git is not run (a prompt may call this)."""
    for f in (d, *d.parents):
        g: Path = f / ".git"
        if g.is_dir():
            return g.resolve()
        if not g.is_file():
            continue
        try:
            m: re.Match[str] | None = re.match(
                r"gitdir: (.+)", g.read_text(encoding="utf-8", errors="replace")
            )
            if m is None:
                return None
            gitdir: Path = (f / m.group(1).strip()).resolve()  # an absolute one wins
            cd: Path = gitdir / "commondir"
            return (gitdir / cd.read_text(encoding="utf-8").strip()).resolve() if (
                cd.is_file()
            ) else gitdir
        except OSError:
            return None
    return None


def _write_json(path: Path, data: dict[str, object]) -> bool:
    """Write a cache file atomically (a temp file, then replace); False on any
    failure."""
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp: Path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def _prune_kit_states(folder: Path) -> None:
    """DB-180: remove the state files (*.json, a left-over .tmp) older than 30 days
    in `folder` only; plain files, no recursion; any error is ignored, and an error
    on one file (it vanished: another session pruned it) skips only that file
    (DB-194)."""
    cut: float = time.time() - 30 * 86400
    try:
        with os.scandir(folder) as it:
            for e in it:
                try:
                    if (
                        e.name.endswith((".json", ".tmp"))
                        and e.is_file(follow_symlinks=False)
                        and e.stat(follow_symlinks=False).st_mtime < cut
                    ):
                        os.unlink(e.path)
                except OSError:
                    continue
    except OSError:
        pass


def _cached(path: Path) -> dict[str, object]:
    """The JSON object of a cache file; {} when there is none to read."""
    try:
        return _json_obj(path.read_bytes()) or {}
    except OSError:
        return {}
