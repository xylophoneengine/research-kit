"""A shell line, read as the shell reads it: words, commands, wrappers.

Nothing is judged here. A part of the hooks: __init__.py lists all of them.

The delete guard (DB-86) reads a command the way bash reads it: `Lexer` (lexer.py)
makes one quote-aware pass, shlex splits the rest into words and operators (`tokens`),
`pipelines` groups them, and only the command word of each simple command decides
(`argv_of`). Linear time: no regex runs over the whole command (Python's re backtracks;
a hook past its timeout lets the command run).
"""

from __future__ import annotations

import os
import re
import shlex

from research_kit.scripts import constants, hook
from research_kit.scripts.hook import guard

OPS: re.Pattern[str] = re.compile(r"&>>?|[<>]{1,3}[&|]?|\|\||&&|\|&|;;&?|;&|[;&|()]")


def hit(pattern: str, text: str) -> bool:
    """grep -Eq: a match on some line of `text`. re.ASCII: \\s is grep's C-locale
    [[:space:]]; bash does not split words at U+00A0 etc."""
    return any(re.search(pattern, ln, re.A) for ln in text.split("\n"))


# ---- words and commands -------------------------------------------------------------


def tokens(skel: str) -> list[tuple[bool, str]]:
    """shlex tokens of a skeleton as (operator?, text); quoted separators shown."""
    lx: shlex.shlex = shlex.shlex(
        skel, posix=True, punctuation_chars=hook.constants.SEPS
    )
    lx.whitespace_split = True
    lx.whitespace = " \t\n"  # bash splits words at these only
    lx.commenters = ""  # Lexer cut the comments
    try:
        toks: list[str] = list(lx)
    except ValueError as e:
        raise guard.lexer.Unreadable(str(e).lower()) from None
    out: list[tuple[bool, str]] = []
    for t in toks:
        if t and not t.strip(hook.constants.SEPS):
            out.extend((True, op) for op in OPS.findall(t))
        else:
            out.append((False, t.translate(guard.lexer.SHOW)))
    return out


BREAK: tuple[bool, str] = (True, ";")  # a line break too
CLAUSE_ENDS: tuple[tuple[bool, str], ...] = ((True, ";;"), (True, ";&"), (True, ";;&"))


def no_patterns(toks: list[tuple[bool, str]], win: bool) -> list[tuple[bool, str]]:
    """`toks` without the patterns of a case: the `a|rm` of `a|rm)` runs nothing. Only
    words that stand alone go, behind the `in` of a case or a `;;`, so where the shell
    reads the line in another way, all that goes unseen is a command without
    arguments."""
    out: list[tuple[bool, str]] = []
    k: int = 0
    while k < len(toks):
        out.append(toks[k])
        k += 1
        if out[-1] in CLAUSE_ENDS or _opens_case(out):
            k = _pattern_end(toks, k, win)
    return out


def _opens_case(out: list[tuple[bool, str]]) -> bool:
    """`out` ends in `case x in`, the `in` maybe on a later line, and that `case` stands
    where a command starts: `ls | xargs -a case -E in rm` deletes."""
    if out[-1] != (False, "in"):
        return False
    k: int = len(out) - 2
    while k > 0 and out[k] == BREAK:
        k -= 1
    if k < 1 or out[k][0] or out[k - 1] != (False, "case"):
        return False
    k -= 2
    # a `do` opens a command only where it starts one: `find do case x in -delete`
    while k >= 0 and not out[k][0] and out[k][1] in guard.lexer.OPENERS:
        k -= 1
    # behind a redirection stands a file
    return k < 0 or (out[k][0] and not set("<>") & set(out[k][1]))


def _pattern_end(toks: list[tuple[bool, str]], k: int, win: bool) -> int:
    """Where the ) of the pattern `a|b)` or `(a|b)` that starts at `k` stands, or the
    end of `toks`: old shells end a $( ) at that ) (Lexer: `cases`). `k` when it is no
    pattern, and when it names a shell: a delete may be piped into that."""
    at: int = k
    while toks[at:at + 1] == [BREAK]:
        at += 1
    at += toks[at:at + 1] == [(True, "(")]
    while at < len(toks) and not toks[at][0] and not runs_code([toks[at][1]], win):
        if toks[at + 1:at + 2] in ([], [(True, ")")]):
            return at + 1
        if toks[at + 1] != (True, "|"):
            break
        at += 2
    return k


