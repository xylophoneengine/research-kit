"""research-kit hooks: the one implementation of their rules (D-131).

    rk_hook.py guard-delete     PreToolUse Bash|PowerShell: deny deletes, ask for some
    rk_hook.py ledger-guard     PreToolUse Agent|SendMessage|Edit|Write|MultiEdit|
                                AskUserQuestion (and recall's file / question pointers)
    rk_hook.py handoff MODE     PreCompact / SessionStart: pre | post | start
    rk_hook.py prompt           UserPromptSubmit: a compact was announced

Run by the thin .sh wrappers next to this file, which find a Python 3 (find-python.sh)
and pass its command words in RK_PY_CMD for the lines agents paste (rk() and the deny
texts). Hook input is JSON on stdin; unparsable input means no opinion (exit 0).
stdlib only, json instead of jq, PureWindowsPath for paths. Python 3.9 (macOS system).
"""

from __future__ import annotations

import contextlib
import io
import json
import ntpath
import os
import re
import shlex
import sys
import time
from pathlib import Path, PureWindowsPath
from types import ModuleType

# The hook's Python runs on Windows: native (win32), or MSYS / Cygwin under Git Bash
# (their sys.platform is "msys" / "cygwin" and os.name is "posix").
WINDOWS: bool = sys.platform.startswith(("win", "cygwin", "msys")) or os.name == "nt"
# ponytail: the PS_* rules (PowerShell, cmd) read the text of the command, so
# obfuscation passes: Re`move-Item, & (Get-Command Remove-Item), a base64 string through
# Invoke-Expression, Start-Process cmd -ArgumentList '/c del x', wsl rm, pwsh /ec. The
# same class as an expansion at the bash command word ({rm,-rf,x}, $a x, /bin/r[m]; a
# quoted "rm" x is read, quotes removed): the ceiling of a text heuristic, not a bug; a
# PowerShell AST parse (or a sandbox) would lift it, if an agent ever tries it.
# The Bash deny set: rm, rmdir, unlink, rimraf (also npx / bunx / pnpx, npm / pnpm /
# yarn / bun exec|dlx|x, yarn / pnpm rimraf), srm, git rm / clean / worktree prune,
# git worktree remove --force, git branch -D, find -delete, rsync --delete* / --del /
# --remove-source-files / --remove-sent-files, Python rmtree / os.remove / os.unlink /
# os.rmdir, node code with rm / rmdir / unlink(Sync)(, perl code with unlink / rmdir /
# rmtree / remove_tree; the line of npx -c and npm exec -c|--call is judged as bash -c;
# asks: git worktree remove, branch -d, reset --hard, stash drop / clear. Ceiling
# (D-264, DB-100): git checkout -- <path> / -f, git restore, git switch
# --discard-changes and git reset --merge (they overwrite; a path cannot be told from
# a branch by the words), shred -u, git update-ref -d, bash <(...), Python
# from-imports (from os import remove), node / perl code in a script file, on stdin or
# under a computed or aliased name, and commands that overwrite (>, cp, mv) pass.
# Delete guard (A1, DB-86): the command is read the way bash reads it. _Lexer makes one
# quote-aware pass (heredoc bodies, $( ) / backtick / <( ) bodies, $'..', ${..},
# comments; a newline is ";"), shlex splits the rest into words and operators, and only
# the command word of each simple command decides. Linear time: no regex runs over the
# whole command (Python's re backtracks; a hook past its timeout lets the command run).
SEPS: str = ";&|()<>"
HIDE: dict[int, int] = {ord(c): 0xE000 + ord(c) for c in SEPS}  # quoted: a word char
SHOW: dict[int, int] = {v: k for k, v in HIDE.items()}
SUB: str = ""  # stands in a word for a $( ) / backtick / ${ } body (judged apart)
DOC: str = ""  # DOC<n>: the redirection target of heredoc n
OPS: re.Pattern[str] = re.compile(r"&>>?|[<>]{1,3}[&|]?|\|\||&&|\|&|;;&?|;&|[;&|()]")
ASSIGN: re.Pattern[str] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\[[^]]*\])?\+?=", re.A)
SHELL_C: re.Pattern[str] = re.compile(r"-[A-Za-z]*c[A-Za-z]*")  # -c, -lc, -xc
PY: re.Pattern[str] = re.compile(r"python[0-9.]*")
PYDEL: re.Pattern[str] = re.compile(
    r"rmtree|os\.remove|os\.unlink|os\.rmdir|\.unlink\("
)
DELETERS: frozenset[str] = frozenset({"rm", "rmdir", "unlink", "rimraf", "srm"})
# DB-135: node / perl code that deletes (also an argument of a script: every word)
NODE_DEL: str = r"\b(rm|rmdir|unlink)(Sync)?\s*\("
PERL_DEL: str = r"\b(unlink|rmdir|rmtree|remove_tree)\b"
# npx / bunx / pnpx, and npm / pnpm / yarn / bun exec|dlx|x: a rimraf word deletes
PKG_RUN: frozenset[str] = frozenset({"npx", "bunx", "pnpx"})
PKG_EXEC: frozenset[str] = frozenset({"npm", "pnpm", "yarn", "bun"})
PS_DELETERS: frozenset[str] = frozenset({"remove-item", "ri", "rd", "del", "erase"})
SHELLS: frozenset[str] = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
# a pipeline into one of these runs what the commands before it print
RUNNERS: frozenset[str] = SHELLS | {"eval", "source", ".", "ssh", "xargs", "parallel"}
WIN_RUNNERS: frozenset[str] = frozenset({"powershell", "pwsh", "cmd"})  # on Windows
RESERVED: frozenset[str] = frozenset({
    "!", "{", "}", "if", "then", "elif", "else", "fi", "while", "until", "do", "done",
    "esac", "coproc",
})
# words that run their arguments as a command: their options that take a value
# (FLAGS below holds those that take none)
WRAPPERS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "-C", "-S", "--unset", "--chdir", "--split-string"}),
    "sudo": frozenset({
        "-u", "-g", "-C", "-D", "-h", "-p", "-R", "-r", "-T", "-t", "-U", "--user",
        "--group", "--chdir", "--host", "--prompt", "--role", "--type", "--other-user",
        "--close-from", "--chroot", "--command-timeout",
    }),
    "doas": frozenset({"-u", "-C"}),
    "xargs": frozenset({
        "-a", "-d", "-E", "-I", "-J", "-L", "-n", "-P", "-R", "-S", "-s", "--arg-file",
        "--delimiter", "--max-args", "--max-procs", "--max-chars", "--max-lines",
    }),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n", "-p", "--class", "--classdata"}),
    "stdbuf": frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "exec": frozenset({"-a"}),
    "command": frozenset(),
    "builtin": frozenset(),
    "nohup": frozenset(),
    "time": frozenset(),
    "setsid": frozenset(),
    "caffeinate": frozenset({"-t", "-w"}),
    "flock": frozenset({"-w", "-E", "--timeout", "--conflict-exit-code"}),
    "script": frozenset({"-F", "-t", "-T"}),  # macOS: script [-q] file command
    "parallel": frozenset({"-j", "--jobs", "-S", "--sshlogin", "-a", "--arg-file"}),
}
# their flags that take no value, as their manuals list them (T-267 m1); an option in
# neither table may take the next word as a value, so _net reads further (D-265)
FLAGS: dict[str, frozenset[str]] = {
    "env": frozenset({"-i", "-0", "-v", "--ignore-environment", "--null", "--debug"}),
    "sudo": frozenset({
        "-A", "-B", "-b", "-E", "-H", "-i", "-K", "-k", "-l", "-n", "-P", "-S", "-s",
        "-V", "-v", "--askpass", "--bell", "--background", "--preserve-env",
        "--set-home", "--login", "--remove-timestamp", "--reset-timestamp", "--list",
        "--non-interactive", "--preserve-groups", "--stdin", "--shell", "--version",
        "--validate",
    }),
    "doas": frozenset({"-n", "-s", "-L"}),
    "xargs": frozenset({
        "-0", "-o", "-p", "-r", "-t", "-x", "--null", "--open-tty", "--interactive",
        "--no-run-if-empty", "--verbose", "--exit",
    }),
    "ionice": frozenset({"-t", "--ignore"}),
    "timeout": frozenset({"-v", "--verbose", "--foreground", "--preserve-status"}),
    "exec": frozenset({"-c", "-l"}),
    "command": frozenset({"-p"}),
    "time": frozenset({"-p"}),
    "setsid": frozenset({"-c", "-f", "-w", "--ctty", "--fork", "--wait"}),
    "caffeinate": frozenset({"-d", "-i", "-m", "-s", "-u"}),
    "flock": frozenset({
        "-s", "-x", "-n", "-u", "-o", "--shared", "--exclusive", "--nonblock",
        "--unlock", "--close",
    }),
    "script": frozenset({"-a", "-d", "-e", "-k", "-p", "-q", "-r"}),
}
# a heredoc body is data when every command of the line only shows or writes text
TEXT_ONLY: frozenset[str] = frozenset({
    "cat", "tee", "echo", "printf", "true", ":", "cd", "mkdir", "ls", "wc", "head",
    "tail", "grep",
})
GIT_TEXT: frozenset[str] = frozenset({"add", "commit", "diff", "log", "show", "status"})
GIT_ARG: frozenset[str] = frozenset({
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
    "--config-env", "--super-prefix",
})
# git -c keys whose value git runs as a shell command (endings, lower case)
GIT_CMD_KEYS: tuple[str, ...] = (
    "pager", "editor", "command", "program", "helper", "textconv", "clean",
    "smudge", "process", "driver", "difffilter", "external", "cmd", "uploadpack",
    "receivepack", "fsmonitor", "askpass", "hook",
)
SSH_ARG: str ="BbcDEeFIiJLlmOoPpQRSWw"  # ssh -X <value>
FIND_EXEC: frozenset[str] = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# see _net: the words _simple judges as a command word (python and shells are judged
# anywhere in argv already)
NET: frozenset[str] = DELETERS | PKG_RUN | PKG_EXEC | {
    "git", "find", "ssh", "eval", "watch", "rsync", "node", "nodejs", "perl"
}
DEPTH: int = 8  # bash -c / eval / heredoc levels judged again
NEST: int = 40  # $( ) / quote levels inside one pass (Python's stack)
MAX_CMD: int = 100_000  # longer: not parsed (shlex is quadratic in one long word)
WORK: int = 4 * MAX_CMD  # characters scanned over all levels of one command
BIG_DEL: str = (
    r"(^|[^\w.-])(rm|rmdir|unlink|clean|remove|prune|-delete|rmtree|rimraf|srm"
    r"|--del(ete)?|--remove-(source|sent)-files)\b|(rm|rmdir|unlink)Sync\b"
)
# PowerShell (case-insensitive): Remove-Item and its aliases at a command position
# (also behind & or .), cmd /c del|rd, and .NET Delete() calls
PS_DEL: tuple[str, ...] = (
    r"(?i)(^|[;|&({=,]|\$\(|@\()\s*([&.]\s*)?(microsoft\.powershell\.management\\)?"
    r"(remove-item|ri|rm|rmdir|rd|del|erase)(\s|$|[;|&()}])",
    r"(?i)(::|\.)delete\s*\(",
)
# pairs (both somewhere on one line; two searches, no `.*` between them): cmd /c|/k|/r
# (after other /x switches) with del|rd, % / ForEach-Object calling a Delete member,
# and PowerShell with an encoded command (it cannot be read: deny it)
PS_PAIRS: tuple[tuple[str, str], ...] = (
    (
        r"(?i)(^|[^\w.-])cmd(\.exe)?(\s+//?\w)*\s+//?[ckr]\b",
        r"(?i)\b(del|erase|rd|rmdir)\b",
    ),
    (
        r"(?i)(^|[;|&({]|\$\()\s*(%|foreach-object|foreach)\s",
        r"(?i)(^|[^\w.-])delete\b",
    ),
    (r"(?i)(^|[^\w.-])(powershell|pwsh)(\.exe)?\s", r"(?i)\s-(e|ec|enc\w*)(\s|$)"),
)
# PowerShell run by another word (powershell / pwsh with -Command or a positional
# command, iex, [scriptblock]::Create: DB-100 m5) around a delete word
PS_WRAP: str = (
    r"(?i)(^|[^\w.-])(powershell(\.exe)?|pwsh(\.exe)?|iex|invoke-expression"
    r"|\[scriptblock\]::create)\b"
)
PS_WORD: str = r"(?i)(^|[^\w.-])(remove-item|ri|rm|rmdir|rd|del|erase)(\s|$|[;|&)}'\"])"
CAP: int = 2000  # above it the waste.sh read-only exception is not tried (deny)
# the waste.sh read rule (P9, DB-159): commands that only read, with any options
READERS: frozenset[str] = frozenset(
    {"grep", "egrep", "fgrep", "wc", "head", "tail", "cat", "ls", "cd"}
)
# readers that read only with these options (an allowlist: none runs a program or
# writes a file): short ones without a value, short ones taking the rest of the word
# or the next word, long ones (a value after = or in the next word). Ceiling: rg
# documents a config file named by RIPGREP_CONFIG_PATH whose lines are options (so
# --pre), and git documents diff.external / GIT_EXTERNAL_DIFF and textconv drivers
# that diff / log / show run: a file the command text does not show runs the helper,
# like a script that calls it (not judged here)
READ_OPTS: dict[str, tuple[str, str, frozenset[str]]] = {
    "rg": ("0abcFHhiIlLnNopPqsSuUvVwx.", "ABCdeEfgjmMrtT", frozenset({
        "--", "--after-context", "--before-context", "--context", "--regexp",
        "--file", "--glob", "--iglob", "--threads", "--max-count", "--max-columns",
        "--replace", "--type", "--type-not", "--max-depth", "--encoding", "--count",
        "--count-matches", "--files", "--files-with-matches", "--files-without-match",
        "--fixed-strings", "--follow", "--hidden", "--ignore-case", "--smart-case",
        "--case-sensitive", "--invert-match", "--line-number", "--no-line-number",
        "--no-filename", "--with-filename", "--no-heading", "--heading",
        "--only-matching", "--word-regexp", "--line-regexp", "--multiline",
        "--multiline-dotall", "--pcre2", "--text", "--unrestricted", "--no-ignore",
        "--no-ignore-vcs", "--no-messages", "--no-config", "--color", "--colors",
        "--column", "--null", "--quiet", "--sort", "--sortr", "--stats",
        "--type-list", "--vimgrep", "--json", "--trim", "--passthru",
        "--max-filesize", "--byte-offset", "--pretty", "--context-separator",
        "--help", "--version",
    })),
    "diff": ("abBdeEinNpqrsTtuwyZ", "CUWxXILSF", frozenset({  # not -l: it runs pr
        "--", "--brief", "--report-identical-files", "--context", "--unified",
        "--normal", "--side-by-side", "--width", "--text", "--recursive",
        "--new-file", "--unidirectional-new-file", "--ignore-case",
        "--ignore-tab-expansion", "--ignore-trailing-space", "--ignore-space-change",
        "--ignore-all-space", "--ignore-blank-lines", "--ignore-matching-lines",
        "--strip-trailing-cr", "--label", "--show-c-function", "--show-function-line",
        "--exclude", "--exclude-from", "--minimal", "--suppress-common-lines",
        "--left-column", "--color", "--no-dereference", "--expand-tabs",
        "--initial-tab", "--tabsize", "--from-file", "--to-file", "--help",
        "--version",
    })),
    "shellcheck": ("ahVx", "CeifoPsSW", frozenset({
        "--", "--check-sourced", "--color", "--include", "--exclude",
        "--extended-analysis", "--format", "--list-optional", "--norc", "--enable",
        "--source-path", "--shell", "--severity", "--version", "--wiki-link-count",
        "--external-sources", "--help",
    })),
}
# find: its tests and options that run nothing and write no file (not -exec*, -ok*,
# -delete, -fprint*, -fls); a word like -7 (-mtime -7) is a value
FIND_READ: frozenset[str] = frozenset({
    "-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex",
    "-iregex", "-regextype", "-type", "-xtype", "-maxdepth", "-mindepth", "-depth",
    "-d", "-print", "-print0", "-printf", "-ls", "-newer", "-mtime", "-mmin", "-atime",
    "-amin", "-ctime", "-cmin", "-size", "-empty", "-perm", "-user", "-group", "-uid",
    "-gid", "-nouser", "-nogroup", "-links", "-lname", "-ilname", "-inum", "-samefile",
    "-readable", "-writable", "-executable", "-prune", "-not", "-o", "-a", "-or",
    "-and", "-true", "-false", "-quit", "-follow", "-xdev", "-mount", "-L", "-H", "-P",
    "-E", "-x", "-s",
})
TO_WASTE: str = (
    "Deleting is off. Subagent/teammate: put one line per item at column 0 of your "
    "report: TO-WASTE: <path> -- <reason>; the lead moves it."
)
# "compact" before a noun is an adjective ("prepare a compact table": hunt finding 8):
# without "for", the word must end the clause or be followed by now / soon / the session
_CLAUSE_END: str = (
    r"(?=\s*(?:[.,;:!?]|$)|\s+(?:now|soon|the (?:session|context|chat)\b))"
)
COMPACT_RE: re.Pattern[str] = re.compile(
    r"get ready for (a |the )?compact|ready for compaction"
    r"|prepare for (a |the )?compact|\bi.?m stopping here"
    r"|prepare (a |the )?compact(ion)?" + _CLAUSE_END
    + r"|\b(?:time to|let.?s|going to|about to|ready to) compact" + _CLAUSE_END
    + r"|\bcompact(?:ing)? (?:now|soon)\b",
    re.I,
)
# handoff-<date>[-<token>].md, auto-<UTC stamp>[-<token>].md (S-6 R7: token = the code
# of the session's claimed stage, else its sid8; no token: an older kit's file)
HANDOFF_RE: re.Pattern[str] = re.compile(
    r"handoff-[0-9]{4}-[0-9]{2}-[0-9]{2}(?:-([A-Za-z0-9_.-]+))?\.md"
)
AUTO_RE: re.Pattern[str] = re.compile(
    r"auto-[0-9]{8}T[0-9]{6}Z(?:-([A-Za-z0-9_.-]+))?\.md"
)
PRUNE: frozenset[str] = frozenset(
    {".git", "node_modules", ".build", ".worktrees", ".venv", "WASTE"}
)


