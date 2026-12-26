#!/usr/bin/env python3
"""Tests for what rests on a decision and for the "check again" marks (DB-315, D-764):
core/entry_types/basis.py, operations/entries/again.py. Run: python3 -I test_check_again.py"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import traceback
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
from test_ledger import (  # noqa: E402
    CONST,
    FOLLOW,
    bcheck,
    clock,
    do,
    env,
    jl,
    lrun,
    lrun_exit,
    new_repo,
    pull,
    push,
    put,
    raw_refused,
    reading_mod,
    refused,
    rk_run,
    same_view,
    session_mod,
    status_mod,
    two_computers,
    words,
)

from research_kit.scripts import ledger
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.core.entry import Entry

STILL: tuple[str, str] = ("--still", "it holds without it too")


def decide(repo: Path, title: str, *more: str) -> str:
    """Logs a decision of the user; what rk says."""
    return rk_run(repo, "add", "decision", title, "--owner", "user", "--desc", "d",
                  *FOLLOW, *more)


def replace_with(repo: Path, old: str, title: str, *more: str) -> str:
    """rk supersede by a decision of the user; what rk says."""
    return rk_run(repo, "supersede", old, title, "--owner", "user", "--desc", "d",
                  *FOLLOW, *more)


def on_basis(root: Path) -> Path:
    """D-1 and D-2; D-3, T-1 (open) and T-2 (done) rest on D-1, D-4 rests on D-3 and T-3
    only links D-1."""
    repo: Path = new_repo(root)
    decide(repo, "squash on main")
    decide(repo, "one worktree each")
    decide(repo, "leave the check", "--rests-on", "D-1")
    decide(repo, "say so in the guide", "--rests-on", "D-3")
    task: tuple[str, ...] = ("--note", "n", "--desc", "d")
    for n in (1, 2):
        rk_run(repo, "add", "task", f"work {n}", *task, "--rests-on", "D-1")
    do(repo, "close T-2")
    rk_run(repo, "add", "task", "names it", *task, "--link", "D-1")
    return repo


def marks(repo: Path) -> dict[str, list[str]]:
    """The entries to check again, each with the decisions that no longer count."""
    return entry_types.basis.check_again(reading_mod.load(repo))


def by_hand(repo: Path, eid: str, **f: object) -> None:
    """A line that sets `f`, for what no command of today writes."""
    put(repo, json.dumps(session_mod.make_event("lead", "set", eid, f)) + "\n")


def test_what_is_marked_when_a_basis_no_longer_counts() -> None:
    """The decision in force and the open task that rest on it, not the finished task,
    not what rests on those (one step) and not what only links it."""
    marked: dict[str, list[str]] = {"D-3": ["D-1"], "T-1": ["D-1"]}
    for name, want in (
        ("replaced", marked), ("dropped", marked), ("shelved", marked),
        ("reopened", {}), ("carried on", {}),
    ):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = on_basis(Path(d))
            assert marks(repo) == {}
            if name == "dropped":
                do(repo, "drop D-1")
            elif name == "shelved":  # as an import has it: rk shelve takes no decision
                by_hand(repo, "D-1", status="shelved")
            else:
                more: tuple[str, ...] = ("--carries-on", "same rule, new release")
                replace_with(
                    repo, "D-1", "merge on main", *more * (name == "carried on"))
            if name == "reopened":
                assert marks(repo) == marked
                by_hand(repo, "D-1", status="done")
            assert marks(repo) == want, (name, marks(repo))
            plain: dict[str, Entry] = dict(reading_mod.load(repo))  # as folded from the lines
            assert entry_types.basis.check_again(plain) == want, name
            finished: str = do(repo, "check-again --finished")
            assert ("T-2" in finished) == bool(want), (name, finished)
            assert "T-1" not in finished, finished
            if name == "carried on":  # two steps, and the last one falls
                replace_with(repo, "D-5", "merge commits", *more)
                assert marks(repo) == {}, marks(repo)
                do(repo, "drop D-6")
                assert marks(repo) == marked, marks(repo)
    with tempfile.TemporaryDirectory() as d:  # so does the task that a decision makes
        repo = on_basis(Path(d))
        rk_run(repo, "add", "decision", "z", "--owner", "user", "--desc", "d",
               "--because", "b", "--then-task", "build it")
        assert reading_mod.load(repo)["T-4"].extra["rests_on"] == "D-5"


def test_an_answer_takes_the_mark_away_and_stays() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = on_basis(Path(d))
        replace_with(repo, "D-1", "merge on main")
        rk_run(repo, "check-again", "D-3", *STILL)
        assert marks(repo) == {"T-1": ["D-1"]}
        shown: str = do(repo, "show D-3")
        assert "check again" not in shown, shown
        assert all(x in shown for x in ("D-1", STILL[1], "user")), shown
        refused(repo, "check-again", "T-1", "--changed", "D-1", "by the replaced one")
        rk_run(repo, "check-again", "T-1", "--changed", "D-5", "now by merges",
               "--by", "lead")
        assert marks(repo) == {}
        shown = do(repo, "show T-1")
        assert all(x in shown for x in ("D-5", "now by merges", "lead")), shown
        assert words(repo, "D-3", "T-1") == "done open"
        rk_run(repo, "check-again", "D-3", "--changed", "D-5", "w", "--about", "D-1")
        rk_run(repo, "check-again", "D-3", *STILL, "--about", "D-1")
        assert marks(repo) == {}, marks(repo)
        do(repo, "set T-1 --rests-on D-2")
        do(repo, "drop D-2 D-5")  # no answer was about them, D-5 came by --changed
        assert set(marks(repo)["T-1"]) == {"D-2", "D-5"}, marks(repo)
        rk_run(repo, "check-again", "T-1", "--not-needed", "gone", "--about", "D-2")
        assert words(repo, "T-1") == "dropped"


def test_a_marked_task_does_not_start() -> None:
    """Neither by rk start nor by a brief; the one beside it does, and once it is
    answered it starts as well."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = on_basis(Path(d))
        replace_with(repo, "D-1", "merge on main")
        out: str = refused(repo, "start", "T-1")
        assert all(x in out for x in ("D-1", "D-5", "rk check-again T-1")), out
        code, out = bcheck(repo, "DELIVERABLE: x\nTASK: T-1\n")
        assert code == 2 and "rk check-again T-1" in out, out
        assert words(repo, "T-1") == "open"
        refused(repo, "add", "task", "at once", "--note", "n", "--desc", "d",
                "--rests-on", "D-1", "--status", "running")
        do(repo, "start T-3")
        rk_run(repo, "check-again", "T-1", *STILL)
        do(repo, "start T-1")
        assert words(repo, "T-1", "T-3") == "running running"