class Cmd:
    """A simple command as the line holds it."""

    def __init__(self) -> None:
        """Empty; Grouper fills it."""
        self.ops: list[str] = []  # the operators right before it
        self.words: list[str] = []
        self.bodies: list[str] = []  # of its heredocs and here-strings
        # its input may be something else than them: <, <&, <>, 0>&3, a pipe, a heredoc
        # on another descriptor (3<<EOF), a file whose name is a number
        self.reads: bool = False
        self.writes: bool = False  # a redirection writes a file
        self.targets: list[str] = []  # the files its redirections write
        self.sources: list[str] = []  # the files its < read
        self.argv: list[str] = []  # filled in later


class _Chain:
    """A pipeline of the line, or of a ( ) or { } in it. Its places are counted in the
    commands of the line."""

    def __init__(self, end: str, at: int) -> None:
        """`end` closes the group it stands in ("": the line); `at`: how many commands
        come before it."""
        self.end: str = end
        self.marks: list[int] = [at]  # where each of its stages starts
        self.stop: int = at  # where the last one ends, once it is complete
        self.grouped: bool = False  # one of its stages is a group


class Grouper:
    """Puts the words and operators of a line, one after another, into commands and
    those into pipelines."""

    def __init__(self, docs: list[str]) -> None:
        """`docs`: the heredoc bodies of the line."""
        self.docs: list[str] = docs
        self.pipes: list[list[Cmd]] = []
        self.pipe: list[Cmd] = []
        self.cur: Cmd = Cmd()
        self.head: str = ""  # its first word that is no reserved word
        self.redir: str = ""  # the redirection that waits for its target
        self.fd: str = ""  # the descriptor before it: 3<<EOF, 2>&1
        self.count: int = 0  # the commands so far
        self.open: list[_Chain] = [_Chain("", 0)]  # the innermost last
        # each complete pipeline with a group in it: `pipes` has the commands of a group
        # on their own
        self.chains: list[_Chain] = []

    def end_command(self) -> None:
        """The command so far, if there is one, is complete. `> f` alone is one: it
        empties f. A 2>&1 or 2>&- alone is none."""
        if self.cur.words or self.cur.bodies or any(
            t != "-" and not t.isdigit() for t in self.cur.targets
        ):
            alone: bool = not (self.cur.words or self.cur.bodies)
            writes: bool = alone and self.cur.writes
            self.pipe.append(self.cur)
            self.count += 1
            self.cur, self.head = Cmd(), ""
            # stricter than the shell: what follows `> f` alone counts as a writer too
            self.cur.writes = writes

    def end_pipeline(self) -> None:
        """The pipeline so far, if there is one, is complete."""
        if self.pipe:
            self.pipes.append(self.pipe)
            self.pipe = []

    def end_line(self) -> None:
        """Nothing follows; a group that is still open ends here too."""
        self.end_command()
        self.end_pipeline()
        while len(self.open) > 1:
            self._close(self.open[-1].end)
        self._end_chain()

    def _end_chain(self) -> None:
        """The innermost pipeline is complete; another one may follow."""
        chain: _Chain = self.open[-1]
        chain.stop = self.count
        if chain.grouped and len(chain.marks) > 1:
            self.chains.append(chain)
        self.open[-1] = _Chain(chain.end, self.count)

    def _close(self, end: str) -> None:
        """The ) or } `end` closes the innermost group. One that closes none is a word,
        or stands behind the pattern of a case."""
        if self.open[-1].end == end:
            self._end_chain()
            self.open.pop()
            self.open[-1].grouped = True

    def operator(self, op: str) -> None:
        """An operator between two commands."""
        piped: bool = op in ("|", "|&")
        self.redir = ""
        self.end_command()
        self.cur.ops.append(op)
        self.cur.reads = self.cur.reads or piped
        if not piped:
            self.end_pipeline()
        if op == "(":
            self.open.append(_Chain(")", self.count))
        elif op == ")":
            self._close(op)
        elif piped:
            self.open[-1].marks.append(self.count)
        else:
            self._end_chain()

    def redirection(self, op: str) -> None:
        """An operator with < or >; the descriptor before it is no word."""
        if self.head == "repeat" and self._head_ends(op):
            self._end_head()  # repeat 3 > l rm f: 3 is the count, and rm writes l
        words: list[str] = self.cur.words
        self.redir, self.fd = op, ""
        if words and words[-1].isascii() and words[-1].isdigit():
            self.fd = words.pop()
            if self.fd == self.head:
                self.head = ""  # 2> l for f do rm f: the command starts behind it
            # `python3 3 > out` runs the file 3; after - it is only an argument
            self.cur.reads = self.cur.reads or words[-1:] != ["-"]

    def word(self, t: str) -> None:
        """A word of the command, or the target of the redirection before it."""
        if self.redir:
            self._target(t)
            self.redir = ""
        elif t == "{" and (self.cur.words or self.cur.bodies):
            # function f { / coproc n {: a command follows; the { of `echo {` opens none
            opens: bool = self.head in ("", "function") or "coproc" in self.cur.words
            self.end_command()
            if opens:
                self.open.append(_Chain("}", self.count))
        else:
            if t == "{":
                self.open.append(_Chain("}", self.count))
            elif t == "}" and not self.head:
                self._close(t)
            if self._head_ends(t):
                self._end_head()
            self.cur.words.append(t)
            if not self.head and t not in guard.lexer.OPENERS:
                self.head = t

    def _head_ends(self, t: str) -> bool:
        """The command so far is the head of a loop or an if with no ; behind it, and
        `t` starts the body: for f do rm, zsh's if [[ a ]] then rm and repeat 3 rm."""
        last: list[str] = self.cur.words[-2:]
        if self.head == "[[":
            return last[-1] == "]]"
        return len(last) == 2 and last[0] == self.head and (
            self.head == "repeat" or (t == "do" and self.head in ("for", "select"))
        )

    def _end_head(self) -> None:
        """The head is complete; the body behind it has its input and its output."""
        head: Cmd = self.cur
        self.end_command()
        self.cur.reads, self.cur.writes = head.reads, head.writes

    def _target(self, t: str) -> None:
        """What a redirection makes of its target: a body, a file written, input."""
        cur, redir = self.cur, self.redir
        zero: bool = not self.fd.strip("0")  # no descriptor, or 0
        doc: bool = t[:1] == guard.lexer.DOC
        if redir[0] == "<":  # a heredoc is <DOC<n>; its own descriptor is 0
            body: bool = redir == "<<<" or (redir == "<" and doc)
            cur.reads = cur.reads or not body or not zero
        elif self.fd and zero:
            cur.reads = True
        if redir == "<<<":
            cur.bodies.append(t)
        # isdecimal: int() refuses a superscript two, which isdigit() takes
        elif doc and t[1:].isdecimal() and int(t[1:]) < len(self.docs):
            cur.bodies.append(self.docs[int(t[1:])])
        elif redir == "<":
            cur.sources.append(t)
        elif ">" in redir:
            cur.targets.append(t)
            # >& word: a file unless an fd (>&2, >&-)
            device: bool = bool(hook.constants.DEVICE.fullmatch(t))
            cur.writes = cur.writes or not (redir[-1] == "&" or device)


