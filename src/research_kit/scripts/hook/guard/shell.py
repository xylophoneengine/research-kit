"""A shell line, read as the shell reads it.

Words, commands, wrappers and the Python code in a line. Nothing is judged here.
A part of the hooks: __init__.py lists all of them.

The delete guard (A1, DB-86) reads a command the way bash reads it: `_Lexer` makes one
quote-aware pass (heredoc bodies, $( ) / backtick / <( ) bodies, $'..', ${..}, comments;
a newline is ";"), shlex splits the rest into words and operators (`_words`),
`_pipelines` groups them, and only the command word of each simple command decides
(`_argv`). Linear time: no regex runs over the whole command (Python's re backtracks; a
hook past its timeout lets the command run).
"""

from __future__ import annotations

import ast
import os
import re
import shlex
import warnings
from collections.abc import Callable
from typing import NamedTuple

from research_kit.scripts import constants, hook

HIDE: dict[int, int] = {
    ord(c): 0xE000 + ord(c) for c in hook.constants.SEPS
}  # quoted: a word char
SHOW: dict[int, int] = {v: k for k, v in HIDE.items()}
DOC: str = "\ue101"  # DOC<n>: the redirection target of heredoc n
OPS: re.Pattern[str] = re.compile(r"&>>?|[<>]{1,3}[&|]?|\|\||&&|\|&|;;&?|;&|[;&|()]")
NEST: int = 40  # $( ) / quote levels inside one pass (Python's stack)
NO_END: str = "here-document without its end line"


def _hit(pattern: str, text: str) -> bool:
    """grep -Eq: a match on some line of `text`. re.ASCII: \\s is grep's C-locale
    [[:space:]]; bash does not split words at U+00A0 etc."""
    return any(re.search(pattern, ln, re.A) for ln in text.split("\n"))


# ---- letter by letter ---------------------------------------------------------------


class _Unreadable(Exception):
    """The guard cannot read the command as the shell would: ask the lead."""


class _TooDeep(_Unreadable):
    """Nesting over DEPTH / NEST: never skipped, even inside a body."""


class _Raw(str):
    """A heredoc body that its command reads as it stands here: the end word is
    quoted (nothing expands) and no leading tabs are cut (<<-)."""


class _Heredoc(NamedTuple):
    """A heredoc whose body starts after the next newline."""

    word: str  # ends the body
    strip: bool  # <<-: leading tabs are cut
    expand: bool  # $( ) and backticks in the body run
    slot: int  # its place in _Lexer.docs


class _Level:
    """What is known of one stretch of the text: the line, a $( ) body, a "..."."""

    def __init__(self, nest: int, stop: int) -> None:
        """`nest`: the levels around it, refused over NEST; `stop`: the index where it
        ends at the latest."""
        if nest > NEST:
            raise _TooDeep("nested too deep")
        self.nest: int = nest
        self.stop: int = stop
        self.pend: list[_Heredoc] = []  # waiting for the newline
        self.depth: int = 0  # open ( of subshells
        self.fresh: bool = True  # a word starts here (so a # starts a comment)