# ---- shared -------------------------------------------------------------------


def _plugin() -> str:
    return os.environ.get("CLAUDE_PLUGIN_ROOT") or str(
        Path(__file__).resolve().parent.parent
    )


def _rk() -> str:
    return f"{_plugin()}/skills/research-kit/scripts/rk.py"


def _py_cmd() -> str:
    """The Python command words agents paste (find-python.sh decides them)."""
    return os.environ.get("RK_PY_CMD") or "python3"


def _deny(reason: str, decision: str = "deny") -> int:
    out: dict[str, object] = {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}
    print(json.dumps(out))
    return 0


def _stdin_json() -> dict[str, object] | None:
    try:
        data: object = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _field(data: dict[str, object], *keys: str) -> str:
    """data[k1][k2]... when it is a string, else "" (jq's `// empty` / `strings`)."""
    v: object = data
    for k in keys:
        v = v.get(k) if isinstance(v, dict) else None
    return v if isinstance(v, str) else ""


def _run(args: list[str], cwd: str, stdin: str = "", merge: bool = True,
         env: dict[str, str] | None = None) -> tuple[int, str]:
    """(exit code, stdout[+stderr]) of a command; (127, message) if it cannot start."""
    import subprocess  # here: the guard-delete path never needs it (one start per call)

    try:
        r: subprocess.CompletedProcess[bytes] = subprocess.run(
            # "replace": a lone surrogate in the text must not crash the hook
            args, cwd=cwd, input=stdin.encode("utf-8", "replace"), env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if merge else subprocess.DEVNULL,
        )
    except OSError as e:
        return 127, f"{args[0]}: {e.strerror}\n"
    return r.returncode, r.stdout.decode("utf-8", "replace")


def _rk_run(
    args: list[str], cwd: str, merge: bool = True, env: dict[str, str] | None = None
) -> tuple[int, str]:
    return _run([sys.executable, "-I", _rk(), *args], cwd, merge=merge, env=env)


def _worktree_ledger(root: str) -> bool:
    """A linked worktree (a .git file naming .git/worktrees/, not a submodule) whose
    rk finds the main checkout's ledger (pm/ local-only: none of its own)."""
    git: Path = Path(root) / ".git"
    try:
        text: str = git.read_text(encoding="utf-8", errors="replace")
    except OSError:  # a .git folder, or none
        return False
    if not re.search(r"^gitdir: .*[/\\]worktrees[/\\]", text, re.M):
        return False
    return _rk_run(["list", "--limit", "1"], root)[0] == 0


def _kit_root(root: str) -> str:
    """The session's repo folder: `root` or the nearest parent holding
    pm/ledger.jsonl (a session started in a subfolder, hunt finding 3; rk finds the
    ledger the same way). The walk stops at the nearest git top level (a .git file or
    folder): a submodule or nested repo is not the kit repo. Else `root`."""
    start: Path = Path(os.path.abspath(root))
    for d in (start, *start.parents):
        if (d / "pm" / "ledger.jsonl").is_file():
            return root if d == start else str(d)
        if os.path.lexists(d / ".git"):
            break
    return root


# ---- recall (v0.3 context injection, design 3.7) ------------------------------

CEILING: int = 9500  # characters of one hook's output (Claude Code cuts at 10,000)
RECALL_WAIT: float = 3.0  # seconds a hook waits for recall.py; then it says nothing
# RK_RECALL_WAIT is cut here: hooks.json sets no timeout, so Claude Code's default
# applies (60 s or more, not checked here), and a stalled lookup must not get the
# hook stopped before today's block is printed
RECALL_WAIT_MAX: float = 30.0
_LATE: list[bool] = [False]  # a recall call still runs: main() exits without joining


def _recall_path() -> Path:
    return Path(_plugin()) / "skills" / "research-kit" / "scripts" / "recall.py"


def _recall_module() -> ModuleType:
    """recall.py loaded by file location (python3 -I drops the script dir from
    sys.path; as ui.py loads ledger.py)."""
    import importlib.util
    from importlib.machinery import ModuleSpec

    name: str = "rk_recall"
    if name in sys.modules:
        return sys.modules[name]
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, _recall_path()
    )
    if spec is None or spec.loader is None:
        raise ImportError("recall.py")
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look the module up here
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return mod


def _fit(text: str, budget: int) -> str:
    """`text` cut at a line end to `budget` characters, its printed newline counted."""
    text = text.rstrip("\n")
    if len(text) < budget:
        return text
    cut: str = text[:max(budget - 1, 0)]
    return cut[:cut.rfind("\n")] if "\n" in cut else ""


