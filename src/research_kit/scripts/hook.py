"""research-kit hooks: the one implementation of their rules (D-131), `rk hook EVENT`.

    rk hook pre-tool      PreToolUse, by tool_name: Agent, SendMessage, Edit, Write,
                          MultiEdit, AskUserQuestion: the ledger guard (and recall's
                          file pointers, its stop of a question before a search); Bash,
                          PowerShell: the delete guard (deny deletes, ask for some);
                          Codex's apply_patch (also run through
                          its shell): the patch guard; its spawn_agent, followup_task,
                          send_message: the task-name guard; opencode's edit, write,
                          subagent, question (ledger guard), shell (delete guard),
                          patch and Code Mode's own tools (their guards); any other
                          tool: no output; under opencode and Vibe a child's
                          first call writes its session record
    rk hook start         SessionStart startup|resume|clear|fork: the start block;
                          the session's record (pm/sessions/records.jsonl, DB-265)
    rk hook subagent-start, subagent-stop
                          SubagentStart / SubagentStop (Claude Code, Codex): the
                          teammate's record; no output
    rk hook pre-compact   PreCompact: the compaction instructions (Codex: the state
                          file only)
    rk hook post-compact  SessionStart compact: the compaction lines
    rk hook prompt        UserPromptSubmit: a compact was announced, pointers
    rk hook EVENT vibe    the same under Mistral Vibe: its input is translated once
                          into the shapes above and the answer once into its JSON
                          (`_vibe_main`)

Run by the plugin's launcher (adapters/plugin/hooks/rk-hook.sh, D-421, shared by
Claude Code, Codex, opencode and Mistral Vibe), which finds rk and, while rk is
missing, too old or broken, refuses on its own what a guard protects and says so
(D-284, D-297). The hooks file (opencode: its plugin) sets RK_HARNESS, read by
`_harness` only; hook.py branches on RK_HARNESS codex (0.3.3 W3 ends 0.3.2's R5),
opencode (0.3.4 W3) and vibe (0.3.5 W2): the project is stdin cwd, the plugin root
PLUGIN_ROOT (opencode: RK_PLUGIN_ROOT), no kit notice, and the compaction texts name
rk guide compaction; under Codex and Vibe an ask becomes a deny. The hooks reach the
core only by running
the installed rk as a subprocess (I3, D-288: $RK_BIN, rk on PATH, ~/.local/bin/rk).
Hook input is JSON on stdin; unparsable input means no opinion (exit 0).
stdlib only, json instead of jq, PureWindowsPath for paths. Python 3.9 (macOS system).
"""

from __future__ import annotations

import ast
import contextlib
import fnmatch
import io
import json
import ntpath
import os
import re
import select
import shlex
import sys
import time
import warnings
from collections.abc import Callable
from datetime import datetime
from pathlib import Path, PureWindowsPath
from types import ModuleType

# started as a file, not as the installed command: Python then does not know the
# package this file is in. It is made known here, sys.path stays as it was
if not __package__:
    _kit: ModuleType = ModuleType("research_kit")
    _kit.__path__ = [str(Path(__file__).resolve().parents[1])]
    sys.modules.setdefault("research_kit", _kit)

