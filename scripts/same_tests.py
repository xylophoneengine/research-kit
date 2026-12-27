#!/usr/bin/env python3
"""Proof that no test got weaker (D-700): the test files of an old commit against
those of the tree this file stands in (uncommitted changes count).

Run: python3 -I scripts/same_tests.py <old commit>
One line per finding; exit 0 (none), 1 (some). Lines starting `allowed:` are no
findings: changes a clean-up step may make, listed for the critic to read.

A test file is one named test_* or test-* or *.test.* under src/, adapters/, scripts/,
tests/; one that moved is held against the file of its name at the old place.
A scenario file is any other file in a folder `scenarios` there, but .md.
Found:
- a test file, a test or an assert that is gone, a test with other decorators; in an
  assert `module.` in front of a name and the way a module is named (rk_x,
  research_kit.scripts.x) may change, and is listed;
- a row (or a part of one) gone from a tuple, list, set or dict at the top of a Python
  test file, or the whole table; the order may change;
- a line gone from a test that is no Python file (but one that copies program files,
  a `cp` of them: it and the new ones are listed);
- a fixture or golden file (every other test file) with other bytes;
- a scenario file that is gone, or whose code changed (comments and line breaks do not
  count), with each changed line of its syntax tree;
- a name replaced on an rk module whose own file has no def, class or assignment of
  it (a name it only imports is a copy: replacing it changes nothing for the others);
- a replacement of a name that was on an rk module before and is gone, or whose
  module cannot be told any more;
- research_kit.scripts.<x> without a file x.py;
- an rk_<module> name, once rk.py has no `_load_sibling` any more;
- a module's bare name held against sys.modules; a write to
  sys.modules["research_kit.scripts..."] outside test_stand_in.py;
- a class of a test file with other bases or decorators;
- a test that reads the text of a module which has new files (named after it, or
  with a name that left it) that the test does not name.
What the old commit shows against itself is left out.
Not found: other changes of a test's code (set-up, a table or an expected value kept
in a variable of the test, an early return); read the test diff for those.
Both sides are read as same_rk.flat_copy gives them: ledger/store.py is ledger_store.py.
"""

from __future__ import annotations

import ast
import collections
import copy
import importlib.util
import re
import shutil
import sys
import tempfile
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import NamedTuple


def _load_same_rk() -> ModuleType:
    """same_rk.py next to this file (python3 -I has no script folder on sys.path)."""
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        "same_rk", Path(__file__).resolve().with_name("same_rk.py")
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["same_rk"] = mod
    spec.loader.exec_module(mod)
    return mod


same_rk: ModuleType = _load_same_rk()
TOPS: tuple[str, ...] = same_rk.TOPS
LINES: tuple[str, ...] = (".sh", ".mjs", ".ts", ".tsx", ".js")
Function = (ast.FunctionDef, ast.AsyncFunctionDef)


def test_files(tree: Path) -> dict[str, Path]:
    """The test files of `tree` by their path below it."""
    out: dict[str, Path] = {}
    for top in TOPS:
        for p in (tree / top).rglob("*"):
            if "node_modules" in p.parts or "__pycache__" in p.parts or not p.is_file():
                continue
            if p.name.startswith(("test_", "test-")) or ".test." in p.name:
                out[p.relative_to(tree).as_posix()] = p
    return out


def scenario_files(tree: Path) -> dict[str, Path]:
    """The scenarios, their runner and fixtures, each by its path below the folder
    `scenarios`, since that folder has moved (T-678)."""
    tests: set[Path] = set(test_files(tree).values())
    return {
        p.relative_to(folder).as_posix(): p
        for top in TOPS for folder in (tree / top).rglob("scenarios")
        for p in folder.rglob("*")
        if p.is_file() and p.suffix != ".md" and p not in tests
        and not {"node_modules", "__pycache__"} & set(p.parts)
    }


# ---- the rk modules ---------------------------------------------------------------


def script_names(node: ast.AST) -> set[str]:
    """The stems a piece of code names: "x.py", research_kit.scripts.x, an import."""
    out: set[str] = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            if n.value.endswith(".py"):
                out.add(Path(n.value).stem)
            out.update(re.findall(r"research_kit\.scripts\.(\w+)", n.value))
        if isinstance(n, ast.ImportFrom) and n.module == "research_kit.scripts":
            out.update(a.name for a in n.names)
        if isinstance(n, ast.ImportFrom) and (n.module or "").startswith(
            "research_kit.scripts."
        ):
            out.add((n.module or "").rsplit(".", 1)[1])
    return out


class Program(NamedTuple):
    """What one side's program files define and load."""

    stems: set[str]
    aliases: dict[str, str]  # a name a module goes by -> its stem
    names: dict[str, set[str]]  # stem -> what its file defines
    loads: dict[tuple[str, str], set[str]]  # (stem, function) -> the modules it loads
    loader_names: dict[str, str]  # "rk_index" -> "rkindex"