class _Lexer:
    """One left-to-right pass over a command, quoted as bash (or PowerShell) quotes it.
    run(): the shlex input of the top level, and `skels`, that of every $( ) /
    backtick / <( ) body; `docs`: heredoc bodies, numbered where their operator stood
    (DOC<n>). Quoted ; & | ( ) < > are hidden (HIDE): a word of them is no operator.
    `dash`: as dash reads it, which is sh on Debian and Ubuntu: &> is a & and a >, $'
    is a $ and a plain quote.

    `at` is the next character to read. The tables below the class (Marks) name the
    method that reads on from a mark; it moves `at` and gives back the text for
    shlex."""

    def __init__(self, text: str, ps: bool, work: list[int],
                 skels: list[str] | None = None, docs: list[str] | None = None,
                 dash: bool = False) -> None:
        """`work`: characters scanned so far, one count for all texts of a command;
        `skels`, `docs`: the lists of the text around this one."""
        self.s: str = text
        self.at: int = 0
        self.ps: bool = ps
        self.dash: bool = dash
        self.work: list[int] = work
        self.esc: str = "`" if ps else "\\"
        self.skels: list[str] = [] if skels is None else skels
        self.docs: list[str] = [] if docs is None else docs
        self.raw: list[tuple[int, int]] = []  # where the _Raw bodies stand in `text`
        self.quoted: Marks = PS_QUOTED if ps else QUOTED
        self.line: Marks = PS_LINE if ps else DASH_LINE if dash else BASH_LINE

    def run(self) -> tuple[str, list[str]]:
        """(the shlex input of the text, that of each body in it); refuses a text that
        the shell would not read to its end."""
        return self._commands(0, False), self.skels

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
        if self.work[0] > hook.constants.WORK:
            raise _TooDeep(f"over {hook.constants.WORK} characters to scan")

    def _keep(self, skel: str) -> None:
        """Adds the shlex input of a body, unless it is blank."""
        if skel.strip():
            self.skels.append(skel)

    def _find(self, mark: str, start: int, missing: str) -> int:
        """Where `mark` stands from `start` on; refuses the text as `missing` when it
        does not."""
        found: int = self.s.find(mark, start)
        if found < 0:
            raise _Unreadable(missing)
        return found

    # the three kinds of stretches

    def _commands(self, nest: int, sub: bool) -> str:
        """Command text up to the ) that closes a $( or <( (`sub`), else to the end."""
        level: _Level = _Level(nest, len(self.s))
        out: list[str] = []
        while self.at < level.stop:
            c: str = self.s[self.at]
            if c == ")" and sub and level.depth == 0:
                self.at += 1
                break
            gap: str | None = self._comment(level.fresh) if c in "#<" else None
            if gap is not None:
                out.append(gap)
                continue
            level.fresh = c in " \t\n" + hook.constants.SEPS
            out.append(self._read(self.line, level))
        else:
            if sub:
                raise _Unreadable("no closing )")
        if level.pend:
            raise _Unreadable(NO_END)
        return "".join(out)

    def _quoted(self, level: _Level, closed: bool) -> str:
        """The body of a "..." past its closing quote (`closed`), or an expanded
        heredoc body up to level.stop; its $( ), backtick and ${ } bodies are judged as
        commands."""
        out: list[str] = []
        while self.at < level.stop:
            if closed and self.s[self.at] == '"':
                self.at += 1
                return "".join(out)
            out.append(self._read(self.quoted, level))
        if closed:
            raise _Unreadable(hook.constants.OPEN_QUOTE)
        return "".join(out)

    def _param(self, level: _Level) -> str:
        """${...}: only the $( ) / backtick bodies inside it run."""
        self.at += 2
        while self.at < len(self.s):
            c: str = self.s[self.at]
            if c == "}":
                self.at += 1
                return hook.constants.SUB
            if c == self.esc:
                self.at += 2
            elif c == '"':
                self._double(level)
            elif self.s.startswith("${", self.at):
                self._param(_Level(level.nest + 1, level.stop))
            else:
                self._read(self.quoted, level)
        raise _Unreadable("no closing }")

    def _read(self, marks: Marks, level: _Level) -> str:
        """The text for shlex of the longest of `marks` that stands here, and of what
        it starts."""
        # no mark begins with a letter or digit: most characters need no lookup
        for n in () if self.s[self.at].isalnum() else (3, 2, 1):
            reader = marks.get(self.s[self.at:self.at + n])
            if reader is not None:
                return reader(self, level)
        return marks[""](self, level)

    # what a mark starts

    def _comment(self, fresh: bool) -> str | None:
        """Skips the comment that starts here: what stands for it, None when none
        does. `fresh`: a word may start here."""
        if self.s[self.at] == "#" and fresh:
            end: int = self.s.find("\n", self.at)
            self.at = len(self.s) if end < 0 else end
            return ""
        if self.ps and self.s.startswith("<#", self.at):
            self.at = self._find("#>", self.at + 2, "no closing #>") + 2
            return " "
        return None

    def _plain(self, level: _Level) -> str:
        """A character of command text, an operator too."""
        c: str = self.s[self.at]
        self.at += 1
        level.depth += (c == "(") - (c == ")")
        return c

    def _hidden(self, level: _Level) -> str:
        """A quoted character."""
        self.at += 1
        return self.s[self.at - 1].translate(HIDE)

    def _escape(self, level: _Level) -> str:
        """An escaped character; an escaped newline joins the lines."""
        if self.at + 1 >= level.stop:
            raise _Unreadable("an escape at the end")
        self.at += 2
        c: str = self.s[self.at - 1]
        return "" if c == "\n" else "\\" + c.translate(HIDE)

    def _backslash(self, level: _Level) -> str:
        """PowerShell's backslash, a character like any other: escaped for shlex."""
        self.at += 1
        return "\\\\"

    def _single(self, level: _Level) -> str:
        """'...', with its quotes."""
        start: int = self.at
        self.at = self._find("'", start + 1, hook.constants.OPEN_QUOTE) + 1
        return self.s[start:self.at].translate(HIDE)

    def _double(self, level: _Level) -> str:
        """"...", with its quotes."""
        self.at += 1
        return f'"{self._quoted(_Level(level.nest + 1, len(self.s)), True)}"'

    def _ansi(self, level: _Level) -> str:
        """$'...', ANSI-C quoting: escapes kept literally."""
        start: int = self.at + 2
        end: int = start
        while end < len(self.s) and self.s[end] != "'":
            end += 2 if self.s[end] == "\\" else 1
        if end >= len(self.s):
            raise _Unreadable(hook.constants.OPEN_QUOTE)
        self.at = end + 1
        text: str = re.sub(r"\\(.)", r"\1", self.s[start:end], flags=re.S)
        return shlex.quote(text.translate(HIDE))

    def _ps_text(self, level: _Level) -> str:
        """PowerShell's here-string, to a line '@ / "@: text, as a '...' string, so that
        the PS rules see it (crit1 N2: iex @'..'@)."""
        quote: str = self.s[self.at + 1]
        self.at += 2
        end: int = self._find(f"\n{quote}@", self.at, "no closing here-string")
        body: str = (
            self._quoted(_Level(level.nest + 1, end), False) if quote == '"'
            else self.s[self.at:end]
        )
        self.at = end + 3
        return shlex.quote(body.translate(HIDE))

    def _sub(self, level: _Level) -> str:
        """$( / <( / >( / @(: its body is kept, SUB stands for it."""
        arithmetic: bool = self.s.startswith("$((", self.at)
        if not (arithmetic and self._arithmetic(level)):
            self.at += 2
            self._keep(self._commands(level.nest + 1, True))
        return hook.constants.SUB

    def _arithmetic(self, level: _Level) -> bool:
        """Reads $((...)), in which $( ) and backticks run; False when its parens do
        not close with )): bash then reads $( (...) ...), a command."""
        depth: int = 2
        end: int = self.at + 3
        while end < len(self.s) and depth > 1:
            depth += (self.s[end] == "(") - (self.s[end] == ")")
            end += 1
        self.spend(end - self.at)  # crit1 B1b: each probe may scan far ahead
        if depth != 1 or self.s[end:end + 1] != ")":
            return False
        self.at += 3
        self._quoted(_Level(level.nest + 1, end - 1), False)
        self.at = end + 1
        return True

    def _backtick(self, level: _Level) -> str:
        """`...`: its body, unescaped as bash does, is lexed on its own."""
        body: list[str] = []
        at: int = self.at + 1
        while at < len(self.s) and self.s[at] != "`":
            if self.s[at] == "\\" and self.s[at + 1:at + 2] in ("`", "$", "\\"):
                at += 1
            body.append(self.s[at])
            at += 1
        if at >= len(self.s):
            raise _Unreadable("no closing backtick")
        self.at = at + 1
        self.spend(len(body))
        inner: _Lexer = _Lexer(
            "".join(body), self.ps, self.work, self.skels, self.docs, self.dash
        )
        self._keep(inner._commands(level.nest + 1, False))
        return hook.constants.SUB

    def _here_string(self, level: _Level) -> str:
        """<<<, an operator; it starts no heredoc."""
        self.at += 3
        return "<<<"

    def _dash_and(self, level: _Level) -> str:
        """The & of dash's &>: the command ends there."""
        self.at += 1
        return "& "

    # heredocs

    def _heredoc(self, level: _Level) -> str:
        """<<[-]word: its body is read at the newline; DOC<n> stands for it."""
        self.at += 2
        strip: bool = self.s.startswith("-", self.at)
        self.at += strip
        while self.s[self.at:self.at + 1] in (" ", "\t"):
            self.at += 1
        word, quoted = self._end_word()
        if not word and not quoted:
            raise _Unreadable("here-document without its word")
        slot: int = len(self.docs)
        self.docs.append("")
        level.pend.append(_Heredoc(word, strip, not quoted, slot))
        return f" <{DOC}{slot} "

    def _end_word(self) -> tuple[str, bool]:
        """(the word that ends a heredoc, quotes removed: bash ends the body at the
        whole word; whether it was quoted: then nothing in the body expands)."""
        word: list[str] = []
        quoted: bool = False
        while self.at < len(self.s):
            c: str = self.s[self.at]
            if c in " \t\n" + hook.constants.SEPS:
                break
            start: int = self.at + 1
            if c == "\\":
                word.append(self.s[start:start + 1])
                self.at += 2
            elif c in "'\"":
                end: int = self._find(c, start, hook.constants.OPEN_QUOTE)
                word.append(self.s[start:end])
                self.at = end + 1
            else:
                word.append(c)
                self.at += 1
            quoted = quoted or c in "\\'\""
        return "".join(word), quoted

    def _newline(self, level: _Level) -> str:
        """The end of a line, and the bodies of the heredocs that wait for it."""
        self.at += 1
        for doc in level.pend:
            start: int = self.at
            end, after = self._end_line(doc)
            if doc.expand:
                self._quoted(_Level(level.nest + 1, end), False)
            body: str = self.s[start:end]
            if not (doc.expand or doc.strip):
                body = _Raw(body)
                self.raw.append((start, end))
            self.docs[doc.slot] = body
            self.at = after
        level.pend.clear()
        self.at = min(self.at, len(self.s))
        return " ; "

    def _end_line(self, doc: _Heredoc) -> tuple[int, int]:
        """(where the end line of `doc` starts, where the text after it does); refuses
        a body without one."""
        start: int = self.at
        while start < len(self.s):
            end: int = self.s.find("\n", start)
            end = len(self.s) if end < 0 else end
            line: str = self.s[start:end]
            if (line.lstrip("\t") if doc.strip else line) == doc.word:
                return start, end + 1
            start = end + 1
        raise _Unreadable(f"{NO_END} {doc.word}")


