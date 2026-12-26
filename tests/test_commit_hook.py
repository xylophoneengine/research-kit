#!/usr/bin/env python3
"""Tests for the lines of a commit message: commit_hook.py and its install, and the
lasting id as the hook writes it and rk trail reads it.
Run: python3 -I test_commit_hook.py (prints PASS/FAIL per test).

Every commit here is a real `git commit` in a throwaway repo; all repos of a run lie
in one temp folder that the run removes."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402
from trail_repos import (  # noqa: E402
    ROOT,
    GIT,
    TASK,
    NO_TASK,
    commit,
    config,
    entry,
    fill,
    git,
    in_weeks,
    jan,
    judged,
    key,
    ledger_line,
    left,
    made,
    message,
    change_mod,
    naming_mod,
    reading_mod,
    writing_mod,
    new_repo,
    put,
    rk,
    rk_out,
    script,
    touch,
    trail,
    trail_repo,
    trailers,
    two_tasks,
)

if TYPE_CHECKING:
    from trail_repos import Read

kit_sync: ModuleType = importlib.import_module("research_kit.scripts.kit.sync")
kit_setup: ModuleType = importlib.import_module("research_kit.scripts.kit.setup")
OWN_HOOK: str = "#!/bin/sh\necho own\n"


def twin(repo: Path, msg: bytes, *conf: str) -> tuple[bytes, bytes]:
    """What git stores for the message `msg` without the hook and with it."""
    out: list[bytes] = []
    for skip in (("--no-verify",), ()):
        git(repo, *conf, "commit", "--allow-empty", *skip, "-F", "-", stdin=msg)
        out.append(git(repo, "cat-file", "commit", "HEAD").stdout.split(b"\n\n", 1)[1])
    return out[0], out[1]


def run(fn: Callable[..., int], *args: object) -> tuple[int, str]:
    buf: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code: int = fn(*args)
    return code, buf.getvalue()


def hook_file(repo: Path) -> Path:
    return repo / ".git/hooks/commit-msg"


def copy_file(repo: Path) -> Path:
    return repo / ".git/research-kit/commit-msg"


# ---- the hook ---------------------------------------------------------------




def test_ids_of_the_first_line() -> None:
    """An id is a word of its own or starts one with a dash, as in a branch name."""
    repo: Path = new_repo("ids", "main")
    for n, (line, want) in enumerate((
        ("T-5x: y", ""), ("T-0: y", ""), ("XT-5: y", ""), ("X-T-5: y", ""),
        ("T-5-fix: y", "5"), ("T-5_a: y", "5"), ("fix (T-5)", "5"), ("y T-5", "5"),
        ("Merge branch 't/T-5-fix'", "5"), ("T-7 and T-7 again", "7"),
        ("T-7,T-8: x", "7 8"), ("T-7 T-8: x", "7 8"), ("T-7/T-8: x", "7 8"),
        ("T-7x, T-8: y", "8"),
    )):  # fmt: skip
        touch(repo, f"g{n}")
        git(repo, "commit", "-m", line)
        got: str = trailers(repo).replace("Task: T-", "").replace("\n", " ")
        assert got == want, (line, message(repo))
    git(repo, "checkout", "-q", "-b", "t/T-9")
    touch(repo, "h")
    git(repo, "commit", "-m", "T-5x: y")  # no id in the line: the branch decides
    assert trailers(repo) == "Task: T-9", message(repo)
    git(repo, "checkout", "-q", "-b", "t/T-9x")  # a branch of no task
    touch(repo, "i")
    git(repo, "commit", "-m", "w")
    assert trailers(repo) == "", message(repo)
    # without an editor git keeps the `#` line, which is the first one
    git(repo, "commit", "--allow-empty", "-m", "#12 T-7: fix", "-m", "T-8 comes later")
    assert trailers(repo) == "Task: T-7", message(repo)


def test_typed_line_is_one_rule_for_hook_and_reader() -> None:
    """TASK_LINE decides in the hook (grep) and in Python alike."""
    rule: re.Pattern[str] = re.compile(trail("commit_hook").TASK_LINE, re.M)
    repo: Path = new_repo("rule-of-line")
    for n, (line, typed) in enumerate((
        ("Task: none", True), ("Task:T-9", True), ("Task: T-9, T-10,T-11", True),
        ("Task: T-9 and more", False), ("Task: T-0", False), ("Task: nonesuch", False),
        ("Task: write the parser", False), ("a Task: T-9", False), ("task: T-9", False),
        ("Task: T-9,", False),
    )):  # fmt: skip
        touch(repo, f"g{n}")
        git(repo, "commit", "-m", "x", "-m", line, "-m", "the end")
        body: str = f"x\n\n{line}\n\nthe end"
        want: str = body if typed else f"{body}\n\nTask: T-5"
        assert message(repo) == want, (line, message(repo))
        assert bool(rule.search(body)) == typed, line


OWN_PARAGRAPH: tuple[str, ...] = (  # no trailers: a blank line, then Task:
    "fix", "fix: typo", "fix\n\nhttps://github.com/a/b/issues/3",
    "fix\n\nstd::move is wrong here", "fix\n\n12:30 run failed",
    "fix\n\nChanges:\n  - a\n  - b", "fix\n\nWhy: a\nand so on", "fix\n\n  Why: a",
    "fix\n\nReviewed-by: a <b>\n\nback\\slash \\n & 'quotes' %s", "fix\n\n1e1\n10",
)  # fmt: skip
TRAILERS: tuple[str, ...] = (  # Task: joins them, so that git still reads them
    "fix\n\nResult:   3 of 4", "fix\n\nReviewed-by: a <b>\n  and more",
    "fix\n\nb\n\nSigned-off-by: a <b>\nCo-authored-by: c <d>",
    "fix\n\nhttps://github.com/a/b/issues/3\nCo-authored-by: c <d>",
    f"fix\n\n(cherry picked from commit {'ab' * 20})",
    "fix\n\nSigned-off-by: a <b>\n[c: a kernel note]\nSigned-off-by: c <d>",
)


def url_is_trailer(repo: Path) -> bool:
    """Whether this git takes a line https://... for a trailer (before 2.56)."""
    text: bytes = b"x\n\nhttps://a\n"
    return git(repo, "interpret-trailers", "--parse", stdin=text).stdout != b""