def program(tree: Path, aliases: dict[str, str]) -> Program:
    """`tree`'s program, with the loader names it writes itself."""
    names: dict[str, set[str]] = {}
    loads: dict[tuple[str, str], set[str]] = {}
    loader_names: dict[str, str] = {}
    files: list[Path] = same_rk.program_files(tree)
    stems: set[str] = {p.stem for p in files}
    for path in files:
        source: str = path.read_text(encoding="utf-8")
        loader_names.update(re.findall(r'"(rk_\w+)",\s*"(\w+)\.py"', source))
        parsed: ast.Module = ast.parse(source)
        names[path.stem] = same_rk.defined(parsed)
        for n in ast.walk(parsed):
            if isinstance(n, Function):
                loads[(path.stem, n.name)] = script_names(n) & stems
    return Program(stems, aliases, names, loads, loader_names)


# ---- one test file ----------------------------------------------------------------


class Site(NamedTuple):
    """A place where a test puts something else in a name."""

    name: str  # "?" when it cannot be told
    modules: frozenset[str]  # rk modules the target may be; empty: none that is known
    line: int
    other: bool = False  # the target is surely no rk module: a stand-in, a library


class TestFile:
    """One Python test file as a tree, with what each name in it is bound to."""

    def __init__(self, source: str, prog: Program) -> None:
        """Reads `source`; `prog`: the program the test runs against."""
        self.prog: Program = prog
        self.tree: ast.Module = ast.parse(source)
        self.functions: dict[str, ast.AST] = {
            n.name: n for n in ast.walk(self.tree) if isinstance(n, Function)
        }
        # scope (a function, or the module) -> name -> what is assigned to it there
        self.bound: dict[int, dict[str, list[ast.expr]]] = {}
        self.parent: dict[int, ast.AST] = {}
        for scope in (self.tree, *(
            n for n in ast.walk(self.tree) if isinstance(n, Function)
        )):
            table: dict[str, list[ast.expr]] = self.bound.setdefault(id(scope), {})
            for n in same_rk.own(scope):
                self.parent[id(n)] = scope
                if isinstance(n, ast.For) and isinstance(n.target, ast.Name):
                    table.setdefault(n.target.id, []).append(n.iter)
                if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                    targets: list[ast.expr] = (
                        n.targets if isinstance(n, ast.Assign) else [n.target]
                    )
                    for t in targets:
                        if isinstance(t, ast.Name):
                            table.setdefault(t.id, []).append(n.value)
                if isinstance(n, ast.Import) or (
                    isinstance(n, ast.ImportFrom)
                    and n.module == "research_kit.scripts"
                ):
                    for a in n.names:
                        table.setdefault(a.asname or a.name, []).append(
                            ast.Constant(value=f"{a.name}.py")
                        )
        self.shared: dict[str, set[str]] = {}  # module names of all test files
        # names of libraries: `import x`, `from x import y`, x no rk module
        self.libraries: set[str] = {
            a.asname or a.name.split(".")[0]
            for n in ast.walk(self.tree) if isinstance(n, (ast.Import, ast.ImportFrom))
            and not (getattr(n, "module", None) or "").startswith("research_kit")
            for a in n.names if a.name not in prog.stems
        }

    def is_other(self, expr: ast.expr, scope: ast.AST) -> bool:
        """`expr` is surely no rk module: a library's, or a stand-in made here."""
        root: ast.expr = expr
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return False
        if root.id in self.libraries:
            return True
        made: list[ast.expr] = self.values(root.id, scope)
        return bool(made) and all(
            isinstance(v, ast.Call)
            and ast.unparse(v.func).endswith(("ModuleType", "SimpleNamespace"))
            for v in made
        )

    def values(self, name: str, scope: ast.AST) -> list[ast.expr]:
        """What `name` is assigned in the nearest scope around `scope` that does."""
        while True:
            found: list[ast.expr] = self.bound[id(scope)].get(name, [])
            if found or scope is self.tree:
                return found
            scope = self.parent[id(scope)]

    def modules(
        self, expr: ast.expr, scope: ast.AST, depth: int = 0
    ) -> set[str]:
        """The rk modules `expr` may be; empty when it is none, or cannot be told."""
        stems: set[str] = self.prog.stems
        if depth > 6:
            return set()
        if isinstance(expr, ast.Constant):  # an import, as noted above
            return {Path(str(expr.value)).stem} & stems
        if isinstance(expr, ast.Name):
            return set().union(*(
                self.modules(v, scope, depth + 1)
                for v in self.values(expr.id, scope)
            ))
        if isinstance(expr, ast.Attribute):
            if expr.attr in self.prog.aliases:
                return {self.prog.aliases[expr.attr]} & stems
            return self.shared.get(expr.attr, set())
        if not isinstance(expr, ast.Call):
            return set()
        return self.called_modules(expr, scope, depth)

    def called_modules(
        self, expr: ast.Call, scope: ast.AST, depth: int
    ) -> set[str]:
        """`modules` of what a call gives back."""
        stems: set[str] = self.prog.stems
        func: ast.expr = expr.func
        called: str = (
            func.attr if isinstance(func, ast.Attribute)
            else func.id if isinstance(func, ast.Name) else ""
        )
        if called in ("ModuleType", "SimpleNamespace"):
            return set()  # a stand-in
        args: list[ast.expr] = [*expr.args, *(k.value for k in expr.keywords)]
        args += [
            v for a in args if isinstance(a, ast.Name)
            for v in self.values(a.id, scope)
        ]
        named: set[str] = set().union(*(script_names(a) for a in args))
        if named:
            return named & stems
        if called in ("module_from_spec", "import_module"):
            return set().union(*(self.modules(a, scope, depth + 1) for a in args))
        if isinstance(func, ast.Name) and called in self.functions:
            return self.returned_modules(self.functions[called], depth)
        if isinstance(func, ast.Attribute):
            return set().union(*(
                self.prog.loads.get((m, called), set())
                for m in self.modules(func.value, scope, depth + 1)
            ))
        return set()

    def returned_modules(self, f: ast.AST, depth: int) -> set[str]:
        """What a function of this file names or returns that is an rk module."""
        out: set[str] = script_names(f) & self.prog.stems
        for n in same_rk.own(f):
            if isinstance(n, ast.Return) and n.value is not None:
                out |= self.modules(n.value, f, depth + 1)
        return out

    def module_names(self) -> dict[str, set[str]]:
        """Each name of this file that is an rk module somewhere in it."""
        out: dict[str, set[str]] = {}
        for scope in (self.tree, *self.functions.values()):
            for name, values in self.bound[id(scope)].items():
                for v in values:
                    out.setdefault(name, set()).update(self.modules(v, scope))
        return {k: v for k, v in out.items() if v}

    def keyword_calls(self, function: str) -> set[str]:
        """The keywords `function` is called with in this file."""
        return {
            k.arg for n in ast.walk(self.tree) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name) and n.func.id == function
            for k in n.keywords if k.arg
        }

    def sites(self) -> list[Site]:
        """Every place that stores to an attribute, patches or calls setattr."""
        out: list[Site] = []
        for scope in (self.tree, *self.functions.values()):
            for n in same_rk.own(scope):
                if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store):
                    out.append(Site(
                        n.attr, frozenset(self.modules(n.value, scope)), n.lineno,
                        self.is_other(n.value, scope),
                    ))
                if isinstance(n, ast.Call) and n.args:
                    out += self.call_sites(n, scope)
        return out

    def call_sites(self, n: ast.Call, scope: ast.AST) -> list[Site]:
        """The places of one call: patch("module.name"), setattr, patch.object."""
        out: list[Site] = []
        func: str = ast.unparse(n.func)
        if func.endswith("patch") and isinstance(n.args[0], ast.Constant):
            m: re.Match[str] | None = re.fullmatch(
                r"research_kit\.scripts\.(\w+)\.(\w+)", str(n.args[0].value)
            )
            if m:
                out.append(Site(m[2], frozenset({m[1]}), n.lineno))
        if func != "setattr" and not func.endswith("patch.object"):
            return out
        if len(n.args) < 2:
            return out
        target: frozenset[str] = frozenset(self.modules(n.args[0], scope))
        which: ast.expr = n.args[1]
        if isinstance(which, ast.Constant):
            out.append(Site(
                str(which.value), target, n.lineno,
                self.is_other(n.args[0], scope),
            ))
            return out
        # a helper setattr(module, k, v) over its **values
        names: set[str] = set()
        if isinstance(scope, Function) and scope.args.kwarg is not None:
            names = self.keyword_calls(scope.name)
        return out + [Site(x, target, n.lineno) for x in names or {"?"}]

    def tests(self) -> tuple[collections.Counter[str], dict[str, list[str]]]:
        """The tests by name, and their decorators."""
        found: collections.Counter[str] = collections.Counter()
        decorated: dict[str, list[str]] = {}
        for name, node in self.named_functions():
            if node.name.startswith("test_"):
                found[name] += 1
                decorated[name] = [ast.unparse(d) for d in node.decorator_list]
        return found, decorated

    def named_functions(self) -> list[tuple[str, ast.FunctionDef]]:
        """Functions at module level and methods of classes there, with their name."""
        out: list[tuple[str, ast.FunctionDef]] = []
        for n in self.tree.body:
            if isinstance(n, ast.FunctionDef):
                out.append((n.name, n))
            if isinstance(n, ast.ClassDef):
                out += [
                    (f"{n.name}.{m.name}", m) for m in n.body
                    if isinstance(m, ast.FunctionDef)
                ]
        return out

    def classes(self, modules: set[str]) -> dict[str, str]:
        """Each class at module level: its decorators and bases."""
        out: dict[str, str] = {}
        for n in self.tree.body:
            if isinstance(n, ast.ClassDef):
                head: ast.ClassDef = copy.copy(n)
                head.body = [ast.Pass()]
                text: str = same_rk.normal(head, modules)
                out[n.name] = " ".join(text.rsplit("\n", 1)[0].split())
        return out

    def file_names(self, expr: ast.expr, scope: ast.AST, depth: int = 0) -> set[str]:
        """The stems of the program files the path `expr` may be."""
        if depth > 6:
            return set()

        def of(e: ast.expr) -> set[str]:
            """The same one level deeper."""
            return self.file_names(e, scope, depth + 1)

        if isinstance(expr, ast.Constant):
            return self.named_file(str(expr.value))
        if isinstance(expr, ast.Name):
            return set().union(*(of(v) for v in self.values(expr.id, scope)))
        if isinstance(expr, ast.BinOp):
            return of(expr.right)
        if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
            return set().union(*(of(e) for e in expr.elts))
        if isinstance(expr, ast.Attribute):  # L.__file__, th.RK_PY
            if expr.attr == "__file__":
                return self.modules(expr.value, scope)
            return set().union(*(of(v) for v in self.values(expr.attr, scope)))
        if not isinstance(expr, ast.Call):
            return set()
        return set().union(*(of(e) for e in self.path_parts(expr)))

    @staticmethod
    def path_parts(expr: ast.Call) -> list[ast.expr]:
        """What a call that makes a path takes the file name from."""
        func: ast.expr = expr.func
        if isinstance(func, ast.Attribute) and func.attr not in ("with_name", "join"):
            if not expr.args:
                return [func.value]  # RK_PY.resolve()
        return expr.args[-1:]

    def named_file(self, value: str) -> set[str]:
        """The stem of the program file a path string names, or nothing."""
        if not value.endswith(".py"):
            return set()
        return {Path(value).stem} & self.prog.stems

    def reads(self) -> list[tuple[int, set[str], set[str]]]:
        """(line, stems it reads, stems it names) of each place that reads the text
        of a program file."""
        out: list[tuple[int, set[str], set[str]]] = []
        for scope in (self.tree, *self.functions.values()):
            for n in same_rk.own(scope):
                if not isinstance(n, ast.Call):
                    continue
                path: ast.expr | None = None
                if isinstance(n.func, ast.Attribute) and n.func.attr in (
                    "read_text", "read_bytes"
                ):
                    path = n.func.value
                elif ast.unparse(n.func) == "open" and n.args:
                    path = n.args[0]
                read: set[str] = self.file_names(path, scope) if path else set()
                if read:
                    named: set[str] = script_names(scope) if isinstance(
                        scope, Function
                    ) else script_names(self.tree)
                    out.append((n.lineno, read, read | named))
        return out

    def asserts(self, modules: set[str]) -> list[tuple[str, str, str]]:
        """(where, text as written, text without module names) of each assert, assert
        call and `raise AssertionError`."""
        within: dict[int, str] = {
            id(x): name
            for name, node in self.named_functions() for x in ast.walk(node)
        }
        out: list[tuple[str, str, str]] = []
        for n in ast.walk(self.tree):
            is_assert: bool = isinstance(n, ast.Assert) or (
                isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr.startswith("assert")
            ) or (
                isinstance(n, ast.Raise) and n.exc is not None
                and "AssertionError" in ast.unparse(n.exc)
            )
            if not is_assert:
                continue
            node: ast.AST = copy.deepcopy(n)
            for call in (x for x in ast.walk(node) if isinstance(x, ast.Call)):
                texts: list[ast.Constant] = [
                    a for a in call.args
                    if isinstance(a, ast.Constant) and isinstance(a.value, str)
                ]
                files: set[str] = {
                    str(a.value)[:-3] for a in texts if str(a.value).endswith(".py")
                }
                for a in texts:  # load("ui", "ui.py"): the loader's own name
                    if str(a.value) in files & self.prog.stems:
                        a.value = f"research_kit.scripts.{a.value}"
            for c in ast.walk(node):
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    # the old name of a module reads as the new one; a bare "x"
                    # is neither: it matches no module that is loaded
                    stem: str = self.prog.loader_names.get(c.value, "")
                    if c.value.startswith("rk_") and c.value[3:] in self.prog.stems:
                        stem = stem or c.value[3:]
                    if stem:
                        c.value = f"research_kit.scripts.{stem}"
            out.append((
                within.get(id(n), "<module>"), ast.unparse(n),
                same_rk.normal(node, modules),
            ))
        return out


