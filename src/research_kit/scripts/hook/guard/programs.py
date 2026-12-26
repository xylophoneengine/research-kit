"""What a program on a shell line deletes, asks about or runs, by its name.

PROGRAMS has a function for each program, GIT one for each subcommand of git. It gets
the `Judge` of the line (delete.py) and the words after the name, and notes a delete
(`deny`) or an ask there, or gives the judge what the program runs: a line (`nested`) or
the words of a command (`command`). A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable, Iterator
from functools import partial
from typing import NamedTuple

from research_kit.scripts import hook
from research_kit.scripts.hook import guard

# ---- constants ----------------------------------------------------------------------


class Language(NamedTuple):
    """What patterns find in code that rk has no parser for."""

    deletes: str  # it deletes (DB-135; also an argument of a script: every word)
    runs: tuple[str, ...]  # it starts a program: group 1 holds the texts it begins with
    needs: str = ""  # `runs` count only in code that names this
    raw: str = ""  # the quote whose text keeps its backslashes, but those of \\ and \'


# '...', "..." or `...`
TEXT: str = r"""(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|`(?:[^`\\]|\\.)*`)"""
NODE: Language = Language(
    r"\b(rm|rmdir|unlink)(Sync)?\s*\(",
    (rf"\b(?:exec|execFile|spawn)(?:Sync)?\s*\(\s*((?:{TEXT}[\s,\[]*)+)",),
    "child_process",  # /x/.exec("rm f") only searches a text
)
# a call and a `rm f` count only where a statement or a value may start:
# s/a/system("rm")/, s/the `rm` of a text/x/ and s{`rm`}{x} change files and pass. An
# edit with one of these signs or words right before it is refused, though it runs
# nothing: s/x = `rm f`/y/, s/print `rm f`/y/, s{a}{system("rm f")}
PERL: Language = Language(
    r"\b(unlink|rmdir|rmtree|remove_tree)\b",
    (
        r"(?:^|[;{}=(]|&&|\|\||\b(?:and|or|not|print|return)\b)\s*"
        rf"(?:system|exec)\b\s*(?:\(\s*)?((?:{TEXT}[\s,]*)+)",
        r"(?:^|[;=]|\b(?:print|return)\b)\s*(`[^`]*`)",
    ),
    raw="'",
)
# awk code that starts a program: system(...), print | "sh", "ls" | getline
AWK_RUNS: re.Pattern[str] = re.compile(r'\bsystem\s*\(|\|&?\s*(?:"|getline\b)')
# options that take the next word as their value (after_options)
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
# options of npm / pnpm / yarn / bun that always take the next word (pkg_verbs: any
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
# git -c keys whose value git runs as a shell command (endings, lower case)
GIT_CMD_KEYS: tuple[str, ...] = (
    "pager", "editor", "command", "program", "helper", "textconv", "clean",
    "smudge", "process", "driver", "difffilter", "external", "cmd", "uploadpack",
    "receivepack", "fsmonitor", "askpass", "hook",
)

# ---- programs that delete, or run a line or a command -------------------------------


def find(judge: guard.delete.Judge, args: list[str]) -> None:
    """find: -delete, and the command of each -exec, up to ; or +."""
    judge.deny |= "-delete" in args
    seg: list[str] | None = None
    for a in [*args, ";"]:
        if seg is not None and a in (";", "+", *FIND_EXEC):
            judge.command(seg)
            seg = None
        if a in FIND_EXEC:
            seg = []
        elif seg is not None:
            seg.append(a)


def fd(judge: guard.delete.Judge, args: list[str]) -> None:
    """The commands of fd's -x and -X, each up to a ; or the end."""
    seg: list[str] | None = None
    for a in [*args, ";"]:
        found: re.Match[str] | None = FD_EXEC.fullmatch(a)
        if seg is not None and a == ";":
            judge.command(seg)
            seg = None
        elif seg is not None:
            seg.append(a)
        elif found:
            seg = [found[1]] if found[1] else []


def eval_line(judge: guard.delete.Judge, args: list[str]) -> None:
    """eval [--] words: one line."""
    judge.nested(" ".join(args[1:] if args[:1] == ["--"] else args))


def watch(judge: guard.delete.Judge, args: list[str]) -> None:
    """watch [options] words: one line."""
    judge.nested(" ".join(guard.effects.after_options(args, WATCH_ARG)))


def trap(judge: guard.delete.Judge, args: list[str]) -> None:
    """trap [--] 'command' signal..."""
    judge.nested("".join(args[1:2] if args[:1] == ["--"] else args[:1]))


