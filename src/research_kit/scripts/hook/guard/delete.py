"""The verdict on a shell line: deletes, lost work, ledger writes, a commit.

`guard_delete`, which asks for it, is in calls.py.
A part of the hooks: __init__.py lists all of them.

`_verdict` hands the line to a `_Judge`. It reads the line (`_Line`), walks its commands
and looks each one up by its command word: PROGRAMS says what a program does or runs,
GIT the same for the subcommands of git. `_Commits` follows what a git commit on the
line would hold. In doubt a line is refused or asked about, never passed.
"""

from __future__ import annotations

import ast
import contextlib
import ntpath
import operator
import os
import re
import shlex
import time
from collections.abc import Callable, Iterator
from itertools import accumulate
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import hook
from research_kit.scripts.hook import guard
from research_kit.scripts.ledger import git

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
# (DB-201) as <cmd>; so are fd -x|-X, trap, su -c, git submodule foreach, git rebase -x
# and the tools of RUN_VERBS (poetry run, conda run, mise exec); tar --remove-files;
# asks: git worktree remove, branch -d, reset --hard, stash drop / clear, rk teardown
# --run (I2, T-303: its plan, without --run, gets no opinion), and git checkout of
# paths or -f, git restore, git switch -f / --discard-changes when git status shows a
# change they would overwrite (DB-260: _overwritten, _would_lose; with --ours /
# --theirs only a change outside the index of a file with no conflict, DB-262). Ceiling
# (D-264, DB-100): git checkout <file> where the folder is unknown, inside bash -c or
# ssh and after a cd that _cd_to or _Line.follow does not follow (there only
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

SHELL_C: re.Pattern[str] = re.compile(r"-[A-Za-z]*c[A-Za-z]*")  # -c, -lc, -xc
PYDEL: re.Pattern[str] = re.compile(
    r"rmtree|os\.remove|os\.unlink|os\.rmdir|\.unlink\(|\.rmdir\("
)
# DB-135: node / perl code that deletes (also an argument of a script: every word)
NODE_DEL: str = r"\b(rm|rmdir|unlink)(Sync)?\s*\("
PERL_DEL: str = r"\b(unlink|rmdir|rmtree|remove_tree)\b"
PS_DELETERS: frozenset[str] = frozenset({"remove-item", "ri", "rd", "del", "erase"})
DEPTH: int = 8  # bash -c / eval / heredoc levels judged again
CAP: int = 2000  # above it the waste.sh read-only exception is not tried (deny)

# ---- constants: a heredoc that is only text -----------------------------------------

# a heredoc body is data when the line has only these (each by its bare name), sed -n
# that prints, rk ledger commands and Python code that _py_harmless knows: none of them
# runs a file the line wrote (DB-291). Not sort, diff and rg: an option of theirs starts
# a program
SHOWS: frozenset[str] = hook.constants.TEXT_ONLY | {
    "egrep", "fgrep", "cut", "date", "uptime", "pwd", "sleep", "stat", "which",
}
GLOB_WORD: re.Pattern[str] = re.compile(r"[*?\[(]|^=")  # ... or matches; zsh: =rk
# What sets a variable, or gives a word that its text does not show: ${x:=a}, ${x@P},
# zsh's ${(e)x} (any ${ } but ${x}, ${x:-a}, ${x%a} and ${x#a}), $(( )), $[ ], $_ (the
# last word of the command before) and a $'\x2d' escape. No line with one is _harmless
ODD_WORD: re.Pattern[str] = re.compile(
    r"\$(?:\(\(|\[|[~=^]*_(?!\w)|'(?:[^'\\]|\\[nt\\'\"])*\\(?![nt\\'\"])"
    r"|\{(?!(?!_\W)[A-Za-z_]\w*(?:\}|:?-|[%#])))"
)
# test's options that evaluate their word as arithmetic or as a variable's name
TEST_EVAL: frozenset[str] = frozenset({
    "-v", "-R", "-t", "-eq", "-ne", "-lt", "-le", "-gt", "-ge",
})
# the rk commands that write the ledger at most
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

# ---- constants: git -----------------------------------------------------------------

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
# git status --porcelain codes of an unmerged file (a conflict --ours / --theirs settle)
UNMERGED: frozenset[str] = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})
# a word that git checkout can only read as a path, in any folder: it starts with :, /,
# \, a drive (C:/) or . (but ...main is a commit), ends with /, or holds a glob or a
# {a,b} list
PATH_WORD: re.Pattern[str] = re.compile(
    r"^[:/\\]|^[A-Za-z]:[/\\]|^\.(?!\.\.)|/$|[*?[]|\{[^{},]*,[^{}]*\}"
)
# long options of git clean, git rm, git worktree prune and rsync that take no value:
# the word after one of them is an option or operand of its own (_dry_run)
DRY_FLAGS: frozenset[str] = frozenset({
    "--archive", "--cached", "--checksum", "--compress", "--del", "--delete",
    "--delete-after", "--delete-before", "--delete-delay", "--delete-during",
    "--delete-excluded", "--force", "--human-readable", "--ignore-unmatch",
    "--interactive", "--itemize-changes", "--progress", "--quiet", "--recursive",
    "--remove-source-files", "--stats", "--verbose",
})

# ---- constants: the commit guard ----------------------------------------------------

# the file no commit holds alone, as git names it (_Commits.commit).
# ponytail: a ledger in a subfolder of the git repo is not watched; compare with that
# folder's name when a project keeps one there
LEDGER_FILE: str = "pm/ledger.jsonl"
COMMIT_DENY: str = (
    "This commit would hold only pm/ledger.jsonl. The ledger is never committed "
    "alone: leave it as it is and commit it together with the next work commit. If a "
    "git pull stops over it, run the same pull with --autostash."
)
COMMIT_TIME: float = 3.0  # seconds all git calls of the commit guard share on a line
# what a commit that names no task adds to the call (_Commits._task, D-645); an id in
# its first line and in the branch t/T-n by the rule of the commit-msg hook
# (git.commits.HOOK):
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
COMMIT_LETTERS: str = "aioqvsne"  # its short options without a value
COMMIT_VALUE_LETTERS: str = "mFCctSu"  # with one; -S and -u only in the same word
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
# commands that change no file git could commit (with TEXT_ONLY and CD_WORDS)
QUIET: frozenset[str] = frozenset({
    "[", "date", "export", "pwd", "set", "sleep", "test", "which",
})

# ---- constants: folders and programs ------------------------------------------------

# after one of these the folder of the rest of the line is unknown, unless it is a plain
# cd (_cd_to, DB-260); before the command word, env -C, sudo -D and GIT_DIR=... move git
# away for that command
CD_WORDS: frozenset[str] = frozenset({
    "cd", "pushd", "popd", "chdir", "sl", "set-location", "push-location",
    "pop-location",
})
AWAY: re.Pattern[str] = re.compile(r"-[A-Za-z]*[CD]|--c|GIT_(DIR|WORK_TREE)=")
# options that take the next word as their value (_after_options)
SSH_ARG: frozenset[str] = frozenset(f"-{c}" for c in "BbcDEeFIiJLlmOoPpQRSWw")
WATCH_ARG: frozenset[str] = frozenset({"-n", "--interval"})
FIND_EXEC: frozenset[str] = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# fd's -x / -X, also behind other letters (none that takes a value) or with the command
# in the same word; that word is the group
FD_EXEC: re.Pattern[str] = re.compile(
    r"(?:--exec(?:-batch)?(?:=|$)|-[^-eEtdSocjCxX]*[xX])(.*)", re.S
)
# rsync's short options that take no value, and its options that delete (--del is
# --delete-during)
RSYNC_FLAGS: str = "0468aAbcCdDEFgHhiIJkKlLmNoOpPqrRsStuUvWxXyz"
RSYNC_DEL: tuple[str, ...] = (
    "--delete", "--remove-source-files", "--remove-sent-files",
)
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
# I2 (T-303): the ask text of rk teardown --run (no closing ".": _verdict adds it)
TEARDOWN_ASK: str = (
    "removes the worktrees and branches that rk teardown lists as REMOVE (task "
    "finished, branch on the base, worktree clean) and the ignored files in them; "
    "run it without --run to see the list"
)

# ---- constants: a text that is not read as words ------------------------------------