# ---- the tables at the top of a test file -----------------------------------------


MAKERS: tuple[str, ...] = ("tuple", "list", "set", "frozenset", "sorted", "dict")
Text = Callable[[ast.AST], str]  # how a piece of code reads when it is compared


def cells(value: ast.expr, text: Text) -> list[tuple[str, ast.expr]] | None:
    """The rows of a table as it is written, each with its key ("" in a tuple, list or
    set), also inside `frozenset(...)` and in a sum of tables; None for no table."""
    if isinstance(value, ast.Dict):
        return [
            (text(k) if k else "**", v) for k, v in zip(value.keys, value.values)
        ]
    if isinstance(value, (ast.Tuple, ast.List, ast.Set)):
        return [("", v) for v in value.elts]
    if isinstance(value, ast.Call) and len(value.args) == 1 and not value.keywords:
        return cells(value.args[0], text) if text(value.func) in MAKERS else None
    if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
        sides: list[list[tuple[str, ast.expr]] | None] = [
            cells(x, text) for x in (value.left, value.right)
        ]
        if sides != [None, None]:  # `OTHER + [...]`: OTHER counts as one row
            return [
                row for x, side in zip((value.left, value.right), sides)
                for row in ([("", x)] if side is None else side)
            ]
    return None


def rows_gone(at: str, old: ast.expr, new: ast.expr, text: Text) -> list[str]:
    """The rows of `old` that `new` lacks, each with its place (`at` and below). The
    order does not count. Where a row was changed, the part of it that is gone."""
    was: list[tuple[str, ast.expr]] | None = cells(old, text)
    now: list[tuple[str, ast.expr]] | None = cells(new, text)
    if was is None or now is None:
        return [] if text(old) == text(new) else [f"{at}: {text(old)}"]
    lost, left = rows_without(was, now, text), rows_without(now, was, text)
    keyed: dict[str, ast.expr] = {key: v for _, key, v in left if key}
    out: list[str] = []
    for i, (n, key, v) in enumerate(lost):
        # the row it became: the one of its key, else, when as many are new as are
        # lost, the one in its place
        became: ast.expr | None = keyed.get(key)
        if not key and len(left) == len(lost):
            became = left[i][2]
        place: str = f"{at}[{key or n}]"
        if became is None:
            out.append(f"{place}: {text(v)}")
        else:
            out += rows_gone(place, v, became, text)
    return out