def su(judge: guard.delete.Judge, args: list[str]) -> None:
    """The line of su -c and fish -c."""
    for ln in guard.effects.option_values(args, "c", "--command"):
        judge.nested(ln)


def ssh(judge: guard.delete.Judge, args: list[str]) -> None:
    """ssh [options] host command..."""
    judge.nested(" ".join(guard.effects.after_options(args, SSH_ARG)[1:]))


def tar(judge: guard.delete.Judge, args: list[str]) -> None:
    """tar --remove-files deletes what it packs."""
    judge.deny |= any(guard.shell.is_long(a, ("--remove-files",)) for a in args)


def rsync(judge: guard.delete.Judge, args: list[str]) -> None:
    """An rsync that deletes at the source or the target, unless it is a dry run."""
    if judge.fed or not guard.effects.dry_run(args, RSYNC_FLAGS):
        judge.deny |= any(a == "--del" or a.startswith(RSYNC_DEL) for a in args)


def script(judge: guard.delete.Judge, args: list[str], lang: Language) -> None:
    """node or perl with code in one of its words that deletes, or behind -e, -E or -p
    that starts a program."""
    judge.deny |= any(re.search(lang.deletes, a, re.A) for a in args)
    for letter in "eEp":
        long: str = "--print" if letter == "p" else "--eval"
        for code in guard.effects.option_values(args, letter, long):
            judge.started(_started(code, lang))


def awk(judge: guard.delete.Judge, args: list[str], printed: bool = False) -> None:
    """awk code that starts a program, or (`printed`) prints into a shell: each of its
    texts may start a command line. Cut at every quote: the one in gsub(/"/, "") must
    not hide the texts behind it."""
    for code in args:
        if printed or AWK_RUNS.search(code):
            judge.started(re.split(r'(?<!\\)"', code))


def _started(code: str, lang: Language) -> list[str]:
    """The command lines that `code` starts: its one text, or its texts as words."""
    lines: list[str] = []
    for pattern in lang.runs if lang.needs in code else ():
        for call in re.finditer(pattern, code, re.S):
            words: list[str] = [
                _unquoted(t, t[0] == lang.raw)
                for t in re.findall(TEXT, call[1], re.S)
            ]
            lines.append(words[0] if len(words) == 1 else shlex.join(words))
    return lines


def _unquoted(text: str, raw: bool) -> str:
    """What the quoted `text` (TEXT) stands for: "a \\"b; c\\"" holds a quoted b; c.
    `raw`: only \\\\ and \\' lose a backslash, so that the shell gets \\( as it is."""
    return re.sub(
        r"\\([\\'])" if raw else r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1],
        text[1:-1], flags=re.S,
    )


# ---- programs that run another program by its name ----------------------------------


def _starts(
    judge: guard.delete.Judge, args: list[str], sure: frozenset[str] = frozenset()
) -> Iterator[list[str]]:
    """The commands that npm exec, uv run, uvx, ... may run from `args`: from each word
    on that may be its first (pkg_verbs: DB-196, DB-201)."""
    for k in guard.shell.pkg_verbs(args, sure, True):
        judge.spend(len(args) - k)
        yield args[k:]


def uvx(judge: guard.delete.Judge, args: list[str]) -> None:
    """uvx <cmd> (DB-201)."""
    for cmd in _starts(judge, args):
        judge.command(cmd)


def uv(judge: guard.delete.Judge, args: list[str]) -> None:
    """uv run <cmd>, uv tool run|uvx <cmd>; uv tool takes options before run."""
    for k in guard.shell.pkg_verbs(args, frozenset()):
        judge.spend(len(args) - k)
        more: list[str] = args[k + 1:]
        runs: list[list[str]] = [more] if args[k] == "run" else []
        if args[k] == "tool":
            runs = [
                more[j + 1:] for j in guard.shell.pkg_verbs(more, frozenset())
                if more[j] in ("run", "uvx")
            ]
        for words in runs:
            uvx(judge, words)


def rk_run(judge: guard.delete.Judge, args: list[str]) -> None:
    """The command of `rk run [-C folder] -- command`, in that folder; `args`: the words
    after rk."""
    if args[:1] != ["run"] or "--" not in args:
        return
    judge.spend(len(args))
    cut: int = args.index("--")
    here: str = judge.cwd
    if "-C" in args[:cut]:
        judge.cwd = guard.shell.folder_of(here, args[args.index("-C") + 1])
    try:  # after_options: the folder may be called -- too
        judge.command(guard.effects.after_options(args[cut + 1:], frozenset()))
    finally:
        judge.cwd = here