# in a line over MAX_CMD, most often a file's text, "a clean run" is no delete: clean,
# prune and remove count behind git (or as Python's call) only
LONG_DEL: str = (
    rf"(^|[^\w.-])({hook.constants.DEL_WORDS}|--remove-files)\b|(rm|rmdir|unlink)Sync\b"
    rf"|{PYDEL.pattern}|\bremove\s?\("
    r"|\bgit\b(?:\\\n|[^\n;|&]){0,200}\b(clean|prune|remove)\b"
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
# PowerShell run by another word (powershell / pwsh with -Command or a positional
# command, iex, [scriptblock]::Create: DB-100 m5) around a delete word
PS_WRAP: str = (
    r"(?i)(^|[^\w.-])(powershell(\.exe)?|pwsh(\.exe)?|iex|invoke-expression"
    r"|\[scriptblock\]::create)\b"
)
PS_WORD: str = r"(?i)(^|[^\w.-])(remove-item|ri|rm|rmdir|rd|del|erase)(\s|$|[;|&)}'\"])"


# ---- words and options --------------------------------------------------------------


def _flag(word: str, short: str, long: str) -> bool:
    """`word` is option `long`, or a short-option cluster holding one of `short`."""
    return word == long or (
        word[:1] == "-" and word[1:2] != "-" and any(c in short for c in word[1:])
    )


def _operands(words: list[str]) -> str:
    """The words that are no options, for an ask text; "?" for none."""
    return " ".join(w for w in words if not w.startswith("-")) or "?"


def _values(argv: list[str], short: str, long: str) -> list[str]:
    """The values that the option -`short` or `long` has in `argv`."""
    found: list[str | None] = [
        guard.shell._line_opt(a, argv[k + 1 : k + 2], short, long)[0]
        for k, a in enumerate(argv)
    ]
    return [v for v in found if v]


def _after_options(args: list[str], takes: frozenset[str]) -> list[str]:
    """`args` from the first word on that is no option; one in `takes` has the next word
    as its value."""
    i: int = 0
    while i < len(args) and args[i][:1] == "-":
        i += 2 if args[i] in takes else 1
    return args[i:]


def _runs_py(c: guard.shell._Cmd, win: bool) -> bool:
    """The command word of `c` is a Python."""
    return bool(c.argv) and guard.shell._is_py(guard.shell._name(c.argv[0], win), win)


# ---- the files a command writes -----------------------------------------------------


def _files(c: guard.shell._Cmd, win: bool) -> list[str]:
    """Every file `c` writes, by a redirection or as an operand, as it is written."""
    return [*c.targets, *_written(c.argv, win)]


def _written(argv: list[str], win: bool) -> list[str]:
    """The operands a command writes or moves (hunt finding 6): the files of tee,
    truncate, sponge, patch, sed -i, perl -i and awk -i inplace, every mv operand, the
    last operand of cp / ln / install / rsync, dd's of=, the -o of sort, curl and patch.
    That last operand, or -t's value, may be a folder, so each source's name in it is
    there too. Redirections are _Cmd.targets."""
    if not argv:
        return []
    name: str = guard.shell._name(argv[0], win)
    ops: list[str] = [a for a in argv[1:] if a[:1] != "-"]
    if name in ("cp", "mv", "ln", "install", "rsync"):
        return _copies(name, argv, ops)
    if name == "dd":
        return [a[3:] for a in argv[1:] if a.startswith("of=")]
    if name in ("sort", "curl"):
        return _values(argv, "o", "--output")
    if name == "patch":
        return ops + _values(argv, "o", "--output")
    if name in ("tee", "truncate", "sponge") or _in_place(name, argv):
        return ops
    return []


def _copies(name: str, argv: list[str], ops: list[str]) -> list[str]:
    """What a copy or move with the operands `ops` writes: its last operand, and each
    name in every folder that may be the target; mv changes every operand."""
    folders: list[str] = ops[-1:]
    if name != "rsync":  # its -t keeps the times
        folders += _values(argv, "t", "--target-directory")
    names: list[str] = [re.split(r"[/\\:]", op)[-1] for op in ops]
    copies: list[str] = [f"{d}/{n}" for d in folders for n in names]
    return (ops if name == "mv" else ops[-1:]) + copies


def _in_place(name: str, argv: list[str]) -> bool:
    """A sed, perl or awk that writes its result back into the files it reads."""
    if name == "sed":
        return any(
            a.startswith("--in-place") or _flag(a, "i", "--in-place") for a in argv[1:]
        )
    # the rest of the word after -M, -m, -I, -e or -E is its value: -Mstrict; one word
    # may hold several options: '-w -i'
    if name == "perl":
        return any(re.match(r"-[^MmIeE]*i", a) for a in argv[1:])
    return name == "awk" and any(
        os.path.basename(lib).startswith("inplace")
        for lib in _values(argv, "i", "--include")
    )


def _guarded_at(path: str, team: bool = False) -> str | None:
    """guarded_file of `path`, or of the file that its links lead to."""
    return hook.base.guarded_file(path, team) or hook.base.guarded_file(
        os.path.realpath(path), team
    )


def _guarded_name(path: str, team: bool = False) -> str | None:
    """guarded_file of a file whose folder is not known, by its name alone: as if it lay
    where rk keeps its own (fails closed)."""
    name: str = ntpath.basename(path)
    return hook.base.guarded_file(f"pm/{name}", team) or hook.base.guarded_file(
        f"pm/stages/s/{name}", team
    )


# ---- the folders of a line ----------------------------------------------------------


def _cd_to(words: list[str], cwd: str) -> str:
    """The folder a plain `cd <word>` in `cwd` leads to: one literal word, ~ or ~/...
    read as $HOME; it may not exist yet (the caller treats that as a cd that may fail,
    D-543). "" (unknown) for any other `words`, or from an unknown `cwd` unless the
    word is absolute. `..` is cut from the text, as cd does it. ponytail: a quoted "~"
    reads as $HOME too (the words come unquoted)."""
    to: str = words[1] if len(words) == 2 and words[0] == "cd" else ""
    if to == "~" or to.startswith("~/"):
        to = os.path.expanduser(to)
    if (
        to[:1] in ("", "-")
        or hook.constants.SHELL_WORD.search(to)
        or not (cwd or guard.shell._absolute(to))
    ):
        return ""
    return os.path.normpath(os.path.join(cwd, hook.base._drive(to)))


def _folders(cmds: list[guard.shell._Cmd], cwd: str) -> list[str]:
    """The folders a command of the line may run in: `cwd` and where its cds lead to
    from there; "" among them: unknown."""
    at: list[str] = [cwd]
    for c in cmds:
        if c.argv and c.argv[0] in CD_WORDS:
            at = list(dict.fromkeys([*at, *(_cd_to(c.words, d) for d in at)]))
            if len(at) > 50:
                return [""]
    return at


# ---- a heredoc that is only text ----------------------------------------------------


def _writes(cmds: list[guard.shell._Cmd], win: bool, cwd: str) -> tuple[bool, bool]:
    """(whether a file that the line writes may be a program it calls, whether all its
    files are .md files outside .git, which no git config names as a program). Links
    are followed, of a file, its folders and a called program. A Python shows no
    file: a string in its code that names a called program counts, and its line never
    writes notes alone. A word the shell still changes is no note."""
    calls: set[str] = _called(cmds, win)
    at: list[str] = _folders(cmds, cwd)
    own: bool = _printf_runs(cmds)
    notes: bool = True
    for c in cmds:
        for f in _files(c, win):
            # >&2, >&-, >/dev/null
            if f.isdigit() or f == "-" or hook.constants.DEVICE.fullmatch(f):
                continue
            ends: list[str] = _ends(f, at)
            own = own or _may_call(f, calls) or any(
                os.path.basename(p).lower() in calls for p in ends
            )
            notes = notes and bool(ends) and all(
                p.endswith(".md") and ".git" not in p.split(os.sep) for p in ends
            )
        if _runs_py(c, win):
            notes = False
            own = own or any(_py_names(b, calls) for b in c.bodies)
    return own, notes


def _called(cmds: list[guard.shell._Cmd], win: bool) -> set[str]:
    """The names of the programs that the commands call, and of the files these lead
    to."""
    import shutil

    calls: set[str] = set()
    for word in {c.argv[0] for c in cmds if c.argv}:  # each looked up once
        at_path: str = os.path.realpath(shutil.which(word) or word)
        calls |= {guard.shell._name(word, win), os.path.basename(at_path).lower()}
    return calls


def _printf_runs(cmds: list[guard.shell._Cmd]) -> bool:
    """A printf may run a command of the line: printf *\\ * takes a file named
    -va[$(cmd)] for its -v, and bash runs cmd."""
    return any(
        c.words[:1] == ["printf"] and "".join(c.words[1:2])[:1] in ("*", "[")
        for c in cmds
    ) and any(
        "$(" in a or "`" in a or hook.constants.PY.fullmatch(a)
        for c in cmds for a in [*c.words, *c.targets]
    )


def _ends(f: str, at: list[str]) -> list[str]:
    """Where the written word `f` may end up from the folders `at`; [] when that is not
    known."""
    if hook.constants.SHELL_WORD.search(f) or GLOB_WORD.search(f):
        return []
    if "" in at and not guard.shell._absolute(f):
        return []
    return [os.path.realpath(os.path.join(d, hook.base._drive(f))) for d in at]


def _may_call(f: str, calls: set[str]) -> bool:
    """The last name of the written word `f` may be one of `calls`: as it stands, or,
    where the shell still changes it, by the literal end that is left ($F.txt: no)."""
    if not (hook.constants.SHELL_WORD.search(f) or GLOB_WORD.search(f)):
        return os.path.basename(f).lower() in calls
    # zsh: =rk is rk's path, $F:s,a,b, changes the value; {rk,x.y} is two words
    if f[:1] == "=" or "{" in f or (":" in f and ("$" in f or hook.constants.SUB in f)):
        return True
    last: str = re.sub(r"\$\w+", "$", f).rsplit("/", 1)[-1].lower()
    end: str = re.split(rf"[$`}}*?()~{hook.constants.SUB}\[\]]", last)[-1]
    return last in calls if end == last else any(n.endswith(end) for n in calls)


def _py_names(text: str, calls: set[str]) -> bool:
    """A string of the Python code `text` ends in a name of `calls` ("venv/bin/rk").
    Limit: a name put together from pieces ("r" + "k") is not seen."""
    tree: ast.AST | None = guard.shell._py_tree(text)
    return tree is not None and any(
        os.path.basename(os.fsdecode(n.value)).lower() in calls
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes))
    )


def _harmless(c: guard.shell._Cmd, notes: bool) -> bool:
    """`c` runs nothing that its line wrote or that a heredoc holds: SHOWS, a printing
    sed -n, what HARMLESS allows, or an isolated Python. When the line writes `notes`
    alone (_writes) also what starts git. No assignment, wrapper or path before the
    command word. Limit: a file that the line writes into Python's own folders (a .pth
    in site-packages) is loaded by the next Python of the line, -I or not, rk too."""
    w: list[str] = c.words
    if not w or w != c.argv:
        return False
    if w[0] in HARMLESS:
        return HARMLESS[w[0]](w, notes)
    if w[0] == "sed":
        return guard.team._reads(w)
    return w[0] in SHOWS or _harmless_python(c)