def rows_without(
    mine: list[tuple[str, ast.expr]], theirs: list[tuple[str, ast.expr]], text: Text
) -> list[tuple[int, str, ast.expr]]:
    """(number, key, row) of each row that `mine` has more often than `theirs`."""
    there: collections.Counter[tuple[str, str]] = collections.Counter(
        (key, text(v)) for key, v in theirs
    )
    out: list[tuple[int, str, ast.expr]] = []
    for n, (key, v) in enumerate(mine):
        row: tuple[str, str] = (key, text(v))
        if there[row]:
            there[row] -= 1
        else:
            out.append((n, key, v))
    return out


def table_changes(rel: str, a: TestFile, b: TestFile, modules: set[str]) -> list[str]:
    """What the tables at the top of `a` have lost in `b`: a row is a case that a test
    goes through, though no assert names it."""

    def text(node: ast.AST) -> str:
        """`node` without module names, on one line."""
        return " ".join(same_rk.normal(node, modules).split())

    def tables(f: TestFile) -> dict[str, ast.expr]:
        """The tables of a file by name; those of a name that is given several are the
        rows of one."""
        out: dict[str, ast.expr] = {}
        for name, values in f.bound[id(f.tree)].items():
            found: list[ast.expr] = [v for v in values if cells(v, text) is not None]
            if found:
                several: ast.List = ast.List(elts=found, ctx=ast.Load())
                out[name] = several if found[1:] else found[0]
        return out

    now: dict[str, ast.expr] = tables(b)
    out: list[str] = []
    for name, old in sorted(tables(a).items()):
        if name not in now:
            out.append(f"{rel}: {name}: table gone")
            continue
        out += [
            f"{rel}: row gone: {x[:200]}" for x in rows_gone(name, old, now[name], text)
        ]
    return out


