#!/usr/bin/env python3
"""Tests for commits.py and trail.py in ledger/git: what rk trail judges, and what an
entry keeps of a commit (settle, staged, land, close, commit drop).
Run: python3 -I test_trail.py (prints PASS/FAIL per test).

Every commit here is a real `git commit` in a throwaway repo; all repos of a run lie
in one temp folder that the run removes."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
from trail_repos import (  # noqa: E402
    ROOT,
    TASK,
    NO_TASK,
    commit,
    config,
    entry,
    fill,
    git,
    jan,
    judged,
    key,
    git_call_mod,
    left,
    listed,
    made,
    message,
    session_mod,
    writing_mod,
    new_repo,
    put,
    rk_out,
    trail,
    trail_repo,
    trailers,
    two_tasks,
)


# ---- rk trail ---------------------------------------------------------------
DECIDED: tuple[str, ...] = ("--owner", "user", "--desc", "d", "--because", "b")


def ledger_bytes(repo: Path) -> dict[str, bytes]:
    """All files of the ledger: the one file or the marker, and every week's file."""
    return ledger_lines.files(repo)


def lines_of(repo: Path, eid: str) -> str:
    """The list of a commit of `eid`, which stands in weekly files."""
    for line in ledger_lines.read(repo):
        ev: dict[str, Any] = json.loads(line)
        if ev["ev"] == "add" and ev["id"] == eid:
            return listed(f"{eid} {ev['ids'][eid]}")
    raise AssertionError(f"no add of {eid}")


def test_sources() -> None:
    repo: Path = trail_repo("sources")
    commit(repo, "T-1: a")
    held: str = commit(repo, "b")
    rk_out(repo, "set", "T-2", "--commit", held)
    commit(repo, "c", "Task: none")
    gap: str = commit(repo, "d")
    git(repo, "checkout", "-q", "-b", "t/T-3")
    commit(repo, "e")  # an open task branch
    git(repo, "checkout", "-q", "-b", "feat", "main")
    commit(repo, "f")  # any other branch
    assert judged(repo) == {
        "T-1: a": (["T-1"], "line", ""), "b": (["T-2"], "ledger", ""),
        "c": ([], "none", ""), "d": NO_TASK, "e": (["T-3"], "line", ""),
    }, judged(repo)
    day: str = json.loads((repo / "pm/config.json").read_text())["trail_since"][:10]
    out: list[str] = rk_out(repo, "trail").splitlines()
    assert out[:3] == [
        f"trail since {day} on main: 5 commits, 3 with a task, 1 needs none, 1 gap",
        "commits without a task (settle: rk trail --settle <hash>=T-<n>|none)",
        f"  {gap[:7]} {day} d: no task named",
    ], out
    data: dict[str, Any] = json.loads(rk_out(repo, "trail", "--json"))
    assert data["counts"] == {
        "commits": 5, "task": 3, "text": 0, "none": 1, "gap": 1
    }, data
    assert [c["hash"] for c in data["gaps"]] == [gap], data
    git(repo, "checkout", "-q", "main")
    commit(repo, "T-999: x")
    assert judged(repo)["T-999: x"][1] == "gap", judged(repo)


def test_decisions_still_to_carry_out() -> None:
    """D-540 again: two parts, one of them forgotten."""
    repo: Path = trail_repo("to-do", 0)
    rk_out(repo, "add", "decision", "two parts", *DECIDED,
           "--then-task", "the line", "--then-task", "tell the team")
    rk_out(repo, "add", "decision", "in a spec", *DECIDED, "--then", "later:spec 5")
    rk_out(repo, "add", "decision", "so it is", *DECIDED, "--then", "nothing:done so")
    rk_out(repo, "add", "decision", "old", *DECIDED, "--then", "later:spec 6")
    out: str = rk_out(repo, "trail")
    assert "\ndecisions still to carry out\n" in out, out
    assert "  D-1 T-1 open, T-2 open: two parts\n" in out, out
    assert "  D-2 later: spec 5: in a spec\n" in out and "D-3" not in out, out
    assert out.endswith('"nothing to do": 1 of 4 decisions\n'), out
    rk_out(repo, "close", "T-1", *TASK)
    out = rk_out(repo, "trail")
    assert "  D-1 T-2 open: two parts\n" in out and "  D-4 later: spec 6" in out, out
    rk_out(repo, "supersede", "D-4", "new", *DECIDED, "--then", "nothing:x")
    rk_out(repo, "drop", "D-2", *TASK)
    rk_out(repo, "close", "T-2", *TASK)
    out = rk_out(repo, "trail")  # no longer in force, or carried out
    assert "decisions still" not in out, out
    assert out.endswith('"nothing to do": 2 of 3 decisions\n'), out


def test_an_older_commit_that_git_wrote_anew() -> None:
    """crit123 3: T-1 is made on January 3. A commit that was amended after that can
    mean it, one that was amended before it cannot. An imported entry is older than its
    line in the ledger (crit123 5)."""
    repo: Path = new_repo("anew", "main", hook=False)
    first: dict[str, Any] = two_tasks()[0] | {"ts": "2026-01-03T00:00:00+00:00"}
    fill(repo, first, {**first, "id": "T-2", "f": {**first["f"], "imported": True}})
    config(repo, trail_since="2026-01-10T00:00:00+00:00")
    for subject, last in (
        ("T-1: never touched", 1), ("T-1: amended before", 2),
        ("T-1: amended after", 4), ("T-2: imported", 1),
    ):
        commit(repo, "not yet", **jan(1))
        at: str = jan(last)["GIT_COMMITTER_DATE"]
        commit(repo, subject, args=("--amend",), GIT_COMMITTER_DATE=at)
    assert judged(repo, older=True) == {
        "T-1: never touched": NO_TASK, "T-1: amended before": NO_TASK,
        "T-1: amended after": (["T-1"], "text", ""),
        "T-2: imported": (["T-2"], "text", ""),
    }, judged(repo, older=True)


