"""The scripts that prove an old and a new rk equal (scripts/same_rk.py and
scripts/same_tests.py) see a planted fault and are silent on equal trees (T-714).

Run: python3 -I tests/test_same.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import ModuleType

ROOT: Path = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import same_tests  # noqa: E402

same_rk: ModuleType = same_tests.same_rk


def copied(base: Path, name: str) -> Path:
    """A copy of this repo's program and tests."""
    for top in ("src", "tests"):
        shutil.copytree(ROOT / top, base / name / top, ignore=same_rk.SKIP)
    return base / name


def refusal(tree: Path, dest: Path) -> str:
    """What flat_copy ends the run with, "" when it takes the tree."""
    try:
        same_rk.flat_copy(tree, dest)
    except SystemExit as e:
        return str(e)
    return ""


def test_scenario_faults_are_reported() -> None:
    """A scenario that is gone, one without its steps, a changed runner: one finding
    each and no other. Before the plants, with only a comment added, there is none."""
    with tempfile.TemporaryDirectory() as d:
        tree: Path = copied(Path(d), "tree")
        old: Path = same_rk.flat_copy(tree, Path(d) / "old")
        new: Path = same_rk.flat_copy(tree, Path(d) / "new")
        folder: Path = new / "tests" / "scenarios"
        first: Path = folder / "s01_decision_after_compact.py"
        first.write_text("# new\n\n" + first.read_text("utf-8"), encoding="utf-8")
        assert same_tests.news(old, new) == ([], [])

        (folder / "s05_two_sessions_at_once.py").unlink()
        with (folder / "s03_superseded_not_in_force.py").open("a", encoding="utf-8") as f:
            f.write('\nSCENARIO["steps"] = []\n')
        incident: Path = folder / "incidents" / "i01_sync_against_decision.py"
        incident.write_text("SCENARIO = {}\n", encoding="utf-8")
        with (folder / "runner.py").open("a", encoding="utf-8") as f:
            f.write("\nLATE = 1\n")
        found: list[str] = [
            x.split("\n")[0] for x in same_tests.news(old, new)[0]
        ]
        assert found == [
            "scenarios/incidents/i01_sync_against_decision.py: the scenario file changed:",
            "scenarios/runner.py: the scenario file changed:",
            "scenarios/s03_superseded_not_in_force.py: the scenario file changed:",
            "scenarios/s05_two_sessions_at_once.py: the scenario file is gone",
        ], found


def test_scenarios_are_known_after_a_move() -> None:
    """src/research_kit/scenarios became tests/scenarios: the same files, no finding."""
    with tempfile.TemporaryDirectory() as d:
        old: Path = copied(Path(d), "old")
        new: Path = copied(Path(d), "new")
        (old / "tests" / "scenarios").rename(old / "src/research_kit/scenarios")
        assert len(same_tests.scenario_files(old)) >= 21
        assert same_tests.scenario_findings(old, new) == []


def test_old_module_beside_its_folder_is_refused() -> None:
    """Each leftover would take the place of the new file, or lose its own."""
    with tempfile.TemporaryDirectory() as d:
        tree: Path = copied(Path(d), "tree")
        top: Path = tree / same_rk.SCRIPTS
        assert refusal(tree, Path(d) / "flat") == ""
        for left, new in (
            ("ledger_store", "ledger/core/store"), ("ledger", "ledger/cli"),
            ("recall", "ledger/search/lookup"), ("ledger/store", "ledger/core/store"),
            ("sync", "kit/sync"),
        ):
            stray: Path = top / f"{left}.py"
            stray.write_text("OLD = 1\n", encoding="utf-8")
            said: str = refusal(tree, Path(d) / "never")
            assert f"/{left}.py" in said and f"/{new}.py" in said, (left, said)
            assert not (Path(d) / "never").exists()
            stray.unlink()


def test_one_name_in_several_folders_is_fine() -> None:
    """constants.py may stand in every folder; each is compared under its own name."""
    with tempfile.TemporaryDirectory() as d:
        tree: Path = copied(Path(d), "tree")
        top: Path = tree / same_rk.SCRIPTS
        for folder in ("ledger/core", "ledger/show", "hook/guard", "kit"):
            (top / folder / "constants.py").write_text(
                f'WHERE = "{folder}"\n', encoding="utf-8"
            )
        flat: Path = same_rk.flat_copy(tree, Path(d) / "flat") / same_rk.SCRIPTS
        names: list[str] = sorted(p.name for p in flat.glob("*constants.py"))
        assert names == [
            "constants.py", "core_constants.py", "guard_constants.py",
            "hook_constants.py", "kit_constants.py", "ledger_constants.py",
            "show_constants.py",
        ], names


