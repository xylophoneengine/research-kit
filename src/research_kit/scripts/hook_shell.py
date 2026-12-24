"""A shell line, read as the shell reads it.

Words, commands, wrappers and the Python code in a line. Nothing is judged here.
A part of the hooks: hook.py lists all of them.
"""

from __future__ import annotations

import ast
import os
import re
import shlex
import warnings

from research_kit.scripts import hook_base as base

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
PY: re.Pattern[str] = re.compile(r"python[0-9.]*")
DELETERS: frozenset[str] = frozenset({"rm", "rmdir", "unlink", "rimraf", "srm"})
# npx / bunx / pnpx, and npm / pnpm / yarn / bun exec|dlx|x: a rimraf word deletes
PKG_RUN: frozenset[str] = frozenset({"npx", "bunx", "pnpx"})
PKG_EXEC: frozenset[str] = frozenset({"npm", "pnpm", "yarn", "bun"})
SHELLS: frozenset[str] = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
# a pipeline into one of these runs what the commands before it print
# (fish only as the command itself: a pod named fish must not hide the sh behind it)
RUNNERS: frozenset[str] = SHELLS | {
    "eval", "fish", "parallel", "source", "ssh", "xargs", ".",
}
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
    "noglob": frozenset(),  # zsh, as nocorrect
    "nocorrect": frozenset(),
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
# tools that run another command, <tool> <verb> <command>, each with its verbs
RUN_VERBS: dict[str, frozenset[str]] = {
    "poetry": frozenset({"run"}), "pipenv": frozenset({"run"}),
    "pdm": frozenset({"run"}), "hatch": frozenset({"run"}),
    "pixi": frozenset({"run"}), "conda": frozenset({"run"}),
    "mamba": frozenset({"run"}), "micromamba": frozenset({"run"}),
    "mise": frozenset({"exec", "x"}),
}
# the GNU tools that Homebrew installs with a g before the name (grm, gcp): see _name
GNU: frozenset[str] = frozenset({
    "awk", "cp", "dd", "env", "find", "install", "ln", "mv", "nice", "nohup", "rm",
    "rmdir", "sed", "sort", "stdbuf", "tar", "tee", "timeout", "truncate", "unlink",
    "xargs",
})
# a heredoc body is data when every command of the line only shows or writes text
TEXT_ONLY: frozenset[str] = frozenset({
    "cat", "tee", "echo", "printf", "true", ":", "cd", "mkdir", "ls", "wc", "head",
    "tail", "grep",
})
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
# a word the shell still changes ($v, $( ), {a,b}, ~): its text names no path
SHELL_WORD: re.Pattern[str] = re.compile(rf"[$`{{{SUB}]|^~")
# what a line may write to without making or changing a file; /dev/../x is one
DEVICE: re.Pattern[str] = re.compile(r"/dev/(?:null|stdout|stderr|tty|fd/\d+)")
# what an absolute path starts with on Windows, see _absolute
WIN_ABSOLUTE: re.Pattern[str] = re.compile(r"[/\\]|[A-Za-z]:[/\\]")
# see _net: the words _simple judges as a command word (python and shells are judged
# anywhere in argv already)
NET: frozenset[str] = DELETERS | PKG_RUN | PKG_EXEC | frozenset(RUN_VERBS) | {
    "git", "find", "ssh", "eval", "watch", "rsync", "node", "nodejs", "perl", "env",
    "flock", "script", "uv", "uvx", "fd", "fdfind", "su", "tar",
}
NEST: int = 40  # $( ) / quote levels inside one pass (Python's stack)
MAX_CMD: int = 100_000  # longer: not parsed (shlex is quadratic in one long word)
WORK: int = 4 * MAX_CMD  # characters scanned over all levels of one command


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
    (DOC<n>). Quoted ; & | ( ) < > are hidden (HIDE): a word of them is no operator.
    `dash`: as dash reads it, which is sh on Debian and Ubuntu: &> is a & and a >, $'
    is a $ and a plain quote."""

    def __init__(self, text: str, ps: bool, work: list[int],
                 skels: list[str] | None = None, docs: list[str] | None = None,
                 dash: bool = False) -> None:
        self.s: str = text
        self.ps: bool = ps
        self.dash: bool = dash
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
            elif two == "$'" and not (self.ps or self.dash):  # ANSI-C quoting:
                j = i + 2  # escapes kept literally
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
                out.append("& " if self.dash and two == "&>" else c)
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
            "".join(buf), self.ps, self.work, self.skels, self.docs, self.dash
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
    systems ignore case), no .exe on Windows, rm for Homebrew's grm (GNU)."""
    n: str = word.rsplit("/", 1)[-1].lower()
    if win:
        n = n.rsplit("\\", 1)[-1]
        n = n[:-4] if n.endswith(".exe") else n
    return n[1:] if n[:1] == "g" and n[1:] in GNU else n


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
    if base.WINDOWS:
        return WIN_ABSOLUTE.match(path) is not None
    return os.path.isabs(path)


def _drive(path: str) -> str:
    """On Windows C:/a for the /c/a of Git Bash: Python would join it to C:\\c\\a."""
    if base.WINDOWS and re.match(r"/[A-Za-z](?:/|\Z)", path):
        return f"{path[1].upper()}:/{path[3:]}"
    return path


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
                to: str = _drive(os.path.expanduser(args[i + 1]))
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


def _long(word: str, longs: tuple[str, ...]) -> bool:
    """`word` is one of `longs` or a prefix git / GNU take for it (--outp)."""
    name: str = word.split("=", 1)[0]
    return len(name) > 2 and any(lg.startswith(name) for lg in longs)