def test_tasks_without_a_decision_or_debt() -> None:
    repo: Path = trail_repo("reason", 3)
    rk_out(repo, "add", "decision", "x", *DECIDED, "--then", "T-1")
    rk_out(repo, "add", "debt", "y", *TASK)
    rk_out(repo, "set", "T-2", "--link", "DB-1")
    rk_out(repo, "set", "D-1", "--link", "T-3")  # only `then` says it follows
    rk_out(repo, "add", "task", "dropped", *TASK)
    rk_out(repo, "drop", "T-4", *TASK)
    rk_out(repo, "add", "task", "imported", *TASK)
    writing_mod.append(repo, lambda state: [
        session_mod.make_event("lead", "set", "T-5", {"imported": True})
    ])
    want: str = "tasks without a decision or debt\n  T-3 work 3\n" + '"nothing'
    assert want in rk_out(repo, "trail")
    config(repo, trail_since="2999-01-01")  # all of it is older
    assert "T-3" not in rk_out(repo, "trail")
    assert want in rk_out(repo, "trail", "--older")
    rk_out(repo, "set", "DB-1", "--link", "T-3")  # the link may be on either side
    assert "T-3" not in rk_out(repo, "trail", "--older")
    # an event holds the user's word as well
    rk_out(repo, "add", "task", "six", *TASK)
    rk_out(repo, "add", "task", "seven", *TASK)
    rk_out(repo, "add", "task", "eight", *TASK)
    assert "  T-8 eight\n  T-7 seven\n  T-6 six\n" in rk_out(repo, "trail", "--older")
    rk_out(repo, "add", "event", "said", "--link", "T-7")
    rk_out(repo, "set", "T-6", "--link", "E-1")
    rk_out(repo, "set", "T-8", "--link", "D-1")  # the task names its decision
    assert "tasks without" not in rk_out(repo, "trail", "--older")
    # a review and a repair have the reason of the work they link
    rk_out(repo, "add", "task", "nine", *TASK)
    rk_out(repo, "add", "task", "repair", *TASK, "--link", "T-9")
    rk_out(repo, "add", "task", "review", *TASK, "--link", "T-10")
    assert "  T-11 review\n  T-10 repair\n  T-9 nine\n" in rk_out(
        repo, "trail", "--older")
    rk_out(repo, "set", "T-9", "--link", "D-1")
    assert "tasks without" not in rk_out(repo, "trail", "--older")
    rk_out(repo, "drop", "DB-1", *TASK)  # a dropped debt is no reason
    assert "  T-2 work 2\n" in rk_out(repo, "trail", "--older")


IMPORTED: tuple[str, ...] = ("--imported", "--owner", "lead", "--source", "old.md:1")


def test_repaired_debts_without_a_task() -> None:
    """A done debt that no task names with --fixes is a gap; a link alone is none."""
    repo: Path = trail_repo("repaired", 2)
    rk_out(repo, "add", "stage", "software-x", "--desc", "d")
    for n in range(1, 6):
        rk_out(repo, "add", "debt", f"debt {n}", *TASK)
    rk_out(repo, "add", "debt", "came in as done", *TASK, *IMPORTED, "--status", "done")
    rk_out(repo, "set", "DB-1", "--stage", "S-1")
    rk_out(repo, "set", "T-1", "--link", "DB-1")
    rk_out(repo, "set", "T-2", "--fixes", "DB-3")
    rk_out(repo, "close", "T-2", *TASK)  # DB-3 is done with it
    rk_out(repo, "drop", "DB-5", *TASK)  # DB-4 stays open: neither was repaired
    head: str = "repaired debts without a task (name it: rk set T-<n> --fixes DB-<n>)\n"
    assert head not in rk_out(repo, "trail", "--older")
    rk_out(repo, "close", "DB-1", *TASK)
    rk_out(repo, "close", "DB-2", *TASK)
    both: str = head + "  DB-2 debt 2\n  DB-1 debt 1\n"  # and no other debt
    assert rk_out(repo, "trail").endswith(both), rk_out(repo, "trail")
    assert rk_out(repo, "trail", "--older").endswith(both)
    data: dict[str, Any] = json.loads(rk_out(repo, "trail", "--json"))
    assert data["no_repair"] == [
        {"id": "DB-2", "title": "debt 2"}, {"id": "DB-1", "title": "debt 1"}
    ], data
    assert rk_out(repo, "trail", "--stage", "S-1").endswith(head + "  DB-1 debt 1\n")
    config(repo, trail_since="2999-01-01")  # all of it is older
    assert head not in rk_out(repo, "trail")
    assert rk_out(repo, "trail", "--older").endswith(both)
    rk_out(repo, "set", "T-1", "--fixes", "DB-1,DB-2")
    assert head not in rk_out(repo, "trail", "--older")
    rk_out(repo, "drop", "T-1", *TASK)  # a task that was given up repairs nothing
    assert "  DB-2 debt 2\n" in rk_out(repo, "trail", "--older")


