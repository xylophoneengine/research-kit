"""The base of the hooks: what every part of them uses.

The harness, a hook's input and its answer, the calls of rk and git, repo and cache
files, and which files only rk writes. What one hook call knows and spends is a `Call`,
made in main.py and handed on; no name of a module changes while a hook runs.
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

from research_kit.scripts import constants, hook

# ---- the harness --------------------------------------------------------------------
# the harness detection order of a CLI verb (`harness_name(cli=True)`): its own copy of
# harness.DETECT (D-288); test_opencode_hook compares the two
HOOK_DETECT: tuple[tuple[str, str], ...] = (
    ("vibe", "VIBE_SESSION"),
    ("opencode", "OPENCODE_SESSION_ID"),
    ("codex", "CODEX_THREAD_ID"),
    ("claude-code", "CLAUDE_CODE_SESSION_ID"),
)
# where a harness gives its hooks the plugin root, the first that is set: Codex
# PLUGIN_ROOT first (S17); opencode only what its plugin sets (C6); Vibe PLUGIN_ROOT and
# no other; every other harness as Claude Code
PLUGIN_VARS: dict[str, tuple[str, ...]] = {
    "opencode": ("RK_PLUGIN_ROOT",),
    "vibe": ("PLUGIN_ROOT",),
    "codex": ("PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT"),
}


def harness_name(cli: bool = False) -> str:
    """The harness, the one reader (spec W3, 9): RK_HARNESS (a hook always has it:
    the hooks file or the plugin sets it, the launcher exports a default); with `cli`
    (a CLI verb: rk handoff snapshot) and RK_HARNESS empty, the first HOOK_DETECT
    harness whose variable is non-empty; else ''."""
    named: str = os.environ.get("RK_HARNESS", "")
    if named or not cli:
        return named
    return next((h for h, var in HOOK_DETECT if os.environ.get(var)), "")


def is_codex() -> bool:
    """The hook runs under Codex: codex-hooks.json sets RK_HARNESS=codex (W1)."""
    return harness_name() == "codex"


def is_opencode() -> bool:
    """The hook runs under opencode: its plugin sets RK_HARNESS=opencode (I2)."""
    return harness_name() == "opencode"


def is_vibe() -> bool:
    """The hook runs under Mistral Vibe: `rk hook <event> vibe` (K2)."""
    return harness_name() == "vibe"


def project(data: dict[str, object]) -> str:
    """The session's project folder: under Codex, opencode and Vibe (STDIN_CWD) stdin
    cwd (a CLAUDE_PROJECT_DIR is inherited from a Claude Code shell, S13, S31); else
    CLAUDE_PROJECT_DIR, then stdin cwd; else the current folder."""
    if harness_name() in hook.constants.STDIN_CWD:
        return field(data, "cwd") or os.getcwd()
    return os.environ.get("CLAUDE_PROJECT_DIR") or field(data, "cwd") or os.getcwd()


# ---- the plugin and the installed rk ------------------------------------------------


def plugin_root() -> str:
    """The plugin root the harness exports to its hooks (PLUGIN_VARS); '' when unset
    (m15: this file lives in the rk package, its own path names no plugin; the kit
    notice and R7 are then skipped)."""
    names: tuple[str, ...] = PLUGIN_VARS.get(harness_name(), ("CLAUDE_PLUGIN_ROOT",))
    return next((v for v in map(os.environ.get, names) if v), "")


def plugin_version() -> str:
    """`version` of this plugin's plugin.json on disk; '' when it cannot be read or
    no plugin root is set."""
    if not plugin_root():
        return ""
    try:
        v: object = json.loads(
            (Path(plugin_root()) / ".claude-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        ).get("version")
    except (OSError, ValueError, AttributeError):
        return ""
    return v if isinstance(v, str) else ""


def shipped(name: str) -> str:
    """The absolute path of a script the package ships in research_kit/tools/
    (waste.sh, preflight.py): the one source of the path the delete refusal and
    `rk guide` name (W5, D-427, arch4 R13)."""
    return str(Path(__file__).resolve().parents[2] / "tools" / name)


def _which(name: str) -> str:
    """The program `name` on PATH, '' without one."""
    if hook.constants.WINDOWS:
        from research_kit.scripts import windows

        return windows.exe(name)
    import shutil

    return shutil.which(name) or ""


def rk_bin() -> str:
    """I3: the installed rk the hooks run, the first that is an executable file of
    $RK_BIN, rk on PATH, ~/.local/bin/rk (rk.exe on Windows); '' when none is (rk
    missing; a file that cannot run counts as missing, crit1 m3). The hooks never run
    or import a core file by path (D-288)."""
    exe: str = "rk.exe" if hook.constants.WINDOWS else "rk"
    for c in (
        os.environ.get("RK_BIN", ""), _which("rk"),
        str(Path.home() / ".local" / "bin" / exe),
    ):
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return ""


def on_path(rk: str) -> bool:
    """`rk` is what a plain `rk` in the session's shell runs."""
    import shutil

    found: str | None = shutil.which("rk.exe" if hook.constants.WINDOWS else "rk")
    return bool(rk and found) and os.path.realpath(rk) == os.path.realpath(found or "")