def test_typed_text_stays_byte_for_byte() -> None:
    repo: Path = new_repo("bytes")
    url: bool = url_is_trailer(repo)
    for text in (*OWN_PARAGRAPH, *TRAILERS):
        joins: bool = text in TRAILERS and (url or "://" not in text)
        gap: bytes = b"" if joins else b"\n"
        for conf in ((), ("-c", "commit.cleanup=verbatim")):
            for msg in (f"{text}\n", text.replace("\n", "\r\n") + "\r\n"):
                bare, got = twin(repo, msg.encode(), *conf)
                assert got == bare + gap + b"Task: T-5\n", (conf, msg, got)
        bare, got = twin(repo, text.encode(), "-c", "commit.cleanup=verbatim")
        assert got == bare + b"\n" + gap + b"Task: T-5\n", got  # it ended without one


COMMENTS: tuple[tuple[str, ...], ...] = (  # how git marks its own lines in the editor
    (), ("-c", "core.commentChar=;"), ("-c", "core.commentString=//"),
)


def test_line_after_any_text_of_the_editor() -> None:
    """git's comments below the text, a diff, CRLF, no newline at the end, two ids."""
    crlf: Path = script(
        "crlf.sh", "#!/bin/sh\n{ printf 'T-7, T-8: x\\r\\n\\r\\nbody\\r\\n'; "
        'cat "$1"; } > "$1.n"\nmv "$1.n" "$1"\n'
    )
    short: Path = script("short.sh", "#!/bin/sh\nprintf typed > \"$1\"\n")
    for n, conf in enumerate(COMMENTS):
        for v in ((), ("-v",)):
            repo: Path = new_repo(f"any{n}{len(v)}")
            git(repo, *conf, "commit", *v, GIT_EDITOR=str(crlf))
            want: str = "T-7, T-8: x\n\nbody\n\nTask: T-7\nTask: T-8"
            assert message(repo) == want, (conf, v, message(repo))
            git(repo, *conf, "commit", *v, "--amend", GIT_EDITOR=str(short))
            assert message(repo) == "typed\n\nTask: T-5", (conf, v, message(repo))
    # the last line stands in the diff too: the removed line " item" reads "- item"
    repo = new_repo("any-diff", hook=False)
    (repo / "f").write_text(" item\n")
    git(repo, "commit", "-a", "-m", "start")
    trail("commit_hook").install_hook(repo)
    (repo / "f").write_text("other\n")
    lists: Path = script(
        "lists.sh", "#!/bin/sh\n{ printf 'typed\\n\\n- item\\n'; cat \"$1\"; }"
        ' > "$1.n"\nmv "$1.n" "$1"\n'
    )
    git(repo, "commit", "-a", "-v", GIT_EDITOR=str(lists))
    assert message(repo) == "typed\n\n- item\n\nTask: T-5", message(repo)
    # an editor that is no program: git's comments are there, as with a real one
    git(repo, "commit", "--amend", "--no-verify", "-m", "x")
    git(repo, "commit", "--amend", GIT_EDITOR=":")
    assert message(repo) == "x\n\nTask: T-5"


