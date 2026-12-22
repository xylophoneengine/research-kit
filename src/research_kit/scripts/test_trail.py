#!/usr/bin/env python3
"""Tests for trail.py. Run: python3 -I test_trail.py (prints PASS/FAIL per test).

Every commit here is a real `git commit` in a throwaway repo; all repos of a run lie
in one temp folder that the run removes."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from datetime import datetime
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType

# -I drops the script dir from sys.path, so load rk.py by path.
_spec: ModuleSpec | None = importlib.util.spec_from_file_location(
    "rk", Path(__file__).with_name("rk.py")
)
assert _spec is not None and _spec.loader is not None
rk: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rk)

for _var in rk.ledger.GIT_LOCAL_ENV:  # the suite may run inside a git hook
    os.environ.pop(_var, None)
# no config of this computer (a global core.hooksPath), here and in trail.py's calls
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
os.environ["RK_HARNESS"] = "claude-code"

ROOT: list[Path] = []  # the run's temp folder, set by main()
GIT: str = shutil.which("git") or "git"
OWN_HOOK: str = "#!/bin/sh\necho own\n"


def trail() -> ModuleType:
    """trail.py, loaded in each test: a missing file fails them one by one."""
    return rk._load_sibling("rk_trail", "trail.py")


def script(name: str, text: str) -> Path:
    """An executable file in the run's folder."""
    path: Path = ROOT[0] / name
    path.write_text(text)
    path.chmod(0o755)
    return path


def git(
    repo: Path, *args: str, ok: bool = True, stdin: bytes = b"", **env: str
) -> subprocess.CompletedProcess[bytes]:
    """git as a program with a bare PATH runs it: git and the system tools, no rk."""
    bare: Path = ROOT[0] / "bin"
    if not bare.is_dir():
        bare.mkdir()
        script("bin/git", f"#!/bin/sh\nexec '{GIT}' \"$@\"\n")
    path: str = f"{bare}:/usr/bin:/bin"
    assert shutil.which("rk", path=path) is None, "rk is on the bare PATH"
    r: subprocess.CompletedProcess[bytes] = subprocess.run(
        ["git", "-c", "user.name=tester", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=repo, input=stdin, capture_output=True,
        env={"PATH": path, "HOME": str(ROOT[0]), "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": os.devnull, **env},
    )  # fmt: skip
    assert not ok or r.returncode == 0, (args, r.stdout, r.stderr)
    return r


def new_repo(name: str, branch: str = "t/T-5", hook: bool = True) -> Path:
    """A git repo on `branch` with one staged file; `hook`: rk's hook in it."""
    repo: Path = ROOT[0] / name
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    touch(repo, "f")
    if hook:
        trail().install_hook(repo)
    return repo


def touch(repo: Path, name: str) -> None:
    (repo / name).write_text(f"{name}\n")
    git(repo, "add", name)


def message(repo: Path) -> str:
    return git(repo, "log", "-1", "--format=%B").stdout.decode().strip()


def trailers(repo: Path) -> str:
    """What git itself reads as the trailers of HEAD."""
    return git(repo, "log", "-1", "--format=%(trailers)").stdout.decode().strip()


def twin(repo: Path, msg: bytes, *conf: str) -> tuple[bytes, bytes]:
    """What git stores for the message `msg` without the hook and with it."""
    out: list[bytes] = []
    for skip in (("--no-verify",), ()):
        git(repo, *conf, "commit", "--allow-empty", *skip, "-F", "-", stdin=msg)
        out.append(git(repo, "cat-file", "commit", "HEAD").stdout.split(b"\n\n", 1)[1])
    return out[0], out[1]


def made(repo: Path) -> bool:
    return git(repo, "rev-parse", "-q", "--verify", "HEAD", ok=False).returncode == 0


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


def test_line_from_branch() -> None:
    repo: Path = new_repo("branch")
    git(repo, "commit", "-m", "x")
    assert message(repo) == "x\n\nTask: T-5" and trailers(repo) == "Task: T-5"


def test_line_from_a_longer_branch_name() -> None:
    """The line holds an id, never the rest of the branch name."""
    for name, branch, want in (
        ("long1", "t/T-5-fix", "x\n\nTask: T-5"),
        ("long2", "t/T-50", "x\n\nTask: T-50"),
        ("long3", "t/T-0", "x"),
        ("long4", "feat/T-5", "x"),
        ("long5", "t/T-5x", "x"),
        ("long6", "t/T-50-6x", "x\n\nTask: T-50"),
    ):
        repo: Path = new_repo(name, branch)
        git(repo, "commit", "-m", "x")
        assert message(repo) == want, (branch, message(repo))


def test_line_from_first_line() -> None:
    repo: Path = new_repo("first", "main")
    git(repo, "commit", "-m", "T-7, T-8: x", "-m", "T-9 comes later")
    assert trailers(repo) == "Task: T-7\nTask: T-8", message(repo)
    touch(repo, "g")
    git(repo, "commit", "-m", "x", "-m", "T-9 comes later")
    assert message(repo) == "x\n\nT-9 comes later"
    touch(repo, "h")
    git(repo, "commit", "-m", "DT-7 and X-T-8 and T-0 and AT-9")
    assert "Task:" not in message(repo), message(repo)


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


def test_first_line_wins_over_the_branch() -> None:
    repo: Path = new_repo("wins")
    git(repo, "commit", "-m", "T-7: x")
    assert trailers(repo) == "Task: T-7", message(repo)


def test_merge_commit_names_the_task_of_its_branch() -> None:
    repo: Path = new_repo("merge", "main")
    git(repo, "commit", "-m", "start")
    git(repo, "checkout", "-q", "-b", "t/T-5")
    touch(repo, "g")
    git(repo, "commit", "-m", "x")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "--no-ff", "--no-edit", "t/T-5")
    assert trailers(repo) == "Task: T-5", message(repo)