def test_decisions_with_nothing_before_them() -> None:
    """A decision in force counts unless the trace shows an entry above it or it
    replaced one; what came after it does not help (D-44 of the first real move)."""
    repo: Path = trail_repo("nothing-before", 1)
    rk_out(repo, "add", "stage", "software-x", "--desc", "d")
    for n in range(1, 9):
        rk_out(repo, "add", "decision", f"dec {n}", *DECIDED, "--then", "nothing:x")
    rk_out(repo, "set", "D-1", "--stage", "S-1")
    rk_out(repo, "set", "D-3", "--link", "T-1")
    rk_out(repo, "set", "T-1", "--link", "D-4")  # T-1 is older, the link at its end
    rk_out(repo, "set", "D-5", "--rests-on", "D-6")  # D-6 has only this after it
    rk_out(repo, "add", "task", "later work", *TASK, "--link", "D-2")
    rk_out(repo, "add", "task", "planned", *TASK)
    rk_out(repo, "set", "D-2", "--then", "T-3")
    rk_out(repo, "drop", "D-7", *TASK)
    rk_out(repo, "supersede", "D-8", "dec 9", *DECIDED, "--then", "nothing:x")
    head: str = "decisions with nothing before them: "
    assert head not in rk_out(repo, "trail"), "only --older lists them"
    out: str = rk_out(repo, "trail", "--older")
    assert (
        f"{head}3 (name what came before: rk set D-<n> --link <ID>)\n"
        '  D-6 dec 6\n  D-2 dec 2\n  D-1 dec 1\n"nothing'
    ) in out, out
    out = rk_out(repo, "trail", "--older", "--stage", "S-1")
    assert f"{head}1 (" in out and "  D-1 dec 1\n" in out, out
    data: str = rk_out(repo, "trail", "--older", "--json")
    assert data.endswith(  # the guide cuts the list out: it stays the last one
        '"nothing_before": [{"id": "D-6", "title": "dec 6"}, '
        '{"id": "D-2", "title": "dec 2"}, '
        '{"id": "D-1", "title": "dec 1"}]}\n'), data


def test_settle_none() -> None:
    repo: Path = trail_repo("settle-none")
    one: str = commit(repo, "a")
    put(repo, "two.txt", "1\n")
    two: str = commit(repo, "b")
    three: str = commit(repo, "c")
    out: str = rk_out(repo, "trail", "--settle", f"{one}=none", f"{two}=T-2",
                      f"{three}=none")
    assert "no task needed: 2 commits" in out, out
    assert entry(repo, "T-2").files, "rk trace finds the file"
    before: dict[str, bytes] = ledger_bytes(repo)  # one bad pair: nothing is written
    rk_out(repo, "trail", "--settle", f"{commit(repo, 'x')}=T-1", f"{one}=T-99", rc=1)
    assert ledger_bytes(repo) == before
    git(repo, "reset", "-q", "--hard", "HEAD^")
    e: Any = entry(repo, "E-1")
    assert e.type == "event" and e.commits == [one[:12], three[:12]], e
    assert e.extra["changes"].count(":") == 2 and one[:12] in e.extra["changes"], e
    assert judged(repo) == {
        "a": ([], "none", ""), "b": (["T-2"], "ledger", ""), "c": ([], "none", "")
    }
    four: str = commit(repo, "d")
    assert "no task needed: 1 commit)" in rk_out(
        repo, "trail", "--settle", f"{four}=none"
    )
    # an event logged by mistake and taken back says nothing any more
    rk_out(repo, "set", "T-1", "--link", "E-2")
    assert "  T-1 " not in rk_out(repo, "trail")
    rk_out(repo, "drop", "E-2", "--note", "wrong")
    assert judged(repo)["d"] == NO_TASK and "  T-1 " in rk_out(repo, "trail")
    # a task that only the text of an old commit names is no last word, also when the
    # list of old commits has it
    five: str = commit(repo, "for T-2", args=("--no-verify",))
    store(repo, "E-1", old_commits=f"{five[:12]}:T-2:{key(2)}")
    assert judged(repo)["for T-2"] == (["T-2"], "text", "")
    rk_out(repo, "trail", "--settle", f"{five}=T-3")
    assert judged(repo)["for T-2"] == (["T-3"], "ledger", "")