def test_unchanged_template_gives_up() -> None:
    """git compares the message with commit.template after the hook."""
    closed: Path = script("closed.sh", "#!/bin/sh\nexit 0\n")
    typing: Path = script(
        "typing2.sh", '#!/bin/sh\n{ echo typed; cat "$1"; } > "$1.n"\nmv "$1.n" "$1"\n'
    )
    for n, (text, want) in enumerate((
        ("Why:\n\nWhat:  \n# a hint\n", "typed\nWhy:\n\nWhat:\n\nTask: T-5"),
        ("# say why\n", "typed\n\nTask: T-5"),
    )):
        repo: Path = new_repo(f"template{n}")
        (repo / "sub").mkdir()
        (repo / "tpl.txt").write_text(text)
        for path in ("tpl.txt", str(repo / "tpl.txt"), f"~/template{n}/tpl.txt"):
            conf: tuple[str, str] = ("-c", f"commit.template={path}")
            for args in ((), ("-v",), ("-s",), ("--no-verify",)):
                r: subprocess.CompletedProcess[bytes] = git(
                    repo / "sub", *conf, "commit", *args, ok=False,
                    GIT_EDITOR=str(closed),
                )
                assert r.returncode != 0 and not made(repo), (text, path, args, r)
        git(repo, *conf, "commit", GIT_EDITOR=str(typing))
        assert message(repo) == want, message(repo)


def test_hook_never_fails() -> None:
    repo: Path = new_repo("detached", "main")
    git(repo, "commit", "-m", "start")
    git(repo, "checkout", "-q", "--detach")
    touch(repo, "g")
    git(repo, "commit", "-m", "x")
    assert message(repo) == "x"
    # a git that fails in the hook, which finds git in GIT_EXEC_PATH first
    repo = new_repo("old-git")
    hit: Path = ROOT[0] / "stub-hit"
    (ROOT[0] / "stub").mkdir()
    for sub, want in (
        ("stripspace", "x"), ("symbolic-ref", "x"), ("config", "x\n\nTask: T-5"),
    ):  # fmt: skip
        script("stub/git", f"#!/bin/sh\nif [ \"$1\" = {sub} ]; then\n  : > '{hit}'\n"
               f"  exit 1\nfi\nunset GIT_EXEC_PATH\nexec '{GIT}' \"$@\"\n")
        git(repo, "commit", "--allow-empty", "-m", "x",
            GIT_EXEC_PATH=str(ROOT[0] / "stub"))
        assert hit.is_file() and message(repo) == want, (sub, message(repo))
        hit.unlink()
    # an awk that stops halfway: the message stays, no file is left behind
    (ROOT[0] / "stub-awk").mkdir()
    script("stub-awk/awk", f"#!/bin/sh\n: > '{hit}'\necho junk\nexit 1\n")
    first: dict[str, str] = {
        "PATH": f"{ROOT[0] / 'stub-awk'}:{ROOT[0] / 'bin'}:/usr/bin:/bin"
    }
    if stand.WINDOWS:  # git.exe puts its own folders before PATH, but not before this
        first = {"GIT_EXEC_PATH": str(ROOT[0] / "stub-awk")}
    git(repo, "commit", "--allow-empty", "-m", "x", **first)
    assert hit.is_file() and message(repo) == "x", message(repo)
    left: list[str] = [p.name for p in (repo / ".git").glob("COMMIT_EDITMSG*")]
    assert left == ["COMMIT_EDITMSG"], left


def test_a_commit_that_leaves_a_week_out_says_so() -> None:
    """A week's file that git does not know is named by each commit, which goes through,
    until it is added, by the command that it prints, from any folder. Nothing is said
    where git ignores pm/ or has no ledger."""
    week: str = "pm/ledger/2026/02-W06-ledger.jsonl"
    for name, ignored, in_git in (
        ("week-new", "", True), ("week-ignored", "pm/\n", False),
        ("week-local", "", False),
    ):
        repo: Path = new_repo(name, "main")
        fill(repo, added("T-7", 7), add=in_git)
        put(repo, ".gitignore", ignored)
        git(repo, "commit", "-m", "start")
        (repo / week).write_text("new\n")
        for args in (("-a",), ("f",)):
            (repo / "f").write_text(f"{args}\n")
            said: bytes = git(repo, "commit", "-m", "x", *args).stderr
            assert (week.encode() in said) is in_git, (name, args, said)
        if in_git:
            (repo / "sub").mkdir()
            git(repo / "sub", *shlex.split(said.decode().split("Run: git ")[1]))
        else:
            git(repo, "add", "-f", "pm/ledger")
        (repo / "f").write_text("last\n")
        for args in (("f",), ()):  # the first leaves the added file out on purpose
            assert git(repo, "commit", "-m", "x", *args).stderr == b"", (name, args)