def parallel(judge: guard.delete.Judge, args: list[str]) -> None:
    """parallel [options] words ::: values: the words are one line, judged also with
    the values (or those that a pipe gives) at its {} or behind it."""
    cut: int = next((k for k, a in enumerate(args) if a[:3] == ":::"), len(args))
    values: list[str] = [a for a in args[cut:] if a[:3] != ":::"] or judge.given
    if any(a[:4] == "::::" for a in args):
        values = []  # names of files that hold them
    for words in _starts(judge, args[:cut]):
        line: str = " ".join(words)
        judge.started([line])
        if words and values:
            full: list[str] = _filled(judge, [line], "{}", [shlex.join(values)])
            judge.filled(judge.started, [" ".join(full)])


def _filled(
    judge: guard.delete.Judge, words: list[str], mark: str, given: list[str]
) -> list[str]:
    """`words` with `given` at each `mark`, or behind them when no word has it."""
    if not mark or not any(mark in w for w in words):
        return words + given
    said: str = " ".join(given)
    judge.spend(len(said) * sum(w.count(mark) for w in words))
    return [
        x for w in words for x in (given if w == mark else [w.replace(mark, said)])
    ]


def xargs(judge: guard.delete.Judge, args: list[str]) -> None:
    """xargs [options] words: the command with the words that the line shows xargs to
    get, at the mark of its -I or behind it (echo -delete | xargs find .)."""
    i: int = guard.shell.past_options("xargs", args, 0)[0]
    marks: list[str] = guard.effects.option_values(args[:i], "I", "--replace")
    if args[i:]:  # xargs alone only prints them
        mark: str = (marks or ["{}"])[0]
        judge.filled(judge.command, _filled(judge, args[i:], mark, judge.given))


def parallel_values(judge: guard.delete.Judge, args: list[str]) -> None:
    """parallel ::: 'line' 'line': with no words before :::, its values are lines."""
    judge.started(args)


def run_verb(judge: guard.delete.Judge, args: list[str], name: str) -> None:
    """The command that `poetry run`, `conda run`, `mise exec` ... (RUN_VERBS of `name`)
    runs. mise names tools before it (mise x node@20 -- rm) and takes a line with -c."""
    for k in guard.shell.pkg_verbs(args, frozenset()):
        if args[k] not in hook.constants.RUN_VERBS[name]:
            continue
        for cmd in _starts(judge, args[k + 1:]):
            judge.command(cmd)
        if name == "mise":
            cut: int = args.index("--", k) if "--" in args[k:] else len(args)
            judge.command(args[cut + 1:])
            su(judge, args[k + 1:cut])  # its -c, as that of su


def npx(judge: guard.delete.Judge, args: list[str]) -> None:
    """npx / bunx / pnpx: a rimraf among its words, and its -c line."""
    _call_lines(judge, args)
    judge.deny |= _rimraf(judge, args)


def pkg(judge: guard.delete.Judge, args: list[str], name: str) -> None:
    """npm / pnpm / yarn / bun, the program `name` (DB-166), also after global options
    (pnpm -C d run): what each word that pkg_verbs gives runs, read as the verb (pnpm
    -w, npm --loglevel silent: DB-196; npm -- exec rm x), and node code of bun -e /
    --eval / -p and yarn node (DB-200)."""
    _call_lines(judge, args)
    if name == "bun":  # bun runs node code from its command line, as node does
        script(judge, args, NODE)
    sure: frozenset[str] = PKG_SURE[name]
    for k in guard.shell.pkg_verbs(args, sure, True, PKG_FLAGS[name]):
        judge.spend(len(args) - k)
        verb: str = guard.shell.command_name(args[k], judge.win)
        if name == "yarn" and verb == "workspace":  # yarn workspace <name> ...
            pkg(judge, args[k + 2:], name)
        elif name == "yarn" and verb == "node":  # yarn node -e '...'
            judge.simple(args[k:])
        elif verb in ("exec", "dlx", "x"):
            _pkg_exec(judge, args[k + 1:], name, verb)
        elif verb == "run" and name != "npm":  # yarn / pnpm / bun run <bin>
            judge.deny |= _rimraf(judge, [
                args[k + 1 + s]
                for s in guard.shell.pkg_verbs(args[k + 1:], sure, True)
            ])
        elif name != "npm":  # yarn / pnpm / bun <bin>
            judge.deny |= _rimraf(judge, [args[k]])