def _rk_cmd() -> str:
    """The rk command words agents paste in a deny text: `rk` when that runs the
    installed rk (or none is found: the text then names the install line), else its
    quoted path."""
    rk: str = rk_bin()
    return f'"{rk}"' if rk and not on_path(rk) else "rk"


def _with_install(text: str) -> str:
    """`text`, and the install line when rk is missing (a refusal it causes, R6)."""
    return f"{text} {hook.constants.INSTALL}" if not rk_bin() else text


# ---- the input ----------------------------------------------------------------------

STDIN_WAIT: float = 2.0  # seconds a hook waits on a stdin that has sent nothing yet


def _read_stdin() -> bytes | bytearray:
    """Stdin, read to its end (DB-197). A silence of STDIN_WAIT seconds ends the read
    only while no byte has come or the bytes so far parse: a hook started with an open,
    silent stdin returns instead of hanging, a writer that pauses mid-input is waited
    for (crit8 B1). On Windows, where select takes no pipe, always to its end."""
    if hook.constants.WINDOWS:
        return sys.stdin.buffer.read()
    raw: bytearray = bytearray()
    fd: int = sys.stdin.fileno()
    while True:
        if select.select([fd], [], [], STDIN_WAIT)[0]:
            chunk: bytes = os.read(fd, 1 << 16)
            if not chunk:
                return raw
            raw += chunk
        elif not raw or json_obj(raw) is not None:
            return raw


def json_obj(raw: bytes | bytearray) -> dict[str, object] | None:
    """`raw` parsed as a JSON object, else None."""
    try:
        data: object = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def field(data: dict[str, object], *keys: str) -> str:
    """data[k1][k2]... when it is a string, else "" (jq's `// empty` / `strings`)."""
    v: object = data
    for k in keys:
        v = v.get(k) if isinstance(v, dict) else None
    return v if isinstance(v, str) else ""


def strings(v: object) -> list[str]:
    """Every string in a JSON value, in order."""
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for x in v.values() for s in strings(x)]
    if isinstance(v, list):
        return [s for x in v for s in strings(x)]
    return []


def command(data: dict[str, object]) -> str:
    """tool_input.command; a list (an exec form, ["bash", "-lc", ...]) is joined with
    shlex.join, so it is judged rather than passed (M1: fails closed)."""
    v: object = data.get("tool_input")
    v = v.get("command") if isinstance(v, dict) else None
    if isinstance(v, list):
        return shlex.join(str(x) for x in v)
    return v if isinstance(v, str) else ""


def file_path(data: dict[str, object]) -> str:
    """tool_input.file_path (Claude Code), else filePath (opencode's documented key),
    else path (opencode 2.5.1's edit and write, as recorded)."""
    keys: tuple[str, ...] = ("file_path", "filePath", "path")
    return next((p for k in keys if (p := field(data, "tool_input", k))), "")


def drive(path: str) -> str:
    """On Windows C:/a for the /c/a of Git Bash: Python would join it to C:\\c\\a."""
    if hook.constants.WINDOWS and re.match(r"/[A-Za-z](?:/|\Z)", path):
        return f"{path[1].upper()}:/{path[3:]}"
    return path


def shell_cwd(data: dict[str, object]) -> str:
    """The folder a shell call runs in: stdin cwd (else the current folder), joined
    with tool_input.workdir when it is a string (Codex, opencode; K3)."""
    cwd: str = field(data, "cwd") or os.getcwd()
    wd: str = field(data, "tool_input", "workdir")
    return os.path.join(cwd, drive(wd)) if wd else cwd