def test_typed_line_stays() -> None:
    repo: Path = new_repo("typed")
    tails: tuple[tuple[str, ...], ...] = (
        ("Task: none",), ("Task: T-9",), ("Task: T-9\nReviewed-by: a <b>",),
        ("Task: none", "Reviewed-by: a <b>"),  # its own paragraph, as agents write it
    )
    for n, tail in enumerate(tails):
        touch(repo, f"g{n}")
        git(repo, "commit", *(x for part in ("x", *tail) for x in ("-m", part)))
        assert message(repo) == "\n\n".join(("x", *tail)), message(repo)


def test_typed_line_is_one_rule_for_hook_and_reader() -> None:
    """TASK_LINE decides in the hook (grep) and in Python alike."""
    rule: re.Pattern[str] = re.compile(trail().TASK_LINE, re.M)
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


def test_scissors_in_the_text_cut_nothing() -> None:
    """Only git's own line (24 dashes on each side) starts the diff of commit -v."""
    repo: Path = new_repo("scissors")
    for n, line in enumerate(("cut here - >8 -", "a  >8 ", "x ---- >8 ----")):
        touch(repo, f"g{n}")
        git(repo, "commit", "-m", "x", "-m", line, "-m", "Task: none")
        assert "T-5" not in message(repo), message(repo)


def test_line_joins_other_trailers() -> None:
    repo: Path = new_repo("joins")
    git(repo, "commit", "-m", "x", "-m", "Reviewed-by: a <b>")
    assert trailers(repo) == "Reviewed-by: a <b>\nTask: T-5", message(repo)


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


def test_typed_text_stays_byte_for_byte() -> None:
    repo: Path = new_repo("bytes")
    for text in (*OWN_PARAGRAPH, *TRAILERS):
        gap: bytes = b"" if text in TRAILERS else b"\n"
        for conf in ((), ("-c", "commit.cleanup=verbatim")):
            for msg in (f"{text}\n", text.replace("\n", "\r\n") + "\r\n"):
                bare, got = twin(repo, msg.encode(), *conf)
                assert got == bare + gap + b"Task: T-5\n", (conf, msg, got)
        bare, got = twin(repo, text.encode(), "-c", "commit.cleanup=verbatim")
        assert got == bare + b"\n" + gap + b"Task: T-5\n", got  # it ended without one


def test_git_still_reads_the_other_trailers() -> None:
    repo: Path = new_repo("read")
    for text in TRAILERS:
        bare, got = twin(repo, text.encode())
        was, now = (
            git(repo, "interpret-trailers", "--parse", stdin=x).stdout
            for x in (bare, got)
        )
        assert now == was + b"Task: T-5\n", (text, was, now)
        assert was or "cherry" in text, text  # --parse never prints that line


def test_trailer_settings_change_nothing() -> None:
    repo: Path = new_repo("settings")
    for conf in (
        ("trailer.where=start",), ("trailer.separators==",),
        ("trailer.ifmissing=doNothing",),
        ("trailer.sign.key=Signed-off-by: ", "trailer.sign.command=echo z"),
    ):  # fmt: skip
        flags: list[str] = [x for c in conf for x in ("-c", c)]
        bare, got = twin(repo, b"fix\n\nReviewed-by: a <b>\n", *flags)
        assert got == bare + b"Task: T-5\n", (conf, got)