# ---- the findings -----------------------------------------------------------------


COPIES: re.Pattern[str] = re.compile(r"\bcp\b.*(\.py\b|research_kit|\$RK\b)")


def lines_gone(old: str, new: str) -> list[str]:
    """The lines of `old` that `new` has less often, blanks at the ends aside."""
    left: collections.Counter[str] = collections.Counter(
        x.strip() for x in new.split("\n")
    )
    out: list[str] = []
    for line in (x.strip() for x in old.split("\n")):
        if not line:
            continue
        if left[line]:
            left[line] -= 1
        else:
            out.append(line)
    return out


def assert_changes(
    rel: str, a: TestFile, b: TestFile, modules: set[str]
) -> tuple[list[str], list[str]]:
    """The asserts of `a` that `b` lacks (findings), and those that only name a
    module otherwise (allowed, listed for the critic)."""
    old: list[tuple[str, str, str]] = a.asserts(modules)
    new: list[tuple[str, str, str]] = b.asserts(modules)
    kept: set[str] = set(b.tests()[0])
    was: set[str] = set(a.tests()[0])
    lost: collections.Counter[tuple[str, str]] = collections.Counter(
        (w, plain) for w, _, plain in old
    ) - collections.Counter((w, plain) for w, _, plain in new)
    found: list[str] = [
        f"{rel}: {where}: assert gone: {' '.join(text.split())[:150]}"
        for where, text in sorted(lost)  # not those of a test that is gone as a whole
        if where == "<module>" or where in kept or where not in was
    ]
    unwritten: collections.Counter[tuple[str, str]] = collections.Counter(
        (w, raw) for w, raw, _ in old
    ) - collections.Counter((w, raw) for w, raw, _ in new)
    fresh: list[tuple[str, str, str]] = list(new)
    for w, raw, _ in old:  # the new ones that stand as before are not candidates
        same: list[tuple[str, str, str]] = [x for x in fresh if x[:2] == (w, raw)]
        if same:
            fresh.remove(same[0])
    listed: list[str] = []
    for where, raw, plain in old:
        if not unwritten[(where, raw)] or (where, plain) in lost:
            continue
        unwritten[(where, raw)] -= 1
        now: str = next((r for w, r, p in fresh if (w, p) == (where, plain)), "")
        listed.append(
            f"allowed: {rel}: {where}: a module named otherwise in an assert: "
            f"{' '.join(raw.split())[:110]} -> {' '.join(now.split())[:110]}"
        )
    return found, listed