def _recall(func: str, budget: int, *args: object) -> str:
    """recall.<func>(*args, budget) as text fit to `budget`; '' when recall.py is
    missing, raises, exits, returns no str or takes over RECALL_WAIT (R12: a hook
    never fails or changes today's output because of recall). Its stdout and stderr
    are held while it runs, so nothing it prints reaches the hook output.
    Recall marks what it showed only when told (DB-131): `confirm()` runs here, in
    the hook's own thread, once the text is in hand and fits; a call that outlives
    the wait is abandoned with its marks unwritten."""
    import threading

    if budget <= 1 or not _recall_path().is_file():
        return ""
    # [text, the module's confirm]; text None: nothing came back (failure, too slow)
    box: list[object] = [None, None]

    def run() -> None:
        try:
            mod: ModuleType = _recall_module()
            mod.DEFER = True
            getattr(mod, "PENDING", []).clear()  # a stub recall has none
            box[1] = getattr(mod, "confirm", None)
            # the printed newline counts: recall may fill up to budget - 1 characters
            box[0] = getattr(mod, func)(*args, budget - 1)
        except BaseException:  # SystemExit and KeyboardInterrupt in recall too
            box[0] = None

    out, err = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = io.StringIO()
    # ponytail: a call over RECALL_WAIT is abandoned, not killed (Python cannot kill a
    # thread); main() then leaves with os._exit. What it prints after that is lost.
    t: threading.Thread = threading.Thread(target=run, daemon=True)
    try:
        t.start()
        t.join(_wait())
    finally:
        sys.stdout, sys.stderr = out, err
    if t.is_alive():
        _LATE[0] = True
        return ""
    res: object = box[0]
    if not isinstance(res, str):
        return ""
    text: str = _fit(res, budget)
    if text == res.rstrip("\n"):  # all of it is printed: only then it counts as shown
        confirm: object = box[1]  # of the module this call loaded
        if callable(confirm):
            try:
                confirm()
            except Exception:  # noqa: BLE001 - never fails the hook
                pass
    return text


def _wait() -> float:
    """RECALL_WAIT, or RK_RECALL_WAIT (seconds, at most RECALL_WAIT_MAX) when that
    is a finite number above zero (nan, inf, 0, a negative number or text:
    RECALL_WAIT)."""
    try:
        wait: float = float(os.environ.get("RK_RECALL_WAIT", ""))
    except ValueError:
        return RECALL_WAIT
    return min(wait, RECALL_WAIT_MAX) if 0 < wait < float("inf") else RECALL_WAIT