# The hook's Python runs on Windows: native (win32), or MSYS / Cygwin under Git Bash
# (their sys.platform is "msys" / "cygwin" and os.name is "posix").
WINDOWS: bool = sys.platform.startswith(("win", "cygwin", "msys")) or os.name == "nt"
# the session id lookup order: this module may not import ledger (D-288), so it keeps
# its own copy of ledger.SID_CHAIN; test_ledger compares the two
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
# ponytail: the PS_* rules (PowerShell, cmd) read the text of the command, so
# obfuscation passes: Re`move-Item, & (Get-Command Remove-Item), a base64 string through
# Invoke-Expression, Start-Process cmd -ArgumentList '/c del x', wsl rm, pwsh /ec. The
# same class as an expansion at the bash command word ({rm,-rf,x}, $a x, /bin/r[m]; a
# quoted "rm" x is read, quotes removed): the ceiling of a text heuristic, not a bug; a
# PowerShell AST parse (or a sandbox) would lift it, if an agent ever tries it.
# The Bash deny set: rm, rmdir, unlink, rimraf (also npx / bunx / pnpx, npm / pnpm /
# yarn / bun exec|dlx|x, yarn / pnpm / bun rimraf, yarn / pnpm / bun run rimraf), srm,
# git rm / clean / worktree prune, git worktree remove --force, git branch -D, find
# -delete, rsync --delete* / --del / --remove-source-files / --remove-sent-files, Python
# rmtree / os.remove / os.unlink / os.rmdir, node code with rm / rmdir / unlink(Sync)(,
# perl code with unlink / rmdir / rmtree / remove_tree (also bun -e and yarn node:
# DB-200); the line of npx -c, npm exec -c|--call, pnpm exec|dlx -c|--shell-mode, bun
# exec, env -S|--split-string, flock -c|--command and script -c|--command is judged as
# bash -c, and npm / pnpm / yarn exec <cmd> (DB-166), uv run / uv tool run / uvx <cmd>
# (DB-201) as <cmd>;
# asks: git worktree remove, branch -d, reset --hard, stash drop / clear, rk teardown
# --run (I2, T-303: its plan, without --run, gets no opinion), and git checkout of
# paths or -f, git restore, git switch -f / --discard-changes when git status shows a
# change they would overwrite (DB-260: _overwritten, _would_lose; with --ours /
# --theirs only a change outside the index of a file with no conflict, DB-262). Ceiling
# (D-264, DB-100): git checkout <file> where the folder is unknown, inside bash -c or
# ssh and after a cd that _cd_to or `follow` in _Judge.line does not follow (there only
# -- <path>, a PATH_WORD, a second operand or -f count); git checkout "$f", which may be
# a branch (git checkout -- "$f" is read); a folder that an earlier command of the line
# moves away before the cd, or that CDPATH finds elsewhere; a cd inside eval or a
# sourced script (eval 'cd x'; git ... and source x.sh; git ...: the guard still reads
# the old folder); git checkout -p / restore -p without a path, --ours / --theirs of a
# file with a conflict, an untracked file that a checkout overwrites, git reset
# --merge, git checkout-index -f, shred -u, git update-ref -d, bash <(...), Python
# from-imports (from os import remove), node / perl code in a script file, on stdin or
# under a computed or aliased name, bun's own delete calls (Bun.$, Bun.file().delete():
# crit8 m5), and commands that overwrite (>, cp, mv) pass.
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
    "script": frozenset({"-t", "-T"}),  # macOS: script [-q] file command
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
    "script": frozenset({"-a", "-d", "-e", "-F", "-k", "-p", "-q", "-r"}),
}
# a heredoc body is data when every command of the line only shows or writes text
TEXT_ONLY: frozenset[str] = frozenset({
    "cat", "tee", "echo", "printf", "true", ":", "cd", "mkdir", "ls", "wc", "head",
    "tail", "grep",
})
# ... or when the line has only these (each by its bare name), sed -n that prints, rk
# ledger commands and Python code that _py_harmless knows: none of them runs a file the
# line wrote (DB-291). Not sort, diff and rg: an option of theirs starts a program
SHOWS: frozenset[str] = TEXT_ONLY | {
    "egrep", "fgrep", "cut", "date", "uptime", "pwd", "sleep", "stat", "which",
}
# What harmless Python code may use; with anything else it stays judged as commands.
# From these modules no listed attribute leads to a program, a delete or another module
PY_MODULES: frozenset[str] = frozenset({
    "__future__", "collections", "datetime", "json", "pathlib", "re", "sys",
    "textwrap", "time",
})
PY_FROM: frozenset[str] = frozenset({
    "Counter", "Path", "PurePath", "annotations", "date", "datetime", "dedent",
    "defaultdict", "timedelta", "timezone",
})
PY_ATTRS: frozenset[str] = PY_FROM | frozenset(
    "append argv close count decode dump dumps encode end endswith exists exit extend "
    "find findall finditer format fromisoformat fullmatch get group groups index "
    "insert is_dir is_file isdigit isoformat items join keys load loads lower lstrip "
    "match mkdir name now open parent partition parts read read_bytes read_text "
    "readlines replace rfind rindex rpartition rsplit rstrip search sort split "
    "splitlines st_mtime st_size start startswith stat stderr stdin stdout stem "
    "strftime strip "
    "sub suffix title today update upper values write write_bytes write_text "
    "writelines".split()
)
# builtins that reach any other name or run text; a name that starts with __ too
PY_REACH: frozenset[str] = frozenset({
    "breakpoint", "compile", "delattr", "eval", "exec", "getattr", "globals", "help",
    "locals", "setattr", "vars",
})
# calls that start a program (os, subprocess): the first argument is its command
PY_CALLS: frozenset[str] = frozenset({
    "system", "popen", "Popen", "run", "call", "check_call", "check_output",
    "getoutput", "getstatusoutput",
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
# git checkout / restore / switch options that take the next word as their value, short
# (no letter means two things among them) and long (DB-260)
GIT_OVER_SHORT: str = "bBcCsU"
GIT_OVER_LONG: frozenset[str] = frozenset({
    "--orphan", "--conflict", "--pathspec-from-file", "--source", "--create",
    "--force-create", "--unified", "--inter-hunk-context",
})
# the commit guard (_Judge._commit): the file no commit holds alone, as git names it.
# ponytail: a ledger in a subfolder of the git repo is not watched; compare with that
# folder's name when a project keeps one there
LEDGER_FILE: str = "pm/ledger.jsonl"
COMMIT_DENY: str = (
    "This commit would hold only pm/ledger.jsonl. The ledger is never committed "
    "alone: leave it as it is and commit it together with the next work commit. If a "
    "git pull stops over it, run the same pull with --autostash."
)
COMMIT_TIME: float = 3.0  # seconds all git calls of the commit guard share on a line
# what a commit that names no task adds to the call (_Judge._task, D-645); an id in its
# first line and in the branch t/T-n by the rule of the commit-msg hook (trail.HOOK):
# T-5 and T-5-fix, not T-5x and X-T-5
COMMIT_HINT: str = "this commit names no task: rk trail --settle <hash>=T-<n>|none"
TASK_ID: str = r"T-[1-9][0-9]*(?![A-Za-z0-9])"
# The guard refuses only what it understands whole: with an option, a variable or a
# config key that is not listed here, other files may go in, so the commit passes. Left
# out on purpose: --amend, --dry-run, --patch, --interactive, and git add's --force,
# --chmod and --renormalize.
# git commit options: those that take the next word, and those that take none
COMMIT_VALUE: tuple[str, ...] = (
    "--message", "--file", "--author", "--date", "--reuse-message",
    "--reedit-message", "--fixup", "--squash", "--template", "--cleanup", "--trailer",
)
COMMIT_FLAGS: tuple[str, ...] = (
    "--all", "--include", "--only", "--quiet", "--verbose", "--signoff", "--no-signoff",
    "--verify", "--no-verify", "--edit", "--no-edit", "--allow-empty",
    "--allow-empty-message", "--gpg-sign", "--no-gpg-sign", "--status", "--no-status",
    "--untracked-files", "--reset-author", "--no-post-rewrite",
)
ADD_FLAGS: tuple[str, ...] = (  # git add
    "--all", "--no-ignore-removal", "--update", "--verbose", "--ignore-errors",
)
GIT_FLAGS: frozenset[str] = frozenset({  # git, before the subcommand
    "-C", "-c", "-P", "-p", "--no-pager", "--paginate", "--no-optional-locks",
})
GIT_KEYS: tuple[str, ...] = (  # git -c, the start of the key
    "advice.", "author.", "color.", "commit.", "committer.", "gc.", "gpg.", "user.",
)
# what git keeps while a merge, cherry-pick, revert, rebase or am is unfinished
# (REBASE_HEAD is not there after a rebase --exec that failed, nor in an am)
GIT_BUSY: tuple[str, ...] = (
    "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply",
)
# commands that change no file git could commit (with TEXT_ONLY and CD_WORDS), and the
# rk commands that write the ledger at most
QUIET: frozenset[str] = frozenset({
    "[", "date", "export", "pwd", "set", "sleep", "test", "which",
})
RK_LEDGER: frozenset[str] = frozenset({
    "add", "close", "doctor", "drop", "find", "inforce", "land", "list", "recent",
    "search", "set", "shelve", "show", "stage-result", "staged", "start", "supersede",
    "trail",
})
# those of them that start git, and git starts what its config names (core.fsmonitor on
# ls-files, a filter's clean on status); `rk set --commit` does too (_harmless)
RK_GIT: frozenset[str] = frozenset({"close", "doctor", "land", "staged", "trail"})
# more rk commands that start no program; not handoff (it starts rk and git), run,
# teardown and ui
RK_NOTES: frozenset[str] = frozenset({
    "brief", "guide", "note", "pin", "render", "reopen", "story", "task-brief", "trace",
})
# git status --porcelain codes of an unmerged file (a conflict --ours / --theirs settle)
UNMERGED: frozenset[str] = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})
# after one of these the folder of the rest of the line is unknown, unless it is a plain
# cd (_cd_to, DB-260); before the command word, env -C, sudo -D and GIT_DIR=... move git
# away for that command
CD_WORDS: frozenset[str] = frozenset({
    "cd", "pushd", "popd", "chdir", "sl", "set-location", "push-location",
    "pop-location",
})
AWAY: re.Pattern[str] = re.compile(r"-[A-Za-z]*[CD]|--c|GIT_(DIR|WORK_TREE)=")
# a word the shell still changes ($v, $( ), {a,b}, ~): its text names no path
SHELL_WORD: re.Pattern[str] = re.compile(rf"[$`{{{SUB}]|^~")
GLOB_WORD: re.Pattern[str] = re.compile(r"[*?\[(]|^=")  # ... or matches; zsh: =rk
# What sets a variable, or gives a word that its text does not show: ${x:=a}, ${x@P},
# zsh's ${(e)x} (any ${ } but ${x}, ${x:-a}, ${x%a} and ${x#a}), $(( )), $[ ], $_ (the
# last word of the command before) and a $'\x2d' escape. No line with one is _harmless
ODD_WORD: re.Pattern[str] = re.compile(
    r"\$(?:\(\(|\[|[~=^]*_(?!\w)|'(?:[^'\\]|\\[nt\\'\"])*\\(?![nt\\'\"])"
    r"|\{(?!(?!_\W)[A-Za-z_]\w*(?:\}|:?-|[%#])))"
)
# what a line may write to without making or changing a file; /dev/../x is one
DEVICE: re.Pattern[str] = re.compile(r"/dev/(?:null|stdout|stderr|tty|fd/\d+)")
# test's options that evaluate their word as arithmetic or as a variable's name
TEST_EVAL: frozenset[str] = frozenset({
    "-v", "-R", "-t", "-eq", "-ne", "-lt", "-le", "-gt", "-ge",
})
# a word that git checkout can only read as a path, in any folder: it starts with :, /,
# \, a drive (C:/) or . (but ...main is a commit), ends with /, or holds a glob or a
# {a,b} list
PATH_WORD: re.Pattern[str] = re.compile(
    r"^[:/\\]|^[A-Za-z]:[/\\]|^\.(?!\.\.)|/$|[*?[]|\{[^{},]*,[^{}]*\}"
)
# what an absolute path starts with on Windows, see _absolute
WIN_ABSOLUTE: re.Pattern[str] = re.compile(r"[/\\]|[A-Za-z]:[/\\]")
SSH_ARG: str ="BbcDEeFIiJLlmOoPpQRSWw"  # ssh -X <value>
FIND_EXEC: frozenset[str] = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# see _net: the words _simple judges as a command word (python and shells are judged
# anywhere in argv already)
NET: frozenset[str] = DELETERS | PKG_RUN | PKG_EXEC | {
    "git", "find", "ssh", "eval", "watch", "rsync", "node", "nodejs", "perl", "env",
    "flock", "script", "uv", "uvx",
}
# the GNU tools that Homebrew installs with a g before the name (gcp), see _written
GNU_WRITERS: frozenset[str] = frozenset({
    "awk", "cp", "dd", "install", "ln", "mv", "sort", "tee", "truncate",
})
# long options of git clean, git rm, git worktree prune and rsync that take no value:
# the word after one of them is an option or operand of its own (_dry_run)
DRY_FLAGS: frozenset[str] = frozenset({
    "--archive", "--cached", "--checksum", "--compress", "--del", "--delete",
    "--delete-after", "--delete-before", "--delete-delay", "--delete-during",
    "--delete-excluded", "--force", "--human-readable", "--ignore-unmatch",
    "--interactive", "--itemize-changes", "--progress", "--quiet", "--recursive",
    "--remove-source-files", "--stats", "--verbose",
})
# rsync's short options that take no value
RSYNC_FLAGS: str = "0468aAbcCdDEFgHhiIJkKlLmNoOpPqrRsStuUvWxXyz"
# options of npm / pnpm / yarn / bun that always take the next word (_pkg_verbs: any
# other option may take it or not, DB-166, DB-196); pnpm --filter rimraf: a name
PKG_SURE: dict[str, frozenset[str]] = {
    "npm": frozenset({"--prefix", "-C"}),
    "pnpm": frozenset({"--filter", "-F", "--dir", "-C"}),
    "yarn": frozenset({"--cwd"}),
    "bun": frozenset({"--filter", "-F", "--cwd"}),
}
# options each tool defines without a value (DB-212: yarn -W add rimraf names a
# package); only these: an unknown option may take the next word (nopt: npm --foo bar)
PKG_FLAGS: dict[str, frozenset[str]] = {
    "npm": frozenset({"--silent", "--verbose", "-D"}),
    "pnpm": frozenset({"--silent", "-D"}),
    "yarn": frozenset({"--silent", "--verbose", "-W", "-D"}),
    "bun": frozenset({"--silent", "--verbose", "-D"}),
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
PS_QUOTED: re.Pattern[str] = re.compile(  # an escaped character, '...' or "..."
    r"\\.|'[^']*'|\"(?:\\.|[^\"\\])*\"", re.S
)
# the start of a bash test up to its comparison: [ "$a" =, [[ $a !=
PS_TEST: re.Pattern[str] = re.compile(r"\[\s[^\[\]\n;|&]*?\s[=!]?=\s")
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
    # long options: only common ones (DB-165, DB-200); the short flags cover the rest
    "rg": ("0abcFHhiIlLnNopPqsSuUvVwx.", "ABCdeEfgjmMrtT", frozenset({
        "--", "--regexp", "--fixed-strings", "--ignore-case", "--word-regexp",
        "--line-number", "--context", "--after-context", "--before-context",
        "--glob", "--type", "--count", "--files-with-matches",
    })),
    "diff": ("abBdeEinNpqrsTtuwyZ", "CUWxXILSF", frozenset({  # not -l: it runs pr
        "--", "--brief", "--unified", "--context", "--recursive", "--new-file",
        "--ignore-case", "--ignore-all-space", "--ignore-space-change",
        "--ignore-blank-lines", "--strip-trailing-cr", "--exclude", "--color",
    })),
    "shellcheck": ("ahVx", "CeifoPsSW", frozenset({
        "--", "--external-sources", "--severity", "--shell", "--format", "--exclude",
        "--include", "--enable", "--source-path", "--color", "--check-sourced",
    })),
}
# find: its tests and options that run nothing and write no file (not -exec*, -ok*,
# -delete, -fprint*, -fls); a word like -7 (-mtime -7) is a value; common ones (DB-200)
FIND_READ: frozenset[str] = frozenset({
    "-name", "-iname", "-path", "-ipath", "-regex", "-iregex", "-type", "-maxdepth",
    "-mindepth", "-newer", "-mtime", "-mmin", "-size", "-empty", "-print", "-print0",
    "-prune", "-not", "-o", "-a", "-or", "-and", "-L", "-H", "-P",
})
# the teammate rule (M) reads with these too (DB-196): the cut above is the waste
# rule's; none of them runs a program or writes a file (not rg --pre, --pre-glob,
# --search-zip, --hostname-bin)
TEAM_LONGS: dict[str, frozenset[str]] = {
    "rg": frozenset({
        "--hidden", "--files", "--no-heading", "--heading", "--sort", "--sortr",
        "--json", "--no-ignore", "--no-ignore-vcs", "--follow", "--max-count",
        "--max-depth", "--smart-case", "--case-sensitive", "--with-filename",
        "--no-filename", "--only-matching", "--invert-match", "--multiline",
        "--iglob", "--type-not", "--files-without-match", "--color", "--column",
        "--no-messages", "--max-columns", "--stats", "--count-matches", "--quiet",
        "--null", "--pretty", "--vimgrep", "--trim", "--no-line-number",
        "--line-regexp", "--text", "--unrestricted", "--no-config", "--type-list",
    }),
    "diff": frozenset({
        "--report-identical-files", "--normal", "--side-by-side", "--width", "--text",
        "--unidirectional-new-file", "--ignore-tab-expansion",
        "--ignore-trailing-space", "--ignore-matching-lines", "--label",
        "--show-c-function", "--show-function-line", "--exclude-from", "--minimal",
        "--suppress-common-lines", "--left-column", "--no-dereference",
        "--expand-tabs", "--initial-tab", "--tabsize", "--from-file", "--to-file",
        "--help", "--version",
    }),
    "shellcheck": frozenset({
        "--extended-analysis", "--list-optional", "--norc", "--version",
        "--wiki-link-count", "--help",
    }),
}
TEAM_FIND: frozenset[str] = frozenset({
    "-wholename", "-iwholename", "-regextype", "-xtype", "-depth", "-d", "-printf",
    "-ls", "-atime", "-amin", "-ctime", "-cmin", "-perm", "-user", "-group", "-uid",
    "-gid", "-nouser", "-nogroup", "-links", "-lname", "-ilname", "-inum", "-samefile",
    "-readable", "-writable", "-executable", "-true", "-false", "-quit", "-follow",
    "-xdev", "-mount", "-E", "-x", "-s",
})
# I2 (T-303): the ask text of rk teardown --run (no closing ".": _verdict adds it)
TEARDOWN_ASK: str = (
    "removes the worktrees and branches that rk teardown lists as REMOVE (task "
    "finished, branch on the base, worktree clean) and the ignored files in them; "
    "run it without --run to see the list"
)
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
# recall.KIT_CALL's copy: a prompt that starts a skill of the kit, in any tool's form
KIT_CALL: re.Pattern[str] = re.compile(
    r"[/@$](?:research-kit:)?(?:rk(?:-[a-z]+)*|research-kit|s-comp"
    r"|surviving-compaction|team|waste|zotero)(?!\S)"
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
    hook.py lives in the rk package, its own path names no plugin; the kit notice and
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
    return str(Path(__file__).resolve().parents[1] / "tools" / name)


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


def _shell_cwd(data: dict[str, object]) -> str:
    """The folder a shell call runs in: stdin cwd (else the current folder), joined
    with tool_input.workdir when it is a string (Codex, opencode; K3)."""
    cwd: str = _field(data, "cwd") or os.getcwd()
    wd: str = _field(data, "tool_input", "workdir")
    return os.path.join(cwd, wd) if wd else cwd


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
    ledger rk uses then (ledger.find_repo), also over a pm/ of the worktree's own;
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


# ---- recall (v0.3 context injection, design 3.7) ------------------------------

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


def _pointers(root: str, sid: str, kind: str, budget: int, text: str) -> str:
    """`rk pointers` (I5) for this session: the text it printed, or '' when rk is
    missing, fails or outlives the wait (R9: the child is ended, nothing printed;
    rk marks a pointer as shown only after it wrote it out, DB-131). rk runs in
    `root` and finds the ledger itself (a linked worktree's main checkout, crit1 F2).
    `text` (the prompt, or the file's repo path) goes on stdin, never in argv: cmd.exe
    reparses the arguments of a batch-file rk (DB-173)."""
    args: list[str] = ["pointers", "--kind", kind, "--budget", str(budget)]
    rc, out = _rk_run(
        args, root, merge=False, sid=sid,
        # rk cuts recall at _wait() itself; the second more lets its cut decide, so a
        # pointer rk wrote and marked shown is read (DB-131; crit1 m2, blind9 F2)
        stdin=text, timeout=_wait() + 1,
    )
    return out.rstrip("\n") if rc == 0 else ""


def _seconds(name: str, default: float) -> float:
    """$name (seconds, at most RECALL_WAIT_MAX) when it is a finite number above
    zero; else `default` (nan, inf, 0, a negative number or text)."""
    try:
        wait: float = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return min(wait, RECALL_WAIT_MAX) if 0 < wait < float("inf") else default


def _wait() -> float:
    """RECALL_WAIT, or RK_RECALL_WAIT (`_seconds`)."""
    return _seconds("RK_RECALL_WAIT", RECALL_WAIT)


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


def _recall_off(root: str) -> bool:
    """RK_RECALL=off, or pm/config.json "recall": "off": no prompt or file pointers,
    no stop of a question."""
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
    """PreToolUse Edit / Write / MultiEdit (opencode: edit, write) of a file in the
    repo that no deny branch took: recall's pointers as additionalContext (3.7 d);
    lead sessions only."""
    sid: str = _hook_sid(data)
    if not sid or _recall_off(root) or _teammate(data):
        return 0
    rel: str = _repo_rel(root, _field(data, "cwd") or root, _file_path(data))
    # the path stays relative to this checkout's root (crit1 F2)
    text: str = _pointers(root, sid, "file", 500, rel) if rel else ""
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


def _counts_for(sid: str) -> bool:
    """A search of the agent counts for `sid`: rk in its shell takes the first variable
    of SID_CHAIN, the tool sets its own there, and none read before that one names
    another session (inherited from the shell the tool was started from). Vibe sets
    none: `_vibe_main` looks."""
    own: str = "OPENCODE_SESSION_ID" if _opencode() else "CLAUDE_CODE_SESSION_ID"
    return all(
        os.environ.get(var, "").strip() in ("", sid)
        for var in SID_CHAIN[:SID_CHAIN.index(own)]
    )


def _question_stop(data: dict[str, object], root: str) -> int:
    """PreToolUse AskUserQuestion (D-640): refused once per turn while the session ran
    no ledger search since the user wrote (recall.may_ask); asked again, it passes.
    Whatever cannot be known lets it pass."""
    sid: str = _hook_sid(data)
    if not sid or not _counts_for(sid) or _recall_off(root) or _teammate(data):
        return 0
    why: str = _pointers(root, sid, "ask", 600, "")
    return _deny(why) if why else 0


# ---- guard-delete -------------------------------------------------------------


def _hit(pattern: str, text: str) -> bool:
    """grep -Eq: a match on some line of `text`. re.ASCII: \\s is grep's C-locale
    [[:space:]]; bash does not split words at U+00A0 etc."""
    return any(re.search(pattern, ln, re.A) for ln in text.split("\n"))


class _Unreadable(Exception):
    """The guard cannot read the command as the shell would: ask the lead."""


class _TooDeep(_Unreadable):
    """Nesting over DEPTH / NEST: never skipped, even inside a body."""


class _Raw(str):
    """A heredoc body that its command reads as it stands here: the end word is
    quoted (nothing expands) and no leading tabs are cut (<<-)."""


OPEN_QUOTE: str = "no closing quotation"  # _Lexer's and shlex's (lower-cased) text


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
        self.raw: list[tuple[int, int]] = []  # where the _Raw bodies stand in `text`

    def shown(self) -> str:
        """The text without its _Raw bodies: what the shell itself reads, lines that a
        backslash joins as one."""
        out: list[str] = []
        at: int = 0
        for start, end in self.raw:
            out.append(self.s[at:start])
            at = end
        return "".join([*out, self.s[at:]]).replace("\\\n", "")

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
                    raise _Unreadable(OPEN_QUOTE)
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
                    raise _Unreadable(OPEN_QUOTE)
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
            raise _Unreadable(OPEN_QUOTE)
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
                    raise _Unreadable(OPEN_QUOTE)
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
            self.docs[slot] = s[start:i] if expand or strip else _Raw(s[start:i])
            if isinstance(self.docs[slot], _Raw):
                self.raw.append((start, i))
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
    """A simple command: its words, heredoc / here-string bodies, whether its input may
    be something else than them (<, <&, <>, 0>&3, a pipe, a heredoc on another
    descriptor: 3<<EOF, a file whose name is a number), whether a redirection writes a
    file,
    the files its redirections write, the operators right before it, and (filled in
    later) its argv."""

    def __init__(self) -> None:
        self.ops: list[str] = []
        self.words: list[str] = []
        self.bodies: list[str] = []
        self.reads: bool = False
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
    fd: str = ""  # the descriptor before it: 3<<EOF, 2>&1
    for op, t in toks:
        if not op:
            if redir[:1] == "<":  # a heredoc is <DOC<n>; its own descriptor is 0
                doc: bool = redir == "<<<" or (redir == "<" and t[:1] == DOC)
                cur.reads = cur.reads or not doc or fd.strip("0") != ""
            elif redir and fd and not fd.strip("0"):
                cur.reads = True
            if redir == "<<<":
                cur.bodies.append(t)
            elif redir and t[:1] == DOC and t[1:].isdigit() and int(t[1:]) < len(docs):
                cur.bodies.append(docs[int(t[1:])])
            elif ">" in redir and redir[-1] != "&" and not DEVICE.fullmatch(t):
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
            fd = ""
            if cur.words and cur.words[-1].isascii() and cur.words[-1].isdigit():
                fd = cur.words.pop()  # 2>&1: the fd number is no word
                # `python3 3 > out` runs the file 3; after - it is only an argument
                cur.reads = cur.reads or cur.words[-1:] != ["-"]
            redir = t
        else:
            redir = ""
            if cur.words or cur.bodies:
                pipe.append(cur)
                cur = _Cmd()
            cur.ops.append(t)
            cur.reads = cur.reads or t in ("|", "|&")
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


def _line_opt(o: str, nxt: list[str], short: str, long: str) -> tuple[str | None, int]:
    """(the command line wrapper option `o` gives, words it takes after it) when `o`
    is `long` or a prefix getopt_long takes for it (--split-s, --comm: F6), with =v
    or not, or a short cluster holding `short` (its value: the rest of the word, else
    the next word); else (None, 0)."""
    if o[:2] == "--":
        if not _long(o, (long,)):
            return None, 0
        if "=" in o:
            return o.split("=", 1)[1], 0
    elif not (o[:1] == "-" and short in o[1:]):
        return None, 0
    elif o[o.index(short, 1) + 1:]:
        return o[o.index(short, 1) + 1:], 0
    return (nxt[0], 1) if nxt else (None, 0)


def _pkg_verbs(
    args: list[str], sure: frozenset[str], dashdash: bool = False,
    flags: frozenset[str] = frozenset(),
) -> list[int]:
    """The indices that may hold the first word of `args` that is no option (the verb
    of npm / pnpm / yarn / bun, the command of npm exec or uv run): the word after
    each option without = that is followed by no option (it may take no value: pnpm
    -w, npm --yes; DB-166), and the first word that is no option when each such
    option takes the next word (npm -w a, npm --loglevel silent: DB-196). An option
    in `sure` always takes the next word (pnpm --filter rimraf: a name), one in
    `flags` never does unless that word is true / false, which nopt's Booleans take
    (yarn -W add rimraf: DB-212). With `dashdash`, the word after -- too."""
    ks: list[int] = []
    i: int = 0
    while i < len(args):
        a: str = args[i]
        if a == "--":
            return ks + ([i + 1] if dashdash and i + 1 < len(args) else [])
        if a[:1] != "-" or a == "-":
            return ks + [i]
        i += 1
        if a in sure:
            i += 1
        elif a in flags and args[i:i + 1] not in (["true"], ["false"]):
            continue
        elif "=" not in a and i < len(args) and args[i][:1] != "-":
            ks.append(i)
            i += 1
    return ks


def _wrapper_lines(words: list[str], win: bool) -> tuple[list[str], bool]:
    """DB-166: (the values wrappers run as a command line, along the chain _unwrap
    walks: env -S / --split-string, flock -c / --command (before or right after its
    file), script -c / --command (util-linux; also among options after its file);
    an env -S value holds \\ or $, which env splits and substitutes itself: F5)."""
    out: list[str] = []
    envs: list[str] = []
    i: int = 0
    while i < len(words):
        name: str = _name(words[i], win)
        if ASSIGN.match(words[i]) or name in RESERVED:
            i += 1
            continue
        takes: frozenset[str] | None = WRAPPERS.get(name)
        if takes is None:
            break
        i += 1
        if name == "command" and words[i:i + 1] in (["-v"], ["-V"]):
            break
        short, long = ("S", "--split-string") if name == "env" else ("c", "--command")
        line: bool = name in ("env", "flock", "script")
        while i < len(words) and words[i].startswith("-") and words[i] != "-":
            o: str = words[i]
            i += 1
            if o == "--":
                break
            val, used = _line_opt(o, words[i:i + 1], short, long) if line else (None, 0)
            if val is not None:
                out.append(val)
                envs += [val] if name == "env" else []
                i += used
                continue
            i += _option(o, takes, FLAGS.get(name, frozenset()))[0]
        if name in ("timeout", "flock", "script") and i < len(words):
            i += 1  # the duration / lock file / typescript file
            while name != "timeout" and i < len(words) and words[i][:1] == "-":
                val, used = _line_opt(words[i], words[i + 1:i + 2], short, long)
                if val is not None:
                    out.append(val)
                    i += 1 + used
                elif name == "script" and words[i] != "-":
                    i += 1 + _option(words[i], takes, FLAGS["script"])[0]
                else:
                    break
    return out, any("\\" in v or "$" in v for v in envs)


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


def _absolute(path: str) -> bool:
    """A path of a shell command that names the same file from every folder. On Windows
    os.path.isabs is not enough: from Python 3.13 on it says no to /tmp/x, which is
    absolute in Git Bash."""
    if WINDOWS:
        return WIN_ABSOLUTE.match(path) is not None
    return os.path.isabs(path)


def _git_split(
    args: list[str], cwd: str = ""
) -> tuple[list[tuple[str, str]], list[str], str]:
    """((key, value) of each -c key=value, the words from the subcommand on, the
    folder git runs in: `cwd` and each -C after it). "" is an unknown folder: also
    after a -C the shell still changes, and with --git-dir or --work-tree."""
    vals: list[tuple[str, str]] = []
    away: bool = False
    i: int = 0
    while i < len(args) and args[i].startswith("-"):
        away = away or args[i].startswith(("--git-dir", "--work-tree"))
        if args[i] in GIT_ARG and i + 1 < len(args):
            if args[i] == "-c":
                key, _, val = args[i + 1].partition("=")
                vals.append((key.lower(), val))
            elif args[i] == "-C":
                to: str = os.path.expanduser(args[i + 1])
                known: bool = bool(cwd) or _absolute(to)
                cwd = (
                    os.path.join(cwd, to) if known and not SHELL_WORD.search(to) else ""
                )
            i += 1
        i += 1
    return vals, args[i:], "" if away else cwd


def _text_only(argv: list[str], win: bool) -> bool:
    if not argv:
        return True
    if _name(argv[0], win) == "git":
        vals, rest, _ = _git_split(argv[1:])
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
    or none. The words after it are sys.argv, data (hunt finding 2: rk add "...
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


def _py_tree(text: str) -> ast.AST | None:
    """`text` as Python code; None when it does not parse."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # "\\|" in a string: not for stderr
            return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _py_harmless(text: str) -> bool:
    """Python code that can read and write files and print, but start no program,
    delete nothing and reach no other name: only PY_MODULES, PY_FROM and PY_ATTRS, no
    PY_REACH (an allowlist: what it does not know is not harmless). Not with an
    encoding line (PEP 263: a comment alone on line 1 or 2): Python then reads other
    text than ast does here."""
    tree: ast.AST | None = _py_tree(text)
    if tree is None or any(
        re.match(r"\s*#.*coding[:=]", ln) for ln in text.split("\n")[:2]
    ):
        return False
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            ok: bool = all(a.name in PY_MODULES for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            ok = not n.level and n.module in PY_MODULES and all(
                a.name in PY_FROM for a in n.names
            )
        elif isinstance(n, ast.Attribute):
            ok = n.attr in PY_ATTRS
        elif isinstance(n, ast.Name):
            ok = n.id not in PY_REACH and n.id[:2] != "__"
        else:  # a class pattern reads attributes by name
            ok = type(n).__name__ != "MatchClass"
        if not ok:
            return False
    return True


def _py_starts(text: str) -> list[str]:
    """The command lines that Python code hands to os.system, subprocess.run and the
    like (PY_CALLS, by the last name of the call): a literal string, or a list, where
    a part that is no literal string becomes x. `run` and `call` are everyday names
    (agent.run("...")): their string counts only where the code names subprocess."""
    tree: ast.AST | None = _py_tree(text)
    out: list[str] = []
    for n in ast.walk(tree) if tree is not None else ():
        if not isinstance(n, ast.Call) or not n.args:
            continue
        f: ast.expr = n.func
        name: str = f.attr if isinstance(f, ast.Attribute) else (
            f.id if isinstance(f, ast.Name) else ""
        )
        if name not in PY_CALLS:
            continue
        a: ast.expr = n.args[0]
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            if name not in ("run", "call") or "subprocess" in text:
                out.append(a.value)
        elif isinstance(a, (ast.List, ast.Tuple)):
            out.append(" ".join(
                shlex.quote(e.value) if isinstance(e, ast.Constant)
                and isinstance(e.value, str) else "x" for e in a.elts
            ))
    return out


def _folders(cmds: list[_Cmd], cwd: str) -> list[str]:
    """The folders a command of the line may run in: `cwd` and where its cds lead to
    from there; "" among them: unknown."""
    at: list[str] = [cwd]
    for c in cmds:
        if c.argv and c.argv[0] in CD_WORDS:
            at = list(dict.fromkeys([*at, *(_cd_to(c.words, d) for d in at)]))
            if len(at) > 50:
                return [""]
    return at


def _may_call(f: str, calls: set[str]) -> bool:
    """The last name of the written word `f` may be one of `calls`: as it stands, or,
    where the shell still changes it, by the literal end that is left ($F.txt: no)."""
    if not (SHELL_WORD.search(f) or GLOB_WORD.search(f)):
        return os.path.basename(f).lower() in calls
    # zsh: =rk is rk's path, $F:s,a,b, changes the value; {rk,x.y} is two words
    if f[:1] == "=" or "{" in f or (":" in f and ("$" in f or SUB in f)):
        return True
    last: str = re.sub(r"\$\w+", "$", f).rsplit("/", 1)[-1].lower()
    end: str = re.split(rf"[$`}}*?()~{SUB}\[\]]", last)[-1]
    return last in calls if end == last else any(n.endswith(end) for n in calls)


def _writes(cmds: list[_Cmd], win: bool, cwd: str) -> tuple[bool, bool]:
    """(whether a file that the line writes may be a program it calls, whether all its
    files are .md files outside .git, which no git config names as a program). Links
    are followed, of a file, its folders and a called program. A Python shows no
    file: a string in its code that names a called program counts, and its line never
    writes notes alone. A word the shell still changes is no note."""
    import shutil

    calls: set[str] = set()
    for word in {c.argv[0] for c in cmds if c.argv}:  # each looked up once
        at_path: str = os.path.realpath(shutil.which(word) or word)
        calls |= {_name(word, win), os.path.basename(at_path).lower()}
    at: list[str] = _folders(cmds, cwd)
    # printf *\ * takes a file named -va[$(cmd)] for its -v, and bash runs cmd
    own: bool = any(
        c.words[:1] == ["printf"] and "".join(c.words[1:2])[:1] in ("*", "[")
        for c in cmds
    ) and any(
        "$(" in a or "`" in a or PY.fullmatch(a)
        for c in cmds for a in [*c.words, *c.targets]
    )
    notes: bool = True
    for c in cmds:
        for f in [*c.targets, *_written(c.argv, win)]:
            if f.isdigit() or f == "-" or DEVICE.fullmatch(f):  # >&2, >&-, >/dev/null
                continue
            ends: list[str] = []  # where it may end up; none: not known
            if not (SHELL_WORD.search(f) or GLOB_WORD.search(f)) and (
                _absolute(f) or "" not in at
            ):
                ends = [os.path.realpath(os.path.join(d, f)) for d in at]
            own = own or _may_call(f, calls) or any(
                os.path.basename(p).lower() in calls for p in ends
            )
            notes = notes and bool(ends) and all(
                p.endswith(".md") and ".git" not in p.split(os.sep) for p in ends
            )
        if c.argv and _is_py(_name(c.argv[0], win), win):
            notes = False
            own = own or any(_py_names(b, calls) for b in c.bodies)
    return own, notes


def _py_names(text: str, calls: set[str]) -> bool:
    """A string of the Python code `text` ends in a name of `calls` ("venv/bin/rk").
    Limit: a name put together from pieces ("r" + "k") is not seen."""
    tree: ast.AST | None = _py_tree(text)
    return tree is not None and any(
        os.path.basename(os.fsdecode(n.value)).lower() in calls
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes))
    )


def _harmless(c: _Cmd, notes: bool) -> bool:
    """`c` runs nothing that its line wrote or that a heredoc holds: SHOWS, a test, a
    printing sed -n, an rk ledger command, or an isolated Python (-I: no module from
    the folder) whose only input is one heredoc of harmless code (not `reads`: zsh
    feeds a pipe and a heredoc both to it); when the line writes `notes` alone
    (_writes) also what starts git (GIT_TEXT, RK_GIT) and RK_NOTES. No assignment,
    wrapper or path before the command word, and no printf -v: it sets a variable.
    Limit: a file that the line writes into Python's own folders (a .pth in
    site-packages) is loaded by the next Python of the line, -I or not, rk too."""
    w: list[str] = c.words
    if not w or w != c.argv:
        return False
    if w[0] == "printf" and w[1:2] != ["--"]:  # -v, also from a word not yet read
        first: str = "".join(w[1:2])
        # with a blank it is no -v ('- done', '[ok] all'), but for -va[$(rm f)]
        return not re.match(rf"[-{{$*?\[{SUB}]", first) or bool(
            re.search(r"\s", first)
            and re.match(rf"-[^v{{$*?\[`{SUB}]|[*\[]", first)
        )
    if w[0] in SHOWS or (w[0] == "sed" and _reads(w)):
        return True
    if w[0] in ("test", "["):  # -v and -eq evaluate a subscript: a[$(cmd)]
        return not any("$(" in a or "`" in a or "{" in a for a in w) and not (
            any("$" in a or SUB in a for a in w) and any(a in TEST_EVAL for a in w)
        )
    if w[0] == "git":  # git log --output=<file> writes one that _writes does not see
        return notes and _text_only(w, False) and not any(
            "--ou" in a or "{" in a for a in w
        )
    if w[0] == "rk" and w[1:2] and w[1] in RK_LEDGER | RK_NOTES:
        return notes or not (  # set --commit, also from a word not yet read
            w[1] in RK_GIT | RK_NOTES or any(a.startswith("--c") for a in w[2:])
            or (w[1] == "set" and any(re.search(rf"[$`{{*?\[{SUB}]", a) for a in w))
        )
    return (
        bool(PY.fullmatch(w[0])) and w[1:] in (["-I"], ["-I", "-"]) and not c.reads
        and len(c.bodies) == 1 and isinstance(c.bodies[0], _Raw)
        and _py_harmless(c.bodies[0])
    )


def _flag(word: str, short: str, long: str) -> bool:
    """`word` is option `long`, or a short-option cluster holding one of `short`."""
    return word == long or (
        word[:1] == "-" and word[1:2] != "-" and any(c in short for c in word[1:])
    )


def _operands(words: list[str]) -> str:
    return " ".join(w for w in words if not w.startswith("-")) or "?"


def _values(argv: list[str], short: str, long: str) -> list[str]:
    """The values that the option -`short` or `long` has in `argv`."""
    found: list[str | None] = [
        _line_opt(a, argv[k + 1:k + 2], short, long)[0] for k, a in enumerate(argv)
    ]
    return [v for v in found if v]


def _written(argv: list[str], win: bool) -> list[str]:
    """The operands a command writes or moves (hunt finding 6): the files of tee,
    truncate, sponge, patch, sed -i, perl -i and awk -i inplace, every mv operand, the
    last operand of cp / ln / install / rsync, dd's of=, the -o of sort, curl and patch.
    That last operand, or -t's value, may be a folder, so each source's name in it is
    there too. Redirections are _Cmd.targets."""
    if not argv:
        return []
    n: str = _name(argv[0], win)
    if n[:1] == "g" and n[1:] in GNU_WRITERS:
        n = n[1:]
    ops: list[str] = [a for a in argv[1:] if a[:1] != "-"]
    if n in ("tee", "truncate", "sponge"):
        return ops
    if n in ("sed", "gsed", "perl") and any(
        a.startswith("--in-place") or _flag(a, "i", "--in-place") for a in argv[1:]
    ):
        return ops
    if n == "awk" and any(
        os.path.basename(lib).startswith("inplace")
        for lib in _values(argv, "i", "--include")
    ):
        return ops
    if n in ("cp", "mv", "ln", "install", "rsync"):
        folders: list[str] = ops[-1:]
        if n != "rsync":  # its -t keeps the times
            folders += _values(argv, "t", "--target-directory")
        names: list[str] = [re.split(r"[/\\:]", op)[-1] for op in ops]
        copies: list[str] = [f"{d}/{name}" for d in folders for name in names]
        return (ops if n == "mv" else ops[-1:]) + copies
    if n in ("sort", "curl"):
        return _values(argv, "o", "--output")
    if n == "patch":
        return ops + _values(argv, "o", "--output")
    if n == "dd":
        return [a[3:] for a in argv[1:] if a.startswith("of=")]
    return []


def _dry_run(
    words: list[str], flags: str, shows: tuple[str, ...] = ("--dry-run",)
) -> bool:
    """A command with the arguments `words` deletes nothing: -n or one of `shows` is an
    option among them. `flags` are its short options that take no value. False where
    that is not certain: the word may be the value of the option before it, the shell
    still changes a word, or a --no-... option may take the dry run back."""
    found: bool = False
    value: bool = False  # this word may be the value of the option before it
    for w in words:
        if SHELL_WORD.search(w) or w.startswith("--no") or (value and w == "--"):
            return False
        if value:
            value = False
        elif w == "--":  # only paths follow
            break
        elif w in shows:
            found = True
        elif w.startswith("--"):
            value = "=" not in w and w not in DRY_FLAGS
        elif w.startswith("-"):
            for k, letter in enumerate(w[1:], 1):
                if letter == "n":
                    found = True
                elif letter not in flags:  # the rest of the word is its value
                    value = k == len(w) - 1
                    break
    return found


def _git_shows(sub: str, more: list[str]) -> bool:
    """`git <sub> <more>`, one that would delete, only shows what it would do or its
    help text, or (git rm --cached) leaves the file on disk."""
    action: str = ""
    if sub in ("stash", "worktree") and more:
        action, more = more[0], more[1:]
    if more in (["-h"], ["--help"]):
        return True
    if sub == "clean":
        return _dry_run(more, "dfiqxX")
    if sub == "rm":
        return _dry_run(more, "fqr", ("--dry-run", "--cached"))
    return sub == "worktree" and action == "prune" and _dry_run(more, "v")


class _Judge:
    """Walks a command: `deny` for a delete, `asks` for a worktree or branch removal
    that git itself guards (A2), a git reset --hard or stash drop / clear (DB-135), a
    git checkout / restore / switch that overwrites changes (DB-260). Raises
    _Unreadable."""

    def __init__(self, win: bool, cwd: str = "") -> None:
        self.win: bool = win
        self.cwd: str = cwd  # the folder the command judged now runs in; "" = unknown
        self.fed: bool = False  # xargs or parallel adds words to it
        self.deny: bool = False
        self.asks: list[str] = []
        self.waste: bool = False  # an ask removes a worktree or branch: TO_WASTE text
        # an ask can lose work: reset --hard, stash (D-485), checkout (DB-260)
        self.loses: bool = False
        self.unread: str = ""  # why a part could not be read (ask), when no deny
        self.ledger: str = ""  # guarded_file of a file the command writes (finding 6)
        self.base: str = cwd  # the line's own folder; "" = unknown (DB-244)
        self.chdir: bool = False  # a cd or an away word came before (D-543)
        # the commit guard, along the line: what its git adds take (folder, paths, new
        # files too), whether an rk command writes the ledger, whether a command may
        # have changed files or the index unseen, what its earlier commits took
        self.alone: bool = False  # a commit would hold only the ledger
        self.added: list[tuple[str, list[str], bool]] = []
        self.logged: bool = False
        self.unsure: bool = False
        self.taken: set[str] = set()
        self.by: float = 0.0  # when the commit guard's time on this line ends
        self.places: dict[str, tuple[str, str] | None] = {}  # _place's answers
        # the hint (_task): a commit names no task; the branch may be another by then;
        # the heredoc bodies of the command judged now and what a $( ) of its line gives
        # (_doc_sub), None: a word of the line reads otherwise than _Lexer shows it
        self.untold: bool = False
        self.switched: bool = False
        self.texts: tuple[list[str], str | None] | None = None
        self.work: list[int] = [0]
        self.seen: set[tuple[str, bool, bool]] = set()  # judged once (crit1 B1)

    def line(self, text: str, depth: int, ps: bool = False, live: bool = False) -> None:
        """Judge `text` as a command line. A heredoc body is a command when `live`
        (something outside runs it), when its command or one it is piped into runs
        code, when it sits in a $( ) and the line runs code, or when its pipeline
        writes a file and a command of the line does more than show text (it may run
        that file: crit5 F1); else it is data. It is data too when every command of
        the line is _harmless, nothing in it is a $( ) or an ODD_WORD, and it writes
        over no program it calls (DB-291)."""
        if depth > DEPTH:
            raise _TooDeep("nested too deep")
        win: bool = self.win or ps
        if (text, ps, live) in self.seen:
            return
        self.seen.add((text, ps, live))
        # a nested line starts after what came before it; its own cd ends with it
        outer: tuple[str, bool, bool] = (self.cwd, self.fed, self.chdir)
        if depth:  # bash -c, ssh, eval, ...: the folder is unknown (DB-260's ceiling)
            self.cwd = ""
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
                    a[:1] != "-" and not DEVICE.fullmatch(a) for a in c.argv[1:]
                )
                # the path text first, for every command: a part that does not read
                # stops the walk below (DB-244 adds the folder there)
                for f in [*c.targets, *_written(c.argv, win)]:
                    self.ledger = self.ledger or guarded_file(f) or ""
        cmds: list[_Cmd] = [c for _, pipe in pipes for c in pipe]
        said: str | None = _doc_sub(top, [c for insub, p in pipes if insub for c in p])
        # $'x\ny' and PowerShell's "x`ny": _Lexer drops the escape and keeps the n
        odd: bool = bool(re.search(r"\$'[^']*\\", text)) or (ps and "`" in text)
        plain: bool = all(_text_only(c.argv, win) for c in cmds)
        runner: bool = any(_runs_code(c.argv, win) for c in cmds)
        harmless: bool = False
        if lx.docs and not (depth or live or subs or ODD_WORD.search(lx.shown())):
            own, notes = _writes(cmds, win, self.cwd)
            harmless = not own and all(_harmless(c, notes) for c in cmds)
        # a plain cd is followed only where every command of the line runs in this
        # shell, once: no ( ), &, if, loop or function
        follow: bool = not (depth or win) and all(
            set(p[0].ops) <= {";", "&&", "||"}
            and not any(w in RESERVED for c in p for w in c.words[:1])
            for insub, p in pipes if not insub
        )
        moved: bool = False  # a cd came before
        maybe: bool = False  # it has run only if the && chain got here (x && cd d && y)
        for insub, pipe in pipes:
            op: str = "".join(pipe[0].ops[:1])
            if (moved and insub) or (maybe and op != "&&"):  # a $( ) may run before it
                self.cwd, maybe = "", False
            runs: list[bool] = [_runs_code(c.argv, win) for c in pipe]
            py: list[bool] = [_is_py(_name(c.argv[0], win), win) if c.argv else False
                              for c in pipe]
            # from k on: something runs code / writes a file (one pass, not per k)
            runs_on: list[bool] = runs[:]
            writes_on: list[bool] = [c.writes for c in pipe]
            for k in range(len(pipe) - 2, -1, -1):
                runs_on[k] = runs_on[k] or runs_on[k + 1]
                writes_on[k] = writes_on[k] or writes_on[k + 1]
            fed: list[int] = [k for k in range(1, len(pipe)) if runs[k]]
            for k, c in enumerate(pipe):
                here: str = self.cwd
                pre: list[str] = c.words[:len(c.words) - len(c.argv)]
                self.fed = any(_name(w, win) in ("xargs", "parallel") for w in pre)
                if any(AWAY.match(w) for w in pre):
                    self.cwd, self.chdir = "", True
                if any(w.startswith("GIT_") and "=" in w for w in pre):
                    self.unsure = True  # another index, folder or config for git
                for f in [*c.targets, *_written(c.argv, win)]:
                    self.ledger = self.ledger or self._guarded(f)
                wl, opaque = _wrapper_lines(c.words, win)
                self.deny = self.deny or opaque
                for ln in wl:
                    self.line(ln, depth + 1)
                self.texts = None if odd else (c.bodies, said)
                self._simple(c.argv, depth, win)
                nets, capped = _net(c.words, c.argv, win)
                if capped:
                    self.unread = self.unread or (
                        "over 20 command words after a wrapper option it lacks"
                    )
                for net in nets:
                    self._cmd(net, depth, win)
                if c.bodies and not harmless and (
                    live or runs_on[k] or (insub and runner)
                    or (not plain and writes_on[k])
                ):
                    for b in c.bodies:
                        self._code(b, depth, py[k])
                self._ran(c, win)
                self.cwd = here
                # the top level comes first, so a cd in a $( ) leaves it alone
                if c.argv and _name(c.argv[0], win) in CD_WORDS:
                    sure: bool = follow and not insub and len(pipe) == 1 and op != "||"
                    self.cwd = _cd_to(c.words, here) if sure else ""
                    # a folder not there yet (mkdir -p d && cd d): only the rest of an
                    # && chain runs in it for sure, as after x && cd d (D-543)
                    new: bool = bool(self.cwd) and not os.path.isdir(self.cwd)
                    moved, maybe, self.chdir = True, op == "&&" or new, True
            if fed:  # piped into a shell or Python: what comes before is code
                # each word, and each command's arguments as one line (crit1 m2)
                lines: list[str] = [
                    ln for c in pipe[:fed[-1]] for ln in [*c.argv, " ".join(c.argv[1:])]
                ]
                self._code("\n".join(lines), depth, any(py[f] for f in fed))
        self.cwd, self.fed, self.chdir = outer

    def _code(self, text: str, depth: int, py: bool) -> None:
        """`text` is run by a shell or (py) by Python. Unreadable as a whole, it is
        judged line by line (a delete on a readable line still denies); a line that
        does not read makes the command ask (crit1 B2: bash may run a delete whose
        quote spans lines before it hits the syntax error). D-545: when the only fault
        is a quote left open to the end (prose: it's), bash runs every command before
        that quote and none after it, so the text with the quote closed at its end is
        judged too, and then no line asks for not reading. Python need not read.
        Ceiling (D-270, DB-100 m2): a body PowerShell reads is read only with bash
        quoting, so a PowerShell body bash cannot read asks the lead (agents:
        denied)."""
        if PYDEL.search(text):
            self.deny = True
            return
        for ln in _py_starts(text) if py else []:
            try:
                self.line(ln, depth + 1)
            except _TooDeep:
                raise
            except _Unreadable as e:  # agent.run("it's done") is no command
                if re.search(BIG_DEL, ln, re.A):
                    self.unread = self.unread or str(e)
        try:
            self.line(text, depth + 1, live=True)
        except _TooDeep:
            raise
        except _Unreadable as err:
            read: bool = not py and str(err) == OPEN_QUOTE and self._closed(text, depth)
            for ln in [] if py else text.split("\n"):
                try:
                    self.line(ln, depth + 1, live=True)
                except _TooDeep:
                    raise
                except _Unreadable as e:
                    self.unread = self.unread or ("" if read else str(e))

    def _closed(self, text: str, depth: int) -> bool:
        """`text` reads with a ' or " added at its end (D-545); it is judged so."""
        for q in ("'", '"'):
            try:
                self.line(text + q, depth + 1, live=True)
                return True
            except _TooDeep:
                raise
            except _Unreadable:
                continue
        return False

    def _guarded(self, f: str) -> str:
        """guarded_file of a file the shell writes in self.cwd (DB-244): a relative
        literal `f` is joined to that folder (links resolved too). Where a cd or an
        away word (env -C, sudo -D), on this line or one around it, left the folder
        unknown although the line's own was known, a relative literal `f` whose name
        is one only rk writes counts as that file (fails closed, as _patch_deny); a
        nested line without one (bash -c, eval) runs in the line's own folder (D-543,
        crit1 R1). ponytail: ssh's remote folder is judged as that local one."""
        what: str | None = guarded_file(f)
        if what or _absolute(f) or SHELL_WORD.search(f):
            return what or ""
        if self.base and self.chdir and not self.cwd:
            name: str = ntpath.basename(f)
            what = guarded_file(f"pm/{name}") or guarded_file(f"pm/stages/s/{name}")
            return what or ""
        at: str = self.cwd or self.base
        if at:
            p: str = os.path.join(at, f)
            what = guarded_file(p) or guarded_file(os.path.realpath(p))
        return what or ""

    def _cmd(self, words: list[str], depth: int, win: bool) -> None:
        """A simple command from its words: the lines its wrappers run (DB-166), then
        its argv."""
        lines, opaque = _wrapper_lines(words, win)
        self.deny = self.deny or opaque
        for ln in lines:
            self.line(ln, depth + 1)
        self._simple(_argv(words, win), depth, win)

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
            self._git(args, depth, self.cwd)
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
            if self.fed or not _dry_run(args, RSYNC_FLAGS):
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
            self._pkg(names[0], args, depth, win)
        elif names[0] == "uvx":  # uvx / uv run / uv tool run|uvx <cmd> (DB-201)
            self._run_from(args, frozenset(), depth, win)
        elif names[0] == "uv":  # uv tool takes options before run (crit8 m1)
            for k in _pkg_verbs(args, frozenset()):
                self._spend(len(args) - k)
                if args[k] == "run":
                    self._run_from(args[k + 1:], frozenset(), depth, win)
                elif args[k] == "tool":
                    for j in _pkg_verbs(args[k + 1:], frozenset()):
                        if args[k + 1 + j] in ("run", "uvx"):
                            self._run_from(args[k + 2 + j:], frozenset(), depth, win)
        # I2 (T-303, arch2-r1): rk or its script file (rk with .py), or a Python /
        # uv / uvx running that file, rk or a module ending .rk (-m
        # research_kit.scripts.rk; crit5 m2), with teardown and --run (or --ru, a
        # prefix argparse takes) removes worktrees and branches
        if (
            (os.path.splitext(names[0]) in (("rk", ""), ("rk", ".py")) or (
                (_is_py(names[0], win) or names[0] in ("uv", "uvx"))
                and any(
                    os.path.splitext(n) == ("rk", ".py") or n.rsplit(".", 1)[-1] == "rk"
                    for n in names
                )
            ))
            and "teardown" in args
            and any(len(a) > 3 and "--run".startswith(a) for a in args)
        ):
            self.asks.append(TEARDOWN_ASK)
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

    def _pkg(self, tool: str, args: list[str], depth: int, win: bool) -> None:
        """npx / bunx / pnpx and npm / pnpm / yarn / bun with arguments `args`
        (DB-166): the line of -c / --call / --shell-mode, joined with the words after
        it (pnpm runs them in a shell), a rimraf they run as a bin (exec|dlx|x, yarn /
        pnpm / bun <bin> and run <bin>), the command exec (npm x too: F6) runs and the
        line bun exec runs, also after global options (pnpm -C d run: F7), the words
        _pkg_verbs gives read as the verb (pnpm -w, npm --loglevel silent: DB-196), and
        node code of bun -e / --eval / -p and yarn node (DB-200)."""
        names: list[str] = [_name(w, win) for w in args]
        for j, a in enumerate(args):
            if a in ("-c", "--call", "--shell-mode") and j + 1 < len(args):
                self.line(args[j + 1], depth + 1)
                self.line(" ".join(args[j + 1:]), depth + 1)
            elif a.startswith("--call="):
                self.line(a[7:], depth + 1)
        if tool in PKG_RUN:
            self.deny = self.deny or any(n.split("@")[0] == "rimraf" for n in names)
            return
        if tool == "bun":  # bun runs node code from its command line, as node does
            self.deny = self.deny or any(re.search(NODE_DEL, a, re.A) for a in args)
        sure: frozenset[str] = PKG_SURE[tool]
        flags: frozenset[str] = PKG_FLAGS[tool]
        for k in _pkg_verbs(args, sure, True, flags):  # npm -- exec rm x (crit8 m2)
            self._spend(len(args) - k)
            verb: str = names[k]
            if tool == "yarn" and verb == "workspace":  # yarn workspace <name> ...
                self._pkg(tool, args[k + 2:], depth, win)
            elif tool == "yarn" and verb == "node":  # yarn node -e '...'
                self._simple(args[k:], depth, win)
            elif verb in ("exec", "dlx", "x"):
                self.deny = self.deny or any(
                    n.split("@")[0] == "rimraf" for n in names[k + 1:]
                )
                if tool == "bun" and verb == "exec":  # after a leading -- (crit5 m1)
                    start: int = k + 1 + (args[k + 1:k + 2] == ["--"])
                    self.line(" ".join(args[start:]), depth + 1)
                elif verb == "exec" or (tool == "npm" and verb == "x"):
                    self._run_from(args[k + 1:], sure, depth, win)
            elif tool != "npm":  # yarn / pnpm / bun <bin> and run <bin> (T-267 m2)
                bins: list[str] = [verb] if verb != "run" else [
                    names[k + 1 + s] for s in _pkg_verbs(args[k + 1:], sure, True)
                ]
                self.deny = self.deny or any(b.split("@")[0] == "rimraf" for b in bins)

    def _run_from(
        self, args: list[str], sure: frozenset[str], depth: int, win: bool
    ) -> None:
        """The command npm exec, uv run, uvx, ... runs from `args`, read from each word
        that may be its first (_pkg_verbs: DB-196, DB-201)."""
        for s in _pkg_verbs(args, sure, True):
            self._spend(len(args) - s)
            self._cmd(args[s:], depth, win)

    def _spend(self, n: int) -> None:
        """Count n words of a package-runner reading in the work budget, as _Lexer
        counts characters: an option list read many ways (_pkg_verbs) must not outrun
        the hook's timeout."""
        self.work[0] += n
        if self.work[0] > WORK:
            raise _TooDeep(f"over {WORK} characters to scan")

    def _find(self, args: list[str], depth: int, win: bool) -> None:
        if "-delete" in args:
            self.deny = True
        seg: list[str] | None = None  # the command of an -exec, up to ; or +
        for a in [*args, ";"]:
            if seg is not None and a in (";", "+", *FIND_EXEC):
                self._cmd(seg, depth, win)
                seg = None
            if a in FIND_EXEC:
                seg = []
            elif seg is not None:
                seg.append(a)

    def _git(
        self, args: list[str], depth: int, cwd: str, whole: bool = True
    ) -> None:
        """git with the arguments `args`; `whole`: git gets no other words (it adds some
        to an alias)."""
        vals, rest, cwd = _git_split(args, cwd)
        if any(not k.startswith(GIT_KEYS) for k, _ in vals) or any(
            w[:1] == "-" and w not in GIT_FLAGS for w in args[:len(args) - len(rest)]
        ):
            self.unsure = True
        for key, v in vals:  # only aliases and command-valued keys run (blind1 F6)
            if key.startswith("alias.") and not v.startswith("!"):
                try:  # a git subcommand line (crit1 m2)
                    self._git(shlex.split(v), depth + 1, cwd, whole=False)
                except ValueError as e:
                    raise _Unreadable(str(e).lower()) from None
            elif key.startswith(("alias.", "pager.")) or key.endswith(GIT_CMD_KEYS):
                self.line(v.lstrip("!"), depth + 1)
        sub: str = rest[0] if rest else ""
        more: list[str] = rest[1:]
        if whole and not self.fed and _git_shows(sub, more):
            return
        if sub in ("rm", "clean") or (sub == "worktree" and more[:1] == ["prune"]):
            self.deny = True
        elif sub == "reset" and any(
            len(w) > 2 and "--hard".startswith(w) for w in more  # git takes --ha
        ):
            to: str = _operands(more)
            self.loses = True
            self.asks.append(
                "drops the uncommitted changes to tracked files for good (resets to "
                f"{'HEAD' if to == '?' else to}); keeps untracked files and the "
                "commits (git reflog)"
            )
        elif sub in ("checkout", "restore", "switch"):
            over, settle = _overwritten(sub, more, cwd, self.fed)
            self.switched = self.switched or not (over or sub == "restore")
            if over is not None and _would_lose(over, cwd, settle):
                what: str = " ".join(over).replace(SUB, "...") or "every tracked file"
                self.loses = True
                self.asks.append(
                    f"overwrites the uncommitted changes in {what} for good; keeps the "
                    "commits"
                )
        elif sub == "stash" and more[:1] == ["clear"]:
            self.loses = True
            self.asks.append("drops every stash for good; keeps the working tree")
        elif sub == "stash" and more[:1] == ["drop"]:
            st: str = _operands(more[1:])
            st = "stash@{0}" if st == "?" else st
            self.loses = True
            self.asks.append(
                f"drops {st} for good; keeps the working tree and the other stashes"
            )
        elif sub == "worktree" and more[:1] == ["remove"]:
            self.waste = True
            if any(_flag(w, "f", "--force") for w in more):
                self.deny = True
            else:
                self.asks.append(_worktree_ask(_operands(more[1:])))
        elif sub == "branch" and any(_flag(w, "dD", "--delete") for w in more):
            self.waste = True
            if any(_flag(w, "Df", "--force") for w in more):
                self.deny = True
            else:
                self.asks.append(
                    f"deletes branch {_operands(more)} (git refuses if it is not "
                    "merged); keeps the files and the commits on other branches"
                )
        elif sub == "branch" and any(_flag(w, "mM", "--move") for w in more):
            self.switched = True  # the branch may have another name now
        elif sub == "add":
            specs: tuple[list[str], bool] | None = _add_paths(more)
            if specs is None or self.fed or not cwd:
                self.unsure = True
            elif specs[0]:
                self.added.append((cwd, *specs))
        elif sub == "commit":
            with contextlib.suppress(Exception):  # a hint never makes a commit ask
                self._task(more, cwd)
            if not self.unsure:
                self._commit(more, cwd)

    def _ran(self, c: _Cmd, win: bool) -> None:
        """What command `c` of the line means for a later git commit on it (_commit):
        an rk command may have written the ledger; one that may have changed another
        file, or the index, makes that commit unknown."""
        name: str = _name(c.argv[0], win) if c.argv else ""
        if name == "rk" and c.argv[1:2] and c.argv[1] in RK_LEDGER and (
            c.argv[1:3] != ["add", "stage"]  # it may write the stage's folder
        ):
            self.logged = True
            self.taken.discard(LEDGER_FILE)
        elif not (_text_only(c.argv, win) or name in CD_WORDS or name in QUIET):
            self.unsure = True
        elif name == "git" and any(_long(w, ("--output",)) for w in c.argv[1:]):
            self.unsure = True  # git diff --output=<file>
        elif name == "export" and any(
            w.startswith("GIT_") or SHELL_WORD.search(w.split("=", 1)[0])
            for w in c.argv[1:]
        ):
            self.unsure = True
        for f in [*c.targets, *_written(c.argv, win)]:
            if f.isdigit() or f == "-" or f.startswith("/dev/"):
                continue  # >&2, >&-, >/dev/null
            if not _absolute(f) or SHELL_WORD.search(f) or not _in_temp(f) or (
                not self.cwd or _inside(f, self.cwd)
            ):
                self.unsure = True

    def _place(self, cwd: str) -> tuple[str, str] | None:
        """(the top folder of the git repo at `cwd`, its file HEAD), asked once a line;
        None while a merge, cherry-pick, revert, rebase or am is unfinished, and where
        git cannot tell."""
        if cwd not in self.places:
            self.by = self.by or time.monotonic() + COMMIT_TIME
            rc, out = _git_out(cwd, ["rev-parse", "--show-toplevel", *(
                w for name in ("HEAD", *GIT_BUSY) for w in ("--git-path", name)
            )], self.by)
            top, *files = out.splitlines() or [""]
            head, *busy = [os.path.join(cwd, p) for p in files] or [""]
            known: bool = rc == 0 and not any(os.path.exists(p) for p in busy)
            self.places[cwd] = (top, head) if known else None
        return self.places[cwd]

    def _task(self, words: list[str], cwd: str) -> None:
        """`git commit <words>` in `cwd`: sets `untold` when it names no task: no id in
        the first line of its message, no Task: line, no branch t/T-n. No opinion where
        the line does not show the message, on an amend, in a repo without a ledger,
        and where _place has none."""
        got: _CommitWords | None = _commit_paths(words)
        if got is None or not cwd or self.fed or self.texts is None:
            return
        text: str = _commit_text(got[3], *self.texts)
        first: str = next((ln for ln in text.split("\n") if ln.strip()), "")
        if not first or re.search(rf"(?<![A-Za-z0-9-]){TASK_ID}", first):
            return
        from research_kit.scripts import trail  # for TASK_LINE, which has no copy here

        if re.search(trail.TASK_LINE, text, re.M):
            return
        place: tuple[str, str] | None = None if self.switched else self._place(cwd)
        if place is None or _ledger_root(place[0]) is None:
            return
        try:
            head: str = Path(place[1]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        # .invalid: a repo whose branches are not in files (reftable) hides them so
        self.untold = self.untold or not re.match(
            rf"ref: refs/heads/(\.invalid$|t/{TASK_ID})", head, re.M
        )

    def _commit(self, words: list[str], cwd: str) -> None:
        """`git commit <words>` in `cwd`: sets `alone` when it would hold the ledger and
        nothing else, counting what is staged, what -a or its paths take, and what
        git adds before it on the line stage. No opinion on an amend, on a commit that
        takes the ledger out of git, while a merge, cherry-pick, revert, rebase or am
        is unfinished, and where git cannot tell."""
        got: _CommitWords | None = _commit_paths(words)
        self.unsure = True  # until its files are known
        if got is None or not cwd or self.fed:
            return
        every, include, paths, _ = got
        if any(SHELL_WORD.search(p) for p in paths):
            return
        place: tuple[str, str] | None = self._place(cwd)
        if place is None or not os.path.isfile(os.path.join(place[0], LEDGER_FILE)):
            return
        tree: dict[str, str] | None = _changes(cwd, [":/"], self.by)
        if tree is None:  # a slow git: not asked again for each git add
            return
        added: set[str] = set()
        for at, specs, new in self.added:
            more: set[str] | None = self._takes(at, specs, new)
            if more is None:
                return
            added |= more
        files: set[str] = {n for n, xy in tree.items() if xy[0] != " "} | added
        whole: set[str] = set(added)  # taken as they are in the working tree
        if every or paths:
            named: set[str] | None = self._takes(cwd, paths or [":/"], False)
            now: dict[str, str] | None = _changes(
                cwd, paths or [":/"], self.by, bool(paths)
            )
            if named is None or now is None:
                return
            if paths and not include:  # the paths alone, staged or not
                files &= set(now)
            files |= named
            whole |= named
        files -= self.taken
        self.taken |= files
        # a file staged and changed again still has a change for a later commit
        self.unsure = any(tree.get(n, "  ")[1] != " " for n in files - whole)
        if files == {LEDGER_FILE} and tree.get(LEDGER_FILE, "")[:1] != "D":
            self.alone = True

    def _takes(self, cwd: str, paths: list[str], new: bool) -> set[str] | None:
        """The files whose changes git takes from the working tree for `paths` in
        `cwd` (`new`: untracked ones too), with the ledger an rk command of the line
        writes; None when git cannot tell."""
        got: dict[str, str] | None = _changes(cwd, paths, self.by, new)
        if got is None:
            return None
        out: set[str] = {n for n, xy in got.items() if xy[1] != " "}
        if self.logged and LEDGER_FILE not in out:
            rc, ls = _git_out(
                cwd, ["ls-files", "--full-name", "-z", "--", *paths], self.by
            )
            if rc != 0:
                return None
            out |= {LEDGER_FILE} & set(ls.split("\0"))
        return out


def _changes(
    cwd: str, paths: list[str], by: float, new: bool = False
) -> dict[str, str] | None:
    """git status of `paths` in `cwd`: file name from the repo's top -> its two-letter
    code (`new`: untracked files too; a submodule by its commit, whatever the config
    ignores); None when git cannot tell (_git_out: 2 s, and not past `by`)."""
    rc, out = _git_out(cwd, [
        "status", "--porcelain", "-z", "--no-renames", "--ignore-submodules=dirty",
        f"--untracked-files={'all' if new else 'no'}", "--", *paths,
    ], by)
    return {e[3:]: e[:2] for e in out.split("\0") if e} if rc == 0 else None


_CommitWords = tuple[bool, bool, list[str], list[tuple[str, str]]]


def _commit_paths(words: list[str]) -> _CommitWords | None:
    """(-a, -i, the paths, the options that have a value: a letter or --name, value) of
    `git commit <words>`; None with an option that is not known (COMMIT_FLAGS,
    COMMIT_VALUE)."""
    every: bool = False
    include: bool = False
    ops: list[str] = []
    vals: list[tuple[str, str]] = []
    own: bool  # the option's value is in its own word
    i: int = 0
    while i < len(words):
        w: str = words[i]
        i += 1
        if w == "--":
            ops += words[i:]
            break
        if w[:2] == "--":
            if not _long(w, COMMIT_FLAGS + COMMIT_VALUE):
                return None
            every = every or _long(w, ("--all",))
            include = include or _long(w, ("--include",))
            if _long(w, COMMIT_VALUE):
                name, own, value = w.partition("=")[0], "=" in w, w.partition("=")[2]
                vals.append((name, value if own else "".join(words[i:i + 1])))
                i += 0 if own else 1
        elif w[:1] == "-" and w != "-":
            for j in range(1, len(w)):
                if w[j] not in "aioqvsnemFCctSu":
                    return None
                every = every or w[j] == "a"
                include = include or w[j] == "i"
                if w[j] in "mFCctSu":  # its value: the rest, else (not -S, -u) the next
                    own = bool(w[j + 1:]) or w[j] in "Su"
                    vals.append((w[j], w[j + 1:] if own else "".join(words[i:i + 1])))
                    i += 0 if own else 1
                    break
        else:
            ops.append(w)
    return every, include, ops, vals


def _commit_text(
    vals: list[tuple[str, str]], bodies: list[str], said: str | None
) -> str:
    """The message that the options `vals` of a git commit (_commit_paths) give, its
    trailers last: -m, and -F with the one heredoc of `bodies`; `said`: _doc_sub. ""
    when the line does not show it: an editor, a file, another commit's message, a
    word the shell still changes. ponytail: a $ in single quotes counts as one."""
    text: list[str] = []
    ends: list[str] = []
    for name, value in vals:
        if name == "m" or _long(name, ("--message", "--trailer")):
            if "$" in value or (said is None and SUB in value):
                return ""
            value = value.replace(SUB, said or "")
            if name != "m" and _long(name, ("--trailer",)):  # git takes Task=T-7 too
                ends.append(value.replace("=", ":", 1))
            else:
                text.append(value)
        elif name == "F" or _long(name, ("--file",)):
            body: str | None = _doc_text(bodies[0]) if len(bodies) == 1 else None
            if body is None:
                return ""
            text.append(body)
        elif _long(name, ("--fixup", "--squash")):  # they take a -m beside them
            return ""
    return "\n\n".join([*text, *ends]) if text else ""


def _doc_text(body: str) -> str | None:
    """A heredoc or here-string as its command gets it; None when the shell may change
    it first (an unquoted end word, <<-)."""
    if isinstance(body, _Raw) or not re.search(rf"[$`\\\t{SUB}]", body):
        return body
    return None


def _doc_sub(top: str, inner: list[_Cmd]) -> str | None:
    """What the one $( ) of the line `top` gives, `inner` its commands, when it only
    shows a heredoc: git commit -m "$(cat <<'EOF' ...)". ponytail: None with a second
    $( ), backtick or ${ } on the line, since a SUB does not say which one it is."""
    if top.count(SUB) != 1 or len(inner) != 1 or inner[0].words != ["cat"] or (
        inner[0].reads or inner[0].targets or len(inner[0].bodies) != 1
    ):
        return None
    return _doc_text(inner[0].bodies[0])


def _add_paths(words: list[str]) -> tuple[list[str], bool] | None:
    """(the paths, whether untracked files count) of `git add <words>`; no path: it
    adds nothing. None with an option that is not known (ADD_FLAGS) and for a path the
    shell still changes."""
    ops: list[str] = []
    whole: bool = False
    new: bool = True
    for k, w in enumerate(words):
        if w == "--":
            ops += words[k + 1:]
            break
        if w[:2] == "--":
            if not _long(w, ADD_FLAGS):
                return None
            if _long(w, ("--all", "--no-ignore-removal")):
                whole = True
            elif _long(w, ("--update",)):
                whole, new = True, False
        elif w[:1] == "-" and w != "-":
            if any(ch not in "Auv" for ch in w[1:]):
                return None
            whole = whole or "A" in w or "u" in w
            new = new and "u" not in w
        else:
            ops.append(w)
    if any(SHELL_WORD.search(p) for p in ops):
        return None
    return ops or ([":/"] if whole else []), new


def _worktree_ask(target: str) -> str:
    """The ask text of `git worktree remove <target>` (also opencode's Code Mode
    opencode_worktree_remove)."""
    return (
        f"removes worktree {target} and the ignored files in it (git refuses if it "
        "has changed or untracked files); keeps files outside it"
    )


def _git_out(cwd: str, args: list[str], by: float = 0.0) -> tuple[int, str]:
    """_run of a reading git command in `cwd`, at most 2 s and, with `by` (a
    time.monotonic()), not past it: (124, '') then; it takes no lock a git of
    the user may wait for and starts no core.fsmonitor program (the line is not
    approved yet). ponytail: git status still runs a filter.<x>.clean the repo's config
    names, for a file whose time stamp changed. A slow git is not a hung rk."""
    hung: bool = _HUNG[0]
    left: float = min(2.0, by - time.monotonic()) if by else 2.0
    if left <= 0:
        return 124, ""
    got: tuple[int, str] = _run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", cwd, *args],
        "/", merge=False, timeout=left,
    )
    _HUNG[0] = hung
    return got


def _would_lose(paths: list[str], cwd: str, settle: bool = False) -> bool:
    """A tracked file in `paths` (none, or one the shell still changes: in the whole
    tree) has uncommitted changes, or git cannot tell: the folder is unknown, git
    fails or takes over 2 s (DB-260). `settle` (--ours / --theirs, C9): the files
    come from the index, so an unmerged file (settled) and one changed only in the
    index lose nothing; any other change does (DB-262)."""
    if not cwd:
        return True
    if any(SHELL_WORD.search(p) for p in paths):
        paths = []
    rc, out = _git_out(
        cwd, ["status", "--porcelain", "-z", "--untracked-files=no", "--", *paths]
    )
    gone: list[str] = [
        e for e in out.split("\0")
        if e and not (settle and (e[:2] in UNMERGED or e[1:2] == " "))
    ]
    if rc != 0 or any(e[:2] not in (" D", "D ") for e in gone):
        return True
    if not gone:
        return False
    # a deleted file comes back and nothing is lost, unless its place is taken
    rc, top = _git_out(cwd, ["rev-parse", "--show-toplevel"])
    return rc != 0 or any(_taken(top.rstrip("\n"), e[3:]) for e in gone)


def _taken(top: str, name: str) -> bool:
    """git deletes something to bring the file `name` of the repo `top` back: what is
    on disk there (the file git rm --cached left, a folder with all in it), or a file
    or link where one of its folders was."""
    at: str = top
    for part in name.split("/"):
        at = os.path.join(at, part)
        if not os.path.lexists(at):
            return False
        if os.path.islink(at) or not os.path.isdir(at):
            return True
    return True


def _cd_to(words: list[str], cwd: str) -> str:
    """The folder a plain `cd <word>` in `cwd` leads to: one literal word, ~ or ~/...
    read as $HOME; it may not exist yet (the caller treats that as a cd that may fail,
    D-543). "" (unknown) for any other `words`, or from an unknown `cwd` unless the
    word is absolute. `..` is cut from the text, as cd does it. ponytail: a quoted "~"
    reads as $HOME too (the words come unquoted)."""
    to: str = words[1] if len(words) == 2 and words[0] == "cd" else ""
    if to == "~" or to.startswith("~/"):
        to = os.path.expanduser(to)
    if to[:1] in ("", "-") or SHELL_WORD.search(to) or not (cwd or _absolute(to)):
        return ""
    return os.path.normpath(os.path.join(cwd, to))


def _overwritten(
    sub: str, words: list[str], cwd: str, fed: bool
) -> tuple[list[str] | None, bool]:
    """The paths whose files `git <sub> <words>` (checkout, restore or switch, in
    `cwd`) overwrites: [] for every tracked file, None for no file (it switches or
    creates a branch, changes the index only); and whether it settles a conflict
    (--ours / --theirs: see _would_lose). `fed`: xargs adds words, so the paths are
    unknown: every file."""
    opts: list[str] = []  # each short option on its own, a long one without =value
    ops: list[str] = []
    after: list[str] | None = None  # the words after --
    i: int = 0
    while i < len(words) and after is None:
        w: str = words[i]
        i += 1
        if w == "--":
            after = words[i:]
        elif w[:2] == "--":
            opts.append(w.split("=", 1)[0])
            i += 1 if w in GIT_OVER_LONG else 0
        elif w[:1] == "-" and w != "-":
            for j in range(1, len(w)):
                opts.append("-" + w[j])
                if w[j] in GIT_OVER_SHORT:  # its value: the rest, else the next word
                    i += 0 if w[j + 1:] else 1
                    break
        else:
            ops.append(w)

    def has(*names: str) -> bool:
        return any(o in names or _long(o, names) for o in opts)

    force: bool = has("-f", "--force")
    settle: bool = has("-2", "-3", "--ours", "--theirs")  # C9, DB-262
    if sub == "switch":
        return ([] if force or has("--discard-changes") else None), False
    if sub == "restore":
        if has("-S", "--staged") and not has("-W", "--worktree"):
            return None, settle
        paths: list[str] = ops + (after or [])
    elif after is not None:  # what stands before -- is a commit
        paths = after
    else:  # git checkout <commit> <path>...: from the second word on always paths
        paths = ops if ops and _is_path(ops[0], cwd) else ops[1:]
    if fed or has("--pathspec-from-file") or (force and not paths):
        return [], settle
    return paths or None, settle


def _is_path(word: str, cwd: str) -> bool:
    """The first operand of a git checkout without -- is a path: from its text alone
    (PATH_WORD, find's {}), or it exists in `cwd` (known), itself or a file where one
    of its folders was, and names no commit (git switches to a branch docs although a
    folder docs exists)."""
    if word == "{}" or PATH_WORD.search(word):
        return True
    return bool(cwd) and _taken(cwd, word) and bool(
        _git_out(cwd, ["rev-parse", "-q", "--verify", word + "^{commit}"])[0]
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


def _reads(w: list[str], team: bool = False) -> bool:
    """The words `w` of a simple command (quotes removed) only read: a READERS
    command, git diff / log / show without --output or a prefix git takes for it
    (D-265), sed -n with a print-only script, bash -n / sh -n with no other option,
    find with FIND_READ words, rg / diff / shellcheck with READ_OPTS options only;
    for the teammate rule (`team`) also TEAM_FIND and TEAM_LONGS (DB-196)."""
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
        known: frozenset[str] = FIND_READ | TEAM_FIND if team else FIND_READ
        return all(
            a[:1] != "-" or a in known or bool(re.fullmatch(r"-\d+[A-Za-z]?", a))
            for a in w[1:]
        )
    if n not in READ_OPTS:
        return False
    flags, vals, longs = READ_OPTS[n]
    longs = longs | TEAM_LONGS[n] if team else longs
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
    heredoc, $( ), backtick, $'', ${ } but ${name}, process substitution) whose every
    simple command _reads, with no redirection that writes but >/dev/null (also 2>,
    &>) and >&1, >&2 (also 2>&1). No expansion may be left, unless every command
    word is a READERS name as typed (DB-167: none of their options runs or writes,
    so $name, a glob or a brace in their words is harmless; for rg or diff a
    variable could become --pre=...), and every $ is a plain one (_plain_vars: no
    $[ ] or other form that evaluates a value, whose subscript runs $( ): crit5
    B1); { and } of a group are no command."""
    line: str = re.sub(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", "$V", cmd)  # ${name}: $name
    # $'..' needs no test of its own (DB-200: grep 'a$' was refused): outside '..' a
    # line with any other command than READERS fails _expands below, and the words of
    # READERS commands may hold anything
    if (
        len(cmd) > CAP or "--output" in cmd
        or any(t in line for t in ("\n", "<<", "$(", "`", "${", "$["))
    ):
        return False
    try:
        top, subs = _Lexer(line, False, [0]).run()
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
    cmds: list[list[str]] = [
        c.words[1:] if c.words[:1] == ["{"] else c.words
        for pipe in _pipelines(toks, []) for c in pipe
    ]
    cmds = [w for w in cmds if w not in ([], ["}"])]
    plain: bool = all(w[0] in READERS for w in cmds) and _plain_vars(cmd)
    if not plain and _expands(line):
        return False
    return not subs and all(_reads(w) for w in cmds)


def _ps_del(skel: str) -> bool:
    """The PowerShell regexes, on a lexed skeleton: quoted separators are hidden there,
    so `git commit -m "fix; rm x"` is text (crit1 m1). A quoted comma or = starts no
    command either ("Add cp, rm and mv"), nor does the = of a bash test
    ([ "$a" = rm ]); any other = may be PowerShell's: $x = rm f deletes."""
    bare: str = PS_QUOTED.sub(lambda m: re.sub("[,=]", "_", m.group()), skel)
    bare = PS_TEST.sub(" _ ", bare)
    return (
        any(_hit(p, bare) for p in PS_DEL)
        or any(_hit(a, skel) and _hit(b, skel) for a, b in PS_PAIRS)
        or (_hit(PS_WRAP, skel) and _hit(PS_WORD, skel))
    )


def verdict(
    cmd: str, powershell: bool = False, ledger: bool = True, cwd: str = ""
) -> tuple[str, str]:
    """("deny", "") for a delete; with `ledger`, ("ledger", what guarded_file says)
    for a write to a file only rk writes; ("commit", COMMIT_DENY) for a git commit that
    would hold only the ledger; ("ask", one-line reason) for a worktree or
    branch removal git guards (A2), a git reset --hard or stash drop / clear
    (DB-135), a git checkout / restore / switch that overwrites changes (DB-260);
    ("unread", reason) for a command the guard cannot read; ("hint", COMMIT_HINT) for a
    git commit that names no task: it passes; else ("", ""). `cwd`: the
    folder the command runs in, "" = unknown. The PowerShell rules and the py launcher
    apply to the PowerShell tool and on Windows only."""
    kind, why, _, _ = _verdict(cmd, powershell, ledger, cwd)
    return kind, why


def _verdict(
    cmd: str, powershell: bool, ledger: bool, cwd: str = ""
) -> tuple[str, str, bool, bool]:
    """verdict, whether an ask removes a worktree or branch (_Judge.waste) and
    whether one can lose work (_Judge.loses)."""
    win: bool = powershell or WINDOWS
    judge: _Judge = _Judge(win, cwd)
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
        return "deny", "", False, False
    if ledger and judge.ledger:
        return "ledger", judge.ledger, False, False
    if judge.alone:
        return "commit", COMMIT_DENY, False, False
    if why:
        return (
            "unread", f"The research-kit delete guard cannot read this ({why})", False,
            False,
        )
    if judge.asks:
        return (
            "ask", "; ".join(dict.fromkeys(judge.asks)) + ".", judge.waste, judge.loses
        )
    if judge.untold:
        return "hint", COMMIT_HINT, False, False
    return "", "", False, False


def deletes(cmd: str, powershell: bool = False) -> bool:
    return verdict(cmd, powershell)[0] == "deny"


# ---- teammate command rule (M: D-286, D-291 to D-294, arch1-r6 I8) ------------
# A subagent's Bash line in a repo with a ledger, where the delete, ledger and waste
# rules have no opinion: a line that only reads (classes A, B) or writes only under a
# temp folder (class C), and one test run, rk command or temp-folder script (D-292),
# alone or piped into read-only filters (TEAM_FILTERS, D-546), get no decision: the
# normal permission check (D-309, the hooks never allow); every other line is denied
# with the part that broke the rule and the way out (_team_text: rk run, the lead).
# "sandbox": "off" in the main checkout's pm/config.json ends this rule and no other
# (D-692, _sandbox_off).
# The PowerShell tool stays outside (D-293). The proof holds for bash and zsh (the
# Bash tool may run either). Ceilings: a command found through a relative PATH entry
# (., bin) after cd; config the line does not show in the session repo (git textconv,
# diff.external, fsmonitor: git runs only there, round 2 F2 / B1), RIPGREP_CONFIG_PATH;
# shell options the user set (zsh GLOB_SUBST makes a plain $v a pattern); a link or
# hard link into the repo made outside this rule (cp copies no link, ln is not here).
# the refusal's fixed tail; _team_text puts the failing part before it (D-546)
TEAM_DENY: str = (  # D-573: rk run for any line, with or without a task worktree
    "Any line, reads included, also runs sandboxed (macOS, Linux): "
    "rk run -- sh -c '<line>' outside a task worktree writes only to temp folders, "
    "rk run -C <your task worktree> -- sh -c '<line>' in that worktree too. "
    "Network: a temp-folder script as one plain line (the lead reads it first), never "
    "rk run. What needs other writes or is refused goes as a plain line with "
    "absolute paths in a file: send the path, go on with what does not wait."
)
TEAM_MAX: int = 4000
# D-546: what may follow a D-292 form in its pipeline; each judged as in I8 (class A,
# sort and uniq by _team_b: no output file, no temp folder of their own)
TEAM_FILTERS: frozenset[str] = frozenset({
    "grep", "egrep", "fgrep", "head", "tail", "wc", "sort", "uniq", "cut", "tr", "nl",
})
# class A: any options, expansions and globs; none of their options runs a program or
# writes a file (printf -v, test / [ -v -R and read evaluate a subscript: judged apart)
TEAM_A: frozenset[str] = frozenset({
    "cat", "head", "tail", "wc", "ls", "stat", "du", "df", "pwd", "cd", "echo",
    "printf", "true", "false", "test", "[", "read", "basename", "dirname", "realpath",
    "readlink",
    "which", "type", "date", "id", "whoami", "uname", "printenv", "nl", "cut", "tr",
    "comm", "column", "fold", "rev", "tac", "paste", "join", "expand", "od", "hexdump",
    "strings", "md5", "md5sum", "shasum", "sha1sum", "sha256sum", "cksum", "cmp", "jq",
    "grep", "egrep", "fgrep",
})
TEAM_FLOW: frozenset[str] = frozenset(
    {"!", "if", "then", "elif", "else", "fi", "while", "do", "done"}
)
GIT_READ: frozenset[str] = frozenset({
    "status", "log", "diff", "show", "blame", "grep", "ls-files", "ls-tree", "cat-file",
    "rev-parse", "rev-list", "merge-base", "describe", "shortlog", "for-each-ref",
    "show-ref", "name-rev", "check-ignore", "diff-tree", "count-objects",
})
GIT_NEVER: tuple[str, ...] = ("--output", "--open-files-in-pager", "--ext-diff")
# cp copies no link as a link (no -P, -a, --no-dereference: F3); -R walks its sources
CP_OPTS: tuple[str, frozenset[str]] = ("RrpfinvLHxu", frozenset({
    "--recursive", "--force", "--interactive", "--no-clobber", "--verbose",
    "--preserve", "--update", "--dereference",
}))
WALK_CAP: int = 2000  # entries a cp -R check walks; more: not proven
MV_OPTS: tuple[str, frozenset[str]] = ("finv", frozenset({
    "--force", "--interactive", "--no-clobber", "--verbose",
}))
# quoted or escaped $ * ? [ { ~ are hidden from the expansion check (U+E2xx)
LIT: dict[int, int] = {ord(c): 0xE200 + ord(c) for c in "$*?[{~"}
UNLIT: dict[int, int] = {v: k for k, v in LIT.items()}
# names a for / read may set (blind10 B1): not PATH, IFS, ..., nor zsh's lower-case
# specials (path, fpath, cdpath, argv, options, status, prompt, ...: the shortest has 4
# letters); the nouns are none in zsh 5.9 with all its modules loaded (DB-212)
SAFE_NAME: re.Pattern[str] = re.compile(
    r"[a-z][a-z0-9_]{0,2}|line|file|item|name|word|test|repo|host|user|dest|task|note"
    r"|stage|entry|value|branch|commit|target"
)


def _mask(skel: str) -> str:
    """The lexed line with every quoted or escaped $ * ? [ { ~ hidden (LIT), $ in
    "..." kept: a word that still holds one after shlex is expanded by bash."""
    out: list[str] = []
    q: str = ""
    i: int = 0
    while i < len(skel):
        c: str = skel[i]
        if c == "\\" and q != "'" and i + 1 < len(skel):
            out.append(c + skel[i + 1].translate(LIT))
            i += 2
            continue
        if q == "'":
            q = "" if c == "'" else q
            out.append(c.translate(LIT))
        elif q == '"':
            q = "" if c == '"' else q
            out.append(c if c == "$" else c.translate(LIT))
        else:
            q = c if c in "'\"" else ""
            out.append(c)
        i += 1
    return "".join(out)


def _wild(word: str) -> bool:
    """A masked word bash or zsh would still expand: $, a glob, a brace list, a
    leading ~ or = (zsh: =cmd is a path from PATH)."""
    return (
        any(c in word for c in "$*?[" + SUB) or word[:1] == "~"
        or bool(re.match(r"=[\w./-]", word))
        or ("{" in word and ("," in word or ".." in word))
    )


def _temp(word: str, repo: str) -> bool:
    """D-294: masked `word` is an absolute path with no expansion and no "..", under
    a temp folder (/tmp, /private/tmp, /var/folders, $TMPDIR, %TEMP%) after resolving
    links, and not inside the repo."""
    p: str = word.translate(UNLIT)
    if _wild(word) or ".." in p or not _absolute(p):
        return False
    return not _inside(p, repo) and _in_temp(p)


def _in_temp(path: str) -> bool:
    """`path` resolves to a temp folder or below it (/tmp, /private/tmp,
    /var/folders, $TMPDIR, %TEMP%, %TMP%)."""
    real: str = os.path.realpath(path) + os.sep
    return any(
        real.startswith(os.path.realpath(r).rstrip(os.sep) + os.sep)
        for r in ("/tmp", "/private/tmp", "/var/folders", os.environ.get("TMPDIR"),
                  os.environ.get("TEMP"), os.environ.get("TMP"))
        if r and os.path.realpath(r) != os.path.realpath(os.sep)
    )


PLAIN_VAR: re.Pattern[str] = re.compile(
    r"\$(?:[A-Za-z_][A-Za-z0-9_]*(?![\[:A-Za-z0-9_])|\{[A-Za-z_][A-Za-z0-9_]*\}"
    r"|[0-9?$!@*-](?![\[{:])|#(?![A-Za-z0-9_{\[:]))"
)


def _plain_vars(cmd: str) -> bool:
    """F1, B2: every $ bash or zsh (the Bash tool may run zsh) expands in `cmd` is
    $name, ${name}, $<digit> or a special parameter ($? $# $$ $! $@ $* $-), or a $
    both read as a plain character. Not proven: $[ ], $( ), ${...} with a flag,
    operator, subscript or @P, zsh's $name[..] / $name:mod / $~ $= $^ $+, which
    evaluate a value as arithmetic, a name, a pattern or a prompt. An unquoted # that
    starts a word starts a comment to the line's end, as in _Lexer (crit2 R2-B1: a
    #' there opened a quote that hid the next line's ${a[v]})."""
    q: str = ""
    i: int = 0
    n: int = len(cmd)
    word: bool = True  # a word starts here
    while i < n:
        c: str = cmd[i]
        if q == "'":
            q = "" if c == "'" else q
        elif c == "\\":
            i += 1
        elif c == '"':
            q = "" if q else '"'
        elif c == "'" and not q:
            q = "'"
        elif c == "#" and not q and word:
            j: int = cmd.find("\n", i)
            i = n if j < 0 else j
            continue
        elif c == "$" and cmd[i + 1:i + 2] == "'" and not q:  # $'..': literal
            i += 2
            while i < n and cmd[i] != "'":
                i += 2 if cmd[i] == "\\" else 1
        elif c == "$":
            var: re.Match[str] | None = PLAIN_VAR.match(cmd, i)
            if var is not None:
                i = var.end() - 1
            elif cmd[i + 1:i + 2] not in ("", " ", "\t", "\n", '"', "/", ".", ",", ";",
                                          "|", "&", ")", "%"):
                return False
        word = not q and c in " \t\n" + SEPS
        i += 1
    return True


def _links(paths: list[str]) -> bool:
    """Some path, or an entry below it, is a symlink, or there are over WALK_CAP
    entries (not proven)."""
    seen: int = 0
    for p in paths:
        if os.path.islink(p):
            return True
        for top, dirs, files in os.walk(p) if os.path.isdir(p) else []:
            for x in dirs + files:
                seen += 1
                if seen > WALK_CAP or os.path.islink(os.path.join(top, x)):
                    return True
    return False


def _read_names(args: list[str]) -> bool:
    """read's variable names (also -a's) are SAFE_NAME names (5a, blind10 B1), and so
    is each value of an option bash reads with one, unless it is a number: zsh reads
    -n and -p with none and -t with an optional number, so a word there is a name
    (blind10 B2: read -t PATH). A -p value is bash's prompt and zsh's first name,
    name?prompt: proven when the part before ? is empty, a SAFE_NAME, or holds no [
    and a character zsh refuses in a name (read -p "name: " x; DB-212)."""
    names: list[str] = []
    i: int = 0
    while i < len(args):
        x: str = args[i]
        i += 1
        if x == "--":
            names += args[i:]
            break
        if x[:1] != "-" or x == "-":
            names.append(x)
            continue
        for j, ch in enumerate(x[1:], 1):
            if ch in "adnNptui":  # takes a value: the rest of the word, else the next
                val: str = x[j + 1:] or (args[i] if i < len(args) else "")
                i += 0 if x[j + 1:] else 1
                head: str = val.split("?", 1)[0]  # zsh: name?prompt
                prompt: bool = ch == "p" and (
                    not head or bool(SAFE_NAME.fullmatch(head))
                    or ("[" not in head and bool(re.search(r"\W", head, re.A)))
                )
                number: bool = ch != "a" and bool(re.fullmatch(r"[0-9.]+", val))
                names += [] if number or prompt else [val]
                break
            if ch not in "rse":
                return False
    return all(SAFE_NAME.fullmatch(n) for n in names)


def _long(word: str, longs: tuple[str, ...]) -> bool:
    """`word` is one of `longs` or a prefix git / GNU take for it (--outp)."""
    name: str = word.split("=", 1)[0]
    return len(name) > 2 and any(lg.startswith(name) for lg in longs)


def _git_listing(more: list[str], flags: set[str], vals: set[str]) -> bool:
    """git branch / tag in a listing form: only `flags`, `vals` with their value, and
    operands (patterns) only next to --list / -l / -n."""
    ops: bool = False
    i: int = 0
    while i < len(more):
        x: str = more[i]
        i += 1
        if x.split("=", 1)[0] in vals:
            i += 1 if "=" not in x and more[i:i + 1] and more[i][:1] != "-" else 0
        elif x[:1] == "-" and x not in flags and not re.fullmatch(r"-n[0-9]*", x):
            return False
        elif x[:1] != "-":
            ops = True
    return not ops or any(
        x in ("--list", "-l") or re.fullmatch(r"-n[0-9]*", x) for x in more
    )


def _inside(path: str, repo: str) -> bool:
    """`path` resolves to the repo folder or below it."""
    root: str = os.path.realpath(repo).rstrip(os.sep) + os.sep
    return (os.path.realpath(path) + os.sep).startswith(root)


def _team_git(a: list[str], repo: str, cwd: str) -> bool:
    """I8 class B git: only -C <dir> / --no-pager before a read-only subcommand form;
    never in a repo a teammate could have written (F2, B1: git runs that repo's
    config): the session's cwd and every -C dir resolve inside the session repo or
    outside every temp folder (the caller refuses git in a line with cd)."""
    i: int = 0
    dirs: list[str] = [cwd]
    while a[i:i + 1] in (["-C"], ["--no-pager"]):
        dirs += [os.path.join(dirs[-1], a[i + 1])] if a[i] == "-C" and a[i + 1:] else []
        i += 2 if a[i] == "-C" else 1
    if i >= len(a) or not all(_inside(d, repo) or not _in_temp(d) for d in dirs):
        return False
    sub: str = a[i]
    more: list[str] = a[i + 1:]
    if any(x.startswith("-O") or _long(x, GIT_NEVER) for x in more):
        return False
    if sub in GIT_READ:
        return True
    if sub == "reflog":
        return more[:1] in ([], ["show"])
    if sub == "stash":
        return more[:1] in (["list"], ["show"])
    if sub == "worktree":
        return more[:1] == ["list"]
    if sub == "remote":
        return more in ([], ["-v"]) or (
            len(more) == 2 and more[0] == "get-url" and more[1][:1] != "-"
        )
    if sub == "config":
        return more in (["--list"], ["-l"]) or (
            more[:1] in (["--get"], ["--get-all"]) and len(more) in (2, 3)
            and all(x[:1] != "-" for x in more[1:])
        )
    if sub == "branch":
        return _git_listing(
            more, {"-a", "-r", "-v", "-vv", "--list", "--show-current"},
            {"--contains", "--merged", "--no-merged"},
        )
    if sub == "tag":
        return _git_listing(more, {"-l", "--list"}, set())
    return False


def _team_b(w: list[str], repo: str, cwd: str) -> bool:
    """I8 class B on words with no expansion: readers judged by an option allowlist."""
    n: str = w[0]
    a: list[str] = w[1:]
    if n in ("rg", "find", "diff", "shellcheck", "sed"):
        return _reads(w, True)
    if n in ("bash", "sh"):
        return a[:1] == ["-n"] and _reads(w, True)
    if n == "git":
        return _team_git(a, repo, cwd)
    if n == "rk":  # 5c: list / show / recent / note list wait for a no-write test
        return a in (["--help"], ["-h"], ["--version"])
    if n == "sort":
        for x in a:
            if x == "--":
                break
            if x[:2] == "--" and _long(
                x, ("--output", "--compress-program", "--temporary-directory")
            ):
                return False
            if x[:1] == "-" and x[:2] != "--":
                for ch in x[1:]:
                    if ch in "oT":  # -T: its temp files go to any folder
                        return False
                    if ch in "ktS":  # takes a value
                        break
        return True
    if n == "uniq":
        ops: int = 0
        skip: bool = False
        for x in a:
            if skip:
                skip = False
            elif x in ("-f", "-s", "-w", "--skip-fields", "--skip-chars",
                       "--check-chars"):
                skip = True
            elif x[:1] != "-" or x == "-":
                ops += 1
        return ops <= 1 and "--" not in a
    if n == "file":  # not -C (writes a .mgc), not -z / -Z (may run a decompressor)
        return not any(
            _long(x, ("--compile", "--uncompress", "--uncompress-noreport"))
            or (x[:1] == "-" and x[:2] != "--" and any(ch in "CzZ" for ch in x))
            for x in a
        )
    return False


def _team_a(w: list[str], m: list[str]) -> bool:
    """I8 class A (`w` the words, `m` masked); printf / test / [ / read only with no
    expansion, without -v (-R), and read with lower-case names (5a)."""
    n: str = w[0]
    a: list[str] = w[1:]
    if n == "command":
        return a[:1] == ["-v"]
    if n == "sleep":  # DB-276: one plain number (5, 0.5); no unit, option or list
        return len(a) == 1 and re.fullmatch(r"\d+(\.\d+)?", a[0]) is not None
    if n not in TEAM_A:
        return False
    if n in ("printf", "test", "[", "read") and any(_wild(x) for x in m[1:]):
        return False
    if n == "printf":
        return not any(x.startswith("-v") for x in a)
    if n in ("test", "["):
        return not any(x in ("-v", "-R") for x in a)
    return n != "read" or _read_names(a)


def _team_c(w: list[str], m: list[str], repo: str, cwd: str, cd: bool) -> bool:
    """I8 class C on words with no expansion: tee, mkdir, touch write only temp
    paths; cp writes only under its temp destination, mv moves only temp paths
    (D-294). F3: the name each source gets there is checked (a link already there is
    followed), cp copies no link (-R: no link in a source, none in an existing
    destination tree; a source ending in / copies its contents into the destination
    itself, crit2 R2-B2; the last of -H / -L counts, and a line with `cd` has no
    relative -R source, R2-m1)."""
    n: str = w[0]
    opts: list[str] = []
    ops: list[str] = []
    end: bool = False
    for x, mx in zip(w[1:], m[1:]):
        if end or x[:1] != "-" or x == "-":
            ops.append(mx)
        elif x == "--":
            end = True
        else:
            opts.append(x)
    if n == "tee":
        return all(
            x.split("=", 1)[0] in ("--append", "--ignore-interrupts", "--output-error")
            if x[:2] == "--" else all(ch in "aip" for ch in x[1:])
            for x in opts
        ) and all(_temp(x, repo) for x in ops)
    if n in ("mkdir", "touch"):
        return bool(ops) and all(x in ("-p", "-v") for x in opts) and all(
            _temp(x, repo) for x in ops
        )
    short, longs = CP_OPTS if n == "cp" else MV_OPTS
    if len(ops) < 2 or not all(
        x.split("=", 1)[0] in longs if x[:2] == "--"
        else all(ch in short for ch in x[1:])
        for x in opts
    ):
        return False
    dest: str = ops[-1]
    real: str = os.path.realpath(dest.translate(UNLIT))
    into: bool = len(ops) > 2 or dest.endswith("/") or os.path.isdir(real)
    # the name each source gets: dest/<its last part> (src/ under -R: its contents)
    targets: list[str] = [
        dest.rstrip("/") + "/" + s.rstrip("/").rsplit("/", 1)[-1]
        if into and s.rstrip("/").rsplit("/", 1)[-1] not in ("", ".") else dest
        for s in ops[:-1]
    ]
    targets += [dest] if n == "cp" and any(s.endswith("/") for s in ops[:-1]) else []
    if not all(_temp(x, repo) for x in [dest, *targets]):
        return False
    if n == "mv":
        return all(_temp(s, repo) for s in ops[:-1])
    if not any(x in ("-R", "-r", "--recursive") or (
            x[:2] != "--" and any(ch in "Rr" for ch in x)) for x in opts):
        return True
    if cd and not all(_absolute(s.translate(UNLIT)) for s in ops[:-1]):
        return False
    srcs: list[str] = [os.path.join(cwd, s.translate(UNLIT)) for s in ops[:-1]]
    hl: list[str] = [
        ch for x in opts
        for ch in ("L" if x == "--dereference" else "" if x[:2] == "--" else x[1:])
        if ch in "HL"
    ]
    follow: bool = hl[-1:] == ["L"]
    return not (not follow and _links(srcs)) and not _links(
        [os.path.realpath(t.translate(UNLIT)) for t in targets]
    )


def _team_deny(cmd: str, repo: str, cwd: str) -> bool:
    """M's verdict on a teammate's Bash line in `repo`, run in `cwd`: True = deny
    (_team_why names the part); False = no hook decision (D-309)."""
    return bool(_team_why(cmd, repo, cwd))


def _team_text(part: str) -> str:
    """The teammate refusal: where the line left the rule (D-546), then the way out."""
    return (
        f"Hand it to the lead: this line leaves the teammates' read-only list at "
        f"{part}. {TEAM_DENY}"
    )


def _team_why(cmd: str, repo: str, cwd: str) -> str:
    """'' = no hook decision (D-309): a proven line (I8), or one test run, rk command
    or temp-folder script (D-292) alone or piped into read-only filters (D-546);
    else the part of the line where it left the rule, for _team_text."""
    try:
        lx: _Lexer = _Lexer(cmd, False, [0])
        top, subs = lx.run()
        toks: list[tuple[bool, str]] = _words(_mask(top))
    except _Unreadable:
        return "a part the guard cannot read"
    if subs:
        return _team_mark(cmd, ("$(", "`", "<(", ">("))
    pipes: list[list[_Cmd]] = _pipelines(toks, lx.docs)
    piped: str | None = _team_piped(toks, pipes, lx.docs, repo, cwd)
    if piped == "":
        return ""
    fail: str = _team_fail(cmd, repo, cwd, toks, pipes)
    if not fail:
        return ""
    return piped or fail  # a test run or rk command first: name what follows it


def _team_mark(cmd: str, marks: tuple[str, ...]) -> str:
    """The first of `marks` in the raw `cmd`, named for the refusal ('' if none)."""
    hits: list[tuple[int, str]] = [(cmd.find(t), t) for t in marks if t in cmd]
    if not hits:
        return ""
    mark: str = min(hits)[1]
    return {"`": "a backtick", "<<": "`<<` (a heredoc)"}.get(mark, f"`{mark}`")


def _team_cut(words: list[str]) -> str:
    """Words as one quoted part of a refusal, one line, at most 60 characters."""
    text: str = " ".join(" ".join(words).split())
    return f"`{text if len(text) <= 60 else text[:57] + '...'}`"


def _team_piped(toks: list[tuple[bool, str]], pipes: list[list[_Cmd]],
                docs: list[str], repo: str, cwd: str) -> str | None:
    """None when the line does not start with a D-292 form (_team_pass); '' when it
    is that command alone (as before, a VAR= prefix included) or, with no VAR=
    prefix, piped (| or |&, 2>&1 allowed) into TEAM_FILTERS only (D-546); else the
    first part after it that breaks this."""
    if not pipes or not _team_pass(pipes[0][0].words, repo):
        return None
    head: _Cmd = pipes[0][0]
    name: str = next(x for x in head.words if not ASSIGN.match(x)).translate(UNLIT)
    after: str = f"after `{_name(name, False)}`"
    only: str = "(only a pipe into " + ", ".join(sorted(TEAM_FILTERS)) + " may follow)"
    if not any(o for o, _ in toks) and not docs and len(pipes[0]) == 1:
        return ""
    if docs:
        return f"`<<` (a heredoc) {after} {only}"
    for k, (op, t) in enumerate(toks):
        nxt: str = toks[k + 1][1] if k + 1 < len(toks) and not toks[k + 1][0] else ""
        if op and not (t in ("|", "|&") or (t == ">&" and nxt in ("1", "2"))):
            return f"`{t}` {after} {only}"
    if ASSIGN.match(head.words[0]):
        return f"`{head.words[0].translate(UNLIT)}` (a VAR= word before a pipe)"
    for c in pipes[0][1:]:
        m: list[str] = c.words
        w: list[str] = [x.translate(UNLIT) for x in m]
        if c.bodies or not m:
            return f"`<<<` (a here-string) {after}"
        wild: list[str] = [x for x in m if _wild(x)]
        if wild:
            return f"`{wild[0].translate(UNLIT)}` (expanded by the shell)"
        if w[0] not in TEAM_FILTERS:
            return f"{_team_cut(w)} {after} {only}"
        if not (_team_b(w, repo, cwd) if w[0] in ("sort", "uniq") else _team_a(w, m)):
            return f"{_team_cut(w)} (an option that writes or runs a program)"
    return ""


def _team_fail(cmd: str, repo: str, cwd: str, toks: list[tuple[bool, str]],
               pipes: list[list[_Cmd]]) -> str:
    """I8: '' when the line (lexed `toks`, its `pipes` of simple commands, masked)
    only reads or writes only under a temp folder, read as bash or zsh; else the
    first part that breaks it."""
    # 5a: $( backtick <( >( anywhere in the raw text, quotes too; heredocs (<<, <<<);
    # F1 / B2: only plain $name / ${name} / special parameters
    if len(cmd) > TEAM_MAX:
        return f"its length (over {TEAM_MAX} characters)"
    mark: str = _team_mark(cmd, ("$(", "`", "<(", ">(", "<<"))
    if mark:
        return mark
    if not _plain_vars(cmd):
        return "an expansion other than a plain $name"
    for k, (op, t) in enumerate(toks):
        nxt: str = toks[k + 1][1] if k + 1 < len(toks) and not toks[k + 1][0] else ""
        if op and not (
            t in ("|", "&&", "||", ";")
            or (t == "<" and not _wild(nxt)  # m2: no network read
                and not nxt.startswith(("/dev/tcp/", "/dev/udp/")))
            or (t == ">&" and nxt in ("1", "2"))
            or (t in (">", ">>") and (nxt == "/dev/null" or _temp(nxt, repo)))
        ):
            if ">" in t:
                return (f"`{t} {nxt.translate(UNLIT)}` (a redirect outside the temp "
                        "folder)")
            return f"`{t} {nxt.translate(UNLIT)}`" if "<" in t else f"`{t}`"
    rows: list[tuple[int, _Cmd, list[str]]] = []  # (pipeline, command, words)
    loop: bool = False
    for p, pipe in enumerate(pipes):
        for c in pipe:
            m: list[str] = c.words
            while m and m[0] in TEAM_FLOW:
                loop = loop or m[0] in ("while", "do")
                m = m[1:]
            if m:
                rows.append((p, c, m))
    names: list[str] = [m[0].translate(UNLIT) for _, _, m in rows]
    copies: list[int] = [p for (p, _, _), n in zip(rows, names) if n in ("cp", "mv")]
    loop = loop or "for" in names
    for (p, c, m), n in zip(rows, names):
        w: list[str] = [x.translate(UNLIT) for x in m]
        if n == "for":
            if not (SAFE_NAME.fullmatch(w[1] if w[1:] else "")
                    and w[2:3] in ([], ["in"])):
                return f"{_team_cut(w[:2])} (a loop name it may not set)"
            continue
        if m[0] != "[" and _wild(m[0]):
            return f"`{w[0]}` (a command name the shell expands)"
        if ASSIGN.match(m[0]):
            return f"{_team_cut(w[:1])} (a VAR= word)"
        if "/" in n:
            return f"{_team_cut(w[:1])} (a command named by its path)"
        if c.bodies:
            return f"`{n}` with a heredoc or here-string"
        if n == "git" and "cd" in names:  # F2: git where cd went
            return "`git` after `cd` (use git -C <dir>)"
        write: bool = c.writes
        if _team_a(w, m):
            pass
        elif any(_wild(x) for x in m):
            x: str = next(x for x in m if _wild(x))
            return f"`{x.translate(UNLIT)}` (expanded by the shell)"
        elif n in ("tee", "cp", "mv", "mkdir", "touch"):
            if not _team_c(w, m, repo, cwd, "cd" in names):
                return f"{_team_cut(w)} (a write outside the temp folder)"
            write = n not in ("cp", "mv") or c.writes
        elif n == "xargs":
            if not _team_xargs(w, m):
                return _team_cut(w)
        elif not _team_b(w, repo, cwd):
            return _team_cut(w) + (
                " (a test run or rk command passes only as the line's first command)"
                if _team_pass(m, repo) else ""
            )
        # F4: one cp / mv a line; any other write runs in a pipeline before it and
        # outside a loop (a pipeline's commands run at the same time)
        if write and copies and (loop or p >= copies[0]):
            return f"`{n}` (a write in a line with cp or mv)"
    return "" if len(copies) <= 1 else "a second cp or mv"


def _team_xargs(w: list[str], m: list[str]) -> bool:
    """xargs with known flags and a class A command (narrower than I8's A or B: the
    items xargs appends may be options, and only class A has no harmful one)."""
    i: int = 1
    while i < len(w) and w[i][:1] == "-" and w[i] != "-":
        o: str = w[i]
        i += 1
        if o == "--":
            break
        more, sure = _option(o, WRAPPERS["xargs"], FLAGS["xargs"])
        if not sure:
            return False
        i += more
    return i >= len(w) or (w[i] not in ("printf", "test", "[", "read", "command")
                           and _team_a(w[i:], m[i:]))


def _team_pass(m: list[str], repo: str) -> bool:
    """D-292 forms (one simple command, masked words): bash|sh <path>/test-*.sh,
    python3 [-I] [-B] <path>/test_*.py, pytest, python3 -m pytest, npm test, any rk
    command, python3 / bash / sh / node on a script under a temp folder. rk run only
    without VAR= words (crit1 M3: the unsandboxed rk would read them, PYTHONPATH,
    LD_PRELOAD), and every word before its -- (-C: DB-277, --who: DB-287) one the
    shell does not expand."""
    assigned: bool = False
    while m and ASSIGN.match(m[0]):
        m = m[1:]
        assigned = True
    if not m or _wild(m[0]):
        return False
    n: str = _name(m[0].translate(UNLIT), False)
    a: list[str] = m[1:]
    if n == "rk" and a[:1] == ["run"]:
        end: int = a.index("--") if "--" in a else len(a)
        return not assigned and not any(_wild(x) for x in a[1:end])
    if n in ("rk", "pytest"):
        return True
    if n == "npm":
        return a[:1] == ["test"]
    i: int = 0
    if PY.fullmatch(n):
        while i < len(a) and re.fullmatch(r"-[IB]+", a[i]):
            i += 1
        if a[i:i + 2] == ["-m", "pytest"]:
            return True
        pat: str = "test_*.py"
    elif n in ("bash", "sh"):
        pat = "test-*.sh"
    elif n == "node":
        pat = ""
    else:
        return False
    if i >= len(a):
        return False
    base: str = a[i].translate(UNLIT).rsplit("/", 1)[-1]
    return _temp(a[i], repo) or bool(
        pat and not _wild(a[i]) and fnmatch.fnmatchcase(base, pat)
    )


def guard_delete(data: dict[str, object] | None) -> int:
    if data is None:
        return 0
    cmd: str = _command(data)
    if not cmd:
        return 0
    # Codex may run apply_patch through the shell (a heredoc): its patch headers get
    # the patch guard's checks first, then the shell rules below
    if _codex() and APPLY_PATCH_RE.search(cmd) and _patch_deny(data, True):
        return 0
    powershell: bool = _field(data, "tool_name") == "PowerShell"
    agent: bool = _teammate(data)
    cwd: str = _shell_cwd(data)
    decision, why, waste, loses = _verdict(cmd, powershell, True, cwd)
    if decision == "ledger":  # hunt finding 6: as the ledger guard, in its repos only
        if _ledger_root(_project(data)) is not None:
            return _deny(_guarded_reason(why))
        decision, why, waste, loses = _verdict(cmd, powershell, False, cwd)
    if decision == "commit":
        return _deny(why)
    # a teammate's prompt may never reach the user: what would ask is denied
    if decision == "unread" and agent:
        return _deny(
            f"{why}. A teammate/subagent gets no prompt, so it is denied. Rewrite it "
            "so the guard can read it, or hand it to the lead as a plain line."
        )
    if decision == "unread":  # an unread line may delete: it can lose work (D-485)
        # opencode and Vibe deny it (no "approve it" clause there); Codex keeps it
        tail: str = "; approve it only if it deletes nothing"
        if _opencode() or _vibe():
            tail = ""
        return _deny(f"{why}{tail}.", "ask", True)
    if decision == "ask" and agent:  # reset / stash lose work, no file: no TO-WASTE
        return _deny(
            f"{why} A teammate/subagent gets no prompt: denied. "
            + (TO_WASTE if waste else "Hand the command to the lead as a plain line.")
        )
    if decision == "ask":
        return _deny(why, "ask", loses)
    if decision == "deny":
        return _delete_deny()
    # Subagents never run the waste helper: the lead does, so its prompt reaches the
    # user. (Naming it in a plain line whose every command only reads, judged on the
    # words bash hands over, is not running it: _waste_read_only, DB-159. That reading
    # uses bash quoting, so not for PowerShell: crit1 m1.)
    runs_waste: bool = _hit(
        r"(^|[^A-Za-z0-9_.-])waste\.sh([^A-Za-z0-9_.-]|$)", cmd
    ) and (powershell or not _waste_read_only(cmd))
    if agent and runs_waste:
        return _deny(f"{TO_WASTE} Never rephrase the delete to get around this.")
    # C5: opencode's default rules never ask, so the lead's run gets rk's ask (the
    # user's yes); ponytail: under --auto it runs unasked (named ceiling, D-485)
    if runs_waste and _opencode():
        return _deny(_waste_ask(cmd), "ask")
    # M (D-286): the rules above had no opinion; a teammate's line in a ledger repo
    if agent and not powershell:
        repo: str | None = _ledger_root(_project(data))
        # D-309: a proven line gets no decision either; the hooks never allow
        part: str = _team_why(cmd, repo, cwd) if repo is not None else ""
        if part and repo is not None and not _sandbox_off(repo):
            return _deny(_team_text(part))
    # D-645: said to the lead alone, who commits; Vibe shows no context before a call
    return _context(why) if decision == "hint" and not agent else 0


def _sandbox_off(repo: str) -> bool:
    """D-692: the user switched rk's sandbox off (ledger.sandbox_off): a teammate's
    line goes to the agent tool's own permission check."""
    from research_kit.scripts import ledger

    return ledger.sandbox_off(Path(repo))


def _waste_ask(cmd: str) -> str:
    """opencode's ask text for the lead's waste.sh run (C5, I8); waste.sh picks the
    folder (pm/waste or WASTE/)."""
    return (
        f"runs the waste helper ({cmd}); approve to move its paths to the repo's "
        "waste folder."
    )


def _delete_deny() -> int:
    """The delete guard's deny (waste.sh text), for a Bash delete and a Codex patch's
    Delete File alike. Codex has no permission prompt to stand for the user's yes, so
    there the lead asks first (D-460, C16), and so on Vibe. Codex texts name no Claude
    tool (G4): its way to write a file is apply_patch; opencode's is the write or edit
    tool (I4), Vibe's the write_file or edit tool. The launcher holds copies of Vibe's
    two texts (K6, K7)."""
    ask: str = {
        "codex": "ask the user first (numbered options), then run it.",
        "vibe": "ask the user first (the ask_user_question tool), then run it.",
    }.get(_harness(), "it asks the user.")
    write: str = {
        "codex": "apply_patch",
        "opencode": "the write or edit tool",
        "vibe": "the write_file or edit tool",
    }.get(_harness(), "the Write tool")
    return _deny(
        f"{TO_WASTE} Lead: run the research-kit waste helper (bash "
        f"{shlex.quote(shipped('waste.sh'))}"
        f' <who> "<reason>" <path>); {ask} '
        "Temp/scratchpad files: leave them. If the delete word is only text (a "
        "report, a doc, a commit message) and the same command also runs "
        f"something, split it, or write that file with {write} instead of "
        "a heredoc. Never rephrase the delete to get around this."
    )


# ---- Codex: apply_patch and the task-name guard (W3) ---------------------------

# the file headers of a Codex patch; a "+" body line is never one (Add File content).
# codex-rs reads each line trimmed (padding around a marker, Unicode whitespace too),
# so the padding is allowed here and kept out of the path (fails closed)
PATCH_HEAD_RE: re.Pattern[str] = re.compile(
    r"^[^\S\n]*\*\*\* (Add File|Update File|Delete File|Move to): (.+?)[^\S\n]*$",
    re.M,
)
# a shell line that runs apply_patch (codex-rs also takes applypatch and its arg0 flag
# --codex-run-as-apply-patch), e.g. a heredoc
APPLY_PATCH_RE: re.Pattern[str] = re.compile(r"\bapply[_-]?patch\b")


def guard_patch(data: dict[str, object] | None) -> int:
    """Codex apply_patch: `_patch_deny` over its text; else no output."""
    if data is not None:
        _patch_deny(data)
    return 0


def opencode_patch_guard(data: dict[str, object] | None) -> int:
    """opencode's patch tool. Its input key is unknown (S13), so the rule fails closed
    (R2): every string of tool_input that holds a patch header goes to `_patch_deny`
    as one apply_patch text; none: no output."""
    if data is None:
        return 0
    inp: object = data.get("tool_input")
    text: str = "\n".join(s for s in _strings(inp) if PATCH_HEAD_RE.search(s))
    if text:
        _patch_deny({**data, "tool_input": {
            **(inp if isinstance(inp, dict) else {}), "command": text,
        }})
    return 0


# C17: Code Mode's automation tool (S49), by its name (fullmatch)
AUTOMATION_RE: re.Pattern[str] = re.compile(r"automation[_.]create")
AUTOMATION_DENY: str = (
    "An automation runs a prompt, script or shell command later, outside any check rk "
    "can make now, so rk refuses automation_create in a ledger repo. The user "
    "creates automations by hand."
)


def opencode_codemode_guard(data: dict[str, object] | None) -> int:
    """Code Mode's own tools (C16, C17): opencode_worktree_remove gets the ask of `git
    worktree remove` (a deny, as every Code Mode ask: `_NO_PROMPT`) in any repo;
    automation_create in a ledger repo is denied; any other tool: no output."""
    if data is None:
        return 0
    tool: str = _field(data, "tool_name")
    if tool == "opencode_worktree_remove":
        where: list[str] = _strings(data.get("tool_input"))
        return _deny(_worktree_ask(where[0] if where else "?") + ".", "ask")
    # ponytail: C17 holds in a ledger repo only; outside one an automation's later
    # prompt or command passes unchecked (a deny everywhere if that ever matters)
    if AUTOMATION_RE.fullmatch(tool) and _ledger_root(_project(data)) is not None:
        return _deny(AUTOMATION_DENY)
    return 0


def _patch_deny(data: dict[str, object], shell: bool = False) -> bool:
    """The patch headers of `tool_input.command` (the apply_patch tool, or with
    `shell` a shell line running apply_patch under Codex): in a ledger repo a path
    only rk writes gets the ledger guard's deny (the Edit rule); a Delete File gets
    the verdict `rm <path>` gets, everywhere (F1). True when it printed a deny. A
    relative path is read from every folder `_patch_bases` names; when it cannot read
    one, a relative path whose file name is one only rk writes counts as that file
    (fails closed)."""
    cwd: str = _field(data, "cwd") or os.getcwd()
    heads: list[tuple[str, str]] = PATCH_HEAD_RE.findall(_command(data))
    if _ledger_root(_project(data)) is not None:
        bases, unread = _patch_bases(data, cwd, shell)
        team: bool = bool(heads) and _teammate(data)
        for _, path in heads:
            what: str | None = None
            for p in [os.path.join(b, path) for b in bases]:
                what = guarded_file(p, team) or guarded_file(os.path.realpath(p), team)
                if what:
                    break
            if what is None and unread and not _absolute(path):
                name: str = ntpath.basename(path)
                what = guarded_file(f"pm/{name}", team) or guarded_file(
                    f"pm/stages/s/{name}"
                )
            if what:
                _deny(_guarded_reason(what))
                return True
    for kind, path in heads:
        rm: str = f"rm -- {shlex.quote(os.path.join(cwd, path))}"
        if kind == "Delete File" and _verdict(rm, False, True)[0] == "deny":
            _delete_deny()
            return True
    return False


# a cd target bash would change before using it: a variable, a command, ~, an option
# (cd -, cd -P), a glob or brace, or no target (an operator follows: cd goes home)
_UNREAD_CD: re.Pattern[str] = re.compile(r"^[-~]|[$`*?\[{}();<>|&]|^$")
# over a whole shell line with quotes and backslashes off: a cd or pushd word, and GNU
# env's folder change (-C in a short option cluster, a --c prefix of --chdir; -S, a
# --s prefix, can carry either) in a word after an env word. `_ENV_CHDIR` is searched
# once, in the tail after the first env word: it holds every later env word's tail
# (one search per env word, as an `env\s.*` pattern does, is quadratic)
_CD_WORD: re.Pattern[str] = re.compile(r"(?<![\w.-])(cd|pushd)(?![\w.-])")
_ENV_WORD: re.Pattern[str] = re.compile(r"(?<![\w.-])env\s")
_ENV_CHDIR: re.Pattern[str] = re.compile(r"(?<=\s)(-[^-\s]*[CS]|--[cs])")


def _patch_bases(
    data: dict[str, object], cwd: str, shell: bool
) -> tuple[list[str], bool]:
    """(the folders a relative patch header may be read from, True when one cannot be
    read). They are stdin cwd, cwd/tool_input.workdir when it is a string (I1), and
    for a shell line each literal cd or pushd target in the text before the patch,
    joined to each of those two and to the cd before it. A target `_UNREAD_CD`
    matches, or a text that does not split (shlex), cannot be read (fails closed); so
    can a cd the walk did not read (more `_CD_WORD` hits in the whole line than cd
    words read: one after a patch text, inside quotes) and an env -C (`_ENV_CHDIR`).
    ponytail: a directory change the words do not show (c$'d', $CD, a function) is
    not seen; the ledger rules then read the path from stdin cwd only."""
    wd: str = _field(data, "tool_input", "workdir")
    starts: list[str] = [cwd] + ([os.path.join(cwd, wd)] if wd else [])
    bases: list[str] = list(starts)
    if not shell:
        return bases, False
    cmd: str = _command(data)
    text: str = re.split(r"^[^\S\n]*\*\*\* ", cmd, maxsplit=1, flags=re.M)[0]
    lex: shlex.shlex = shlex.shlex(text, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""  # bash reads x#; cd pm as a word, then the cd: so does this
    try:
        words: list[str] = list(lex)
    except ValueError:
        return bases, True
    unread: bool = False
    here: str = starts[-1]
    for i, w in enumerate(words):
        if w not in ("cd", "pushd"):
            continue
        t: str = words[i + 1] if i + 1 < len(words) else ""
        if _UNREAD_CD.search(t):
            unread = True
            continue
        here = os.path.join(here, t)
        bases += [os.path.join(s, t) for s in starts] + [here]
    plain: str = re.sub(r"[\"'\\]", "", cmd)
    read: int = sum(w in ("cd", "pushd") for w in words)
    env: re.Match[str] | None = _ENV_WORD.search(plain)
    if len(_CD_WORD.findall(plain)) > read or (
        env is not None and _ENV_CHDIR.search(plain[env.end() - 1:]) is not None
    ):
        unread = True
    return bases, unread


# D-451, D-456: a Codex spawn names its task (Codex allows only [a-z0-9_] in a name);
# the hook reads only task_name and target (message is encrypted, S7, S24)
TASK_NAME_RE: re.Pattern[str] = re.compile(r"t_([0-9]+)(_[a-z0-9_]+)?")  # fullmatch
CODEX_TEAM_TOOLS: dict[str, str] = {
    "collaborationspawn_agent": "task_name",
    "collaborationfollowup_task": "target",
    "collaborationsend_message": "target",
}
SPAWN_FORM: str = (
    "Codex spawns name their task: task_name t_<n> or t_<n>_<name> ([a-z0-9_] only, "
    "e.g. t_357_jr1) for an open task T-<n>; write the brief first with rk "
    "task-brief T-<n> --to <name>."
)


def codex_team_guard(data: dict[str, object] | None) -> int:
    """Codex spawn_agent (task_name), followup_task and send_message (target) from the
    lead in a ledger repo: deny unless the name is t_<n>[_<name>] and rk brief-check
    passes T-<n> (open: it is set running; send_message is a follow-up, DB-242, D-499:
    a staged or running task is not moved); a target root or /root passes, a
    canonical /root/... is judged by its last segment. A child's call (agent_id) and
    any call outside a ledger repo get no output, as the Claude Code brief guard."""
    if data is None:
        return 0
    root: str | None = _ledger_root(_project(data))
    if root is None or _field(data, "agent_id"):
        return 0
    tool: str = _field(data, "tool_name")
    key: str = CODEX_TEAM_TOOLS[tool]
    name: str = _field(data, "tool_input", key)
    if key == "target":
        if name in ("root", "/root"):
            return 0
        if name.startswith("/root/"):
            name = name.rsplit("/", 1)[-1]
    m: re.Match[str] | None = TASK_NAME_RE.fullmatch(name)
    if m is None:
        return _deny(SPAWN_FORM)
    return _brief_check(
        root, f"DELIVERABLE: codex {tool}\nTASK: T-{int(m.group(1))}\n",
        _hook_sid(data), SPAWN_FORM, follow_up=tool == "collaborationsend_message",
    )


# ---- ledger-guard -------------------------------------------------------------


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


# Claude Code (seen in the 2.1.332 binary) refuses a Write inside a subagent when the
# file's basename matches this JS regex /^(REPORT|SUMMARY|FINDINGS|ANALYSIS).*\.md$/i.
REFUSED_REPORT_NAME: re.Pattern[str] = re.compile(
    r"(REPORT|SUMMARY|FINDINGS|ANALYSIS).*\.md", re.IGNORECASE
)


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


def ledger_guard(data: dict[str, object] | None) -> int:
    if data is None:
        return 0
    tool: str = _field(data, "tool_name")
    cwd_project: bool = _harness() in STDIN_CWD  # row 1b: stdin cwd, stdin session
    root: str = (
        _project(data) if cwd_project
        else os.environ.get("CLAUDE_PROJECT_DIR") or _field(data, "cwd")
    )
    if not tool or not root:
        return 0
    found: str | None = _ledger_root(root)
    if found is None:
        return 0
    root = found
    if tool in ("Edit", "Write", "MultiEdit") or tool in OPENCODE_FILE_TOOLS:
        path: str = _file_path(data)
        # a symlink to a guarded file or a linked folder (hunt finding 10)
        what: str | None = guarded_file(path) or (
            guarded_file(os.path.realpath(path)) if path else None
        )
        if what is None and path:
            own: str | None = guarded_file(path, True) or guarded_file(
                os.path.realpath(path), True
            )
            what = own if own and _teammate(data) else None
        if what:
            return _deny(_guarded_reason(what))
        # Vibe cannot show them, and the lookup would mark them as shown (C5, V11)
        return 0 if _vibe() else _file_pointers(data, root)
    if tool in ("AskUserQuestion", "question"):
        return _question_stop(data, root)
    if tool not in ("Agent", "SendMessage", "subagent"):
        return 0
    text: str = _field(
        data, "tool_input", "message" if tool == "SendMessage" else "prompt"
    )
    bases: list[str] = [_field(data, "cwd") or root, root]
    # opencode's subagent, and Vibe: the report-name rule is advisory (no refused
    # names there, I6)
    advisory: bool = tool == "subagent" or _vibe()
    if not advisory and (bad := _refused_report_name(text, bases)):
        return _deny(
            f"{bad}: Claude Code refuses a subagent's Write of a file named REPORT*, "
            "SUMMARY*, FINDINGS* or ANALYSIS*.md (any case, any folder), so the "
            "agent's work would be lost. Rename the deliverable, e.g. "
            "<name>-r<round>.md or notes.md, or do not name the file at all (a "
            "brief that names one only to forbid it is refused too). Do not tell "
            "the agent to work around it via Bash."
        )
    if "DELIVERABLE:" not in text:  # cheap pre-filter; brief-check applies the rule
        return 0
    if _teammate(data):  # only the lead hands out work (DB-218)
        return 0
    # the env's session id wins, as before; else the one on its event (under STDIN_CWD
    # the event's: an inherited CLAUDE_CODE_SESSION_ID is another session's, R1)
    sid: str = _hook_sid(data) if cwd_project else (
        os.environ.get("CLAUDE_CODE_SESSION_ID") or _field(data, "session_id")
    )
    # a subagent call with a sessionID is a follow-up (C12, DB-242, D-499), and so is
    # a message to a Vibe worker
    follow: bool = (
        tool == "subagent" and _field(data, "tool_input", "sessionID") != ""
    ) or (tool == "SendMessage" and _vibe())
    return _brief_check(root, text, sid, follow_up=follow)


def _brief_check(
    root: str, text: str, sid: str, lead: str = "", follow_up: bool = False
) -> int:
    """`rk brief-check` of the brief `text` in `root` as session `sid` (the brief
    guards of Claude Code, Codex and opencode): no output when it passes, but for
    rk's `note: ` lines, added as context; else a deny,
    starting with `lead` when given (Codex: rk's text speaks of TASK: lines it never
    sees): rk refused, rk is missing (R5: the brief cannot be checked) or rk did not
    answer (fails closed, as with rk missing: D-284; crit1 m1). With `follow_up`
    (`--follow-up`, D-499) a staged or running task is checked, not moved."""
    if not _rk_bin():
        why: str = f"A team brief is checked by rk brief-check. {INSTALL}"
    else:
        rc, out = _rk_run(
            ["brief-check", "--who", "hook"] + (["--follow-up"] if follow_up else []),
            root, sid=sid, stdin=text.rstrip("\n") + "\n",
        )
        if _HUNG[0]:  # rk is installed, only slow: no install line (DB-174)
            why = (
                f"A team brief is checked by rk brief-check; {_late()}, so the brief "
                f"is refused; send it again once rk answers. {_slow_rk()}"
            )
        elif rc == 0:  # T-601: rk's notes reach the lead, the brief passes
            notes: str = "\n".join(
                x for x in out.splitlines() if x.startswith("note: ")
            )
            return _context(notes) if notes else 0
        else:
            why = (
                out.rstrip("\n")
                or f"ledger brief check failed (rk brief-check exit {rc})"
            )[:1000]
    return _deny(f"{lead} {why}" if lead else why)


# ---- handoff ------------------------------------------------------------------


def _hook_input() -> dict[str, object]:
    """The hook input (stdin JSON); {} for none. A terminal on stdin is not read."""
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    return _stdin_json() or {}


def _env_sid() -> str:
    """The first non-blank variable of SID_CHAIN, else '' (ledger.session_id's copy)."""
    for var in SID_CHAIN:
        sid: str = os.environ.get(var, "").strip()
        if sid:
            return sid
    return ""


def _sid_token(sid: str) -> str:
    """ledger.sid_token's copy (D-288, D-497; test_ledger compares the two): an
    opencode id's last 8 characters (its random tail), any other id's first 8."""
    return sid[-8:] if re.fullmatch(r"ses_[0-9A-Za-z]{8,}", sid) else sid[:8]


def _hook_sid(data: dict[str, object]) -> str:
    """The session id of the hook input (`session_id`), else `_env_sid()`; '' for
    neither."""
    return _field(data, "session_id").strip() or _env_sid()


def _rk_lines(rk: str) -> None:
    """The start block's first line(s), I3: how the session calls rk, `rk <cmd>`
    when it is on PATH, else a shell function with the found path."""
    if _on_path(rk):
        print(
            '# [research-kit] Ledger tool: rk is on PATH; run "rk <cmd>" from the repo '
            "root, teammates add --who <name>"
        )
        return
    # The function line ends at "}" (a trailing comment would swallow a joined command).
    # The path in single quotes, a ' in it as '\'' (crit1 m6: " $ ` stay literal).
    quoted: str = "'" + rk.replace("'", "'\\''") + "'"
    print(f'rk() {{ {quoted} "$@"; }}')
    call: str = "shell" if _opencode() or _vibe() else "Bash"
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
    if not _plugin():
        return ""
    rc, out = _rk_run(["--version"], root, merge=False)
    m: re.Match[str] | None = re.fullmatch(r"rk (\S+)\n?", out)
    if _HUNG[0]:
        return ""
    if rc != 0 or m is None:
        return (
            f"[research-kit] rk at {_rk_bin()} is not research-kit's rk or too old: "
            f"ask the user to run {INSTALL_CMD}, then start a new session."
        )
    pv: str = _plugin_version()
    rv: str = m.group(1)
    if not pv or rv == pv:
        return ""
    plugin: str = "the plugin: rk guide setup;" if _harness() in STDIN_CWD else (
        "the plugin with /plugin,"  # a Claude Code command
    )
    return (
        f"[research-kit] the plugin is {pv} but rk is {rv}: ask the user to update "
        f'both ({plugin} rk with "uv tool upgrade research-kit"), then start a new '
        "session."
    )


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


def _compact_dir(root: str) -> Path:
    return Path(_pm_root(root)) / "pm" / "handoffs" / "compact"


# ---- session records (DB-265, D-532..D-535) ------------------------------------

SESSIONS_REL: str = "pm/sessions/records.jsonl"  # ledger.SESSIONS_REL's copy (D-288)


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
    harness: str = _harness()
    agent: str = _field(data, "agent_id").strip()
    sid: str = agent if teammate else _hook_sid(data)
    parent: str = _field(data, "parent_session_id") or _field(data, "session_id")
    path: str = _field(data, "agent_transcript_path") if teammate else ""
    own: bool = harness == "vibe" or (  # transcript_path names the teammate's own
        harness == "codex" and _field(data, "hook_event_name") == "SubagentStart"
    )
    if not path and (not teammate or own):
        path = _field(data, "transcript_path")
    kind: str = _field(data, "agent_type")
    name: str = _field(data, "agent_name")
    if teammate and harness == "claude-code":
        lead_file: str = _field(data, "transcript_path")
        if not path and agent and lead_file.endswith(".jsonl") and (
            _field(data, "hook_event_name") == "SubagentStart"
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
        "cwd": _field(data, "cwd") or os.getcwd(),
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
    checkout's when it holds the ledger (ledger.find_repo, also over a worktree's own
    pm/), else `_pm_root`'s. A failure is one line on stderr, never the hook's. A
    teammate that finds no ledger or fails gets a marker with "off" (DB-267): its later
    calls stop there, so it looks for the repo once and prints once. A lead tries again
    at its next start."""
    marker: Path | None = None
    try:
        rec: dict[str, object] = _session_record(data, teammate)
        if not rec["sid"]:  # no id: nothing to name the record by
            return
        marker = _cache_file("seen", "", f"{rec['harness']}-{rec['sid']}")
        if marker is None:
            raise ValueError(f"no plain file name or no home for id {rec['sid']!r}")
        if once and marker.exists():
            return
        if not teammate:  # a lead's start prunes markers older than 30 days
            _prune_kit_states(marker.parent)
        path: str = str(rec["transcript"] or "")
        seen: dict[str, object] = _cached(marker)
        if seen.get("off") or (seen and (not path or seen.get("transcript") == path)):
            return
        if (  # DB-273: Claude Code's prompt_suggestion helper only stops, typeless
            teammate and rec["harness"] == "claude-code" and not seen
            and not rec["agent_type"]
            and _field(data, "hook_event_name") == "SubagentStop"
        ):  # a real child always had its start (and marker) first
            return
        root: str = _kit_root(_project(data))
        main: str = _ledger_main(root)
        if not (main or _has_ledger(root)):
            if teammate:
                _write_json(marker, {"transcript": path, "off": "no ledger"})
            return
        store: Path = Path(main or _pm_root(root)) / SESSIONS_REL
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
        _write_json(marker, {"transcript": path})
    except Exception as e:  # noqa: BLE001 - a record never fails the hook (spec B)
        print(f"[research-kit] session record not written: {e}", file=sys.stderr)
        if teammate and marker is not None:
            _write_json(marker, {"transcript": "", "off": str(e)[:200] or "failed"})


def _token(root: str, sid: str) -> str:
    """This session's file token (`rk token`: its claimed stage's code, else its
    short token, `_sid_token`); the short token when rk cannot tell (no ledger, an
    older rk, rk missing); '' without an id."""
    if not sid:
        return ""
    rc, out = _rk_run(["token"], root, merge=False, sid=sid)
    tok: str = out.strip() if rc == 0 else ""
    return tok if re.fullmatch(r"[A-Za-z0-9_.-]+", tok) else _sid_token(sid)


def _files(root: str, pat: re.Pattern[str]) -> list[tuple[str, str, float]]:
    """(path, token or '', mtime) of each file whose name fully matches `pat`, in
    pm/handoffs/compact/ only when `root` has pm/ (DB-95); without pm/ within 4
    levels of `root` (the folder the project names), outside .git,
    node_modules, .build, .worktrees, .venv and WASTE. Symlinks skipped."""
    out: list[tuple[str, str, float]] = []
    if _has_pm(_pm_root(root)):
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


def _rk_part(args: list[str], root: str) -> str:
    """`rk <args>` output for the auto state file; a line saying why when rk did not
    answer in time (DB-199: never an empty section without a word)."""
    rc, out = _rk_run(args, root)
    if rc == 124:
        return f"({_late()}: nothing from rk here)\n"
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
        rc, out = _run(["git", "-C", root, "status", "--short"], root,
                       env={**os.environ, "LC_ALL": "C"}, timeout=_rk_timeout())
        if rc == 124:
            out = f"({_late('git')}: nothing from git here)\n"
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
    root: str = _kit_root(
        os.getcwd() if _harness(cli=True) in STDIN_CWD
        else os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    )
    if not (_has_ledger(root) or _worktree_ledger(root)):
        print("error: no ledger here (pm/ledger.jsonl): nothing written",
              file=sys.stderr)
        return 1
    me: str = os.path.abspath(sys.argv[0])  # the running rk is the inner rk (I3), so a
    if WINDOWS and os.path.isfile(me + ".exe"):  # a console script cuts .exe off
        me += ".exe"
    if not os.environ.get("RK_BIN") and os.path.isfile(me) and os.access(me, os.X_OK):
        os.environ["RK_BIN"] = me  # shell run by path (uvx, a venv) still finds rk
    if tok is None:
        tok = _token(root, _env_sid())
    path: str = snapshot(root, tok)
    if not path:
        print("error: the state file could not be written", file=sys.stderr)
        return 1
    print(path)
    return 0


def _auto_head(data: dict[str, object]) -> str:
    """What the post lines need to know of a PreCompact input: `trigger: auto|manual`
    and, for a teammate's compact, `agent: <its id>`; '' when it names neither."""
    trigger: str = _field(data, "trigger")
    agent: str = _field(data, "agent_id")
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
    rc, out = _rk_run(["token", "--stages"], root, merge=False, sid=sid)
    rows: list[list[str]] = [ln.split() for ln in out.splitlines()] if rc == 0 else []
    if any(len(r) == 3 and r[2] == _sid_token(sid) for r in rows):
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
    data: dict[str, object] = _hook_input()
    root: str = _kit_root(
        _project(data) if _harness() in STDIN_CWD
        else os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    )
    ledger: bool = _has_ledger(root) or _worktree_ledger(root)
    sid: str = _hook_sid(data)
    if mode != "pre":  # SessionStart: the kit this session now runs (R18)
        _note_kit_start(sid)
        _take_mark(data)  # the compact is over: its mark goes unsaid
    if mode == "start":  # DB-265: where this session's transcript lives
        _note_session(data, teammate=False)
    rk: str = _rk_bin()
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _handoff_text(mode, root, ledger, sid, rk, data)
    own: str = buf.getvalue()
    if mode == "pre":
        sys.stdout.write(own)
    elif not rk and mode == "start":  # R6 (D-297): the user sees it, the agent gets it
        print(json.dumps({"systemMessage": INSTALL, "hookSpecificOutput": {
            "hookEventName": "SessionStart", "additionalContext": own + INSTALL,
        }}))
    elif not rk:
        sys.stdout.write(own + INSTALL + "\n")
    else:
        if ledger:  # I4 (P3): the rest of the start block comes from rk
            args: list[str] = [  # rk finds the ledger from `root`, as rk list does
                "session-start", "--mode", mode, "--budget", str(CEILING - len(own)),
            ]
            if mode == "start" and _field(data, "source") == "clear":
                args.append("--clear")
            rc, out = _rk_run(args, root, merge=False, sid=sid)
            own += out if rc == 0 else ""
        if not _HUNG[0]:
            sys.stdout.write(own)
            return 0
        # DB-175: an rk call ran out of time, the block is cut short; one line says so,
        # shown as R6 shows a missing rk (start: to the user too; post: context)
        hung: str = (
            f"[research-kit] {_late()}: the start block is cut short. {_slow_rk()}"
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
    tok: str = _token(root, sid) if ledger else _sid_token(sid)
    mine: set[str] = {tok, _sid_token(sid)} - {""}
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
        if _codex() or _opencode() or _vibe():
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
            if _harness() in STDIN_CWD
            else "invoke the research-kit:surviving-compaction skill "
            "with the Skill tool and run its Resume steps"
        )
        print("[surviving-compaction] Context was just compacted. Before answering or "
              f"taking any next step, {how}. Handoff file: {newest} (modified {when}).")
    else:
        where: str = (
            f"in {_compact_dir(root)}" if _has_pm(_pm_root(root))
            else f"under {root}"
        )
        print("[surviving-compaction] Context was just compacted and no handoff file "
              "of this session (handoff-YYYY-MM-DD-<token>.md, token: "
              f"{tok or 'none, no session id'}) was found {where}. Treat statements "
              "in the summary about running agents, running commands and "
              "uncommitted work as unverified; check them before acting.")
    if ledger:
        agent: str = _field(data, "agent_id")
        a, auto = _newest_auto(root, mine, agent)
        # opencode says it after the compact, not to the hook before it
        auto = auto or _field(data, "trigger") == "auto"
        # a teammate has no user to tell; one in a pane has no agent_id
        if auto and not _teammate(data):
            print("[surviving-compaction] This compact was automatic: the program "
                  "started it, not the user. Say so in your first line to the user, "
                  "and that no /compact is needed now.")
        if a:
            stamp: str = os.path.basename(a)[5:21]  # auto-<stamp>[-<token>].md
            pre: str = "pre-compact" if _opencode() else "PreCompact"
            # the summary can be made in advance, minutes before the compact
            by, at, late = (
                ("now, after the compaction", "now", "") if _vibe()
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
    if _harness() in STDIN_CWD or _field(data, "agent_id"):
        return None
    return _cache_file("sessions", "compact-", _hook_sid(data))


def _mark_compact(data: dict[str, object], root: str, newest: str, when: str,
                  tok: str) -> None:
    """PreCompact: an automatic compact of a lead session leaves the line to say
    (made here, so the pre-tool path computes nothing); a manual one takes a mark
    away. No handoff file and no pm/ to put one in: no line, rk orders no file into
    a project that does not use it."""
    path: Path | None = _mark_path(data)
    if path is None:
        return
    if _field(data, "trigger") != "auto":
        _take_mark(data)
        return
    if not newest and not _has_pm(_pm_root(root)):
        return
    if _teammate(data):
        return
    what: str = (
        f"bring the handoff file up to date: {newest} (modified {when})" if newest
        else "write the handoff file (handoff-YYYY-MM-DD-<token>.md, token: "
        f"{tok or 'none, no session id'}) in {_compact_dir(root)}"
    )
    _write_json(path, {"line": (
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
        _context("\n".join(x for x in (context, line) if x))
    return buf.getvalue()


# ---- kit version seen at session start (R18, T-262) ----------------------------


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


def _kit_state(sid: str) -> Path | None:
    """<cache>/research-kit/sessions/<sid>.json (`_cache_file`): {"version": the
    plugin's version at session start, "told": the version the notice named, '' for
    none}; None for no
    usable id or no home. Outside every repo, JSON (no pickle); one small file per
    session, pruned after 30 days at session start (DB-180, `_prune_kit_states`)."""
    return _cache_file("sessions", "", sid)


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
    here: Path = Path(_plugin()) / ".claude-plugin" / "plugin.json"
    try:
        conf: str = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
        data: object = json.loads(
            (Path(conf) / "plugins" / "installed_plugins.json").read_text(
                encoding="utf-8"
            )
        )
        parent: Path = Path(_plugin()).resolve().parent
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
                    common.append(_git_common(project))
                # crit5 B1: only inside the session's own repo (a nested repo or a
                # plain folder above the repo is another project); m1: the nearest
                # parent wins
                same: bool = _git_common(at) == common[0]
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
    return _plugin_version(), here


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
    return _write_json(path, {"version": version, "told": told})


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


def _note_kit_start(sid: str) -> None:
    """SessionStart (start, resume, clear, fork, after a compact): this session now
    runs the kit of plugin.json on disk; a later prompt compares against it. The
    same version as recorded keeps what it was told (DB-183: a compact in a
    versioned-cache folder still runs the old kit, the notice is not given again).
    A /clear starts a new session id (DB-194): the new conversation has no record
    and is told once, as it never saw the notice. Not under Codex, opencode or Vibe:
    this reads Claude Code's plugin state."""
    if _harness() in STDIN_CWD:
        return
    path: Path | None = _kit_state(sid)
    version: str = _plugin_version()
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
        _prune_kit_states(path.parent)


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
    if _harness() in STDIN_CWD or not _plugin():  # m15: no plugin root, no kit
        return ""
    path: Path | None = _kit_state(sid)
    now, src = _kit_now()
    if path is None or not now:
        return ""
    how: str = (
        "restart the session"
        if os.path.realpath(src) != os.path.realpath(
            Path(_plugin()) / ".claude-plugin" / "plugin.json"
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
        old = _plugin_version() or now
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
    data: dict[str, object] = _stdin_json() or {}
    text: str = _field(data, "prompt")
    how: str = (
        "run the Prepare steps of rk guide compaction." if _harness() in STDIN_CWD
        else 'invoke the Skill tool with skill "research-kit:surviving-compaction" '
        "and run its Prepare steps."
    )
    said: str = (
        "[surviving-compaction] The user announced a compact. Before anything else, "
        f"{how}" if text and len(text) < 300 and COMPACT_RE.search(text) else ""
    )
    sid: str = _hook_sid(data)
    notice: str = _kit_notice(sid, _field(data, "transcript_path"))  # R18
    said = "\n".join(x for x in (said, notice, _take_mark(data)) if x)
    if not _rk_bin():  # R6 (D-297): the user sees the install line with each prompt
        out: dict[str, object] = {"systemMessage": INSTALL}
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
    root: str = _kit_root(_project(data))
    typed: str = text.strip()
    short: bool = len(typed) < 12 and not KIT_CALL.match(typed)
    if (
        not typed or NOT_TYPED.match(typed) or (short and _codex()) or not sid
        or not _has_ledger(_pm_root(root))
        or _recall_off(root) or _teammate(data)
    ):
        return 0
    found: str = _pointers(root, sid, "prompt", 600, "" if short else text[:2000])
    if found:
        print(found)
    return 0


# ---- Mistral Vibe (0.3.5 W2, W3, W5) --------------------------------------------
# One translation in, one out: the rules above see Claude Code's shapes and know
# nothing of Vibe's. The plugin's hooks file names exactly the tools of VIBE_TOOLS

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
VIBE_TYPED: str = (
    "Hand it to the lead: a teammate types no text into a running process, the guards "
    "cannot follow it there. Put the text as a plain line in a file, say which process "
    "it is for, send the path, go on with what does not wait. A control key passes."
)
VIBE_BYTES: str = (
    "process.write with bytesBase64: this is no base64 of a UTF-8 text, so the guard "
    "cannot read what it types. Send it as text."
)


def _vibe_in(data: dict[str, object]) -> dict[str, object]:
    """Vibe's hook input in Claude Code's shape: tool_name by VIBE_TOOLS (another tool
    keeps its name); agent_id = session_id for a worker, which is a `child-` session
    and nothing else (V24: a forked or rewound lead has a parent_session_id too);
    process.start's cwd as `workdir` (K3), file_path absolute (both as Vibe resolves
    them; it strips the path of an edit only, here write_file's too), a spawn's
    instructions and message as the one `prompt` a brief is looked for in. The keys
    Vibe sends stay."""
    tool: str = _field(data, "tool_name")
    sid: str = _field(data, "session_id")
    given: object = data.get("tool_input")
    inp: dict[str, object] = dict(given) if isinstance(given, dict) else {}
    cwd: str = _field(data, "cwd") or os.getcwd()
    if tool == "process.start":
        inp["workdir"] = os.path.expanduser(_field(data, "tool_input", "cwd").strip())
    elif tool in ("file_system.write_file", "file_system.edit"):
        path: str = _field(data, "tool_input", "file_path").strip()
        inp["file_path"] = (
            os.path.join(cwd, os.path.expanduser(path)) if path else ""
        )
    elif tool == "agents.spawn":
        inp["prompt"] = "\n".join(
            x for x in (_field(data, "tool_input", "instructions"),
                        _field(data, "tool_input", "message")) if x
        )
    out: dict[str, object] = {
        **data, "tool_name": VIBE_TOOLS.get(tool, tool), "tool_input": inp,
        "agent_id": sid if sid.startswith("child-") else "",
    }
    return out


def _vibe_texts(raw: str) -> tuple[str, str, str]:
    """(deny reason, context for the model, message for the user) of what one handler
    printed: its JSON object, or plain text, which is context. `_deny` leaves no ask
    under Vibe; one would count as a deny."""
    data: dict[str, object] | None = (
        _json_obj(raw.encode("utf-8", "replace")) if raw.startswith("{") else None
    )
    if data is None:
        return "", raw.strip("\n"), ""
    reason: str = _field(data, "hookSpecificOutput", "permissionDecisionReason")
    return (
        reason, _field(data, "hookSpecificOutput", "additionalContext"),
        _field(data, "systemMessage"),
    )


def _vibe_write_guard(data: dict[str, object]) -> int:
    """process.write: text typed into a running background process, a way around every
    shell rule (C6). A worker in a ledger repo types none (VIBE_TYPED). Else the text,
    or the decoded bytesBase64, is judged as a shell line in an unknown folder: a
    delete, a ledger write and an ask are refused. Text the guard cannot read (an open
    quote) is judged by delete words alone, as a line over MAX_CMD: `it's done` passes,
    `rm x; echo it's` does not, nor does the harmless `it's clean` (the cost). Bytes
    that are no text are refused. A control key passes, and one typed before a word is
    a space, as is a terminal escape sequence (an arrow key, the marks of a bracketed
    paste), so it hides no `rm` (Enter, \\r, ends a line). Ceilings: a line split over
    two calls; editing keys are not played; an unreadable ledger write or ask; a
    worker's waste.sh line outside a ledger repo; code typed into a running Python
    (`os.remove('x')`, `open('pm/ledger.jsonl', 'w')`), as for code on stdin."""
    raw: str = _field(data, "tool_input", "bytesBase64")
    text: str = _field(data, "tool_input", "text")
    if not raw and not text:
        return 0
    ledger: bool = _ledger_root(_project(data)) is not None
    if ledger and _teammate(data):
        return _deny(VIBE_TYPED)
    if raw:
        import base64  # only this call pays for it

        try:
            text += base64.b64decode(raw, validate=True).decode("utf-8")
        except ValueError:  # no base64 (binascii.Error), or no UTF-8
            return _deny(VIBE_BYTES)
    line: str = re.sub(
        r"\x1b(?:\[[0-?]*[A-Z~]|O[A-Z])|[\x00-\x08\x0b-\x1f\x7f]", " ",
        text.replace("\r", "\n"),
    )
    kind, why, _, loses = _verdict(line, False, ledger)
    if kind == "ledger":
        return _deny(_guarded_reason(why))
    if kind == "deny" or (kind == "unread" and re.search(BIG_DEL, line, re.A)):
        return _delete_deny()
    return _deny(why, "ask", loses) if kind == "ask" else 0


def _vibe_count(data: dict[str, object]) -> int | None:
    """How often Vibe compacted this session (V17): `compaction_count` in <transcript_
    path>/generations/<generation of CURRENT>/checkpoint.json. An internal format of
    Vibe 3.2.3 (V20): None when anything there is missing or looks different."""
    store: str = _field(data, "transcript_path")
    if not store:
        return None
    try:
        now: dict[str, object] | None = _json_obj(Path(store, "CURRENT").read_bytes())
        name: str = _field(now or {}, "generation")
        if not re.fullmatch(r"[0-9]+", name):
            return None
        state: dict[str, object] | None = _json_obj(
            Path(store, "generations", name, "checkpoint.json").read_bytes()
        )
    except OSError:
        return None
    n: object = (state or {}).get("compaction_count")
    return n if type(n) is int and n >= 0 else None  # a bool is an int too


def _vibe_compacted(data: dict[str, object], start: bool = False) -> bool:
    """The session was compacted since the last call (W5, D-511: Vibe has no event for
    it). The count is kept in <cache>/research-kit/vibe/count-<session id>.json; none
    kept (an old session) or a lower one now (a rewind) only stores it. At `start` a
    kept count below Vibe's stays as it is: compacted, quit and resumed, the session
    is told with its next prompt, once (D-524). Every prompt writes the count, so a
    session in use is not pruned; one resumed after 30 days counts as old. A count
    that cannot be stored is no news: better silent than the same text with every
    prompt."""
    n: int | None = _vibe_count(data)
    path: Path | None = _cache_file("vibe", "count-", _field(data, "session_id"))
    if n is None or path is None:
        return False
    kept: object = _cached(path).get("count")
    news: bool = isinstance(kept, int) and n > kept
    if (start and news) or not _write_json(path, {"count": n}):
        return False
    return news


def _cached(path: Path) -> dict[str, object]:
    """The JSON object of a cache file; {} when there is none to read."""
    try:
        return _json_obj(path.read_bytes()) or {}
    except OSError:
        return {}


def _vibe_record(data: dict[str, object], lead: str) -> bool:
    """K1: <cache>/research-kit/vibe/<RK_VIBE_PID>.json = {"session": `lead`}, written
    when it differs: ledger.vibe_session finds it from Vibe's shell, whose parent the
    same process is (V15). True when the file names `lead` now."""
    pid: str = os.environ.get("RK_VIBE_PID", "")
    path: Path | None = _cache_file("vibe", "", pid)
    if not (lead and path and re.fullmatch(r"[1-9][0-9]*", pid)):
        return False
    return _cached(path).get("session") == lead or _write_json(path, {"session": lead})


def _vibe_prune() -> None:
    """At session start: the records of processes that no longer run go, and what is
    older than 30 days (`_prune_kit_states`, which the other start path never reaches
    for this folder)."""
    path: Path | None = _cache_file("vibe", "", "0")
    if path is None:
        return
    _prune_kit_states(path.parent)
    if WINDOWS:  # os.kill(pid, 0) is no test there: it signals the process
        return
    for f in path.parent.glob("*.json"):
        if not re.fullmatch(r"[0-9]+", f.stem):
            continue
        try:
            os.kill(int(f.stem), 0)
        except (ProcessLookupError, OverflowError, ValueError):  # gone, or no pid
            with contextlib.suppress(OSError):
                f.unlink()
        except OSError:  # it runs, under another user
            continue


def _vibe_main(event: str) -> int:
    """`rk hook <event> vibe`: reads Vibe's input once, records the session, runs the
    handlers on the translated input and prints one JSON object in Vibe's form, or
    nothing (V7): {"decision": "deny", "reason"} for a tool call; else {"hook_specific_
    output": {"additional_context"}, "system_message"}, each when there is one. A
    prompt after a compaction gets the state file and the compaction text first. Input
    that is no JSON object: no opinion. A crash prints nothing: the launcher refuses."""
    raw: dict[str, object] | None = _stdin_json()
    if raw is None:
        return 0
    data: dict[str, object] = _vibe_in(raw)
    _GIVEN[:] = [data]
    sid: str = _field(data, "session_id")
    lead: str = _field(data, "parent_session_id") if _field(data, "agent_id") else sid
    if lead.startswith("child-"):  # a worker's worker: its lead is not named here
        lead = ""
    given: str = os.environ.get("RK_SESSION_ID", "").strip()  # rk in Vibe's shell too
    # what the shell Vibe was started from left is no session or project of ours, for
    # the handlers and for each rk they run
    for var in (*SID_CHAIN, "CLAUDE_PROJECT_DIR"):
        os.environ.pop(var, None)
    if lead:
        os.environ["RK_SESSION_ID"] = lead
    if event == "start":
        _vibe_prune()  # before the record: an old one of this process is written anew
    kept: bool = _vibe_record(data, lead)
    events: list[str] = [event]
    if event == "start":
        _vibe_compacted(data, start=True)  # says nothing: the next prompt does (D-524)
    elif event == "prompt" and _vibe_compacted(data):
        events = ["pre-compact", "post-compact", "prompt"]
    elif event == "pre-tool":
        tool: str = VIBE_TOOLS.get(_field(raw, "tool_name"), "")
        # a question is stopped only when a search in Vibe's shell counts for this
        # session: rk there takes an RK_SESSION_ID, else the record (`_counts_for`)
        if not tool or (
            tool == "AskUserQuestion" and not (given == lead if given else kept)
        ):
            return 0
    found: list[tuple[str, str, str]] = []
    for e in events:
        buf: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _dispatch(e)
        found.append(_vibe_texts(buf.getvalue()))
    reason, context, message = (
        "\n".join(x for x in part if x) for part in zip(*found)
    )
    out: dict[str, object] = {}
    if event == "pre-tool":
        if reason:
            out = {"decision": "deny", "reason": reason}
    else:
        if context:
            out["hook_specific_output"] = {"additional_context": context}
        if event == "start" and context and not message:  # the visible sign (W2)
            name: str = f"research-kit {_plugin_version()}".rstrip()
            message = f"{name}: session start block loaded"
        if message:
            out["system_message"] = message
    if out:
        print(json.dumps(out))
    return 0


# ---- main ---------------------------------------------------------------------


def _utf8_stdio() -> None:
    """Claude Code reads hook output as UTF-8; a Windows pipe defaults to the code page
    (cp1252), which cannot print most ledger titles (Python 3.14 and older), and to
    \\r\\n, whose \\r the launcher's bash would pass on."""
    for s in (sys.stdout, sys.stderr):
        if isinstance(s, io.TextIOWrapper):
            s.reconfigure(encoding="utf-8", errors="replace", newline="\n")


# PreToolUse, by tool_name (m14, arch4 I5): the tools of the ledger guard's matcher;
# Bash, PowerShell or none named (the 0.3.1 guard rows send none) go to the delete
# guard; Codex's apply_patch and CODEX_TEAM_TOOLS to theirs (W3); opencode's tools
# (0.3.4 W3: its names never collide with the other two's): edit, write, subagent and
# question to the ledger guard, shell to the delete guard, patch and Code Mode's own
# tools to theirs; any other tool: no output
LEDGER_TOOLS: frozenset[str] = frozenset({
    "Agent", "SendMessage", "Edit", "Write", "MultiEdit", "AskUserQuestion",
    "edit", "write", "subagent", "question",
})
SHELL_TOOLS: frozenset[str] = frozenset({"", "Bash", "PowerShell", "shell"})
OPENCODE_FILE_TOOLS: frozenset[str] = frozenset({"edit", "write"})
HANDOFF_EVENTS: dict[str, str] = {
    "start": "start", "pre-compact": "pre", "post-compact": "post",
}
# Claude Code's and Codex's SubagentStart / SubagentStop: a teammate's session record
TEAMMATE_EVENTS: tuple[str, ...] = ("subagent-start", "subagent-stop")
EVENTS: tuple[str, ...] = (
    "start", "pre-compact", "post-compact", "prompt", "pre-tool", *TEAMMATE_EVENTS
)


def main(argv: list[str]) -> int:
    """`rk hook <event>` (D-421): the hook's output, exit 0; exit 2 for an unknown
    event (the launcher then shows its notice and, for pre-tool, refuses on its own);
    after an exception CRASHED or CRASHED_REFUSED, and what _crashed prints.
    Under Codex, plain text whose first non-space character is `[` gets `# ` in front:
    Codex parses stdout starting with `[` or `{` as JSON and drops our text (T8 live
    run); our JSON output starts with `{` and passes untouched. `rk hook <event> vibe`
    is Mistral Vibe's call (K2), the only one with a second word; under RK_HARNESS=vibe
    a call without it exits 2 as well."""
    _START[:] = [time.monotonic()]  # HOOK_BUDGET counts from here
    _ANSWERED[0] = False
    _utf8_stdio()
    run: Callable[[str], int] = _dispatch
    event: str = argv[0] if len(argv) == 1 and not _vibe() else ""
    if argv[1:] == ["vibe"] and argv[0] in EVENTS:
        os.environ["RK_HARNESS"] = "vibe"
        run, event = _vibe_main, argv[0]
    buf: io.StringIO = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc: int = run(event)
    except Exception as e:  # noqa: BLE001 - a fault of rk must not stop the user
        return _crashed(e, event)
    out: str = buf.getvalue()
    sys.stdout.write(
        "# " + out if _codex() and out.lstrip().startswith("[") else out
    )
    return rc


# The exit codes of a hook that crashed, which the launcher (rk-hook.sh) knows: the tool
# call goes through unchecked, or it stays refused. An older launcher refuses at both
CRASHED: int = 70
CRASHED_REFUSED: int = 71
# After a crash only the text of a command is left to judge it by: the words of what
# the guard refuses or asks about, and the files only rk writes. Rather too many
CRASH_WORDS: re.Pattern[str] = re.compile(
    r"\b(rm|rd|ri|del|erase)(Sync)?\b|rmdir|rmtree|unlink|rimraf|srm|remove|delete|clean|prune"
    r"|teardown|reset|stash|checkout|restore|switch|branch|waste\.sh"
    r"|ledger|status\.md|viewer|inbox", re.I,
)


def _crashed(error: Exception, event: str) -> int:
    """The hook of `event` ended in `error`: print which exception it was and where (one
    line, for the launcher's message; not its text, which may hold a path of the user),
    the traceback on stderr."""
    import traceback

    traceback.print_exception(type(error), error, error.__traceback__)
    # the last place in this file says more than the one in a library it called
    place: traceback.FrameSummary = [
        f for f in traceback.extract_tb(error.__traceback__)
        if os.path.basename(f.filename) == "hook.py"
    ][-1]
    print(f"{type(error).__name__} in {place.name}, hook.py line {place.lineno}")
    if event != "pre-tool":
        return CRASHED
    try:
        refused: bool = _stays_refused()
    except Exception:  # noqa: BLE001 - what cannot be judged is not let through
        refused = True
    return CRASHED_REFUSED if refused else CRASHED


def _stays_refused() -> bool:
    """Whether a tool call must not go through after a crash of its guard: a teammate's,
    one the guard had already answered, a command with one of CRASH_WORDS,
    an edit of a file only rk writes, and one whose input could not be read. Every other
    call of the user or lead goes through, a team brief too."""
    data: list[dict[str, object]] = _GIVEN if _vibe() else _INPUT
    if not data or _ANSWERED[0] or _teammate(data[0]):
        return True
    tool: str = _field(data[0], "tool_name")
    if tool in LEDGER_TOOLS or tool in CODEX_TEAM_TOOLS:
        path: str = _file_path(data[0])
        return bool(guarded_file(path) or guarded_file(os.path.realpath(path)))
    if AUTOMATION_RE.fullmatch(tool) or _field(data[0], "tool_input", "bytesBase64"):
        return True  # it runs later, or cannot be read
    text: str = "\n".join([tool, *_strings(data[0].get("tool_input"))])
    if tool in ("apply_patch", "patch"):  # its headers, not the lines it writes
        text = "\n".join(" ".join(head) for head in PATCH_HEAD_RE.findall(text))
    bare: str = re.sub(r"\\\n|[\\'\"`]", "", text)  # r''m and r\m run rm
    return any(
        CRASH_WORDS.search(t) or any(_hit(a, t) and _hit(b, t) for a, b in PS_PAIRS)
        for t in (text, bare)
    )


def _pre_tool(data: dict[str, object] | None) -> int:
    if data is not None and (_opencode() or _vibe()) and _field(data, "agent_id"):
        _note_session(data, teammate=True, once=True)  # a child's first call
    tool: str = _field(data, "tool_name") if data is not None else ""
    # C16: no prompt inside opencode's Code Mode, so every ask there is a deny
    _NO_PROMPT[0] = _opencode() and data is not None and data.get("codemode") is True
    if _NO_PROMPT[0] and (
        tool == "opencode_worktree_remove" or AUTOMATION_RE.fullmatch(tool)
    ):
        return opencode_codemode_guard(data)
    if tool in LEDGER_TOOLS:
        return ledger_guard(data)
    if tool == "process.write" and data is not None and _vibe():
        return _vibe_write_guard(data)
    if tool == "apply_patch":
        return guard_patch(data)
    if tool == "patch":
        return opencode_patch_guard(data)
    if tool in CODEX_TEAM_TOOLS:
        return codex_team_guard(data)
    return guard_delete(data) if tool in SHELL_TOOLS else 0


def _dispatch(event: str) -> int:
    if event == "pre-tool":
        data: dict[str, object] | None = _stdin_json()
        mark: Path | None = None if data is None else _mark_path(data)
        # no mark (one stat): the guards print as ever
        if data is None or mark is None or not os.path.exists(mark):
            return _pre_tool(data)
        buf: io.StringIO = io.StringIO()
        rc: int = 1
        try:
            with contextlib.redirect_stdout(buf):
                rc = _pre_tool(data)
        finally:  # a guard that ends early keeps its answer
            out: str = buf.getvalue()
            sys.stdout.write(_with_mark(out, data) if rc == 0 else out)
        return rc
    if event in HANDOFF_EVENTS:
        return handoff(HANDOFF_EVENTS[event])
    if event == "prompt":
        return prompt()
    if event in TEAMMATE_EVENTS:  # no output: the record only
        _note_session(_hook_input(), teammate=True)
        return 0
    print("usage: rk hook " + "|".join(EVENTS) + " [vibe]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