def test_a_number_that_two_entries_had() -> None:  # T-501, D-642
    """T-2 is one task here and another one on a second computer, whose is the older:
    this one gets T-3. A commit from before the repair that names T-2 can mean either:
    rk trail asks, rk close leaves it out and says so. A later one means today's T-2."""
    before: dict[str, str] = {"GIT_AUTHOR_DATE": "2026-01-02T00:00:00+0000"}
    bare: tuple[str, ...] = ("--no-verify",)  # before the hook wrote ids
    repo: Path = trail_repo("doubled", 2)
    config(repo, trail_since="2026-01-01T00:00:00+00:00")
    one: str = commit(
        repo, "T-2: a", "Task: T-2", args=bare, **before)
    two: str = commit(
        repo, "T-2, T-1: b", "Task: T-1\nTask: T-2", args=bare, **before)
    three: str = commit(
        repo, "T-2: c", "Task: T-2", args=bare, **before)
    four: str = commit(
        repo, "T-2: d", "Task: T-2", args=bare, **before)
    rk_out(repo, "set", "T-2", "--commit", four)  # held: no question
    theirs: dict[str, Any] = json.loads(ledger_lines.read(repo)[1])
    theirs = {k: v for k, v in theirs.items() if k not in ("ids", "sum")}
    theirs = {**theirs, "ts": "2026-01-01T00:00:00+00:00",
              "f": {**theirs["f"], "title": "theirs"}}
    # as git pull leaves it
    ledger_lines.append(repo, *ledger_lines.in_weeks([json.dumps(theirs)]))
    asks: str = "T-2 is one of the two: T-2 or T-3"
    out: str = rk_out(repo, "trail")
    assert '"work 2" (added later) is now T-3' in out, out
    assert f"  {one[:7]} 2026-01-02 T-2: a: {asks}" in out.splitlines(), out
    five: str = commit(repo, "T-2: e", GIT_AUTHOR_DATE="2099-01-02T00:00:00+0000")
    assert judged(repo) == {
        "T-2: a": (["T-2", "T-3"], "gap", asks),
        "T-2, T-1: b": (["T-1", "T-2", "T-3"], "gap", asks),
        "T-2: c": (["T-2", "T-3"], "gap", asks),
        "T-2: d": (["T-3"], "line", ""), "T-2: e": (["T-2"], "line", ""),
    }, judged(repo)
    lone: Any = trail().of_commit(repo, one)  # rk trace HASH asks the same
    assert (lone.tasks, lone.source, lone.why) == (["T-2", "T-3"], "gap", asks), lone
    left: str = (
        f": 3 commits not recorded ({one[:7]}, {two[:7]}, {three[:7]}): {asks}; rk "
        f"trail --settle {one[:7]}=T-"
    )
    for eid, commits in (("T-2", [five]), ("T-3", [four])):
        out = rk_out(repo, "close", eid, *TASK)
        assert f"warning: {eid}{left}{eid[2:]} settles one\n" in out, out
        assert entry(repo, eid).commits == [x[:12] for x in commits], eid
    out = rk_out(repo, "close", "T-1", *TASK)  # no doubt about T-1
    assert "not recorded" not in out and entry(repo, "T-1").commits == [two[:12]], out
    assert judged(repo)["T-2, T-1: b"] == (["T-1", "T-2", "T-3"], "gap", asks)
    rk_out(repo, "trail", "--settle", f"{one}=T-3", f"{two}=T-2", f"{three}=none")
    assert judged(repo) == {
        "T-2: a": (["T-3"], "line", ""), "T-2, T-1: b": (["T-1", "T-2"], "line", ""),
        "T-2: c": ([], "none", ""), "T-2: d": (["T-3"], "line", ""),
        "T-2: e": (["T-2"], "line", ""),
    }, judged(repo)
    out = rk_out(repo, "trail", "--settle", f"{one}=T-2", rc=1)
    assert "settled already (T-3); one more" in out, out
    for eid, commits in (("T-3", [one, four]), ("T-2", [two, five]), ("T-1", [two])):
        assert trail().commits_of(repo, eid) == [x[:7] for x in commits], eid


def test_what_a_commit_means_stands_in_it() -> None:  # T-501, D-658
    """Two entries had T-1. Each commit holds the ledger as its author had it, and
    that says which one it means; only where it does not rk asks."""
    for weekly in (False, True):
        what_a_commit_means(f"inside-{weekly}", weekly)


def what_a_commit_means(name: str, weekly: bool) -> None:
    """The test above; the commits hold weekly files, or one file from before the
    move."""
    repo: Path = trail_repo(name, 0)
    config(repo, trail_since="2026-01-01T00:00:00+00:00")
    git(repo, "config", "grep.lineNumber", "true")
    git(repo, "config", "color.ui", "always")
    a, b, moved, again = two_tasks()

    def held(subject: str, day: int, *lines: dict[str, Any] | str) -> str:
        fill(repo, *lines, weekly=weekly, add=True)
        # git wrote it anew later (a rebase, --amend): the ledger in it may be newer
        late: dict[str, str] = jan(9) if "rebased" in subject else {}
        by: str = "GIT_AUTHOR_DATE"
        when: dict[str, str] = {**jan(day), **late, by: jan(day)[by]}
        line: str = f"Task: {subject.split(':')[0]}"
        return commit(repo, subject, line, args=("--no-verify",), **when)

    asks: tuple[list[str], str, str] = (
        ["T-1", "T-2"], "gap", "T-1 is one of the two: T-1 or T-2"
    )
    a_s, b_s = ((["T-1"], "line", ""), (["T-2"], "line", ""))
    want: dict[str, tuple[list[str], str, str]] = {}
    for subject, day, lines, meant in (
        ("T-1: before, only A's", 3, (a,), a_s),
        ("T-1: before, only B's", 3, (b,), b_s),
        ("T-1: before, both", 3, (a, b), asks),
        ("T-1: before, neither", 3, ("",), asks),
        ("T-1: before, broken", 3, (json.dumps(b)[:-9],), asks),
        ("T-1: after, repaired", 7, (a, b, moved, again), a_s),
        ("T-1: after, not pulled", 7, (b,), asks),
        ("T-1: after, not repaired there", 7, (a, b), asks),
        ("T-1: after, neither", 7, ("",), asks),
        ("T-2: after", 7, (a, b, moved), b_s),
        ("T-3: a number on B only", 7, (b,), b_s),
        ("T-1: before, only A's, rebased", 3, (a,), asks),
        ("T-1: after, not pulled, rebased", 7, (a, b, moved, again), asks),
        ("T-2: after, rebased", 7, (a, b, moved, again), b_s),
    ):
        held(subject, day, *lines)
        want[subject] = meant
    git(repo, "rm", "-q", "-r", "--cached", "pm/ledger.jsonl", *["pm/ledger"] * weekly)
    shutil.rmtree(repo / "pm/ledger", ignore_errors=True)
    (repo / "pm/ledger.jsonl").write_text("")
    commit(repo, "T-1: after, no ledger", **jan(7))
    fill(repo, a, b, moved, again, add=True)
    want["T-1: after, no ledger"] = asks
    assert judged(repo) == want, judged(repo)
    # pm/ is not in git: nobody can have meant an older ledger by it
    git(repo, "rm", "-q", "-r", "--cached", "pm/ledger.jsonl", "pm/ledger")
    assert judged(repo) == {
        **want, "T-1: after, no ledger": a_s, "T-1: after, neither": a_s
    }, judged(repo)