def shared_names(files: list[TestFile]) -> None:
    """A test file may use a module another one loaded (cx.hook_mod)."""
    shared: dict[str, set[str]] = {}
    for _ in range(3):  # a name of a name of a name
        for f in files:
            f.shared = shared
        for f in files:
            for name, mods in f.module_names().items():
                shared.setdefault(name, set()).update(mods)


def shell_reads(source: str, stems: set[str]) -> list[tuple[int, str]]:
    """(line, stem) where a shell test reads a program file's text."""
    files: dict[str, str] = {  # NAME=".../x.py"
        m[1]: m[2] for m in re.finditer(r"""(?m)^\s*(\w+)=.*?(\w+)\.py["']?$""", source)
        if m[2] in stems
    }
    out: list[tuple[int, str]] = []
    for n, line in enumerate(source.split("\n"), 1):
        for m in re.finditer(r"\b(?:grep|cat|sed|awk|wc|head|tail)\b([^|;&]*)", line):
            out += [(n, stem) for var, stem in files.items()
                    if re.search(rf"\$\{{?{var}\b", m[1])]
            out += [(n, x) for x in re.findall(r"/(\w+)\.py\b", m[1]) if x in stems]
    return out


def blind_names(source: str, stems: set[str], by_loader: bool) -> list[tuple[int, str]]:
    """(line, module) where a module's bare name is held against sys.modules, also in
    a program a test writes out: after the package imports it never is in there."""
    lines: list[str] = source.split("\n")
    watched: set[int] = {i for i, x in enumerate(lines) if "sys.modules" in x}
    used: set[str] = {w for i in watched for w in re.findall(r"\bin (\w+)\b", lines[i])}
    for word in used - {"sys"}:  # `n in names if n in sys.modules`: names' own line
        watched |= {
            i for i, x in enumerate(lines)
            if re.search(rf"\b{word}\b\s*(?::[^=]*)?=\s*[\(\[\{{]", x)
        }
    # a name the file itself registers is in there (rk.py loaded as "rk")
    own_names: set[str] = set(
        re.findall(r"""sys\.modules\[\s*["'](\w+)["']\s*\]\s*=(?!=)""", source)
    )
    out: list[tuple[int, str]] = []
    for i in sorted(watched):
        for m in re.finditer(r"""(["'])(\w+)\1""", lines[i]):
            name: str = m[2]
            if name not in stems - own_names or re.search(
                r"(sys\.modules\[|\.pop\()\s*$", lines[i][:m.start()]
            ) or re.match(r"\s+if\b", lines[i][m.end():]):  # 'ledger' if ... else
                continue
            good: list[str] = [f"research_kit.scripts.{name}"]
            good += [f"rk_{name}"] if by_loader else []
            if not any(g in lines[i] for g in good):
                out.append((i + 1, name))
    return out


STAND_IN: re.Pattern[str] = re.compile(
    r"""sys\.modules\[\s*f?["']research_kit\.scripts\.[^\]]*\]\s*=(?!=)"""
    r"""|(?:sys\.modules\.(?:update|setdefault)\(|(?:setitem|patch\.dict)\(\s*"""
    r"""(?:["'])?sys\.modules)[^)]*?research_kit\.scripts\."""
)


def shape(path: Path) -> str:
    """The code of a Python file, one value a line, so that each change is seen."""
    return ast.dump(ast.parse(path.read_text(encoding="utf-8")), indent=1)


def scenario_findings(old: Path, new: Path) -> list[str]:
    """The scenario files of `old` that `new` lacks or has with other content."""
    now: dict[str, Path] = scenario_files(new)
    out: list[str] = []
    for rel, path in sorted(scenario_files(old).items()):
        if rel not in now:
            out.append(f"scenarios/{rel}: the scenario file is gone")
        elif path.suffix == ".py":
            lines: str = same_rk.changed(shape(path), shape(now[rel]))
            if lines:
                out.append(f"scenarios/{rel}: the scenario file changed:{lines}")
        elif path.read_bytes() != now[rel].read_bytes():
            out.append(f"scenarios/{rel}: the fixture changed")
    return out


def pair_moved(was: dict[str, Path], now: dict[str, Path]) -> None:
    """Renames in `was` each file that moved, known by its name, to its new place."""
    for rel in [r for r in was if r not in now]:
        there: list[str] = [
            r for r in now if r not in was and Path(r).name == Path(rel).name
        ]
        if len(there) == 1:
            was[there[0]] = was.pop(rel)