def test_line_ends_a_body_with_a_rule() -> None:
    """A line of dashes is text, not the start of a patch: the line stays last, where
    git reads it as a trailer."""
    repo: Path = new_repo("rule")
    git(repo, "commit", "-m", "x", "-m", "a\n---\nb")
    assert message(repo) == "x\n\na\n---\nb\n\nTask: T-5"
    assert trailers(repo) == "Task: T-5"
    git(repo, "commit", "--amend", "--no-edit")
    assert message(repo).count("Task:") == 1, message(repo)


def test_nothing_known_passes() -> None:
    repo: Path = new_repo("typo", "main")
    git(repo, "commit", "-m", "typo")
    assert message(repo) == "typo"


COMMENTS: tuple[tuple[str, ...], ...] = (  # how git marks its own lines in the editor
    (), ("-c", "core.commentChar=;"), ("-c", "core.commentString=//"),
)


def test_line_from_the_editor() -> None:
    editor: Path = script(
        "typing.sh", '#!/bin/sh\n{ echo typed; cat "$1"; } > "$1.n"\nmv "$1.n" "$1"\n'
    )
    for n, conf in enumerate(COMMENTS):
        for v in ((), ("-v",)):
            repo: Path = new_repo(f"editor{n}{len(v)}")
            git(repo, *conf, "commit", *v, GIT_EDITOR=str(editor))
            assert message(repo) == "typed\n\nTask: T-5", (conf, v, message(repo))


def test_empty_message_gives_up() -> None:
    editor: Path = script("nothing.sh", "#!/bin/sh\nexit 0\n")
    for n, conf in enumerate(COMMENTS):
        for v in ((), ("-v",)):
            repo: Path = new_repo(f"empty{n}{len(v)}")
            r: subprocess.CompletedProcess[bytes] = git(
                repo, *conf, "commit", *v, ok=False, GIT_EDITOR=str(editor)
            )
            assert r.returncode != 0 and not made(repo), (conf, v, r)
            assert b"empty commit message" in r.stderr, r.stderr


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
    trail().install_hook(repo)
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


def test_sign_off_alone_gives_up() -> None:
    """`git commit -s`: to git a message of Signed-off-by: lines only is empty."""
    closed: Path = script("closed.sh", "#!/bin/sh\nexit 0\n")
    repo: Path = new_repo("signed")
    for args in (("-s",), ("-s", "-v"), ("-s", "--no-verify")):
        r: subprocess.CompletedProcess[bytes] = git(
            repo, "commit", *args, ok=False, GIT_EDITOR=str(closed)
        )
        assert r.returncode != 0 and not made(repo), (args, message(repo))
    git(repo, "commit", "-s", "-m", "x")
    signed: str = "Signed-off-by: tester <t@example.invalid>"
    assert message(repo) == f"x\n\n{signed}\nTask: T-5", message(repo)


def test_first_line_that_starts_with_a_hash() -> None:
    """Without an editor, and with commit.cleanup=scissors, git keeps `#` lines."""
    repo: Path = new_repo("hash")
    for parts, want in (
        (("#12 fix", "T-9 comes later"), "T-5"), (("#12 T-7: fix", "b"), "T-7"),
        (("x", "# end"), "T-5"),
    ):  # fmt: skip
        flags: list[str] = [x for p in parts for x in ("-m", p)]
        git(repo, "commit", "--allow-empty", *flags)
        assert message(repo) == "\n\n".join((*parts, f"Task: {want}")), message(repo)
    typed: Path = script(
        "hash.sh", "#!/bin/sh\n{ printf '#12 fix\\n\\nT-9 comes later\\n\\n# end\\n'; "
        'cat "$1"; } > "$1.n"\nmv "$1.n" "$1"\n'
    )
    touch(repo, "g")
    git(repo, "-c", "commit.cleanup=scissors", "commit", GIT_EDITOR=str(typed))
    want = "#12 fix\n\nT-9 comes later\n\n# end\n\nTask: T-5"
    assert message(repo) == want, message(repo)
    # only `#` lines: with --cleanup=strip git gives up, so the hook adds nothing
    old: str = git(repo, "rev-parse", "HEAD").stdout.decode()
    r: subprocess.CompletedProcess[bytes] = git(
        repo, "commit", "--allow-empty", "--cleanup=strip", "-m", "#12 fix", ok=False
    )
    assert r.returncode != 0
    assert git(repo, "rev-parse", "HEAD").stdout.decode() == old
    git(repo, "commit", "--allow-empty", "-m", "#12 fix")
    assert message(repo) == "#12 fix"