def pipelines(toks: list[tuple[bool, str]], docs: list[str]) -> list[list[Cmd]]:
    """The pipelines of `grouped`."""
    return grouped(toks, docs).pipes


def grouped(toks: list[tuple[bool, str]], docs: list[str]) -> Grouper:
    """Simple commands grouped into pipelines; redirections are left out of the words,
    a heredoc or here-string becomes a body of its command."""
    group: Grouper = Grouper(docs)
    for op, t in toks:
        if not op:
            group.word(t)
        elif "<" in t or ">" in t:
            group.redirection(t)
        else:
            group.operator(t)
    group.end_line()
    return group


# ---- the command word, behind its wrappers ------------------------------------------

# the GNU tools that Homebrew installs with a g before the name (grm, gcp): see
# command_name
GNU: frozenset[str] = frozenset({
    "awk", "cp", "dd", "env", "find", "install", "ln", "mv", "nice", "nohup", "rm",
    "rmdir", "sed", "sort", "stdbuf", "tar", "tee", "timeout", "truncate", "unlink",
    "xargs",
})
# wrappers with one word of their own after their options: the duration / lock file /
# typescript file
WITH_FILE: frozenset[str] = frozenset({"timeout", "flock", "script"})
# wrappers with an option whose value is a command line: its short letter, its long name
LINE_OPTS: dict[str, tuple[str, str]] = {
    "env": ("S", "--split-string"),
    "flock": ("c", "--command"),
    "script": ("c", "--command"),
}
# see other_readings: the words _simple judges as a command word (python and shells are
# judged anywhere in argv already)
NET: frozenset[str] = (
    hook.constants.DELETERS
    | hook.constants.PKG_RUN
    | hook.constants.PKG_EXEC
    | frozenset(hook.constants.RUN_VERBS)
    | hook.constants.AWKS
    | {
        "git", "find", "ssh", "eval", "watch", "rsync", "node", "nodejs", "perl", "env",
        "flock", "script", "uv", "uvx", "fd", "fdfind", "su", "tar", "rk", "rk.py",
        "parallel",
    }
)