# which method reads on from which mark ("": from any other character)
Marks = dict[str, Callable[[_Lexer, _Level], str]]
# inside "..."
QUOTED: Marks = {
    "\\": _Lexer._escape,
    "$(": _Lexer._sub,
    "`": _Lexer._backtick,
    "${": _Lexer._param,
    "": _Lexer._hidden,
}
PS_QUOTED: Marks = {**QUOTED, "`": _Lexer._escape, "\\": _Lexer._backslash}
# in the text of a command
LINE: Marks = {
    "": _Lexer._plain,
    "\n": _Lexer._newline,
    "'": _Lexer._single,
    '"': _Lexer._double,
    "<<<": _Lexer._here_string,
}
DASH_LINE: Marks = {
    **QUOTED,
    **LINE,
    "<(": _Lexer._sub,
    ">(": _Lexer._sub,
    "<<": _Lexer._heredoc,
    "&>": _Lexer._dash_and,
}
BASH_LINE: Marks = {**DASH_LINE, "$'": _Lexer._ansi, "&>": _Lexer._plain}
PS_LINE: Marks = {
    **PS_QUOTED,
    **LINE,
    "@(": _Lexer._sub,
    "@'": _Lexer._ps_text,
    '@"': _Lexer._ps_text,
}


# ---- words and commands -------------------------------------------------------------


