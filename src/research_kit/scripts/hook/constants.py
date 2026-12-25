"""Fixed values of the hooks that another file uses.

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import os
import re
import sys

# ---- the system and the harness ------------------------------------------------------
# The hook's Python runs on Windows: native (win32), or MSYS / Cygwin under Git Bash
# (their sys.platform is "msys" / "cygwin" and os.name is "posix").
WINDOWS: bool = sys.platform.startswith(("win", "cygwin", "msys")) or os.name == "nt"
# the harnesses whose project is the hook input's cwd: a CLAUDE_PROJECT_DIR there is
# inherited from the shell the tool was started from (S13, S31). It also means: no
# Claude Code plugin state (no kit notice) and no Skill tool (the texts name rk guide
# compaction and rk guide setup); a harness with a Skill tool needs its own name
STDIN_CWD: frozenset[str] = frozenset({"codex", "opencode", "vibe"})


# ---- rk is missing -------------------------------------------------------------------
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


# ---- limits --------------------------------------------------------------------------
# seconds rk waits for recall, and a hook (one more) for rk pointers; then: nothing
RECALL_WAIT: float = 3.0
MAX_CMD: int = 100_000  # longer: not parsed (shlex is quadratic in one long word)
WORK: int = 4 * MAX_CMD  # characters scanned over all levels of one command


# ---- reading a shell line ------------------------------------------------------------
SEPS: str = ";&|()<>"
SUB: str = "\ue100"  # stands in a word for a $( ) / backtick / ${ } body (judged apart)
# a word the shell still changes ($v, $( ), {a,b}, ~): its text names no path
SHELL_WORD: re.Pattern[str] = re.compile(rf"[$`{{{SUB}]|^~")
OPEN_QUOTE: str = "no closing quotation"  # Lexer's and shlex's (lower-cased) text
# what a line may write to without making or changing a file; /dev/../x is one
DEVICE: re.Pattern[str] = re.compile(r"/dev/(?:null|stdout|stderr|tty|fd/\d+)")
PY: re.Pattern[str] = re.compile(r"python[0-9.]*")
SHELLS: frozenset[str] = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
RESERVED: frozenset[str] = frozenset({
    "!", "{", "}", "if", "then", "elif", "else", "fi", "while", "until", "do", "done",
    "esac", "coproc",
})
# a heredoc body is data when every command of the line only shows or writes text
TEXT_ONLY: frozenset[str] = frozenset({
    "cat", "tee", "echo", "printf", "true", ":", "cd", "mkdir", "ls", "wc", "head",
    "tail", "grep",
})
# the waste.sh read rule (P9, DB-159): commands that only read, with any options
READERS: frozenset[str] = frozenset(
    {"grep", "egrep", "fgrep", "wc", "head", "tail", "cat", "ls", "cd"}
)


# ---- words that run other words ------------------------------------------------------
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
    "noglob": frozenset(),  # zsh, as nocorrect
    "nocorrect": frozenset(),
    "nohup": frozenset(),
    "time": frozenset(),
    "setsid": frozenset(),
    "caffeinate": frozenset({"-t", "-w"}),
    "flock": frozenset({"-w", "-E", "--timeout", "--conflict-exit-code"}),
    "script": frozenset({"-t", "-T"}),  # macOS: script [-q] file command
    "parallel": frozenset({"-j", "--jobs", "-S", "--sshlogin", "-a", "--arg-file"}),
}
# their flags that take no value, as their manuals list them (T-267 m1); an option in
# neither table may take the next word as a value, so other_readings reads further
# (D-265)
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
    "script": frozenset({"-a", "-d", "-e", "-F", "-k", "-p", "-q", "-r"}),
}
# tools that run another command, <tool> <verb> <command>, each with its verbs
RUN_VERBS: dict[str, frozenset[str]] = {
    "poetry": frozenset({"run"}), "pipenv": frozenset({"run"}),
    "pdm": frozenset({"run"}), "hatch": frozenset({"run"}),
    "pixi": frozenset({"run"}), "conda": frozenset({"run"}),
    "mamba": frozenset({"run"}), "micromamba": frozenset({"run"}),
    "mise": frozenset({"exec", "x"}),
}


# ---- deletes -------------------------------------------------------------------------
DELETERS: frozenset[str] = frozenset({"rm", "rmdir", "unlink", "rimraf", "srm"})
# npx / bunx / pnpx, and npm / pnpm / yarn / bun exec|dlx|x: a rimraf word deletes
PKG_RUN: frozenset[str] = frozenset({"npx", "bunx", "pnpx"})
PKG_EXEC: frozenset[str] = frozenset({"npm", "pnpm", "yarn", "bun"})
DEL_WORDS: str = (
    r"rm|rmdir|unlink|-delete|rmtree|rimraf|srm|--del(ete)?"
    r"|--remove-(source|sent)-files"
)
BIG_DEL: str = (
    rf"(^|[^\w.-])({DEL_WORDS}|clean|remove|prune)\b|(rm|rmdir|unlink)Sync\b"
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
TO_WASTE: str = (
    "Deleting is off. Subagent/teammate: put one line per item at column 0 of your "
    "report: TO-WASTE: <path> -- <reason>; the lead moves it."
)


# ---- the tools of a harness ----------------------------------------------------------
CODEX_TEAM_TOOLS: dict[str, str] = {
    "collaborationspawn_agent": "task_name",
    "collaborationfollowup_task": "target",
    "collaborationsend_message": "target",
}
# the file headers of a Codex patch; a "+" body line is never one (Add File content).
# codex-rs reads each line trimmed (padding around a marker, Unicode whitespace too),
# so the padding is allowed here and kept out of the path (fails closed)
PATCH_HEAD_RE: re.Pattern[str] = re.compile(
    r"^[^\S\n]*\*\*\* (Add File|Update File|Delete File|Move to): (.+?)[^\S\n]*$",
    re.M,
)
# C17: Code Mode's automation tool (S49), by its name (fullmatch)
AUTOMATION_RE: re.Pattern[str] = re.compile(r"automation[_.]create")
# Vibe's tool -> the tool whose rules apply (process.write has its own)
VIBE_TOOLS: dict[str, str] = {
    "file_system.bash": "Bash",
    "process.start": "Bash",
    "process.write": "process.write",
    "file_system.write_file": "Write",
    "file_system.edit": "Edit",
    "agents.spawn": "Agent",
    "agents.send_message": "SendMessage",
    "ui.ask_user_question": "AskUserQuestion",
}