def _harmless_python(c: guard.shell._Cmd) -> bool:
    """A Python (-I: no module from the folder) whose only input is one heredoc of
    harmless code (not `reads`: zsh feeds a pipe and a heredoc both to it)."""
    return (
        bool(hook.constants.PY.fullmatch(c.words[0]))
        and c.words[1:] in (["-I"], ["-I", "-"])
        and not c.reads
        and len(c.bodies) == 1
        and isinstance(c.bodies[0], guard.shell._Raw)
        and guard.shell._py_harmless(c.bodies[0])
    )


def _harmless_printf(w: list[str], notes: bool) -> bool:
    """No printf -v, which sets a variable, also from a word not yet read."""
    if w[1:2] == ["--"]:
        return True
    first: str = "".join(w[1:2])
    # with a blank it is no -v ('- done', '[ok] all'), but for -va[$(rm f)]
    return not re.match(rf"[-{{$*?\[{hook.constants.SUB}]", first) or bool(
        re.search(r"\s", first)
        and re.match(rf"-[^v{{$*?\[`{hook.constants.SUB}]|[*\[]", first)
    )


def _harmless_test(w: list[str], notes: bool) -> bool:
    """A test that evaluates no subscript: -v and -eq do, a[$(cmd)]."""
    return not any("$(" in a or "`" in a or "{" in a for a in w) and not (
        any("$" in a or hook.constants.SUB in a for a in w)
        and any(a in TEST_EVAL for a in w)
    )


def _harmless_git(w: list[str], notes: bool) -> bool:
    """A git of GIT_TEXT on a line that writes notes alone; not git log
    --output=<file>, which writes one that _writes does not see."""
    return notes and guard.shell._text_only(w, False) and not any(
        "--ou" in a or "{" in a for a in w
    )


def _harmless_rk(w: list[str], notes: bool) -> bool:
    """An rk ledger command; one that starts git (RK_GIT, set --commit) and RK_NOTES
    only on a line that writes notes alone."""
    if not w[1:2] or w[1] not in RK_LEDGER | RK_NOTES:
        return False
    return notes or not (  # set --commit, also from a word not yet read
        w[1] in RK_GIT | RK_NOTES
        or any(a.startswith("--c") for a in w[2:])
        or (
            w[1] == "set"
            and any(re.search(rf"[$`{{*?\[{hook.constants.SUB}]", a) for a in w)
        )
    )


# the words of a command, whether its line writes notes alone -> it is harmless
HARMLESS: dict[str, Callable[[list[str], bool], bool]] = {
    "printf": _harmless_printf,
    "test": _harmless_test,
    "[": _harmless_test,
    "git": _harmless_git,
    "rk": _harmless_rk,
}


# ---- what a command would delete or overwrite ---------------------------------------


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
        if (
            hook.constants.SHELL_WORD.search(w)
            or w.startswith("--no")
            or (value and w == "--")
        ):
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
            dry, value = _dry_letters(w[1:], flags)
            found = found or dry
    return found


def _dry_letters(letters: str, flags: str) -> tuple[bool, bool]:
    """(an n is among the short options `letters`, the next word may be the value of the
    last one). What follows a letter not in `flags` is its value."""
    found: bool = False
    for k, letter in enumerate(letters, 1):
        if letter == "n":
            found = True
        elif letter not in flags:
            return found, k == len(letters)
    return found, False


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


def _overwritten(
    call: hook.base.Call, sub: str, words: list[str], cwd: str, fed: bool
) -> tuple[list[str] | None, bool]:
    """The paths whose files `git <sub> <words>` (checkout, restore or switch, in
    `cwd`) overwrites: [] for every tracked file, None for no file (it switches or
    creates a branch, changes the index only); and whether it settles a conflict
    (--ours / --theirs: see _would_lose). `fed`: xargs adds words, so the paths are
    unknown: every file."""
    opts, ops, after = _checkout_words(words)
    force: bool = _has(opts, "-f", "--force")
    settle: bool = _has(opts, "-2", "-3", "--ours", "--theirs")  # C9, DB-262
    if sub == "switch":
        return ([] if force or _has(opts, "--discard-changes") else None), False
    if sub == "restore":
        if _has(opts, "-S", "--staged") and not _has(opts, "-W", "--worktree"):
            return None, settle
        paths: list[str] = ops + (after or [])
    elif after is not None:  # what stands before -- is a commit
        paths = after
    else:  # git checkout <commit> <path>...: from the second word on always paths
        paths = ops if ops and _is_path(call, ops[0], cwd) else ops[1:]
    if fed or _has(opts, "--pathspec-from-file") or (force and not paths):
        return [], settle
    return paths or None, settle


def _checkout_words(
    words: list[str],
) -> tuple[list[str], list[str], list[str] | None]:
    """(the options, each short one on its own and a long one without =value; the
    operands; the words after --, None without a --) of a git checkout, restore or
    switch."""
    opts: list[str] = []
    ops: list[str] = []
    i: int = 0
    while i < len(words):
        w: str = words[i]
        i += 1
        if w == "--":
            return opts, ops, words[i:]
        if w[:2] == "--":
            opts.append(w.split("=", 1)[0])
            i += 1 if w in GIT_OVER_LONG else 0
        elif w[:1] == "-" and w != "-":
            for j, letter in enumerate(w[1:], 2):
                opts.append(f"-{letter}")
                if letter in GIT_OVER_SHORT:  # its value: the rest, else the next word
                    i += 0 if w[j:] else 1
                    break
        else:
            ops.append(w)
    return opts, ops, None


def _has(opts: list[str], *names: str) -> bool:
    """One of `opts` is an option of `names`, or a prefix git takes for a long one."""
    return any(o in names or guard.shell._long(o, names) for o in opts)


def _is_path(call: hook.base.Call, word: str, cwd: str) -> bool:
    """The first operand of a git checkout without -- is a path: from its text alone
    (PATH_WORD, find's {}), or it exists in `cwd` (known), itself or a file where one
    of its folders was, and names no commit (git switches to a branch docs although a
    folder docs exists)."""
    if word == "{}" or PATH_WORD.search(word):
        return True
    return bool(cwd) and _taken(cwd, word) and bool(
        _git_out(call, cwd, ["rev-parse", "-q", "--verify", word + "^{commit}"])[0]
    )