# ---- install ----------------------------------------------------------------




def test_install_leaves_an_own_hook() -> None:
    t: ModuleType = trail("commit_hook")
    repo: Path = new_repo("own", hook=False)
    hook_file(repo).parent.mkdir(exist_ok=True)
    hook_file(repo).write_text(OWN_HOOK)
    hook_file(repo).chmod(0o755)
    for _ in range(2):  # said each time: only the user can add it
        out: list[str] = t.install_hook(repo)
        assert any(t.CALL in x for x in out), out
        assert hook_file(repo).read_text() == OWN_HOOK
        assert t.hook_state(repo) == ("foreign", hook_file(repo))
    hook_file(repo).write_text(f"{OWN_HOOK}# {t.CALL}\n")  # a comment calls nothing
    assert t.hook_state(repo)[0] == "foreign"
    hook_file(repo).write_text(f"{OWN_HOOK}{t.CALL}\n")  # as printed
    assert t.hook_state(repo)[0] == "ok" and t.install_hook(repo) == []
    git(repo, "commit", "-m", "x")
    assert message(repo) == "x\n\nTask: T-5"
    copy_file(repo).unlink()  # a clone that rk never saw: the line stops no commit
    git(repo, "commit", "--allow-empty", "-m", "y")
    assert message(repo) == "y", message(repo)
    (repo / ".husky/_").mkdir(parents=True)  # husky 9: git runs _, and that the outer
    (repo / ".husky/_/h").write_text("")
    git(repo, "config", "core.hooksPath", ".husky/_")
    assert t.hook_state(repo) == ("foreign", repo / ".husky/commit-msg")


def test_trail_since_once() -> None:
    t: ModuleType = trail("commit_hook")
    repo: Path = new_repo("since", hook=False)
    cfg: Path = repo / "pm/config.json"
    cfg.parent.mkdir()
    cfg.write_text('{"pm": "local", "base": "dev", "own": "gr\u00fc\u00df"}', "utf-8")
    t.install_hook(repo)
    got: dict[str, str] = json.loads(cfg.read_text("utf-8"))
    since: str = got.pop("trail_since")
    assert datetime.fromisoformat(since).tzinfo is not None, since
    assert got == {"pm": "local", "base": "dev", "own": "gr\u00fc\u00df"}, got
    old: str = "2026-01-02T03:04:05+01:00"
    cfg.write_text(json.dumps({**got, "trail_since": old}))
    before: bytes = cfg.read_bytes()
    copy_file(repo).unlink()  # a real second install
    assert t.install_hook(repo) != [] and cfg.read_bytes() == before


# ---- rk init, upgrade, sync, doctor -----------------------------------------



def test_sync_and_doctor_name_an_older_hook() -> None:
    """Both say that the hook is of an older rk, not that it is missing, and what brings
    the new one; rk sync --write then does."""
    repo: Path = new_repo("sync-old", hook=False)
    assert run(kit_setup.cmd_init, repo, ["software"], "full", "user", "local")[0] == 0
    text: str = trail("commit_hook").HOOK
    copy_file(repo).write_text(text + "# as an older rk had it\n")
    code, out = run(rk.ledger.cli.main, ["doctor", "--repo", str(repo)])
    assert code == 0 and "SOFT commit hook of an older rk" in out, out
    assert "rk sync --write" in out and "missing" not in out, out
    assert "get no Task: line" not in out, out  # they get it
    code, out = run(kit_sync.cmd_sync, repo, False, False)
    assert code == 0 and "commit hook: of an older rk (--write" in out, out
    assert "missing" not in out and "up to date" not in out, out
    assert "rerun with --write" in out and copy_file(repo).read_text() != text, out
    assert run(kit_sync.cmd_sync, repo, True, False)[0] == 0
    assert copy_file(repo).read_text() == text
    assert "up to date" in run(kit_sync.cmd_sync, repo, False, False)[1]
    code, out = run(rk.ledger.cli.main, ["doctor", "--repo", str(repo)])
    assert code == 0 and "commit hook" not in out, out
    # git brings no hook into a clone: a session hears it at its start, but nothing of
    # the user's own hook
    for own, told in ((None, 1), (OWN_HOOK, 0), (trail("commit_hook").SHIM, 0)):
        hook_file(repo).unlink(missing_ok=True)
        if own is not None:
            hook_file(repo).write_text(own)
            hook_file(repo).chmod(0o755)
        out = rk_out(repo, "session-start")
        lines: list[str] = [x for x in out.splitlines() if "commit hook" in x]
        assert len(lines) == told, (own, out)
        assert all("rk sync --write" in x for x in lines), lines