def test_where_a_mark_is_seen() -> None:
    with tempfile.TemporaryDirectory() as d, env(RK_SESSION_ID="one-session"):
        repo: Path = on_basis(Path(d))
        assert "check again" not in rk_run(repo, "focus")
        replace_with(repo, "D-1", "merge on main")
        mark: str = "check again: D-1 was replaced by D-5"
        quiet: str = "its basis D-1 was replaced"
        for command in ("show T-1", "show D-3", "inforce", "trace T-1", "trace D-1",
                        "focus", "story"):
            assert mark in (out := do(repo, command)), (command, out)
        for command in ("show T-2", "trace T-2", "trace D-1"):
            assert quiet in (out := do(repo, command)), (command, out)
            assert command == "trace D-1" or mark not in out, (command, out)
        needs: str = (repo / CONST.STATUS_REL).read_text(encoding="utf-8")
        needs = needs.partition("## Needs you")[2].partition("\n## ")[0]
        assert "T-1" in needs and "D-3" in needs and "check again" in needs, needs
        listed: str = do(repo, "check-again")
        assert "T-1" in listed and "D-3" in listed and "T-2" not in listed, listed
        rk_run(repo, "check-again", "T-1", *STILL)
        rk_run(repo, "check-again", "D-3", *STILL)
        for command in ("focus", "story", "inforce", "trace T-1"):
            assert "check again" not in (out := do(repo, command)), (command, out)


def joined_ledgers(root: Path, one: Callable[[Path], object],
                   two: Callable[[Path], object]) -> Path:
    """`on_basis` on two computers that each do something, then the first one with the
    lines of both, as git joins them."""
    a: Path = on_basis(root / "a")
    b: Path = root / "b"
    shutil.copytree(a, b, ignore=shutil.ignore_patterns(".index"))
    one(a)
    two(b)
    have: set[str] = set(ledger_lines.read(a))
    ledger_lines.append(a, *(x for x in ledger_lines.read(b) if x not in have))
    return a