def programs(
    old: Path, new: Path
) -> tuple[dict[str, str], tuple[Program, Program]]:
    """The names rk modules go by, and both sides' programs with the loader names of
    both."""
    aliases: dict[str, str] = same_rk.module_aliases([old, new])
    progs: tuple[Program, Program] = (program(old, aliases), program(new, aliases))
    loader_names: dict[str, str] = {**progs[0].loader_names, **progs[1].loader_names}
    return aliases, (
        progs[0]._replace(loader_names=loader_names),
        progs[1]._replace(loader_names=loader_names),
    )


def parse_tests(files: dict[str, Path], prog: Program) -> dict[str, TestFile]:
    """The Python test files, each knowing the module names of all of them."""
    out: dict[str, TestFile] = {
        rel: TestFile(path.read_text(encoding="utf-8"), prog)
        for rel, path in files.items() if rel.endswith(".py")
    }
    shared_names(list(out.values()))
    return out


def file_findings(
    was: dict[str, Path], now: dict[str, Path]
) -> tuple[list[str], list[str]]:
    """(found, listed) of what a whole file shows: gone, lines gone, a changed
    fixture."""
    out: list[str] = []
    listed: list[str] = []
    for rel, path in sorted(was.items()):
        if rel not in now:
            out.append(f"{rel}: the file is gone")
        elif rel.endswith(LINES):
            texts: tuple[str, str] = (
                path.read_text(encoding="utf-8"),
                now[rel].read_text(encoding="utf-8"),
            )
            for line in lines_gone(*texts):
                if COPIES.search(line):
                    listed.append(f"allowed: {rel}: copy line gone: {line[:150]}")
                else:
                    out.append(f"{rel}: line gone: {line[:150]}")
            listed += [
                f"allowed: {rel}: copy line new: {line[:150]}"
                for line in lines_gone(texts[1], texts[0]) if COPIES.search(line)
            ]
        elif not rel.endswith(".py") and path.read_bytes() != now[rel].read_bytes():
            out.append(f"{rel}: the fixture changed")
    return out, listed


def per_test_findings(
    before: dict[str, TestFile], after: dict[str, TestFile], aliases: dict[str, str]
) -> tuple[list[str], list[str]]:
    """(found, listed) of the tests, decorators, asserts and classes of each file
    that both sides have."""
    out: list[str] = []
    listed: list[str] = []
    for rel, a in sorted(before.items()):
        if rel not in after:
            continue
        b: TestFile = after[rel]
        (old_tests, old_dec), (new_tests, new_dec) = a.tests(), b.tests()
        out += [f"{rel}: test gone: {n}" for n in sorted(old_tests - new_tests)]
        out += [
            f"{rel}: {n}: other decorators: {old_dec[n]} -> {new_dec[n]}"
            for n in sorted(old_dec) if n in new_dec and old_dec[n] != new_dec[n]
        ]
        modules: set[str] = (
            set(aliases) | set(a.module_names()) | set(b.module_names())
        )
        gone_asserts, renamed = assert_changes(rel, a, b, modules)
        out += gone_asserts
        out += table_changes(rel, a, b, modules)
        listed += renamed
        heads: tuple[dict[str, str], ...] = (a.classes(modules), b.classes(modules))
        out += [
            f"{rel}: class {n}: other head: {heads[0][n]} -> {heads[1][n]}"
            for n in heads[0] if n in heads[1] and heads[0][n] != heads[1][n]
        ]
    return out, listed


def site_findings(
    before: dict[str, TestFile],
    after: dict[str, TestFile],
    progs: tuple[Program, Program],
) -> list[str]:
    """What is replaced by a test on an rk module and no longer reaches it."""
    out: list[str] = []
    for rel, b in sorted(after.items()):
        counts: list[collections.Counter[str]] = [
            collections.Counter(s.name for s in f.sites() if s.modules)
            if f is not None else collections.Counter()
            for f in (before.get(rel), b)
        ]
        out += [
            f"{rel}: `{name}` was replaced on an rk module {counts[0][name]} times, "
            f"now {counts[1][name]} (gone, or its module cannot be told)"
            for name in sorted(counts[0]) if counts[1][name] < counts[0][name]
        ]
        for s in sorted(b.sites(), key=lambda s: (s.line, s.name)):
            out += site_finding(rel, s, progs)
    return out


def site_finding(rel: str, s: Site, progs: tuple[Program, Program]) -> list[str]:
    """What is wrong with one replaced name, at most one line."""
    if not s.modules:
        homes: list[set[str]] = [
            {m for m, names in p.names.items() if s.name in names} for p in progs
        ]
        if not s.other and homes[0] and homes[0] != homes[1]:
            return [
                f"{rel}:{s.line}: sets `{s.name}` on a module that cannot be "
                f"told, and the name moved: {sorted(homes[0])} -> "
                f"{sorted(homes[1])}"
            ]
        return []
    on: str = "/".join(sorted(s.modules))
    if s.name == "?":
        return [f"{rel}:{s.line}: sets a name on {on} that cannot be told"]
    if not any(s.name in progs[1].names.get(m, ()) for m in s.modules):
        return [
            f"{rel}:{s.line}: sets `{s.name}` on {on}, whose file does not define it"
        ]
    return []