def env_sid() -> str:
    """The first non-blank variable of SID_CHAIN, else '' (a copy of
    core.model.session_id)."""
    sids: list[str] = [os.environ.get(v, "").strip() for v in constants.SID_CHAIN]
    return next((sid for sid in sids if sid), "")


def hook_sid(data: dict[str, object]) -> str:
    """The session id of the hook input (`session_id`), else `env_sid()`; '' for
    neither."""
    return field(data, "session_id").strip() or env_sid()


def sid_token(sid: str) -> str:
    """core.model.sid_token's copy (D-288, D-497; test_ledger compares the two): an
    opencode id's last 8 characters (its random tail), any other id's first 8."""
    return sid[-8:] if re.fullmatch(r"ses_[0-9A-Za-z]{8,}", sid) else sid[:8]


# ---- the answer ---------------------------------------------------------------------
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
# C3: a Vibe hook can deny, not ask (V6). K5: the launcher carries a copy
VIBE_ASK: str = "Vibe hooks cannot ask: the user runs this line in their own terminal."


def add_context(text: str) -> int:
    """PreToolUse output that adds `text` and decides nothing."""
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "additionalContext": text,
    }}))
    return 0


# ---- the programs a hook starts, and their time -------------------------------------
# RK_RECALL_WAIT and RK_HOOK_TIMEOUT are cut here (rk session-start cuts
# RK_RECALL_WAIT the same). hooks.json gives each launcher call 30 s (N1; Claude Code's
# default would be 600 s), and the calls of one run share HOOK_BUDGET: the longest
# path of every event (pre-compact: four bounded calls, start: two) ends within
# HOOK_BUDGET plus Python's start plus the launcher's 2 s stdin wait, under 28 s at
# any setting (crit13 m2)
RECALL_WAIT_MAX: float = 12.0
HOOK_BUDGET: float = 24.0  # seconds all rk, git and ps calls of one `rk hook` run share
RK_TIMEOUT: float = 10.0  # seconds any other rk call may take (RK_HOOK_TIMEOUT)
# what a harness's hooks take their environment from, for the RK_HOOK_TIMEOUT hint
STARTED_FROM: dict[str, str] = {
    "opencode": "environment opencode's background service starts from, then run "
                "opencode service restart",
    "codex": "environment Codex starts from",
    "vibe": "environment Vibe starts from",
}


def seconds(name: str, default: float) -> float:
    """$name (seconds, at most RECALL_WAIT_MAX) when it is a finite number above
    zero; else `default` (nan, inf, 0, a negative number or text)."""
    try:
        wait: float = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return min(wait, RECALL_WAIT_MAX) if 0 < wait < float("inf") else default


def rk_timeout() -> float:
    """RK_TIMEOUT, or RK_HOOK_TIMEOUT (`seconds`): the bound of an rk call other
    than the pointers."""
    return seconds("RK_HOOK_TIMEOUT", RK_TIMEOUT)


def slow_rk() -> str:
    """What to do when rk is installed but ran out of time (DB-174, DB-175); it names
    the tool that runs (DB-255)."""
    where: str = STARTED_FROM.get(harness_name(), "environment Claude Code starts from")
    return (
        f"Check that {_rk_cmd()} --version answers in a terminal; if rk is only "
        f"slow, set RK_HOOK_TIMEOUT (seconds, at most {RECALL_WAIT_MAX:g}) in the "
        f"{where}."
    )


# ---- one hook call ------------------------------------------------------------------