def line_of(eid: str, add: dict[str, Any], weekly: bool) -> str:
    """The trailers of a commit of `eid`, whose first line is `add`: in weekly files
    also its id."""
    more: str = f"\nRk-Entry: {eid} {change_mod.line_key(add)}" if weekly else ""
    return f"Task: {eid}{more}"


def test_hook_asks_on_a_branch_of_two_entries() -> None:  # T-501
    """T-1 is another entry since January 5. The hook takes the number of a branch that
    got its name later, else it says which entries it may be. A typed line stands."""
    for weekly in (False, True):
        asks_on_a_branch(f"hook-twice-{weekly}", weekly)


def asks_on_a_branch(name: str, weekly: bool) -> None:
    """The test above, with the ledger in one file or in weekly files."""
    repo: Path = trail_repo(name, 0)
    a, b, moved, _ = two_tasks()
    of_a, of_b = line_of("T-1", a, weekly), line_of("T-2", b, weekly)
    fill(repo, a, b, moved, weekly=weekly)
    config(repo, pm="local")
    commit(repo, "start", **jan(1))
    git(repo, "checkout", "-q", "-b", "t/T-1", **jan(3))

    def said(*parts: str, at: Path = repo) -> tuple[str, str]:
        flags: list[str] = [x for p in parts for x in ("-m", p)]
        err: bytes = git(at, "commit", "--allow-empty", "-q", *flags, **jan(8)).stderr
        return err.decode().strip(), trailers(at)

    asks: str = (
        "rk: no Task: line, branch t/T-1 may be of T-1 or T-2 (both were T-1): git "
        "branch -m t/T-1 t/T-2 (or t/T-1-a) names it, or write a line Task: T-<n>"
    )
    assert said("a") == (asks, "")
    # git's own words for a merge name branches too
    git(repo, "checkout", "-q", "-b", "t/T-7", "main", **jan(7))
    for merged, line in (("t/T-1", ""), ("main", "Task: T-7")):
        if merged == "main":
            git(repo, "checkout", "-q", "main")
            commit(repo, "on main", **jan(7))
            git(repo, "checkout", "-q", "t/T-7")
        done: Any = git(repo, "merge", "--no-ff", "--no-edit", merged, **jan(8))
        assert message(repo).startswith(f"Merge branch '{merged}' into t/T-7")
        assert trailers(repo) == line, (merged, message(repo))
        assert (asks in (done.stdout + done.stderr).decode()) == (not line), done
    git(repo, "checkout", "-q", "t/T-1")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "main", **jan(8))
    assert trailers(repo) == "", message(repo)
    assert said("b", "Task: T-2") == ("", of_b)
    assert said("T-1: c") == ("", "Task: T-1")  # no id: the branch may be of T-2
    git(repo, "checkout", "-q", "-b", "t/T-10", **jan(3))
    assert said("d") == ("", "Task: T-10")  # another number
    git(repo, "checkout", "-q", "t/T-1", **jan(7))
    worktree: Path = ROOT[0] / f"{name}-wt"
    git(repo, "checkout", "-q", "main")
    git(repo, "worktree", "add", "-q", str(worktree), "t/T-1", **jan(7))
    assert said("e", at=worktree) == (asks, "")  # the ledger of the main checkout
    there: Path = ROOT[0] / f"{name}-clone"
    git(ROOT[0], "clone", "-q", str(repo), str(there), **jan(7))
    trail("commit_hook").install_hook(there)
    fill(there, a, b, moved, weekly=weekly)
    git(there, "checkout", "-q", "t/T-1", **jan(7))  # made here now, but not new
    assert said("f", at=there) == (asks, "")
    git(worktree, "branch", "-m", "t/T-1-a", **jan(7))
    assert said("g", at=worktree) == ("", of_a)
    git(worktree, "branch", "-m", "t/T-2", **jan(7))
    assert said("h", at=worktree) == ("", of_b)
    git(repo, "checkout", "-q", "-b", "t/T-1", **jan(6))
    assert said("i") == ("", of_a)
    git(repo, "-c", "core.logAllRefUpdates=false", "checkout", "-q", "-b", "t/T-1-b",
        **jan(6))
    assert "branch t/T-1-b may be of T-1 or T-2" in said("j")[0]  # git does not know


# ---- the hook's second line: the lasting id ---------------------------------


