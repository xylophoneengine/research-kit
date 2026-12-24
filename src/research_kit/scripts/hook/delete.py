"""The verdict on a shell line: deletes, lost work, ledger writes, a commit.

`guard_delete`, which asks for it, is in hook_files.
A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import ast
import contextlib
import ntpath
import os
import re
import shlex
import time
from pathlib import Path

from research_kit.scripts import hook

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

SHELL_C: re.Pattern[str] = re.compile(r"-[A-Za-z]*c[A-Za-z]*")  # -c, -lc, -xc
PYDEL: re.Pattern[str] = re.compile(
    r"rmtree|os\.remove|os\.unlink|os\.rmdir|\.unlink\(|\.rmdir\("
)
# DB-135: node / perl code that deletes (also an argument of a script: every word)
NODE_DEL: str = r"\b(rm|rmdir|unlink)(Sync)?\s*\("
PERL_DEL: str = r"\b(unlink|rmdir|rmtree|remove_tree)\b"
PS_DELETERS: frozenset[str] = frozenset({"remove-item", "ri", "rd", "del", "erase"})
# ... or when the line has only these (each by its bare name), sed -n that prints, rk
# ledger commands and Python code that _py_harmless knows: none of them runs a file the
# line wrote (DB-291). Not sort, diff and rg: an option of theirs starts a program
SHOWS: frozenset[str] = hook.shell.TEXT_ONLY | {
    "egrep", "fgrep", "cut", "date", "uptime", "pwd", "sleep", "stat", "which",
}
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
# a word that git checkout can only read as a path, in any folder: it starts with :, /,
# \, a drive (C:/) or . (but ...main is a commit), ends with /, or holds a glob or a
# {a,b} list
PATH_WORD: re.Pattern[str] = re.compile(
    r"^[:/\\]|^[A-Za-z]:[/\\]|^\.(?!\.\.)|/$|[*?[]|\{[^{},]*,[^{}]*\}"
)
SSH_ARG: str ="BbcDEeFIiJLlmOoPpQRSWw"  # ssh -X <value>
FIND_EXEC: frozenset[str] = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# fd's -x / -X, also behind other letters (none that takes a value) or with the command
# in the same word; that word is the group
FD_EXEC: re.Pattern[str] = re.compile(
    r"(?:--exec(?:-batch)?(?:=|$)|-[^-eEtdSocjCxX]*[xX])(.*)", re.S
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
DEL_WORDS: str = (
    r"rm|rmdir|unlink|-delete|rmtree|rimraf|srm|--del(ete)?"
    r"|--remove-(source|sent)-files"
)
BIG_DEL: str = (
    rf"(^|[^\w.-])({DEL_WORDS}|clean|remove|prune)\b|(rm|rmdir|unlink)Sync\b"
)
# in a line over MAX_CMD, most often a file's text, "a clean run" is no delete: clean,
# prune and remove count behind git (or as Python's call) only
LONG_DEL: str = (
    rf"(^|[^\w.-])({DEL_WORDS}|--remove-files)\b|(rm|rmdir|unlink)Sync\b"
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


# ---- guard-delete -------------------------------------------------------------


def _folders(cmds: list[hook.shell._Cmd], cwd: str) -> list[str]:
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
    if not (hook.shell.SHELL_WORD.search(f) or GLOB_WORD.search(f)):
        return os.path.basename(f).lower() in calls
    # zsh: =rk is rk's path, $F:s,a,b, changes the value; {rk,x.y} is two words
    if f[:1] == "=" or "{" in f or (":" in f and ("$" in f or hook.shell.SUB in f)):
        return True
    last: str = re.sub(r"\$\w+", "$", f).rsplit("/", 1)[-1].lower()
    end: str = re.split(rf"[$`}}*?()~{hook.shell.SUB}\[\]]", last)[-1]
    return last in calls if end == last else any(n.endswith(end) for n in calls)


def _writes(cmds: list[hook.shell._Cmd], win: bool, cwd: str) -> tuple[bool, bool]:
    """(whether a file that the line writes may be a program it calls, whether all its
    files are .md files outside .git, which no git config names as a program). Links
    are followed, of a file, its folders and a called program. A Python shows no
    file: a string in its code that names a called program counts, and its line never
    writes notes alone. A word the shell still changes is no note."""
    import shutil

    calls: set[str] = set()
    for word in {c.argv[0] for c in cmds if c.argv}:  # each looked up once
        at_path: str = os.path.realpath(shutil.which(word) or word)
        calls |= {hook.shell._name(word, win), os.path.basename(at_path).lower()}
    at: list[str] = _folders(cmds, cwd)
    # printf *\ * takes a file named -va[$(cmd)] for its -v, and bash runs cmd
    own: bool = any(
        c.words[:1] == ["printf"] and "".join(c.words[1:2])[:1] in ("*", "[")
        for c in cmds
    ) and any(
        "$(" in a or "`" in a or hook.shell.PY.fullmatch(a)
        for c in cmds for a in [*c.words, *c.targets]
    )
    notes: bool = True
    for c in cmds:
        for f in [*c.targets, *_written(c.argv, win)]:
            # >&2, >&-, >/dev/null
            if f.isdigit() or f == "-" or hook.shell.DEVICE.fullmatch(f):
                continue
            ends: list[str] = []  # where it may end up; none: not known
            if not (hook.shell.SHELL_WORD.search(f) or GLOB_WORD.search(f)) and (
                hook.shell._absolute(f) or "" not in at
            ):
                ends = [
                    os.path.realpath(os.path.join(d, hook.base._drive(f))) for d in at
                ]
            own = own or _may_call(f, calls) or any(
                os.path.basename(p).lower() in calls for p in ends
            )
            notes = notes and bool(ends) and all(
                p.endswith(".md") and ".git" not in p.split(os.sep) for p in ends
            )
        if c.argv and hook.shell._is_py(hook.shell._name(c.argv[0], win), win):
            notes = False
            own = own or any(_py_names(b, calls) for b in c.bodies)
    return own, notes


def _py_names(text: str, calls: set[str]) -> bool:
    """A string of the Python code `text` ends in a name of `calls` ("venv/bin/rk").
    Limit: a name put together from pieces ("r" + "k") is not seen."""
    tree: ast.AST | None = hook.shell._py_tree(text)
    return tree is not None and any(
        os.path.basename(os.fsdecode(n.value)).lower() in calls
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes))
    )


def _harmless(c: hook.shell._Cmd, notes: bool) -> bool:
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
        return not re.match(rf"[-{{$*?\[{hook.shell.SUB}]", first) or bool(
            re.search(r"\s", first)
            and re.match(rf"-[^v{{$*?\[`{hook.shell.SUB}]|[*\[]", first)
        )
    if w[0] in SHOWS or (w[0] == "sed" and hook.team._reads(w)):
        return True
    if w[0] in ("test", "["):  # -v and -eq evaluate a subscript: a[$(cmd)]
        return not any("$(" in a or "`" in a or "{" in a for a in w) and not (
            any("$" in a or hook.shell.SUB in a for a in w)
            and any(a in TEST_EVAL for a in w)
        )
    if w[0] == "git":  # git log --output=<file> writes one that _writes does not see
        return notes and hook.shell._text_only(w, False) and not any(
            "--ou" in a or "{" in a for a in w
        )
    if w[0] == "rk" and w[1:2] and w[1] in RK_LEDGER | RK_NOTES:
        return (
            notes
            or not (  # set --commit, also from a word not yet read
                w[1] in RK_GIT | RK_NOTES
                or any(a.startswith("--c") for a in w[2:])
                or (
                    w[1] == "set"
                    and any(re.search(rf"[$`{{*?\[{hook.shell.SUB}]", a) for a in w)
                )
            )
        )
    return (
        bool(hook.shell.PY.fullmatch(w[0]))
        and w[1:] in (["-I"], ["-I", "-"])
        and not c.reads
        and len(c.bodies) == 1
        and isinstance(c.bodies[0], hook.shell._Raw)
        and hook.shell._py_harmless(c.bodies[0])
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
        hook.shell._line_opt(a, argv[k + 1 : k + 2], short, long)[0]
        for k, a in enumerate(argv)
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
    n: str = hook.shell._name(argv[0], win)
    ops: list[str] = [a for a in argv[1:] if a[:1] != "-"]
    if n in ("tee", "truncate", "sponge"):
        return ops
    if n == "sed" and any(
        a.startswith("--in-place") or _flag(a, "i", "--in-place") for a in argv[1:]
    ):
        return ops
    # the rest of the word after -M, -m, -I, -e or -E is its value: -Mstrict; one word
    # may hold several options: '-w -i'
    if n == "perl" and any(re.match(r"-[^MmIeE]*i", a) for a in argv[1:]):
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
        if (
            hook.shell.SHELL_WORD.search(w)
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
        self.seen: set[tuple[str, bool, bool, bool]] = set()  # judged once (crit1 B1)

    def _nested(self, text: str, depth: int, live: bool = False) -> None:
        """Judge `text`, which a command of a line at `depth` runs as a line of its
        own, as bash and as dash reads it: sh is dash on Debian and Ubuntu, and which
        shell reads it is often not known. The two differ at &> and $'."""
        self.line(text, depth + 1, live=live)
        if "&>" in text or "$'" in text:
            try:
                self.line(text, depth + 1, live=live, dash=True)
            except hook.shell._TooDeep:
                raise
            except hook.shell._Unreadable as e:  # bash reads it: no reason to ask alone
                if re.search(BIG_DEL, text, re.A):
                    self.unread = self.unread or str(e)

    def line(
        self, text: str, depth: int, ps: bool = False, live: bool = False,
        dash: bool = False,
    ) -> None:
        """Judge `text` as a command line. A heredoc body is a command when `live`
        (something outside runs it), when its command or one it is piped into runs
        code, when it sits in a $( ) and the line runs code, or when its pipeline
        writes a file and a command of the line does more than show text (it may run
        that file: crit5 F1); else it is data. It is data too when every command of
        the line is _harmless, nothing in it is a $( ) or an ODD_WORD, and it writes
        over no program it calls (DB-291). `dash`: see _nested."""
        if depth > DEPTH:
            raise hook.shell._TooDeep("nested too deep")
        win: bool = self.win or ps
        if (text, ps, live, dash) in self.seen:
            return
        self.seen.add((text, ps, live, dash))
        # a nested line starts after what came before it; its own cd ends with it
        outer: tuple[str, bool, bool] = (self.cwd, self.fed, self.chdir)
        if depth:  # bash -c, ssh, eval, ...: the folder is unknown (DB-260's ceiling)
            self.cwd = ""
        lx: hook.shell._Lexer = hook.shell._Lexer(text, ps, self.work, dash=dash)
        lx.spend(len(text))
        top, subs = lx.run()
        if win and any(_ps_del(s) for s in [top, *subs]):
            self.deny = True
        pipes: list[tuple[bool, list[hook.shell._Cmd]]] = [
            (insub, p) for insub, skel in [(False, top), *((True, s) for s in subs)]
            for p in hook.shell._pipelines(hook.shell._words(skel), lx.docs)
        ]
        for _, pipe in pipes:
            for c in pipe:
                c.argv = hook.shell._argv(c.words, win)
                tee: bool = bool(c.argv) and hook.shell._name(c.argv[0], win) == "tee"
                c.writes = (
                    c.writes
                    or tee
                    and any(
                        a[:1] != "-" and not hook.shell.DEVICE.fullmatch(a)
                        for a in c.argv[1:]
                    )
                )
                # the path text first, for every command: a part that does not read
                # stops the walk below (DB-244 adds the folder there)
                for f in [*c.targets, *_written(c.argv, win)]:
                    self.ledger = self.ledger or hook.base.guarded_file(f) or ""
        cmds: list[hook.shell._Cmd] = [c for _, pipe in pipes for c in pipe]
        said: str | None = _doc_sub(top, [c for insub, p in pipes if insub for c in p])
        # $'x\ny' and PowerShell's "x`ny": _Lexer drops the escape and keeps the n
        odd: bool = bool(re.search(r"\$'[^']*\\", text)) or (ps and "`" in text)
        plain: bool = all(hook.shell._text_only(c.argv, win) for c in cmds)
        runner: bool = any(hook.shell._runs_code(c.argv, win) for c in cmds)
        harmless: bool = False
        if lx.docs and not (depth or live or subs or ODD_WORD.search(lx.shown())):
            own, notes = _writes(cmds, win, self.cwd)
            harmless = not own and all(_harmless(c, notes) for c in cmds)
        # a plain cd is followed only where every command of the line runs in this
        # shell, once: no ( ), &, if, loop or function; none in the PowerShell tool
        follow: bool = not (depth or ps) and all(
            set(p[0].ops) <= {";", "&&", "||"}
            and not any(w in hook.shell.RESERVED for c in p for w in c.words[:1])
            for insub, p in pipes if not insub
        )
        moved: bool = False  # a cd came before
        maybe: bool = False  # it has run only if the && chain got here (x && cd d && y)
        for insub, pipe in pipes:
            op: str = "".join(pipe[0].ops[:1])
            if (moved and insub) or (maybe and op != "&&"):  # a $( ) may run before it
                self.cwd, maybe = "", False
            runs: list[bool] = [hook.shell._runs_code(c.argv, win) for c in pipe]
            py: list[bool] = [
                hook.shell._is_py(hook.shell._name(c.argv[0], win), win)
                if c.argv
                else False
                for c in pipe
            ]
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
                self.fed = any(
                    hook.shell._name(w, win) in ("xargs", "parallel") for w in pre
                )
                if any(AWAY.match(w) for w in pre):
                    self.cwd, self.chdir = "", True
                if any(w.startswith("GIT_") and "=" in w for w in pre):
                    self.unsure = True  # another index, folder or config for git
                for f in [*c.targets, *_written(c.argv, win)]:
                    self.ledger = self.ledger or self._guarded(f)
                wl, opaque = hook.shell._wrapper_lines(c.words, win)
                self.deny = self.deny or opaque
                for ln in wl:
                    self._nested(ln, depth)
                self.texts = None if odd else (c.bodies, said)
                self._simple(c.argv, depth, win)
                nets, capped = hook.shell._net(c.words, c.argv, win)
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
                if c.argv and hook.shell._name(c.argv[0], win) in CD_WORDS:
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
        for ln in hook.shell._py_starts(text) if py else []:
            try:
                self._nested(ln, depth)
            except hook.shell._TooDeep:
                raise
            except hook.shell._Unreadable as e:  # agent.run("it's done") is no command
                if re.search(BIG_DEL, ln, re.A):
                    self.unread = self.unread or str(e)
        try:
            self._nested(text, depth, live=True)
        except hook.shell._TooDeep:
            raise
        except hook.shell._Unreadable as err:
            read: bool = (
                not py
                and str(err) == hook.shell.OPEN_QUOTE
                and self._closed(text, depth)
            )
            for ln in [] if py else text.split("\n"):
                try:
                    self._nested(ln, depth, live=True)
                except hook.shell._TooDeep:
                    raise
                except hook.shell._Unreadable as e:
                    self.unread = self.unread or ("" if read else str(e))

    def _closed(self, text: str, depth: int) -> bool:
        """`text` reads with a ' or " added at its end (D-545); it is judged so."""
        for q in ("'", '"'):
            try:
                self._nested(text + q, depth, live=True)
                return True
            except hook.shell._TooDeep:
                raise
            except hook.shell._Unreadable:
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
        what: str | None = hook.base.guarded_file(f)
        if what or hook.shell._absolute(f) or hook.shell.SHELL_WORD.search(f):
            return what or ""
        if self.base and self.chdir and not self.cwd:
            name: str = ntpath.basename(f)
            what = hook.base.guarded_file(f"pm/{name}") or hook.base.guarded_file(
                f"pm/stages/s/{name}"
            )
            return what or ""
        at: str = self.cwd or self.base
        if at:
            p: str = os.path.join(at, f)
            what = hook.base.guarded_file(p) or hook.base.guarded_file(
                os.path.realpath(p)
            )
        return what or ""

    def _cmd(self, words: list[str], depth: int, win: bool) -> None:
        """A simple command from its words: the lines its wrappers run (DB-166), then
        its argv."""
        lines, opaque = hook.shell._wrapper_lines(words, win)
        self.deny = self.deny or opaque
        for ln in lines:
            self._nested(ln, depth)
        self._simple(hook.shell._argv(words, win), depth, win)

    def _simple(self, argv: list[str], depth: int, win: bool) -> None:
        if not argv:
            return
        names: list[str] = [hook.shell._name(w, win) for w in argv]
        args: list[str] = argv[1:]
        i: int
        # ponytail: a pattern as the command word ({rm,-rf,x}, /bin/r[m]) is not
        # expanded; asking for it misfired on globs in text fed to python, case
        # patterns and heredoc bodies (crit1 N1). Expand braces/globs to catch it.
        if names[0] in hook.shell.DELETERS or (win and names[0] in PS_DELETERS):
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
            self._nested(" ".join(args[i:]), depth)
        elif names[0] == "trap":  # trap [--] 'command' signal...
            i = 1 if args[:1] == ["--"] else 0
            self._nested("".join(args[i:i + 1]), depth)
        elif names[0] in ("su", "fish"):
            for ln in _values(argv, "c", "--command"):
                self._nested(ln, depth)
        elif names[0] in ("fd", "fdfind"):
            self._fd(args, depth, win)
        elif names[0] == "tar":
            self.deny = self.deny or any(
                hook.shell._long(a, ("--remove-files",)) for a in args
            )
        elif names[0] in hook.shell.RUN_VERBS:
            self._run_verb(names[0], args, depth, win)
        elif names[0] == "ssh":  # ssh [options] host command...
            i = 0
            while i < len(args) and args[i].startswith("-"):
                i += 2 if len(args[i]) == 2 and args[i][1] in SSH_ARG else 1
            self._nested(" ".join(args[i + 1:]), depth)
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
        elif names[0] in hook.shell.PKG_RUN | hook.shell.PKG_EXEC:
            self._pkg(names[0], args, depth, win)
        elif names[0] == "uvx":  # uvx / uv run / uv tool run|uvx <cmd> (DB-201)
            self._run_from(args, frozenset(), depth, win)
        elif names[0] == "uv":  # uv tool takes options before run (crit8 m1)
            for k in hook.shell._pkg_verbs(args, frozenset()):
                self._spend(len(args) - k)
                if args[k] == "run":
                    self._run_from(args[k + 1:], frozenset(), depth, win)
                elif args[k] == "tool":
                    for j in hook.shell._pkg_verbs(args[k + 1:], frozenset()):
                        if args[k + 1 + j] in ("run", "uvx"):
                            self._run_from(args[k + 2 + j:], frozenset(), depth, win)
        # I2 (T-303, arch2-r1): rk or its script file (rk with .py), or a Python /
        # uv / uvx running that file, rk or a module ending .rk (-m
        # research_kit.scripts.rk; crit5 m2), with teardown and --run (or --ru, a
        # prefix argparse takes) removes worktrees and branches
        if (
            (os.path.splitext(names[0]) in (("rk", ""), ("rk", ".py")) or (
                (hook.shell._is_py(names[0], win) or names[0] in ("uv", "uvx"))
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
            if hook.shell._is_py(n, win):
                code: list[str] | None = hook.shell._py_code(argv[k + 1:])
                # an option _py_code does not know: every word, the 0.2.10 rule
                if any(PYDEL.search(w) for w in (argv if code is None else code)):
                    self.deny = True
        # sh / bash ... -c 'cmd' anywhere in the words (docker exec c sh -c ...)
        k: int = next(
            (k for k, n in enumerate(names) if n in hook.shell.SHELLS), len(argv)
        )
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
            self._nested(argv[i], depth)

    def _pkg(self, tool: str, args: list[str], depth: int, win: bool) -> None:
        """npx / bunx / pnpx and npm / pnpm / yarn / bun with arguments `args`
        (DB-166): the line of -c / --call / --shell-mode, joined with the words after
        it (pnpm runs them in a shell), a rimraf they run as a bin (exec|dlx|x, yarn /
        pnpm / bun <bin> and run <bin>), the command exec (npm x too: F6) runs and the
        line bun exec runs, also after global options (pnpm -C d run: F7), the words
        _pkg_verbs gives read as the verb (pnpm -w, npm --loglevel silent: DB-196), and
        node code of bun -e / --eval / -p and yarn node (DB-200)."""
        names: list[str] = [hook.shell._name(w, win) for w in args]
        for j, a in enumerate(args):
            if a in ("-c", "--call", "--shell-mode") and j + 1 < len(args):
                self._nested(args[j + 1], depth)
                self._nested(" ".join(args[j + 1:]), depth)
            elif a.startswith("--call="):
                self._nested(a[7:], depth)
        if tool in hook.shell.PKG_RUN:
            self.deny = self.deny or any(n.split("@")[0] == "rimraf" for n in names)
            return
        if tool == "bun":  # bun runs node code from its command line, as node does
            self.deny = self.deny or any(re.search(NODE_DEL, a, re.A) for a in args)
        sure: frozenset[str] = PKG_SURE[tool]
        flags: frozenset[str] = PKG_FLAGS[tool]
        # npm -- exec rm x (crit8 m2)
        for k in hook.shell._pkg_verbs(args, sure, True, flags):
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
                    self._nested(" ".join(args[start:]), depth)
                elif verb == "exec" or (tool == "npm" and verb == "x"):
                    self._run_from(args[k + 1:], sure, depth, win)
            elif tool != "npm":  # yarn / pnpm / bun <bin> and run <bin> (T-267 m2)
                bins: list[str] = (
                    [verb]
                    if verb != "run"
                    else [
                        names[k + 1 + s]
                        for s in hook.shell._pkg_verbs(args[k + 1 :], sure, True)
                    ]
                )
                self.deny = self.deny or any(b.split("@")[0] == "rimraf" for b in bins)

    def _run_from(
        self, args: list[str], sure: frozenset[str], depth: int, win: bool
    ) -> None:
        """The command npm exec, uv run, uvx, ... runs from `args`, read from each word
        that may be its first (_pkg_verbs: DB-196, DB-201)."""
        for s in hook.shell._pkg_verbs(args, sure, True):
            self._spend(len(args) - s)
            self._cmd(args[s:], depth, win)

    def _run_verb(self, tool: str, args: list[str], depth: int, win: bool) -> None:
        """The command that `poetry run`, `conda run`, `mise exec` ... (RUN_VERBS) runs.
        mise names tools before it (mise x node@20 -- rm) and takes a line with -c."""
        for k in hook.shell._pkg_verbs(args, frozenset()):
            if args[k] not in hook.shell.RUN_VERBS[tool]:
                continue
            self._run_from(args[k + 1:], frozenset(), depth, win)
            if tool == "mise":
                cut: int = args.index("--", k) if "--" in args[k:] else len(args)
                self._cmd(args[cut + 1:], depth, win)
                for ln in _values(args[k + 1:cut], "c", "--command"):
                    self._nested(ln, depth)

    def _fd(self, args: list[str], depth: int, win: bool) -> None:
        """The commands of fd's -x and -X, each up to a ; or the end."""
        seg: list[str] | None = None
        for a in [*args, ";"]:
            found: re.Match[str] | None = FD_EXEC.fullmatch(a)
            if seg is not None and a == ";":
                self._cmd(seg, depth, win)
                seg = None
            elif seg is not None:
                seg.append(a)
            elif found:
                seg = [found[1]] if found[1] else []

    def _spend(self, n: int) -> None:
        """Count n words of a package-runner reading in the work budget, as _Lexer
        counts characters: an option list read many ways (_pkg_verbs) must not outrun
        the hook's timeout."""
        self.work[0] += n
        if self.work[0] > hook.shell.WORK:
            raise hook.shell._TooDeep(f"over {hook.shell.WORK} characters to scan")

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
        vals, rest, cwd = hook.shell._git_split(args, cwd)
        if any(not k.startswith(GIT_KEYS) for k, _ in vals) or any(
            w[:1] == "-" and w not in GIT_FLAGS for w in args[:len(args) - len(rest)]
        ):
            self.unsure = True
        for key, v in vals:  # only aliases and command-valued keys run (blind1 F6)
            if key.startswith("alias.") and not v.startswith("!"):
                try:  # a git subcommand line (crit1 m2)
                    self._git(shlex.split(v), depth + 1, cwd, whole=False)
                except ValueError as e:
                    raise hook.shell._Unreadable(str(e).lower()) from None
            elif key.startswith(("alias.", "pager.")) or key.endswith(GIT_CMD_KEYS):
                self._nested(v.lstrip("!"), depth)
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
                what: str = (
                    " ".join(over).replace(hook.shell.SUB, "...")
                    or "every tracked file"
                )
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
        elif sub == "submodule" and "foreach" in more:  # one word: a line for sh
            run: list[str] = more[more.index("foreach") + 1:]
            while run and run[0][:1] == "-":
                run = run[1:]
            if len(run) == 1:
                self._nested(run[0], depth)
            else:
                self._cmd(run, depth, self.win)
        elif sub == "rebase":
            for ln in _values(more, "x", "--exec"):
                self._nested(ln, depth)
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

    def _ran(self, c: hook.shell._Cmd, win: bool) -> None:
        """What command `c` of the line means for a later git commit on it (_commit):
        an rk command may have written the ledger; one that may have changed another
        file, or the index, makes that commit unknown."""
        name: str = hook.shell._name(c.argv[0], win) if c.argv else ""
        if name == "rk" and c.argv[1:2] and c.argv[1] in RK_LEDGER and (
            c.argv[1:3] != ["add", "stage"]  # it may write the stage's folder
        ):
            self.logged = True
            self.taken.discard(LEDGER_FILE)
        elif not (
            hook.shell._text_only(c.argv, win) or name in CD_WORDS or name in QUIET
        ):
            self.unsure = True
        elif name == "git" and any(
            hook.shell._long(w, ("--output",)) for w in c.argv[1:]
        ):
            self.unsure = True  # git diff --output=<file>
        elif name == "export" and any(
            w.startswith("GIT_") or hook.shell.SHELL_WORD.search(w.split("=", 1)[0])
            for w in c.argv[1:]
        ):
            self.unsure = True
        for f in [*c.targets, *_written(c.argv, win)]:
            if f.isdigit() or f == "-" or f.startswith("/dev/"):
                continue  # >&2, >&-, >/dev/null
            if (
                not hook.shell._absolute(f)
                or hook.shell.SHELL_WORD.search(f)
                or not hook.team._in_temp(f)
                or (not self.cwd or hook.team._inside(f, self.cwd))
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
        if any(hook.shell.SHELL_WORD.search(p) for p in paths):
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
            if not hook.shell._long(w, COMMIT_FLAGS + COMMIT_VALUE):
                return None
            every = every or hook.shell._long(w, ("--all",))
            include = include or hook.shell._long(w, ("--include",))
            if hook.shell._long(w, COMMIT_VALUE):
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
        if name == "m" or hook.shell._long(name, ("--message", "--trailer")):
            if "$" in value or (said is None and hook.shell.SUB in value):
                return ""
            value = value.replace(hook.shell.SUB, said or "")
            # git takes Task=T-7 too
            if name != "m" and hook.shell._long(name, ("--trailer",)):
                ends.append(value.replace("=", ":", 1))
            else:
                text.append(value)
        elif name == "F" or hook.shell._long(name, ("--file",)):
            body: str | None = _doc_text(bodies[0]) if len(bodies) == 1 else None
            if body is None:
                return ""
            text.append(body)
        # they take a -m beside them
        elif hook.shell._long(name, ("--fixup", "--squash")):
            return ""
    return "\n\n".join([*text, *ends]) if text else ""


def _doc_text(body: str) -> str | None:
    """A heredoc or here-string as its command gets it; None when the shell may change
    it first (an unquoted end word, <<-)."""
    if isinstance(body, hook.shell._Raw) or not re.search(
        rf"[$`\\\t{hook.shell.SUB}]", body
    ):
        return body
    return None


def _doc_sub(top: str, inner: list[hook.shell._Cmd]) -> str | None:
    """What the one $( ) of the line `top` gives, `inner` its commands, when it only
    shows a heredoc: git commit -m "$(cat <<'EOF' ...)". ponytail: None with a second
    $( ), backtick or ${ } on the line, since a SUB does not say which one it is."""
    if (
        top.count(hook.shell.SUB) != 1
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
            if not hook.shell._long(w, ADD_FLAGS):
                return None
            if hook.shell._long(w, ("--all", "--no-ignore-removal")):
                whole = True
            elif hook.shell._long(w, ("--update",)):
                whole, new = True, False
        elif w[:1] == "-" and w != "-":
            if any(ch not in "Auv" for ch in w[1:]):
                return None
            whole = whole or "A" in w or "u" in w
            new = new and "u" not in w
        else:
            ops.append(w)
    if any(hook.shell.SHELL_WORD.search(p) for p in ops):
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
    hung: bool = hook.base._HUNG[0]
    left: float = min(2.0, by - time.monotonic()) if by else 2.0
    if left <= 0:
        return 124, ""
    got: tuple[int, str] = hook.base._run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", cwd, *args],
        "/", merge=False, timeout=left,
    )
    hook.base._HUNG[0] = hung
    return got


def _would_lose(paths: list[str], cwd: str, settle: bool = False) -> bool:
    """A tracked file in `paths` (none, or one the shell still changes: in the whole
    tree) has uncommitted changes, or git cannot tell: the folder is unknown, git
    fails or takes over 2 s (DB-260). `settle` (--ours / --theirs, C9): the files
    come from the index, so an unmerged file (settled) and one changed only in the
    index lose nothing; any other change does (DB-262)."""
    if not cwd:
        return True
    if any(hook.shell.SHELL_WORD.search(p) for p in paths):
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
    if (
        to[:1] in ("", "-")
        or hook.shell.SHELL_WORD.search(to)
        or not (cwd or hook.shell._absolute(to))
    ):
        return ""
    return os.path.normpath(os.path.join(cwd, hook.base._drive(to)))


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
        return any(o in names or hook.shell._long(o, names) for o in opts)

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
        top, subs = hook.shell._Lexer(line, False, [0]).run()
        toks: list[tuple[bool, str]] = hook.shell._words(top)
    except hook.shell._Unreadable:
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
        for pipe in hook.shell._pipelines(toks, []) for c in pipe
    ]
    cmds = [w for w in cmds if w not in ([], ["}"])]
    plain: bool = all(
        w[0] in hook.team.READERS for w in cmds
    ) and hook.team._plain_vars(cmd)
    if not plain and _expands(line):
        return False
    return not subs and all(_waste_reads(w, cmd) for w in cmds)


def _waste_reads(w: list[str], cmd: str) -> bool:
    """DB-316: the words `w` of a simple command of `cmd` only read (team._reads); so
    does rk run [-C <dir>] -- <words> when those do, and a plain sh -c '<line>' (also
    bash; no other option or word) when _waste_read_only says so of the line. Not when
    the inner shell may read the line otherwise than it stands here: with \\$ (in "..."
    the outer shell drops the \\, shlex keeps it), an unprintable character in `cmd`
    (_words shows hook.shell.HIDE's as separators), or &> and $' for sh, which may be
    dash: there a command follows the &, and \\' ends the quote."""
    if w[:2] == ["rk", "run"]:
        w = w[4:] if w[2:3] == ["-C"] else w[2:]
        if w[:1] != ["--"] or len(w) < 2:
            return False
        w = w[1:]
    if len(w) == 3 and w[0] in ("sh", "bash") and w[1] == "-c":
        odd: tuple[str, ...] = ("\\$", "&>", "$'") if w[0] == "sh" else ("\\$",)
        return (cmd.isprintable() and not any(x in w[2] for x in odd)
                and _waste_read_only(w[2]))
    return hook.team._reads(w)


def _ps_del(skel: str) -> bool:
    """The PowerShell regexes, on a lexed skeleton: quoted separators are hidden there,
    so `git commit -m "fix; rm x"` is text (crit1 m1). A quoted comma or = starts no
    command either ("Add cp, rm and mv"), nor does the = of a bash test
    ([ "$a" = rm ]); any other = may be PowerShell's: $x = rm f deletes."""
    bare: str = PS_QUOTED.sub(lambda m: re.sub("[,=]", "_", m.group()), skel)
    bare = PS_TEST.sub(" _ ", bare)
    return (
        any(hook.shell._hit(p, bare) for p in PS_DEL)
        or any(
            hook.shell._hit(a, skel) and hook.shell._hit(b, skel) for a, b in PS_PAIRS
        )
        or (hook.shell._hit(PS_WRAP, skel) and hook.shell._hit(PS_WORD, skel))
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
    win: bool = powershell or hook.base.WINDOWS
    judge: _Judge = _Judge(win, cwd)
    why: str = ""
    try:
        # ponytail: judged by delete words alone (errs on deny)
        if len(cmd) > hook.shell.MAX_CMD:
            judge.deny = bool(re.search(LONG_DEL, cmd, re.A))
            raise hook.shell._Unreadable(f"too long to read, use {_write_tool()}")
        judge.line(cmd, 0, powershell)
    except hook.shell._Unreadable as e:
        why = str(e)
        if judge.work[0] > hook.shell.WORK:  # as over MAX_CMD (D-140; crit1 n1)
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


def _write_tool() -> str:
    """How a refusal names the tool that writes a file."""
    return {
        "codex": "apply_patch",
        "opencode": "the write or edit tool",
        "vibe": "the write_file or edit tool",
    }.get(hook.base._harness(), "the Write tool")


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
    }.get(hook.base._harness(), "it asks the user.")
    return hook.base._deny(
        f"{TO_WASTE} Lead: run the research-kit waste helper (bash "
        f"{shlex.quote(hook.base.shipped('waste.sh'))}"
        f' <who> "<reason>" <path>); {ask} '
        "Temp/scratchpad files: leave them. If the delete word is only text (a "
        "report, a doc, a commit message) and the same command also runs "
        f"something, split it, or write that file with {_write_tool()} instead of "
        "a heredoc. Never rephrase the delete to get around this."
    )