def test_branch_of_two_entries_is_recorded_when_clear() -> None:  # T-501
    """staged, land and close take a branch t/T-1 only for the entry it is clearly of:
    by its name (given after the repair) or by the ledger or the Task: lines in its
    commits. Else they name it and what to do, and record nothing of it."""
    a, b, moved, _ = two_tasks()

    def made(name: str, day: int, then: int, *held: object, line: str = "") -> Path:
        """A repo with a branch t/T-1 of January `day` that has a commit of January
        `then` in which the ledger holds the lines `held`; "now" in its name: already
        the commit it starts from holds them."""
        repo: Path = trail_repo(name, 0)
        config(repo, trail_since="2026-01-01T00:00:00+00:00")
        fill(repo, *(held if "now" in name else ()), add=True)
        commit(repo, "start", **jan(1))
        git(repo, "checkout", "-q", "-b", "t/T-1", **jan(day))
        put(repo, "work.txt", "x\n")
        fill(repo, *held, add=True)
        commit(repo, "work", *([line] if line else []), args=("--no-verify",),
               **jan(then))
        git(repo, "checkout", "-q", "main")
        fill(repo, a, b, moved, add=True)
        commit(repo, "ledger", args=("--no-verify",), **jan(9))
        return repo

    asks: str = (
        "warning: branch t/T-1 may be of T-1 or T-2 (both were T-1), nothing is "
        "recorded from it: git branch -m t/T-1 "
    )
    for name, owner, args in (
        ("clear-now", "T-1", (6, 7, a, b, moved)),
        ("clear-now-clock", "T-1", (4, 7, a, b, moved)),  # the other one's is ahead
        ("window", "", (6, 7, b)),  # crit38 1: repaired there, not pulled here yet
        ("clear-commit", "T-2", (3, 4, b)),
        ("clear-line", "T-2", (3, 7, b)),
        ("unclear", "", (3, 7, b)),
    ):
        repo: Path = made(name, *args, line="Task: T-2" if "line" in name else "")
        for eid in ("T-1", "T-2"):
            out: str = rk_out(repo, "staged", eid, *TASK)
            e: Any = entry(repo, eid)
            got: tuple[str, set[str]] = (e.branch, {str(x["path"]) for x in e.files})
            if eid == owner:
                assert got[0] == "t/T-1" and "work.txt" in got[1], (name, eid, got, out)
            else:
                assert got == ("", set()), (name, eid, got, out)
            way: str = "t/T-2" if eid == "T-2" else "t/T-1-a"
            assert (f"{asks}{way}, or " in out) == (not owner), (name, eid, out)
        out = rk_out(repo, "close", "T-1", *TASK)
        assert ("branch t/T-1 has 1 commit" in out) == (owner == "T-1"), (name, out)
        assert (asks in out) == (not owner), (name, out)
    # rk teardown keeps the branch while either one goes on
    git(repo, "merge", "-q", "--no-ff", "-m", "x", "-X", "ours", "t/T-1")
    out = rk_out(repo, "teardown", "T-1")
    assert "KEEP" in out and "T-2 (staged) works on branch t/T-1" in out, out
    rk_out(repo, "land", "T-2", "--branch", "t/T-1", *TASK)  # named: no question
    assert entry(repo, "T-2").branch == "t/T-1"