def _pkg_exec(
    judge: guard.delete.Judge, args: list[str], name: str, verb: str
) -> None:
    """exec|dlx|x of npm / pnpm / yarn / bun: a rimraf they run, the command that exec
    (npm x too) runs and the line that bun exec runs."""
    judge.deny |= _rimraf(judge, args)
    if name == "bun" and verb == "exec":  # after a leading --
        eval_line(judge, args)
    elif verb == "exec" or (name == "npm" and verb == "x"):
        for cmd in _starts(judge, args, PKG_SURE[name]):
            judge.command(cmd)


def _call_lines(judge: guard.delete.Judge, args: list[str]) -> None:
    """The line of -c / --call / --shell-mode, alone and joined with the words after it
    (pnpm runs them in a shell)."""
    for j, a in enumerate(args):
        if a in ("-c", "--call", "--shell-mode") and j + 1 < len(args):
            judge.nested(args[j + 1])
            judge.nested(" ".join(args[j + 1:]))
        elif a.startswith("--call="):
            judge.nested(a[7:])


def _rimraf(judge: guard.delete.Judge, words: list[str]) -> bool:
    """One of `words` names rimraf, with a version or without."""
    return any(
        guard.shell.command_name(w, judge.win).split("@")[0] == "rimraf" for w in words
    )


# ---- git ----------------------------------------------------------------------------


def git(judge: guard.delete.Judge, args: list[str]) -> None:
    """git in the folder of the command judged now."""
    _git_words(judge, args, judge.cwd)


def _git_words(
    judge: guard.delete.Judge, args: list[str], cwd: str, whole: bool = True
) -> None:
    """git with the arguments `args` in `cwd`; `whole`: git gets no other words (it adds
    some to an alias)."""
    vals, rest, cwd = guard.shell.git_split(args, cwd)
    if any(not k.startswith(guard.commit.GIT_KEYS) for k, _ in vals) or any(
        w[:1] == "-" and w not in guard.commit.GIT_FLAGS
        for w in args[:len(args) - len(rest)]
    ):
        judge.commits.unsure = True
    for key, v in vals:  # only aliases and command-valued keys run
        if key.startswith("alias.") and not v.startswith("!"):
            _git_alias(judge, v, cwd)
        elif key.startswith(("alias.", "pager.")) or key.endswith(GIT_CMD_KEYS):
            judge.nested(v.lstrip("!"))
    sub: str = rest[0] if rest else ""
    more: list[str] = rest[1:]
    if whole and not judge.fed and guard.effects.git_shows(sub, more):
        return
    if sub in GIT:
        GIT[sub](judge, more, cwd)


def _git_alias(judge: guard.delete.Judge, text: str, cwd: str) -> None:
    """An alias that is a git subcommand line, one level deeper."""
    judge.depth += 1
    try:
        _git_words(judge, shlex.split(text), cwd, whole=False)
    except ValueError as e:
        judge.broken = judge.broken or str(e).lower()  # as nested: the walk goes on
    finally:
        judge.depth -= 1


def git_delete(judge: guard.delete.Judge, more: list[str], cwd: str) -> None:
    """git rm and git clean delete files."""
    judge.deny = True


def git_worktree(judge: guard.delete.Judge, more: list[str], cwd: str) -> None:
    """git worktree prune and remove --force are deletes; a plain remove asks."""
    if more[:1] == ["prune"]:
        judge.deny = True
    elif more[:1] == ["remove"]:
        judge.waste = True
        if any(guard.effects.has_flag(w, "f", "--force") for w in more):
            judge.deny = True
        else:
            judge.asks.append(
                guard.effects.worktree_ask(guard.effects.operands(more[1:]))
            )


def git_branch(judge: guard.delete.Judge, more: list[str], cwd: str) -> None:
    """git branch -D is a delete, -d asks; after a -m the branch may have another
    name."""
    if any(guard.effects.has_flag(w, "dD", "--delete") for w in more):
        judge.waste = True
        if any(guard.effects.has_flag(w, "Df", "--force") for w in more):
            judge.deny = True
        else:
            judge.asks.append(
                f"deletes branch {guard.effects.operands(more)} (git refuses if it is "
                "not merged); keeps the files and the commits on other branches"
            )
    elif any(guard.effects.has_flag(w, "mM", "--move") for w in more):
        judge.commits.switched = True