def read_findings(
    rel: str, source: str, after: dict[str, TestFile], stems: set[str],
    parts: dict[str, set[str]],
) -> list[str]:
    """Places that read a module's text without the new files it is now in."""
    if rel.endswith(".py"):
        seen: list[tuple[int, set[str], set[str]]] = after[rel].reads()
    else:
        every: set[str] = set(re.findall(r"(\w+)\.py\b", source))
        seen = [(n, {m}, every) for n, m in shell_reads(source, stems)]
    out: list[str] = []
    for line, read, named in seen:
        out += [
            f"{rel}:{line}: reads the text of {m}.py, not of its new parts: "
            + ", ".join(f"{x}.py" for x in sorted(parts[m] - named))
            for m in sorted(read) if parts.get(m, set()) - named
        ]
    return out


def name_findings(
    rel: str, source: str, new: Path, stems: set[str], by_loader: bool
) -> list[str]:
    """Module names in one file that no longer reach a module."""
    out: list[str] = [
        f"{rel}:{n}: `{x}` is held against sys.modules and is never in it"
        for n, x in blind_names(source, stems, by_loader)
    ]
    if not rel.endswith("test_stand_in.py"):
        out += [
            f"{rel}:{source.count(chr(10), 0, m.start()) + 1}: puts a stand-in "
            "into sys.modules only: who imports the module gets the real one"
            for m in STAND_IN.finditer(source)
        ]
    code: str = re.sub(r"(?m)^\s*#.*", "", source)  # without comment lines
    named: set[str] = set(re.findall(r"research_kit\.scripts\.(\w+)", code))
    for m in re.finditer(r"from research_kit\.scripts import ([\w, ]+)", code):
        named.update(x.split()[0] for x in m[1].split(",") if x.split())
    out += [
        f"{rel}: research_kit.scripts.{x} has no file"
        for x in sorted(named - stems)
        if not (new / same_rk.SCRIPTS / f"{x}.py").is_file()
    ]
    if by_loader:
        return out
    words: str = "|".join(sorted({*stems, "index"}))
    pattern: str = rf"""\brk_(?:{words})\b|["']rk_["']"""
    return out + [
        f"{rel}:{n}: an old module name: {line.strip()[:120]}"
        for n, line in enumerate(source.split("\n"), 1)
        if re.search(pattern, line)
    ]


def text_findings(
    new: Path, now: dict[str, Path], after: dict[str, TestFile],
    progs: tuple[Program, Program],
) -> list[str]:
    """`read_findings` and `name_findings` of every new test file."""
    rk_py: Path = new / same_rk.SCRIPTS / "rk.py"  # the old names are right with it
    by_loader: bool = "_load_sibling" in rk_py.read_text(encoding="utf-8")
    parts: dict[str, set[str]] = same_rk.new_parts(progs[0].names, progs[1].names)
    out: list[str] = []
    for rel, path in sorted(now.items()):
        if not rel.endswith((".py", *LINES)):
            continue
        source: str = path.read_text(encoding="utf-8")
        out += read_findings(rel, source, after, progs[1].stems, parts)
        out += name_findings(rel, source, new, progs[1].stems, by_loader)
    return out


def findings(old: Path, new: Path) -> tuple[list[str], list[str]]:
    """What is found, and what R3 allows but the critic shall read."""
    was: dict[str, Path] = test_files(old)
    now: dict[str, Path] = test_files(new)
    pair_moved(was, now)
    aliases, progs = programs(old, new)
    before: dict[str, TestFile] = parse_tests(was, progs[0])
    after: dict[str, TestFile] = parse_tests(now, progs[1])
    out: list[str] = scenario_findings(old, new)
    found, listed = file_findings(was, now)
    out += found
    found, renamed = per_test_findings(before, after, aliases)
    out += found
    listed += renamed
    out += site_findings(before, after, progs)
    out += text_findings(new, now, after, progs)
    return list(dict.fromkeys(out)), listed


def news(old: Path, new: Path) -> tuple[list[str], list[str]]:
    """`findings` without what `old` shows against itself already: equal trees give
    none, though a flat copy has no harness.py that its tests may name."""
    found, listed = findings(old, new)
    known: set[str] = set(findings(old, old)[0])
    return [x for x in found if x not in known], listed


def main(argv: list[str]) -> int:
    """Exit 0 without a finding, 1 with some, 2 on a wrong call."""
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    base: Path = Path(tempfile.mkdtemp(prefix="sametests-")).resolve()
    try:
        same_rk.export(argv[0], base / "old")
        found, listed = news(
            same_rk.flat_copy(base / "old", base / "flat" / "old"),
            same_rk.flat_copy(same_rk.ROOT, base / "flat" / "new"),
        )
    finally:
        shutil.rmtree(base)
    for line in [*found, *listed]:
        print(line)
    print(f"{len(found)} findings against {argv[0]}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
