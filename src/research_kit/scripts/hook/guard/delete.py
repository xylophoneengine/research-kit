"""The verdict on a shell line: deletes, lost work, ledger writes, a commit.

`guard_delete`, which asks for it, is in calls.py.
A part of the hooks: __init__.py lists all of them.

`verdict` hands the line to a `_Judge`. It reads the line (`_Line`), walks its commands
and looks each one up by its command word: PROGRAMS says what a program does or runs,
GIT the same for the subcommands of git. effects.py says what a command does to files,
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
# (DB-201) as <cmd>; so are fd -x|-X, trap, su -c, git submodule foreach, git rebase -x
# and the tools of RUN_VERBS (poetry run, conda run, mise exec); tar --remove-files;
# asks: git worktree remove, branch -d, reset --hard, stash drop / clear, rk teardown
# --run (I2, T-303: its plan, without --run, gets no opinion), and git checkout of
# paths or -f, git restore, git switch -f / --discard-changes when git status shows a
# change they would overwrite (DB-260: overwritten, would_lose; with --ours /
# --theirs only a change outside the index of a file with no conflict, DB-262). Ceiling
# (D-264, DB-100): git checkout <file> where the folder is unknown, inside bash -c or
# ssh and after a cd that cd_to or _Line.follow does not follow (there only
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

# ---- constants: folders and programs ------------------------------------------------

AWAY: re.Pattern[str] = re.compile(r"-[A-Za-z]*[CD]|--c|GIT_(DIR|WORK_TREE)=")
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
# I2 (T-303): the ask text of rk teardown --run (no closing ".": verdict adds it)
TEARDOWN_ASK: str = (
    "removes the worktrees and branches that rk teardown lists as REMOVE (task "
    "finished, branch on the base, worktree clean) and the ignored files in them; "
    "run it without --run to see the list"
)

# git -c keys whose value git runs as a shell command (endings, lower case)
GIT_CMD_KEYS: tuple[str, ...] = (
    "pager", "editor", "command", "program", "helper", "textconv", "clean",
    "smudge", "process", "driver", "difffilter", "external", "cmd", "uploadpack",
    "receivepack", "fsmonitor", "askpass", "hook",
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

# ---- a line, read -------------------------------------------------------------------


class _Line:
    """The commands of a line, and what holds for all of them. Raises Unreadable."""

    def __init__(
        self, lx: guard.lexer.Lexer, skels: list[str], win: bool, nested: bool
    ) -> None:
        """`lx` has read the line, `skels` is its result: the top level, then each $( ).
        `nested`: another command runs the line."""
        self.win: bool = win
        # each pipeline, and whether it stands in a $( )
        self.pipes: list[tuple[bool, list[guard.shell.Cmd]]] = [
            (k > 0, p) for k, skel in enumerate(skels)
            for p in guard.shell.pipelines(self._tokens(skel, lx.ps), lx.docs)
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

    def only_text(self, cwd: str) -> bool:
        """No command of the line, run in `cwd`, runs what the line writes or what a
        heredoc of it holds."""
        own, notes = guard.harmless.writes(self.cmds, self.win, cwd)
        return not own and all(guard.harmless.is_harmless(c, notes) for c in self.cmds)


def _from_here(flags: list[bool]) -> list[bool]:
    """For each place, whether it or a later one is true (one pass, not one per
    place)."""
    return list(accumulate(reversed(flags), operator.or_))[::-1]


# ---- the walk -----------------------------------------------------------------------


class _Judge:
    """Walks a command: `deny` for a delete, `asks` for a worktree or branch removal
    that git itself guards (A2), a git reset --hard or stash drop / clear (DB-135), a
    git checkout / restore / switch that overwrites changes (DB-260). Raises
    Unreadable."""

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
        self.fed: bool = False  # xargs or parallel adds words to it
        self.deny: bool = False
        self.asks: list[str] = []
        self.waste: bool = False  # an ask removes a worktree or branch: TO_WASTE text
        # an ask can lose work: reset --hard, stash (D-485), checkout (DB-260)
        self.loses: bool = False
        self.unread: str = ""  # why a part could not be read (ask), when no deny
        self.ledger: str = ""  # guarded_file of a file the command writes (finding 6)
        self.commits: guard.commit.Commits = guard.commit.Commits(call)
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
        the line is harmless, nothing in it is a $( ) or an ODD_WORD, and it writes
        over no program it calls (DB-291). `dash`: see _nested."""
        if self.depth > DEPTH:
            raise guard.lexer.TooDeep("nested too deep")
        if (text, ps, live, dash) in self.seen:
            return
        self.seen.add((text, ps, live, dash))
        # a nested line starts after what came before it; its own cd ends with it
        outer: tuple[str, bool, bool] = (self.cwd, self.fed, self.chdir)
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
        # the path text first, for every command: a part that does not read stops the
        # walk below (DB-244 adds the folder there)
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
        except guard.lexer.TooDeep:
            raise
        except guard.lexer.Unreadable as e:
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
        for ln in guard.pycode.command_lines(text) if py else []:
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
        for k, c in enumerate(pipe):
            here: str = self.cwd
            self._command(line, c)
            if not line.harmless and (
                live or runs_on[k] or (insub and line.runner)
                or (not line.plain and writes_on[k])
            ):
                for b in c.bodies:
                    self._code(b, guard.effects.runs_py(c, self.win))
            self.commits.ran(c, self.win, self.cwd)
            self.cwd = here
            # the top level comes first, so a cd in a $( ) leaves it alone
            if c.argv and guard.shell.command_name(
                c.argv[0], self.win
            ) in guard.effects.CD_WORDS:
                self._cd(line, c, op, not insub and len(pipe) == 1)
        fed: list[int] = [k for k in range(1, len(pipe)) if runs[k]]
        if fed:  # piped into a shell or Python: what comes before is code
            # each word, and each command's arguments as one line (crit1 m2)
            words: list[str] = [
                ln for c in pipe[:fed[-1]] for ln in [*c.argv, " ".join(c.argv[1:])]
            ]
            self._code("\n".join(words), any(
                guard.effects.runs_py(pipe[k], self.win) for k in fed
            ))

    def _cd(self, line: _Line, c: guard.shell.Cmd, op: str, alone: bool) -> None:
        """The folder after the cd `c`, which follows the operator `op`; unknown when it
        may not have run in this shell (not `alone`: in a pipeline or a $( ))."""
        sure: bool = line.follow and alone and op != "||"
        self.cwd = guard.effects.cd_to(c.words, self.cwd) if sure else ""
        # a folder not there yet (mkdir -p d && cd d): only the rest of an && chain runs
        # in it for sure, as after x && cd d (D-543)
        new: bool = bool(self.cwd) and not os.path.isdir(self.cwd)
        line.moved, line.maybe, self.chdir = True, op == "&&" or new, True

    def _command(self, line: _Line, c: guard.shell.Cmd) -> None:
        """Judge the command `c` of `line`: the files it writes, the lines its wrappers
        run, its own words, and where else its command word may stand
        (other_readings)."""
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
        self.commits.texts = None if line.odd else (c.bodies, line.said)
        self._simple(c.argv)
        nets, capped = guard.shell.other_readings(c.words, c.argv, self.win)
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
        if what or guard.shell.is_absolute(f) or hook.constants.SHELL_WORD.search(f):
            return what or ""
        if self.base and self.chdir and not self.cwd:
            return guard.effects.guarded_name(f) or ""
        at: str = self.cwd or self.base
        return (guard.effects.guarded_at(os.path.join(at, f)) if at else None) or ""

    def _wrapped(self, words: list[str]) -> None:
        """Judge the lines that the wrappers before a command run (DB-166)."""
        lines, opaque = guard.shell.wrapper_lines(words, self.win)
        self.deny = self.deny or opaque
        for ln in lines:
            self._nested(ln)

    def _cmd(self, words: list[str]) -> None:
        """Judge a simple command from its words, wrappers included."""
        self._wrapped(words)
        self._simple(guard.shell.argv_of(words, self.win))

    def _simple(self, argv: list[str]) -> None:
        """Judge a command without its wrappers: by its command word (PROGRAMS), then
        Python code and the line of a shell anywhere in its words."""
        if not argv:
            return
        names: list[str] = [guard.shell.command_name(w, self.win) for w in argv]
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

    def find(self, name: str, args: list[str]) -> None:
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

    def fd(self, name: str, args: list[str]) -> None:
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

    def eval_line(self, name: str, args: list[str]) -> None:
        """eval [--] words: one line."""
        self._nested(" ".join(args[1:] if args[:1] == ["--"] else args))

    def watch(self, name: str, args: list[str]) -> None:
        """watch [options] words: one line (crit1 B3)."""
        self._nested(" ".join(guard.effects.after_options(args, WATCH_ARG)))

    def trap(self, name: str, args: list[str]) -> None:
        """trap [--] 'command' signal..."""
        self._nested("".join(args[1:2] if args[:1] == ["--"] else args[:1]))

    def su(self, name: str, args: list[str]) -> None:
        """The line of su -c and fish -c."""
        for ln in guard.effects.option_values(args, "c", "--command"):
            self._nested(ln)

    def ssh(self, name: str, args: list[str]) -> None:
        """ssh [options] host command..."""
        self._nested(" ".join(guard.effects.after_options(args, SSH_ARG)[1:]))

    def tar(self, name: str, args: list[str]) -> None:
        """tar --remove-files deletes what it packs."""
        self.deny = self.deny or any(
            guard.shell.is_long(a, ("--remove-files",)) for a in args
        )

    def rsync(self, name: str, args: list[str]) -> None:
        """An rsync that deletes at the source or the target, unless it is a dry run."""
        if self.fed or not guard.effects.dry_run(args, RSYNC_FLAGS):
            self.deny = self.deny or any(
                a == "--del" or a.startswith(RSYNC_DEL) for a in args
            )

    def script(self, name: str, args: list[str]) -> None:
        """node or perl with code that deletes in one of its words."""
        code: str = PERL_DEL if name == "perl" else NODE_DEL
        self.deny = self.deny or any(re.search(code, a, re.A) for a in args)

    # ---- programs that run another program by its name -------------------------------

    def _spend(self, n: int) -> None:
        """Count n words of a package-runner reading in the work budget, as Lexer
        counts characters: an option list read many ways (pkg_verbs) must not outrun
        the hook's timeout."""
        self.work[0] += n
        if self.work[0] > hook.constants.WORK:
            raise guard.lexer.TooDeep(f"over {hook.constants.WORK} characters to scan")

    def _starts(
        self, args: list[str], sure: frozenset[str] = frozenset()
    ) -> Iterator[list[str]]:
        """The commands that npm exec, uv run, uvx, ... may run from `args`: from each
        word on that may be its first (pkg_verbs: DB-196, DB-201)."""
        for k in guard.shell.pkg_verbs(args, sure, True):
            self._spend(len(args) - k)
            yield args[k:]

    def uvx(self, name: str, args: list[str]) -> None:
        """uvx <cmd> (DB-201)."""
        for cmd in self._starts(args):
            self._cmd(cmd)

    def uv(self, name: str, args: list[str]) -> None:
        """uv run <cmd>, uv tool run|uvx <cmd>; uv tool takes options before run
        (crit8 m1)."""
        for k in guard.shell.pkg_verbs(args, frozenset()):
            self._spend(len(args) - k)
            more: list[str] = args[k + 1:]
            runs: list[list[str]] = [more] if args[k] == "run" else []
            if args[k] == "tool":
                runs = [
                    more[j + 1:] for j in guard.shell.pkg_verbs(more, frozenset())
                    if more[j] in ("run", "uvx")
                ]
            for words in runs:
                for cmd in self._starts(words):
                    self._cmd(cmd)

    def run_verb(self, name: str, args: list[str]) -> None:
        """The command that `poetry run`, `conda run`, `mise exec` ... (RUN_VERBS) runs.
        mise names tools before it (mise x node@20 -- rm) and takes a line with -c."""
        for k in guard.shell.pkg_verbs(args, frozenset()):
            if args[k] not in hook.constants.RUN_VERBS[name]:
                continue
            for cmd in self._starts(args[k + 1:]):
                self._cmd(cmd)
            if name == "mise":
                cut: int = args.index("--", k) if "--" in args[k:] else len(args)
                self._cmd(args[cut + 1:])
                for ln in guard.effects.option_values(
                    args[k + 1:cut], "c", "--command"
                ):
                    self._nested(ln)

    def npx(self, name: str, args: list[str]) -> None:
        """npx / bunx / pnpx: a rimraf among its words, and its -c line."""
        self._call_lines(args)
        self.deny = self.deny or self._rimraf(args)

    def pkg(self, name: str, args: list[str]) -> None:
        """npm / pnpm / yarn / bun (DB-166), also after global options (pnpm -C d run:
        F7): what each word that pkg_verbs gives runs, read as the verb (pnpm -w, npm
        --loglevel silent: DB-196; npm -- exec rm x: crit8 m2), and node code of bun -e
        / --eval / -p and yarn node (DB-200)."""
        self._call_lines(args)
        if name == "bun":  # bun runs node code from its command line, as node does
            self.script(name, args)
        sure: frozenset[str] = PKG_SURE[name]
        for k in guard.shell.pkg_verbs(args, sure, True, PKG_FLAGS[name]):
            self._spend(len(args) - k)
            verb: str = guard.shell.command_name(args[k], self.win)
            if name == "yarn" and verb == "workspace":  # yarn workspace <name> ...
                self.pkg(name, args[k + 2:])
            elif name == "yarn" and verb == "node":  # yarn node -e '...'
                self._simple(args[k:])
            elif verb in ("exec", "dlx", "x"):
                self._pkg_exec(name, verb, args[k + 1:])
            elif verb == "run" and name != "npm":  # yarn / pnpm / bun run <bin>
                self.deny = self.deny or self._rimraf([
                    args[k + 1 + s]
                    for s in guard.shell.pkg_verbs(args[k + 1:], sure, True)
                ])
            elif name != "npm":  # yarn / pnpm / bun <bin> (T-267 m2)
                self.deny = self.deny or self._rimraf([args[k]])

    def _pkg_exec(self, name: str, verb: str, args: list[str]) -> None:
        """exec|dlx|x of npm / pnpm / yarn / bun: a rimraf they run, the command exec
        (npm x too: F6) runs and the line bun exec runs."""
        self.deny = self.deny or self._rimraf(args)
        if name == "bun" and verb == "exec":  # after a leading -- (crit5 m1)
            self.eval_line(name, args)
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
            guard.shell.command_name(w, self.win).split("@")[0] == "rimraf"
            for w in words
        )

    # ---- git -------------------------------------------------------------------------

    def git(self, name: str, args: list[str]) -> None:
        """git in the folder of the command judged now."""
        self._git_words(args, self.cwd)

    def _git_words(self, args: list[str], cwd: str, whole: bool = True) -> None:
        """git with the arguments `args` in `cwd`; `whole`: git gets no other words (it
        adds some to an alias)."""
        vals, rest, cwd = guard.shell.git_split(args, cwd)
        if any(not k.startswith(guard.commit.GIT_KEYS) for k, _ in vals) or any(
            w[:1] == "-" and w not in guard.commit.GIT_FLAGS
            for w in args[:len(args) - len(rest)]
        ):
            self.commits.unsure = True
        for key, v in vals:  # only aliases and command-valued keys run (blind1 F6)
            if key.startswith("alias.") and not v.startswith("!"):
                self._git_alias(v, cwd)
            elif key.startswith(("alias.", "pager.")) or key.endswith(GIT_CMD_KEYS):
                self._nested(v.lstrip("!"))
        sub: str = rest[0] if rest else ""
        more: list[str] = rest[1:]
        if whole and not self.fed and guard.effects.git_shows(sub, more):
            return
        if sub in GIT:
            GIT[sub](self, sub, more, cwd)

    def _git_alias(self, text: str, cwd: str) -> None:
        """An alias that is a git subcommand line (crit1 m2), one level deeper."""
        self.depth += 1
        try:
            self._git_words(shlex.split(text), cwd, whole=False)
        except ValueError as e:
            raise guard.lexer.Unreadable(str(e).lower()) from None
        finally:
            self.depth -= 1

    def _lose(self, ask: str) -> None:
        """Ask before a command that can lose work."""
        self.loses = True
        self.asks.append(ask)

    def git_delete(self, sub: str, more: list[str], cwd: str) -> None:
        """git rm and git clean delete files."""
        self.deny = True

    def git_worktree(self, sub: str, more: list[str], cwd: str) -> None:
        """git worktree prune and remove --force are deletes; a plain remove asks."""
        if more[:1] == ["prune"]:
            self.deny = True
        elif more[:1] == ["remove"]:
            self.waste = True
            if any(guard.effects.has_flag(w, "f", "--force") for w in more):
                self.deny = True
            else:
                self.asks.append(
                    guard.effects.worktree_ask(guard.effects.operands(more[1:]))
                )

    def git_branch(self, sub: str, more: list[str], cwd: str) -> None:
        """git branch -D is a delete, -d asks; after a -m the branch may have another
        name."""
        if any(guard.effects.has_flag(w, "dD", "--delete") for w in more):
            self.waste = True
            if any(guard.effects.has_flag(w, "Df", "--force") for w in more):
                self.deny = True
            else:
                self.asks.append(
                    f"deletes branch {guard.effects.operands(more)} (git refuses if "
                    "it is not merged); keeps the files and the commits on other "
                    "branches"
                )
        elif any(guard.effects.has_flag(w, "mM", "--move") for w in more):
            self.commits.switched = True

    def git_reset(self, sub: str, more: list[str], cwd: str) -> None:
        """git reset --hard asks."""
        if any(len(w) > 2 and "--hard".startswith(w) for w in more):  # git takes --ha
            to: str = guard.effects.operands(more)
            self._lose(
                "drops the uncommitted changes to tracked files for good (resets to "
                f"{'HEAD' if to == '?' else to}); keeps untracked files and the "
                "commits (git reflog)"
            )

    def git_stash(self, sub: str, more: list[str], cwd: str) -> None:
        """git stash clear and drop ask."""
        if more[:1] == ["clear"]:
            self._lose("drops every stash for good; keeps the working tree")
        elif more[:1] == ["drop"]:
            st: str = guard.effects.operands(more[1:])
            st = "stash@{0}" if st == "?" else st
            self._lose(
                f"drops {st} for good; keeps the working tree and the other stashes"
            )

    def git_checkout(self, sub: str, more: list[str], cwd: str) -> None:
        """git checkout, restore and switch ask when they overwrite changes."""
        over, settle = guard.effects.overwritten(self.call, sub, more, cwd, self.fed)
        if not (over or sub == "restore"):
            self.commits.switched = True
        if over is not None and guard.effects.would_lose(self.call, over, cwd, settle):
            what: str = " ".join(over).replace(hook.constants.SUB, "...")
            self._lose(
                f"overwrites the uncommitted changes in {what or 'every tracked file'} "
                "for good; keeps the commits"
            )

    def git_submodule(self, sub: str, more: list[str], cwd: str) -> None:
        """git submodule foreach runs a command; one word is a line for sh."""
        if "foreach" not in more:
            return
        run: list[str] = guard.effects.after_options(
            more[more.index("foreach") + 1:], frozenset()
        )
        if len(run) == 1:
            self._nested(run[0])
        else:
            self._cmd(run)

    def git_rebase(self, sub: str, more: list[str], cwd: str) -> None:
        """git rebase -x runs a line."""
        for ln in guard.effects.option_values(more, "x", "--exec"):
            self._nested(ln)

    def git_add(self, sub: str, more: list[str], cwd: str) -> None:
        """git add stages files for a later commit of the line."""
        self.commits.add(more, cwd, self.fed)

    def git_commit(self, sub: str, more: list[str], cwd: str) -> None:
        """git commit is judged by what it would hold and say."""
        self.commits.commit(more, cwd, self.fed)