def test_worktree_rebase_amend() -> None:
    repo: Path = new_repo("wt-main", "main")
    git(repo, "commit", "-m", "start")
    wt: Path = ROOT[0] / "wt-linked"
    git(repo, "worktree", "add", "-q", "-b", "t/T-5", str(wt))
    touch(wt, "g")
    git(wt, "commit", "-m", "x")
    assert message(wt) == "x\n\nTask: T-5"
    touch(repo, "h")
    git(repo, "commit", "-m", "more")
    git(wt, "rebase", "-q", "main")
    assert message(wt) == "x\n\nTask: T-5"
    git(wt, "commit", "--amend", "--no-edit")
    assert message(wt) == "x\n\nTask: T-5"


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
    git(repo, "commit", "--allow-empty", "-m", "x",
        PATH=f"{ROOT[0] / 'stub-awk'}:{ROOT[0] / 'bin'}:/usr/bin:/bin")
    assert hit.is_file() and message(repo) == "x", message(repo)
    left: list[str] = [p.name for p in (repo / ".git").glob("COMMIT_EDITMSG*")]
    assert left == ["COMMIT_EDITMSG"], left


def test_message_in_another_encoding() -> None:
    repo: Path = new_repo("latin", "main")
    r: subprocess.CompletedProcess[bytes] = git(
        repo, "-c", "i18n.commitEncoding=latin1", "commit", "-F", "-",
        stdin="T-7: gr\u00fc\u00dfe\n\n\u00e4\n".encode("latin-1"), LANG="en_US.UTF-8",
    )
    assert message(repo) == "T-7: gr\u00fc\u00dfe\n\n\u00e4\n\nTask: T-7", message(repo)
    assert r.stderr == b"", r.stderr


def test_other_shells() -> None:
    repo: Path = new_repo("shells", hook=False)
    hook: Path = script("shells-hook", trail().HOOK)
    msg: Path = ROOT[0] / "shells-msg"
    for name in ("sh", "dash", "bash", "ksh", "busybox"):
        exe: str | None = shutil.which(name)
        if exe is None:
            continue
        msg.write_text("T-7, T-8: x\n")
        r: subprocess.CompletedProcess[bytes] = subprocess.run(
            [exe, *(["sh"] if name == "busybox" else []), str(hook), str(msg)],
            cwd=repo, capture_output=True,
        )
        assert (r.returncode, r.stderr) == (0, b""), (name, r)
        assert msg.read_text() == "T-7, T-8: x\n\nTask: T-7\nTask: T-8\n", name


def test_this_repos_hook_is_the_same_text() -> None:
    """This repo sets core.hooksPath: its tracked hook works without rk, and there is
    one text."""
    own: Path = Path(__file__).resolve().parents[3] / "scripts/githooks/commit-msg"
    assert own.read_text() == trail().HOOK
    assert os.access(own, os.X_OK), "not executable: git ignores it"


# ---- install ----------------------------------------------------------------


def test_install() -> None:
    t: ModuleType = trail()
    repo: Path = new_repo("install", hook=False)
    assert t.hook_state(repo) == ("missing", hook_file(repo))
    out: list[str] = t.install_hook(repo)
    assert any(".git/hooks/commit-msg" in x for x in out), out
    assert os.access(hook_file(repo), os.X_OK)
    assert copy_file(repo).read_text() == t.HOOK
    assert t.hook_state(repo) == ("ok", hook_file(repo))
    before: list[bytes] = [
        p.read_bytes()
        for p in (hook_file(repo), copy_file(repo), repo / "pm/config.json")
    ]
    assert t.install_hook(repo) == []
    assert before == [
        p.read_bytes()
        for p in (hook_file(repo), copy_file(repo), repo / "pm/config.json")
    ]


def test_install_from_a_subfolder_and_a_worktree() -> None:
    t: ModuleType = trail()
    repo: Path = new_repo("where", "main", hook=False)
    git(repo, "commit", "-m", "start")
    wt: Path = ROOT[0] / "where-wt"
    git(repo, "worktree", "add", "-q", "-b", "t/T-5", str(wt))
    (repo / "sub").mkdir()
    for at in (repo / "sub", wt):
        assert t.hook_state(at) == ("missing", hook_file(repo)), at
    t.install_hook(wt)
    for at in (repo, repo / "sub", wt):
        assert t.hook_state(at) == ("ok", hook_file(repo)), at


