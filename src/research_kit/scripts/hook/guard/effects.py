"""What a command does to files: the folder it runs in, the files it writes, what it
would delete or overwrite, and what git says of that.

delete.py judges a line by it. A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import ntpath
import os
import re
import time
from typing import NamedTuple

from research_kit.scripts import hook
from research_kit.scripts.hook import guard

# ---- constants: git -----------------------------------------------------------------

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
# the word after one of them is an option or operand of its own (dry_run)
DRY_FLAGS: frozenset[str] = frozenset({
    "--archive", "--cached", "--checksum", "--compress", "--del", "--delete",
    "--delete-after", "--delete-before", "--delete-delay", "--delete-during",
    "--delete-excluded", "--force", "--human-readable", "--ignore-unmatch",
    "--interactive", "--itemize-changes", "--progress", "--quiet", "--recursive",
    "--remove-source-files", "--stats", "--verbose",
})

# after one of these the folder of the rest of the line is unknown, unless it is a plain
# cd (cd_to, DB-260); before the command word, env -C, sudo -D and GIT_DIR=... move git
# away for that command
CD_WORDS: frozenset[str] = frozenset({
    "cd", "pushd", "popd", "chdir", "sl", "set-location", "push-location",
    "pop-location",
})

# ---- words and options --------------------------------------------------------------


def has_flag(word: str, short: str, long: str) -> bool:
    """`word` is option `long`, or a short-option cluster holding one of `short`."""
    return word == long or (
        word[:1] == "-" and word[1:2] != "-" and any(c in short for c in word[1:])
    )


def operands(words: list[str]) -> str:
    """The words that are no options, for an ask text; "?" for none."""
    return " ".join(w for w in words if not w.startswith("-")) or "?"


def option_values(argv: list[str], short: str, long: str) -> list[str]:
    """The values that the option -`short` or `long` has in `argv`."""
    found: list[str | None] = [
        guard.shell.line_opt(a, argv[k + 1 : k + 2], short, long)[0]
        for k, a in enumerate(argv)
    ]
    return [v for v in found if v]


def after_options(args: list[str], takes: frozenset[str]) -> list[str]:
    """`args` from the first word on that is no option; one in `takes` has the next word
    as its value."""
    i: int = 0
    while i < len(args) and args[i][:1] == "-":
        i += 2 if args[i] in takes else 1
    return args[i:]


def runs_py(c: guard.shell.Cmd, win: bool) -> bool:
    """The command word of `c` is a Python."""
    return bool(c.argv) and guard.shell.is_py(
        guard.shell.command_name(c.argv[0], win), win
    )


# ---- the files a command writes -----------------------------------------------------


def written_files(c: guard.shell.Cmd, win: bool) -> list[str]:
    """Every file `c` writes, by a redirection or as an operand, as it is written."""
    return [*c.targets, *_written(c.argv, win)]


def _written(argv: list[str], win: bool) -> list[str]:
    """The operands a command writes or moves: the files of tee, truncate, sponge,
    patch, sed -i, perl -i and awk -i inplace, every mv operand, the last operand of
    cp / ln / install / rsync, dd's of=, the -o of sort, curl and patch.
    That last operand, or -t's value, may be a folder, so each source's name in it is
    there too. Redirections are Cmd.targets."""
    if not argv:
        return []
    name: str = guard.shell.command_name(argv[0], win)
    ops: list[str] = [a for a in argv[1:] if a[:1] != "-"]
    if name in ("cp", "mv", "ln", "install", "rsync"):
        return _copies(name, argv, ops)
    if name == "dd":
        return [a[3:] for a in argv[1:] if a.startswith("of=")]
    if name in ("sort", "curl"):
        return option_values(argv, "o", "--output")
    if name == "patch":
        return ops + option_values(argv, "o", "--output")
    if name in ("tee", "truncate", "sponge") or _in_place(name, argv):
        return ops
    return []


def _copies(name: str, argv: list[str], ops: list[str]) -> list[str]:
    """What a copy or move with the operands `ops` writes: its last operand, and each
    name in every folder that may be the target; mv changes every operand."""
    folders: list[str] = ops[-1:]
    if name != "rsync":  # its -t keeps the times
        folders += option_values(argv, "t", "--target-directory")
    names: list[str] = [re.split(r"[/\\:]", op)[-1] for op in ops]
    copies: list[str] = [f"{d}/{n}" for d in folders for n in names]
    return (ops if name == "mv" else ops[-1:]) + copies


def _in_place(name: str, argv: list[str]) -> bool:
    """A sed, perl or awk that writes its result back into the files it reads."""
    if name == "sed":
        return any(
            a.startswith("--in-place") or has_flag(a, "i", "--in-place")
            for a in argv[1:]
        )
    # the rest of the word after -M, -m, -I, -e or -E is its value: -Mstrict; one word
    # may hold several options: '-w -i'
    if name == "perl":
        return any(re.match(r"-[^MmIeE]*i", a) for a in argv[1:])
    return name == "awk" and any(
        os.path.basename(lib).startswith("inplace")
        for lib in option_values(argv, "i", "--include")
    )


def guarded_at(path: str, team: bool = False, root: str = "") -> str | None:
    """guarded_file of `path`, or of the file that its links lead to; `root`: the
    project's folder, where it is known."""
    return hook.base.guarded_file(path, team, root) or hook.base.guarded_file(
        os.path.realpath(path), team, root and os.path.realpath(root)
    )