def test_close_records_commits_by_itself() -> None:
    repo: Path = trail_repo("records", 5)
    put(repo, "one.txt", "1\n")
    one: str = commit(repo, "T-1: a")
    put(repo, "one.txt", "2\n")
    two: str = commit(repo, "b", "Task: T-1")
    commit(repo, "c")
    out: str = rk_out(repo, "close", "T-1", *TASK)
    e: Any = entry(repo, "T-1")
    assert e.commits == [one[:12], two[:12]] and "warning" not in out, (e.commits, out)
    assert [(x["path"], x["commit"]) for x in e.files] == [
        ("f", one[:12]), ("one.txt", one[:12]), ("one.txt", two[:12])
    ], e.files
    # a debt that a commit names, too
    rk_out(repo, "add", "debt", "x", *TASK)
    repair: str = commit(repo, "repair", "Ledger: DB-1")
    rk_out(repo, "close", "DB-1", *TASK)
    assert entry(repo, "DB-1").commits == [repair[:12]]
    # staged: the branch, and what is on the base already
    put(repo, "early.txt", "1\n")
    early: str = commit(repo, "T-2: early")
    git(repo, "branch", "t/T-2x")  # by its name of no task
    git(repo, "checkout", "-q", "-b", "t/T-2-fix")
    put(repo, "late.txt", "1\n")
    late: str = commit(repo, "late")
    rk_out(repo, "staged", "T-2", *TASK)
    e = entry(repo, "T-2")
    assert e.branch == "t/T-2-fix", e.branch
    assert sorted(e.commits) == sorted([late[:12], early[:12]]), e.commits
    assert {(x["path"], x["commit"]) for x in e.files} == {
        ("late.txt", ""), ("early.txt", early[:12])
    }, e.files
    # landed by a merge: its own commit adds nothing to those it brought in
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "t/T-2-fix")
    assert trailers(repo) == lines_of(repo, "T-2"), message(repo)
    files: list[dict[str, Any]] = e.files
    assert "warning" not in rk_out(repo, "land", "T-2", *TASK)
    e = entry(repo, "T-2")
    assert sorted(e.commits) == sorted([late[:12], early[:12]]) and e.files == files, e
    # a merge that alone names the task
    git(repo, "checkout", "-q", "-b", "feature")
    put(repo, "feature.txt", "1\n")
    commit(repo, "work")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "T-3: feature", "feature")
    rk_out(repo, "close", "T-3", *TASK)
    e = entry(repo, "T-3")
    assert e.commits == [message_hash(repo)] and len(e.files) == 1, e
    # close reads no branch: it warns, as before
    git(repo, "checkout", "-q", "-b", "t/T-4")
    commit(repo, "open work")
    out = rk_out(repo, "close", "T-4", *TASK)
    assert "1 commit that is not on main" in out, out
    assert entry(repo, "T-4").commits == []
    # two branches by name and none is t/T-5: rk names them, and takes the one named
    git(repo, "checkout", "-q", "-b", "t/T-5-a", "main")
    put(repo, "five.txt", "1\n")
    commit(repo, "five")
    git(repo, "branch", "t/T-5-b", "main")
    out = rk_out(repo, "staged", "T-5", *TASK)
    assert "t/T-5-a, t/T-5-b" in out and entry(repo, "T-5").branch == "", out
    rk_out(repo, "start", "T-5", "--branch", "t/T-5-a")
    rk_out(repo, "staged", "T-5", *TASK)
    assert entry(repo, "T-5").branch == "t/T-5-a"
    git(repo, "checkout", "-q", "main")
    # a squash given by hand is where the work landed, not an older form of the branch
    rk_out(repo, "add", "task", "six", *TASK)
    git(repo, "checkout", "-q", "-b", "t/T-6")
    put(repo, "six.txt", "1\n")
    commit(repo, "six")
    rk_out(repo, "staged", "T-6", *TASK)
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--squash", "t/T-6")
    git(repo, "commit", "-q", "--no-verify", "-m", "add the sixth part")
    landed: str = message_hash(repo)
    rk_out(repo, "set", "T-6", "--commit", landed)
    rk_out(repo, "land", "T-6", *TASK)
    assert landed in entry(repo, "T-6").commits, entry(repo, "T-6")
    # given again, whole and after git's short hashes grew, it stands once
    git(repo, "config", "core.abbrev", "9")
    full: str = git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    rk_out(repo, "set", "T-6", "--commit", full, "--commit", full[:9])
    assert sum(full.startswith(x) for x in entry(repo, "T-6").commits) == 1
    # a second project in the same git repo: its commits are its own, with its T-1
    other: Path = repo / "paper"
    ledger_lines.init(other)
    rk_out(other, "add", "task", "theirs", *TASK)
    trail("commit_hook").install_hook(other)  # its trail starts
    put(repo, "x.txt", "1\n")
    commit(repo, "outside paper", "Task: T-1", args=("--no-verify",))
    put(other, "y.txt", "1\n")
    commit(repo, "inside paper", "Task: T-1", args=("--no-verify",))
    rk_out(other, "close", "T-1", *TASK)
    assert len(entry(other, "T-1").commits) == 1, entry(other, "T-1")