def test_install_leaves_an_own_hook() -> None:
    t: ModuleType = trail()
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


def test_install_leaves_a_hooks_path() -> None:
    t: ModuleType = trail()
    repo: Path = new_repo("path", hook=False)
    git(repo, "config", "core.hooksPath", "own/hooks")
    want: Path = repo / "own/hooks/commit-msg"
    assert t.hook_state(repo) == ("foreign", want)
    out: list[str] = t.install_hook(repo)
    assert any(t.CALL in x and str(want) in x for x in out), out
    assert not (repo / "own").exists() and not hook_file(repo).exists()
    want.parent.mkdir(parents=True)
    want.write_text(t.HOOK)  # the text itself, as in this repo
    want.chmod(0o755)
    assert t.hook_state(repo) == ("ok", want)


def test_added_line_never_stops_a_commit() -> None:
    """A tracked or a global hook with rk's line reaches clones rk never saw: no copy
    is there."""
    t: ModuleType = trail()
    assert t.CALL == (
        'sh "$(git rev-parse --git-common-dir)/research-kit/commit-msg" "$1" '
        "2>/dev/null || :"
    )
    for n, (head, tail) in enumerate((
        ("", ""), ("set -e\n", ""), ("", ": > ran\n"), ("set -e\n", ": > ran\n")
    )):
        repo: Path = new_repo(f"clone{n}", hook=False)
        hook_file(repo).parent.mkdir(exist_ok=True)
        hook_file(repo).write_text(f"#!/bin/sh\n{head}{t.CALL}\n{tail}")
        hook_file(repo).chmod(0o755)
        assert t.hook_state(repo)[0] == "missing"  # rk sync --write brings the copy
        r: subprocess.CompletedProcess[bytes] = git(repo, "commit", "-m", "x")
        assert message(repo) == "x" and r.stderr == b"", (head, r.stderr)
        assert (repo / "ran").exists() == bool(tail), "the user's own part did not run"
        t.install_hook(repo)
        git(repo, "commit", "--amend", "--no-edit")
        assert message(repo) == "x\n\nTask: T-5", (head, message(repo))


def test_install_renews_an_older_text() -> None:
    t: ModuleType = trail()
    repo: Path = new_repo("older")
    copy_file(repo).write_text("#!/bin/sh\n# an older kit\n")
    assert t.hook_state(repo)[0] == "missing"
    t.install_hook(repo)
    assert copy_file(repo).read_text() == t.HOOK and t.hook_state(repo)[0] == "ok"
    hook_file(repo).chmod(0o644)  # git skips such a file
    assert t.hook_state(repo)[0] == "missing"
    t.install_hook(repo)
    assert t.hook_state(repo)[0] == "ok"


def test_install_without_git() -> None:
    t: ModuleType = trail()
    repo: Path = ROOT[0] / "no-git"
    repo.mkdir()
    assert t.hook_state(repo) == ("no-git", None)
    assert t.install_hook(repo) == [] and list(repo.iterdir()) == []


def test_install_that_cannot_write_says_so() -> None:
    t: ModuleType = trail()
    repo: Path = new_repo("readonly", hook=False)
    copy_file(repo).parent.write_text("a file where the folder goes\n")
    out: list[str] = t.install_hook(repo)
    assert len(out) == 1 and "not installed" in out[0], out
    assert not hook_file(repo).exists() and not (repo / "pm/config.json").exists()


def test_trail_since_once() -> None:
    t: ModuleType = trail()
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


def test_trail_since_of_a_worktree_goes_to_the_main_checkout() -> None:
    """pm/ is local only: a linked worktree has none and gets none."""
    repo: Path = new_repo("since-main", "main", hook=False)
    git(repo, "commit", "-m", "start")
    (repo / "pm").mkdir()
    (repo / "pm/ledger.jsonl").write_text("")
    (repo / "pm/config.json").write_text('{"pm": "local"}')
    wt: Path = ROOT[0] / "since-wt"
    git(repo, "worktree", "add", "-q", "-b", "t/T-5", str(wt))
    trail().install_hook(wt)
    assert not (wt / "pm").exists()
    assert "trail_since" in json.loads((repo / "pm/config.json").read_text())