def beside_ledger(folder: str) -> bool:
    """rk's own ledger.jsonl lies beside the folder "ledger" that `folder` is or lies
    in, by its written or its real path: it is no program's module of that name. Or
    `folder` is or lies in that file itself."""
    for p in (os.path.normpath(folder), os.path.realpath(folder)):
        while p != os.path.dirname(p):
            name: str = os.path.basename(p).lower()
            if (name == "ledger" and os.path.isfile(p + ".jsonl")) or (
                name == "ledger.jsonl" and os.path.isfile(p)
            ):
                return True
            p = os.path.dirname(p)
    return False


def guarded_name(path: str, team: bool = False) -> str | None:
    """guarded_file of a file whose folder is not known, by its name alone: as if it lay
    where rk keeps its own (fails closed)."""
    path = path.rstrip("/\\")
    name: str = ntpath.basename(path)
    # a weekly ledger file, or a sync service's copy of one, lies below pm/ledger/
    weekly: bool = bool(
        re.fullmatch(r".*\d\d-w\d\d-ledger.*\.jsonl[. ]*(:.*)?", name, re.I)
    )
    folder: str = "pm/ledger" if weekly else "pm"
    if name.lower() == "ledger" and re.search(r"[^./\\]", ntpath.dirname(path)):
        return None  # src/ledger: another folder of that name
    return hook.base.guarded_file(f"{folder}/{name}", team) or hook.base.guarded_file(
        f"pm/stages/s/{name}", team
    )


# ---- the folders of a line ----------------------------------------------------------


def cd_to(words: list[str], cwd: str) -> str:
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
        or not (cwd or guard.shell.is_absolute(to))
    ):
        return ""
    return os.path.normpath(os.path.join(cwd, hook.base.drive(to)))


def run_folders(cmds: list[guard.shell.Cmd], cwd: str) -> list[str]:
    """The folders a command of the line may run in: `cwd` and where its cds lead to
    from there; "" among them: unknown."""
    at: list[str] = [cwd]
    for c in cmds:
        if c.argv and c.argv[0] in CD_WORDS:
            at = list(dict.fromkeys([*at, *(cd_to(c.words, d) for d in at)]))
            if len(at) > 50:
                return [""]
    return at


# ---- what a command would delete or overwrite ---------------------------------------


