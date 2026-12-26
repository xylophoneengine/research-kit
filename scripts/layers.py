"""Does rk's code keep the order of its folders? (T-959, D-778)

`python3 -I scripts/layers.py <repo>` reads every .py below
src/research_kit/scripts and names each use of a file that stands above its user
(`path:line uses <module>`) and each circle of files. A known break that is gone
is a fault too, so that KNOWN and CIRCLES shrink by themselves.
"""

from __future__ import annotations

import ast
import collections.abc
import pathlib
import sys

SRC = "src/research_kit/scripts"

# Lowest first. A file uses its own level and those before it. A name that ends
# in "/" is a folder (the longest one that fits wins), else it is one file.
LEVELS: list[list[str]] = [
    [
        "constants",
        "harness",
        "windows",
        "loader",
        "ledger/constants",
        "ledger/errors",
        "ledger/__init__",
    ],
    ["ledger/core/"],
    ["ledger/core/entry_types/"],
    ["ledger/project/"],
    ["ledger/persistence/jsonl/"],
    ["ledger/persistence/sqlite/"],
    ["ledger/persistence/"],
    ["ledger/persistence/importing/"],
    ["ledger/arguments/"],
    ["ledger/git/"],
    ["ledger/reports/"],
    ["ledger/operations/"],  # rk stage-close asks rk doctor
    ["ledger/search/"],
    ["ledger/trace/"],
    ["ledger/viewer/"],
    ["migrations/", "ledger/cli", "agents/", "kit/", "hook/"],
    ["rk"],
]
# Breaks that may stay for now, each with why and where it ends. A name that ends
# in "/" is a folder, as in LEVELS. An entry without any such use is a fault.
KNOWN: dict[tuple[str, str], str] = {  # (user, used): why
    ("ledger/", "migrations/v0_3_9_to_v0_3_10/"): (
        "lines of the old form that come later: in a copy, by git, in weekly files"
    ),
    ("ledger/persistence/sqlite/current", "ledger/persistence/repair"): (
        "double numbers"
    ),
    ("ledger/git/trail", "ledger/operations/entries/add"): "rk commit",
}
CIRCLES: dict[frozenset[str], str] = {  # the files of a circle: why
    frozenset(
        {"ledger/operations/entries/again", "ledger/operations/entries/commands"}
    ): "check-again with fields runs a change command",
    frozenset({"hook/guard/delete", "hook/guard/programs"}): (
        "the delete guard and its table of programs"
    ),
}


def walk(node: ast.AST) -> collections.abc.Iterator[ast.AST]:
    """ast.walk without the `if TYPE_CHECKING:` blocks."""
    yield node
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and getattr(child.test, "id", "") == (
            "TYPE_CHECKING"
        ):
            continue
        yield from walk(child)


def chain(node: ast.expr) -> list[str]:
    """The names of `a.b.c`, or [] if it does not start at a name."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return [node.id, *reversed(parts)] if isinstance(node, ast.Name) else []


def file_of(parts: list[str], files: set[str]) -> str:
    """The longest beginning of `parts` that is a file, or ""."""
    for k in range(len(parts), 0, -1):
        if "/".join(parts[:k]) in files:
            return "/".join(parts[:k])
    return ""


def uses(tree: ast.Module, files: set[str]) -> dict[str, int]:
    """used file -> first line that uses it."""
    nodes = list(walk(tree))
    found: list[tuple[str, int]] = []
    bound: dict[str, list[str]] = {}
    for node in nodes:
        if not isinstance(node, ast.ImportFrom):
            continue
        dotted = f"{node.module}."
        if not dotted.startswith("research_kit.scripts."):
            continue
        base = dotted.split(".")[2:-1]
        for a in node.names:
            bound[a.asname or a.name] = [*base, a.name]
            found.append((file_of([*base, a.name], files), node.lineno))
    for node in nodes:
        if isinstance(node, ast.Attribute):
            parts = chain(node)
            if parts and parts[0] in bound:
                full = [*bound[parts[0]], *parts[1:]]
                found.append((file_of(full, files), node.lineno))
    out: dict[str, int] = {}
    for used, line in sorted(found, key=lambda x: x[1]):
        if used:
            out.setdefault(used, line)
    return out


def fits(name: str, entry: str) -> bool:
    """Is the file `entry`, or below it if `entry` is a folder?"""
    return name.startswith(entry) if entry.endswith("/") else name == entry


def level(name: str) -> int | None:
    """Where the file stands in LEVELS, or None."""
    best: tuple[int, int | None] = (0, None)
    for i, entries in enumerate(LEVELS):
        for e in entries:
            if fits(name, e) and len(e) > best[0]:
                best = len(e), i
    return best[1]


def circles(graph: dict[str, set[str]]) -> set[frozenset[str]]:
    """The files that reach each other, one set for each circle."""
    reach: dict[str, set[str]] = {}
    for start in graph:
        seen: set[str] = set()
        todo = list(graph[start])
        while todo:
            x = todo.pop()
            if x not in seen:
                seen.add(x)
                todo.extend(graph.get(x, ()))
        reach[start] = seen
    return {
        frozenset(b for b in reach[a] if a in reach.get(b, ()))
        for a in graph
        if a in reach[a]
    }


def faults(repo: pathlib.Path) -> list[str]:
    """One line for each fault of the tree below `repo`."""
    root = repo / SRC
    paths = {
        p.relative_to(root).with_suffix("").as_posix(): p
        for p in sorted(root.rglob("*.py"))
    }
    if not paths:
        return [f"no .py file below {root}"]
    graph: dict[str, set[str]] = {}
    out: list[str] = []
    seen: set[tuple[str, str]] = set()
    for name, path in paths.items():
        here = level(name)
        if here is None:
            out.append(f"{SRC}/{name}.py has no level in scripts/layers.py")
        graph[name] = set()
        tree = ast.parse(path.read_bytes(), str(path))
        for used, line in uses(tree, set(paths)).items():
            if used == name:
                continue
            there = level(used)
            known = [k for k in KNOWN if fits(name, k[0]) and fits(used, k[1])]
            if known:  # leaves the graph, so its circle too
                seen.update(known)
                continue
            graph[name].add(used)
            if here is not None and there is not None and there > here:
                out.append(f"{SRC}/{name}.py:{line} uses {used}")
    found = circles(graph)
    out += [f"circle: {', '.join(sorted(c))}" for c in found - set(CIRCLES)]
    out += [f"known circle gone: {', '.join(sorted(c))}" for c in set(CIRCLES) - found]
    out += [f"known break gone: {a} uses {b}" for a, b in set(KNOWN) - seen]
    return sorted(out)


def main() -> None:
    """Prints the faults of the repo in argv[1]; exit 1 with one."""
    found = faults(pathlib.Path(sys.argv[1] if sys.argv[1:] else "."))
    for line in found:
        print(line)
    print(f"layers: {len(found)} faults" if found else "layers ok")
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