def test_a_row_gone_from_a_table_is_named() -> None:
    """Each table at the top of a test file that lost a row, a part of one or itself is
    named with the place. Another order, a new row, a sum and a longer set are none."""
    was: str = (
        "CASES = {'a': (('x', 'y'), ('z',)), 'b': ((), ('w',))}\n"
        "PAIRS: list = [('a', 1), ('b', 2), ('b', 2)]\nMORE = PAIRS + [('c', 3)]\n"
        "NAMES = frozenset({'n', 'm'})\nGONE = ('g',)\nTEXT = 'no table'\n"
    )
    kept: str = (
        "CASES = {'b': ((), ('w',)), 'a': (('y', 'new', 'x'), ('z',))}\n"
        "PAIRS: list = [('b', 2), ('a', 1), ('b', 2), ('d', 4)]\n"
        "MORE = [('c', 3)] + PAIRS\nNAMES = frozenset({'l', 'm', 'n'})\n"
        "GONE = ('g',)\nTEXT = 'another'\n"
    )
    less: str = (
        "CASES = {'a': (('x',), ('z', 'y')), 'b': ((), ('w',))}\n"
        "PAIRS: list = [('a', 1), ('b', 3)]\nMORE = [('c', 3)]\n"
        "NAMES = frozenset({'n'})\nTEXT = 'no table'\n"
    )
    program: object = same_tests.Program(set(), {}, {}, {}, {})
    old, same, new = (same_tests.TestFile(x, program) for x in (was, kept, less))
    assert same_tests.table_changes("t.py", old, same, set()) == []
    found: list[str] = same_tests.table_changes("t.py", old, new, set())
    assert found == [
        "t.py: row gone: CASES['a'][0][1]: 'y'", "t.py: GONE: table gone",
        "t.py: row gone: MORE[0]: PAIRS", "t.py: row gone: NAMES[1]: 'm'",
        "t.py: row gone: PAIRS[1]: ('b', 2)", "t.py: row gone: PAIRS[2]: ('b', 2)",
    ], found


def test_a_looser_delete_guard_is_seen() -> None:
    """A guard that lets every `git rm` pass answers the lines of the guard's own tests
    otherwise. They are handed to the hook as text, in a folder of its own; none runs."""
    if os.name == "nt":
        print("SKIP test_a_looser_delete_guard_is_seen: same_rk.py runs on POSIX only")
        return
    calls: list[tuple[str, str, str, str]] = [
        c for c in same_rk.guard_calls() if "git rm" in c.label
    ]
    assert len(calls) >= 10 and len(same_rk.guard_lines()) > 250
    with tempfile.TemporaryDirectory() as d:
        base: Path = Path(d).resolve()
        codes: dict[str, Path] = {w: base / "code" / w for w in ("old", "new")}
        for code in codes.values():
            same_rk.copy_tree(code)
        guard: Path = codes["new"] / same_rk.SCRIPTS / "hook/guard/delete.py"
        text: str = guard.read_text("utf-8")
        planted: str = text.replace(
            "    if judge.deny:\n", '    if judge.deny and "git rm" not in cmd:\n'
        )
        assert planted != text, "the guard refuses in another place now"
        guard.write_text(planted, encoding="utf-8")
        found: list[str] = same_rk.both(
            "hooks", base, codes, "file", same_rk.hooks_run([], {}, calls)
        )
    assert any("guard child=False 'git rm f'" in x for x in found), found
    assert not any("git rm --cached big.bin" in x for x in found), found


if __name__ == "__main__":
    for test in (
        test_scenario_faults_are_reported, test_scenarios_are_known_after_a_move,
        test_old_module_beside_its_folder_is_refused,
        test_one_name_in_several_folders_is_fine,
        test_a_row_gone_from_a_table_is_named, test_a_looser_delete_guard_is_seen,
    ):
        test()
        print("PASS", test.__name__)