class Call:
    """What one hook call has read, answered and spent. main.py makes it and hands it to
    whatever reads the input, answers, or starts a program."""

    def __init__(self, start: float | None = None) -> None:
        """`start` (a time.monotonic()): HOOK_BUDGET counts from there; None: the
        programs of this call share no budget (rk handoff snapshot, a test)."""
        self.start: float | None = start
        self.input: dict[str, object] | None = None  # as read, for _stays_refused
        self.given: dict[str, object] | None = None  # translated, set by _vibe_main
        self.no_prompt: bool = False  # set by _pre_tool: an opencode Code Mode call
        self.answered: bool = False  # `deny` has answered, for _stays_refused
        self.hung: bool = False  # an rk call ran out of time: no further rk call
        self.spent: bool = False  # HOOK_BUDGET, not a call's timeout, ran out (DB-229)

    def hook_input(self) -> dict[str, object]:
        """The hook input (stdin JSON); {} for none. A terminal on stdin is not read."""
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        return self.stdin_json() or {}

    def stdin_json(self) -> dict[str, object] | None:
        """The hook input object, else None. Under Vibe the input `_vibe_main` already
        read and translated (several handlers run on one input)."""
        if self.given is not None:
            return self.given
        try:
            self.input = json_obj(_read_stdin())
        except OSError:
            return None
        return self.input

    def deny(self, reason: str, decision: str = "deny", loses: bool = False) -> int:
        """Prints the PreToolUse decision; an ask becomes a deny where the user cannot
        be asked (`_no_ask`). `loses`: the call can lose work."""
        self.answered = True
        why: str = self._no_ask(loses) if decision == "ask" else ""
        if why:
            reason, decision = f"{reason} {why}", "deny"
        out: dict[str, object] = {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }}
        print(json.dumps(out))
        return 0

    def _no_ask(self, loses: bool) -> str:
        """The line that says why the user cannot be asked here; '' where a prompt
        shows."""
        if is_codex():
            return CODEX_ASK
        if is_vibe():
            return VIBE_ASK
        if is_opencode() and loses:
            return OPENCODE_LOSES
        return OPENCODE_CODEMODE if is_opencode() and self.no_prompt else ""

    def run(
        self, args: list[str], cwd: str, stdin: str = "", merge: bool = True,
        env: dict[str, str] | None = None, timeout: float | None = None,
    ) -> tuple[int, str]:
        """(exit code, stdout[+stderr]) of a command; (127, message) if it cannot start;
        (124, what it had written) when it outlives `timeout` seconds (it is killed) or
        the budget."""
        # imported here: a call that starts nothing never pays for it. `teammate` starts
        # ps on every lead Bash, Edit, Write and prompt call: +8 ms with the PATH
        # python, +15-17 ms with /usr/bin/python3 (crit12; a per-session cache could
        # save it)
        import subprocess

        cut: bool = False  # the budget, not `timeout`, bounds this program (DB-229)
        if self.start is not None:
            left: float = HOOK_BUDGET - (time.monotonic() - self.start)
            if left <= 0:
                self.hung = self.spent = True
                return 124, ""
            cut = timeout is None or left < timeout
            timeout = left if cut else timeout
        # a bare name; the other systems look on PATH only, and by themselves
        bare: bool = hook.constants.WINDOWS and not os.path.dirname(args[0])
        exe: str = _which(args[0]) if bare else args[0]
        if not exe:
            return 127, f"{args[0]}: not found\n"
        try:
            r: subprocess.CompletedProcess[bytes] = subprocess.run(
                # "replace": a lone surrogate in the text must not crash the hook
                [exe, *args[1:]], cwd=cwd, env=env,
                input=stdin.encode("utf-8", "replace"),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT if merge else subprocess.DEVNULL,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as e:
            self.hung = True
            self.spent = self.spent or cut
            return 124, (e.stdout or b"").decode("utf-8", "replace")
        except OSError as e:
            return 127, f"{args[0]}: {e.strerror}\n"
        return r.returncode, r.stdout.decode("utf-8", "replace")

    def rk(
        self, args: list[str], cwd: str, merge: bool = True, sid: str = "",
        stdin: str = "", timeout: float | None = None,
    ) -> tuple[int, str]:
        """`rk <args>` through I3, in `cwd`, the session id `sid` (when there is one) in
        RK_SESSION_ID and CLAUDE_CODE_SESSION_ID; (127, '') when rk is missing. Each
        run is bounded (`timeout`, default `rk_timeout()`, crit1 m1): once one ran out,
        the hook runs rk no more, (124, '') (a hung rk never holds a session for long).
        RK_HOOK_CALL, the folder `cwd` as the hook names it: rk does not take what it
        says on stderr for read (rk.py's `_tell`), and rk session-start leads with the
        handoff files (start_text.py)."""
        rk: str = rk_bin()
        if not rk:
            return 127, ""
        if self.hung:
            return 124, ""
        env: dict[str, str] = {**os.environ, "RK_HOOK_CALL": cwd}
        if sid:
            env.update(RK_SESSION_ID=sid, CLAUDE_CODE_SESSION_ID=sid)
        limit: float = rk_timeout() if timeout is None else timeout
        return self.run([rk, *args], cwd, stdin, merge, env, limit)

    def look(self, args: list[str], timeout: float) -> tuple[int, str]:
        """`run` of a git or ps command that only looks something up, without its
        stderr. That it was slow does not count as a hung rk."""
        hung: bool = self.hung
        got: tuple[int, str] = self.run(args, "/", merge=False, timeout=timeout)
        self.hung = hung
        return got

    def late(self, what: str = "rk") -> str:
        """Why `what` gave nothing: it did not answer in its own timeout, or the run's
        shared HOOK_BUDGET ran out first (DB-229)."""
        if self.spent:
            return (
                f"this hook run's {HOOK_BUDGET:g} s budget ran out before {what} "
                "answered"
            )
        return f"{what} did not answer in {rk_timeout():g} s"

    def teammate(self, data: dict[str, object]) -> bool:
        """True for a call from a subagent (its input carries agent_id) or from a pane
        teammate (DB-218, D-399). A pane teammate is its own session, so its input has
        no agent_id; its Claude Code process (CLAUDE_PID) was started with --team-name
        and --agent-id (both, D-403). A lead started with --agent carries agent_type as
        a teammate does, never those flags. CLAUDE_PID counts only while
        CLAUDE_CODE_SESSION_ID is the input's session_id (Claude Code sets both for its
        hooks; a test run from inside a session inherits them, without that id). No
        command line or no match: False, the lead's rules."""
        if field(data, "agent_id"):
            return True
        sid: str = field(data, "session_id")
        pid: str = os.environ.get("CLAUDE_PID", "")
        if (
            not sid
            or sid != os.environ.get("CLAUDE_CODE_SESSION_ID")
            or not pid.isdecimal()  # what int() reads
        ):
            return False
        line: str = self._command_line(pid)
        # both flags (they go together), the second with its value <name>@<team>: a
        # lead's opening prompt that only mentions them makes no teammate
        named: re.Match[str] | None = re.search(r" --agent-id [^\s@]+@", line)
        return " --team-name " in line and named is not None

    def teammate_name(self, data: dict[str, object]) -> str:
        """The name of the Claude Code teammate that `teammate` found, '' for a subagent
        without one: agent_id is `a<name>-<hex>` (DB-275), a pane's process has
        --agent-id <name>@<team>."""
        name: str = "([A-Za-z0-9_.-]+)"
        agent: str = field(data, "agent_id")
        m: re.Match[str] | None = (
            re.fullmatch(f"a{name}-[0-9a-f]+", agent) if agent else re.search(
                f" --agent-id {name}@", self._command_line(os.environ["CLAUDE_PID"])
            )
        )
        return m[1] if m is not None else ""

    def _command_line(self, pid: str) -> str:
        """The command line of process `pid`, from Windows itself or by ps, which gets
        two seconds; '' when there is no answer."""
        if hook.constants.WINDOWS:
            from research_kit.scripts import windows

            return windows.command_line(int(pid))
        # -ww: procps may cut the line at 80 columns when piped, and the flags sit far
        # right
        rc, out = self.look(["ps", "-ww", "-o", "args=", "-p", pid], 2.0)
        return out if rc == 0 else ""


# ---- the repo and its ledger --------------------------------------------------------


def has_ledger(folder: str | Path) -> bool:
    """`folder` holds pm/ledger.jsonl. False too for a folder that may not be entered or
    cannot exist, where Path.is_file raises on Python 3.9 (has_pm the same)."""
    return os.path.isfile(os.path.join(folder, "pm", "ledger.jsonl"))


def has_pm(folder: str | Path) -> bool:
    """`folder` holds a pm/ folder."""
    return os.path.isdir(os.path.join(folder, "pm"))


def _main_checkout(root: str) -> Path | None:
    """The main checkout of linked worktree `root`; None for any other folder, a
    submodule too. Read from the .git file (`gitdir: <main>/.git/worktrees/<name>`), so
    it holds while rk is missing (R5)."""
    try:
        text: str = (Path(root) / ".git").read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):  # a .git folder, none, or no possible path
        return None
    m: re.Match[str] | None = re.search(
        r"^gitdir: (.*[/\\]worktrees[/\\][^/\\\r\n]+)[ \t]*$", text, re.M
    )
    if m is None:
        return None
    git: Path = Path(root, m[1]).parent.parent  # an absolute gitdir wins over root
    return git.parent if git.name == ".git" else None