# what a program deletes or runs, by its name: called with that name and its arguments
PROGRAMS: dict[str, Callable[[_Judge, str, list[str]], None]] = {
    "find": _Judge.find,
    "git": _Judge.git,
    "eval": _Judge.eval_line,
    "watch": _Judge.watch,
    "trap": _Judge.trap,
    "su": _Judge.su,
    "fish": _Judge.su,
    "fd": _Judge.fd,
    "fdfind": _Judge.fd,
    "tar": _Judge.tar,
    "ssh": _Judge.ssh,
    "rsync": _Judge.rsync,
    "node": _Judge.script,
    "nodejs": _Judge.script,
    "perl": _Judge.script,
    "uv": _Judge.uv,
    "uvx": _Judge.uvx,
    **dict.fromkeys(hook.constants.RUN_VERBS, _Judge.run_verb),
    **dict.fromkeys(hook.constants.PKG_RUN, _Judge.npx),
    **dict.fromkeys(hook.constants.PKG_EXEC, _Judge.pkg),
}
# the same for a subcommand of git: called with its name, the words after it, the folder
GIT: dict[str, Callable[[_Judge, str, list[str], str], None]] = {
    "rm": _Judge.git_delete,
    "clean": _Judge.git_delete,
    "worktree": _Judge.git_worktree,
    "branch": _Judge.git_branch,
    "reset": _Judge.git_reset,
    "stash": _Judge.git_stash,
    "checkout": _Judge.git_checkout,
    "restore": _Judge.git_checkout,
    "switch": _Judge.git_checkout,
    "submodule": _Judge.git_submodule,
    "rebase": _Judge.git_rebase,
    "add": _Judge.git_add,
    "commit": _Judge.git_commit,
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
    return (guard.shell.is_py(names[0], win) or names[0] in ("uv", "uvx")) and any(
        os.path.splitext(n) == ("rk", ".py") or n.rsplit(".", 1)[-1] == "rk"
        for n in names
    )


def _py_deletes(names: list[str], argv: list[str], win: bool) -> bool:
    """A Python anywhere in the words runs code from the command line that deletes."""
    for k, n in enumerate(names):
        if guard.shell.is_py(n, win):
            code: list[str] | None = guard.pycode.code_of(argv[k + 1:])
            # an option code_of does not know: every word, the 0.2.10 rule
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


# ---- the verdict --------------------------------------------------------------------

# the kinds of a verdict, the strictest last
KINDS: tuple[str, ...] = ("", "hint", "ask", "unread", "commit", "ledger", "deny")


def _ps_del(skel: str) -> bool:
    """The PowerShell regexes, on a lexed skeleton: quoted separators are hidden there,
    so `git commit -m "fix; rm x"` is text (crit1 m1). A quoted comma or = starts no
    command either ("Add cp, rm and mv"), nor does the = of a bash test
    ([ "$a" = rm ]); any other = may be PowerShell's: $x = rm f deletes."""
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
    there the lead asks first (D-460, C16), and so on Vibe. Codex texts name no Claude
    tool (G4): its way to write a file is apply_patch; opencode's is the write or edit
    tool (I4), Vibe's the write_file or edit tool. The launcher holds copies of Vibe's
    two texts (K6, K7)."""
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


def _read(judge: _Judge, cmd: str, powershell: bool) -> str:
    """Has `judge` walk `cmd`; why it could not to the end, "" when it could. What it
    cannot read is judged by its delete words where it is too long."""
    if len(cmd) > hook.constants.MAX_CMD:  # ponytail: by words alone (errs on deny)
        judge.deny = bool(re.search(LONG_DEL, cmd, re.A))
        return f"too long to read, use {_write_tool()}"
    try:
        judge.line(cmd, powershell)
    except guard.lexer.Unreadable as e:
        if judge.work[0] > hook.constants.WORK:  # as over MAX_CMD (D-140; crit1 n1)
            judge.deny = judge.deny or bool(
                re.search(hook.constants.BIG_DEL, cmd, re.A)
            )
        return str(e)
    except Exception as e:  # a crashed hook gives no decision: the command would run
        return f"guard error {type(e).__name__}"
    return ""


def verdict(
    call: hook.base.Call, cmd: str, powershell: bool, ledger: bool, cwd: str = ""
) -> tuple[str, str, bool, bool]:
    """(kind, reason, waste, loses) of the line `cmd`. ("deny", "") for a delete; with
    `ledger`, ("ledger", what guarded_file says) for a write to a file only rk writes;
    ("commit", COMMIT_DENY) for a git commit that would hold only the ledger; ("ask",
    one-line reason) for a worktree or branch removal git guards (A2), a git reset
    --hard or stash drop / clear (DB-135), a git checkout / restore / switch that
    overwrites changes (DB-260); ("unread", reason) for a command the guard cannot read;
    ("hint", COMMIT_HINT) for a git commit that names no task: it passes; else ("", "").
    `waste`: an ask removes a worktree or branch; `loses`: one can lose work. `cwd`: the
    folder the command runs in, "" = unknown. The PowerShell rules and the py launcher
    apply to the PowerShell tool and on Windows only. A line with a case is judged in
    both ways that shells read one in a $( ) (Lexer: `cases`); the stricter holds."""
    got: tuple[str, str, bool, bool] = _verdict(
        call, cmd, powershell, ledger, cwd, False
    )
    if got[0] == "deny" or powershell or not (
        "esac" in cmd and re.search(r"[$<>]\(", cmd)
    ):
        return got
    more: tuple[str, str, bool, bool] = _verdict(call, cmd, False, ledger, cwd, True)
    return max(more, got, key=lambda way: (KINDS.index(way[0]), way[3]))


def _verdict(
    call: hook.base.Call, cmd: str, powershell: bool, ledger: bool, cwd: str,
    cases: bool,
) -> tuple[str, str, bool, bool]:
    """`verdict` for one way to read a case."""
    judge: _Judge = _Judge(call, powershell or hook.constants.WINDOWS, cwd, cases)
    why: str = _read(judge, cmd, powershell) or judge.unread
    if judge.deny:
        return "deny", "", False, False
    if ledger and judge.ledger:
        return "ledger", judge.ledger, False, False
    if judge.commits.alone:
        return "commit", guard.commit.COMMIT_DENY, False, False
    if why:
        why = f"The research-kit delete guard cannot read this ({why})"
        return "unread", why, False, False
    if judge.asks:
        why = "; ".join(dict.fromkeys(judge.asks)) + "."
        return "ask", why, judge.waste, judge.loses
    if judge.commits.untold:
        return "hint", guard.commit.COMMIT_HINT, False, False
    return "", "", False, False