def added(eid: str, n: int, day: int = 1) -> dict[str, Any]:
    """The add of `eid`, which has the id key(n), on January `day`."""
    kind: str = "stage" if eid.startswith("S") else "task"
    line: dict[str, Any] = ledger_line("add", day, type=kind, title=f"entry {n}")
    return {**line, "id": eid, "ids": {eid: key(n)}}


def id_repo(name: str, *lines: dict[str, Any], branch: str = "main") -> Path:
    """A repo with the hook, one commit and a ledger of `lines` in weekly files, which
    are not in git."""
    repo: Path = trail_repo(name, 0)
    fill(repo, *lines)
    commit(repo, "start", **jan(1))
    if branch != "main":
        git(repo, "checkout", "-q", "-b", branch, **jan(1))
    return repo


def of(*ids: tuple[str, int]) -> str:
    """The lines for entries, each (number, n): all Task: lines, then the ids; n is 0
    for a number without one."""
    return "\n".join([
        *(f"Task: {i}" for i, _ in ids if i.startswith("T")),
        *(f"Rk-Entry: {i} {key(n)}" for i, n in ids if n),
    ])


def test_id_of_the_entry() -> None:
    """Below the Task: lines stands the id of each entry, wherever the task came from.
    What was typed stays as it is."""
    repo: Path = id_repo(
        "id", added("T-5", 5), added("T-7", 7, 20), added("T-8", 8, 28), branch="t/T-5"
    )
    for parts, want in (
        (("x",), f"x\n\n{of(('T-5', 5))}"),
        (("T-7, T-8: x",), f"T-7, T-8: x\n\n{of(('T-7', 7), ('T-8', 8))}"),
        (("T-7, T-9: x",), f"T-7, T-9: x\n\n{of(('T-7', 7), ('T-9', 0))}"),
        (("x", "Task: T-7"), f"x\n\n{of(('T-7', 7))}"),
        (("x", "Task: none"), "x\n\nTask: none"), (("x", "Task: T-9"), "x\n\nTask: T-9"),
        (("x", "Task:T-8,T-7\nReviewed-by: a <b>", "end"),
         f"x\n\nTask:T-8,T-7\nRk-Entry: T-7 {key(7)}\nRk-Entry: T-8 {key(8)}\n"
         "Reviewed-by: a <b>\n\nend"),
        (("x", "Task: T-7", "and", "Task: T-8"),
         f"x\n\nTask: T-7\n\nand\n\nTask: T-8\nRk-Entry: T-7 {key(7)}\n"
         f"Rk-Entry: T-8 {key(8)}"),
    ):  # fmt: skip
        commit(repo, *parts)
        assert message(repo) == want, (parts, message(repo))


def squashed(name: str) -> Path:
    """A repo where the branch `work` has commits of T-1 (one with the id of another
    computer), of T-2, and from before there were ids of T-3 and of T-4, which another
    entry had too."""
    repo: Path = id_repo(
        name, added("T-1", 1), added("T-2", 2), added("T-3", 3), added("T-4", 4),
        added("T-4", 44), left("T-4", "T-7", 44, 2), added("T-9", 9), added("S-1", 11),
        added("S-2", 12), added("S-2", 13), branch="work",
    )
    for n, parts in enumerate((
        ("T-1: a",), ("T-1: b",), ("T-2: c", "why:\n\n    Task: T-8"),
        ("T-1: d", f"Task: T-1\nRk-Entry: T-1 {key(77)}"),
    )):
        touch(repo, f"s{n}")
        commit(repo, *parts)
    touch(repo, "old")
    commit(repo, "T-3, T-4: e", "Task: T-3, T-4", args=("--no-verify",))
    git(repo, "checkout", "-q", "main")
    return repo