GLOB_WORD: re.Pattern[str] = re.compile(r"[*?\[(]|^=")  # zsh: =rk is rk's path


def expands(word: str) -> bool:
    """The shell may make another word, or more than one, of `word`; one that was quoted
    counts too."""
    return bool(hook.constants.SHELL_WORD.search(word) or GLOB_WORD.search(word))


def command_name(word: str, win: bool) -> str:
    """The command name of a word: last path part, lower case (macOS and Windows file
    systems ignore case), no .exe on Windows, rm for Homebrew's grm (GNU)."""
    n: str = word.rsplit("/", 1)[-1].lower()
    if win:
        n = n.rsplit("\\", 1)[-1]
        n = n[:-4] if n.endswith(".exe") else n
    return n[1:] if n[:1] == "g" and n[1:] in GNU else n


def is_long(word: str, longs: tuple[str, ...]) -> bool:
    """`word` is one of `longs` or a prefix git / GNU take for it (--outp)."""
    name: str = word.split("=", 1)[0]
    return len(name) > 2 and any(lg.startswith(name) for lg in longs)


def argv_of(words: list[str], win: bool) -> list[str]:
    """The words from the command word on: assignments, reserved words and wrappers
    (env, sudo, xargs, ... with their options) skipped; [] if there is none."""
    return _unwrap(words, win)[0]


def _unwrap(words: list[str], win: bool) -> tuple[list[str], bool, bool]:
    """(argv_of, a wrapper was skipped, an option missing from its WRAPPERS table was
    skipped: it may take the next word as its value)."""
    i, name = _command_word(words, 0, win)
    wrapped: bool = bool(name)
    unsure: bool = False
    while name:
        if name == "command" and words[i + 1:i + 2] in (["-v"], ["-V"]):
            return [], wrapped, unsure  # only looks the name up
        i, sure = past_options(name, words, i + 1)
        unsure = unsure or not sure
        i, name = _command_word(words, i + (name in WITH_FILE), win)
    return words[i:], wrapped, unsure


def _command_word(words: list[str], i: int, win: bool) -> tuple[int, str]:
    """(where the next command word stands from `i` on, past assignments and reserved
    words; its name when it is a wrapper, else "")."""
    while i < len(words):
        name: str = command_name(words[i], win)
        if not constants.ASSIGN.match(words[i]) and name not in hook.constants.RESERVED:
            return i, name if name in hook.constants.WRAPPERS else ""
        i += 1
    return i, ""


