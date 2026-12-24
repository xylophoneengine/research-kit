"""The Python code in a shell line: where it stands, and whether it can do no harm.

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import ast
import re
import shlex
import warnings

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
