"""The verdict on a shell line: deletes, lost work, ledger writes, a commit.

`guard_delete`, which asks for it, is in calls.py.
A part of the hooks: __init__.py lists all of them.

`verdict` hands the line to a `Judge`. It reads the line (`_Line`), walks its commands
and looks each one up by its command word in programs.py, which says what a program or a
subcommand of git does or runs. effects.py says what a command does to files,
harmless.py which line only shows text, commit.py what a git commit on the line would
hold. In doubt a line is refused or asked about, never passed.
"""

from __future__ import annotations

import operator
import os
import re
import shlex
from collections.abc import Callable, Iterator
from itertools import accumulate
from typing import Literal, NamedTuple, get_args

from research_kit.scripts import hook
from research_kit.scripts.hook import guard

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
# (DB-201) and rk run -- <cmd> as <cmd>; so are fd -x|-X, trap, su -c, parallel
# '<line>', git submodule foreach, git rebase -x, the texts of awk code that starts a
# program or prints into a shell, what echo or printf writes to a file that the line
# runs, and the tools of RUN_VERBS (poetry run, conda run, mise exec); tar
# --remove-files;
# asks: git worktree remove, branch -d, reset --hard, stash drop / clear, rk teardown
# --run (T-303: its plan, without --run, gets no opinion), rk migrate, which has no way
# back (DB-406; not --help and --from), and git checkout of paths or
# -f, git restore, git switch -f / --discard-changes when git status shows a change they
# would overwrite (DB-260: overwritten, would_lose; with --ours / --theirs only a change
# outside the index of a file with no conflict, DB-262). Ceiling (D-264, DB-100): git
# checkout <file> where the folder is unknown, inside bash -c or ssh and after a cd that
# cd_to or _Line.follow does not follow (there only -- <path>, a PATH_WORD, a second
# operand or -f count); git checkout "$f", which may be a branch (git checkout -- "$f"
# is read); a folder that an earlier command of the line moves away before the cd, or
# that CDPATH finds elsewhere; a cd inside eval or a sourced script (eval 'cd x'; git
# ... and source x.sh; git ...: the guard still reads the old folder); git checkout -p /
# restore -p without a path, --ours / --theirs of a file with a conflict, an untracked
# file that a checkout overwrites, git reset --merge, git checkout-index -f, shred -u,
# git update-ref -d, bash <(...), node / perl code in a script file, on stdin or under a
# computed or aliased name, bun's own delete calls (Bun.$, Bun.file().delete()), a
# program that node or perl starts with a word that is no text before the delete word
# (spawnSync("git", ["-C", d, "clean"])), one that Python starts with a line from a
# variable, .split(), shlex.split(), % or .format(), with os.exec*, or under a name of
# its own, os under another name (import os as o; o.remove(f)), a Python file that the
# line writes with a heredoc and runs without naming Python (./x.py, uv run x.py) or
# names only in a text (tmux new -d 'python3 x.py') when it starts the delete as a
# program, what a loop prints into a shell (done | sh), ruby -e, php -r, awk -f, and
# commands that overwrite (>, cp, mv) pass.