def ledger_main(root: str) -> str:
    """The main checkout of linked worktree `root` when it holds pm/ledger.jsonl, the
    ledger rk uses then (core.model.find_repo), also over a pm/ of the worktree's own;
    else ''."""
    main: Path | None = _main_checkout(root)
    return str(main) if main is not None and has_ledger(main) else ""


def worktree_ledger(root: str) -> bool:
    """`root` is a linked worktree whose main checkout holds pm/ledger.jsonl (pm/
    local-only: the worktree has none of its own)."""
    return bool(ledger_main(root))


def pm_root(root: str) -> str:
    """The folder whose pm/ holds this session's files: `root` when it has a pm/;
    a linked worktree without one (pm/ local-only: its ledger is the main
    checkout's) takes the main checkout's (DB-113 F3); else `root`."""
    if has_pm(root):
        return root
    main: Path | None = _main_checkout(root)
    return str(main) if main is not None and has_pm(main) else root


def kit_root(root: str) -> str:
    """The session's repo folder: `root` or the nearest parent holding
    pm/ledger.jsonl (a session started in a subfolder, hunt finding 3; rk finds the
    ledger the same way). The walk stops at the nearest git top level (a .git file or
    folder): a submodule or nested repo is not the kit repo. Else `root`."""
    start: Path = Path(os.path.abspath(root))
    for d in (start, *start.parents):
        if has_ledger(d):
            return root if d == start else str(d)
        if os.path.lexists(d / ".git"):
            break
    return root