def past_options(name: str, words: list[str], i: int) -> tuple[int, bool]:
    """(the index after the options of wrapper `name` that start at `i`, whether the
    tables know them all)."""
    sure: bool = True
    while i < len(words) and words[i][:1] == "-" and words[i] != "-":
        i += 1
        if words[i - 1] == "--":
            break
        more, known = _option(name, words[i - 1])
        i += more
        sure = sure and known
    return i, sure


def _option(name: str, o: str) -> tuple[int, bool]:
    """(words that option `o` of wrapper `name` takes after it, whether the tables know
    that): a value option, a flag, --x=v, or a short cluster of flags that may end in a
    value option (-0r, -Eu root, -I{}); else (0, False)."""
    takes: frozenset[str] = hook.constants.WRAPPERS[name]
    flags: frozenset[str] = hook.constants.FLAGS.get(name, frozenset())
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


def line_opt(o: str, nxt: list[str], short: str, long: str) -> tuple[str | None, int]:
    """(the command line wrapper option `o` gives, words it takes after it) when `o`
    is `long` or a prefix getopt_long takes for it (--split-s, --comm), with =v or
    not, or a short cluster holding `short` (its value: the rest of the word, else
    the next word); else (None, 0)."""
    if o[:2] == "--":
        if not is_long(o, (long,)):
            return None, 0
        if "=" in o:
            return o.split("=", 1)[1], 0
    elif not (o[:1] == "-" and short in o[1:]):
        return None, 0
    elif o[o.index(short, 1) + 1:]:
        return o[o.index(short, 1) + 1:], 0
    return (nxt[0], 1) if nxt else (None, 0)


class _LineValues:
    """The command lines that the wrappers of a command take as the value of an option,
    collected along the chain that _unwrap walks."""

    def __init__(self, words: list[str]) -> None:
        """`words`: those of the whole command."""
        self.words: list[str] = words
        self.at: int = 0
        self.lines: list[str] = []
        # env splits and substitutes a value itself, so its words are not known
        self.odd: bool = False

    def _take(self, name: str) -> bool:
        """Takes the option here with its command line; False when it has none."""
        if name not in LINE_OPTS:
            return False
        nxt: list[str] = self.words[self.at + 1:self.at + 2]
        val, used = line_opt(self.words[self.at], nxt, *LINE_OPTS[name])
        if val is None:
            return False
        self.lines.append(val)
        self.odd = self.odd or (name == "env" and ("\\" in val or "$" in val))
        self.at += 1 + used
        return True

    def options(self, name: str) -> None:
        """Goes past the options of wrapper `name`."""
        while self.words[self.at:self.at + 1] and self.words[self.at][:1] == "-":
            o: str = self.words[self.at]
            if o == "-":
                return
            if o == "--":
                self.at += 1
                return
            if not self._take(name):
                self.at += 1 + _option(name, o)[0]

    def after_file(self, name: str) -> None:
        """Goes past the file of flock or script, and the options that they, script
        among others of its own (util-linux), take after it."""
        self.at += 1
        while self.words[self.at:self.at + 1] and self.words[self.at][:1] == "-":
            o: str = self.words[self.at]
            if self._take(name):
                continue
            if name != "script" or o == "-":
                return
            self.at += 1 + _option(name, o)[0]


def wrapper_lines(words: list[str], win: bool) -> tuple[list[str], bool]:
    """DB-166: (the values wrappers run as a command line, along the chain _unwrap
    walks: env -S / --split-string, flock -c / --command (before or right after its
    file), script -c / --command (util-linux; also among options after its file);
    an env -S value holds \\ or $, which env splits and substitutes itself)."""
    values: _LineValues = _LineValues(words)
    values.at, name = _command_word(words, 0, win)
    while name:
        values.at += 1
        if name == "command" and words[values.at:values.at + 1] in (["-v"], ["-V"]):
            break
        values.options(name)
        if name == "timeout":
            values.at += 1
        elif name in WITH_FILE:
            values.after_file(name)
        values.at, name = _command_word(words, values.at, win)
    return values.lines, values.odd


