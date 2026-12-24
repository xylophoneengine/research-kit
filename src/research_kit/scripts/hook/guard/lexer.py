"""A shell line, letter by letter, as bash reads it.

`_Lexer` makes one quote-aware pass (heredoc bodies, $( ) / backtick / <( ) bodies,
$'..', ${..}, comments; a newline is ";"). Nothing is judged here. A part of the hooks:
__init__.py lists all of them.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from typing import NamedTuple

from research_kit.scripts import hook

HIDE: dict[int, int] = {
    ord(c): 0xE000 + ord(c) for c in hook.constants.SEPS
}  # quoted: a word char
SHOW: dict[int, int] = {v: k for k, v in HIDE.items()}
DOC: str = "\ue101"  # DOC<n>: the redirection target of heredoc n
NEST: int = 40  # $( ) / quote levels inside one pass (Python's stack)
NO_END: str = "here-document without its end line"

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