def git_reset(judge: guard.delete.Judge, more: list[str], cwd: str) -> None:
    """git reset --hard asks."""
    if any(len(w) > 2 and "--hard".startswith(w) for w in more):  # git takes --ha
        to: str = guard.effects.operands(more)
        judge.lose(
            "drops the uncommitted changes to tracked files for good (resets to "
            f"{'HEAD' if to == '?' else to}); keeps untracked files and the "
            "commits (git reflog)"
        )


def git_stash(judge: guard.delete.Judge, more: list[str], cwd: str) -> None:
    """git stash clear and drop ask."""
    if more[:1] == ["clear"]:
        judge.lose("drops every stash for good; keeps the working tree")
    elif more[:1] == ["drop"]:
        st: str = guard.effects.operands(more[1:])
        st = "stash@{0}" if st == "?" else st
        judge.lose(f"drops {st} for good; keeps the working tree and the other stashes")


def git_checkout(
    judge: guard.delete.Judge, more: list[str], cwd: str, sub: str
) -> None:
    """git checkout, restore and switch (`sub`) ask when they overwrite changes."""
    over: guard.effects.Overwrites = guard.effects.overwritten(
        judge.call, sub, more, cwd, judge.fed
    )
    if not (over.paths or sub == "restore"):
        judge.commits.switched = True
    if guard.effects.would_lose(judge.call, over, cwd):
        what: str = " ".join(over.paths).replace(hook.constants.SUB, "...")
        judge.lose(
            f"overwrites the uncommitted changes in {what or 'every tracked file'} "
            "for good; keeps the commits"
        )


def git_submodule(judge: guard.delete.Judge, more: list[str], cwd: str) -> None:
    """git submodule foreach runs a command; one word is a line for sh."""
    if "foreach" not in more:
        return
    run: list[str] = guard.effects.after_options(
        more[more.index("foreach") + 1:], frozenset()
    )
    if len(run) == 1:
        judge.nested(run[0])
    else:
        judge.command(run)


def git_rebase(judge: guard.delete.Judge, more: list[str], cwd: str) -> None:
    """git rebase -x runs a line."""
    for ln in guard.effects.option_values(more, "x", "--exec"):
        judge.nested(ln)


def git_add(judge: guard.delete.Judge, more: list[str], cwd: str) -> None:
    """git add stages files for a later commit of the line."""
    judge.commits.add(more, cwd, judge.fed)


def git_merge(
    judge: guard.delete.Judge, more: list[str], cwd: str, short: str = ""
) -> None:
    """git merge, pull and revert with --no-commit (`short`: its letter) leave their
    commit to a git commit after them."""
    if any(guard.effects.has_flag(w, short, "--no-commit") for w in more):
        judge.commits.begun.add(cwd)


def git_commit(judge: guard.delete.Judge, more: list[str], cwd: str) -> None:
    """git commit is judged by what it would hold and say, and by who makes it."""
    judge.commits.commit(more, cwd, judge.fed, judge.texts)


# ---- the tables ---------------------------------------------------------------------

# by the name of the program: called with the judge and the words after the name
PROGRAMS: dict[str, Callable[[guard.delete.Judge, list[str]], None]] = {
    "find": find,
    "git": git,
    "eval": eval_line,
    "watch": watch,
    "trap": trap,
    "su": su,
    "fish": su,
    "fd": fd,
    "fdfind": fd,
    "tar": tar,
    "ssh": ssh,
    "rsync": rsync,
    "node": partial(script, lang=NODE),
    "nodejs": partial(script, lang=NODE),
    "perl": partial(script, lang=PERL),
    **dict.fromkeys(hook.constants.AWKS, awk),
    ":::": parallel_values,  # where the command of the wrapper parallel would stand
    "uv": uv,
    "uvx": uvx,
    **{name: partial(run_verb, name=name) for name in hook.constants.RUN_VERBS},
    **dict.fromkeys(hook.constants.PKG_RUN, npx),
    **{name: partial(pkg, name=name) for name in hook.constants.PKG_EXEC},
}
# by the subcommand of git: called with the folder git runs in, too
GIT: dict[str, Callable[[guard.delete.Judge, list[str], str], None]] = {
    "rm": git_delete,
    "clean": git_delete,
    "worktree": git_worktree,
    "branch": git_branch,
    "reset": git_reset,
    "stash": git_stash,
    "checkout": partial(git_checkout, sub="checkout"),
    "restore": partial(git_checkout, sub="restore"),
    "switch": partial(git_checkout, sub="switch"),
    "submodule": git_submodule,
    "rebase": git_rebase,
    "add": git_add,
    "merge": git_merge,
    "pull": git_merge,
    "revert": partial(git_merge, short="n"),
    "commit": git_commit,
}