def _recall_off(root: str) -> bool:
    """RK_RECALL=off, or pm/config.json "recall": "off": no prompt or file pointers."""
    if os.environ.get("RK_RECALL", "").strip().lower() == "off":
        return True
    try:
        cfg: object = json.loads(
            (Path(_pm_root(root)) / "pm" / "config.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return False
    return isinstance(cfg, dict) and str(cfg.get("recall", "")).lower() == "off"


def _repo_rel(root: str, base: str, path: str) -> str:
    """`path` (absolute, or relative to `base`) relative to `root` with / separators;
    '' when it lies outside `root`."""
    try:
        rel: str = os.path.relpath(
            os.path.realpath(os.path.join(base, path)), os.path.realpath(root)
        )
    except ValueError:  # Windows: another drive
        return ""
    if rel in (os.curdir, os.pardir) or rel.startswith(os.pardir + os.sep):
        return ""
    return "" if os.path.isabs(rel) else rel.replace(os.sep, "/")


def _file_pointers(data: dict[str, object], root: str) -> int:
    """PreToolUse Edit / Write / MultiEdit of a file in the repo that no deny branch
    took: recall's pointers as additionalContext (3.7 d); lead sessions only."""
    sid: str = _hook_sid(data)
    if _field(data, "agent_id") or not sid or _recall_off(root):
        return 0
    rel: str = _repo_rel(
        root, _field(data, "cwd") or root, _field(data, "tool_input", "file_path")
    )
    # recall gets the folder that holds the ledger (a linked worktree's main checkout,
    # crit1 F2); the path stays relative to this checkout's root
    text: str = (
        _recall("file_pointers", 500, Path(_pm_root(root)), sid, rel) if rel else ""
    )
    return _context(text) if text else 0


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


ASK_AGAIN: str = (
    "Read them, then ask again if the question still stands: the same question "
    "passes now."
)


def _question_pointers(data: dict[str, object], root: str) -> int:
    """PreToolUse AskUserQuestion (3.7 d): earlier decisions on the question. Sent as
    additionalContext; with RK_RECALL_ASK=deny (or first) the call is refused once with
    them as the reason (recall marks the question, so the same one then passes)."""
    sid: str = _hook_sid(data)
    if _field(data, "agent_id") or not sid or _recall_off(root):
        return 0
    text: str = "\n".join(_strings(data.get("tool_input")))[:2000]
    found: str = (
        _recall("pointers", 600, Path(_pm_root(root)), sid, text, "question")
        if text.strip() else ""
    )
    if not found:
        return 0
    if os.environ.get("RK_RECALL_ASK", "").strip().lower() in ("deny", "first"):
        return _deny(f"{found}\n{ASK_AGAIN}")
    return _context(found)


# ---- guard-delete -------------------------------------------------------------


def _hit(pattern: str, text: str) -> bool:
    """grep -Eq: a match on some line of `text`. re.ASCII: \\s is grep's C-locale
    [[:space:]]; bash does not split words at U+00A0 etc."""
    return any(re.search(pattern, ln, re.A) for ln in text.split("\n"))


class _Unreadable(Exception):
    """The guard cannot read the command as the shell would: ask the lead."""


class _TooDeep(_Unreadable):
    """Nesting over DEPTH / NEST: never skipped, even inside a body."""


class _Lexer:
    """One left-to-right pass over a command, quoted as bash (or PowerShell) quotes it.
    run(): the shlex input of the top level, and `skels`, that of every $( ) /
    backtick / <( ) body; `docs`: heredoc bodies, numbered where their operator stood
    (DOC<n>). Quoted ; & | ( ) < > are hidden (HIDE): a word of them is no operator."""

    def __init__(self, text: str, ps: bool, work: list[int],
                 skels: list[str] | None = None, docs: list[str] | None = None) -> None:
        self.s: str = text
        self.ps: bool = ps
        self.work: list[int] = work  # characters scanned so far, shared per command
        self.esc: str = "`" if ps else "\\"
        self.skels: list[str] = [] if skels is None else skels
        self.docs: list[str] = [] if docs is None else docs

    def spend(self, n: int) -> None:
        """Count n scanned characters; over WORK the command is not judged (crit1 B1:
        a hook past its timeout lets the command run)."""
        self.work[0] += n
        if self.work[0] > WORK:
            raise _TooDeep(f"over {WORK} characters to scan")

    def run(self) -> tuple[str, list[str]]:
        return self._scan(0, False, 0)[0], self.skels

    def _keep(self, skel: str) -> None:
        if skel.strip():
            self.skels.append(skel)

    def _scan(self, i: int, sub: bool, nest: int) -> tuple[str, int]:
        """Command text from i to the ) closing a $( / <( (sub), else to the end."""
        if nest > NEST:
            raise _TooDeep("nested too deep")
        s: str = self.s
        n: int = len(s)
        out: list[str] = []
        pend: list[tuple[str, bool, bool, int]] = []  # heredocs waiting for the newline
        depth: int = 0
        boundary: bool = True  # a word starts here (so a # starts a comment)
        while i < n:
            c: str = s[i]
            two: str = s[i:i + 2]
            if c == ")" and sub and depth == 0:
                if pend:
                    raise _Unreadable("here-document without its end line")
                return "".join(out), i + 1
            if c == "\n":
                out.append(" ; ")
                i = self._bodies(i + 1, pend, nest)
                boundary = True
                continue
            if c == "#" and boundary:
                j: int = s.find("\n", i)
                i = n if j < 0 else j
                continue
            if self.ps and two == "<#":
                j = s.find("#>", i + 2)
                if j < 0:
                    raise _Unreadable("no closing #>")
                out.append(" ")
                i = j + 2
                continue
            boundary = c in " \t" + SEPS
            if c == self.esc:
                if i + 1 >= n:
                    raise _Unreadable("an escape at the end")
                if s[i + 1] != "\n":  # backslash-newline joins the lines
                    out.append("\\" + s[i + 1].translate(HIDE))
                i += 2
            elif self.ps and c == "\\":
                out.append("\\\\")
                i += 1
            elif self.ps and two in ("@'", '@"'):  # here-string, to a line '@ / "@
                j = s.find("\n" + s[i + 1] + "@", i + 2)
                if j < 0:
                    raise _Unreadable("no closing here-string")
                body: str = (
                    self._dq(i + 2, False, nest + 1, j)[0] if two == '@"'
                    else s[i + 2:j]
                )  # text, as a '...' string: the PS rules see it (crit1 N2: iex @'..'@)
                out.append(shlex.quote(body.translate(HIDE)))
                i = j + 3
            elif c == "'":
                j = s.find("'", i + 1)
                if j < 0:
                    raise _Unreadable("no closing quotation")
                out.append(s[i:j + 1].translate(HIDE))
                i = j + 1
            elif c == '"':
                body, i = self._dq(i + 1, True, nest + 1, n)
                out.append('"' + body + '"')
            elif two == "$'" and not self.ps:  # ANSI-C quoting: escapes kept literally
                j = i + 2
                while j < n and s[j] != "'":
                    j += 2 if s[j] == "\\" else 1
                if j >= n:
                    raise _Unreadable("no closing quotation")
                text: str = re.sub(r"\\(.)", r"\1", s[i + 2:j], flags=re.S)
                out.append(shlex.quote(text.translate(HIDE)))
                i = j + 1
            elif two == "$(" or (two == "@(" if self.ps else two in ("<(", ">(")):
                i = self._sub(i, nest)
                out.append(SUB)
            elif c == "`":
                i = self._backtick(i + 1, nest)
                out.append(SUB)
            elif two == "${":
                i = self._param(i + 2, nest)
                out.append(SUB)
            elif s.startswith("<<<", i):
                out.append("<<<")
                i += 3
            elif two == "<<" and not self.ps:
                i, slot = self._heredoc(i + 2, pend)
                out.append(f" <{DOC}{slot} ")
            else:
                depth += 1 if c == "(" else -1 if c == ")" else 0
                out.append(c)
                i += 1
        if sub:
            raise _Unreadable("no closing )")
        if pend:
            raise _Unreadable("here-document without its end line")
        return "".join(out), i

    def _sub(self, i: int, nest: int) -> int:
        """$( / <( / >( / @( at i: its body is kept; the index after its )."""
        if self.s.startswith("$((", i):  # arithmetic, if its parens close with ))
            depth: int = 2
            j: int = i + 3
            while j < len(self.s) and depth > 1:
                depth += 1 if self.s[j] == "(" else -1 if self.s[j] == ")" else 0
                j += 1
            self.spend(j - i)  # crit1 B1b: each probe may scan far ahead
            if depth == 1 and self.s[j:j + 1] == ")":  # $( ) / backticks inside run
                self._dq(i + 3, False, nest + 1, j - 1)
                return j + 1
            # else bash reads $( (...) ...): a command
        skel, i = self._scan(i + 2, True, nest + 1)
        self._keep(skel)
        return i

    def _dq(self, i: int, quoted: bool, nest: int, stop: int) -> tuple[str, int]:
        """A "..." body from i (quoted), or an expanded heredoc body up to stop: the
        text for shlex; $( ), backtick and ${ } bodies are judged as commands."""
        if nest > NEST:
            raise _TooDeep("nested too deep")
        s: str = self.s
        out: list[str] = []
        while i < stop:
            c: str = s[i]
            two: str = s[i:i + 2]
            if quoted and c == '"':
                return "".join(out), i + 1
            if c == self.esc:
                if i + 1 >= stop:
                    raise _Unreadable("an escape at the end")
                if s[i + 1] != "\n":
                    out.append("\\" + s[i + 1].translate(HIDE))
                i += 2
            elif self.ps and c == "\\":
                out.append("\\\\")
                i += 1
            elif two == "$(":
                i = self._sub(i, nest)
                out.append(SUB)
            elif c == "`":
                i = self._backtick(i + 1, nest)
                out.append(SUB)
            elif two == "${":
                i = self._param(i + 2, nest)
                out.append(SUB)
            else:
                out.append(c.translate(HIDE))
                i += 1
        if quoted:
            raise _Unreadable("no closing quotation")
        return "".join(out), i

    def _backtick(self, i: int, nest: int) -> int:
        """`...` from i: its body, unescaped as bash does, is lexed on its own."""
        s: str = self.s
        buf: list[str] = []
        while i < len(s) and s[i] != "`":
            if s[i] == "\\" and s[i + 1:i + 2] in ("`", "$", "\\"):
                buf.append(s[i + 1])
                i += 2
            else:
                buf.append(s[i])
                i += 1
        if i >= len(s):
            raise _Unreadable("no closing backtick")
        self.spend(len(buf))
        inner: _Lexer = _Lexer(
            "".join(buf), self.ps, self.work, self.skels, self.docs
        )
        self._keep(inner._scan(0, False, nest + 1)[0])
        return i + 1

    def _param(self, i: int, nest: int) -> int:
        """${...} from i: only the $( ) / backtick bodies inside it run."""
        if nest > NEST:
            raise _TooDeep("nested too deep")
        s: str = self.s
        while i < len(s):
            c: str = s[i]
            two: str = s[i:i + 2]
            if c == "}":
                return i + 1
            if c == self.esc:
                i += 2
            elif c == '"':
                i = self._dq(i + 1, True, nest + 1, len(s))[1]
            elif two == "$(":
                i = self._sub(i, nest)
            elif c == "`" and not self.ps:
                i = self._backtick(i + 1, nest)
            elif two == "${":
                i = self._param(i + 2, nest + 1)
            else:
                i += 1
        raise _Unreadable("no closing }")

    def _heredoc(self, i: int, pend: list[tuple[str, bool, bool, int]]) -> tuple[
            int, int]:
        """<<[-]word from i (after <<): bash ends the body at the whole word, quotes
        removed; a quoted word means no expansion in the body."""
        s: str = self.s
        n: int = len(s)
        strip: bool = s.startswith("-", i)
        i += 1 if strip else 0
        while i < n and s[i] in " \t":
            i += 1
        word: list[str] = []
        quoted: bool = False
        while i < n and s[i] not in " \t\n" + SEPS:
            c: str = s[i]
            if c == "\\":
                word.append(s[i + 1:i + 2])
                quoted, i = True, i + 2
            elif c in "'\"":
                j: int = s.find(c, i + 1)
                if j < 0:
                    raise _Unreadable("no closing quotation")
                word.append(s[i + 1:j])
                quoted, i = True, j + 1
            else:
                word.append(c)
                i += 1
        if not word and not quoted:
            raise _Unreadable("here-document without its word")
        slot: int = len(self.docs)
        self.docs.append("")
        pend.append(("".join(word), strip, not quoted, slot))
        return i, slot

    def _bodies(self, i: int, pend: list[tuple[str, bool, bool, int]],
                nest: int) -> int:
        """Read the bodies of this line's heredocs from i; the index after them."""
        s: str = self.s
        n: int = len(s)
        for word, strip, expand, slot in pend:
            start: int = i
            while True:
                if i >= n:
                    raise _Unreadable(f"here-document without its end line {word}")
                j: int = s.find("\n", i)
                j = n if j < 0 else j
                if (s[i:j].lstrip("\t") if strip else s[i:j]) == word:
                    break
                i = j + 1
            if expand:  # $( ) and backticks in it run
                self._dq(start, False, nest + 1, i)
            self.docs[slot] = s[start:i]
            i = j + 1
        pend.clear()
        return min(i, n)


def _words(skel: str) -> list[tuple[bool, str]]:
    """shlex tokens of a skeleton as (operator?, text); quoted separators shown."""
    lx: shlex.shlex = shlex.shlex(skel, posix=True, punctuation_chars=SEPS)
    lx.whitespace_split = True
    lx.whitespace = " \t\n"  # bash splits words at these only
    lx.commenters = ""  # _Lexer cut the comments
    try:
        toks: list[str] = list(lx)
    except ValueError as e:
        raise _Unreadable(str(e).lower()) from None
    out: list[tuple[bool, str]] = []
    for t in toks:
        if t and not t.strip(SEPS):
            out.extend((True, op) for op in OPS.findall(t))
        else:
            out.append((False, t.translate(SHOW)))
    return out


class _Cmd:
    """A simple command: its words, heredoc / here-string bodies, whether a
    redirection writes a file, the files its redirections write, and (filled in
    later) its argv."""

    def __init__(self) -> None:
        self.words: list[str] = []
        self.bodies: list[str] = []
        self.writes: bool = False
        self.targets: list[str] = []
        self.argv: list[str] = []


def _pipelines(toks: list[tuple[bool, str]], docs: list[str]) -> list[list[_Cmd]]:
    """Simple commands grouped into pipelines; redirections are left out of the words,
    a heredoc or here-string becomes a body of its command."""
    pipes: list[list[_Cmd]] = []
    pipe: list[_Cmd] = []
    cur: _Cmd = _Cmd()
    redir: str = ""
    for op, t in toks:
        if not op:
            if redir == "<<<":
                cur.bodies.append(t)
            elif redir and t[:1] == DOC and t[1:].isdigit() and int(t[1:]) < len(docs):
                cur.bodies.append(docs[int(t[1:])])
            elif ">" in redir and redir[-1] != "&" and not t.startswith("/dev/"):
                cur.writes = True
                cur.targets.append(t)
            elif ">" in redir:  # >& word: a file unless an fd (>&2, >&-)
                cur.targets.append(t)
            elif not redir and t == "{" and (cur.words or cur.bodies):
                pipe.append(cur)  # function f { / coproc n {: a command follows
                cur = _Cmd()
            elif not redir:
                cur.words.append(t)
            redir = ""
        elif "<" in t or ">" in t:
            if cur.words and cur.words[-1].isascii() and cur.words[-1].isdigit():
                cur.words.pop()  # 2>&1: the fd number is no word
            redir = t
        else:
            redir = ""
            if cur.words or cur.bodies:
                pipe.append(cur)
                cur = _Cmd()
            if t not in ("|", "|&") and pipe:
                pipes.append(pipe)
                pipe = []
    if cur.words or cur.bodies:
        pipe.append(cur)
    if pipe:
        pipes.append(pipe)
    return pipes


def _name(word: str, win: bool) -> str:
    """The command name of a word: last path part, lower case (macOS and Windows file
    systems ignore case), no .exe on Windows."""
    n: str = word.rsplit("/", 1)[-1].lower()
    if win:
        n = n.rsplit("\\", 1)[-1]
        n = n[:-4] if n.endswith(".exe") else n
    return n


def _argv(words: list[str], win: bool) -> list[str]:
    """The words from the command word on: assignments, reserved words and wrappers
    (env, sudo, xargs, ... with their options) skipped; [] if there is none."""
    return _unwrap(words, win)[0]


def _unwrap(words: list[str], win: bool) -> tuple[list[str], bool, bool]:
    """(_argv, a wrapper was skipped, an option missing from its WRAPPERS table was
    skipped: it may take the next word as its value)."""
    i: int = 0
    wrapped: bool = False
    unsure: bool = False
    while i < len(words):
        name: str = _name(words[i], win)
        if ASSIGN.match(words[i]) or name in RESERVED:
            i += 1
            continue
        takes: frozenset[str] | None = WRAPPERS.get(name)
        if takes is None:
            return words[i:], wrapped, unsure
        wrapped = True
        i += 1
        if name == "command" and words[i:i + 1] in (["-v"], ["-V"]):
            return [], wrapped, unsure  # only looks the name up
        while i < len(words) and words[i].startswith("-") and words[i] != "-":
            o: str = words[i]
            i += 1
            if o == "--":
                break
            more, sure = _option(o, takes, FLAGS.get(name, frozenset()))
            i += more
            unsure = unsure or not sure
        if name in ("timeout", "flock", "script") and i < len(words):
            i += 1  # the duration / lock file / typescript file
    return [], wrapped, unsure


def _option(o: str, takes: frozenset[str], flags: frozenset[str]) -> tuple[int, bool]:
    """(words wrapper option `o` takes after it, whether the tables know that): a
    value option, a flag, --x=v, or a short cluster of flags that may end in a value
    option (-0r, -Eu root, -I{}); else (0, False)."""
    if o in takes:
        return 1, True
    if o in flags or (o[:2] == "--" and "=" in o):
        return 0, True
    if o[:2] == "--":
        return 0, False
    for j in range(1, len(o)):
        if "-" + o[j] in takes:
            return (0 if o[j + 1:] else 1), True
        if "-" + o[j] not in flags:
            return 0, False
    return 0, True


def _net(
    words: list[str], argv: list[str], win: bool
) -> tuple[list[list[str]], bool]:
    """(other readings, capped) of a command whose command word is a wrapper (sudo,
    env, xargs, ...): argv from its second word on when that is a NET word, so the
    value of an option missing from WRAPPERS cannot hide the command (sudo --x VAL
    rm f); after an option in neither of its tables, from every later NET word on,
    as its value may be one word or more (D-265: sudo --x v xargs rm). Else only
    argv[1]: a later bare rm is an argument (crit1 m4). The WRAPPERS and FLAGS tables
    place the command word exactly where they know the options (sudo -u root -g
    wheel rm f, xargs -0 grep rm); _net covers the options they lack; so both stay
    (D-267). Over 20 readings only argv[1]'s is given, as at 6db75ea, and capped is
    true (T-267 B2: the caller marks the line unread and judges the rest)."""
    _, wrapped, unsure = _unwrap(words, win)
    if not wrapped:
        return [], False
    ks: list[int] = [
        k for k in range(1, len(argv) if unsure else min(2, len(argv)))
        if _name(argv[k], win) in NET
    ]
    if len(ks) > 20:  # ponytail: each reading is judged in full (quadratic)
        return ([argv[1:]] if ks[0] == 1 else []), True
    return [argv[k:] for k in ks], False


def _git_split(args: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """((key, value) of each -c key=value, the words from the subcommand on)."""
    vals: list[tuple[str, str]] = []
    i: int = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] in GIT_ARG and i + 1 < len(args):
            if args[i] == "-c":
                key, _, val = args[i + 1].partition("=")
                vals.append((key.lower(), val))
            i += 1
        i += 1
    return vals, args[i:]


def _text_only(argv: list[str], win: bool) -> bool:
    if not argv:
        return True
    if _name(argv[0], win) == "git":
        vals, rest = _git_split(argv[1:])
        return not vals and rest[:1] != [] and rest[0] in GIT_TEXT
    return _name(argv[0], win) in TEXT_ONLY


def _is_py(name: str, win: bool) -> bool:
    return bool(PY.fullmatch(name)) or (win and name == "py")


# Python's options (3.9-3.15): short ones without a value (digits, "." and "-" for the
# Windows launcher's py -3 / -3.11 / -3-64), the long ones without and with a value
PY_FLAGS: str = "bBdEhiIOPqRsSuvVx?0123456789.-"
PY_LONG: frozenset[str] = frozenset(
    {"--help", "--version", "--help-env", "--help-xoptions", "--help-all"}
)
PY_LONG_ARG: frozenset[str] = frozenset({"--check-hash-based-pycs"})


def _py_code(args: list[str]) -> list[str] | None:
    """The code that a Python given these arguments runs from its command line: the
    -c argument (also -Ic, -c'...'); [] for a script, -m, - (stdin, judged as a body)
    or none. The words after it are sys.argv, data (hunt finding 2: rk.py add "...
    rmtree ..." was denied). None where the reading is not certain: an option it does
    not know, a value that looks like an option (-W -c ...), - or --; the caller then
    searches every word, as 0.2.10 did (crit1 F1: a value could hide the -c)."""
    i: int = 0
    while i < len(args) and args[i][:1] == "-":
        a: str = args[i]
        i += 1
        if a in ("-", "--"):
            return None
        if a.startswith("--"):
            name: str = a.split("=", 1)[0]
            if name in PY_LONG_ARG and "=" not in a:
                if args[i:i + 1] and args[i][:1] == "-":
                    return None
                i += 1
            elif not (name in PY_LONG_ARG or (name in PY_LONG and "=" not in a)):
                return None
            continue
        for j in range(1, len(a)):
            if a[j] == "c":
                return [a[j + 1:]] if a[j + 1:] else args[i:i + 1]
            if a[j] == "m":
                return []
            if a[j] in "WX":  # takes a value: the rest of the word, else the next one
                if not a[j + 1:]:
                    if args[i:i + 1] and args[i][:1] == "-":
                        return None
                    i += 1
                break
            if a[j] not in PY_FLAGS:
                return None
    return []


def _runs_code(argv: list[str], win: bool) -> bool:
    """argv runs code it reads: a shell, Python, eval, ssh, ... as the command, or
    named by a command that does more than show text (docker exec -i c sh)."""
    names: list[str] = [_name(w, win) for w in argv]
    if names[:1] and (
        names[0] in RUNNERS or _is_py(names[0], win)
        or (win and names[0] in WIN_RUNNERS)  # cmd <<EOF del x (crit1 N2)
    ):
        return True
    return not _text_only(argv, win) and any(
        n in SHELLS or _is_py(n, win) for n in names[1:]
    )


def _flag(word: str, short: str, long: str) -> bool:
    """`word` is option `long`, or a short-option cluster holding one of `short`."""
    return word == long or (
        word[:1] == "-" and word[1:2] != "-" and any(c in short for c in word[1:])
    )


def _operands(words: list[str]) -> str:
    return " ".join(w for w in words if not w.startswith("-")) or "?"


def _written(argv: list[str], win: bool) -> list[str]:
    """The operands a command writes or moves (hunt finding 6): tee's and
    truncate's files, sed -i / perl -i's files, every mv operand, the last operand of
    cp / ln / install / rsync, dd's of=. Redirections are _Cmd.targets."""
    if not argv:
        return []
    n: str = _name(argv[0], win)
    ops: list[str] = [a for a in argv[1:] if a[:1] != "-"]
    if n in ("tee", "mv", "truncate"):
        return ops
    if n in ("sed", "gsed", "perl") and any(
        a.startswith("--in-place") or _flag(a, "i", "--in-place") for a in argv[1:]
    ):
        return ops
    if n in ("cp", "ln", "install", "rsync"):
        return ops[-1:]
    if n == "dd":
        return [a[3:] for a in argv[1:] if a.startswith("of=")]
    return []


class _Judge:
    """Walks a command: `deny` for a delete, `asks` for a worktree or branch removal
    that git itself guards (A2), a git reset --hard or stash drop / clear (DB-135).
    Raises _Unreadable."""

    def __init__(self, win: bool) -> None:
        self.win: bool = win
        self.deny: bool = False
        self.asks: list[str] = []
        self.waste: bool = False  # an ask removes a worktree or branch: TO_WASTE text
        self.unread: str = ""  # why a part could not be read (ask), when no deny
        self.ledger: str = ""  # guarded_file of a file the command writes (finding 6)
        self.work: list[int] = [0]
        self.seen: set[tuple[str, bool, bool]] = set()  # judged once (crit1 B1)

    def line(self, text: str, depth: int, ps: bool = False, live: bool = False) -> None:
        """Judge `text` as a command line. A heredoc body is a command when `live`
        (something outside runs it), when its command or one it is piped into runs
        code, when it sits in a $( ) and the line runs code, or when its pipeline
        writes a file and a command of the line does more than show text (it may run
        that file: crit5 F1); else it is data."""
        if depth > DEPTH:
            raise _TooDeep("nested too deep")
        win: bool = self.win or ps
        if (text, ps, live) in self.seen:
            return
        self.seen.add((text, ps, live))
        lx: _Lexer = _Lexer(text, ps, self.work)
        lx.spend(len(text))
        top, subs = lx.run()
        if win and any(_ps_del(s) for s in [top, *subs]):
            self.deny = True
        pipes: list[tuple[bool, list[_Cmd]]] = [
            (insub, p) for insub, skel in [(False, top), *((True, s) for s in subs)]
            for p in _pipelines(_words(skel), lx.docs)
        ]
        for _, pipe in pipes:
            for c in pipe:
                c.argv = _argv(c.words, win)
                tee: bool = bool(c.argv) and _name(c.argv[0], win) == "tee"
                c.writes = c.writes or tee and any(
                    not a.startswith(("-", "/dev/")) for a in c.argv[1:]
                )
                for f in [*c.targets, *_written(c.argv, win)]:
                    self.ledger = self.ledger or guarded_file(f) or ""
        cmds: list[_Cmd] = [c for _, pipe in pipes for c in pipe]
        plain: bool = all(_text_only(c.argv, win) for c in cmds)
        runner: bool = any(_runs_code(c.argv, win) for c in cmds)
        for insub, pipe in pipes:
            runs: list[bool] = [_runs_code(c.argv, win) for c in pipe]
            py: list[bool] = [_is_py(_name(c.argv[0], win), win) if c.argv else False
                              for c in pipe]
            # from k on: something runs code / writes a file (one pass, not per k).
            # ps_on: the body's reader is PowerShell, so it has PowerShell quoting
            # (DB-100 m2): powershell / pwsh is the command, or only text-only commands
            # (cat) stand between; a shell or Python on the way reads it (T-267 B1)
            runs_on: list[bool] = runs[:]
            writes_on: list[bool] = [c.writes for c in pipe]
            ps_on: list[bool] = [
                win and _name((c.argv or [""])[0], win) in ("powershell", "pwsh")
                for c in pipe
            ]
            for k in range(len(pipe) - 2, -1, -1):
                runs_on[k] = runs_on[k] or runs_on[k + 1]
                writes_on[k] = writes_on[k] or writes_on[k + 1]
                ps_on[k] = ps_on[k] or (
                    _text_only(pipe[k].argv, win) and ps_on[k + 1]
                )
            fed: list[int] = [k for k in range(1, len(pipe)) if runs[k]]
            for k, c in enumerate(pipe):
                self._simple(c.argv, depth, win)
                nets, capped = _net(c.words, c.argv, win)
                if capped:
                    self.unread = self.unread or (
                        "over 20 command words after a wrapper option it lacks"
                    )
                for net in nets:
                    self._simple(net, depth, win)
                if c.bodies and (
                    live or runs_on[k] or (insub and runner)
                    or (not plain and writes_on[k])
                ):
                    for b in c.bodies:
                        self._code(b, depth, py[k], ps_on[k])
            if fed:  # piped into a shell or Python: what comes before is code
                # each word, and each command's arguments as one line (crit1 m2)
                lines: list[str] = [
                    ln for c in pipe[:fed[-1]] for ln in [*c.argv, " ".join(c.argv[1:])]
                ]
                self._code("\n".join(lines), depth, any(py[f] for f in fed))

    def _code(self, text: str, depth: int, py: bool, ps: bool = False) -> None:
        """`text` is run by a shell, (py) by Python or (ps) by PowerShell. Unreadable
        as a whole, it is judged line by line (a delete on a readable line still
        denies); a line that does not read makes the command ask (crit1 B2: bash may
        run a delete whose quote spans lines before it hits the syntax error). Python
        need not read."""
        if PYDEL.search(text):
            self.deny = True
            return
        try:
            self.line(text, depth + 1, ps, live=True)
        except _TooDeep:
            raise
        except _Unreadable:
            for ln in [] if py else text.split("\n"):
                try:
                    self.line(ln, depth + 1, ps, live=True)
                except _TooDeep:
                    raise
                except _Unreadable as e:
                    self.unread = self.unread or str(e)

    def _simple(self, argv: list[str], depth: int, win: bool) -> None:
        if not argv:
            return
        names: list[str] = [_name(w, win) for w in argv]
        args: list[str] = argv[1:]
        i: int
        # ponytail: a pattern as the command word ({rm,-rf,x}, /bin/r[m]) is not
        # expanded; asking for it misfired on globs in text fed to python, case
        # patterns and heredoc bodies (crit1 N1). Expand braces/globs to catch it.
        if names[0] in DELETERS or (win and names[0] in PS_DELETERS):
            self.deny = True
        elif names[0] == "find":
            self._find(args, depth, win)
        elif names[0] == "git":
            self._git(args, depth)
        elif names[0] in ("eval", "watch"):  # options skipped (crit1 B3)
            i = 0
            while i < len(args) and args[i][:1] == "-" and names[0] == "watch":
                i += 2 if args[i] in ("-n", "--interval") else 1
            i += 1 if args[i:i + 1] == ["--"] else 0
            self.line(" ".join(args[i:]), depth + 1)
        elif names[0] == "ssh":  # ssh [options] host command...
            i = 0
            while i < len(args) and args[i].startswith("-"):
                i += 2 if len(args[i]) == 2 and args[i][1] in SSH_ARG else 1
            self.line(" ".join(args[i + 1:]), depth + 1)
        elif names[0] == "rsync":  # --del is --delete-during
            self.deny = self.deny or any(
                a == "--del" or a.startswith(
                    ("--delete", "--remove-source-files", "--remove-sent-files")
                )
                for a in args
            )
        elif names[0] in ("node", "nodejs", "perl"):
            pat: str = PERL_DEL if names[0] == "perl" else NODE_DEL
            self.deny = self.deny or any(re.search(pat, a, re.A) for a in args)
        elif names[0] in PKG_RUN | PKG_EXEC:
            bins: bool = names[0] in PKG_RUN or names[1:2] in (
                ["exec"], ["dlx"], ["x"]
            )
            # yarn / pnpm <bin> also run a bin by name (T-267 m2)
            self.deny = self.deny or any(
                n.split("@")[0] == "rimraf"
                for n in (names[1:] if bins else names[1:2])
            ) and (bins or names[0] in ("yarn", "pnpm"))
            for j, a in enumerate(args if bins else []):  # -c / --call: a shell line
                if a in ("-c", "--call") and j + 1 < len(args):
                    self.line(args[j + 1], depth + 1)
                elif a.startswith("--call="):
                    self.line(a[7:], depth + 1)
        for k, n in enumerate(names):
            if _is_py(n, win):
                code: list[str] | None = _py_code(argv[k + 1:])
                # an option _py_code does not know: every word, the 0.2.10 rule
                if any(PYDEL.search(w) for w in (argv if code is None else code)):
                    self.deny = True
        # sh / bash ... -c 'cmd' anywhere in the words (docker exec c sh -c ...)
        k: int = next((k for k, n in enumerate(names) if n in SHELLS), len(argv))
        c: int = next(
            (m for m in range(k + 1, len(argv)) if SHELL_C.fullmatch(argv[m])),
            len(argv),
        )
        i = c + 1  # bash takes the first word after its options (crit1 B3)
        while i < len(argv) and argv[i][:1] in ("-", "+") and len(argv[i]) > 1:
            i += 1
            if argv[i - 1] == "--":
                break
            i += 1 if argv[i - 1] in ("-o", "+o", "-O", "+O") else 0
        if c < len(argv) and i < len(argv):
            self.line(argv[i], depth + 1)

    def _find(self, args: list[str], depth: int, win: bool) -> None:
        if "-delete" in args:
            self.deny = True
        seg: list[str] | None = None  # the command of an -exec, up to ; or +
        for a in [*args, ";"]:
            if seg is not None and a in (";", "+", *FIND_EXEC):
                self._simple(_argv(seg, win), depth, win)
                seg = None
            if a in FIND_EXEC:
                seg = []
            elif seg is not None:
                seg.append(a)

    def _git(self, args: list[str], depth: int) -> None:
        vals, rest = _git_split(args)
        for key, v in vals:  # only aliases and command-valued keys run (blind1 F6)
            if key.startswith("alias.") and not v.startswith("!"):
                try:  # a git subcommand line (crit1 m2)
                    self._git(shlex.split(v), depth + 1)
                except ValueError as e:
                    raise _Unreadable(str(e).lower()) from None
            elif key.startswith(("alias.", "pager.")) or key.endswith(GIT_CMD_KEYS):
                self.line(v.lstrip("!"), depth + 1)
        sub: str = rest[0] if rest else ""
        more: list[str] = rest[1:]
        if sub in ("rm", "clean") or (sub == "worktree" and more[:1] == ["prune"]):
            self.deny = True
        elif sub == "reset" and any(
            len(w) > 2 and "--hard".startswith(w) for w in more  # git takes --ha
        ):
            to: str = _operands(more)
            self.asks.append(
                "drops the uncommitted changes to tracked files for good (resets to "
                f"{'HEAD' if to == '?' else to}); keeps untracked files and the "
                "commits (git reflog)"
            )
        elif sub == "stash" and more[:1] == ["clear"]:
            self.asks.append("drops every stash for good; keeps the working tree")
        elif sub == "stash" and more[:1] == ["drop"]:
            st: str = _operands(more[1:])
            st = "stash@{0}" if st == "?" else st
            self.asks.append(
                f"drops {st} for good; keeps the working tree and the other stashes"
            )
        elif sub == "worktree" and more[:1] == ["remove"]:
            self.waste = True
            if any(_flag(w, "f", "--force") for w in more):
                self.deny = True
            else:
                self.asks.append(
                    f"removes worktree {_operands(more[1:])} and the ignored files in "
                    "it (git refuses if it has changed or untracked files); keeps "
                    "files outside it"
                )
        elif sub == "branch" and any(_flag(w, "dD", "--delete") for w in more):
            self.waste = True
            if any(_flag(w, "Df", "--force") for w in more):
                self.deny = True
            else:
                self.asks.append(
                    f"deletes branch {_operands(more)} (git refuses if it is not "
                    "merged); keeps the files and the commits on other branches"
                )


def _expands(cmd: str) -> bool:
    """bash would still expand a part of `cmd`: a $ or backtick outside '...', or a
    glob or brace character (* ? [ {) outside quotes."""
    q: str = ""
    i: int = 0
    while i < len(cmd):
        c: str = cmd[i]
        if q == "'":
            q = "" if c == "'" else q
        elif c == "\\":
            i += 1
        elif c in "$`":
            return True
        elif q == '"':
            q = "" if c == '"' else q
        elif c in "'\"":
            q = c
        elif c in "*?[{":
            return True
        i += 1
    return False


def _reads(w: list[str]) -> bool:
    """The words `w` of a simple command (quotes removed) only read: a READERS
    command, git diff / log / show without --output or a prefix git takes for it
    (D-265), sed -n with a print-only script, bash -n / sh -n with no other option,
    find with FIND_READ words, rg / diff / shellcheck with READ_OPTS options only."""
    n: str = w[0]
    i: int = 1
    if n in READERS:
        return True
    if n == "git":
        while w[i:i + 1] in (["-C"], ["--no-pager"]):
            i += 2 if w[i] == "-C" else 1
        return w[i:i + 1] in (["diff"], ["log"], ["show"]) and not any(
            len(a.split("=")[0]) > 2 and "--output".startswith(a.split("=")[0])
            for a in w[i + 1:]
        )
    if n == "sed":
        return len(w) > 2 and w[1] == "-n" and bool(
            re.fullmatch(r"[0-9][0-9,$p;]*", w[2])
        ) and all(a[:1] != "-" for a in w[3:])
    if n in ("bash", "sh"):
        return w[1:2] == ["-n"] and all(a[:1] not in ("-", "+") for a in w[2:])
    if n == "find":
        return all(
            a[:1] != "-" or a in FIND_READ or bool(re.fullmatch(r"-\d+[A-Za-z]?", a))
            for a in w[1:]
        )
    if n not in READ_OPTS:
        return False
    flags, vals, longs = READ_OPTS[n]
    for a in w[1:]:
        if a[:2] == "--" and a.split("=", 1)[0] not in longs:
            return False
        if a[:1] == "-" and a[:2] != "--":
            for c in a[1:]:  # a cluster: a value option takes the rest of the word
                if c in vals:
                    break
                if c not in flags:
                    return False
    return True


def _waste_read_only(cmd: str) -> bool:
    """P9, DB-159: `cmd` is one plain line of at most CAP characters (no newline,
    heredoc, $( ), backtick, $'', ${ }, process substitution, no expansion left)
    whose every simple command _reads, with no redirection that writes but
    >/dev/null (also 2>, &>) and >&1, >&2 (also 2>&1)."""
    if (
        len(cmd) > CAP or "--output" in cmd or _expands(cmd)
        or any(t in cmd for t in ("\n", "<<", "$(", "`", "$'", "${"))
    ):
        return False
    try:
        top, subs = _Lexer(cmd, False, [0]).run()
        toks: list[tuple[bool, str]] = _words(top)
    except _Unreadable:
        return False
    for k, (op, t) in enumerate(toks):
        nxt: str = toks[k + 1][1] if k + 1 < len(toks) and not toks[k + 1][0] else ""
        if op and ">" in t and not (
            (t in (">", "&>") and nxt == "/dev/null")
            or (t == ">&" and nxt in ("1", "2"))
        ):
            return False
    return not subs and all(
        _reads(c.words) for pipe in _pipelines(toks, []) for c in pipe
    )


def _ps_del(skel: str) -> bool:
    """The PowerShell regexes, on a lexed skeleton: quoted separators are hidden there,
    so `git commit -m "fix; rm x"` is text (crit1 m1)."""
    return (
        any(_hit(p, skel) for p in PS_DEL)
        or any(_hit(a, skel) and _hit(b, skel) for a, b in PS_PAIRS)
        or (_hit(PS_WRAP, skel) and _hit(PS_WORD, skel))
    )


def verdict(
    cmd: str, powershell: bool = False, ledger: bool = True
) -> tuple[str, str]:
    """("deny", "") for a delete; with `ledger`, ("ledger", what guarded_file says)
    for a write to a file only rk writes; ("ask", one-line reason) for a worktree or
    branch removal git guards (A2), a git reset --hard or stash drop / clear
    (DB-135); ("unread", reason) for a command the guard cannot read; else ("", "").
    The PowerShell rules and the py launcher apply to the PowerShell tool and on
    Windows only."""
    kind, why, _ = _verdict(cmd, powershell, ledger)
    return kind, why


def _verdict(cmd: str, powershell: bool, ledger: bool) -> tuple[str, str, bool]:
    """verdict, and whether an ask removes a worktree or branch (_Judge.waste)."""
    win: bool = powershell or WINDOWS
    judge: _Judge = _Judge(win)
    why: str = ""
    try:
        if len(cmd) > MAX_CMD:  # ponytail: judged by delete words alone (errs on deny)
            judge.deny = bool(re.search(BIG_DEL, cmd, re.A))
            raise _Unreadable(f"over {MAX_CMD} characters")
        judge.line(cmd, 0, powershell)
    except _Unreadable as e:
        why = str(e)
        if judge.work[0] > WORK:  # as over MAX_CMD (D-140; crit1 n1)
            judge.deny = judge.deny or bool(re.search(BIG_DEL, cmd, re.A))
    except Exception as e:  # a crashed hook gives no decision: the command would run
        why = f"guard error {type(e).__name__}"
    why = why or judge.unread
    if judge.deny:
        return "deny", "", False
    if ledger and judge.ledger:
        return "ledger", judge.ledger, False
    if why:
        return (
            "unread", f"The research-kit delete guard cannot read this ({why})", False
        )
    if judge.asks:
        return "ask", "; ".join(judge.asks) + ".", judge.waste
    return "", "", False


def deletes(cmd: str, powershell: bool = False) -> bool:
    return verdict(cmd, powershell)[0] == "deny"


def guard_delete() -> int:
    data: dict[str, object] | None = _stdin_json()
    if data is None:
        return 0
    cmd: str = _field(data, "tool_input", "command")
    if not cmd:
        return 0
    powershell: bool = _field(data, "tool_name") == "PowerShell"
    agent: bool = bool(_field(data, "agent_id"))
    decision, why, waste = _verdict(cmd, powershell, True)
    if decision == "ledger":  # hunt finding 6: as the ledger guard, in its repos only
        root: str = (
            os.environ.get("CLAUDE_PROJECT_DIR") or _field(data, "cwd") or os.getcwd()
        )
        if _ledger_root(root) is not None:
            return _deny(_guarded_reason(why))
        decision, why, waste = _verdict(cmd, powershell, False)
    # a teammate's prompt may never reach the user: what would ask is denied
    if decision == "unread" and agent:
        return _deny(
            f"{why}. A teammate/subagent gets no prompt, so it is denied. Rewrite it "
            "so the guard can read it, or hand it to the lead as a plain line."
        )
    if decision == "unread":
        return _deny(f"{why}; approve it only if it deletes nothing.", "ask")
    if decision == "ask" and agent:  # reset / stash lose work, no file: no TO-WASTE
        return _deny(
            f"{why} A teammate/subagent gets no prompt: denied. "
            + (TO_WASTE if waste else "Hand the command to the lead as a plain line.")
        )
    if decision == "ask":
        return _deny(why, "ask")
    if decision == "deny":
        return _deny(
            f"{TO_WASTE} Lead: run the research-kit waste helper (bash {_plugin()}"
            '/skills/waste/waste.sh <who> "<reason>" <path>); it asks the user. '
            "Temp/scratchpad files: leave them. If the delete word is only text (a "
            "report, a doc, a commit message) and the same command also runs "
            "something, split it, or write that file with the Write tool instead of "
            "a heredoc. Never rephrase the delete to get around this."
        )
    # Subagents never run the waste helper: the lead does, so its prompt reaches the
    # user. (Naming it in a plain line whose every command only reads, judged on the
    # words bash hands over, is not running it: _waste_read_only, DB-159. That reading
    # uses bash quoting, so not for PowerShell: crit1 m1.)
    if (
        agent
        and _hit(r"(^|[^A-Za-z0-9_.-])waste\.sh([^A-Za-z0-9_.-]|$)", cmd)
        and (powershell or not _waste_read_only(cmd))
    ):
        return _deny(f"{TO_WASTE} Never rephrase the delete to get around this.")
    return 0


# ---- ledger-guard -------------------------------------------------------------


def guarded_file(file_path: str) -> str | None:
    """"ledger" for pm/ledger.jsonl or pm/STATUS.md, "notes" for the viewer
    stores pm/viewer-notes.jsonl and pm/inbox.jsonl (DF-3), "record" for
    pm/stages/<one folder>/LEDGER.md, else None. Any case, / or \\, doubled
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
    if len(parts) >= 4 and parts[-4:-2] == ["pm", "stages"]:
        return "record" if parts[-1] == "ledger.md" else None
    return None


# Claude Code (seen in the 2.1.332 binary) refuses a Write inside a subagent when the
# file's basename matches this JS regex /^(REPORT|SUMMARY|FINDINGS|ANALYSIS).*\.md$/i.
REFUSED_REPORT_NAME: re.Pattern[str] = re.compile(
    r"(REPORT|SUMMARY|FINDINGS|ANALYSIS).*\.md", re.IGNORECASE
)


# DB-160 (D-263): a target is judged by its path text, inside the repo or not
SCRATCH_COPY: str = (
    " A scratch copy for a test: copy the whole pm folder into a folder outside the "
    "repo (cp -R pm <dir>/)."
)


def _guarded_reason(what: str) -> str:
    """The deny text for a write to a file guarded_file names `what`."""
    rk: str = f'{_py_cmd()} -I "{_rk()}"'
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
    return (
        "pm/ledger.jsonl and pm/STATUS.md are written only by the ledger tool: "
        f"{rk} <add|start|close|drop|shelve|reopen|set|supersede|reref|"
        "stage-close|import> ... STATUS.md is regenerated after every write "
        "(render rebuilds it). A broken ledger line: run doctor "
        f"({rk} doctor), it names the line; the fix is by hand outside Claude, "
        "so ask the user." + SCRATCH_COPY
    )


def _ledger_root(root: str) -> str | None:
    """The session's repo folder (_kit_root) when it has a ledger or is a linked
    worktree whose rk finds one; else None: the ledger rules are off."""
    root = _kit_root(root)
    if (Path(root) / "pm" / "ledger.jsonl").is_file() or _worktree_ledger(root):
        return root
    return None


def _refused_report_name(text: str, bases: list[str]) -> str | None:
    """The first path token in `text` (split on whitespace, quotes, backticks) whose
    basename Claude Code refuses a subagent to Write and that exists under none of
    `bases` (an existing file is something to read); else None. Globs (*) and URLs
    are skipped: a rule quoting REPORT*.md names no file. Markdown emphasis around a
    token (**x**, _x_) is taken off first (hunt finding 9)."""
    for tok in re.split(r"[\s'\"`]+", text):
        tok = tok.lstrip("([{<").rstrip(")]}>,.;:!?")
        while len(tok) > 1 and tok[0] == tok[-1] and tok[0] in "*_":
            tok = tok[1:-1].lstrip("([{<").rstrip(")]}>,.;:!?")
        if "*" in tok or "://" in tok:
            continue
        if not REFUSED_REPORT_NAME.fullmatch(re.split(r"[/\\]", tok)[-1]):
            continue
        path: str = os.path.expanduser(tok)
        if not any(os.path.exists(os.path.join(b, path)) for b in bases):
            return tok
    return None


def ledger_guard() -> int:
    data: dict[str, object] | None = _stdin_json()
    if data is None:
        return 0
    tool: str = _field(data, "tool_name")
    root: str = os.environ.get("CLAUDE_PROJECT_DIR") or _field(data, "cwd")
    if not tool or not root:
        return 0
    found: str | None = _ledger_root(root)
    if found is None:
        return 0
    root = found
    if tool in ("Edit", "Write", "MultiEdit"):
        path: str = _field(data, "tool_input", "file_path")
        # a symlink to a guarded file or a linked folder (hunt finding 10)
        what: str | None = guarded_file(path) or (
            guarded_file(os.path.realpath(path)) if path else None
        )
        if what:
            return _deny(_guarded_reason(what))
        return _file_pointers(data, root)
    if tool == "AskUserQuestion":
        return _question_pointers(data, root)
    if tool not in ("Agent", "SendMessage"):
        return 0
    text: str = _field(data, "tool_input", "prompt" if tool == "Agent" else "message")
    bases: list[str] = [_field(data, "cwd") or root, root]
    if bad := _refused_report_name(text, bases):
        return _deny(
            f"{bad}: Claude Code refuses a subagent's Write of a file named REPORT*, "
            "SUMMARY*, FINDINGS* or ANALYSIS*.md (any case, any folder), so the "
            "agent's work would be lost. Rename the deliverable, e.g. "
            "<name>-r<round>.md or notes.md, or do not name the file at all (a "
            "brief that names one only to forbid it is refused too). Do not tell "
            "the agent to work around it via Bash."
        )
    if _field(data, "agent_id"):
        return 0  # only the lead hands out work
    if "DELIVERABLE:" not in text:  # cheap pre-filter; brief-check applies the rule
        return 0
    env: dict[str, str] = dict(os.environ)
    if not env.get("CLAUDE_CODE_SESSION_ID") and _field(data, "session_id"):
        env["CLAUDE_CODE_SESSION_ID"] = _field(data, "session_id")  # sid on its event
    rc, out = _run(
        [sys.executable, "-I", _rk(), "brief-check", "--who", "hook"], root,
        stdin=text.rstrip("\n") + "\n", env=env,
    )
    if rc == 0:
        return 0
    out = out.rstrip("\n") or f"ledger brief check failed (rk.py brief-check exit {rc})"
    return _deny(out[:1000])


# ---- handoff ------------------------------------------------------------------


def _hook_input() -> dict[str, object]:
    """The hook input (stdin JSON); {} for none. A terminal on stdin is not read."""
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    return _stdin_json() or {}


def _hook_sid(data: dict[str, object]) -> str:
    """The session id of the hook input (`session_id`), else CLAUDE_CODE_SESSION_ID;
    '' for neither."""
    return _field(data, "session_id").strip() or os.environ.get(
        "CLAUDE_CODE_SESSION_ID", ""
    ).strip()


def _ledger_block(root: str, sid: str = "") -> None:
    """`sid`: the session id the doctor --start child gets (its claim lines)."""
    rk: str = _rk()
    # The function line ends at "}" (a trailing comment would swallow a joined command).
    print(f'rk() {{ {_py_cmd()} -I "{rk}" "$@"; }}')
    print(
        '# [research-kit] Ledger tool: a Bash call keeps no shell state; start each '
        'Bash call that uses "rk" with the line above joined to the command by ";" '
        "(rk() {...}; rk list); zsh does not word-split a $RK variable; run from the "
        "repo root, teammates add --who <name>"
    )
    # doctor --start: its first 3 kit lines (the rest: not "spec: ", "stage: ", "S-n
    # claimed by ", "S-n unclaimed by "), then every claim line (S-6 R4, D-214), then
    # every "spec: " line; only on exit 0 (an older rk.py or any failure prints nothing)
    env: dict[str, str] | None = (
        {**os.environ, "CLAUDE_CODE_SESSION_ID": sid} if sid else None
    )
    rc, d = _rk_run(["doctor", "--start"], root, merge=False, env=env)
    d = d.rstrip("\n")
    if rc == 0 and d:
        lines: list[str] = d.split("\n")
        claim: list[str] = [
            ln for ln in lines
            if ln.startswith("stage: ") or re.match(r"S-[0-9]+ (un)?claimed by ", ln)
        ]
        spec: list[str] = [ln for ln in lines if ln.startswith("spec: ")]
        kit: list[str] = [ln for ln in lines if ln not in claim and ln not in spec]
        print("\n".join(kit[:3] + claim + spec))
    print(_rk_run(["list"], root)[1], end="")  # no --repo: a worktree reads the main


def _pm_root(root: str) -> str:
    """The folder whose pm/ holds this session's files: `root` when it has a pm/;
    a linked worktree without one (pm/ local-only: its ledger is the main
    checkout's) takes the main checkout's (DB-113 F3, `.git` file: `gitdir:
    <main>/.git/worktrees/<name>`); else `root`."""
    if (Path(root) / "pm").is_dir():
        return root
    try:
        text: str = (Path(root) / ".git").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return root
    m: re.Match[str] | None = re.search(
        r"^gitdir: (.*[/\\]worktrees[/\\][^/\\\r\n]+)[ \t]*$", text, re.M
    )
    if m is None:
        return root
    gitdir: Path = Path(root, m.group(1))  # an absolute gitdir wins over root
    main: Path = gitdir.parent.parent.parent
    return str(main) if gitdir.parent.parent.name == ".git" and (
        main / "pm"
    ).is_dir() else root


def _compact_dir(root: str) -> Path:
    return Path(_pm_root(root)) / "pm" / "handoffs" / "compact"


def _sid_env(sid: str) -> dict[str, str] | None:
    """The environment for an rk child that must see session `sid`."""
    return {**os.environ, "CLAUDE_CODE_SESSION_ID": sid} if sid else None


def _token(root: str, sid: str) -> str:
    """This session's file token (`rk token`: its claimed stage's code, else its
    sid8); sid8 when rk cannot tell (no ledger, an older rk); '' without an id."""
    if not sid:
        return ""
    rc, out = _rk_run(["token"], root, merge=False, env=_sid_env(sid))
    tok: str = out.strip() if rc == 0 else ""
    return tok if re.fullmatch(r"[A-Za-z0-9_.-]+", tok) else sid[:8]


def _files(root: str, pat: re.Pattern[str]) -> list[tuple[str, str, float]]:
    """(path, token or '', mtime) of each file whose name fully matches `pat`, in
    pm/handoffs/compact/ only when `root` has pm/ (DB-95); without pm/ within 4
    levels of `root` (the folder the project names), outside .git,
    node_modules, .build, .worktrees, .venv and WASTE. Symlinks skipped."""
    out: list[tuple[str, str, float]] = []
    if (Path(_pm_root(root)) / "pm").is_dir():
        d: Path = _compact_dir(root)
        try:
            found: list[str] = [str(d / n) for n in os.listdir(d)]
        except OSError:
            found = []
    else:
        found = []
        for w, dirs, names in os.walk(root):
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


def _auto_state(root: str, tok: str) -> None:
    """pm/handoffs/compact/auto-<UTC stamp>[-<token>].md at PreCompact; any failure is
    silent."""
    try:
        d: Path = _compact_dir(root)
        d.mkdir(parents=True, exist_ok=True)
        now: time.struct_time = time.gmtime()
        parts: list[str] = [
            f"# Auto state {time.strftime('%Y-%m-%d %H:%M:%S', now)} UTC (written by "
            "the PreCompact hook, not hand-kept)\n",
            "## rk list\n", _rk_run(["list"], root)[1],
            "## rk recent -n 30\n", _rk_run(["recent", "-n", "30"], root)[1],
            "## git status --short\n", _run(["git", "-C", root, "status", "--short"],
                                            root)[1],
        ]
        tail: str = f"-{tok}" if tok else ""
        f: Path = d / f"auto-{time.strftime('%Y%m%dT%H%M%SZ', now)}{tail}.md"
        with f.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write("".join(parts))
    except OSError:
        pass


def _newest_auto(root: str, mine: set[str]) -> str:
    """The newest auto-*.md of this session (`_pick`), only if written within the
    hour (by this compact's pre); else "". A session with an id takes only a file
    with its token: a token-less one is a session without an id's (DB-113 F4)."""
    p, m = _pick(_files(root, AUTO_RE), mine, legacy=not mine)
    return p if p and time.time() - m < 3600 else ""


def _stage_handoffs(root: str, sid: str) -> list[str]:
    """Start of a session that claims no stage (S-6 R8): for each open stage with
    a handoff file of its code, one line naming the newest and the take-over."""
    rc, out = _rk_run(["token", "--stages"], root, merge=False, env=_sid_env(sid))
    rows: list[list[str]] = [ln.split() for ln in out.splitlines()] if rc == 0 else []
    if any(len(r) == 3 and r[2] == sid[:8] for r in rows):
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
        print("usage: handoff-hook.sh pre|post|start", file=sys.stderr)
        return 1
    root: str = _kit_root(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    ledger: bool = (Path(root) / "pm" / "ledger.jsonl").is_file() or _worktree_ledger(
        root
    )
    data: dict[str, object] = _hook_input()
    sid: str = _hook_sid(data)
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _handoff_text(mode, root, ledger, sid)
    today: str = buf.getvalue()
    text: str = ""
    if ledger and mode != "pre":  # 3.7 (a), (b): the session block after today's
        src: str = _field(data, "source")
        how: str = (
            "compact" if mode == "post" else "clear" if src == "clear" else "start"
        )
        text = _recall(
            "session_block", CEILING - len(_cut_recent(today.split("\n"))),
            Path(_pm_root(root)), sid, how,
        )
        today, text = _once(today, text, root)  # what the session block says, once
        today = _fit_recent(today, CEILING - (len(text) + 1 if text else 0))
    sys.stdout.write(today)
    if text:
        print(text)
    return 0


RUN_ROW_RE: re.Pattern[str] = re.compile(r"(?!S-)([A-Z]+-\d+)\s+running\s")  # rk list
EVENT_ROW_RE: re.Pattern[str] = re.compile(  # rk recent
    r"\d{4}-\d\d-\d\dT\d\d:\d\d \S+ \S+ ([A-Z]+-\d+) running: "
)


RECENT_N: int = 15  # rows of rk recent after a compact
# rk recent is asked for RECENT_SPARE more: the rows _once drops (at most the running
# part's lines, recall.LIST_MAX = 8) are filled from older events (DB-157)
RECENT_SPARE: int = 15
RECENT_ROW_RE: re.Pattern[str] = re.compile(  # any rk recent row
    r"\d{4}-\d\d-\d\dT\d\d:\d\d \S+ \S+ [A-Z]+-\d+ "
)
LIST_HEAD_RE: re.Pattern[str] = re.compile(  # rk list's first line
    r"open (\d+) \(running (\d+)(, staged \d+)?\)(?:: (.*))?"
)


def _cut_recent(lines: list[str]) -> str:
    """`lines` joined, with the rk recent rows after the first RECENT_N left out."""
    out: list[str] = []
    n: int = 0
    for ln in lines:
        if RECENT_ROW_RE.match(ln):
            n += 1
            if n > RECENT_N:
                continue
        out.append(ln)
    return "\n".join(out)


def _fit_recent(today: str, room: int) -> str:
    """`today` with its last rk recent rows (the oldest) left out while it is longer
    than `room` (DB-161: a refilled row can be longer than the one it replaced);
    unchanged when it fits or holds no such row."""
    lines: list[str] = today.split("\n")
    size: int = len(today)
    while size > room:
        rows: list[int] = [i for i, ln in enumerate(lines) if RECENT_ROW_RE.match(ln)]
        if not rows:
            break
        size -= len(lines.pop(rows[-1])) + 1
    return "\n".join(lines)


def _prefix_types(root: str) -> dict[str, str]:
    """{id prefix: type} of the repo (rk's own table, pm/kinds included); {} when it
    cannot be read."""
    try:
        led: ModuleType = _recall_module()._ledger()
        types: dict[str, str] = led.known_types(Path(_pm_root(root)))
    except Exception:
        return {}
    return {p: t for t, p in types.items()}


def _recount(head: str, gone: list[str], root: str) -> str:
    """rk list's header `head` without the running entries `gone` (DB-157): open and
    running less len(gone), each type's count less its entries (a type at 0 leaves)."""
    m: re.Match[str] | None = LIST_HEAD_RE.fullmatch(head)
    if m is None or not gone:
        return head
    kinds: dict[str, str] = _prefix_types(root)
    less: dict[str, int] = {}
    for i in gone:
        t: str = kinds.get(i.split("-")[0], "")
        less[t] = less.get(t, 0) + 1
    parts: list[str] = []
    for p in m.group(4).split(", ") if m.group(4) else []:
        t, _, c = p.rpartition(" ")
        if t and c.isdigit():
            c = str(int(c) - less.get(t, 0))
            if c == "0":
                continue
            p = f"{t} {c}"
        parts.append(p)
    out: str = (
        f"open {int(m.group(1)) - len(gone)} "
        f"(running {int(m.group(2)) - len(gone)}{m.group(3) or ''})"
    )
    return out + (": " + ", ".join(parts) if parts else "")


def _once(today: str, text: str, root: str = "") -> tuple[str, str]:
    """(today, text) with nothing said twice (DB-129, DB-130): a task that the session
    block's `running` part lists leaves today's open list and newest entries, and the
    session block's own `stage:` line goes when today's block names the stage. The
    open list's header then counts what is left, and the newest entries keep RECENT_N
    rows from older ones (DB-157)."""
    lines: list[str] = text.split("\n")
    listed: set[str] = set()
    inside: bool = False
    for ln in lines:
        m: re.Match[str] | None = re.match(r"- ([A-Z]+-\d+) ", ln)
        if ln.startswith("running ("):
            inside = True
        elif inside and m is not None:
            listed.add(m.group(1))
        else:
            inside = False

    def dup(ln: str) -> bool:
        found: list[re.Match[str] | None] = [
            rx.match(ln) for rx in (RUN_ROW_RE, EVENT_ROW_RE)
        ]
        return any(x is not None and x.group(1) in listed for x in found)

    old: list[str] = [ln for ln in today.split("\n") if not dup(ln)]
    gone: list[str] = [
        m.group(1) for ln in today.split("\n") if dup(ln)
        for m in [RUN_ROW_RE.match(ln)] if m is not None
    ]
    old = [ln if LIST_HEAD_RE.fullmatch(ln) is None else _recount(ln, gone, root)
           for ln in old]
    if any(ln.startswith("stage: ") for ln in old):
        for i, ln in enumerate(lines[:3]):
            if ln.startswith("stage: "):
                del lines[i]
                break
    return _cut_recent(old), "\n".join(lines)


def _handoff_text(mode: str, root: str, ledger: bool, sid: str) -> None:
    """Today's (0.2.10) output of `handoff MODE`."""
    if mode == "start":
        if ledger:
            _ledger_block(root, sid)
            if sid:
                for line in _stage_handoffs(root, sid):
                    print(line)
        return
    tok: str = _token(root, sid) if ledger else sid[:8]
    mine: set[str] = {tok, sid[:8]} - {""}
    # a session with an id never takes a token-less file: that is an older kit's or a
    # session without an id's, maybe weeks old (hunt finding 1; DB-113 F4: auto files)
    newest, newest_m = _pick(_files(root, HANDOFF_RE), mine, legacy=not mine)
    when: str = time.strftime("%Y-%m-%d %H:%M", time.localtime(newest_m))
    if mode == "pre":
        if ledger:
            _auto_state(root, tok)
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
        print("[surviving-compaction] Context was just compacted. Before answering or "
              "taking any next step, invoke the research-kit:surviving-compaction "
              "skill with the Skill tool and run its Resume steps. Handoff file: "
              f"{newest} (modified {when}).")
    else:
        where: str = (
            f"in {_compact_dir(root)}" if (Path(_pm_root(root)) / "pm").is_dir()
            else f"under {root}"
        )
        print("[surviving-compaction] Context was just compacted and no handoff file "
              "of this session (handoff-YYYY-MM-DD-<token>.md, token: "
              f"{tok or 'none, no session id'}) was found {where}. Treat statements "
              "in the summary about running agents, running commands and "
              "uncommitted work as unverified; check them before acting.")
    if ledger:
        a: str = _newest_auto(root, mine)
        if a:
            stamp: str = os.path.basename(a)[5:21]  # auto-<stamp>[-<token>].md
            print("[surviving-compaction] State file written by this compact's "
                  f"PreCompact hook (stamp {stamp}; ledger lists and "
                  f"git status as of the compact, machine-made): {a}. Read it next to "
                  "the handoff file.")
        _ledger_block(root, sid)
        print('Compare the summary\'s "Decisions and done work" section with these '
              "newest entries; log what is missing (rk add decision ... --desc T "
              "/ rk close ...) and show the user each receipt:")
        n: int = RECENT_N + RECENT_SPARE  # _once keeps RECENT_N (DB-157)
        print(_rk_run(["recent", "-n", str(n)], root)[1], end="")


# ---- prompt -------------------------------------------------------------------


def prompt() -> int:
    data: dict[str, object] = _stdin_json() or {}
    text: str = _field(data, "prompt")
    if text and len(text) < 300 and COMPACT_RE.search(text):
        print("[surviving-compaction] The user announced a compact. Before anything "
              "else, invoke the Skill tool with skill "
              '"research-kit:surviving-compaction" and run its Prepare steps.')
    # 3.7 (c): pointers (slash commands too), skipped without any lookup for a short
    # prompt, a teammate, no session id, recall off, or a folder without a ledger
    root: str = _kit_root(
        os.environ.get("CLAUDE_PROJECT_DIR") or _field(data, "cwd") or os.getcwd()
    )
    sid: str = _hook_sid(data)
    if (
        len(text.strip()) < 12 or _field(data, "agent_id") or not sid
        or not (Path(_pm_root(root)) / "pm" / "ledger.jsonl").is_file()
        or _recall_off(root)
    ):
        return 0
    found: str = _recall(
        "pointers", 600, Path(_pm_root(root)), sid, text[:2000], "prompt"
    )
    if found:
        print(found)
    return 0


def _utf8_stdio() -> None:
    """Claude Code reads hook output as UTF-8; a Windows pipe defaults to the code page
    (cp1252), which cannot print most ledger titles (Python 3.14 and older)."""
    for s in (sys.stdout, sys.stderr):
        if isinstance(s, io.TextIOWrapper):
            s.reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str]) -> int:
    _utf8_stdio()
    if argv[:1] == ["guard-delete"]:
        return guard_delete()
    if argv[:1] == ["ledger-guard"]:
        return ledger_guard()
    if argv[:1] == ["handoff"]:
        return handoff(argv[1] if len(argv) > 1 else "")
    if argv[:1] == ["prompt"]:
        return prompt()
    print("usage: rk_hook.py guard-delete|ledger-guard|handoff MODE|prompt",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    code: int = main(sys.argv[1:])
    if _LATE[0]:  # a recall call still runs (maybe inside an import): do not wait
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    sys.exit(code)