# ---- rk init, upgrade, sync, doctor -----------------------------------------

MISSING: str = "commit hook: missing (--write installs it)"


def forget_hook(repo: Path) -> None:
    """The clone as one of an older kit: no hook, no copy, no trail_since."""
    hook_file(repo).unlink()
    copy_file(repo).unlink()
    cfg: Path = repo / "pm/config.json"
    old: dict[str, str] = json.loads(cfg.read_text())
    old.pop("trail_since")
    cfg.write_text(json.dumps(old))


def test_init_and_upgrade_install() -> None:
    repo: Path = new_repo("init", hook=False)
    code, out = run(rk.cmd_init, repo, ["software"], "light", "user", "local")
    assert code == 0 and ".git/hooks/commit-msg" in out, out
    assert trail().hook_state(repo)[0] == "ok"
    assert json.loads((repo / "pm/config.json").read_text())["pm"] == "local"
    forget_hook(repo)
    code, out = run(rk.cmd_upgrade, repo)
    assert code == 0 and trail().hook_state(repo)[0] == "ok", out


def test_sync_installs_with_write() -> None:
    repo: Path = new_repo("sync", hook=False)
    assert run(rk.cmd_init, repo, ["software"], "full", "user", "local")[0] == 0
    code, out = run(rk.cmd_sync, repo, False, False)
    assert code == 0 and "up to date" in out and "commit hook" not in out, out
    forget_hook(repo)
    code, out = run(rk.cmd_sync, repo, False, False)
    assert code == 0 and MISSING in out and "up to date" not in out, out
    assert "rerun with --write" in out and not hook_file(repo).exists(), out
    code, out = run(rk.cmd_sync, repo, True, False)
    assert code == 0 and MISSING not in out and ".git/hooks/commit-msg" in out, out
    assert trail().hook_state(repo)[0] == "ok"
    assert "up to date" in run(rk.cmd_sync, repo, True, False)[1]


def test_sync_refused_installs_nothing() -> None:
    repo: Path = new_repo("refused", hook=False)
    assert run(rk.cmd_init, repo, ["software"], "full", "user", "local")[0] == 0
    forget_hook(repo)
    agents: Path = repo / "AGENTS.md"
    agents.write_text("A line of my own.\n" + agents.read_text())
    code, out = run(rk.cmd_sync, repo, True, False)
    assert code == 2 and not hook_file(repo).exists(), out


def test_sync_names_the_line_for_an_own_hook() -> None:
    repo: Path = new_repo("sync-own", hook=False)
    hook_file(repo).parent.mkdir(exist_ok=True)
    hook_file(repo).write_text(OWN_HOOK)
    out: str = run(rk.cmd_init, repo, ["software"], "full", "user", "local")[1]
    assert out.count(trail().CALL) == 1, out
    for write in (False, True):  # nothing rk can do: up to date, and said once
        out = run(rk.cmd_sync, repo, write, False)[1]
        assert out.count(trail().CALL) == 1 and "up to date" in out, out
    assert hook_file(repo).read_text() == OWN_HOOK


def test_sync_sets_a_missing_trail_since() -> None:
    """A tracked hook (this repo's) is there before rk ever ran in the clone."""
    repo: Path = new_repo("sync-since", hook=False)
    assert run(rk.cmd_init, repo, ["software"], "full", "user", "local")[0] == 0
    cfg: Path = repo / "pm/config.json"
    cfg.write_text('{"pm": "local"}')
    assert run(rk.cmd_sync, repo, True, False)[0] == 0
    assert "trail_since" in json.loads(cfg.read_text())


def test_doctor() -> None:
    def doctor() -> tuple[int, str]:
        return run(rk.ledger.main, ["doctor", "--repo", str(repo)])

    repo: Path = new_repo("doctor", hook=False)
    assert run(rk.cmd_init, repo, ["software"], "full", "user", "local")[0] == 0
    assert "commit hook" not in doctor()[1]
    forget_hook(repo)
    code, out = doctor()
    assert code == 0 and "  commit hook missing: rk sync --write\n" in out, out
    assert "SOFT" in out and "HARD" not in out, out
    hook_file(repo).write_text(OWN_HOOK)
    code, out = doctor()
    assert code == 0 and trail().CALL in out and "HARD" not in out, out


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    with tempfile.TemporaryDirectory(prefix="rk-test-trail-") as d:
        ROOT[:] = [Path(d).resolve()]
        os.environ["RK_INDEX_DIR"] = str(ROOT[0] / "index")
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