def _words(skel: str) -> list[tuple[bool, str]]:
    """shlex tokens of a skeleton as (operator?, text); quoted separators shown."""
    lx: shlex.shlex = shlex.shlex(
        skel, posix=True, punctuation_chars=hook.constants.SEPS
    )
    lx.whitespace_split = True
    lx.whitespace = " \t\n"  # bash splits words at these only
    lx.commenters = ""  # _Lexer cut the comments
    try:
        toks: list[str] = list(lx)
    except ValueError as e:
        raise _Unreadable(str(e).lower()) from None
    out: list[tuple[bool, str]] = []
    for t in toks:
        if t and not t.strip(hook.constants.SEPS):
            out.extend((True, op) for op in OPS.findall(t))
        else:
            out.append((False, t.translate(SHOW)))
    return out


class _Cmd:
    """A simple command as the line holds it."""

    def __init__(self) -> None:
        """Empty; _Grouper fills it."""
        self.ops: list[str] = []  # the operators right before it
        self.words: list[str] = []
        self.bodies: list[str] = []  # of its heredocs and here-strings
        # its input may be something else than them: <, <&, <>, 0>&3, a pipe, a heredoc
        # on another descriptor (3<<EOF), a file whose name is a number
        self.reads: bool = False
        self.writes: bool = False  # a redirection writes a file
        self.targets: list[str] = []  # the files its redirections write
        self.argv: list[str] = []  # filled in later