def ledger_root(root: str) -> str | None:
    """The session's repo folder (kit_root) when it has a ledger or is a linked
    worktree whose rk finds one; else None: the ledger rules are off."""
    root = kit_root(root)
    return root if has_ledger(root) or worktree_ledger(root) else None


def git_common(d: Path) -> Path | None:
    """The git common folder of the checkout holding `d` (DB-193): the nearest .git
    folder, or what a .git file (a linked worktree) leads to; None outside git or when
    it cannot be read. Read from the files, git is not run (a prompt may call this)."""
    for f in (d, *d.parents):
        g: Path = f / ".git"
        if g.is_dir():
            return g.resolve()
        if g.is_file():
            return _common_of(g)
    return None


def _common_of(dotgit: Path) -> Path | None:
    """The folder that the commondir of the .git file's gitdir names, else the gitdir;
    None when one of them cannot be read."""
    try:
        m: re.Match[str] | None = re.match(
            r"gitdir: (.+)", dotgit.read_text(encoding="utf-8", errors="replace")
        )
        if m is None:
            return None
        gitdir: Path = (dotgit.parent / m[1].strip()).resolve()  # an absolute one wins
        named: Path = gitdir / "commondir"
        if not named.is_file():
            return gitdir
        return (gitdir / named.read_text(encoding="utf-8").strip()).resolve()
    except OSError:
        return None


# ---- the files only rk writes -------------------------------------------------------
# DB-160 (D-263): a target is judged by its path text, inside the repo or not, so the
# copy's files stay guarded too (DB-164)
SCRATCH_COPY: str = (
    " A scratch copy for a test: copy the whole pm folder into a folder outside the "
    "repo (cp -R pm <dir>/). The copy is guarded by its file names too: change it "
    "only through rk with --repo <dir>, never by hand."
)
# how a broken ledger line is mended, by harness, else HAND_FIX_CLAUDE. I4 (DB-251): the
# launcher (rk-hook.sh) holds byte-equal copies of these tails
HAND_FIX: dict[str, str] = {
    "opencode": "the fix is by hand, outside the agent, so ask the user.",
    "vibe": "the fix is by hand, outside the agent, so ask the user.",  # K6
    "codex": (
        "the fix is by hand, outside the agent: ask the user first (numbered options)."
    ),
}
HAND_FIX_CLAUDE: str = "the fix is by hand outside Claude, so ask the user."
# the refusal for each kind of file that guarded_file names; {rk}: how to call rk
GUARDED: dict[str, str] = {
    "ledger": (
        "pm/ledger.jsonl and pm/STATUS.md are written only by the ledger tool: "
        "{rk} <add|start|close|drop|shelve|reopen|set|supersede|reref|"
        "stage-close|import> ... STATUS.md is regenerated after every write "
        "(render rebuilds it), and everything in pm/ledger/ is the ledger too. A "
        "broken ledger line: run doctor "
        "({rk} doctor), it names the line; {fix}" + SCRATCH_COPY
    ),
    "notes": (
        "pm/viewer-notes.jsonl and pm/inbox.jsonl are written only through "
        'rk: {rk} note add "<text>" [--link ID]... --who <your name> (agents '
        "add notes, never edit or remove one; read with {rk} note list), "
        "{rk} inbox [take|dismiss] ... for the inbox. The viewer writes the "
        "user's notes and suggestions." + SCRATCH_COPY
    ),
    "record": (
        "pm/stages/<stage>/LEDGER.md is generated and written once by "
        "stage-close ({rk} stage-close <S-n> ...), never by hand: an edit "
        "would make it differ from the ledger it records. A correction is a "
        "new ledger entry in the current stage (rk add, rk set), not a change "
        "to this file." + SCRATCH_COPY
    ),
    "config": (
        "pm/config.json holds the user's settings (rk's sandbox switch is one), so "
        "a teammate or subagent never writes it: tell the lead what should change; "
        "the user decides."
    ),
    "gitfile": (
        "A worktree's .git file says which repo it belongs to, and rk finds the "
        "user's settings through it, so a teammate or subagent never writes it: "
        "tell the lead what is wrong with it."
    ),
}