def test_two_computers_add_a_basis_each() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = joined_ledgers(
            Path(d), lambda r: do(r, "set T-3 --rests-on D-1"),
            lambda r: do(r, "set T-3 --rests-on D-2"))
        e: Entry = reading_mod.load(repo)["T-3"]
        assert set(str(e.extra["rests_on"]).split(", ")) == {"D-1", "D-2"}, e
        do(repo, "drop D-1")
        assert marks(repo)["T-3"] == ["D-1"]
        replace_with(repo, "D-2", "one tree each", "--carries-on", "same")  # D-5
        by_hand(repo, "D-2", supersedes="D-5", carries_on="same")  # closes a ring
        do(repo, "drop D-5")
        assert words(repo, "D-5") == "dropped"

    def answer(about: str) -> Callable[[Path], object]:
        """Both decisions fall, then one computer answers about one of them."""
        def act(repo: Path) -> None:
            do(repo, "set T-1 --rests-on D-2")
            do(repo, "drop D-1 D-2")
            rk_run(repo, "check-again", "T-1", *STILL, "--about", about)
        return act

    with tempfile.TemporaryDirectory() as d:  # both answers count
        repo = joined_ledgers(Path(d), answer("D-1"), answer("D-2"))
        assert "T-1" not in marks(repo), marks(repo)
    with tempfile.TemporaryDirectory() as d:  # a basis taken back stays so
        repo = joined_ledgers(
            Path(d), lambda r: do(r, "set T-1 --rests-on-drop D-1"),
            lambda r: do(r, "set T-1 --rests-on D-2"))
        assert reading_mod.load(repo)["T-1"].extra["rests_on"] == "D-2"


def test_basis_and_answer_follow_a_new_number() -> None:
    """Both computers log a D-1 and a task that rests on it, and answer when it is
    dropped. In a ledger in one file: its lines name an entry by its number."""
    with tempfile.TemporaryDirectory() as d, clock():
        a, b = two_computers(Path(d))
        for repo, who in ((a, "one"), (b, "two")):
            decide(repo, f"rule {who}")
            rk_run(repo, "add", "task", f"work {who}", "--note", "n", "--desc", "d",
                   "--rests-on", "D-1")
            do(repo, "drop D-1")
            rk_run(repo, "check-again", "T-1", *STILL)
        push(a)
        pull(b, "merge")
        rk_run(b, "list")
        push(b)
        same_view(a, b)
        state: dict[str, Entry] = reading_mod.load(a)
        got: dict[str, object] = {
            e.title: e.extra["rests_on"] for e in state.values() if e.type == "task"}
        assert got == {"work one": "D-1", "work two": "D-2"}, got
        assert marks(a) == {}, marks(a)
        assert "D-2" in str(state["T-2"].extra[ledger.constants.ANSWERS]), state["T-2"]


def test_the_fields_survive_an_rk_that_does_not_know_them() -> None:
    """They are texts, the one kind of an unknown field that rk 0.3.9 keeps, and the
    newest line has the whole value, as that rk takes no other."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = on_basis(Path(d))
        do(repo, "set T-1 --rests-on D-2")
        do(repo, "drop D-1 D-2")
        for eid in ("D-1", "D-2"):
            rk_run(repo, "check-again", "T-1", *STILL, "--about", eid)
        last: dict[str, object] = {}
        for ev in jl(repo):
            if ev["id"] == "T-1":
                last.update(ev["f"])
        now: Entry = reading_mod.load(repo)["T-1"]
        for key in ("rests_on", ledger.constants.ANSWERS):
            assert isinstance(last[key], str) and last[key] == now.extra[key], key


def test_a_replacement_takes_the_basis_over() -> None:
    """The decisions that still count, unless --rests-on says it; the receipt names
    all that it left out, and how to correct both."""
    for more in ((), ("--link", "D-4")):
        with tempfile.TemporaryDirectory() as d:
            repo: Path = on_basis(Path(d))
            do(repo, "set D-3 --rests-on D-2")
            do(repo, "drop D-1")
            out: str = replace_with(repo, "D-3", "check it", *more)
            [said] = [x for x in out.splitlines() if "D-2" in x]
            assert "D-1" in said and "D-3" in said, out
            assert "rk set D-5 --rests-on-drop" in said, out
            assert "rk set D-5 --rests-on D-1" in said, out
            new: Entry = reading_mod.load(repo)["D-5"]
            assert new.extra["rests_on"] == "D-2" and "D-2" in new.links, new
            assert "D-5" not in marks(repo)
            do(repo, "drop D-2")
            assert marks(repo)["D-5"] == ["D-2"]
    with tempfile.TemporaryDirectory() as d:
        repo = on_basis(Path(d))
        out = replace_with(repo, "D-3", "check it", "--rests-on", "D-2")
        assert reading_mod.load(repo)["D-5"].extra["rests_on"] == "D-2", out
        assert "rk set D-5 --rests-on D-1" in out, "left out, though it counts"
        out = refused(repo, "supersede", "D-2", "x", "--owner", "user", "--desc", "d",
                      *FOLLOW, "--rests-on", "D-2")
        assert "D-2" in out and "replace" in out, out
        out = replace_with(repo, "D-2", "one tree")
        assert "rests_on" not in reading_mod.load(repo)["D-6"].extra, out


def test_a_teammate_does_not_answer() -> None:
    """Nor take the mark away in another manner; the list is for all."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = on_basis(Path(d))
        replace_with(repo, "D-1", "merge on main")
        was: dict[str, list[str]] = marks(repo)
        for argv in (
            ("check-again", "T-1", *STILL),
            ("check-again", "T-1", *STILL, "--by", "lead"),
            ("check-again", "T-1", "--not-needed", "gone"),
            ("set", "T-1", "--rests-on-drop", "D-1"),
            ("set", "D-5", "--carries-on", "same rule"),
        ):
            out: str = refused(repo, *argv, "--who", "sr9")
            assert "sr9" in out and "the user" in out, (argv, out)
        assert marks(repo) == was
        assert "T-1" in rk_run(repo, "check-again", "--who", "sr9")
        rk_run(repo, "set", "T-2", "--rests-on", "D-2", "--who", "sr9")
        rk_run(repo, "set", "T-2", "--rests-on-drop", "D-2", "--who", "sr9")