class _Grouper:
    """Puts the words and operators of a line, one after another, into commands and
    those into pipelines."""

    def __init__(self, docs: list[str]) -> None:
        """`docs`: the heredoc bodies of the line."""
        self.docs: list[str] = docs
        self.pipes: list[list[_Cmd]] = []
        self.pipe: list[_Cmd] = []
        self.cur: _Cmd = _Cmd()
        self.redir: str = ""  # the redirection that waits for its target
        self.fd: str = ""  # the descriptor before it: 3<<EOF, 2>&1

    def end_command(self) -> None:
        """The command so far, if there is one, is complete."""
        if self.cur.words or self.cur.bodies:
            self.pipe.append(self.cur)
            self.cur = _Cmd()

    def end_pipeline(self) -> None:
        """The pipeline so far, if there is one, is complete."""
        if self.pipe:
            self.pipes.append(self.pipe)
            self.pipe = []

    def operator(self, op: str) -> None:
        """An operator between two commands."""
        piped: bool = op in ("|", "|&")
        self.redir = ""
        self.end_command()
        self.cur.ops.append(op)
        self.cur.reads = self.cur.reads or piped
        if not piped:
            self.end_pipeline()

    def redirection(self, op: str) -> None:
        """An operator with < or >; the descriptor before it is no word."""
        words: list[str] = self.cur.words
        self.redir, self.fd = op, ""
        if words and words[-1].isascii() and words[-1].isdigit():
            self.fd = words.pop()
            # `python3 3 > out` runs the file 3; after - it is only an argument
            self.cur.reads = self.cur.reads or words[-1:] != ["-"]

    def word(self, t: str) -> None:
        """A word of the command, or the target of the redirection before it."""
        if self.redir:
            self._target(t)
            self.redir = ""
        elif t == "{" and (self.cur.words or self.cur.bodies):
            self.end_command()  # function f { / coproc n {: a command follows
        else:
            self.cur.words.append(t)

    def _target(self, t: str) -> None:
        """What a redirection makes of its target: a body, a file written, input."""
        cur, redir = self.cur, self.redir
        zero: bool = not self.fd.strip("0")  # no descriptor, or 0
        doc: bool = t[:1] == DOC
        if redir[0] == "<":  # a heredoc is <DOC<n>; its own descriptor is 0
            body: bool = redir == "<<<" or (redir == "<" and doc)
            cur.reads = cur.reads or not body or not zero
        elif self.fd and zero:
            cur.reads = True
        if redir == "<<<":
            cur.bodies.append(t)
        elif doc and t[1:].isdigit() and int(t[1:]) < len(self.docs):
            cur.bodies.append(self.docs[int(t[1:])])
        elif ">" in redir:
            cur.targets.append(t)
            # >& word: a file unless an fd (>&2, >&-)
            device: bool = bool(hook.constants.DEVICE.fullmatch(t))
            cur.writes = cur.writes or not (redir[-1] == "&" or device)