def guarded_file(file_path: str, team: bool = False, root: str = "") -> str | None:
    """"ledger" for pm/ledger.jsonl, pm/STATUS.md and what rk reads of the folder
    pm/ledger (_of_ledger), judged below `root`, the project's folder, when the path
    lies in it, "notes" for the viewer
    stores pm/viewer-notes.jsonl and pm/inbox.jsonl (DF-3), "record" for
    pm/stages/<one folder>/LEDGER.md; when `team` (a teammate's file tool, D-692)
    also "config" for pm/config.json and "gitfile" for a worktree's .git file, which
    leads rk to that config; else None. Any spelling of the path counts
    (`_spelled_out`)."""
    parts: list[str] = _spelled_out(file_path)
    top: list[str] = _spelled_out(root) if root else []
    inside: list[str] = parts[len(top):] if parts[:len(top)] == top else parts
    if parts[-2:] in (["pm", "ledger.jsonl"], ["pm", "status.md"]) or any(
        inside[k:k + 2] == ["pm", "ledger"] and _of_ledger(inside[k + 2:])
        for k in range(len(inside))
    ):
        return "ledger"
    if parts[-2:] in (["pm", "viewer-notes.jsonl"], ["pm", "inbox.jsonl"]):
        return "notes"
    if team and parts[-2:] == ["pm", "config.json"]:
        return "config"
    if team and parts and re.fullmatch(r"\.git|git~\d+", parts[-1]):
        return "gitfile"
    if parts[-4:-2] == ["pm", "stages"] and parts[-1] == "ledger.md":
        return "record"
    return None


def _of_ledger(below: list[str]) -> bool:
    """Whether `below`, the parts of a path under pm/ledger/, may be the ledger's: the
    folder, a year, a pattern or any *.jsonl; a program's own module of that name is
    not."""
    return (
        not below
        or below[-1].endswith(".jsonl")
        or bool(re.fullmatch(r"\d{4}.*|.*[*?\[].*", below[0]))
        or bool(hook.constants.SHELL_WORD.search(below[0]))
    )


def _spelled_out(file_path: str) -> list[str]:
    """The parts of a path in one spelling. Any case, / or \\, doubled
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
    return parts


def guarded_reason(what: str) -> str:
    """The deny text for a write to a file guarded_file names `what`; while rk is
    missing it ends with the install line (R6)."""
    return _with_install(_guarded_text(what, _rk_cmd()))


def _guarded_text(what: str, rk: str) -> str:
    """The refusal for the kind of file `what`, with `rk` as the way to call rk."""
    return GUARDED[what].format(
        rk=rk, fix=HAND_FIX.get(harness_name(), HAND_FIX_CLAUDE)
    )


# ---- cache files --------------------------------------------------------------------


def cache_file(folder: str, prefix: str, key: str) -> Path | None:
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


def cached(path: Path) -> dict[str, object]:
    """The JSON object of a cache file; {} when there is none to read."""
    try:
        return json_obj(path.read_bytes()) or {}
    except OSError:
        return {}


def write_json(path: Path, data: dict[str, object]) -> bool:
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


def prune_kit_states(folder: Path) -> None:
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