def test_a_wrong_basis_is_taken_back() -> None:
    """As --fixes-drop does it: the link stays; it can be named again."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = on_basis(Path(d))
        do(repo, "set T-1 --rests-on D-2")
        do(repo, "set T-1 --rests-on-drop D-1")
        do(repo, "set D-4 --rests-on-drop D-3")
        t: Entry = reading_mod.load(repo)["T-1"]
        assert t.extra["rests_on"] == "D-2" and t.links == ["D-1", "D-2"], t
        assert "\nrests_on: \n" not in do(repo, "show D-4")
        rk_run(repo, "add", "task", "rests elsewhere", "--note", "n", "--desc", "d",
               "--rests-on", "D-2", "--link", "D-1")
        out: str = do(repo, "drop D-1 D-3")
        assert marks(repo) == {} and "T-1" not in out and "D-4" not in out, out
        # nothing is asked at a link: here is where all that only links is named
        assert "T-3" in out and "T-4" in out, out
        assert "D-1" in refused(repo, "set", "T-1", "--rests-on-drop", "D-1")
        assert "T-1" in refused(repo, "set", "T-1", "--rests-on-drop", "T-1")
        assert "DB-1" in refused(repo, "set", "T-1", "--rests-on-drop", "DB-1")
        out = do(repo, "set T-1 --rests-on D-1")
        assert marks(repo) == {"T-1": ["D-1"]}
        assert "D-1 was dropped" in out and "rk check-again T-1" in out, out
        do(repo, "set T-1 --rests-on-drop D-1")
        assert marks(repo) == {}


def test_carries_on_is_added_and_taken_back() -> None:
    with tempfile.TemporaryDirectory() as d:
        repo: Path = on_basis(Path(d))
        replace_with(repo, "D-1", "merge on main")
        assert set(marks(repo)) == {"D-3", "T-1"}
        rk_run(repo, "set", "D-5", "--carries-on", "same rule, forgotten")
        assert marks(repo) == {}
        assert "same rule, forgotten" in do(repo, "show D-5")
        out: str = rk_run(repo, "set", "D-5", "--carries-on", "")
        assert set(marks(repo)) == {"D-3", "T-1"}
        assert "check again: T-1" in out and "check again: D-3" in out, out
        assert "carries_on: " not in do(repo, "show D-5").partition("history:")[0]
        for eid in ("D-2", "T-1"):
            out = refused(repo, "set", eid, "--carries-on", "x")
            assert eid in out and "--carries-on" in out, out
        # the open mark goes along with what carries it on, at once or said later
        replace_with(repo, "D-3", "check it", "--carries-on", "same rule")
        assert marks(repo)["D-6"] == ["D-1"], marks(repo)
        replace_with(repo, "D-6", "check all")
        assert "D-7" not in marks(repo), marks(repo)
        rk_run(repo, "set", "D-7", "--carries-on", "same rule")
        assert marks(repo)["D-7"] == ["D-1"], marks(repo)


def main() -> int:
    """Runs every test of this file."""
    failed: list[str] = []
    for name, fn in list(globals().items()):
        if not name.startswith("test_") or not callable(fn):
            continue
        noise: io.StringIO = io.StringIO()  # the notes of the commands
        try:
            with contextlib.redirect_stderr(noise):
                fn()
            print(f"PASS {name}")
        except Exception as e:  # noqa: BLE001 - the next test runs all the same
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            traceback.print_exc(limit=3, file=sys.stdout)
    print(f"{len(failed)} failed: {', '.join(failed)}" if failed else "all ok")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