def _pipelines(toks: list[tuple[bool, str]], docs: list[str]) -> list[list[_Cmd]]:
    """Simple commands grouped into pipelines; redirections are left out of the words,
    a heredoc or here-string becomes a body of its command."""
    group: _Grouper = _Grouper(docs)
    for op, t in toks:
        if not op:
            group.word(t)
        elif "<" in t or ">" in t:
            group.redirection(t)
        else:
            group.operator(t)
    group.end_command()
    group.end_pipeline()
    return group.pipes


# ---- the command word, behind its wrappers ------------------------------------------

# the GNU tools that Homebrew installs with a g before the name (grm, gcp): see _name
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
# see _net: the words _simple judges as a command word (python and shells are judged
# anywhere in argv already)
NET: frozenset[str] = (
    hook.constants.DELETERS
    | hook.constants.PKG_RUN
    | hook.constants.PKG_EXEC
    | frozenset(hook.constants.RUN_VERBS)
    | {
        "git", "find", "ssh", "eval", "watch", "rsync", "node", "nodejs", "perl", "env",
        "flock", "script", "uv", "uvx", "fd", "fdfind", "su", "tar",
    }
)


def _name(word: str, win: bool) -> str:
    """The command name of a word: last path part, lower case (macOS and Windows file
    systems ignore case), no .exe on Windows, rm for Homebrew's grm (GNU)."""
    n: str = word.rsplit("/", 1)[-1].lower()
    if win:
        n = n.rsplit("\\", 1)[-1]
        n = n[:-4] if n.endswith(".exe") else n
    return n[1:] if n[:1] == "g" and n[1:] in GNU else n


def _long(word: str, longs: tuple[str, ...]) -> bool:
    """`word` is one of `longs` or a prefix git / GNU take for it (--outp)."""
    name: str = word.split("=", 1)[0]
    return len(name) > 2 and any(lg.startswith(name) for lg in longs)


def _argv(words: list[str], win: bool) -> list[str]:
    """The words from the command word on: assignments, reserved words and wrappers
    (env, sudo, xargs, ... with their options) skipped; [] if there is none."""
    return _unwrap(words, win)[0]


def _unwrap(words: list[str], win: bool) -> tuple[list[str], bool, bool]:
    """(_argv, a wrapper was skipped, an option missing from its WRAPPERS table was
    skipped: it may take the next word as its value)."""
    i, name = _command_word(words, 0, win)
    wrapped: bool = bool(name)
    unsure: bool = False
    while name:
        if name == "command" and words[i + 1:i + 2] in (["-v"], ["-V"]):
            return [], wrapped, unsure  # only looks the name up
        i, sure = _past_options(name, words, i + 1)
        unsure = unsure or not sure
        i, name = _command_word(words, i + (name in WITH_FILE), win)
    return words[i:], wrapped, unsure