SHELL_C: re.Pattern[str] = re.compile(r"-[A-Za-z]*c[A-Za-z]*")  # -c, -lc, -xc
# modules that read the Python files they are given and run none (python3 -m ...)
PY_READERS: frozenset[str] = frozenset(
    {"black", "mypy", "py_compile", "pyflakes", "ruff"}
)
PYDEL: re.Pattern[str] = re.compile(
    r"rmtree|os\.remove|os\.unlink|os\.rmdir|\.unlink\(|\.rmdir\("
)
PS_DELETERS: frozenset[str] = frozenset({"remove-item", "ri", "rd", "del", "erase"})
PRINTS: frozenset[str] = frozenset({"echo", "printf"})
# the path of a file that holds notes or data by its name
DATA: re.Pattern[str] = re.compile(r"[\w./-]+\.(?:csv|json|jsonl|log|md|tsv|txt)")
DEPTH: int = 8  # bash -c / eval / heredoc levels judged again
# a word before the command word that takes the command to another folder
AWAY: re.Pattern[str] = re.compile(r"-[A-Za-z]*[CD]|--c|GIT_(DIR|WORK_TREE)=")
# T-303: the ask text of rk teardown --run (no closing ".": verdict adds it)
TEARDOWN_ASK: str = (
    "removes the worktrees and branches that rk teardown lists as REMOVE (task "
    "finished, branch on the base, worktree clean) and the ignored files in them; "
    "run it without --run to see the list"
)
# DB-406: that of rk migrate. The guard reads no ledger: it does not know if it moved
MOVE_ASK: str = (
    "moves the project's ledger, unless it has moved already, to one file per week, "
    "and there is no way back; first every computer that uses the project must have rk "
    "0.3.10 and the same state of the project"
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
# command, iex, [scriptblock]::Create: DB-100) around a delete word
PS_WRAP: str = (
    r"(?i)(^|[^\w.-])(powershell(\.exe)?|pwsh(\.exe)?|iex|invoke-expression"
    r"|\[scriptblock\]::create)\b"
)
PS_WORD: str = r"(?i)(^|[^\w.-])(remove-item|ri|rm|rmdir|rd|del|erase)(\s|$|[;|&)}'\"])"

# ---- a line, read -------------------------------------------------------------------


class _Line:
    """The commands of a line, and what holds for all of them. Raises Unreadable."""

    def __init__(
        self, lx: guard.lexer.Lexer, skels: list[str], win: bool, nested: bool
    ) -> None:
        """`lx` has read the line, `skels` is its result: the top level, then each $( ).
        `nested`: another command runs the line."""
        self.win: bool = win
        self.groups: list[guard.shell.Grouper] = [
            guard.shell.grouped(self._tokens(skel, lx.ps), lx.docs) for skel in skels
        ]
        # each pipeline, and whether it stands in a $( )
        self.pipes: list[tuple[bool, list[guard.shell.Cmd]]] = [
            (k > 0, p) for k, group in enumerate(self.groups) for p in group.pipes
        ]
        self.cmds: list[guard.shell.Cmd] = [c for _, pipe in self.pipes for c in pipe]
        for c in self.cmds:
            c.argv = guard.shell.argv_of(c.words, win)
            c.writes = c.writes or self._tees(c)
        # what its one $( ) gives (doc_sub)
        self.said: str | None = guard.commit.doc_sub(
            skels[0], [c for insub, p in self.pipes if insub for c in p]
        )
        # $'x\ny' and PowerShell's "x`ny": Lexer drops the escape and keeps the n
        self.odd: bool = bool(re.search(r"\$'[^']*\\", lx.s)) or (
            lx.ps and "`" in lx.s
        )
        self.plain: bool = all(guard.shell.text_only(c.argv, win) for c in self.cmds)
        self.runner: bool = any(guard.shell.runs_code(c.argv, win) for c in self.cmds)
        # one of them may run a file that the line writes
        self.runs_file: bool = any(
            guard.shell.runs_code(c.argv, win) and not _reads_code(c.argv, win)
            for c in self.cmds
        )
        # the names in the words of the commands that may run a file or pass its text on
        self.used: set[str] = {
            name for _, pipe in self.pipes for w in self._used(pipe)
            for name in re.split(r"[\s/;|&'\"]+", w)
        }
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

    def _tokens(self, skel: str, ps: bool) -> list[tuple[bool, str]]:
        """The words and operators of `skel` that may make commands: all of them in
        PowerShell (`ps`), which has no case, and there `ls | rm` deletes."""
        toks: list[tuple[bool, str]] = guard.shell.tokens(skel)
        return toks if ps else guard.shell.no_patterns(toks, self.win)

    def _tees(self, c: guard.shell.Cmd) -> bool:
        """`c` is a tee that writes a file."""
        return (
            bool(c.argv)
            and guard.shell.command_name(c.argv[0], self.win) == "tee"
            and any(
                a[:1] != "-" and not hook.constants.DEVICE.fullmatch(a)
                for a in c.argv[1:]
            )
        )

    def _used(self, pipe: list[guard.shell.Cmd]) -> Iterator[str]:
        """The words of `pipe` that may name a file which it runs or whose text it hands
        to a command that may. Not the notes and data (DATA) that a script gets as
        arguments: python3 t.py n.md runs t.py. ponytail: what t.py does with them is
        in t.py, which the guard does not read."""
        on: list[bool] = _from_here(
            [not guard.harmless.is_harmless(c, True) for c in pipe] + [False]
        )
        for k, c in enumerate(pipe):
            if on[k]:
                last: int = len(c.argv) if on[k + 1] else self._script_end(c)
                yield from c.argv[:last]
                yield from (w for w in c.argv[last:] if not DATA.fullmatch(w))
                yield from c.sources

    def _script_end(self, c: guard.shell.Cmd) -> int:
        """Where the arguments of the script start that `c`, a shell or Python, runs;
        behind the last word when that is not sure, or when one of them names a program
        (python3 t.py sh n.md)."""
        name: str = guard.shell.command_name("".join(c.argv[:1]), self.win)
        py: bool = guard.shell.is_py(name, self.win)
        k: int = 1
        while py and re.fullmatch(r"-[BEIsSu]+", "".join(c.argv[k:k + 1])):
            k += 1
        script: str = "".join(c.argv[k:k + 1])
        sure: bool = (
            c.words == c.argv and (py or name in hook.constants.SHELLS)
            and script[:1] not in ("", "-", "+") and not guard.shell.expands(script)
            and not any(
                guard.shell.command_name(w, self.win) in guard.shell.NET
                or guard.shell.runs_code([w], self.win) for w in c.argv[k + 1:]
            )
        )
        return k + 1 if sure else len(c.argv)

    def runs_written(self, pipe: list[guard.shell.Cmd]) -> bool:
        """A command of the line may run a file that `pipe` writes."""
        return any(
            f.rsplit("/", 1)[-1] in self.used
            for c in pipe if c.writes for f in guard.effects.written_files(c, self.win)
        )

    def handed(self) -> Iterator[tuple[list[guard.shell.Cmd], bool]]:
        """For each pipeline with a ( ) or { } in it: the commands before the last stage
        that runs code, and whether a Python is among those that run it."""
        for group in self.groups:
            if not group.chains:
                continue
            cmds: list[guard.shell.Cmd] = [c for pipe in group.pipes for c in pipe]
            runs: list[int] = _last(
                [guard.shell.runs_code(c.argv, self.win) for c in cmds]
            )
            pys: list[int] = _last([guard.effects.runs_py(c, self.win) for c in cmds])
            for chain in group.chains:
                start, *later = chain.marks
                last: int = runs[chain.stop]
                if last >= later[0]:
                    cut: int = max(m for m in later if m <= last)
                    yield cmds[start:cut], pys[chain.stop] >= later[0]

    def only_text(self, cwd: str) -> bool:
        """No command of the line, run in `cwd`, runs what the line writes or what a
        heredoc of it holds."""
        own, notes = guard.harmless.writes(self.cmds, self.win, cwd)
        return not own and all(guard.harmless.is_harmless(c, notes) for c in self.cmds)


def _reads_code(argv: list[str], win: bool) -> bool:
    """One Python, with a module that reads the files it is given and runs none of them:
    python3 -m py_compile x.py, uv run python -m ruff check x.py."""
    pys: list[int] = [
        k for k, w in enumerate(argv)
        if guard.shell.is_py(guard.shell.command_name(w, win), win)
    ]
    if len(pys) != 1:  # find -exec python3 -m py_compile {} \; -exec python3 {} \;
        return False
    flag, module = [*argv[pys[0] + 1:pys[0] + 3], "", ""][:2]
    return (
        flag == "-m" and module in PY_READERS
        and not guard.shell.runs_code(argv[:pys[0]], win)
    )


def _loop(c: guard.shell.Cmd) -> list[tuple[str, str]]:
    """(f, word) for each word of the list when `c` is a `for f in word...`."""
    loop: bool = c.argv[:1] == ["for"] and c.argv[2:3] == ["in"]
    return [(c.argv[1], w) for w in c.argv[3:]] if loop else []


def _said(c: guard.shell.Cmd, win: bool) -> list[str]:
    """The words that an echo or printf `c` prints, as far as the line shows them: none
    of another command, or of a printf whose form has more than a %s alone or glues
    its words (printf %s a b). A word that the shell or xargs still changes is left
    out."""
    name: str = guard.shell.command_name("".join(c.argv[:1]), win)
    args: list[str] = c.argv[1:]
    if name == "printf":
        form: str = re.sub(r"\\[nt]|\\0(?!\d)", " ", "".join(args[:1]))
        if re.search(r"%(?!s(?!\S))|\S%", form) or (args[2:] and form.strip() == form):
            return []
        args = [form.replace("%s", ""), *args[1:]]
    elif name != "echo":
        return []
    return [
        w for w in re.sub(r"^(?:-[neE]+ )+", "", " ".join(args)).split()
        if not re.search(r"[\\'\"]", w) and not hook.constants.SHELL_WORD.search(w)
    ]


def _with_loops(
    lists: list[tuple[str, str]], cmds: list[guard.shell.Cmd]
) -> list[tuple[str, str]]:
    """`lists` and, for each name not in it, the list of the first loop of `cmds` with
    that name: a function that uses the variable may stand before its loop."""
    for new in map(_loop, cmds):
        if new and new[0][0] not in dict(lists):
            lists = lists + new
    return lists


def _from_here(flags: list[bool]) -> list[bool]:
    """For each place, whether it or a later one is true (one pass, not one per
    place)."""
    return list(accumulate(reversed(flags), operator.or_))[::-1]


def _last(flags: list[bool]) -> list[int]:
    """For each place, and for the end, where the last true one before it stands; -1
    without one."""
    return list(accumulate(
        (k if flag else -1 for k, flag in enumerate(flags)), max, initial=-1
    ))


# ---- the walk -----------------------------------------------------------------------


class Judge:
    """Walks a line, its commands and the lines that they run: `deny` for a delete,
    `asks` for a worktree or branch removal that git itself guards, a git reset --hard
    or stash drop / clear (DB-135), a git checkout / restore / switch that overwrites
    changes (DB-260). Raises Unreadable."""

    def __init__(
        self, call: hook.base.Call, win: bool, cwd: str = "", cases: bool = False
    ) -> None:
        """`call` runs git; `win`: the rules of PowerShell and Windows hold too; `cwd`:
        the folder the command runs in, "" = unknown; `cases`: see Lexer."""
        self.call: hook.base.Call = call
        self.win: bool = win
        self.cases: bool = cases
        self.cwd: str = cwd  # the folder the command judged now runs in; "" = unknown
        self.base: str = cwd  # the line's own folder; "" = unknown (DB-244)
        self.chdir: bool = False  # a cd or an away word came before (D-543)
        self.folders: list[str] = []  # where the cds of the line lead (run_folders)
        self.lists: list[tuple[str, str]] = []  # (f, word) of each `for f in word...`
        self.fed: bool = False  # xargs or parallel adds words to it
        self.given: list[str] = []  # the words that the line shows on its input
        # the heredoc bodies of the command judged now and what a $( ) of its line gives
        # (doc_sub); None: a word of the line reads otherwise than Lexer shows it
        self.texts: tuple[list[str], str | None] | None = None
        self.deny: bool = False
        self.asks: list[str] = []
        self.waste: bool = False  # an ask removes a worktree or branch: TO_WASTE text
        # an ask can lose work: reset --hard, stash (D-485), checkout (DB-260)
        self.loses: bool = False
        self.unread: str = ""  # why a part could not be read (ask), when no deny
        # the first fault in what a command of the line judged now runs (nested)
        self.broken: str = ""
        self.ledger: str = ""  # guarded_file of a file the command writes
        self.commits: guard.commit.Commits = guard.commit.Commits(call, cwd)
        self.depth: int = 0  # how many commands around this line run it
        self.work: list[int] = [0]
        # what was judged, with its fault ("" = it reads): not again, or texts in texts
        # multiply the work
        self.seen: dict[tuple[object, ...], str] = {}

    # ---- lines -----------------------------------------------------------------------

    def line(
        self, text: str, ps: bool = False, live: bool = False, dash: bool = False
    ) -> None:
        """Judge `text` as a command line. A heredoc body is a command when `live`
        (something outside runs it), when its command or one it is piped into runs
        code, when it sits in a $( ) and the line runs code, or when its pipeline
        writes a file and a command of the line does more than show text (it may run
        that file); else it is data. It is data too when every command of the line is
        harmless, nothing in it is a $( ) or an ODD_WORD, and it writes over no program
        it calls (DB-291). `dash`: see _fault."""
        if self.depth > DEPTH:
            raise guard.lexer.TooDeep("nested too deep")
        key: tuple[object, ...] = self._key(text, ps, live, dash)
        if self._judged(key):
            return
        # "${f}" of a loop reads as "$f": Lexer drops the name in braces
        for name in set(re.findall(r"\bfor\s+(\w+)\s+in\s", text)):
            text = re.sub(rf"\$\{{{name}\}}(?!\w)", f"${name}", text)
        if self.depth:  # bash -c, ssh, eval: the folder is unknown (DB-260's ceiling)
            self.cwd = ""
        lx: guard.lexer.Lexer = guard.lexer.Lexer(
            text, ps, self.work, dash=dash, cases=self.cases
        )
        lx.spend(len(text))
        top, subs = lx.run()
        if self.win and any(_ps_del(s) for s in [top, *subs]):
            self.deny = True
        line: _Line = _Line(lx, [top, *subs], self.win, self.depth > 0)
        # the cds of a nested line start where those around it may have led
        self.folders = list(dict.fromkeys(
            to for d in (self.folders or [self.base])
            for to in guard.effects.run_folders(line.cmds, d)
        ))
        self.lists = _with_loops(self.lists, line.cmds)
        # the path text first, for every command: a line too long to scan stops the walk
        # below (DB-244 adds the folder there)
        for f in [
            f for c in line.cmds for f in guard.effects.written_files(c, self.win)
        ]:
            self.ledger = self.ledger or hook.base.guarded_file(f) or ""
        if lx.docs and not (
            self.depth or live or subs or guard.harmless.ODD_WORD.search(lx.shown())
        ):
            line.harmless = line.only_text(self.cwd)
        for insub, pipe in line.pipes:
            self._pipe(line, pipe, insub, live)
        self._groups(line)
        if self.broken:
            raise guard.lexer.Unreadable(self.broken)
        self.seen[key] = ""

    def _key(self, *text: str | bool) -> tuple[object, ...]:
        """`text` and where it is met: a relative file is judged by that (_guarded)."""
        return (
            *text, self.chdir, tuple(self.folders), tuple(self.lists), tuple(self.given)
        )

    def _judged(self, key: tuple[object, ...]) -> bool:
        """Whether the text of `key` was judged already. Its fault is raised again: it
        may be passed over where it is first met (parallel "it's"), but not where a
        shell runs the same text (bash -c "it's")."""
        if self.seen.get(key):
            raise guard.lexer.Unreadable(self.seen[key])
        return key in self.seen

    def nested(self, text: str, live: bool = False) -> None:
        """Judge `text`, which a command of this line runs as a line of its own. Where
        it cannot be read, the walk goes on, as the shell does: a delete behind it is
        refused (eval "it's"; rm x), and `line` raises the fault at its end."""
        fault: str = self._fault(text, live)
        self.broken = self.broken or fault

    def _fault(self, text: str, live: bool = False, dash: bool = False) -> str:
        """Judges `text` as a line that a command runs; why it cannot be read, "" when
        it can. As bash and as dash reads it: sh is dash on Debian and Ubuntu, and which
        shell reads it is often not known. The two differ at &> and $'. `dash`: as dash
        alone. One nested too deep is never passed over: the command asks."""
        # it starts after what came before it, and its own cd ends with it: also when it
        # cannot be read, as the next command needs its folder (printf "it's"; git
        # checkout src)
        outer: tuple[str, bool, bool, list[str], list[tuple[str, str]], str] = (
            self.cwd, self.fed, self.chdir, self.folders, self.lists, self.broken
        )
        given: list[str] = self.given
        fault: str = ""
        key: tuple[object, ...] = self._key(text, False, live, dash)
        self.depth += 1
        self.broken = ""
        try:
            self.line(text, live=live, dash=dash)
        except guard.lexer.TooDeep as e:
            if self.work[0] > hook.constants.WORK:  # no time left for the rest
                raise
            self.unread = self.unread or str(e)
        except guard.lexer.Unreadable as e:
            fault = self.seen[key] = str(e)
        finally:
            self.depth -= 1
            self.given = given
            (
                self.cwd, self.fed, self.chdir, self.folders, self.lists, self.broken
            ) = outer
        if not dash and ("&>" in text or "$'" in text):
            # also behind a fault of bash: dash may read on (echo $'\'; rm x). A fault
            # of dash is no reason to ask alone
            self._ask_unread(text, self._fault(text, live, dash=True))
        return fault

    def _ask_unread(self, text: str, fault: str) -> None:
        """`text` could not be read: the command asks, if a delete word is in it."""
        if fault and re.search(hook.constants.BIG_DEL, text, re.A):
            self.unread = self.unread or fault

    def _code(self, text: str, py: bool, runs: bool = True) -> None:
        """Judges `text`, which a shell or Python runs, as Python code and as shell
        lines: as a whole, and where that does not read, line by line; a line that does
        not read either makes the command ask. `py`: a Python runs it for sure, so it
        need not read as shell lines. Not `runs`: the line only writes it to a file and
        runs no code, so what Python code in it would start does not count. ponytail: a
        body for PowerShell is read with bash's quotes, so one that bash cannot read
        asks too (D-270, DB-100)."""
        self.deny = self.deny or bool(PYDEL.search(text))
        if runs and not self.deny:
            # also without `py`: it is not set for uv run python - and cat <<E | python3
            self._python(text)
        if self.deny:
            return
        fault: str = self._fault(text, live=True)
        if not fault or py:  # Python code need not read as shell lines
            return
        # bash runs what stands before a quote that is never closed (prose: it's) and
        # nothing after it: judged with that quote closed at the end, D-545
        closed: bool = fault == hook.constants.OPEN_QUOTE and any(
            not self._fault(text + q, live=True) for q in ("'", '"')
        )
        # bash runs the lines before any other fault, also a delete whose quote spans
        # lines, which does not read alone
        for ln in text.split("\n"):
            fault = self._fault(ln, live=True)
            self.unread = self.unread or ("" if closed else fault)

    def _python(self, text: str) -> None:
        """Judges `text` as Python code, beyond the words of PYDEL: a delete under a
        bare name, and the programs it starts."""
        bare, lines = guard.pycode.deeds(text)
        self.deny = self.deny or bare
        self.started(lines)

    def _printed(self, cmds: list[guard.shell.Cmd], py: bool) -> None:
        """Judges what `cmds` may print, which a shell or (`py`) a Python runs."""
        # each word (printf 'rm f'), and the arguments as one line (echo rm f)
        words: list[str] = [ln for c in cmds for ln in [*c.argv, " ".join(c.argv[1:])]]
        self._code("\n".join(words), py)
        self.started([ln for w in words if r"\n" in w for ln in w.split(r"\n")])
        for c in self._named(cmds, hook.constants.AWKS):
            guard.programs.awk(self, c.argv[1:], printed=True)

    def _named(
        self, cmds: list[guard.shell.Cmd], names: frozenset[str]
    ) -> list[guard.shell.Cmd]:
        """Those of `cmds` whose command word is one of `names`."""
        return [
            c for c in cmds
            if c.argv and guard.shell.command_name(c.argv[0], self.win) in names
        ]

    # ---- the commands of a line ------------------------------------------------------

    def _groups(self, line: _Line) -> None:
        """Judge what a ( ) or { } of `line` hands to a shell or Python, or is handed
        for one in it: as _pipe does it for single commands."""
        for cmds, py in line.handed():
            for c in cmds if not line.harmless else ():
                for b in c.bodies:
                    self._code(b, guard.effects.runs_py(c, self.win))
            self._printed(cmds, py)

    def _pipe(
        self, line: _Line, pipe: list[guard.shell.Cmd], insub: bool, live: bool
    ) -> None:
        """Judge a pipeline of `line`: its commands, the heredocs that are code, and
        what is piped into a shell or Python. `insub`: it stands in a $( )."""
        op: str = "".join(pipe[0].ops[:1])
        # a $( ) may run before the cd
        if (line.moved and insub) or (line.maybe and op != "&&"):
            self.cwd, line.maybe = "", False
        runs: list[bool] = [guard.shell.runs_code(c.argv, self.win) for c in pipe]
        runs_on: list[bool] = _from_here(runs)
        writes_on: list[bool] = _from_here([c.writes for c in pipe])
        given: list[str] = self.given  # a shell hands its input to its commands
        for k, c in enumerate(pipe):
            self.given = _said(pipe[k - 1], self.win) if k else given
            if c.sources or c.bodies:
                self.given = []
            here: str = self.cwd
            self._in_line(line, c)
            if not line.harmless and (
                live or runs_on[k] or (insub and line.runner)
                or (not line.plain and writes_on[k])
            ):
                for b in c.bodies:
                    self._code(
                        b, guard.effects.runs_py(c, self.win), live or line.runs_file
                    )
            self.commits.ran(c, self.win, self.cwd)
            self.cwd = here
            # the top level comes first, so a cd in a $( ) leaves it alone
            if c.argv and guard.shell.command_name(
                c.argv[0], self.win
            ) in guard.effects.CD_WORDS:
                self._cd(line, c, op, not insub and len(pipe) == 1)
        self.given = given
        fed: list[int] = [k for k in range(1, len(pipe)) if runs[k]]
        if fed:  # piped into a shell or Python: what comes before is code
            self._printed(pipe[:fed[-1]], any(
                guard.effects.runs_py(pipe[k], self.win) for k in fed
            ))
        prints: list[guard.shell.Cmd] = self._named(pipe, PRINTS)
        if prints and not line.harmless and line.runs_written(pipe):
            self._printed(prints, False)

    def _cd(self, line: _Line, c: guard.shell.Cmd, op: str, alone: bool) -> None:
        """The folder after the cd `c`, which follows the operator `op`; unknown when it
        may not have run in this shell (not `alone`: in a pipeline or a $( ))."""
        sure: bool = line.follow and alone and op != "||"
        self.cwd = guard.effects.cd_to(c.words, self.cwd) if sure else ""
        # a folder not there yet (mkdir -p d && cd d): only the rest of an && chain runs
        # in it for sure, as after x && cd d (D-543)
        new: bool = bool(self.cwd) and not os.path.isdir(self.cwd)
        line.moved, line.maybe, self.chdir = True, op == "&&" or new, True

    def _in_line(self, line: _Line, c: guard.shell.Cmd) -> None:
        """Judge the command `c` of `line`: the files it writes, the lines its wrappers
        run, its own words, and where else its command word may stand
        (other_readings)."""
        new: list[tuple[str, str]] = _loop(c)
        if new:  # the last list counts
            self.lists = [x for x in self.lists if x[0] != new[0][0]] + new
        before: list[str] = c.words[:len(c.words) - len(c.argv)]
        self.fed = any(
            guard.shell.command_name(w, self.win) in ("xargs", "parallel")
            for w in before
        )
        if any(AWAY.match(w) for w in before):
            self.cwd, self.chdir = "", True
        if any(w.startswith("GIT_") and "=" in w for w in before):
            self.commits.unsure = True  # another index, folder or config for git
        for f in guard.effects.written_files(c, self.win):
            self.ledger = self.ledger or self._guarded(f)
        self._wrapped(c.words)
        self.texts = None if line.odd else (c.bodies, line.said)
        self.simple(c.argv)
        nets, capped = guard.shell.other_readings(c.words, c.argv, self.win)
        if capped:
            self.unread = self.unread or (
                "over 20 command words after a wrapper option it lacks"
            )
        for net in nets:
            self.command(net)

    def _guarded(self, f: str) -> str:
        """guarded_file of a file the shell writes in self.cwd (DB-244): a relative
        literal `f` is joined to that folder (links resolved too). Where a cd or an
        away word (env -C, sudo -D), on this line or one around it, left the folder
        unknown although the line's own was known, a relative literal `f` whose name
        is one only rk writes counts as that file (fails closed, as _patch_deny); a
        nested line without one (bash -c, eval) runs in the line's own folder (D-543).
        A name the shell still changes counts when the folder it starts from, as far as
        its text goes, or a word of the list its variable runs over, is pm/ledger or
        lies in one of its years, with rk's ledger.jsonl beside it (DB-378).
        ponytail: ssh's remote folder is judged as that local one."""
        what: str | None = hook.base.guarded_file(f)
        if what or guard.shell.is_absolute(f):
            return what or ""
        lost: bool = bool(self.base) and self.chdir and not self.cwd
        at: str = self.cwd or self.base
        if hook.constants.SHELL_WORD.search(f):
            if f.startswith("~"):
                return ""
            plain: list[str] = []
            for part in re.split(r"[/\\]", f):
                if hook.constants.SHELL_WORD.search(part):
                    break
                plain.append(part)
            # a loop or a ( ) loses the folder: then each one that a cd of the line
            # names counts
            starts: list[str] = (
                [d for d in self.folders if d != self.base] if lost else [at]
            )
            paths: list[str] = [os.path.join(d, *plain) for d in starts if d]
            # `$f` of a `for f in ...`: each word of its list may be the target
            var: re.Match[str] | None = re.match(r"\$(\w+)", f)
            paths += [
                os.path.join(d, w) for name, w in self.lists
                if var and var[1] == name for d in starts if d
            ]
            return "ledger" if any(
                guard.effects.guarded_at(p) == "ledger"
                and guard.effects.beside_ledger(p)
                for p in paths
            ) else ""
        if lost:
            return guard.effects.guarded_name(f) or ""
        return (guard.effects.guarded_at(os.path.join(at, f)) if at else None) or ""

    def _wrapped(self, words: list[str]) -> None:
        """Judge the lines that the wrappers before a command run (DB-166)."""
        lines, opaque = guard.shell.wrapper_lines(words, self.win)
        self.deny = self.deny or opaque
        for ln in lines:
            self.nested(ln)
        before: int = len(words) - len(guard.shell.argv_of(words, self.win))
        last: int = 0  # behind the last xargs: that one starts the command
        for k, w in enumerate(words[:before], 1):
            name: str = guard.shell.command_name(w, self.win)
            if name == "parallel":
                guard.programs.parallel(self, words[k:])
            last = k if name == "xargs" else last
        if last and self.given:
            guard.programs.xargs(self, words[last:])

    def command(self, words: list[str]) -> None:
        """Judge a simple command from its words, wrappers included."""
        self._wrapped(words)
        self.simple(guard.shell.argv_of(words, self.win))

    def filled(self, how: Callable[[list[str]], None], words: list[str]) -> None:
        """Judge with `how` what xargs or parallel makes of its own words and those it
        is given. What the line says of its commits stays as it is."""
        kept: tuple[guard.commit.Commits, list[str]] = self.commits, self.given
        self.commits, self.given = guard.commit.Commits(self.call, kept[0].home), []
        try:
            how(words)
        finally:
            self.commits, self.given = kept

    def simple(self, argv: list[str]) -> None:
        """Judge a command without its wrappers: by its command word (PROGRAMS), then
        Python code and the line of a shell anywhere in its words."""
        if not argv:
            return
        names: list[str] = [guard.shell.command_name(w, self.win) for w in argv]
        # ponytail: a pattern as the command word ({rm,-rf,x}, /bin/r[m]) is not
        # expanded; asking for it misfired on globs in text fed to python, case
        # patterns and heredoc bodies. Expand braces/globs to catch it.
        if names[0] in hook.constants.DELETERS or (
            self.win and names[0] in PS_DELETERS
        ):
            self.deny = True
        elif names[0] in guard.programs.PROGRAMS:
            guard.programs.PROGRAMS[names[0]](self, argv[1:])
        rk: int | None = _rk_word(names, self.win)
        if rk is not None:
            if _tears_down(argv[1:]):
                self.asks.append(TEARDOWN_ASK)
            self.commits.by_rk = self.commits.by_rk or argv[rk + 1:rk + 2] == ["commit"]
            if _moves_ledger(argv[rk + 1:]):
                self.lose(MOVE_ASK)
            guard.programs.rk_run(self, argv[rk + 1:])
        for k, n in enumerate(names):
            if guard.shell.is_py(n, self.win):
                self._python_words(argv, guard.pycode.code_of(argv[k + 1:]))
        ln: str | None = _shell_line(names, argv)
        if ln is not None:
            self.nested(ln)

    def _python_words(self, argv: list[str], code: list[str] | None) -> None:
        """Judge `code`, which code_of gives for a Python among the words `argv`."""
        # an option code_of does not know: every word, the 0.2.10 rule
        texts: list[str] = argv if code is None else code
        self.deny = self.deny or any(PYDEL.search(w) for w in texts)
        # echo python3 -c '...' starts nothing
        if code and not guard.shell.text_only(argv, self.win):
            self._python(code[0])

    # ---- for the programs ------------------------------------------------------------

    def spend(self, n: int) -> None:
        """Count n words of a package-runner reading in the work budget, as Lexer
        counts characters: an option list read many ways (pkg_verbs) must not outrun
        the hook's timeout."""
        self.work[0] += n
        if self.work[0] > hook.constants.WORK:
            raise guard.lexer.TooDeep(f"over {hook.constants.WORK} characters to scan")

    def started(self, lines: list[str]) -> None:
        """Judge the command lines that code of another language starts. One that does
        not read asks only for a delete word in it: agent.run("it's done")."""
        for ln in lines:
            self._ask_unread(ln, self._fault(ln))

    def lose(self, ask: str) -> None:
        """Ask before a command that can lose work or has no way back (DB-408)."""
        self.loses = True
        self.asks.append(ask)


# ---- what stands anywhere in the words ----------------------------------------------


def _rk_word(names: list[str], win: bool) -> int | None:
    """Where rk stands in a call of it, None in any other command: rk or its script file
    (rk with .py) itself, or a Python / uv / uvx running that file, rk or a module
    ending .rk (-m research_kit.scripts.rk)."""
    if os.path.splitext(names[0]) in (("rk", ""), ("rk", ".py")):
        return 0
    if not (guard.shell.is_py(names[0], win) or names[0] in ("uv", "uvx")):
        return None
    return next((
        k for k, n in enumerate(names)
        if os.path.splitext(n) == ("rk", ".py") or n.rsplit(".", 1)[-1] == "rk"
    ), None)


def _tears_down(args: list[str]) -> bool:
    """T-303: the words of a call of rk hold teardown and --run (or --ru, a prefix
    argparse takes): it removes worktrees and branches."""
    return "teardown" in args and any(
        len(a) > 3 and "--run".startswith(a) for a in args
    )


def _moves_ledger(args: list[str]) -> bool:
    """DB-406: the words after rk are rk migrate, which may move the ledger: not its
    help, nor --from, which only takes in lines."""
    return args[:1] == ["migrate"] and not any(
        a in ("-h", "--help") or a.split("=")[0] == "--from" for a in args
    )


def _shell_line(names: list[str], argv: list[str]) -> str | None:
    """The line of a sh / bash ... -c 'line' anywhere in the words (docker exec c sh -c
    ...); None without one."""
    k: int = next(
        (k for k, n in enumerate(names) if n in hook.constants.SHELLS), len(argv)
    )
    c: int = next(
        (m for m in range(k + 1, len(argv)) if SHELL_C.fullmatch(argv[m])), len(argv)
    )
    i: int = c + 1  # bash takes the first word after its options: bash -c -e 'line'
    while i < len(argv) and argv[i][:1] in ("-", "+") and len(argv[i]) > 1:
        i += 1
        if argv[i - 1] == "--":
            break
        i += 1 if argv[i - 1] in ("-o", "+o", "-O", "+O") else 0
    return argv[i] if i < len(argv) else None


def _ps_del(skel: str) -> bool:
    """The PowerShell regexes, on a lexed skeleton: quoted separators are hidden there,
    so `git commit -m "fix; rm x"` is text. A quoted comma or = starts no command either
    ("Add cp, rm and mv"), nor does the = of a bash test ([ "$a" = rm ]); any other =
    may be PowerShell's: $x = rm f deletes."""
    bare: str = PS_QUOTED.sub(lambda m: re.sub("[,=]", "_", m.group()), skel)
    bare = PS_TEST.sub(" _ ", bare)
    return (
        any(guard.shell.hit(p, bare) for p in PS_DEL)
        or any(
            guard.shell.hit(a, skel) and guard.shell.hit(b, skel)
            for a, b in hook.constants.PS_PAIRS
        )
        or (guard.shell.hit(PS_WRAP, skel) and guard.shell.hit(PS_WORD, skel))
    )


# ---- the refusal --------------------------------------------------------------------


def _write_tool() -> str:
    """How a refusal names the tool that writes a file."""
    return {
        "codex": "apply_patch",
        "opencode": "the write or edit tool",
        "vibe": "the write_file or edit tool",
    }.get(hook.base.harness_name(), "the Write tool")


def deny(call: hook.base.Call) -> int:
    """The delete guard's deny (waste.sh text), for a Bash delete and a Codex patch's
    Delete File alike. Codex has no permission prompt to stand for the user's yes, so
    there the lead asks first (D-460), and so on Vibe. The texts for another harness
    name no Claude tool. The launcher holds copies of Vibe's two texts."""
    ask: str = {
        "codex": "ask the user first (numbered options), then run it.",
        "vibe": "ask the user first (the ask_user_question tool), then run it.",
    }.get(hook.base.harness_name(), "it asks the user.")
    return call.deny(
        f"{hook.constants.TO_WASTE} Lead: run the research-kit waste helper (bash "
        f"{shlex.quote(hook.base.shipped('waste.sh'))}"
        f' <who> "<reason>" <path>); {ask} '
        "Temp/scratchpad files: leave them. If the delete word is only text (a "
        "report, a doc, a commit message) and the same command also runs "
        f"something, split it, or write that file with {_write_tool()} instead of "
        "a heredoc. Never rephrase the delete to get around this."
    )


# ---- the verdict --------------------------------------------------------------------

Kind = Literal[  # the strictest last
    "",  # no opinion: the line passes
    "hint",  # it passes, but its git commit names no task
    "rk commit",  # it runs rk commit: the lead alone may
    "ask",  # it can lose work, or removes a worktree or branch that git guards
    "unread",  # the guard cannot read it
    "plain",  # its git commit is one that rk commit makes
    "commit",  # its git commit would hold only the ledger
    "ledger",  # it writes a file that only rk writes
    "deny",  # it deletes
]
KINDS: tuple[str, ...] = get_args(Kind)


class Verdict(NamedTuple):
    """What the guard says of a line."""

    kind: Kind
    why: str = ""  # the reason to show; for "ledger" what guarded_file says
    waste: bool = False  # an ask removes a worktree or branch
    loses: bool = False  # an ask can lose work


def verdict(
    call: hook.base.Call, cmd: str, powershell: bool, ledger: bool, cwd: str = ""
) -> Verdict:
    """The verdict on the line `cmd`, run in the folder `cwd` ("" = unknown); `ledger`:
    a write to a file only rk writes counts. The PowerShell rules and the py launcher
    apply to the PowerShell tool and on Windows only. A line with a case is judged in
    both ways that shells read one in a $( ) (Lexer: `cases`); the stricter holds."""
    got: Verdict = _verdict(call, cmd, powershell, ledger, cwd, False)
    if got.kind == "deny" or powershell or not (
        "esac" in cmd and re.search(r"[$<>]\(", cmd)
    ):
        return got
    more: Verdict = _verdict(call, cmd, False, ledger, cwd, True)
    return max(more, got, key=lambda way: (KINDS.index(way.kind), way.loses))


def _verdict(
    call: hook.base.Call, cmd: str, powershell: bool, ledger: bool, cwd: str,
    cases: bool,
) -> Verdict:
    """`verdict` for one way to read a case."""
    judge: Judge = Judge(call, powershell or hook.constants.WINDOWS, cwd, cases)
    why: str = _read(judge, cmd, powershell) or judge.unread
    if judge.deny:
        return Verdict("deny")
    if ledger and judge.ledger:
        return Verdict("ledger", judge.ledger)
    if judge.commits.alone:
        return Verdict("commit", guard.commit.COMMIT_DENY)
    if judge.commits.plain:
        return Verdict("plain", judge.commits.plain)
    if why:
        why = f"The research-kit delete guard cannot read this ({why})"
        return Verdict("unread", why)
    if judge.asks:
        why = "; ".join(dict.fromkeys(judge.asks)) + "."
        return Verdict("ask", why, judge.waste, judge.loses)
    if judge.commits.by_rk:
        return Verdict("rk commit")
    if judge.commits.untold:
        return Verdict("hint", guard.commit.COMMIT_HINT)
    return Verdict("")


def _read(judge: Judge, cmd: str, powershell: bool) -> str:
    """Has `judge` walk `cmd`; why it could not to the end, "" when it could. What it
    cannot read is judged by its delete words where it is too long."""
    if len(cmd) > hook.constants.MAX_CMD:  # ponytail: by words alone (errs on deny)
        judge.deny = bool(re.search(LONG_DEL, cmd, re.A))
        return f"too long to read, use {_write_tool()}"
    try:
        judge.line(cmd, powershell)
    except guard.lexer.Unreadable as e:
        if judge.work[0] > hook.constants.WORK:  # as over MAX_CMD (D-140)
            judge.deny = judge.deny or bool(
                re.search(hook.constants.BIG_DEL, cmd, re.A)
            )
        return str(e)
    except Exception as e:  # a crashed hook gives no decision: the command would run
        return f"guard error {type(e).__name__}"
    return ""