def other_readings(
    words: list[str], argv: list[str], win: bool
) -> tuple[list[list[str]], bool]:
    """(other readings, capped) of a command whose command word is a wrapper (sudo,
    env, xargs, ...): argv from its second word on when that is a NET word, so the
    value of an option missing from WRAPPERS cannot hide the command (sudo --x VAL
    rm f); after an option in neither of its tables, from every later NET word on,
    as its value may be one word or more (D-265: sudo --x v xargs rm). Else only
    argv[1]: a later bare rm is an argument. The WRAPPERS and FLAGS tables
    place the command word exactly where they know the options (sudo -u root -g
    wheel rm f, xargs -0 grep rm); other_readings covers the options they lack; so both
    stay (D-267). Over 20 readings only argv[1]'s is given, as at 6db75ea, and capped is
    true (T-267: the caller marks the line unread and judges the rest)."""
    _, wrapped, unsure = _unwrap(words, win)
    if not wrapped:
        return [], False
    ks: list[int] = [
        k for k in range(1, len(argv) if unsure else min(2, len(argv)))
        if command_name(argv[k], win) in NET
    ]
    if len(ks) > 20:  # ponytail: each reading is judged in full (quadratic)
        return ([argv[1:]] if ks[0] == 1 else []), True
    return [argv[k:] for k in ks], False


# ---- what a command is --------------------------------------------------------------

# a pipeline into one of these runs what the commands before it print
# (fish only as the command itself: a pod named fish must not hide the sh behind it)
RUNNERS: frozenset[str] = hook.constants.SHELLS | {
    "eval", "fish", "parallel", "source", "ssh", "xargs", ".",
}
WIN_RUNNERS: frozenset[str] = frozenset({"powershell", "pwsh", "cmd"})  # on Windows
GIT_TEXT: frozenset[str] = frozenset({"add", "commit", "diff", "log", "show", "status"})
GIT_ARG: frozenset[str] = frozenset({
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
    "--config-env", "--super-prefix",
})
# what an absolute path starts with on Windows, see is_absolute
WIN_ABSOLUTE: re.Pattern[str] = re.compile(r"[/\\]|[A-Za-z]:[/\\]")


def is_absolute(path: str) -> bool:
    """A path of a shell command that names the same file from every folder. On Windows
    os.path.isabs is not enough: from Python 3.13 on it says no to /tmp/x, which is
    absolute in Git Bash."""
    if hook.constants.WINDOWS:
        return WIN_ABSOLUTE.match(path) is not None
    return os.path.isabs(path)


def git_split(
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
                cwd = folder_of(cwd, args[i + 1])
            i += 1
        i += 1
    return vals, args[i:], "" if away else cwd


def folder_of(cwd: str, to: str) -> str:
    """The folder that the -C `to` of git and rk run leads to from `cwd`; "" when it is
    not known."""
    to = hook.base.drive(os.path.expanduser(to))
    if hook.constants.SHELL_WORD.search(to) or not (cwd or is_absolute(to)):
        return ""
    return os.path.join(cwd, to)


def pkg_verbs(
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


def text_only(argv: list[str], win: bool) -> bool:
    """The command only shows or writes text, or there is none."""
    if not argv:
        return True
    if command_name(argv[0], win) == "git":
        vals, rest, _ = git_split(argv[1:])
        return not vals and rest[:1] != [] and rest[0] in GIT_TEXT
    return command_name(argv[0], win) in hook.constants.TEXT_ONLY


def is_py(name: str, win: bool) -> bool:
    """The command name is Python's; on Windows also its launcher py."""
    return bool(hook.constants.PY.fullmatch(name)) or (win and name == "py")


def runs_code(argv: list[str], win: bool) -> bool:
    """argv runs code it reads: a shell, Python, eval, ssh, ... as the command, or
    named by a command that does more than show text (docker exec -i c sh)."""
    names: list[str] = [command_name(w, win) for w in argv]
    if names[:1] and (
        names[0] in RUNNERS or is_py(names[0], win)
        or (win and names[0] in WIN_RUNNERS)  # cmd <<EOF del x
    ):
        return True
    return not text_only(argv, win) and any(
        n in hook.constants.SHELLS or is_py(n, win) for n in names[1:]
    )
