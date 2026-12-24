#!/usr/bin/env python3
"""Proof that no test got weaker (D-700): the test files of an old commit against
those of the tree this file stands in (uncommitted changes count).

Run: python3 -I scripts/same_tests.py <old commit>
One line per finding; exit 0 (none), 1 (some). Lines starting `allowed:` are no
findings: changes a clean-up step may make, listed for the critic to read.

A test file is one named test_* or test-* or *.test.* under src/, adapters/, scripts/.
Found:
- a test file, a test or an assert that is gone, a test with other decorators; in an
  assert `module.` in front of a name and the way a module is named (rk_x,
  research_kit.scripts.x) may change, and is listed;
- a line gone from a test that is no Python file (but one that copies program files,
  a `cp` of them: it and the new ones are listed);
- a fixture or golden file (every other test file) with other bytes;
- a name replaced on an rk module whose own file has no def, class or assignment of
  it (a name it only imports is a copy: replacing it changes nothing for the others);
- a replacement of a name that was on an rk module before and is gone, or whose
  module cannot be told any more;
- research_kit.scripts.<x> without a file x.py;
- an rk_<module> name, once rk.py has no `_load_sibling` any more.
Not found: other changes of a test's code (set-up, an expected value kept in a
variable, an early return); read the test diff for those.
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
TOPS: tuple[str, ...] = ("src", "adapters", "scripts")
LINES: tuple[str, ...] = (".sh", ".mjs", ".ts", ".tsx", ".js")
Function = (ast.FunctionDef, ast.AsyncFunctionDef)


def test_files(tree: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for top in TOPS:
        for p in (tree / top).rglob("*"):
            if "node_modules" in p.parts or "__pycache__" in p.parts or not p.is_file():
                continue
            if p.name.startswith(("test_", "test-")) or ".test." in p.name:
                out[p.relative_to(tree).as_posix()] = p
    return out


# ---- the rk modules ---------------------------------------------------------------


def defined(tree: ast.Module) -> set[str]:
    """The names a module's own file makes: def, class, assignment (at module level,
    or through `global`). A name it imports, or takes over from another module
    (`fold = model.fold`), is not one of them."""
    out: set[str] = {"__file__", "__name__", "__doc__"}  # Python makes these
    todo: list[ast.stmt] = list(tree.body)
    while todo:
        s: ast.stmt = todo.pop()
        if isinstance(s, (*Function, ast.ClassDef)):
            out.add(s.name)
            continue
        if isinstance(s, (ast.Assign, ast.AnnAssign)):
            value: ast.expr | None = s.value
            targets: list[ast.expr] = (
                s.targets if isinstance(s, ast.Assign) else [s.target]
            )
            for n in (n for t in targets for n in ast.walk(t)):
                if isinstance(n, ast.Name) and not (
                    isinstance(value, ast.Attribute) and value.attr == n.id
                ):
                    out.add(n.id)
        for field in ("body", "orelse", "finalbody", "handlers"):
            todo += getattr(s, field, [])
    for n in ast.walk(tree):
        if isinstance(n, ast.Global):
            out.update(n.names)
    return out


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
    stems: set[str]
    aliases: dict[str, str]  # a name a module goes by -> its stem
    names: dict[str, set[str]]  # stem -> what its file defines
    loads: dict[tuple[str, str], set[str]]  # (stem, function) -> the modules it loads
    loader_names: dict[str, str]  # "rk_index" -> "rkindex"


def program(tree: Path, aliases: dict[str, str]) -> Program:
    names: dict[str, set[str]] = {}
    loads: dict[tuple[str, str], set[str]] = {}
    loader_names: dict[str, str] = {}
    files: list[Path] = same_rk.program_files(tree)
    stems: set[str] = {p.stem for p in files}
    for path in files:
        source: str = path.read_text(encoding="utf-8")
        loader_names.update(re.findall(r'"(rk_\w+)",\s*"(\w+)\.py"', source))
        parsed: ast.Module = ast.parse(source)
        names[path.stem] = defined(parsed)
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
    def __init__(self, source: str, prog: Program) -> None:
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
            for n in self.own(scope):
                self.parent[id(n)] = scope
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

    @staticmethod
    def own(scope: ast.AST) -> list[ast.AST]:
        """The nodes of `scope` but those of the functions inside it."""
        out: list[ast.AST] = []
        todo: list[ast.AST] = list(ast.iter_child_nodes(scope))
        while todo:
            n: ast.AST = todo.pop()
            out.append(n)
            if not isinstance(n, Function):
                todo += ast.iter_child_nodes(n)
        return out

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
            f: ast.AST = self.functions[called]
            out: set[str] = script_names(f) & stems
            for n in self.own(f):
                if isinstance(n, ast.Return) and n.value is not None:
                    out |= self.modules(n.value, f, depth + 1)
            return out
        if isinstance(func, ast.Attribute):
            return set().union(*(
                self.prog.loads.get((m, called), set())
                for m in self.modules(func.value, scope, depth + 1)
            ))
        return set()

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
        out: list[Site] = []
        for scope in (self.tree, *self.functions.values()):
            for n in self.own(scope):
                if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store):
                    out.append(Site(
                        n.attr, frozenset(self.modules(n.value, scope)), n.lineno,
                        self.is_other(n.value, scope),
                    ))
                if not isinstance(n, ast.Call) or not n.args:
                    continue
                func: str = ast.unparse(n.func)
                if func.endswith("patch") and isinstance(n.args[0], ast.Constant):
                    m: re.Match[str] | None = re.fullmatch(
                        r"research_kit\.scripts\.(\w+)\.(\w+)", str(n.args[0].value)
                    )
                    if m:
                        out.append(Site(m[2], frozenset({m[1]}), n.lineno))
                if func != "setattr" and not func.endswith("patch.object"):
                    continue
                if len(n.args) < 2:
                    continue
                target: frozenset[str] = frozenset(self.modules(n.args[0], scope))
                which: ast.expr = n.args[1]
                if isinstance(which, ast.Constant):
                    out.append(Site(
                        str(which.value), target, n.lineno,
                        self.is_other(n.args[0], scope),
                    ))
                    continue
                # a helper setattr(module, k, v) over its **values
                names: set[str] = set()
                if isinstance(scope, Function) and scope.args.kwarg is not None:
                    names = self.keyword_calls(scope.name)
                out += [Site(x, target, n.lineno) for x in names or {"?"}]
        return out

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
            for c in ast.walk(node):
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    if c.value in self.prog.loader_names:
                        c.value = self.prog.loader_names[c.value]
                    elif c.value.startswith("rk_") and c.value[3:] in self.prog.stems:
                        c.value = c.value[3:]
                    else:
                        c.value = c.value.replace("research_kit.scripts.", "")
            out.append((
                within.get(id(n), "<module>"), ast.unparse(n),
                same_rk.normal(node, modules),
            ))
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


def findings(old: Path, new: Path) -> tuple[list[str], list[str]]:
    """What is found, and what R3 allows but the critic shall read."""
    was: dict[str, Path] = test_files(old)
    now: dict[str, Path] = test_files(new)
    aliases: dict[str, str] = same_rk.module_aliases([old, new])
    progs: tuple[Program, Program] = (program(old, aliases), program(new, aliases))
    loader_names: dict[str, str] = {**progs[0].loader_names, **progs[1].loader_names}
    progs = (
        progs[0]._replace(loader_names=loader_names),
        progs[1]._replace(loader_names=loader_names),
    )
    parsed: list[dict[str, TestFile]] = [
        {
            rel: TestFile(path.read_text(encoding="utf-8"), prog)
            for rel, path in files.items() if rel.endswith(".py")
        }
        for files, prog in zip((was, now), progs)
    ]
    for group in parsed:
        shared_names(list(group.values()))
    before: dict[str, TestFile] = parsed[0]
    after: dict[str, TestFile] = parsed[1]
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
        listed += renamed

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
            if not s.modules:
                homes: list[set[str]] = [
                    {m for m, names in p.names.items() if s.name in names}
                    for p in progs
                ]
                if not s.other and homes[0] and homes[0] != homes[1]:
                    out.append(
                        f"{rel}:{s.line}: sets `{s.name}` on a module that cannot be "
                        f"told, and the name moved: {sorted(homes[0])} -> "
                        f"{sorted(homes[1])}"
                    )
                continue
            on: str = "/".join(sorted(s.modules))
            if s.name == "?":
                out.append(f"{rel}:{s.line}: sets a name on {on} that cannot be told")
            elif not any(s.name in progs[1].names.get(m, ()) for m in s.modules):
                out.append(
                    f"{rel}:{s.line}: sets `{s.name}` on {on}, whose file does not "
                    "define it"
                )

    rk_py: Path = new / same_rk.SCRIPTS / "rk.py"  # the old names are right with it
    by_loader: bool = "_load_sibling" in rk_py.read_text(encoding="utf-8")
    for rel, path in sorted(now.items()):
        if not rel.endswith((".py", *LINES)):
            continue
        source: str = path.read_text(encoding="utf-8")
        named: set[str] = set(re.findall(r"research_kit\.scripts\.(\w+)", source))
        for m in re.finditer(r"from research_kit\.scripts import ([\w, ]+)", source):
            named.update(x.split()[0] for x in m[1].split(",") if x.split())
        out += [
            f"{rel}: research_kit.scripts.{x} has no file"
            for x in sorted(named - progs[1].stems)
            if not (new / same_rk.SCRIPTS / f"{x}.py").is_file()
        ]
        if by_loader:
            continue
        words: str = "|".join(sorted({*progs[1].stems, "index"}))
        pattern: str = rf"""\brk_(?:{words})\b|["']rk_["']"""
        out += [
            f"{rel}:{n}: an old module name: {line.strip()[:120]}"
            for n, line in enumerate(source.split("\n"), 1)
            if re.search(pattern, line)
        ]
    return out, listed


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    base: Path = Path(tempfile.mkdtemp(prefix="sametests-")).resolve()
    try:
        same_rk.export(argv[0], base / "old")
        found, listed = findings(base / "old", same_rk.ROOT)
    finally:
        shutil.rmtree(base)
    for line in [*found, *listed]:
        print(line)
    print(f"{len(found)} findings against {argv[0]}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