def message_hash(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.decode()[:12]


def test_settled_on_two_computers() -> None:
    """Settled, then rebased by the pull before the push: the other computer never had
    the settled commits, and this one loses them. Its git settings are others too."""
    a: Path = trail_repo("pc-a")
    text: list[str] = [f"line {n}" if n % 4 else "" for n in range(60)]
    put(a, "old.txt", "1\n2\n3\n")
    put(a, "edited.txt", "\n".join(text) + "\n")
    put(a, "picture", "\0 1")
    git(a, "add", "pm")
    commit(a, "start", "Task: none")
    hub, b = ROOT[0] / "hub.git", ROOT[0] / "pc-b"
    git(a, "clone", "-q", "--bare", str(a), str(hub))
    git(a, "clone", "-q", str(hub), str(b))
    git(a, "mv", "old.txt", "new.txt")
    text[8], text[20] = "x", "y"
    text[40:44] = ["line 41", "line 41", "", "new"]
    put(a, "edited.txt", "\n".join(text) + "\n")
    put(a, "picture", "\0 2")
    one: str = commit(a, "one")
    put(a, "two.txt", "1\n")
    two: str = commit(a, "two")
    rk_out(a, "trail", "--settle", f"{one}=T-1", f"{two}=none")
    git(a, "add", "pm")
    commit(a, "ledger", "Task: none")
    put(b, "b.txt", "1\n")
    commit(b, "on B", "Task: none")
    git(b, "push", "-q", str(hub), "main")
    git(a, "pull", "-q", "--rebase", str(hub), "main")
    git(a, "push", "-q", str(hub), "main")
    git(b, "pull", "-q", str(hub), "main")
    for key, value in (
        ("diff.noprefix", "true"), ("core.abbrev", "12"), ("diff.context", "0"),
        ("diff.algorithm", "patience"), ("diff.renames", "false"),
        ("diff.interHunkContext", "9"),
    ):  # fmt: skip
        git(b, "config", key, value)
    none: tuple[list[str], str, str] = ([], "none", "")
    want: dict[str, tuple[list[str], str, str]] = {
        "start": none, "on B": none, "one": (["T-1"], "ledger", ""), "two": none,
        "ledger": none,
    }
    assert judged(b) == want, judged(b)
    assert judged(a) == want, judged(a)
    git(a, "reflog", "expire", "--expire=now", "--all")
    git(a, "gc", "-q", "--prune=now")
    for repo in (a, b):
        assert git(repo, "cat-file", "-e", one, ok=False).returncode != 0
        assert judged(repo) == want, judged(repo)
        assert "0 gaps" in rk_out(repo, "trail").splitlines()[0]


def test_staged_and_land_keep_a_settled_commit() -> None:
    repo: Path = trail_repo("settled-staged")
    commit(repo, "start", "Task: none")
    put(repo, "typo.txt", "1\n")
    typo: str = commit(repo, "typo")
    git(repo, "config", "log.diffMerges", "combined")  # no setting changes a print
    merges: list[str] = []
    for name, how in (("merged.txt", "ort"), ("unused.txt", "ours")):
        git(repo, "checkout", "-q", "-b", name, "main")
        put(repo, name, "1\n")
        commit(repo, name, "Task: none")
        git(repo, "checkout", "-q", "main")
        git(repo, "merge", "-q", "--no-ff", "-s", how, "-m", f"merge {name}", name)
        merges.append(message_hash(repo))
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "one.txt", "1\n")
    commit(repo, "one")
    put(repo, "mine.txt", "1\n")
    mine: str = commit(repo, "by hand")
    by_hand: list[str] = [typo, mine, *merges]
    rk_out(repo, "set", "T-1", *(x for h in by_hand for x in ("--commit", h)))
    rk_out(repo, "staged", "T-1", *TASK)
    paths: list[str] = ["merged.txt", "mine.txt", "one.txt", "typo.txt"]
    e: Any = entry(repo, "T-1")
    assert {typo[:12], *merges} <= {*e.commits}, e.commits
    assert sorted(x["path"] for x in e.files) == paths, e.files
    # rebased and staged again: the commit of the branch does not stand there twice
    git(repo, "checkout", "-q", "main")
    commit(repo, "more", "Task: none")
    git(repo, "checkout", "-q", "t/T-1")
    git(repo, "rebase", "-q", "main")
    rk_out(repo, "start", "T-1")
    # an older rk kept no fingerprint of a merge
    marks: list[str] = e.extra["changes"].split(", ")
    assert f"{merges[0]}:" not in marks and f"{merges[1]}:" in marks, marks
    store(repo, "T-1", changes=", ".join(
        x for x in marks if x.partition(":")[0] != merges[0]
    ))
    rk_out(repo, "staged", "T-1", *TASK)
    e = entry(repo, "T-1")
    assert len(e.commits) == 5 and mine[:12] not in e.commits, e.commits
    assert {*merges} <= {*e.commits}, e.commits
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--squash", "t/T-1")
    git(repo, "commit", "-q", "-m", "T-1: landed")
    rk_out(repo, "land", "T-1", *TASK)
    e = entry(repo, "T-1")
    assert typo[:12] in e.commits, e.commits
    assert sorted(x["path"] for x in e.files) == paths, e.files
    assert judged(repo)["typo"][0] == ["T-1"], judged(repo)["typo"]


def test_staged_anew_while_another_computer_adds_a_commit() -> None:
    """One computer rebases the branch and stages it again, the other one gives the task
    a commit of its own: the old rows go and the other's stays, in both orders."""
    a: Path = trail_repo("anew-a", 1)
    commit(a, "start", "Task: none")
    git(a, "checkout", "-q", "-b", "t/T-1")
    put(a, "gone.txt", "1\n")
    put(a, "one.txt", "1\n")
    old: str = commit(a, "one")
    rk_out(a, "staged", "T-1", *TASK)
    b: Path = ROOT[0] / "anew-b"
    shutil.copytree(a, b, ignore=shutil.ignore_patterns(".index"))
    git(a, "checkout", "-q", "main")
    commit(a, "more", "Task: none")
    git(a, "checkout", "-q", "t/T-1")
    git(a, "rebase", "-q", "main")
    git(a, "rm", "-q", "gone.txt")
    new: str = commit(a, "one", args=("--amend",))
    rk_out(a, "start", "T-1")
    rk_out(a, "staged", "T-1", *TASK)
    git(b, "checkout", "-q", "main")
    put(b, "other.txt", "2\n")
    other: str = commit(b, "other")
    rk_out(b, "set", "T-1", "--commit", other)
    lines: list[list[str]] = [ledger_lines.read(x) for x in (a, b)]
    for repo, own, more in ((a, *lines), (b, *lines[::-1])):
        ledger_lines.append(repo, *(x for x in more if x not in own))
        e: Any = entry(repo, "T-1")
        assert old[:12] not in e.commits, e.commits
        assert sorted(e.commits) == sorted([new[:12], other[:12]]), e.commits
        assert sorted((x["path"], x["commit"]) for x in e.files) == [
            ("one.txt", ""), ("other.txt", other[:12]),
        ], e.files
    # HEAD, where an older line has it by fewer digits and git shows more here. The two
    # commits keep their order; of two lines of one second the file says which is first
    git(b, "config", "core.abbrev", "20")
    was: list[str] = entry(b, "T-1").commits
    marks: str = str(entry(b, "T-1").extra["changes"])
    f: list[dict[str, Any]] = entry(b, "T-1").files
    short: list[str] = [other[:7] if x == other[:12] else x for x in was]
    store(b, "T-1", commits=short, changes=marks.replace(
        other[:12], other[:7]
    ), files=[{**x, "commit": x["commit"][:7]} for x in f])
    rk_out(b, "set", "T-1", "--commit", "HEAD")
    e = entry(b, "T-1")
    assert (e.commits, e.extra["changes"]) == (was, marks), e
    assert sorted(map(str, e.files)) == sorted(map(str, f)), e.files
    rk_out(b, "set", "T-1", "--commit-drop", other[:7])
    assert entry(b, "T-1").commits == [new[:12]], entry(b, "T-1")