def _command_word(words: list[str], i: int, win: bool) -> tuple[int, str]:
    """(where the next command word stands from `i` on, past assignments and reserved
    words; its name when it is a wrapper, else "")."""
    while i < len(words):
        name: str = _name(words[i], win)
        if not constants.ASSIGN.match(words[i]) and name not in hook.constants.RESERVED:
            return i, name if name in hook.constants.WRAPPERS else ""
        i += 1
    return i, ""


def _past_options(name: str, words: list[str], i: int) -> tuple[int, bool]:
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


class _LineValues:
    """The command lines that the wrappers of a command take as the value of an option,
    collected along the chain that _unwrap walks."""

    def __init__(self, words: list[str]) -> None:
        """`words`: those of the whole command."""
        self.words: list[str] = words
        self.at: int = 0
        self.lines: list[str] = []
        self.odd: bool = False  # env splits and substitutes a value itself: F5

    def _take(self, name: str) -> bool:
        """Takes the option here with its command line; False when it has none."""
        if name not in LINE_OPTS:
            return False
        nxt: list[str] = self.words[self.at + 1:self.at + 2]
        val, used = _line_opt(self.words[self.at], nxt, *LINE_OPTS[name])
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


def _wrapper_lines(words: list[str], win: bool) -> tuple[list[str], bool]:
    """DB-166: (the values wrappers run as a command line, along the chain _unwrap
    walks: env -S / --split-string, flock -c / --command (before or right after its
    file), script -c / --command (util-linux; also among options after its file);
    an env -S value holds \\ or $, which env splits and substitutes itself: F5)."""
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
# what an absolute path starts with on Windows, see _absolute
WIN_ABSOLUTE: re.Pattern[str] = re.compile(r"[/\\]|[A-Za-z]:[/\\]")


def _absolute(path: str) -> bool:
    """A path of a shell command that names the same file from every folder. On Windows
    os.path.isabs is not enough: from Python 3.13 on it says no to /tmp/x, which is
    absolute in Git Bash."""
    if hook.constants.WINDOWS:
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
                cwd = _git_folder(cwd, args[i + 1])
            i += 1
        i += 1
    return vals, args[i:], "" if away else cwd


def _git_folder(cwd: str, to: str) -> str:
    """The folder that git -C `to` leads to from `cwd`; "" when it is not known."""
    to = hook.base._drive(os.path.expanduser(to))
    if hook.constants.SHELL_WORD.search(to) or not (cwd or _absolute(to)):
        return ""
    return os.path.join(cwd, to)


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


def _text_only(argv: list[str], win: bool) -> bool:
    """The command only shows or writes text, or there is none."""
    if not argv:
        return True
    if _name(argv[0], win) == "git":
        vals, rest, _ = _git_split(argv[1:])
        return not vals and rest[:1] != [] and rest[0] in GIT_TEXT
    return _name(argv[0], win) in hook.constants.TEXT_ONLY


def _is_py(name: str, win: bool) -> bool:
    """The command name is Python's; on Windows also its launcher py."""
    return bool(hook.constants.PY.fullmatch(name)) or (win and name == "py")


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
        n in hook.constants.SHELLS or _is_py(n, win) for n in names[1:]
    )


# ---- Python code in a line ----------------------------------------------------------

# Python's options (3.9-3.15): a cluster of short ones without a value (digits, "." and
# "-" for the Windows launcher's py -3 / -3.11 / -3-64), then maybe one that takes the
# rest; the long ones without and with a value
PY_SHORT: re.Pattern[str] = re.compile(
    r"-[bBdEhiIOPqRsSuvVx?0-9.-]*(?:([cmWX])(.*))?", re.S
)
PY_LONG: frozenset[str] = frozenset(
    {"--help", "--version", "--help-env", "--help-xoptions", "--help-all"}
)
PY_LONG_ARG: str = "--check-hash-based-pycs"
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