def dry_run(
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


def git_shows(sub: str, more: list[str]) -> bool:
    """`git <sub> <more>`, one that would delete, only shows what it would do or its
    help text, or (git rm --cached) leaves the file on disk."""
    action: str = ""
    if sub in ("stash", "worktree") and more:
        action, more = more[0], more[1:]
    if more in (["-h"], ["--help"]):
        return True
    if sub == "clean":
        return dry_run(more, "dfiqxX")
    if sub == "rm":
        return dry_run(more, "fqr", ("--dry-run", "--cached"))
    return sub == "worktree" and action == "prune" and dry_run(more, "v")


class Overwrites(NamedTuple):
    """The files that a git checkout, restore or switch overwrites; none when it only
    switches or creates a branch, or changes the index."""

    paths: list[str]
    every: bool = False  # every tracked file; `paths` is empty then
    settles: bool = False  # --ours / --theirs: it settles a conflict (would_lose)


def overwritten(
    call: hook.base.Call, sub: str, words: list[str], cwd: str, fed: bool
) -> Overwrites:
    """What `git <sub> <words>` (checkout, restore or switch, in `cwd`) overwrites.
    `fed`: xargs adds words, so the paths are unknown: every file."""
    opts, ops, after = _checkout_words(words)
    force: bool = _has(opts, "-f", "--force")
    settles: bool = _has(opts, "-2", "-3", "--ours", "--theirs")  # DB-262
    if sub == "switch":
        return Overwrites([], every=force or _has(opts, "--discard-changes"))
    if sub == "restore":
        if _has(opts, "-S", "--staged") and not _has(opts, "-W", "--worktree"):
            return Overwrites([])
        paths: list[str] = ops + (after or [])
    elif after is not None:  # what stands before -- is a commit
        paths = after
    else:  # git checkout <commit> <path>...: from the second word on always paths
        paths = ops if ops and _is_path(call, ops[0], cwd) else ops[1:]
    if fed or _has(opts, "--pathspec-from-file") or (force and not paths):
        return Overwrites([], True, settles)
    return Overwrites(paths, False, settles)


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
    return any(o in names or guard.shell.is_long(o, names) for o in opts)


def _is_path(call: hook.base.Call, word: str, cwd: str) -> bool:
    """The first operand of a git checkout without -- is a path: from its text alone
    (PATH_WORD, find's {}), or it exists in `cwd` (known), itself or a file where one
    of its folders was, and names no commit (git switches to a branch docs although a
    folder docs exists)."""
    if word == "{}" or PATH_WORD.search(word):
        return True
    return bool(cwd) and _taken(cwd, word) and bool(
        git_out(call, cwd, ["rev-parse", "-q", "--verify", word + "^{commit}"])[0]
    )


def would_lose(call: hook.base.Call, over: Overwrites, cwd: str) -> bool:
    """A tracked file that `over` names (with a path the shell still changes: any of the
    tree) has uncommitted changes, or git cannot tell: the folder is unknown, git fails
    or takes over 2 s (DB-260). With --ours / --theirs the files come from the index, so
    an unmerged file (settled) and one changed only in the index lose nothing; any other
    change does (DB-262)."""
    if not (over.paths or over.every):
        return False
    if not cwd:
        return True
    unread: bool = any(hook.constants.SHELL_WORD.search(p) for p in over.paths)
    paths: list[str] = [] if unread else over.paths
    rc, out = git_out(
        call, cwd,
        ["status", "--porcelain", "-z", "--untracked-files=no", "--", *paths],
    )
    gone: list[str] = [
        e for e in out.split("\0")
        if e and not (over.settles and (e[:2] in UNMERGED or e[1:2] == " "))
    ]
    if rc != 0 or any(e[:2] not in (" D", "D ") for e in gone):
        return True
    if not gone:
        return False
    # a deleted file comes back and nothing is lost, unless its place is taken
    rc, top = git_out(call, cwd, ["rev-parse", "--show-toplevel"])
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


def worktree_ask(target: str) -> str:
    """The ask text of `git worktree remove <target>` (also opencode's Code Mode
    opencode_worktree_remove)."""
    return (
        f"removes worktree {target} and the ignored files in it (git refuses if it "
        "has changed or untracked files); keeps files outside it"
    )


# ---- what git says ------------------------------------------------------------------


def git_out(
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


def git_changes(
    call: hook.base.Call, cwd: str, paths: list[str], by: float, new: bool = False
) -> dict[str, str] | None:
    """git status of `paths` in `cwd`: file name from the repo's top -> its two-letter
    code (`new`: untracked files too; a submodule by its commit, whatever the config
    ignores); None when git cannot tell (git_out: 2 s, and not past `by`)."""
    rc, out = git_out(call, cwd, [
        "status", "--porcelain", "-z", "--no-renames", "--ignore-submodules=dirty",
        f"--untracked-files={'all' if new else 'no'}", "--", *paths,
    ], by)
    return {e[3:]: e[:2] for e in out.split("\0") if e} if rc == 0 else None