# ---- T-555: a commit is taken out of an entry ---------------------------------------




def head_part(repo: Path, eid: str) -> str:
    """What rk show says of the entry now, without its history."""
    return rk_out(repo, "show", eid).partition("history:")[0]


def counts(repo: Path, eid: str) -> list[tuple[str, str, int, int, str]]:
    """(status, path, added, removed, commit) of each file row, sorted."""
    return sorted(
        (x["status"], x["path"], x["add"], x["del"], x["commit"])
        for x in entry(repo, eid).files
    )


def store(repo: Path, eid: str, **f: object) -> None:
    """A line as an older kit wrote it."""
    writing_mod.append(repo, lambda state: [session_mod.make_event("lead", "set", eid, f)])


def test_commit_drop() -> None:
    """The commit, its files and its fingerprint are gone wherever the entry is read;
    the other commit's share of the same file stays, and the history keeps all."""
    repo: Path = trail_repo("drop")
    commit(repo, "start", "Task: none")
    put(repo, "one.txt", "1\n2\n")
    one: str = commit(repo, "a")
    put(repo, "one.txt", "1\n3\n4\n")
    put(repo, "two.txt", "1\n")
    two: str = commit(repo, "b")
    rk_out(repo, "set", "T-1", "--commit", one, "--commit", two)
    rk_out(repo, "close", "T-1", *TASK)
    assert "T-1" in rk_out(repo, "trace", "two.txt")
    rk_out(repo, "set", "T-1", "--commit-drop", two[:5].upper())
    e: Any = entry(repo, "T-1")
    assert e.commits == [one[:12]] and e.status == "done", e
    assert counts(repo, "T-1") == [("A", "one.txt", 2, 0, one[:12])]
    assert two[:7] not in head_part(repo, "T-1"), head_part(repo, "T-1")
    assert two[:7] in rk_out(repo, "show", "T-1").partition("history:")[2]
    assert e.extra["changes"].startswith(f"{one[:12]}:"), e.extra
    assert rk_out(repo, "search", "--file", "two.txt") == ""
    assert "T-1" not in rk_out(repo, "trace", "two.txt")
    assert judged(repo)["b"] == NO_TASK and judged(repo)["a"][0] == ["T-1"]
    rk_out(repo, "set", "T-1", "--commit", two)  # on purpose it comes back
    assert entry(repo, "T-1").commits == [one[:12], two[:12]]
    assert len(counts(repo, "T-1")) == 3 and judged(repo)["b"][0] == ["T-1"]
    # old out and new in, in one call; both out; the same one out and in
    rk_out(repo, "set", "T-2", "--commit", one)
    lines: int = len(ledger_lines.read(repo))
    rk_out(repo, "set", "T-2", "--commit-drop", one, "--commit", two)
    assert len(ledger_lines.read(repo)) == lines + 1
    assert entry(repo, "T-2").commits == [two[:12]]
    assert one[:7] not in head_part(repo, "T-2"), head_part(repo, "T-2")
    assert {x[4] for x in counts(repo, "T-2")} == {two[:12]}, counts(repo, "T-2")
    rk_out(repo, "set", "T-2", "--commit-drop", two, "--commit", two)
    assert entry(repo, "T-2").commits == [two[:12]] and len(counts(repo, "T-2")) == 2
    rk_out(repo, "set", "T-1", "--commit-drop", one, "--commit-drop", two)
    assert (entry(repo, "T-1").commits, entry(repo, "T-1").files) == ([], [])
    assert "changes:" not in head_part(repo, "T-1"), head_part(repo, "T-1")
    # rk staged stores the files of the whole branch in one: the other commit's stay
    git(repo, "checkout", "-q", "-b", "t/T-3")
    put(repo, "a.txt", "1\n")
    kept: str = commit(repo, "c")
    put(repo, "b.txt", "1\n")
    out: str = commit(repo, "d")
    rk_out(repo, "staged", "T-3", *TASK)
    assert [x[1] for x in counts(repo, "T-3")] == ["a.txt", "b.txt"]
    rk_out(repo, "set", "T-3", "--commit-drop", out)
    assert counts(repo, "T-3") == [("A", "a.txt", 1, 0, kept[:12])], counts(repo, "T-3")


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    with tempfile.TemporaryDirectory(prefix="rk-test-trail-") as d:
        ROOT[:] = [Path(d).resolve()]
        os.environ["RK_INDEX_DIR"] = str(ROOT[0] / "index")
        os.environ["XDG_CACHE_HOME"] = str(ROOT[0] / "cache")
        for name, fn in tests:
            try:
                fn()
                print(f"PASS {name}")
            except KeyboardInterrupt:
                raise
            except BaseException as e:  # SystemExit from rk too
                failed.append(name)
                print(f"FAIL {name}: {type(e).__name__}: {e}")
                if not isinstance(e, AssertionError):
                    traceback.print_exc(limit=3, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