def _py_code(args: list[str]) -> list[str] | None:
    """The code that a Python given these arguments runs from its command line: the
    -c argument (also -Ic, -c'...'); [] for a script, -m, - (stdin, judged as a body)
    or none. The words after it are sys.argv, data (hunt finding 2: rk add "...
    rmtree ..." was denied). None where the reading is not certain: an option it does
    not know, a value that looks like an option (-W -c ...), - or --; the caller then
    searches every word, as 0.2.10 did (crit1 F1: a value could hide the -c)."""
    i: int = 0
    while i < len(args) and args[i][:1] == "-":
        kind, rest = _py_option(args[i])
        nxt: list[str] = args[i + 1:i + 2]
        if kind == "c":
            return [rest] if rest else nxt
        if kind == "m":
            return []
        if kind == "?" or (kind == "value" and nxt and nxt[0][:1] == "-"):
            return None
        i += 2 if kind == "value" else 1
    return []


def _py_option(a: str) -> tuple[str, str]:
    """(what the option word `a` of Python holds, the rest of the word): "c" or "m",
    code to run; "value", an option whose value is the next word; "", complete in
    itself; "?", nothing that is known for certain."""
    if a == PY_LONG_ARG:
        return "value", ""
    if a in PY_LONG or a.startswith(PY_LONG_ARG + "="):
        return "", ""
    short: re.Match[str] | None = PY_SHORT.fullmatch(a)
    if short is None or a == "-" or a[:2] == "--":
        return "?", ""
    letter, rest = short.groups("")
    if letter in ("W", "X"):  # takes a value: the rest of the word, else the next one
        return "" if rest else "value", rest
    return letter, rest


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
    delete nothing and reach no other name (_py_allowed). Not with an encoding line
    (PEP 263: a comment alone on line 1 or 2): Python then reads other text than ast
    does here."""
    tree: ast.AST | None = _py_tree(text)
    if tree is None or any(
        re.match(r"\s*#.*coding[:=]", ln) for ln in text.split("\n")[:2]
    ):
        return False
    return all(_py_allowed(n) for n in ast.walk(tree))


def _py_allowed(n: ast.AST) -> bool:
    """A piece of code that uses only PY_MODULES, PY_FROM and PY_ATTRS and no PY_REACH
    (an allowlist: what it does not know is not harmless)."""
    if isinstance(n, ast.Import):
        return all(a.name in PY_MODULES for a in n.names)
    if isinstance(n, ast.ImportFrom):
        return not n.level and n.module in PY_MODULES and all(
            a.name in PY_FROM for a in n.names
        )
    if isinstance(n, ast.Attribute):
        return n.attr in PY_ATTRS
    if isinstance(n, ast.Name):
        return n.id not in PY_REACH and n.id[:2] != "__"
    # a class pattern reads attributes by name
    return type(n).__name__ != "MatchClass"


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
        name: str = getattr(n.func, "attr", getattr(n.func, "id", ""))
        if name not in PY_CALLS:
            continue
        first: ast.expr = n.args[0]
        line: str | None = _py_string(first)
        if isinstance(first, (ast.List, ast.Tuple)):
            parts: list[str | None] = [_py_string(e) for e in first.elts]
            out.append(" ".join("x" if p is None else shlex.quote(p) for p in parts))
        elif line is not None and (
            name not in ("run", "call") or "subprocess" in text
        ):
            out.append(line)
    return out


def _py_string(e: ast.expr) -> str | None:
    """The literal string that `e` is; None when it is something else."""
    if isinstance(e, ast.Constant) and isinstance(e.value, str):
        return e.value
    return None
