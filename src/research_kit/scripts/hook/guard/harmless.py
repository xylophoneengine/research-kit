"""The lines that hold a delete word and still only show text or read: a heredoc that
is only text, and a line that only reads (for waste.sh).

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import ast
import os
import re
from collections.abc import Callable

from research_kit.scripts import hook
from research_kit.scripts.hook import guard

CAP: int = 2000  # above it the waste.sh read-only exception is not tried (deny)

# ---- constants: a heredoc that is only text -----------------------------------------

# a heredoc body is data when the line has only these (each by its bare name), sed -n
# that prints, rk ledger commands and Python code that is_harmless knows: none of them
# runs a file the line wrote (DB-291). Not sort, diff and rg: an option of theirs starts
# a program
SHOWS: frozenset[str] = hook.constants.TEXT_ONLY | {
    "egrep", "fgrep", "cut", "date", "uptime", "pwd", "sleep", "stat", "which",
}
GLOB_WORD: re.Pattern[str] = re.compile(r"[*?\[(]|^=")  # ... or matches; zsh: =rk
# What sets a variable, or gives a word that its text does not show: ${x:=a}, ${x@P},
# zsh's ${(e)x} (any ${ } but ${x}, ${x:-a}, ${x%a} and ${x#a}), $(( )), $[ ], $_ (the
# last word of the command before) and a $'\x2d' escape. No line with one is harmless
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
# ls-files, a filter's clean on status); `rk set --commit` does too (is_harmless)
RK_GIT: frozenset[str] = frozenset({"close", "doctor", "land", "staged", "trail"})
# more rk commands that start no program; not handoff (it starts rk and git), run,
# teardown and ui
RK_NOTES: frozenset[str] = frozenset({
    "brief", "guide", "note", "pin", "render", "reopen", "story", "task-brief", "trace",
})

# ---- a heredoc that is only text ----------------------------------------------------


def writes(cmds: list[guard.shell.Cmd], win: bool, cwd: str) -> tuple[bool, bool]:
    """(whether a file that the line writes may be a program it calls, whether all its
    files are .md files outside .git, which no git config names as a program). Links
    are followed, of a file, its folders and a called program. A Python shows no
    file: a string in its code that names a called program counts, and its line never
    writes notes alone. A word the shell still changes is no note."""
    calls: set[str] = _called(cmds, win)
    at: list[str] = guard.effects.run_folders(cmds, cwd)
    own: bool = _printf_runs(cmds)
    notes: bool = True
    for c in cmds:
        for f in guard.effects.written_files(c, win):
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
        if guard.effects.runs_py(c, win):
            notes = False
            own = own or any(_py_names(b, calls) for b in c.bodies)
    return own, notes


def _called(cmds: list[guard.shell.Cmd], win: bool) -> set[str]:
    """The names of the programs that the commands call, and of the files these lead
    to."""
    import shutil

    calls: set[str] = set()
    for word in {c.argv[0] for c in cmds if c.argv}:  # each looked up once
        at_path: str = os.path.realpath(shutil.which(word) or word)
        calls |= {
            guard.shell.command_name(word, win), os.path.basename(at_path).lower()
        }
    return calls


def _printf_runs(cmds: list[guard.shell.Cmd]) -> bool:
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
    if "" in at and not guard.shell.is_absolute(f):
        return []
    return [os.path.realpath(os.path.join(d, hook.base.drive(f))) for d in at]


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
    tree: ast.AST | None = guard.pycode.tree_of(text)
    return tree is not None and any(
        os.path.basename(os.fsdecode(n.value)).lower() in calls
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes))
    )


def is_harmless(c: guard.shell.Cmd, notes: bool) -> bool:
    """`c` runs nothing that its line wrote or that a heredoc holds: SHOWS, a printing
    sed -n, what HARMLESS allows, or an isolated Python. When the line writes `notes`
    alone (writes) also what starts git. No assignment, wrapper or path before the
    command word. Limit: a file that the line writes into Python's own folders (a .pth
    in site-packages) is loaded by the next Python of the line, -I or not, rk too."""
    w: list[str] = c.words
    if not w:  # `> f` alone runs nothing; a heredoc alone is not judged here
        return not c.bodies
    if w != c.argv:
        return False
    if w[0] in HARMLESS:
        return HARMLESS[w[0]](w, notes)
    if w[0] == "sed":
        return guard.team.only_reads(w)
    return w[0] in SHOWS or _harmless_python(c)


def _harmless_python(c: guard.shell.Cmd) -> bool:
    """A Python (-I: no module from the folder) whose only input is one heredoc of
    harmless code (not `reads`: zsh feeds a pipe and a heredoc both to it)."""
    return (
        bool(hook.constants.PY.fullmatch(c.words[0]))
        and c.words[1:] in (["-I"], ["-I", "-"])
        and not c.reads
        and len(c.bodies) == 1
        and isinstance(c.bodies[0], guard.lexer.Raw)
        and guard.pycode.is_harmless(c.bodies[0])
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
    --output=<file>, which writes one that writes does not see."""
    return notes and guard.shell.text_only(w, False) and not any(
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


def waste_read_only(cmd: str) -> bool:
    """DB-159: `cmd` is one plain line of at most CAP characters (no newline,
    heredoc, $( ), backtick, $'', ${ } but ${name}, process substitution) whose every
    simple command only_reads, with no redirection that writes but >/dev/null (also 2>,
    &>) and >&1, >&2 (also 2>&1). No expansion may be left, unless every command
    word is a READERS name as typed (DB-167: none of their options runs or writes,
    so $name, a glob or a brace in their words is harmless; for rg or diff a
    variable could become --pre=...), and every $ is a plain one (plain_vars: no
    $[ ] or other form that evaluates a value, whose subscript runs $( )); {
    and } of a group are no command."""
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
        top, subs = guard.lexer.Lexer(line, False, [0]).run()
        toks: list[tuple[bool, str]] = guard.shell.tokens(top)
    except guard.lexer.Unreadable:
        return False
    if _redirects(toks):
        return False
    cmds: list[list[str]] = [
        c.words[1:] if c.words[:1] == ["{"] else c.words
        for pipe in guard.shell.pipelines(toks, []) for c in pipe
    ]
    cmds = [w for w in cmds if w not in ([], ["}"])]
    plain: bool = all(
        w[0] in hook.constants.READERS for w in cmds
    ) and guard.team.plain_vars(cmd)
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
    """DB-316: the words `w` of a simple command of `cmd` only read
    (guard.team.only_reads); so does rk run [-C <dir>] -- <words> when those do, and a
    plain sh -c '<line>' (also bash; no other option or word) when waste_read_only says
    so of the line. Not when the inner shell may read the line otherwise than it stands
    here: with \\$ (in "..." the outer shell drops the \\, shlex keeps it), an
    unprintable character in `cmd` (tokens shows guard.lexer.HIDE's as separators), or
    &> and $' for sh, which may be dash: there a command follows the &, and \\' ends the
    quote."""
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
            and waste_read_only(w[2])
        )
    return guard.team.only_reads(w)