def test_squash_names_all_its_entries() -> None:
    """git merge --squash: the numbers and ids of the joined commits, each once and as
    they stand there, with git's own text and with -m, beside the task of the first line
    or the branch. A typed line says all about the tasks, a stage stands for all."""
    ones: str = f"Rk-Entry: T-1 {key(1)}\nRk-Entry: T-1 {key(77)}"
    ids: str = f"{ones}\nRk-Entry: T-2 {key(2)}\nRk-Entry: T-3 {key(3)}"
    tasks: str = "Task: T-1\nTask: T-2\nTask: T-3\nTask: T-4"
    nine: str = f"{tasks}\nTask: T-9\n{ids}\nRk-Entry: T-9 {key(9)}"
    for n, (branch, parts, want) in enumerate((
        ("main", (), f"{tasks}\n{ids}"), ("main", ("all of it",), f"{tasks}\n{ids}"),
        ("main", ("T-9: all of it",), nine), ("t/T-9", ("all of it",), nine),
        ("main", ("S-1, T-9: x",), nine),
        ("main", ("x", "Task: T-1"), f"Task: T-1\n{ones}"),
        ("main", ("x", "Task: none"), "Task: none"),
        ("main", ("S-1: the stage",), f"Rk-Entry: S-1 {key(11)}"),
        ("main", ("S-2: two have it",), f"{tasks}\n{ids}"),
    )):
        repo: Path = squashed(f"squash-{n}")
        if branch != "main":
            git(repo, "checkout", "-q", "-b", branch)
        git(repo, "merge", "-q", "--squash", "work")
        flags: list[str] = [x for p in parts for x in ("-m", p)]
        git(repo, "commit", *(flags or ["--no-edit"]))
        assert trailers(repo) == want, (branch, parts, message(repo))
        git(repo, "commit", "--amend", "--no-edit")
        assert trailers(repo) == want, (branch, parts, message(repo))
        commit(repo, "next")  # nothing of the squash is left for it
        assert "T-1" not in message(repo), message(repo)
    repo = squashed("given-up")  # git keeps its text of a squash that was given up
    git(repo, "merge", "-q", "--squash", "work")
    git(repo, "restore", "--staged", "--worktree", ".")
    touch(repo, "other")
    git(repo, "commit", "-m", "T-9: something else")
    assert "T-1" not in message(repo), message(repo)


def test_no_id_above_another_computer_after_many_commits() -> None:
    """The same when main has 60 newer commits, more than the hook looks back."""
    repo: Path = id_repo("id-far", added("T-5", 5), branch="t/T-5")
    theirs: str = with_ids(repo, "theirs", "Task: T-5", f"Rk-Entry: T-5 {key(77)}",
                           **jan(3))
    # their branch merged into a new one of ours, and work on top of that
    git(repo, "checkout", "-q", "-b", "t/T-5-ours", "main", **jan(4))
    for step in (("merge", "--no-ff", "--no-edit", "t/T-5"),
                 ("commit", "--allow-empty", "-m", "x")):
        git(repo, *step, **jan(4))
        assert trailers(repo) == "Task: T-5", message(repo)
    git(repo, "checkout", "-q", "main")
    for n in range(60):
        with_ids(repo, f"main {n}", "Task: none", **jan(5))
    git(repo, "branch", "newest")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "t/T-5", **jan(6))
    assert trailers(repo) == "Task: T-5", message(repo)
    # main merged into their branch, and work on top of that
    git(repo, "checkout", "-q", "t/T-5")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "newest", **jan(6))
    assert git(repo, "rev-parse", "HEAD^").stdout.decode().strip() == theirs
    msg: Path = ROOT[0] / "far-msg"
    for exe in filter(None, map(shutil.which, ("sh", "dash", "bash"))):
        msg.write_text("x\n")
        subprocess.run([exe, str(hook_file(repo)), str(msg)], cwd=repo, check=True)
        assert msg.read_text() == "x\n\nTask: T-5\n", (exe, msg.read_text())


# ---- the reader: the lasting id says which entry ----------------------------




def with_ids(repo: Path, subject: str, *lines: str, **env: str) -> str:
    """A commit whose lines are typed and to which the hook adds nothing."""
    return commit(repo, subject, "\n".join(lines), args=("--no-verify",), **env)


def id_ledger(name: str) -> tuple[Path, str, str, str]:
    """A repo without commits whose ledger has T-1 of A, T-2 of B, which was T-1
    before, and the stage S-1; and the ids of the three."""
    repo: Path = trail_repo(name, 0)
    config(repo, trail_since="2026-01-01T00:00:00+00:00")
    a, b, moved, _ = two_tasks()
    stage: dict[str, Any] = {
        **a, "id": "S-1", "f": {**a["f"], "type": "stage", "title": "01-software-x"}
    }
    one, two, three = map(change_mod.line_key, (a, b, stage))
    # as the move writes it: it keeps `lines` and gets `ids`
    fill(repo, a, b, {**moved, "ids": {"T-1": two}}, stage)
    return repo, one, two, three