def _would_lose(
    call: hook.base.Call, paths: list[str], cwd: str, settle: bool = False
) -> bool:
    """A tracked file in `paths` (none, or one the shell still changes: in the whole
    tree) has uncommitted changes, or git cannot tell: the folder is unknown, git
    fails or takes over 2 s (DB-260). `settle` (--ours / --theirs, C9): the files
    come from the index, so an unmerged file (settled) and one changed only in the
    index lose nothing; any other change does (DB-262)."""
    if not cwd:
        return True
    if any(hook.constants.SHELL_WORD.search(p) for p in paths):
        paths = []
    rc, out = _git_out(
        call, cwd,
        ["status", "--porcelain", "-z", "--untracked-files=no", "--", *paths],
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
    rc, top = _git_out(call, cwd, ["rev-parse", "--show-toplevel"])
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


def _worktree_ask(target: str) -> str:
    """The ask text of `git worktree remove <target>` (also opencode's Code Mode
    opencode_worktree_remove)."""
    return (
        f"removes worktree {target} and the ignored files in it (git refuses if it "
        "has changed or untracked files); keeps files outside it"
    )


# ---- what git says ------------------------------------------------------------------


def _git_out(
    call: hook.base.Call, cwd: str, args: list[str], by: float = 0.0
) -> tuple[int, str]:
    """call.look of a reading git command in `cwd`, at most 2 s and, with `by` (a
    time.monotonic()), not past it: (124, '') then; it takes no lock a git of
    the user may wait for and starts no core.fsmonitor program (the line is not
    approved yet). ponytail: git status still runs a filter.<x>.clean the repo's config
    names, for a file whose time stamp changed."""
    left: float = min(2.0, by - time.monotonic()) if by else 2.0
    if left <= 0:
        return 124, ""
    return call.look(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", cwd, *args],
        left,
    )


def _changes(
    call: hook.base.Call, cwd: str, paths: list[str], by: float, new: bool = False
) -> dict[str, str] | None:
    """git status of `paths` in `cwd`: file name from the repo's top -> its two-letter
    code (`new`: untracked files too; a submodule by its commit, whatever the config
    ignores); None when git cannot tell (_git_out: 2 s, and not past `by`)."""
    rc, out = _git_out(call, cwd, [
        "status", "--porcelain", "-z", "--no-renames", "--ignore-submodules=dirty",
        f"--untracked-files={'all' if new else 'no'}", "--", *paths,
    ], by)
    return {e[3:]: e[:2] for e in out.split("\0") if e} if rc == 0 else None


# ---- the words of git add and git commit --------------------------------------------


class _CommitOption(NamedTuple):
    """One word of options of a git commit: whether -a and -i are in it, the option that
    has a value ("": none; a letter or --name) and that value (None: the next word)."""

    every: bool
    include: bool
    name: str = ""
    value: str | None = ""


class _CommitWords(NamedTuple):
    """The words of a git commit: -a, -i, its paths, its options with their values."""

    every: bool
    include: bool
    paths: list[str]
    values: list[tuple[str, str]]


def _commit_paths(words: list[str]) -> _CommitWords | None:
    """`git commit <words>`, read; None with an option that is not known (COMMIT_FLAGS,
    COMMIT_VALUE)."""
    every: bool = False
    include: bool = False
    paths: list[str] = []
    values: list[tuple[str, str]] = []
    i: int = 0
    while i < len(words):
        w: str = words[i]
        i += 1
        if w == "--":
            paths += words[i:]
            break
        if w[:1] != "-" or w == "-":
            paths.append(w)
            continue
        o: _CommitOption | None = _commit_option(w)
        if o is None:
            return None
        every = every or o.every
        include = include or o.include
        if o.name:
            values.append(
                (o.name, "".join(words[i:i + 1]) if o.value is None else o.value)
            )
            i += 1 if o.value is None else 0
    return _CommitWords(every, include, paths, values)


def _commit_option(w: str) -> _CommitOption | None:
    """The options in the word `w`; None when one is not known."""
    if w[:2] == "--":
        if not guard.shell._long(w, COMMIT_FLAGS + COMMIT_VALUE):
            return None
        every: bool = guard.shell._long(w, ("--all",))
        include: bool = guard.shell._long(w, ("--include",))
        if not guard.shell._long(w, COMMIT_VALUE):
            return _CommitOption(every, include)
        name, own, value = w.partition("=")
        return _CommitOption(every, include, name, value if own else None)
    for j, letter in enumerate(w[1:], 2):
        if letter in COMMIT_VALUE_LETTERS:  # its value: the rest, else the next word
            flags: str = w[1:j]
            rest: str | None = w[j:] or ("" if letter in "Su" else None)
            return _CommitOption("a" in flags, "i" in flags, letter, rest)
        if letter not in COMMIT_LETTERS:
            return None
    return _CommitOption("a" in w, "i" in w)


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
        if name == "m" or guard.shell._long(name, ("--message", "--trailer")):
            if "$" in value or (said is None and hook.constants.SUB in value):
                return ""
            value = value.replace(hook.constants.SUB, said or "")
            # git takes Task=T-7 too
            if name != "m" and guard.shell._long(name, ("--trailer",)):
                ends.append(value.replace("=", ":", 1))
            else:
                text.append(value)
        elif name == "F" or guard.shell._long(name, ("--file",)):
            body: str | None = _doc_text(bodies[0]) if len(bodies) == 1 else None
            if body is None:
                return ""
            text.append(body)
        # they take a -m beside them
        elif guard.shell._long(name, ("--fixup", "--squash")):
            return ""
    return "\n\n".join([*text, *ends]) if text else ""


def _doc_text(body: str) -> str | None:
    """A heredoc or here-string as its command gets it; None when the shell may change
    it first (an unquoted end word, <<-)."""
    if isinstance(body, guard.shell._Raw) or not re.search(
        rf"[$`\\\t{hook.constants.SUB}]", body
    ):
        return body
    return None


def _doc_sub(top: str, inner: list[guard.shell._Cmd]) -> str | None:
    """What the one $( ) of the line `top` gives, `inner` its commands, when it only
    shows a heredoc: git commit -m "$(cat <<'EOF' ...)". ponytail: None with a second
    $( ), backtick or ${ } on the line, since a SUB does not say which one it is."""
    if (
        top.count(hook.constants.SUB) != 1
        or len(inner) != 1
        or inner[0].words != ["cat"]
        or (inner[0].reads or inner[0].targets or len(inner[0].bodies) != 1)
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
            if not guard.shell._long(w, ADD_FLAGS):
                return None
            if guard.shell._long(w, ("--all", "--no-ignore-removal")):
                whole = True
            elif guard.shell._long(w, ("--update",)):
                whole, new = True, False
        elif w[:1] == "-" and w != "-":
            if any(ch not in "Auv" for ch in w[1:]):
                return None
            whole = whole or "A" in w or "u" in w
            new = new and "u" not in w
        else:
            ops.append(w)
    if any(hook.constants.SHELL_WORD.search(p) for p in ops):
        return None
    return ops or ([":/"] if whole else []), new


# ---- the commit guard ---------------------------------------------------------------


class _Commits:
    """What the git commits of a line would hold, followed along the line. `alone`: one
    would hold only the ledger; `untold`: one names no task (the hint)."""

    def __init__(self, call: hook.base.Call) -> None:
        """Nothing has run yet. `call` runs git."""
        self.call: hook.base.Call = call
        self.alone: bool = False
        self.untold: bool = False
        # what the git adds take: folder, paths, new files too
        self.added: list[tuple[str, list[str], bool]] = []
        self.logged: bool = False  # an rk command writes the ledger
        self.unsure: bool = False  # files or the index may have changed unseen
        self.taken: set[str] = set()  # what earlier commits of the line took
        self.switched: bool = False  # the branch may be another by now
        # the heredoc bodies of the command judged now and what a $( ) of its line gives
        # (_doc_sub); None: a word of the line reads otherwise than _Lexer shows it
        self.texts: tuple[list[str], str | None] | None = None
        self.by: float = 0.0  # when the guard's time on this line ends
        self.places: dict[str, tuple[str, str] | None] = {}  # _place's answers

    def ran(self, c: guard.shell._Cmd, win: bool, cwd: str) -> None:
        """What command `c`, run in `cwd`, means for a later git commit on the line: an
        rk command may have written the ledger; one that may have changed another file,
        or the index, makes that commit unknown."""
        name: str = guard.shell._name(c.argv[0], win) if c.argv else ""
        if name == "rk" and c.argv[1:2] and c.argv[1] in RK_LEDGER and (
            c.argv[1:3] != ["add", "stage"]  # it may write the stage's folder
        ):
            self.logged = True
            self.taken.discard(LEDGER_FILE)
        elif self._may_change(name, c.argv, win):
            self.unsure = True
        for f in _files(c, win):
            if f.isdigit() or f == "-" or f.startswith("/dev/"):
                continue  # >&2, >&-, >/dev/null
            if (
                not guard.shell._absolute(f)
                or hook.constants.SHELL_WORD.search(f)
                or not guard.team._in_temp(f)
                or (not cwd or guard.team._inside(f, cwd))
            ):
                self.unsure = True

    @staticmethod
    def _may_change(name: str, argv: list[str], win: bool) -> bool:
        """The command `name` may change a file, the index, or where git looks for them;
        redirections are not looked at."""
        if not (
            guard.shell._text_only(argv, win) or name in CD_WORDS or name in QUIET
        ):
            return True
        if name == "git":  # git diff --output=<file>
            return any(guard.shell._long(w, ("--output",)) for w in argv[1:])
        return name == "export" and any(
            w.startswith("GIT_") or hook.constants.SHELL_WORD.search(w.split("=", 1)[0])
            for w in argv[1:]
        )

    def add(self, words: list[str], cwd: str, fed: bool) -> None:
        """`git add <words>` in `cwd`; `fed`: xargs adds words to it."""
        specs: tuple[list[str], bool] | None = _add_paths(words)
        if specs is None or fed or not cwd:
            self.unsure = True
        elif specs[0]:
            self.added.append((cwd, *specs))

    def commit(self, words: list[str], cwd: str, fed: bool) -> None:
        """`git commit <words>` in `cwd`: sets `untold` (_task), and `alone` when it
        would hold the ledger and nothing else, counting what is staged, what -a or its
        paths take, and what git adds before it on the line stage. No opinion on an
        amend, on a commit that takes the ledger out of git, while a merge, cherry-pick,
        revert, rebase or am is unfinished, and where git cannot tell."""
        with contextlib.suppress(Exception):  # a hint never makes a commit ask
            self._task(words, cwd, fed)
        if self.unsure:
            return
        self.unsure = True  # until its files are known
        got: _CommitWords | None = _commit_paths(words)
        if got is None or not cwd or fed:
            return
        if any(hook.constants.SHELL_WORD.search(p) for p in got.paths):
            return
        place: tuple[str, str] | None = self._place(cwd)
        if place is None or not os.path.isfile(os.path.join(place[0], LEDGER_FILE)):
            return
        tree: dict[str, str] | None = _changes(self.call, cwd, [":/"], self.by)
        if tree is None:  # a slow git: not asked again for each git add
            return
        held: tuple[set[str], set[str]] | None = self._held(got, cwd, tree)
        if held is None:
            return
        files: set[str] = held[0] - self.taken
        self.taken |= files
        # a file staged and changed again still has a change for a later commit
        self.unsure = any(tree.get(n, "  ")[1] != " " for n in files - held[1])
        if files == {LEDGER_FILE} and tree.get(LEDGER_FILE, "")[:1] != "D":
            self.alone = True

    def _held(
        self, got: _CommitWords, cwd: str, tree: dict[str, str]
    ) -> tuple[set[str], set[str]] | None:
        """(the files the commit `got` holds, those of them it takes as they are in the
        working tree); `tree`: every change in the repo. None when git cannot tell."""
        added: set[str] = set()
        for at, specs, new in self.added:
            more: set[str] | None = self._takes(at, specs, new)
            if more is None:
                return None
            added |= more
        files: set[str] = {n for n, xy in tree.items() if xy[0] != " "} | added
        if not (got.every or got.paths):
            return files, added
        paths: list[str] = got.paths or [":/"]
        named: set[str] | None = self._takes(cwd, paths, False)
        now: dict[str, str] | None = _changes(
            self.call, cwd, paths, self.by, bool(got.paths)
        )
        if named is None or now is None:
            return None
        if got.paths and not got.include:  # the paths alone, staged or not
            files &= set(now)
        return files | named, added | named

    def _takes(self, cwd: str, paths: list[str], new: bool) -> set[str] | None:
        """The files whose changes git takes from the working tree for `paths` in
        `cwd` (`new`: untracked ones too), with the ledger an rk command of the line
        writes; None when git cannot tell."""
        got: dict[str, str] | None = _changes(self.call, cwd, paths, self.by, new)
        if got is None:
            return None
        out: set[str] = {n for n, xy in got.items() if xy[1] != " "}
        if self.logged and LEDGER_FILE not in out:
            rc, ls = _git_out(
                self.call, cwd, ["ls-files", "--full-name", "-z", "--", *paths], self.by
            )
            if rc != 0:
                return None
            out |= {LEDGER_FILE} & set(ls.split("\0"))
        return out

    def _place(self, cwd: str) -> tuple[str, str] | None:
        """(the top folder of the git repo at `cwd`, its file HEAD), asked once a line;
        None while a merge, cherry-pick, revert, rebase or am is unfinished, and where
        git cannot tell."""
        if cwd not in self.places:
            self.by = self.by or time.monotonic() + COMMIT_TIME
            rc, out = _git_out(self.call, cwd, ["rev-parse", "--show-toplevel", *(
                w for name in ("HEAD", *GIT_BUSY) for w in ("--git-path", name)
            )], self.by)
            top, *files = out.splitlines() or [""]
            head, *busy = [os.path.join(cwd, p) for p in files] or [""]
            known: bool = rc == 0 and not any(os.path.exists(p) for p in busy)
            self.places[cwd] = (top, head) if known else None
        return self.places[cwd]

    def _task(self, words: list[str], cwd: str, fed: bool) -> None:
        """`git commit <words>` in `cwd`: sets `untold` when it names no task: no id in
        the first line of its message, no Task: line, no branch t/T-n. No opinion where
        the line does not show the message, on an amend, in a repo without a ledger,
        and where _place has none."""
        got: _CommitWords | None = _commit_paths(words)
        if got is None or not cwd or fed or self.texts is None:
            return
        text: str = _commit_text(got.values, *self.texts)
        first: str = next((ln for ln in text.split("\n") if ln.strip()), "")
        if not first or re.search(rf"(?<![A-Za-z0-9-]){TASK_ID}", first):
            return
        # for TASK_LINE, which has no copy here
        if re.search(git.commits.TASK_LINE, text, re.M):
            return
        place: tuple[str, str] | None = None if self.switched else self._place(cwd)
        if place is None or hook.base._ledger_root(place[0]) is None:
            return
        try:
            head: str = Path(place[1]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        # .invalid: a repo whose branches are not in files (reftable) hides them so
        self.untold = self.untold or not re.match(
            rf"ref: refs/heads/(\.invalid$|t/{TASK_ID})", head, re.M
        )


# ---- a line, read -------------------------------------------------------------------


class _Line:
    """The commands of a line, and what holds for all of them. Raises _Unreadable."""

    def __init__(
        self, lx: guard.shell._Lexer, skels: list[str], win: bool, nested: bool
    ) -> None:
        """`lx` has read the line, `skels` is its result: the top level, then each $( ).
        `nested`: another command runs the line."""
        self.win: bool = win
        # each pipeline, and whether it stands in a $( )
        self.pipes: list[tuple[bool, list[guard.shell._Cmd]]] = [
            (k > 0, p) for k, skel in enumerate(skels)
            for p in guard.shell._pipelines(guard.shell._words(skel), lx.docs)
        ]
        self.cmds: list[guard.shell._Cmd] = [c for _, pipe in self.pipes for c in pipe]
        for c in self.cmds:
            c.argv = guard.shell._argv(c.words, win)
            c.writes = c.writes or self._tees(c)
        # what its one $( ) gives (_doc_sub)
        self.said: str | None = _doc_sub(
            skels[0], [c for insub, p in self.pipes if insub for c in p]
        )
        # $'x\ny' and PowerShell's "x`ny": _Lexer drops the escape and keeps the n
        self.odd: bool = bool(re.search(r"\$'[^']*\\", lx.s)) or (
            lx.ps and "`" in lx.s
        )
        self.plain: bool = all(guard.shell._text_only(c.argv, win) for c in self.cmds)
        self.runner: bool = any(guard.shell._runs_code(c.argv, win) for c in self.cmds)
        self.harmless: bool = False  # its heredocs are data (only_text)
        # a plain cd is followed only where every command of the line runs in this
        # shell, once: no ( ), &, if, loop or function; none in the PowerShell tool
        self.follow: bool = not (nested or lx.ps) and all(
            set(p[0].ops) <= {";", "&&", "||"}
            and not any(w in hook.constants.RESERVED for c in p for w in c.words[:1])
            for insub, p in self.pipes if not insub
        )
        # the walk along the line: a cd came before; it has run only if the && chain got
        # here (x && cd d && y)
        self.moved: bool = False
        self.maybe: bool = False

    def _tees(self, c: guard.shell._Cmd) -> bool:
        """`c` is a tee that writes a file."""
        return (
            bool(c.argv)
            and guard.shell._name(c.argv[0], self.win) == "tee"
            and any(
                a[:1] != "-" and not hook.constants.DEVICE.fullmatch(a)
                for a in c.argv[1:]
            )
        )

    def only_text(self, cwd: str) -> bool:
        """No command of the line, run in `cwd`, runs what the line writes or what a
        heredoc of it holds."""
        own, notes = _writes(self.cmds, self.win, cwd)
        return not own and all(_harmless(c, notes) for c in self.cmds)


def _from_here(flags: list[bool]) -> list[bool]:
    """For each place, whether it or a later one is true (one pass, not one per
    place)."""
    return list(accumulate(reversed(flags), operator.or_))[::-1]


# ---- the walk -----------------------------------------------------------------------


class _Judge:
    """Walks a command: `deny` for a delete, `asks` for a worktree or branch removal
    that git itself guards (A2), a git reset --hard or stash drop / clear (DB-135), a
    git checkout / restore / switch that overwrites changes (DB-260). Raises
    _Unreadable."""

    def __init__(self, call: hook.base.Call, win: bool, cwd: str = "") -> None:
        """`call` runs git; `win`: the rules of PowerShell and Windows hold too; `cwd`:
        the folder the command runs in, "" = unknown."""
        self.call: hook.base.Call = call
        self.win: bool = win
        self.cwd: str = cwd  # the folder the command judged now runs in; "" = unknown
        self.base: str = cwd  # the line's own folder; "" = unknown (DB-244)
        self.chdir: bool = False  # a cd or an away word came before (D-543)
        self.fed: bool = False  # xargs or parallel adds words to it
        self.deny: bool = False
        self.asks: list[str] = []
        self.waste: bool = False  # an ask removes a worktree or branch: TO_WASTE text
        # an ask can lose work: reset --hard, stash (D-485), checkout (DB-260)
        self.loses: bool = False
        self.unread: str = ""  # why a part could not be read (ask), when no deny
        self.ledger: str = ""  # guarded_file of a file the command writes (finding 6)
        self.commits: _Commits = _Commits(call)
        self.depth: int = 0  # how many commands around this line run it
        self.work: list[int] = [0]
        self.seen: set[tuple[str, bool, bool, bool]] = set()  # judged once (crit1 B1)

    # ---- lines -----------------------------------------------------------------------

    def line(
        self, text: str, ps: bool = False, live: bool = False, dash: bool = False
    ) -> None:
        """Judge `text` as a command line. A heredoc body is a command when `live`
        (something outside runs it), when its command or one it is piped into runs
        code, when it sits in a $( ) and the line runs code, or when its pipeline
        writes a file and a command of the line does more than show text (it may run
        that file: crit5 F1); else it is data. It is data too when every command of
        the line is _harmless, nothing in it is a $( ) or an ODD_WORD, and it writes
        over no program it calls (DB-291). `dash`: see _nested."""
        if self.depth > DEPTH:
            raise guard.shell._TooDeep("nested too deep")
        if (text, ps, live, dash) in self.seen:
            return
        self.seen.add((text, ps, live, dash))
        # a nested line starts after what came before it; its own cd ends with it
        outer: tuple[str, bool, bool] = (self.cwd, self.fed, self.chdir)
        if self.depth:  # bash -c, ssh, eval: the folder is unknown (DB-260's ceiling)
            self.cwd = ""
        lx: guard.shell._Lexer = guard.shell._Lexer(text, ps, self.work, dash=dash)
        lx.spend(len(text))
        top, subs = lx.run()
        if self.win and any(_ps_del(s) for s in [top, *subs]):
            self.deny = True
        line: _Line = _Line(lx, [top, *subs], self.win, self.depth > 0)
        # the path text first, for every command: a part that does not read stops the
        # walk below (DB-244 adds the folder there)
        for f in [f for c in line.cmds for f in _files(c, self.win)]:
            self.ledger = self.ledger or hook.base.guarded_file(f) or ""
        if lx.docs and not (self.depth or live or subs or ODD_WORD.search(lx.shown())):
            line.harmless = line.only_text(self.cwd)
        for insub, pipe in line.pipes:
            self._pipe(line, pipe, insub, live)
        self.cwd, self.fed, self.chdir = outer

    def _nested(self, text: str, live: bool = False, dash: bool = False) -> None:
        """Judge `text`, which a command of this line runs as a line of its own, as bash
        and as dash reads it: sh is dash on Debian and Ubuntu, and which shell reads it
        is often not known. The two differ at &> and $'. `dash`: as dash alone."""
        self.depth += 1
        try:
            self.line(text, live=live, dash=dash)
        finally:
            self.depth -= 1
        if not dash and ("&>" in text or "$'" in text):
            # bash reads it: a fault is no reason to ask alone
            self._ask_unread(text, self._fault(text, live, dash=True))

    def _fault(self, text: str, live: bool = False, dash: bool = False) -> str:
        """Judges `text` as _nested does; why it cannot be read, "" when it can. A line
        nested too deep is raised: it is never skipped."""
        try:
            self._nested(text, live, dash)
        except guard.shell._TooDeep:
            raise
        except guard.shell._Unreadable as e:
            return str(e)
        return ""

    def _ask_unread(self, text: str, fault: str) -> None:
        """`text` could not be read: the command asks, if a delete word is in it."""
        if fault and re.search(hook.constants.BIG_DEL, text, re.A):
            self.unread = self.unread or fault

    def _code(self, text: str, py: bool) -> None:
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
        for ln in guard.shell._py_starts(text) if py else []:
            self._ask_unread(ln, self._fault(ln))  # agent.run("it's done"): no command
        fault: str = self._fault(text, live=True)
        if not fault or py:
            return
        closed: bool = fault == hook.constants.OPEN_QUOTE and any(
            not self._fault(text + q, live=True) for q in ("'", '"')
        )
        for ln in text.split("\n"):
            fault = self._fault(ln, live=True)
            self.unread = self.unread or ("" if closed else fault)

    # ---- the commands of a line ------------------------------------------------------

    def _pipe(
        self, line: _Line, pipe: list[guard.shell._Cmd], insub: bool, live: bool
    ) -> None:
        """Judge a pipeline of `line`: its commands, the heredocs that are code, and
        what is piped into a shell or Python. `insub`: it stands in a $( )."""
        op: str = "".join(pipe[0].ops[:1])
        # a $( ) may run before the cd
        if (line.moved and insub) or (line.maybe and op != "&&"):
            self.cwd, line.maybe = "", False
        runs: list[bool] = [guard.shell._runs_code(c.argv, self.win) for c in pipe]
        runs_on: list[bool] = _from_here(runs)
        writes_on: list[bool] = _from_here([c.writes for c in pipe])
        for k, c in enumerate(pipe):
            here: str = self.cwd
            self._command(line, c)
            if not line.harmless and (
                live or runs_on[k] or (insub and line.runner)
                or (not line.plain and writes_on[k])
            ):
                for b in c.bodies:
                    self._code(b, _runs_py(c, self.win))
            self.commits.ran(c, self.win, self.cwd)
            self.cwd = here
            # the top level comes first, so a cd in a $( ) leaves it alone
            if c.argv and guard.shell._name(c.argv[0], self.win) in CD_WORDS:
                self._cd(line, c, op, not insub and len(pipe) == 1)
        fed: list[int] = [k for k in range(1, len(pipe)) if runs[k]]
        if fed:  # piped into a shell or Python: what comes before is code
            # each word, and each command's arguments as one line (crit1 m2)
            words: list[str] = [
                ln for c in pipe[:fed[-1]] for ln in [*c.argv, " ".join(c.argv[1:])]
            ]
            self._code("\n".join(words), any(_runs_py(pipe[k], self.win) for k in fed))

    def _cd(self, line: _Line, c: guard.shell._Cmd, op: str, alone: bool) -> None:
        """The folder after the cd `c`, which follows the operator `op`; unknown when it
        may not have run in this shell (not `alone`: in a pipeline or a $( ))."""
        sure: bool = line.follow and alone and op != "||"
        self.cwd = _cd_to(c.words, self.cwd) if sure else ""
        # a folder not there yet (mkdir -p d && cd d): only the rest of an && chain runs
        # in it for sure, as after x && cd d (D-543)
        new: bool = bool(self.cwd) and not os.path.isdir(self.cwd)
        line.moved, line.maybe, self.chdir = True, op == "&&" or new, True

    def _command(self, line: _Line, c: guard.shell._Cmd) -> None:
        """Judge the command `c` of `line`: the files it writes, the lines its wrappers
        run, its own words, and where else its command word may stand (_net)."""
        before: list[str] = c.words[:len(c.words) - len(c.argv)]
        self.fed = any(
            guard.shell._name(w, self.win) in ("xargs", "parallel") for w in before
        )
        if any(AWAY.match(w) for w in before):
            self.cwd, self.chdir = "", True
        if any(w.startswith("GIT_") and "=" in w for w in before):
            self.commits.unsure = True  # another index, folder or config for git
        for f in _files(c, self.win):
            self.ledger = self.ledger or self._guarded(f)
        self._wrapped(c.words)
        self.commits.texts = None if line.odd else (c.bodies, line.said)
        self._simple(c.argv)
        nets, capped = guard.shell._net(c.words, c.argv, self.win)
        if capped:
            self.unread = self.unread or (
                "over 20 command words after a wrapper option it lacks"
            )
        for net in nets:
            self._cmd(net)

    def _guarded(self, f: str) -> str:
        """guarded_file of a file the shell writes in self.cwd (DB-244): a relative
        literal `f` is joined to that folder (links resolved too). Where a cd or an
        away word (env -C, sudo -D), on this line or one around it, left the folder
        unknown although the line's own was known, a relative literal `f` whose name
        is one only rk writes counts as that file (fails closed, as _patch_deny); a
        nested line without one (bash -c, eval) runs in the line's own folder (D-543,
        crit1 R1). ponytail: ssh's remote folder is judged as that local one."""
        what: str | None = hook.base.guarded_file(f)
        if what or guard.shell._absolute(f) or hook.constants.SHELL_WORD.search(f):
            return what or ""
        if self.base and self.chdir and not self.cwd:
            return _guarded_name(f) or ""
        at: str = self.cwd or self.base
        return (_guarded_at(os.path.join(at, f)) if at else None) or ""

    def _wrapped(self, words: list[str]) -> None:
        """Judge the lines that the wrappers before a command run (DB-166)."""
        lines, opaque = guard.shell._wrapper_lines(words, self.win)
        self.deny = self.deny or opaque
        for ln in lines:
            self._nested(ln)

    def _cmd(self, words: list[str]) -> None:
        """Judge a simple command from its words, wrappers included."""
        self._wrapped(words)
        self._simple(guard.shell._argv(words, self.win))

    def _simple(self, argv: list[str]) -> None:
        """Judge a command without its wrappers: by its command word (PROGRAMS), then
        Python code and the line of a shell anywhere in its words."""
        if not argv:
            return
        names: list[str] = [guard.shell._name(w, self.win) for w in argv]
        # ponytail: a pattern as the command word ({rm,-rf,x}, /bin/r[m]) is not
        # expanded; asking for it misfired on globs in text fed to python, case
        # patterns and heredoc bodies (crit1 N1). Expand braces/globs to catch it.
        if names[0] in hook.constants.DELETERS or (
            self.win and names[0] in PS_DELETERS
        ):
            self.deny = True
        elif names[0] in PROGRAMS:
            PROGRAMS[names[0]](self, names[0], argv[1:])
        if _tears_down(names, argv[1:], self.win):
            self.asks.append(TEARDOWN_ASK)
        self.deny = self.deny or _py_deletes(names, argv, self.win)
        ln: str | None = _shell_line(names, argv)
        if ln is not None:
            self._nested(ln)

    # ---- programs that delete, or run a line or a command ----------------------------

    def _find(self, name: str, args: list[str]) -> None:
        """find: -delete, and the command of each -exec, up to ; or +."""
        self.deny = self.deny or "-delete" in args
        seg: list[str] | None = None
        for a in [*args, ";"]:
            if seg is not None and a in (";", "+", *FIND_EXEC):
                self._cmd(seg)
                seg = None
            if a in FIND_EXEC:
                seg = []
            elif seg is not None:
                seg.append(a)

    def _fd(self, name: str, args: list[str]) -> None:
        """The commands of fd's -x and -X, each up to a ; or the end."""
        seg: list[str] | None = None
        for a in [*args, ";"]:
            found: re.Match[str] | None = FD_EXEC.fullmatch(a)
            if seg is not None and a == ";":
                self._cmd(seg)
                seg = None
            elif seg is not None:
                seg.append(a)
            elif found:
                seg = [found[1]] if found[1] else []

    def _eval(self, name: str, args: list[str]) -> None:
        """eval [--] words: one line."""
        self._nested(" ".join(args[1:] if args[:1] == ["--"] else args))

    def _watch(self, name: str, args: list[str]) -> None:
        """watch [options] words: one line (crit1 B3)."""
        self._nested(" ".join(_after_options(args, WATCH_ARG)))

    def _trap(self, name: str, args: list[str]) -> None:
        """trap [--] 'command' signal..."""
        self._nested("".join(args[1:2] if args[:1] == ["--"] else args[:1]))

    def _su(self, name: str, args: list[str]) -> None:
        """The line of su -c and fish -c."""
        for ln in _values(args, "c", "--command"):
            self._nested(ln)

    def _ssh(self, name: str, args: list[str]) -> None:
        """ssh [options] host command..."""
        self._nested(" ".join(_after_options(args, SSH_ARG)[1:]))

    def _tar(self, name: str, args: list[str]) -> None:
        """tar --remove-files deletes what it packs."""
        self.deny = self.deny or any(
            guard.shell._long(a, ("--remove-files",)) for a in args
        )

    def _rsync(self, name: str, args: list[str]) -> None:
        """An rsync that deletes at the source or the target, unless it is a dry run."""
        if self.fed or not _dry_run(args, RSYNC_FLAGS):
            self.deny = self.deny or any(
                a == "--del" or a.startswith(RSYNC_DEL) for a in args
            )

    def _script(self, name: str, args: list[str]) -> None:
        """node or perl with code that deletes in one of its words."""
        code: str = PERL_DEL if name == "perl" else NODE_DEL
        self.deny = self.deny or any(re.search(code, a, re.A) for a in args)

    # ---- programs that run another program by its name -------------------------------

    def _spend(self, n: int) -> None:
        """Count n words of a package-runner reading in the work budget, as _Lexer
        counts characters: an option list read many ways (_pkg_verbs) must not outrun
        the hook's timeout."""
        self.work[0] += n
        if self.work[0] > hook.constants.WORK:
            raise guard.shell._TooDeep(f"over {hook.constants.WORK} characters to scan")

    def _starts(
        self, args: list[str], sure: frozenset[str] = frozenset()
    ) -> Iterator[list[str]]:
        """The commands that npm exec, uv run, uvx, ... may run from `args`: from each
        word on that may be its first (_pkg_verbs: DB-196, DB-201)."""
        for k in guard.shell._pkg_verbs(args, sure, True):
            self._spend(len(args) - k)
            yield args[k:]

    def _uvx(self, name: str, args: list[str]) -> None:
        """uvx <cmd> (DB-201)."""
        for cmd in self._starts(args):
            self._cmd(cmd)

    def _uv(self, name: str, args: list[str]) -> None:
        """uv run <cmd>, uv tool run|uvx <cmd>; uv tool takes options before run
        (crit8 m1)."""
        for k in guard.shell._pkg_verbs(args, frozenset()):
            self._spend(len(args) - k)
            more: list[str] = args[k + 1:]
            runs: list[list[str]] = [more] if args[k] == "run" else []
            if args[k] == "tool":
                runs = [
                    more[j + 1:] for j in guard.shell._pkg_verbs(more, frozenset())
                    if more[j] in ("run", "uvx")
                ]
            for words in runs:
                for cmd in self._starts(words):
                    self._cmd(cmd)

    def _run_verb(self, name: str, args: list[str]) -> None:
        """The command that `poetry run`, `conda run`, `mise exec` ... (RUN_VERBS) runs.
        mise names tools before it (mise x node@20 -- rm) and takes a line with -c."""
        for k in guard.shell._pkg_verbs(args, frozenset()):
            if args[k] not in hook.constants.RUN_VERBS[name]:
                continue
            for cmd in self._starts(args[k + 1:]):
                self._cmd(cmd)
            if name == "mise":
                cut: int = args.index("--", k) if "--" in args[k:] else len(args)
                self._cmd(args[cut + 1:])
                for ln in _values(args[k + 1:cut], "c", "--command"):
                    self._nested(ln)

    def _npx(self, name: str, args: list[str]) -> None:
        """npx / bunx / pnpx: a rimraf among its words, and its -c line."""
        self._call_lines(args)
        self.deny = self.deny or self._rimraf(args)

    def _pkg(self, name: str, args: list[str]) -> None:
        """npm / pnpm / yarn / bun (DB-166), also after global options (pnpm -C d run:
        F7): what each word that _pkg_verbs gives runs, read as the verb (pnpm -w, npm
        --loglevel silent: DB-196; npm -- exec rm x: crit8 m2), and node code of bun -e
        / --eval / -p and yarn node (DB-200)."""
        self._call_lines(args)
        if name == "bun":  # bun runs node code from its command line, as node does
            self._script(name, args)
        sure: frozenset[str] = PKG_SURE[name]
        for k in guard.shell._pkg_verbs(args, sure, True, PKG_FLAGS[name]):
            self._spend(len(args) - k)
            verb: str = guard.shell._name(args[k], self.win)
            if name == "yarn" and verb == "workspace":  # yarn workspace <name> ...
                self._pkg(name, args[k + 2:])
            elif name == "yarn" and verb == "node":  # yarn node -e '...'
                self._simple(args[k:])
            elif verb in ("exec", "dlx", "x"):
                self._pkg_exec(name, verb, args[k + 1:])
            elif verb == "run" and name != "npm":  # yarn / pnpm / bun run <bin>
                self.deny = self.deny or self._rimraf([
                    args[k + 1 + s]
                    for s in guard.shell._pkg_verbs(args[k + 1:], sure, True)
                ])
            elif name != "npm":  # yarn / pnpm / bun <bin> (T-267 m2)
                self.deny = self.deny or self._rimraf([args[k]])

    def _pkg_exec(self, name: str, verb: str, args: list[str]) -> None:
        """exec|dlx|x of npm / pnpm / yarn / bun: a rimraf they run, the command exec
        (npm x too: F6) runs and the line bun exec runs."""
        self.deny = self.deny or self._rimraf(args)
        if name == "bun" and verb == "exec":  # after a leading -- (crit5 m1)
            self._eval(name, args)
        elif verb == "exec" or (name == "npm" and verb == "x"):
            for cmd in self._starts(args, PKG_SURE[name]):
                self._cmd(cmd)

    def _call_lines(self, args: list[str]) -> None:
        """The line of -c / --call / --shell-mode, alone and joined with the words after
        it (pnpm runs them in a shell)."""
        for j, a in enumerate(args):
            if a in ("-c", "--call", "--shell-mode") and j + 1 < len(args):
                self._nested(args[j + 1])
                self._nested(" ".join(args[j + 1:]))
            elif a.startswith("--call="):
                self._nested(a[7:])

    def _rimraf(self, words: list[str]) -> bool:
        """One of `words` names rimraf, with a version or without."""
        return any(
            guard.shell._name(w, self.win).split("@")[0] == "rimraf" for w in words
        )

    # ---- git -------------------------------------------------------------------------

    def _git(self, name: str, args: list[str]) -> None:
        """git in the folder of the command judged now."""
        self._git_words(args, self.cwd)

    def _git_words(self, args: list[str], cwd: str, whole: bool = True) -> None:
        """git with the arguments `args` in `cwd`; `whole`: git gets no other words (it
        adds some to an alias)."""
        vals, rest, cwd = guard.shell._git_split(args, cwd)
        if any(not k.startswith(GIT_KEYS) for k, _ in vals) or any(
            w[:1] == "-" and w not in GIT_FLAGS for w in args[:len(args) - len(rest)]
        ):
            self.commits.unsure = True
        for key, v in vals:  # only aliases and command-valued keys run (blind1 F6)
            if key.startswith("alias.") and not v.startswith("!"):
                self._git_alias(v, cwd)
            elif key.startswith(("alias.", "pager.")) or key.endswith(GIT_CMD_KEYS):
                self._nested(v.lstrip("!"))
        sub: str = rest[0] if rest else ""
        more: list[str] = rest[1:]
        if whole and not self.fed and _git_shows(sub, more):
            return
        if sub in GIT:
            GIT[sub](self, sub, more, cwd)

    def _git_alias(self, text: str, cwd: str) -> None:
        """An alias that is a git subcommand line (crit1 m2), one level deeper."""
        self.depth += 1
        try:
            self._git_words(shlex.split(text), cwd, whole=False)
        except ValueError as e:
            raise guard.shell._Unreadable(str(e).lower()) from None
        finally:
            self.depth -= 1

    def _lose(self, ask: str) -> None:
        """Ask before a command that can lose work."""
        self.loses = True
        self.asks.append(ask)

    def _git_delete(self, sub: str, more: list[str], cwd: str) -> None:
        """git rm and git clean delete files."""
        self.deny = True

    def _git_worktree(self, sub: str, more: list[str], cwd: str) -> None:
        """git worktree prune and remove --force are deletes; a plain remove asks."""
        if more[:1] == ["prune"]:
            self.deny = True
        elif more[:1] == ["remove"]:
            self.waste = True
            if any(_flag(w, "f", "--force") for w in more):
                self.deny = True
            else:
                self.asks.append(_worktree_ask(_operands(more[1:])))

    def _git_branch(self, sub: str, more: list[str], cwd: str) -> None:
        """git branch -D is a delete, -d asks; after a -m the branch may have another
        name."""
        if any(_flag(w, "dD", "--delete") for w in more):
            self.waste = True
            if any(_flag(w, "Df", "--force") for w in more):
                self.deny = True
            else:
                self.asks.append(
                    f"deletes branch {_operands(more)} (git refuses if it is not "
                    "merged); keeps the files and the commits on other branches"
                )
        elif any(_flag(w, "mM", "--move") for w in more):
            self.commits.switched = True

    def _git_reset(self, sub: str, more: list[str], cwd: str) -> None:
        """git reset --hard asks."""
        if any(len(w) > 2 and "--hard".startswith(w) for w in more):  # git takes --ha
            to: str = _operands(more)
            self._lose(
                "drops the uncommitted changes to tracked files for good (resets to "
                f"{'HEAD' if to == '?' else to}); keeps untracked files and the "
                "commits (git reflog)"
            )

    def _git_stash(self, sub: str, more: list[str], cwd: str) -> None:
        """git stash clear and drop ask."""
        if more[:1] == ["clear"]:
            self._lose("drops every stash for good; keeps the working tree")
        elif more[:1] == ["drop"]:
            st: str = _operands(more[1:])
            st = "stash@{0}" if st == "?" else st
            self._lose(
                f"drops {st} for good; keeps the working tree and the other stashes"
            )

    def _git_checkout(self, sub: str, more: list[str], cwd: str) -> None:
        """git checkout, restore and switch ask when they overwrite changes."""
        over, settle = _overwritten(self.call, sub, more, cwd, self.fed)
        if not (over or sub == "restore"):
            self.commits.switched = True
        if over is not None and _would_lose(self.call, over, cwd, settle):
            what: str = " ".join(over).replace(hook.constants.SUB, "...")
            self._lose(
                f"overwrites the uncommitted changes in {what or 'every tracked file'} "
                "for good; keeps the commits"
            )

    def _git_submodule(self, sub: str, more: list[str], cwd: str) -> None:
        """git submodule foreach runs a command; one word is a line for sh."""
        if "foreach" not in more:
            return
        run: list[str] = _after_options(more[more.index("foreach") + 1:], frozenset())
        if len(run) == 1:
            self._nested(run[0])
        else:
            self._cmd(run)

    def _git_rebase(self, sub: str, more: list[str], cwd: str) -> None:
        """git rebase -x runs a line."""
        for ln in _values(more, "x", "--exec"):
            self._nested(ln)

    def _git_add(self, sub: str, more: list[str], cwd: str) -> None:
        """git add stages files for a later commit of the line."""
        self.commits.add(more, cwd, self.fed)

    def _git_commit(self, sub: str, more: list[str], cwd: str) -> None:
        """git commit is judged by what it would hold and say."""
        self.commits.commit(more, cwd, self.fed)


# what a program deletes or runs, by its name: called with that name and its arguments
PROGRAMS: dict[str, Callable[[_Judge, str, list[str]], None]] = {
    "find": _Judge._find,
    "git": _Judge._git,
    "eval": _Judge._eval,
    "watch": _Judge._watch,
    "trap": _Judge._trap,
    "su": _Judge._su,
    "fish": _Judge._su,
    "fd": _Judge._fd,
    "fdfind": _Judge._fd,
    "tar": _Judge._tar,
    "ssh": _Judge._ssh,
    "rsync": _Judge._rsync,
    "node": _Judge._script,
    "nodejs": _Judge._script,
    "perl": _Judge._script,
    "uv": _Judge._uv,
    "uvx": _Judge._uvx,
    **dict.fromkeys(hook.constants.RUN_VERBS, _Judge._run_verb),
    **dict.fromkeys(hook.constants.PKG_RUN, _Judge._npx),
    **dict.fromkeys(hook.constants.PKG_EXEC, _Judge._pkg),
}
# the same for a subcommand of git: called with its name, the words after it, the folder
GIT: dict[str, Callable[[_Judge, str, list[str], str], None]] = {
    "rm": _Judge._git_delete,
    "clean": _Judge._git_delete,
    "worktree": _Judge._git_worktree,
    "branch": _Judge._git_branch,
    "reset": _Judge._git_reset,
    "stash": _Judge._git_stash,
    "checkout": _Judge._git_checkout,
    "restore": _Judge._git_checkout,
    "switch": _Judge._git_checkout,
    "submodule": _Judge._git_submodule,
    "rebase": _Judge._git_rebase,
    "add": _Judge._git_add,
    "commit": _Judge._git_commit,
}


def _tears_down(names: list[str], args: list[str], win: bool) -> bool:
    """I2 (T-303, arch2-r1): rk or its script file (rk with .py), or a Python / uv / uvx
    running that file, rk or a module ending .rk (-m research_kit.scripts.rk; crit5 m2),
    with teardown and --run (or --ru, a prefix argparse takes) removes worktrees and
    branches."""
    if "teardown" not in args:
        return False
    if not any(len(a) > 3 and "--run".startswith(a) for a in args):
        return False
    if os.path.splitext(names[0]) in (("rk", ""), ("rk", ".py")):
        return True
    return (guard.shell._is_py(names[0], win) or names[0] in ("uv", "uvx")) and any(
        os.path.splitext(n) == ("rk", ".py") or n.rsplit(".", 1)[-1] == "rk"
        for n in names
    )


def _py_deletes(names: list[str], argv: list[str], win: bool) -> bool:
    """A Python anywhere in the words runs code from the command line that deletes."""
    for k, n in enumerate(names):
        if guard.shell._is_py(n, win):
            code: list[str] | None = guard.shell._py_code(argv[k + 1:])
            # an option _py_code does not know: every word, the 0.2.10 rule
            if any(PYDEL.search(w) for w in (argv if code is None else code)):
                return True
    return False


def _shell_line(names: list[str], argv: list[str]) -> str | None:
    """The line of a sh / bash ... -c 'line' anywhere in the words (docker exec c sh -c
    ...); None without one."""
    k: int = next(
        (k for k, n in enumerate(names) if n in hook.constants.SHELLS), len(argv)
    )
    c: int = next(
        (m for m in range(k + 1, len(argv)) if SHELL_C.fullmatch(argv[m])), len(argv)
    )
    i: int = c + 1  # bash takes the first word after its options (crit1 B3)
    while i < len(argv) and argv[i][:1] in ("-", "+") and len(argv[i]) > 1:
        i += 1
        if argv[i - 1] == "--":
            break
        i += 1 if argv[i - 1] in ("-o", "+o", "-O", "+O") else 0
    return argv[i] if i < len(argv) else None


# ---- a line that only reads (waste.sh) ----------------------------------------------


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
        top, subs = guard.shell._Lexer(line, False, [0]).run()
        toks: list[tuple[bool, str]] = guard.shell._words(top)
    except guard.shell._Unreadable:
        return False
    if _redirects(toks):
        return False
    cmds: list[list[str]] = [
        c.words[1:] if c.words[:1] == ["{"] else c.words
        for pipe in guard.shell._pipelines(toks, []) for c in pipe
    ]
    cmds = [w for w in cmds if w not in ([], ["}"])]
    plain: bool = all(
        w[0] in hook.constants.READERS for w in cmds
    ) and guard.team._plain_vars(cmd)
    if not plain and _expands(line):
        return False
    return not subs and all(_waste_reads(w, cmd) for w in cmds)


def _redirects(toks: list[tuple[bool, str]]) -> bool:
    """A redirection among the words writes somewhere else than >/dev/null (also &>),
    >&1 and >&2."""
    for k, (op, t) in enumerate(toks):
        nxt: str = toks[k + 1][1] if k + 1 < len(toks) and not toks[k + 1][0] else ""
        if op and ">" in t and not (
            (t in (">", "&>") and nxt == "/dev/null")
            or (t == ">&" and nxt in ("1", "2"))
        ):
            return True
    return False


def _waste_reads(w: list[str], cmd: str) -> bool:
    """DB-316: the words `w` of a simple command of `cmd` only read (guard.team._reads);
    so does rk run [-C <dir>] -- <words> when those do, and a plain sh -c '<line>' (also
    bash; no other option or word) when _waste_read_only says so of the line. Not when
    the inner shell may read the line otherwise than it stands here: with \\$ (in "..."
    the outer shell drops the \\, shlex keeps it), an unprintable character in `cmd`
    (_words shows guard.shell.HIDE's as separators), or &> and $' for sh, which may be
    dash: there a command follows the &, and \\' ends the quote."""
    if w[:2] == ["rk", "run"]:
        w = w[4:] if w[2:3] == ["-C"] else w[2:]
        if w[:1] != ["--"] or len(w) < 2:
            return False
        w = w[1:]
    if len(w) == 3 and w[0] in ("sh", "bash") and w[1] == "-c":
        odd: tuple[str, ...] = ("\\$", "&>", "$'") if w[0] == "sh" else ("\\$",)
        return (
            cmd.isprintable()
            and not any(x in w[2] for x in odd)
            and _waste_read_only(w[2])
        )
    return guard.team._reads(w)


# ---- the verdict --------------------------------------------------------------------


def _ps_del(skel: str) -> bool:
    """The PowerShell regexes, on a lexed skeleton: quoted separators are hidden there,
    so `git commit -m "fix; rm x"` is text (crit1 m1). A quoted comma or = starts no
    command either ("Add cp, rm and mv"), nor does the = of a bash test
    ([ "$a" = rm ]); any other = may be PowerShell's: $x = rm f deletes."""
    bare: str = PS_QUOTED.sub(lambda m: re.sub("[,=]", "_", m.group()), skel)
    bare = PS_TEST.sub(" _ ", bare)
    return (
        any(guard.shell._hit(p, bare) for p in PS_DEL)
        or any(
            guard.shell._hit(a, skel) and guard.shell._hit(b, skel)
            for a, b in hook.constants.PS_PAIRS
        )
        or (guard.shell._hit(PS_WRAP, skel) and guard.shell._hit(PS_WORD, skel))
    )


def _write_tool() -> str:
    """How a refusal names the tool that writes a file."""
    return {
        "codex": "apply_patch",
        "opencode": "the write or edit tool",
        "vibe": "the write_file or edit tool",
    }.get(hook.base._harness(), "the Write tool")


def _delete_deny(call: hook.base.Call) -> int:
    """The delete guard's deny (waste.sh text), for a Bash delete and a Codex patch's
    Delete File alike. Codex has no permission prompt to stand for the user's yes, so
    there the lead asks first (D-460, C16), and so on Vibe. Codex texts name no Claude
    tool (G4): its way to write a file is apply_patch; opencode's is the write or edit
    tool (I4), Vibe's the write_file or edit tool. The launcher holds copies of Vibe's
    two texts (K6, K7)."""
    ask: str = {
        "codex": "ask the user first (numbered options), then run it.",
        "vibe": "ask the user first (the ask_user_question tool), then run it.",
    }.get(hook.base._harness(), "it asks the user.")
    return call.deny(
        f"{hook.constants.TO_WASTE} Lead: run the research-kit waste helper (bash "
        f"{shlex.quote(hook.base.shipped('waste.sh'))}"
        f' <who> "<reason>" <path>); {ask} '
        "Temp/scratchpad files: leave them. If the delete word is only text (a "
        "report, a doc, a commit message) and the same command also runs "
        f"something, split it, or write that file with {_write_tool()} instead of "
        "a heredoc. Never rephrase the delete to get around this."
    )


def _read(judge: _Judge, cmd: str, powershell: bool) -> str:
    """Has `judge` walk `cmd`; why it could not to the end, "" when it could. What it
    cannot read is judged by its delete words where it is too long."""
    if len(cmd) > hook.constants.MAX_CMD:  # ponytail: by words alone (errs on deny)
        judge.deny = bool(re.search(LONG_DEL, cmd, re.A))
        return f"too long to read, use {_write_tool()}"
    try:
        judge.line(cmd, powershell)
    except guard.shell._Unreadable as e:
        if judge.work[0] > hook.constants.WORK:  # as over MAX_CMD (D-140; crit1 n1)
            judge.deny = judge.deny or bool(
                re.search(hook.constants.BIG_DEL, cmd, re.A)
            )
        return str(e)
    except Exception as e:  # a crashed hook gives no decision: the command would run
        return f"guard error {type(e).__name__}"
    return ""


def _verdict(
    call: hook.base.Call, cmd: str, powershell: bool, ledger: bool, cwd: str = ""
) -> tuple[str, str, bool, bool]:
    """verdict, whether an ask removes a worktree or branch (_Judge.waste) and
    whether one can lose work (_Judge.loses)."""
    judge: _Judge = _Judge(call, powershell or hook.constants.WINDOWS, cwd)
    why: str = _read(judge, cmd, powershell) or judge.unread
    if judge.deny:
        return "deny", "", False, False
    if ledger and judge.ledger:
        return "ledger", judge.ledger, False, False
    if judge.commits.alone:
        return "commit", COMMIT_DENY, False, False
    if why:
        why = f"The research-kit delete guard cannot read this ({why})"
        return "unread", why, False, False
    if judge.asks:
        why = "; ".join(dict.fromkeys(judge.asks)) + "."
        return "ask", why, judge.waste, judge.loses
    if judge.commits.untold:
        return "hint", COMMIT_HINT, False, False
    return "", "", False, False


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
    kind, why, _, _ = _verdict(hook.base.Call(), cmd, powershell, ledger, cwd)
    return kind, why


def deletes(cmd: str, powershell: bool = False) -> bool:
    """The guard refuses `cmd` as a delete."""
    return verdict(cmd, powershell)[0] == "deny"