def test_the_id_wins_over_the_number() -> None:
    """The lasting id says which entry a number means, whatever its number is now,
    and that this ledger lacks it. Without one everything is as it was."""
    repo, a, b, stage = id_ledger("by-id")
    held: str = with_ids(repo, "held", "Task: T-1", f"Rk-Entry: T-1 {key(5)}", **jan(3))
    rk_out(repo, "set", "T-2", "--commit", held)
    asks: tuple[list[str], str, str] = (
        ["T-1", "T-2"], "gap", "T-1 is one of the two: T-1 or T-2"
    )
    lacks: str = "T-1 (00000000...) is not in the ledger"
    want: dict[str, tuple[list[str], str, str]] = {"held": (["T-2"], "ledger", "")}
    for subject, lines, meant in (
        ("of a", ("Task: T-1", f"Rk-Entry: T-1 {a}"), (["T-1"], "line", "")),
        ("of b", ("Task: T-1", f"Rk-Entry: T-1 {b}"), (["T-2"], "line", "")),
        ("only on B", ("Task: T-3", f"Rk-Entry: T-3 {b}"), (["T-2"], "line", "")),
        ("both", ("Task: T-1", f"Rk-Entry: T-1 {b}", f"Rk-Entry: T-1 {a}"),
         (["T-2", "T-1"], "line", "")),
        ("elsewhere", ("Task: T-1", f"Rk-Entry: T-1 {key(5)}"), ([], "gap", lacks)),
        ("no id", ("Task: T-1",), asks),
        ("joined", ("Task: T-2", "", "Task: T-1", f"Rk-Entry: T-1 {a}"),
         (["T-2", "T-1"], "line", "")),
        ("stage", (f"Rk-Entry: S-1 {stage}",), (["S-1"], "line", "")),
        ("typed none", ("Task: none", f"Rk-Entry: T-1 {a}"), ([], "none", "")),
        ("line taken out", (f"Rk-Entry: T-1 {a}",), NO_TASK),
        ("half an id", ("Task: T-2", f"Rk-Entry: T-2 {b[:15]}"), (["T-2"], "line", "")),
    ):
        with_ids(repo, subject, *lines, **jan(3))
        want[subject] = meant
    assert judged(repo) == want, judged(repo)
    assert judged(repo, True) == want
    # entries folded from the lines, as while a command writes, and no index at hand
    folded: Any = dict(reading_mod.load(repo))
    for index in (reading_mod.opened, lambda repo: None):
        with mock.patch.object(reading_mod, "opened", index):
            found: list[Any] = trail().commits(repo, folded)
        assert {c.subject: (c.tasks, c.source, c.why) for c in found} == want


# ---- the list of old commits ------------------------------------------------




def log_old_commits(repo: Path) -> Any:
    """Logs the list of old commits, as the move to weekly files does; the answer of
    `old_commits`."""
    out: list[Any] = []

    def build(state: Any) -> list[Any]:
        out.append(trail().old_commits(repo, state))
        return [out[0].line] if out[0].line else []

    writing_mod.append(repo, build)
    return out[0]


def test_list_of_old_commits() -> None:
    """Each commit that names an entry by its number alone is listed once, one that may
    mean two entries with both ids. Nothing that rk says of a commit changes by it, and
    it no longer hangs on when the trail started."""
    repo, a, b, _ = id_ledger("old-list")
    config(repo, trail_since="2026-01-04T00:00:00+00:00")
    text: str = with_ids(repo, "T-2: in the text", **jan(2))
    doubt: str = with_ids(repo, "T-1: which", **jan(2))
    line: str = with_ids(repo, "x", "Task: T-2, T-1", **jan(3))
    with_ids(repo, "an id", "Task: T-1", f"Rk-Entry: T-1 {a}", **jan(8))
    held: str = with_ids(repo, "held", "Task: T-2", **jan(8))
    rk_out(repo, "set", "T-2", "--commit", held)
    for lines in (("Task: none",), ("Task: T-99",), ()):
        with_ids(repo, f"nothing {len(lines)} {lines}", *lines, **jan(8))
    git(repo, "checkout", "-q", "-b", "t/T-2")
    branch: str = with_ids(repo, "on a branch", "Task: T-2", **jan(8))
    git(repo, "checkout", "-q", "main")
    before: Any = judged(repo, True)
    got: Any = log_old_commits(repo)
    assert (got.listed, got.doubtful, got.without) == (4, 2, 2), got
    e: Read = entry(repo, got.line["id"])
    assert (e.type, e.status) == ("event", "done") and e.desc, e
    assert sorted(e.extra["old_commits"].split(", ")) == sorted([
        f"{text[:12]}:T-2:{b}", f"{doubt[:12]}:T-1:{a}|{b}",
        f"{line[:12]}:T-2:{b}", f"{line[:12]}:T-1:{a}|{b}",
        f"{branch[:12]}:T-2:{b}",
    ]), e.extra
    assert judged(repo, True) == before
    assert log_old_commits(repo).line is None
    config(repo, trail_since="2020-01-01T00:00:00+00:00")
    assert judged(repo) == before
    rk_out(repo, "trail", "--settle", f"{doubt}=T-1")
    assert judged(repo)["T-1: which"] == (["T-1"], "ledger", "")
    rk_out(repo, "drop", e.id, "--note", "n", "--desc", "d")
    assert judged(repo)["T-2: in the text"] == NO_TASK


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
