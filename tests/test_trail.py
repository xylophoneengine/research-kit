#!/usr/bin/env python3
"""Tests for commits.py, commit_hook.py and trail.py in ledger/git.
Run: python3 -I test_trail.py (prints PASS/FAIL per test).

Every commit here is a real `git commit` in a throwaway repo; all repos of a run lie
in one temp folder that the run removes."""

from __future__ import annotations

import contextlib
import hashlib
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
from typing import TYPE_CHECKING, Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402

if TYPE_CHECKING:
    from research_kit.scripts.ledger.core.model import Entry

    class Read(Entry):
        """An entry as the tests read it: into its file rows."""

        files: list[dict[str, Any]]

# loaded by path, rk.py makes the package known
_spec: ModuleSpec | None = importlib.util.spec_from_file_location(
    "rk", stand.SCRIPTS / "rk.py"
)
assert _spec is not None and _spec.loader is not None
rk: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rk)
kit_sync: ModuleType = importlib.import_module("research_kit.scripts.kit.sync")
kit_setup: ModuleType = importlib.import_module("research_kit.scripts.kit.setup")
ledger_git: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.git.reading"
)
ledger_store: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.store"
)
model: ModuleType = importlib.import_module("research_kit.scripts.ledger.core.model")
if stand.WINDOWS:  # sh, awk and sed are Git's own there
    os.environ["PATH"] = stand.bare_path() + os.pathsep + os.environ["PATH"]

for _var in ledger_git.GIT_LOCAL_ENV:  # the suite may run inside a git hook
    os.environ.pop(_var, None)
# no config of this computer (a global core.hooksPath), here and in the kit's
# calls
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
os.environ["RK_HARNESS"] = "claude-code"

ROOT: list[Path] = []  # the run's temp folder, set by main()
GIT: str = shutil.which("git") or "git"
OWN_HOOK: str = "#!/bin/sh\necho own\n"


def trail(part: str = "commits") -> ModuleType:
    """A file of ledger/git, loaded in each test: a missing one fails them one by
    one."""
    return importlib.import_module(f"research_kit.scripts.ledger.git.{part}")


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
    path: str = stand.bare_path(bare)
    assert shutil.which("rk", path=path) is None, "rk is on the bare PATH"
    if stand.WINDOWS and "GIT_EDITOR" in env:  # a shell reads it
        env["GIT_EDITOR"] = env["GIT_EDITOR"].replace("\\", "/")
    r: subprocess.CompletedProcess[bytes] = subprocess.run(
        ["git", "-c", "user.name=tester", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=repo, input=stdin, capture_output=True,
        env=stand.bare_env(**{
            "PATH": path, "HOME": str(ROOT[0]), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, **env,
        }),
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
        trail("commit_hook").install_hook(repo)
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


def test_git_still_reads_the_other_trailers() -> None:
    repo: Path = new_repo("read")
    url: bool = url_is_trailer(repo)
    for text in TRAILERS:
        bare, got = twin(repo, text.encode())
        was, now = (
            git(repo, "interpret-trailers", "--parse", stdin=x).stdout
            for x in (bare, got)
        )
        assert now == was + b"Task: T-5\n", (text, was, now)
        # --parse never prints the cherry line; a git that takes https://... for text
        # reads no trailer beside it
        assert was or "cherry" in text or (not url and "://" in text), text


def hooked(name: str, tool: str, stub: str, msg: bytes) -> bytes:
    """The message file `msg` after the hook ran on t/T-5 with `stub` as its `tool`."""
    repo: Path = new_repo(name, hook=False)
    script(f"{name}-hook", trail("commit_hook").HOOK)
    (ROOT[0] / f"{name}-bin").mkdir()
    script(f"{name}-bin/{tool}", stub)  # only sh starts it: no .exe on Windows
    file: Path = ROOT[0] / f"{name}-msg"
    file.write_bytes(msg)
    path: str = os.pathsep.join([str(ROOT[0] / f"{name}-bin"), os.environ["PATH"]])
    subprocess.run([stand.BASH, str(ROOT[0] / f"{name}-hook"), str(file)], cwd=repo,
                   env={**os.environ, "PATH": path, "GIT_EDITOR": ":"}, check=True)
    return file.read_bytes()


def test_a_git_that_takes_a_url_for_text() -> None:
    """git 2.56 reads no trailer in a paragraph of https://... and Co-authored-by:, so
    Task: gets a paragraph of its own; beside Signed-off-by: it joins as before."""
    stub: str = (
        '#!/bin/sh\n[ "$1" = interpret-trailers ] || exec ' f"'{GIT}'" ' "$@"\n'
        f"'{GIT}'" " \"$@\" | grep -v '^[A-Za-z0-9-]*: *//'\nexit 0\n"
    )
    text: bytes = b"fix\n\nhttps://github.com/a/b/issues/3\n"
    for n, (more, gap) in enumerate(
        ((b"Co-authored-by: c <d>\n", b"\n"), (b"Signed-off-by: c <d>\n", b""))
    ):
        got: bytes = hooked(f"new-git-{n}", "git", stub, text + more)
        assert got == text + more + gap + b"Task: T-5\n", got


def test_an_awk_that_drops_carriage_returns() -> None:
    """The awk of Git for Windows reads \\r\\n as \\n unless BINMODE says otherwise."""
    awk: str = shutil.which("awk") or "awk"
    stub: str = (
        f"#!/bin/sh\ncase \" $* \" in *' BINMODE=3 '*) exec '{awk}' \"$@\" ;; esac\n"
        f"'{awk}' \"$@\" | tr -d '\\r'\n"
    )
    got: bytes = hooked("crlf-awk", "awk", stub, b"fix\r\n\r\nwhy\r\n")
    assert got == b"fix\r\n\r\nwhy\r\n\nTask: T-5\n", got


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


def test_long_message_with_a_template() -> None:
    """30,000 lines took macOS's sh 20 s, as it looked for the template in them."""
    repo: Path = new_repo("long-message")
    (repo / "tpl.txt").write_text("Why:\n\nWhat:\n")
    git(repo, "config", "commit.template", "tpl.txt")
    long: str = "".join(f"line {i} of a big squash merge\n" for i in range(30000))
    msg: Path = repo / "msg.txt"
    for text in (long, "Why:\n\nWhat:\n" + long):
        msg.write_text(text)
        subprocess.run(["sh", str(copy_file(repo)), str(msg)], cwd=repo, check=True,
                       timeout=8)  # fmt: skip
        assert msg.read_text() == f"{text}\nTask: T-5\n"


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
    first: dict[str, str] = {
        "PATH": f"{ROOT[0] / 'stub-awk'}:{ROOT[0] / 'bin'}:/usr/bin:/bin"
    }
    if stand.WINDOWS:  # git.exe puts its own folders before PATH, but not before this
        first = {"GIT_EXEC_PATH": str(ROOT[0] / "stub-awk")}
    git(repo, "commit", "--allow-empty", "-m", "x", **first)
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
    fill(repo, added("T-7", 7), added("T-8", 8), added("T-8", 9),
         left("T-8", "T-9", 9, 2))
    hook: Path = script("shells-hook", trail("commit_hook").HOOK)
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
        want: str = f"T-7, T-8: x\n\n{of(('T-7', 7), ('T-8', 0))}\n"
        assert msg.read_text() == want, (name, msg.read_text())


def test_this_repos_hook_is_the_same_text() -> None:
    """This repo sets core.hooksPath: its tracked hook works without rk, and there is
    one text."""
    own: Path = stand.REPO / "scripts/githooks/commit-msg"
    assert own.read_text() == trail("commit_hook").HOOK
    assert os.access(own, os.X_OK), "not executable: git ignores it"


# ---- install ----------------------------------------------------------------


def test_install() -> None:
    t: ModuleType = trail("commit_hook")
    repo: Path = new_repo("install", hook=False)
    assert t.hook_state(repo) == ("missing", hook_file(repo))
    out: list[str] = t.install_hook(repo)
    assert any(".git/hooks/commit-msg" in x.replace(os.sep, "/") for x in out), out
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
    t: ModuleType = trail("commit_hook")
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


def test_install_leaves_a_hooks_path() -> None:
    t: ModuleType = trail("commit_hook")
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


def test_install_with_husky() -> None:
    """husky 9 sets core.hooksPath to .husky/_: the files in there are its own, and
    they run .husky/commit-msg with `sh -e`, executable or not (DB-299)."""
    t: ModuleType = trail("commit_hook")
    repo: Path = new_repo("husky", hook=False)
    its: Path = repo / ".husky/_"
    its.mkdir(parents=True)
    (its / ".gitignore").write_text("*")
    (its / "h").write_text(  # the lines of husky 9's `h` that count here
        '#!/usr/bin/env sh\nn=$(basename "$0")\ns=$(dirname "$(dirname "$0")")/$n\n'
        '[ ! -f "$s" ] && exit 0\nsh -e "$s" "$@"\n'
    )
    stub: str = '#!/usr/bin/env sh\n. "$(dirname "$0")/h"\n'
    (its / "commit-msg").write_text(stub)
    (its / "commit-msg").chmod(0o755)
    git(repo, "config", "core.hooksPath", ".husky/_")
    want: Path = repo / ".husky/commit-msg"
    assert t.hook_state(repo) == ("foreign", want)
    out: list[str] = t.install_hook(repo)
    assert any(t.CALL in x and str(want) in x for x in out), out
    assert not any("executable" in x for x in out), out
    assert not want.exists() and not hook_file(repo).exists()
    want.write_text(f"{t.CALL}\n")  # not executable
    assert t.hook_state(repo) == ("ok", want) and t.install_hook(repo) == []
    assert (its / "commit-msg").read_text() == stub
    git(repo, "commit", "-m", "x")
    assert message(repo) == "x\n\nTask: T-5"


def test_added_line_never_stops_a_commit() -> None:
    """A tracked or a global hook with rk's line reaches clones rk never saw: no copy
    is there."""
    t: ModuleType = trail("commit_hook")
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
    t: ModuleType = trail("commit_hook")
    repo: Path = new_repo("older")
    copy_file(repo).write_text("#!/bin/sh\n# an older kit\n")
    assert t.hook_state(repo)[0] == "missing"
    t.install_hook(repo)
    assert copy_file(repo).read_text() == t.HOOK and t.hook_state(repo)[0] == "ok"
    if stand.WINDOWS:
        print("left out: a hook that is not executable: no such mode on Windows")
        return
    hook_file(repo).chmod(0o644)  # git skips such a file
    assert t.hook_state(repo)[0] == "missing"
    t.install_hook(repo)
    assert t.hook_state(repo)[0] == "ok"


def test_an_older_text_is_no_missing_hook() -> None:
    """After an update the copy of the older rk is still there and adds the line: a
    state of its own. One that git does not run counts as missing, and a hook of the
    user that does not call it stays theirs."""
    t: ModuleType = trail("commit_hook")
    repo: Path = new_repo("old-text")
    copy_file(repo).write_text(t.HOOK + "# as an older rk had it\n")
    assert t.hook_state(repo) == ("old", hook_file(repo))
    git(repo, "commit", "-m", "x")
    assert message(repo) == "x\n\nTask: T-5"  # it works
    if not stand.WINDOWS:  # no such mode there
        hook_file(repo).chmod(0o644)
        assert t.hook_state(repo)[0] == "missing"
        hook_file(repo).chmod(0o755)
    hook_file(repo).write_text(f"{OWN_HOOK}{t.CALL}\n")  # it calls the older copy
    assert t.hook_state(repo)[0] == "old"
    hook_file(repo).write_text(OWN_HOOK)
    assert t.hook_state(repo)[0] == "foreign"
    hook_file(repo).write_text(t.SHIM)
    assert t.install_hook(repo) != [] and copy_file(repo).read_text() == t.HOOK
    assert t.hook_state(repo)[0] == "ok" and t.install_hook(repo) == []


def test_install_without_git() -> None:
    t: ModuleType = trail("commit_hook")
    repo: Path = ROOT[0] / "no-git"
    repo.mkdir()
    assert t.hook_state(repo) == ("no-git", None)
    assert t.install_hook(repo) == [] and list(repo.iterdir()) == []


def test_install_that_cannot_write_says_so() -> None:
    t: ModuleType = trail("commit_hook")
    repo: Path = new_repo("readonly", hook=False)
    copy_file(repo).parent.write_text("a file where the folder goes\n")
    out: list[str] = t.install_hook(repo)
    assert len(out) == 1 and "not installed" in out[0], out
    assert not hook_file(repo).exists() and not (repo / "pm/config.json").exists()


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


def test_trail_since_of_a_worktree_goes_to_the_main_checkout() -> None:
    """pm/ is local only: a linked worktree has none and gets none."""
    repo: Path = new_repo("since-main", "main", hook=False)
    git(repo, "commit", "-m", "start")
    (repo / "pm").mkdir()
    (repo / "pm/ledger.jsonl").write_text("")
    (repo / "pm/config.json").write_text('{"pm": "local"}')
    wt: Path = ROOT[0] / "since-wt"
    git(repo, "worktree", "add", "-q", "-b", "t/T-5", str(wt))
    trail("commit_hook").install_hook(wt)
    assert not (wt / "pm").exists()
    assert "trail_since" in json.loads((repo / "pm/config.json").read_text())


def test_trail_since_of_a_worktree_with_a_tracked_pm_stays_there() -> None:  # T-566
    """pm/ is in git: sync in a linked worktree changes no file of the main checkout,
    with a config there that is not committed or with none at all."""
    for name, text in (("none", None), ("uncommitted", '{"pm": "tracked", "own": 1}')):
        repo: Path = new_repo(f"tracked-{name}", "main", hook=False)
        assert (
            run(kit_setup.cmd_init, repo, ["software"], "full", "user", "tracked")[0]
            == 0
        )
        cfg: Path = repo / "pm/config.json"
        cfg.unlink()  # as a project of an older kit
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "start")
        if text is not None:
            cfg.write_text(text)
        wt: Path = ROOT[0] / f"tracked-{name}-wt"
        git(repo, "worktree", "add", "-q", "-b", "rk-migrate", str(wt))
        assert run(kit_sync.cmd_sync, wt, True, False)[0] == 0
        assert (cfg.read_text() if cfg.exists() else None) == text, name
        got: dict[str, object] = json.loads((wt / "pm/config.json").read_text())
        assert got.pop("trail_since"), name
        assert got == {"pm": "tracked", **({"own": 1} if text else {})}, (name, got)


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
    code, out = run(kit_setup.cmd_init, repo, ["software"], "light", "user", "local")
    assert code == 0 and ".git/hooks/commit-msg" in out.replace(os.sep, "/"), out
    assert trail("commit_hook").hook_state(repo)[0] == "ok"
    assert json.loads((repo / "pm/config.json").read_text())["pm"] == "local"
    forget_hook(repo)
    code, out = run(kit_setup.cmd_upgrade, repo)
    assert code == 0 and trail("commit_hook").hook_state(repo)[0] == "ok", out


def test_sync_installs_with_write() -> None:
    repo: Path = new_repo("sync", hook=False)
    assert run(kit_setup.cmd_init, repo, ["software"], "full", "user", "local")[0] == 0
    code, out = run(kit_sync.cmd_sync, repo, False, False)
    assert code == 0 and "up to date" in out and "commit hook" not in out, out
    forget_hook(repo)
    code, out = run(kit_sync.cmd_sync, repo, False, False)
    assert code == 0 and MISSING in out and "up to date" not in out, out
    assert "rerun with --write" in out and not hook_file(repo).exists(), out
    code, out = run(kit_sync.cmd_sync, repo, True, False)
    assert code == 0 and MISSING not in out, out
    assert ".git/hooks/commit-msg" in out.replace(os.sep, "/"), out
    assert trail("commit_hook").hook_state(repo)[0] == "ok"
    assert "up to date" in run(kit_sync.cmd_sync, repo, True, False)[1]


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


def test_sync_refused_installs_nothing() -> None:
    repo: Path = new_repo("refused", hook=False)
    assert run(kit_setup.cmd_init, repo, ["software"], "full", "user", "local")[0] == 0
    forget_hook(repo)
    agents: Path = repo / "AGENTS.md"
    agents.write_text("A line of my own.\n" + agents.read_text())
    code, out = run(kit_sync.cmd_sync, repo, True, False)
    assert code == 2 and not hook_file(repo).exists(), out


def test_sync_names_the_line_for_an_own_hook() -> None:
    repo: Path = new_repo("sync-own", hook=False)
    hook_file(repo).parent.mkdir(exist_ok=True)
    hook_file(repo).write_text(OWN_HOOK)
    out: str = run(kit_setup.cmd_init, repo, ["software"], "full", "user", "local")[1]
    assert out.count(trail("commit_hook").CALL) == 1, out
    for write in (False, True):  # nothing rk can do: up to date, and said once
        out = run(kit_sync.cmd_sync, repo, write, False)[1]
        assert out.count(trail("commit_hook").CALL) == 1 and "up to date" in out, out
    assert hook_file(repo).read_text() == OWN_HOOK


def test_sync_sets_a_missing_trail_since() -> None:
    """A tracked hook (this repo's) is there before rk ever ran in the clone."""
    repo: Path = new_repo("sync-since", hook=False)
    assert run(kit_setup.cmd_init, repo, ["software"], "full", "user", "local")[0] == 0
    cfg: Path = repo / "pm/config.json"
    cfg.write_text('{"pm": "local"}')
    assert run(kit_sync.cmd_sync, repo, True, False)[0] == 0
    assert "trail_since" in json.loads(cfg.read_text())


def test_doctor() -> None:
    def doctor() -> tuple[int, str]:
        return run(rk.ledger.cli.main, ["doctor", "--repo", str(repo)])

    repo: Path = new_repo("doctor", hook=False)
    assert run(kit_setup.cmd_init, repo, ["software"], "full", "user", "local")[0] == 0
    assert "commit hook" not in doctor()[1]
    forget_hook(repo)
    code, out = doctor()
    assert code == 0 and "  commit hook missing: rk sync --write\n" in out, out
    assert "SOFT" in out and "HARD" not in out, out
    hook_file(repo).write_text(OWN_HOOK)
    code, out = doctor()
    assert code == 0 and trail("commit_hook").CALL in out and "HARD" not in out, out


# ---- rk trail ---------------------------------------------------------------

TASK: tuple[str, ...] = ("--note", "n", "--desc", "d")
DECIDED: tuple[str, ...] = ("--owner", "user", "--desc", "d", "--because", "b")


def rk_out(repo: Path, *argv: str, rc: int = 0) -> str:
    """What `rk <argv>` prints, stderr too."""
    code, out = rk._inproc([*argv, "--repo", str(repo)], True)
    assert code == rc, (argv, code, out)
    return str(out)


def trail_repo(name: str, tasks: int = 3, hook: bool = True) -> Path:
    """new_repo on main with a ledger that holds T-1 ... T-<tasks>."""
    repo: Path = new_repo(name, "main", hook=False)
    (repo / "pm").mkdir()
    (repo / "pm/ledger.jsonl").write_text("")
    if hook:  # first: a task from before is not asked for its reason
        trail("commit_hook").install_hook(repo)
    for n in range(1, tasks + 1):
        rk_out(repo, "add", "task", f"work {n}", *TASK)
    return repo


def config(repo: Path, **keys: str) -> None:
    path: Path = repo / "pm/config.json"
    old: dict[str, str] = json.loads(path.read_text()) if path.exists() else {}
    path.write_text(json.dumps({**old, **keys}))


def commit(repo: Path, *parts: str, args: tuple[str, ...] = (), **env: str) -> str:
    """A commit with the message paragraphs `parts`; its full hash."""
    flags: list[str] = [x for p in parts for x in ("-m", p)]
    git(repo, "commit", "--allow-empty", *args, *flags, **env)
    return git(repo, "rev-parse", "HEAD").stdout.decode().strip()


def put(repo: Path, name: str, text: str) -> None:
    (repo / name).write_text(text)
    git(repo, "add", name)


def entry(repo: Path, eid: str) -> Read:
    return ledger_store.load(repo)[eid]


def judged(repo: Path, older: bool = False) -> dict[str, tuple[list[str], str, str]]:
    """Subject -> (tasks, source, why) of the commits rk trail judges."""
    got: list[Any] = trail().commits(repo, ledger_store.load(repo), older)
    assert len({c.subject for c in got}) == len(got), got
    return {c.subject: (c.tasks, c.source, c.why) for c in got}


NO_TASK: tuple[list[str], str, str] = ([], "gap", "no task named")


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


def test_reader_takes_the_line_as_the_hook_does() -> None:
    """The whole message counts, not what git calls trailers."""
    repo: Path = trail_repo("reader")
    raw: tuple[str, ...] = ("--no-verify", "--cleanup=verbatim")
    for text, want in (
        ("a1\n\nTask: none\n\nReviewed-by: a <b>\n", ([], "none", "")),
        ("a2\r\n\r\nTask: T-1\r\n", (["T-1"], "line", "")),
        # git joins the messages of an autosquash
        ("a3\n\nTask: T-1\n\nmore\n\nTask: T-1\n", (["T-1"], "line", "")),
        ("a4\n\nTask: none\n\nTask: T-2, T-1\n", (["T-2", "T-1"], "line", "")),
        # git merge --squash indents the messages it joins
        ("a5\n\n    b\n\n    Task: T-1\n", NO_TASK),
        ("a6\n\nTask: write T-1\n", NO_TASK), ("a7 T-1\n", NO_TASK),
    ):  # fmt: skip
        git(repo, "commit", "--allow-empty", *raw, "-F", "-", stdin=text.encode())
        got: dict[str, tuple[list[str], str, str]] = judged(repo)
        assert got[text.splitlines()[0]] == want, (text, got)


def test_reader_ignores_the_users_log_settings() -> None:
    repo: Path = trail_repo("log-settings")
    commit(repo, "T-1: gr\u00fc\u00dfe")
    for key, value in (
        ("log.showSignature", "true"), ("format.pretty", "oneline"),
        ("color.ui", "always"), ("i18n.logOutputEncoding", "latin1"),
        ("grep.patternType", "perl"), ("log.date", "relative"),
    ):  # fmt: skip
        git(repo, "config", key, value)
    assert judged(repo) == {"T-1: gr\u00fc\u00dfe": (["T-1"], "line", "")}
    assert len(trail().commits_of(repo, "T-1")) == 1


def test_unknown_task_is_a_gap() -> None:
    repo: Path = trail_repo("unknown", 1)
    commit(repo, "T-999: x")
    commit(repo, "the T-1000 bus")
    commit(repo, "T-1, T-998: y")  # one of two is known: no gap
    assert judged(repo) == {
        "T-999: x": ([], "gap", "T-999 is not in the ledger"),
        "the T-1000 bus": ([], "gap", "T-1000 is not in the ledger"),
        "T-1, T-998: y": (["T-1"], "line", ""),
    }
    assert "x: T-999 is not in the ledger" in rk_out(repo, "trail")


def test_since_hides_older() -> None:
    old: dict[str, str] = {
        "GIT_AUTHOR_DATE": "2020-01-02T03:04:05+0000",
        "GIT_COMMITTER_DATE": "2020-01-02T03:04:05+0000",
    }
    repo: Path = trail_repo("history", hook=False)
    commit(repo, "T-3: x", **old)
    commit(repo, "y", "see T-77", **old)
    commit(repo, "z", **old)
    out: str = rk_out(repo, "trail")
    assert out.startswith("trail: not started") and "gap" not in out, out
    trail("commit_hook").install_hook(repo)
    # rebased today, written before the hook came
    commit(repo, "w", GIT_AUTHOR_DATE=old["GIT_AUTHOR_DATE"])
    assert judged(repo) == {}
    assert "on main: 0 commits" in rk_out(repo, "trail").splitlines()[0]
    commit(repo, "new T-1")  # the hook adds the line
    git(repo, "commit", "--allow-empty", "--no-verify", "-m", "T-2: no hook ran")
    assert judged(repo) == {
        "new T-1": (["T-1"], "line", ""), "T-2: no hook ran": NO_TASK
    }
    assert judged(repo, True) == {
        "T-3: x": (["T-3"], "text", ""),
        "y": ([], "gap", "T-77 is not in the ledger"), "z": NO_TASK, "w": NO_TASK,
        "new T-1": (["T-1"], "line", ""), "T-2: no hook ran": NO_TASK,
    }
    first: str = rk_out(repo, "trail", "--older").splitlines()[0]
    assert first == (
        "trail on main, older commits too: 6 commits, 2 with a task (1 only named in "
        "the text), 0 need none, 4 gaps"
    ), first


def test_since_written_by_hand() -> None:
    repo: Path = trail_repo("by-hand")
    commit(repo, "a")
    for value, n in (("2020-01-01", 1), ("2020-01-01T00:00:00Z", 1), ("2999-01-01", 0)):
        config(repo, trail_since=value)
        assert len(judged(repo)) == n, value
    config(repo, trail_since="last week")
    assert "trail_since" in rk_out(repo, "trail", rc=1)
    rk_out(repo, "close", "T-1", *TASK)  # it needs no config


def test_release_on_main_not_judged() -> None:
    repo: Path = trail_repo("release")
    commit(repo, "start", "Task: none")
    config(repo, base="dev")
    git(repo, "checkout", "-q", "-b", "dev")
    commit(repo, "a")
    git(repo, "checkout", "-q", "main")
    commit(repo, "release 1.0")
    assert set(judged(repo)) == {"start", "a"}


def test_no_git() -> None:
    repo: Path = ROOT[0] / "trail-no-git"
    (repo / "pm").mkdir(parents=True)
    (repo / "pm/ledger.jsonl").write_text("")
    out: str = rk_out(repo, "trail")
    assert out.count("\n") == 1 and "git" in out, out
    assert json.loads(rk_out(repo, "trail", "--json"))["gaps"] == []
    assert trail().commits(repo, {}) == [] == trail().commits_of(repo, "T-1")
    rk_out(repo, "add", "decision", "x", *DECIDED, "--then", "later:the spec")
    out = rk_out(repo, "trail")  # the ledger's part needs no git
    assert "D-1 later: the spec" in out, out


def test_no_base_branch() -> None:
    repo: Path = trail_repo("no-base")
    assert "no branch main" in rk_out(repo, "trail")  # no commit yet
    commit(repo, "a")
    config(repo, base="dev")
    assert "no branch dev" in rk_out(repo, "trail")


def test_a_git_that_fails_is_not_called_a_missing_branch() -> None:
    repo: Path = trail_repo("git-fails")
    commit(repo, "a")
    ref: Path = repo / ".git/refs/heads/t/T-1"
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_text("1" * 40 + "\n")  # git log stops at it; main is there
    said: str = rk_out(repo, "trail")
    assert "has no branch" not in said, said
    assert "bad object" in said, said  # git says why


def test_long_lists_are_cut() -> None:
    repo: Path = trail_repo("long", 0)
    for n in range(23):
        commit(repo, f"c{n}")
    out: str = rk_out(repo, "trail")
    assert out.count("no task named") == 20 and "\n  3 more: --json" in out, out
    assert "c22:" in out and "c2:" not in out, out  # the newest ones
    assert len(json.loads(rk_out(repo, "trail", "--json"))["gaps"]) == 23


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


def test_tasks_without_a_decision_or_debt() -> None:
    repo: Path = trail_repo("reason", 3)
    rk_out(repo, "add", "decision", "x", *DECIDED, "--then", "T-1")
    rk_out(repo, "add", "debt", "y", *TASK)
    rk_out(repo, "set", "T-2", "--link", "DB-1")
    rk_out(repo, "set", "D-1", "--link", "T-3")  # only `then` says it follows
    rk_out(repo, "add", "task", "dropped", *TASK)
    rk_out(repo, "drop", "T-4", *TASK)
    rk_out(repo, "add", "task", "imported", *TASK)
    ledger_store.append(repo, lambda state: [
        model.make_event("lead", "set", "T-5", {"imported": True})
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


def test_a_repaired_debt_counts_from_the_day_it_was_closed() -> None:
    """Not from the day it was logged, nor from a later note: an old debt closed today
    is a gap of today, one closed long ago is old whatever is written to it now."""
    repo: Path = trail_repo("old-debt", 0, hook=False)

    def old(ev: str, eid: str, **f: str) -> dict[str, object]:
        """A line from before the hook."""
        return {**model.make_event("lead", ev, eid, f), "ts": "2020-01-02T03:04:05+00:00"}

    new: dict[str, str] = {
        "type": "debt", "status": "open", "owner": "lead", "note": "n", "desc": "d"}
    ledger_store.append(repo, lambda state: [
        old("add", "DB-1", title="closed today", **new),
        old("add", "DB-2", title="closed long ago", **new),
        old("set", "DB-2", status="done"),
    ])
    trail("commit_hook").install_hook(repo)
    rk_out(repo, "close", "DB-1", *TASK)
    rk_out(repo, "set", "DB-2", "--note", "a word today")
    out: str = rk_out(repo, "trail")
    assert "  DB-1 closed today\n" in out and "DB-2" not in out, out
    assert "  DB-2 closed long ago\n" in rk_out(repo, "trail", "--older")


def test_an_imported_debt_closed_here_needs_its_task() -> None:
    repo: Path = trail_repo("imported-debt", 0)
    rk_out(repo, "add", "debt", "came in open", *TASK, *IMPORTED)
    assert "DB-1" not in rk_out(repo, "trail", "--older")
    rk_out(repo, "close", "DB-1", *TASK)
    assert "  DB-1 came in open\n" in rk_out(repo, "trail")


def test_merges_without_a_task_are_not_judged() -> None:
    repo: Path = trail_repo("merges")
    commit(repo, "main", "Task: none")
    for n, name in enumerate(("plain", "named", "typo", "squash")):
        git(repo, "checkout", "-q", "-b", name, "main")
        put(repo, f"{name}.txt", "1\n")
        commit(repo, f"work {n}")
        git(repo, "checkout", "-q", "main")
        put(repo, "main.txt", f"{n}\n")
        commit(repo, f"main {n}", "Task: none")
        if name == "squash":
            git(repo, "merge", "-q", "--squash", name)
            commit(repo, "one of all")
        else:
            words: str = {"plain": "", "named": "T-1: ", "typo": "T-99: "}[name]
            git(repo, "merge", "-q", "--no-ff", "-m", f"{words}merge {n}", name)
    got: dict[str, tuple[list[str], str, str]] = judged(repo)
    assert {k: v for k, v in got.items() if not k.startswith("main")} == {
        "work 0": NO_TASK, "work 1": NO_TASK, "work 2": NO_TASK,
        "T-1: merge 1": (["T-1"], "line", ""), "one of all": NO_TASK,
    }, got


def test_stage_shows_its_own() -> None:
    repo: Path = trail_repo("stage", 1)
    commit(repo, "a")
    rk_out(repo, "add", "stage", "software-x", "--desc", "d")
    rk_out(repo, "add", "task", "inside", *TASK, "--stage", "S-1")
    rk_out(repo, "add", "decision", "x", *DECIDED, "--then", "later:y",
           "--stage", "S-1")
    rk_out(repo, "add", "stage", "software-z", "--desc", "d")
    rk_out(repo, "add", "decision", "z", *DECIDED, "--then", "nothing:y",
           "--stage", "S-2")
    out: str = rk_out(repo, "trail")
    assert "T-1 work 1" in out and "T-2 inside" in out and "1 of 2" in out, out
    out = rk_out(repo, "trail", "--stage", "S-1")
    assert "T-2 inside" in out and "T-1" not in out and "D-1 later: y" in out, out
    assert " a: no task named" in out and "0 of 1 decision\n" in out, out
    out = rk_out(repo, "trail", "--stage", "S-2")
    assert "T-2" not in out and "D-1" not in out and "1 of 1 decision\n" in out, out
    assert "S-9" in rk_out(repo, "trail", "--stage", "S-9", rc=1)


def test_settle_a_task() -> None:
    repo: Path = trail_repo("settle")
    put(repo, "one.txt", "1\n")
    one: str = commit(repo, "a")
    two: str = commit(repo, "b")
    out: str = rk_out(repo, "trail", "--settle", f"{one[:7]}=T-1", f"{two}=T-1",
                      "--who", "exp1")
    assert f"{one[:7]}: T-1" in out and f"{two[:7]}: T-1" in out, out
    e: Any = entry(repo, "T-1")
    assert e.commits == [one[:7], two[:7]], e.commits
    assert [x["path"] for x in e.files] == ["f", "one.txt"], e.files
    last: dict[str, Any] = json.loads(
        (repo / "pm/ledger.jsonl").read_text().splitlines()[-1]
    )
    assert last["who"] == "exp1" and last["id"] == "T-1", last
    assert {x[1] for x in judged(repo).values()} == {"ledger"}


def test_settle_none() -> None:
    repo: Path = trail_repo("settle-none")
    one: str = commit(repo, "a")
    two: str = commit(repo, "b")
    three: str = commit(repo, "c")
    out: str = rk_out(repo, "trail", "--settle", f"{one}=none", f"{two}=T-2",
                      f"{three}=none")
    assert "no task needed: 2 commits" in out, out
    e: Any = entry(repo, "E-1")
    assert e.type == "event" and e.commits == [one[:7], three[:7]], e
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


def test_a_type_event_of_the_project() -> None:
    """rk's event does not exist there: it cannot say "no task needed"."""
    repo: Path = trail_repo("own-event", 1)
    (repo / "pm/kinds").mkdir()
    (repo / "pm/kinds/k.md").write_text("<!-- rk:type event EV -->\n")
    one: str = commit(repo, "a")
    before: bytes = (repo / "pm/ledger.jsonl").read_bytes()
    out: str = rk_out(repo, "trail", "--settle", f"{one}=none", rc=1)
    assert "pm/kinds/k.md:1 declares" in out, out
    assert (repo / "pm/ledger.jsonl").read_bytes() == before
    rk_out(repo, "add", "event", "a run", "--desc", "d", "--link", "T-1")
    rk_out(repo, "set", "EV-1", "--commit", one)
    assert judged(repo) == {"a": (["EV-1"], "ledger", "")}
    assert "tasks without a decision or debt\n  T-1" in rk_out(repo, "trail")


def test_settled_then_rebased() -> None:
    repo: Path = trail_repo("settled-rebased")
    start: str = commit(repo, "start", "Task: none")
    for name in ("a", "b"):
        put(repo, f"{name}.txt", "1\n")
        commit(repo, name)
    a, b = (git(repo, "rev-parse", r).stdout.decode().strip() for r in ("@~1", "@"))
    rk_out(repo, "trail", "--settle", f"{a}=T-1", f"{b}=none")
    settled: tuple[list[str], str, str] = (["T-1"], "ledger", "")
    none: tuple[list[str], str, str] = ([], "none", "")
    # no gap: nothing more is asked of git than the commits
    calls: list[str] = []
    real: Callable[..., Any] = ledger_git.run_git

    def spy(
        at: Path, args: list[str], *rest: bytes
    ) -> subprocess.CompletedProcess[bytes] | None:
        calls.append(args[0])
        return real(at, args, *rest)

    ledger_git.run_git = spy
    try:
        assert judged(repo) == {"start": none, "a": settled, "b": none}
    finally:
        ledger_git.run_git = real
    assert calls.count("log") == 1 and "patch-id" not in calls, calls
    # the same change once more, while the settled commit is there: a gap
    git(repo, "checkout", "-q", "-b", "t/T-2", start)
    put(repo, "a.txt", "1\n")
    commit(repo, "copy", args=("--no-verify",))
    assert judged(repo)["copy"] == NO_TASK and judged(repo)["a"] == settled
    git(repo, "checkout", "-q", "-b", "side", start)
    git(repo, "branch", "-q", "-D", "t/T-2")
    put(repo, "side.txt", "1\n")
    commit(repo, "side", "Task: none")
    before: bytes = (repo / "pm/ledger.jsonl").read_bytes()
    git(repo, "rebase", "-q", "side", "main")
    assert git(repo, "rev-parse", "@~1").stdout.decode().strip() != a
    assert judged(repo) == {"start": none, "side": none, "a": settled, "b": none}
    assert (repo / "pm/ledger.jsonl").read_bytes() == before
    # the change is another one now
    put(repo, "b.txt", "2\n")
    git(repo, "commit", "-q", "--amend", "--no-edit")
    assert judged(repo)["b"] == NO_TASK and judged(repo)["a"] == settled
    # two that it could be
    git(repo, "rm", "-q", "a.txt")
    commit(repo, "undo", "Task: none")
    put(repo, "a.txt", "1\n")
    commit(repo, "again")
    assert judged(repo)["a"] == judged(repo)["again"] == NO_TASK


def test_a_number_that_two_entries_had() -> None:  # T-501, D-642
    """T-2 is one task here and another one on a second computer, whose is the older:
    this one gets T-3. A commit from before the repair that names T-2 can mean either:
    rk trail asks, rk close leaves it out and says so. A later one means today's T-2."""
    before: dict[str, str] = {"GIT_AUTHOR_DATE": "2026-01-02T00:00:00+0000"}
    repo: Path = trail_repo("doubled", 2)
    config(repo, trail_since="2026-01-01T00:00:00+00:00")
    one: str = commit(repo, "T-2: a", **before)
    two: str = commit(repo, "T-2, T-1: b", **before)
    three: str = commit(repo, "T-2: c", **before)
    four: str = commit(repo, "T-2: d", **before)
    rk_out(repo, "set", "T-2", "--commit", four)  # held: no question
    ledger: Path = repo / "pm/ledger.jsonl"
    theirs: dict[str, Any] = json.loads(ledger.read_text().splitlines()[1])
    theirs = {**theirs, "ts": "2026-01-01T00:00:00+00:00",
              "f": {**theirs["f"], "title": "theirs"}}
    with ledger.open("a") as fh:  # as git pull leaves it
        fh.write(json.dumps(theirs) + "\n")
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
        assert entry(repo, eid).commits == [x[:7] for x in commits], eid
    out = rk_out(repo, "close", "T-1", *TASK)  # no doubt about T-1
    assert "not recorded" not in out and entry(repo, "T-1").commits == [two[:7]], out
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


def ledger_line(ev: str, day: int, **f: object) -> dict[str, Any]:
    """A line on T-1 of January `day`, 2026, by `rk`."""
    return {"ts": f"2026-01-{day:02}T00:00:00+00:00", "who": "rk", "ev": ev,
            "id": "T-1", "f": f}


def two_tasks() -> tuple[dict[str, Any], ...]:
    """Ledger lines: T-1 of computer A, T-1 of B a day later, which gets T-2 on
    January 5 and, on B, T-3 a day later (the first repair counts)."""
    a, b = (
        ledger_line("add", day, type="task", title=title, status="open", owner="lead",
                    stage="", note="", links=[], refs=[])
        for day, title in ((1, "A's"), (2, "B's"))
    )
    moved: list[str] = [model.line_key(b)]
    return a, b, *(
        ledger_line("renumber", day, to=to, lines=moved)
        for day, to in ((5, "T-2"), (6, "T-3"))
    )


def test_what_a_commit_means_stands_in_it() -> None:  # T-501, D-658
    """Two entries had T-1. Each commit holds the ledger as its author had it, and
    that says which one it means; only where it does not rk asks."""
    for weekly in (False, True):
        what_a_commit_means(f"inside-{weekly}", weekly)


def what_a_commit_means(name: str, weekly: bool) -> None:
    """The test above; the commits hold weekly files or one file."""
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
    put(repo, "pm/ledger.jsonl", "".join(
        json.dumps(x) + "\n" for x in (a, b, moved, again)
    ))
    want["T-1: after, no ledger"] = asks
    assert judged(repo) == want, judged(repo)
    # pm/ is not in git: nobody can have meant an older ledger by it
    git(repo, "rm", "-q", "--cached", "pm/ledger.jsonl")
    assert judged(repo) == {
        **want, "T-1: after, no ledger": a_s, "T-1: after, neither": a_s
    }, judged(repo)


def jan(day: int) -> dict[str, str]:
    """git's environment for something done on January `day`, 2026."""
    at: str = f"2026-01-{day:02}T12:00:00+0000"
    return {"GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at}


def in_weeks(line: dict[str, Any]) -> dict[str, Any]:
    """A line of the old form as rk writes it into weekly files: with `ids`, a renumber
    line without `lines`."""
    if "ids" in line:
        return line
    if line["ev"] != "renumber":
        return {**line, "ids": {line["id"]: model.line_key(line)}}
    to, moved = line["f"]["to"], line["f"]["lines"][0]
    return {**line, "f": {"to": to}, "ids": {line["id"]: moved, to: moved}}


def fill(
    repo: Path, *lines: dict[str, Any] | str, weekly: bool = True, add: bool = False
) -> None:
    """Writes the ledger of `repo` anew, in weekly files or in one, a text among `lines`
    as it is; `add`: and stages it."""
    shutil.rmtree(repo / "pm/ledger", ignore_errors=True)
    ledger_lines.write(
        repo,
        [x if isinstance(x, str) else json.dumps(in_weeks(x) if weekly else x)
         for x in lines],
        project=key(1) if weekly else "",
    )
    if add:
        git(repo, "add", "-A", "--", "pm/ledger.jsonl", *["pm/ledger"] * weekly)


def line_of(eid: str, add: dict[str, Any], weekly: bool) -> str:
    """The trailers of a commit of `eid`, whose first line is `add`: in weekly files
    also its id."""
    more: str = f"\nRk-Entry: {eid} {model.line_key(add)}" if weekly else ""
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


def test_hook_asks_until_the_repair_was_here() -> None:  # T-501, crit38 1, crit41 1
    """The other computer repairs on January 5, the pull that brings it comes later: a
    branch made between the two is of the old T-1, whatever its age. One that starts at a
    commit with the repair is of today's, also when this computer's clock is behind. A
    branch from the other computer, or renamed: git does not know where it started."""
    for weekly in (False, True):
        asks_until_the_repair(f"hook-window-{weekly}", weekly)


def asks_until_the_repair(name: str, weekly: bool) -> None:
    """The test above, with the ledger in one file or in weekly files."""
    repo: Path = trail_repo(name, 0)
    a, b, moved, _ = two_tasks()
    fill(repo, b, weekly=weekly, add=True)
    commit(repo, "start", **jan(1))
    git(repo, "branch", "t/T-1", **jan(6))
    git(repo, "branch", "wip", **jan(2))
    git(repo, "branch", "-m", "wip", "t/T-1-early", **jan(3))
    git(repo, "branch", "t/T-1-late", **jan(2))
    git(repo, "branch", "-m", "t/T-1-late", "t/T-1-named", **jan(6))
    fill(repo, a, b, moved, weekly=weekly, add=True)
    commit(repo, "pulled", args=("--no-verify",), **jan(7))
    git(repo, "branch", "t/T-1-new", **jan(3))
    twice: dict[str, Any] = {**moved, "ts": moved["ts"].replace("-05T", "-08T")}
    there: Path = ROOT[0] / f"{name}-clone"
    git(ROOT[0], "clone", "-q", str(repo), str(there), **jan(7))
    trail("commit_hook").install_hook(there)

    def said(at: Path, branch: str) -> tuple[bool, str]:
        """(whether the hook asks, the line it writes), for a commit on `branch` after
        a merge of the base."""
        git(at, "checkout", "-q", branch, **jan(7))
        git(at, "merge", "-q", "--no-edit", "main", **jan(8))
        err: bytes = git(at, "commit", "--allow-empty", "-qm", "x", **jan(8)).stderr
        line: str = trailers(at)
        git(at, "checkout", "-q", "main")
        return f"branch {branch} may be of T-1 or T-2" in err.decode(), line

    ask, mine = (True, ""), (False, line_of("T-1", a, weekly))
    for at, branch, want in (
        (repo, "t/T-1", ask), (repo, "t/T-1-new", mine), (repo, "t/T-1-early", ask),
        (repo, "t/T-1-named", mine), (there, "t/T-1", ask),
    ):
        assert said(at, branch) == want, (at.name, branch)
    # both computers repaired: the second line says nothing new
    ledger_lines.append(repo, json.dumps(in_weeks(twice) if weekly else twice))
    commit(repo, "both", args=("--no-verify",), **jan(8))
    assert said(repo, "t/T-1-new") == mine


def test_hook_asks_in_a_project_below_the_top() -> None:  # T-722
    """Two projects lie in subfolders of one git repo, pm/ in git or not. The hook finds
    the repair in the ledger of each, and reads that ledger in the commit a branch
    started from; a number that only one entry had gets its line."""
    a, b, moved, _ = two_tasks()
    for k, (where, tracked, weekly) in enumerate((
        ("paper", True, False), ("my texts/paper", True, False),
        ("paper", False, False), ("my texts/paper", True, True),
        ("my texts/paper", False, True),
    )):
        repo: Path = new_repo(f"below-{k}", "main")
        for name, first in (("code", a), (where, b)):
            fill(repo / name, first, weekly=weekly, add=tracked)
        commit(repo, "start", **jan(1))
        git(repo, "branch", "t/T-1", **jan(3))
        fill(repo / where, a, b, moved, weekly=weekly, add=tracked)
        commit(repo, "pulled", args=("--no-verify",), **jan(6))
        # pm/ in git: the commit it starts from says that it is new, whatever its age
        git(repo, "branch", "t/T-1-new", **jan(3 if tracked else 7))
        git(repo, "branch", "t/T-5", **jan(3))
        for branch, line in (
            ("t/T-1", ""), ("t/T-1-new", line_of("T-1", a, weekly)),
            ("t/T-5", "Task: T-5"),
        ):
            git(repo, "checkout", "-q", branch, **jan(7))
            git(repo, "merge", "-q", "--no-edit", "main", **jan(8))
            err: str = git(
                repo, "commit", "--allow-empty", "-qm", "x", **jan(8)
            ).stderr.decode()
            assert trailers(repo) == line, (where, tracked, branch, err)
            asks: bool = f"branch {branch} may be of T-1 or T-2 (both" in err
            assert asks == (not line), (where, tracked, branch, err)


def test_hook_asks_for_the_project_of_the_commit() -> None:  # T-736
    """Two projects in one git repo, and only paper/ had T-1 twice. A commit that
    changes files of code/ alone is none of paper/, as rk trail counts it: its line, no
    question. One that changes files of paper/, or no file at all, may be."""
    a, b, moved, _ = two_tasks()
    for tracked, weekly in ((True, False), (False, False), (True, True), (False, True)):
        repo: Path = new_repo(f"whose-{tracked}-{weekly}", "main")
        for name in ("code", "paper"):
            fill(repo / name, b, weekly=weekly, add=tracked)
        commit(repo, "start", **jan(1))
        git(repo, "checkout", "-q", "-b", "t/T-1", **jan(3))
        fill(repo / "paper", a, b, moved, weekly=weekly)
        for k, (paths, asks) in enumerate((
            (("code/x.txt",), False), (("paper/x.txt",), True),
            (("code/x.txt", "paper/x.txt"), True), ((), True),
        )):
            for path in paths:
                put(repo, path, f"{k}\n")
            err: str = git(
                repo, "commit", "--allow-empty", "-qm", "x", **jan(8)
            ).stderr.decode()
            case: tuple[object, ...] = (tracked, paths, err)
            assert ("branch t/T-1 may be of T-1 or T-2 (both" in err) == asks, case
            assert trailers(repo) == ("" if asks else line_of("T-1", b, weekly)), case


def test_hook_goes_by_the_entry_that_moved() -> None:  # T-722, crit41 round 2
    """A branch starts at a commit with one repair, and a second one arrives later.
    When both moved the same entry, to one number or to two, the branch is clear. When
    three computers had used T-1 and the repairs gave T-2 to two entries, it is not. A
    question names each number once."""
    for weekly in (False, True):
        goes_by_the_entry_that_moved(weekly)


def goes_by_the_entry_that_moved(weekly: bool) -> None:
    """The test above, with the ledger in one file or in weekly files."""
    a, b, moved, again = two_tasks()
    c: dict[str, Any] = {
        **a, "ts": "2026-01-03T00:00:00+00:00", "f": {**a["f"], "title": "C's"}
    }
    of_c: dict[str, Any] = {
        **again, "f": {"to": "T-2", "lines": [model.line_key(c)]}
    }
    for name, first, then, clear in (
        ("one-number", (a, b, moved), ({**moved, "ts": again["ts"]},), True),
        ("two-numbers", (a, b, moved), (again,), True),
        ("three", (b, c, of_c), (a, moved), False),
    ):
        repo: Path = trail_repo(f"moved-{name}-{weekly}", 0)
        fill(repo, b, weekly=weekly, add=True)
        commit(repo, "start", **jan(1))
        git(repo, "branch", "t/T-1-old", **jan(3))
        for lines in (first, (*first, *then)):
            fill(repo, *lines, weekly=weekly, add=True)
            commit(repo, "pulled", args=("--no-verify",), **jan(7))
            if lines is first:
                git(repo, "branch", "t/T-1", **jan(7))
        for branch, line in (
            ("t/T-1", line_of("T-1", a, weekly) if clear else ""), ("t/T-1-old", "")
        ):
            git(repo, "checkout", "-q", branch, **jan(8))
            git(repo, "merge", "-q", "--no-edit", "main", **jan(8))
            err: str = git(
                repo, "commit", "--allow-empty", "-qm", "x", **jan(8)
            ).stderr.decode()
            assert trailers(repo) == line, (name, branch, err)
            assert (f"branch {branch} may be of T-1 or T-2" in err) == (not line), err
            assert "T-2 or T-2" not in err, (name, branch, err)


# ---- the hook's second line: the lasting id ---------------------------------


def key(n: int) -> str:
    """The lasting id of the entry made up as number `n`."""
    return f"{n:016x}"


def added(eid: str, n: int, day: int = 1) -> dict[str, Any]:
    """The add of `eid`, which has the id key(n), on January `day`."""
    kind: str = "stage" if eid.startswith("S") else "task"
    line: dict[str, Any] = ledger_line("add", day, type=kind, title=f"entry {n}")
    return {**line, "id": eid, "ids": {eid: key(n)}}


def left(eid: str, to: str, n: int, day: int) -> dict[str, Any]:
    """The line of January `day` by which the entry key(n) gets the number `to`."""
    line: dict[str, Any] = ledger_line("renumber", day, to=to)
    return {**line, "id": eid, "ids": {eid: key(n), to: key(n)}}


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


def test_id_is_written_once() -> None:
    """A commit made again keeps its lines, also when the entry has another number since
    or is one of another computer that is not in this ledger."""
    repo: Path = id_repo("id-once", added("T-5", 5), branch="t/T-5")
    touch(repo, "g")
    git(repo, "commit", "-m", "x")
    commit(repo, "y", f"Task: T-5\nRk-Entry: T-5 {key(77)}")
    commit(repo, "z", f"Task: T-6\nRk-Entry: T-6 {key(66)}")
    want: list[str] = [of(("T-5", 5)), of(("T-5", 77)), of(("T-6", 66))]
    for lines in ((), (left("T-5", "T-9", 5, 2), added("T-5", 50))):
        fill(repo, added("T-5", 5), *lines)
        git(repo, "checkout", "-q", "main")
        commit(repo, "more")
        git(repo, "checkout", "-q", "t/T-5")
        git(repo, "rebase", "-q", "--keep-empty", "main")
        git(repo, "commit", "--amend", "--allow-empty", "--no-edit")
        got: str = git(
            repo, "log", "--reverse", "-z", "--format=%(trailers)", "main.."
        ).stdout.decode()
        assert [x.strip() for x in got.split("\0") if x.strip()] == want, got


def test_no_id_in_doubt() -> None:
    """No id for a number that two entries have, in whatever weeks, for one that an entry
    left, and in a ledger of one file. The number is still written."""
    for name, lines in (
        ("two", (added("T-5", 5, 1), added("T-5", 6, 28))),
        ("left", (added("T-5", 5), left("T-5", "T-9", 5, 20))),
        ("other", (added("T-5", 5), added("T-5", 6, 2), left("T-5", "T-9", 6, 20))),
    ):
        repo: Path = id_repo(f"id-{name}", *lines)
        commit(repo, "T-5: x")
        assert trailers(repo) == "Task: T-5", (name, message(repo))
    commit(repo, "T-9: x")
    assert trailers(repo) == of(("T-9", 6)), message(repo)
    fill(repo, added("T-5", 5), weekly=False)
    commit(repo, "T-5: x")
    assert trailers(repo) == "Task: T-5", message(repo)


def test_no_id_for_a_commit_from_before_the_repair() -> None:
    """A commit names T-5 without an id, in a Task: line or, written without the hook,
    in its first line. Made again after an entry left T-5, it may mean that one: it gets
    none."""
    repo: Path = id_repo("id-before", added("T-5", 5), added("T-5", 6, 2))
    fill(repo, added("T-5", 5), added("T-5", 6, 2), left("T-5", "T-9", 6, 5))
    for parts in (("x", "Task: T-5"), ("T-5: x",)):
        commit(repo, *parts, args=("--no-verify",), **jan(3))
        git(repo, "commit", "--amend", "--allow-empty", "--no-edit")
        assert trailers(repo) == "Task: T-5", message(repo)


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


def test_a_squash_that_was_given_up_marks_nothing() -> None:
    """git keeps its text of joined messages until the next commit, which may be of
    other files."""
    for weekly, want in ((True, of(("T-9", 9))), (False, "Task: T-9")):
        repo: Path = squashed(f"given-up-{weekly}")
        fill(repo, added("T-9", 9), weekly=weekly)
        git(repo, "merge", "-q", "--squash", "work")
        git(repo, "restore", "--staged", "--worktree", ".")
        assert (repo / ".git/SQUASH_MSG").exists()
        touch(repo, "other")
        git(repo, "commit", "-m", "T-9: something else")
        assert trailers(repo) == want, message(repo)


def test_no_id_above_a_commit_of_another_computer() -> None:
    """A fetched branch names a T-5 that this ledger lacks: a commit on top of it, or
    one that merges it, does not get the id of our T-5."""
    repo: Path = id_repo("id-fetched", added("T-5", 5), branch="t/T-5")
    commit(repo, "theirs", f"Task: T-5\nRk-Entry: T-5 {key(77)}")
    commit(repo, "x")
    assert trailers(repo) == "Task: T-5", message(repo)
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "t/T-5")
    assert trailers(repo) == "Task: T-5", message(repo)
    git(repo, "reset", "-q", "--hard", "HEAD^")
    commit(repo, "T-5: ours")
    assert trailers(repo) == of(("T-5", 5)), message(repo)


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


def test_a_joined_message_keeps_its_ids() -> None:
    """A rebase joins messages without an indent: their lines are typed ones."""
    repo: Path = id_repo("joined", added("T-1", 1), added("T-2", 2))
    text: str = f"a\n\n{of(('T-1', 1))}\n\nb\n\n{of(('T-1', 77))}"
    commit(repo, text)
    assert message(repo) == text, message(repo)
    commit(repo, f"{text}\n\nc\n\nTask: T-2")
    assert message(repo) == f"{text}\n\nc\n\n{of(('T-2', 2))}", message(repo)


def test_a_commit_of_a_stage() -> None:
    """A first line that names a stage and no task gets the stage's id, but not on a
    task branch."""
    repo: Path = id_repo("stage-id", added("S-1", 11), added("T-5", 5))
    for line, want in (
        ("S-1: x", of(("S-1", 11))), ("close S-1-a", of(("S-1", 11))),
        ("S-1x and XS-1", ""), ("S-3: not here", ""), ("S-1: T-5", of(("T-5", 5))),
    ):
        commit(repo, line)
        assert trailers(repo) == want, message(repo)
    commit(repo, "S-1: x")
    git(repo, "commit", "--amend", "--allow-empty", "--no-edit")
    assert trailers(repo) == of(("S-1", 11)), message(repo)
    git(repo, "checkout", "-q", "-b", "t/T-5")
    commit(repo, "S-1: x")
    assert trailers(repo) == of(("T-5", 5)), message(repo)


def test_id_in_a_repo_of_two_projects() -> None:
    """Each project has a T-5: the commit's files say whose it is, and one of both gets
    no id, also while one ledger is still one file. In a linked worktree the ledger of
    the main checkout counts."""
    repo: Path = new_repo("id-projects", "main")
    for n, name in enumerate(("my code", "paper"), 5):
        fill(repo / name, added("T-5", n), weekly=name != "paper")
    commit(repo, "start")
    wt: Path = ROOT[0] / "id-projects-wt"
    git(repo, "worktree", "add", "-q", "-b", "t/T-5", str(wt))
    for paths, n in (
        (("my code/z", "paper/z"), 0), (("my code/a",), 5),  # paper in one file
        (("my code/x",), 5), (("paper/x",), 6), (("my code/y", "paper/y"), 0),
    ):
        if paths == ("my code/x",):
            fill(repo / "paper", added("T-5", 6))
        for path in paths:
            (wt / path).parent.mkdir(exist_ok=True)
            put(wt, path, "x\n")
        git(wt, "commit", "-m", "x", CDPATH=str(ROOT[0]))
        assert trailers(wt) == of(("T-5", n)), (paths, message(wt))


def test_grep_settings_change_nothing() -> None:
    repo: Path = id_repo("id-grep", added("T-5", 5), branch="t/T-5")
    git(repo, "-c", "grep.lineNumber=true", "-c", "grep.column=true", "-c",
        "color.ui=always", "commit", "--allow-empty", "-m", "x")
    assert trailers(repo) == of(("T-5", 5)), message(repo)


def test_hook_reads_the_ledger_before_and_after_the_move() -> None:
    """A branch starts at a commit with the repair in a ledger of one file. In weekly
    files that line keeps its `lines` and gets `ids`: the branch is as clear as
    before."""
    a, b, moved, _ = two_tasks()
    repo: Path = trail_repo("id-move", 0)
    fill(repo, b, weekly=False, add=True)
    commit(repo, "start", **jan(1))
    git(repo, "branch", "t/T-1", **jan(3))
    fill(repo, a, b, moved, weekly=False, add=True)
    commit(repo, "pulled", args=("--no-verify",), **jan(7))
    git(repo, "branch", "t/T-1-new", **jan(3))
    of_b: str = model.line_key(b)
    fill(repo, a, b, {**moved, "ids": {"T-1": of_b, "T-2": of_b}}, add=True)
    commit(repo, "weekly", args=("--no-verify",), **jan(7))
    for branch, want in (("t/T-1", ""), ("t/T-1-new", line_of("T-1", a, True))):
        git(repo, "checkout", "-q", branch)
        git(repo, "merge", "-q", "--no-edit", "main", **jan(8))
        commit(repo, "x", **jan(8))
        assert trailers(repo) == want, (branch, message(repo))


# ---- the reader: the lasting id says which entry ----------------------------


def with_ids(repo: Path, subject: str, *lines: str, **env: str) -> str:
    """A commit whose lines are typed and to which the hook adds nothing."""
    return commit(repo, subject, "\n".join(lines), args=("--no-verify",), **env)


def id_ledger(name: str) -> tuple[Path, str, str, str]:
    """A repo without commits whose ledger, one file, has T-1 of A, T-2 of B, which was
    T-1 before, and the stage S-1; and the ids of the three."""
    repo: Path = trail_repo(name, 0)
    config(repo, trail_since="2026-01-01T00:00:00+00:00")
    a, b, moved, _ = two_tasks()
    stage: dict[str, Any] = {
        **a, "id": "S-1", "f": {**a["f"], "type": "stage", "title": "01-software-x"}
    }
    fill(repo, a, b, moved, stage, weekly=False)
    one, two, three = map(model.line_key, (a, b, stage))
    return repo, one, two, three


def test_the_id_wins_over_the_number() -> None:
    """An Rk-Entry: line says which entry a number means, whatever its number is now,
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
    folded: Any = dict(ledger_store.load(repo))
    for index in (ledger_lines.book.opened, lambda repo: None):
        with mock.patch.object(ledger_lines.book, "opened", index):
            found: list[Any] = trail().commits(repo, folded)
        assert {c.subject: (c.tasks, c.source, c.why) for c in found} == want


def test_commits_are_found_by_the_id() -> None:
    """rk close finds a commit that names the entry by a number it never had here."""
    repo, _, b, _ = id_ledger("found-by-id")
    mine: str = with_ids(repo, "x", "Task: T-3", f"Rk-Entry: T-3 {b}", **jan(3))
    with_ids(repo, "y", "Task: T-2", f"Rk-Entry: T-2 {key(5)}", **jan(3))
    assert trail().commits_of(repo, "T-2") == [mine[:7]]


def test_a_branch_of_two_entries_is_clear_by_the_ids() -> None:
    repo, _, b, _ = id_ledger("branch-by-id")
    with_ids(repo, "start", "Task: none", **jan(1))
    git(repo, "checkout", "-q", "-b", "t/T-1", **jan(3))
    with_ids(repo, "x", "Task: T-1", f"Rk-Entry: T-1 {b}", **jan(3))
    got: list[str] = trail().branch_of(repo, ledger_store.load(repo), "t/T-1")
    assert got == ["T-2"], got


def test_a_fetched_branch_is_not_of_the_entry_with_its_number() -> None:
    """The commits of t/T-1 have the id of a T-1 that this ledger lacks: rk staged gives
    the local T-1 nothing of them, also when one commit there is its own, and says so.
    Nothing is said of the branch of a debt, which names no task."""
    for own in (False, True):
        repo: Path = trail_repo(f"fetched-{own}", 0)
        config(repo, trail_since="2026-01-01T00:00:00+00:00")
        a: dict[str, Any] = two_tasks()[0]
        fill(repo, a, weekly=False)
        with_ids(repo, "start", "Task: none", **jan(1))
        git(repo, "checkout", "-q", "-b", "t/T-1")
        put(repo, "theirs.txt", "x\n")
        with_ids(repo, "theirs", "Task: T-1", f"Rk-Entry: T-1 {key(5)}", **jan(3))
        if own:
            put(repo, "ours.txt", "x\n")
            ids: str = f"Rk-Entry: T-1 {model.line_key(a)}"
            with_ids(repo, "ours", "Task: T-1", ids, **jan(4))
        git(repo, "checkout", "-q", "main")
        out: str = rk_out(repo, "staged", "T-1", *TASK)
        assert out.count("warning: branch t/T-1 has commits of another T-1") == 1, out
        rk_out(repo, "add", "debt", "a debt", *TASK)
        git(repo, "branch", "t/DB-1")
        assert "warning: branch" not in rk_out(repo, "staged", "DB-1", *TASK)
        assert judged(repo)["theirs"][:2] == ([], "gap"), judged(repo)
        e: Read = entry(repo, "T-1")
        assert "theirs.txt" not in {x["path"] for x in e.files} and not e.branch, e
        assert len(e.commits) == own, e.commits


def test_an_entry_that_holds_a_commit_overrules_its_id() -> None:
    """A commit has the id of T-1 but is of T-2, which was T-1 too: rk trail --settle and
    rk set --commit put it right. Not for an entry that never had the number, nor when
    the commit came along with a branch."""
    repo, a, _, _ = id_ledger("overruled")
    rk_out(repo, "add", "task", "another", *TASK)
    with_ids(repo, "start", "Task: none", **jan(1))
    made: dict[str, str] = {}
    for name in ("settled", "set", "other", "branch"):
        if name == "branch":
            git(repo, "checkout", "-q", "-b", "work")
        put(repo, name, "x\n")
        made[name] = with_ids(repo, name, "Task: T-1", f"Rk-Entry: T-1 {a}", **jan(3))
    git(repo, "checkout", "-q", "main")
    rk_out(repo, "staged", "T-2", "--branch", "work", *TASK)
    git(repo, "merge", "-q", "--ff-only", "work")
    assert made["branch"][:7] in entry(repo, "T-2").commits
    rk_out(repo, "trail", "--settle", f"{made['settled']}=T-2")
    rk_out(repo, "set", "T-2", "--commit", made["set"])
    out: str = rk_out(repo, "trail", "--settle", f"{made['other']}=T-3", rc=1)
    assert "settled already (T-1)" in out, out
    rk_out(repo, "set", "T-3", "--commit", made["other"])
    got: dict[str, list[str]] = {k: x[0] for k, x in judged(repo).items()}
    assert got == {
        "start": [], "settled": ["T-2"], "set": ["T-2"], "other": ["T-1", "T-3"],
        "branch": ["T-1", "T-2"],
    }, got
    again: str = rk_out(repo, "trail", "--settle", f"{made['set']}=T-2", rc=1)
    assert "settled already (T-2)" in again, again


def test_a_commit_that_names_both_entries_keeps_both() -> None:
    """T-2 was T-1 too: when it gets by its hash a commit that has the ids of both, the
    commit stays with the other one as well."""
    repo, a, b, _ = id_ledger("names-both")
    for subject, lines in (
        ("squash", ("Task: T-1", f"Rk-Entry: T-1 {a}", "", "Task: T-1",
                    f"Rk-Entry: T-1 {b}")),
        ("two numbers", ("Task: T-1, T-2", f"Rk-Entry: T-1 {a}", f"Rk-Entry: T-2 {b}")),
    ):
        made: str = with_ids(repo, subject, *lines, **jan(6))
        rk_out(repo, "set", "T-2", "--commit", made)
        assert judged(repo)[subject] == (["T-1", "T-2"], "line", ""), judged(repo)


def test_commit_of_a_stage_is_traced() -> None:
    repo, *_, stage = id_ledger("stage-traced")
    h: str = with_ids(repo, "close S-1", f"Rk-Entry: S-1 {stage}", **jan(3))
    data: dict[str, Any] = json.loads(rk_out(repo, "trace", h, "--json"))
    assert [e["root"] for e in data["entries"]] == ["S-1"], data
    assert "1 gap" not in rk_out(repo, "trail")


def test_an_entry_by_its_lasting_id() -> None:
    """A command takes the id for the number, also of an entry that has another number
    now; 16 digits that no entry has may still be a commit."""
    repo, a, b, stage = id_ledger("named-by-id")
    h: str = with_ids(repo, "x", "Task: T-1", f"Rk-Entry: T-1 {a}", **jan(3))
    entries: Any = ledger_store.load(repo)
    for uid, eid in ((a, "T-1"), (b, "T-2"), (stage, "S-1")):
        assert rk_out(repo, "trace", uid) == rk_out(repo, "trace", eid)
        for state in (entries, ledger_lines.book.layer(entries)):
            assert model.resolve(state, uid) == eid, (eid, state)
    of_stage: str = rk_out(repo, "list", "--stage", "S-1")
    assert rk_out(repo, "list", "--stage", stage) == of_stage
    assert json.loads(rk_out(repo, "trace", h[:16], "--json"))["kind"] == "commit"
    rk_out(repo, "trace", key(5), rc=1)
    for wrong in (key(5), b):  # no entry, and one that is no stage
        rk_out(repo, "list", "--stage", wrong, rc=1)


# ---- the list of old commits ------------------------------------------------


def log_old_commits(repo: Path) -> Any:
    """Logs the list of old commits, as the move to weekly files does; the answer of
    `old_commits`."""
    out: list[Any] = []

    def build(state: Any) -> list[Any]:
        out.append(trail().old_commits(repo, state))
        return [out[0].line] if out[0].line else []

    ledger_store.append(repo, build)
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


def test_the_list_of_old_commits_decides_nothing() -> None:
    """At the move this ledger lacks T-1 of another computer, whose commit is here
    already: the list ties that to our T-1. Once the other one's lines are here rk asks
    all the same."""
    repo: Path = trail_repo("old-list-early", 0)
    config(repo, trail_since="2026-01-04T00:00:00+00:00")
    a, b, moved, _ = two_tasks()
    fill(repo, a, weekly=False)
    theirs: str = with_ids(repo, "T-1: theirs", **jan(3))
    assert log_old_commits(repo).doubtful == 0
    listed: dict[str, Any] = json.loads(ledger_lines.read(repo)[-1])
    assert f"{theirs[:12]}:T-1:{model.line_key(a)}" == listed["f"]["old_commits"]
    fill(repo, a, b, moved, listed, weekly=False)
    assert judged(repo, True)["T-1: theirs"][:2] == (["T-1", "T-2"], "gap")


def test_the_list_of_old_commits_hides_no_entry() -> None:
    """An old commit names T-1 and T-9 while this ledger lacks T-9: the list has T-1
    alone. Once the lines of T-9 are here, the commit is of both."""
    repo: Path = trail_repo("old-list-later", 0)
    config(repo, trail_since="2026-01-04T00:00:00+00:00")
    a: dict[str, Any] = two_tasks()[0]
    fill(repo, a, weekly=False)
    with_ids(repo, "T-1 and T-9: both", **jan(3))
    log_old_commits(repo)
    listed: dict[str, Any] = json.loads(ledger_lines.read(repo)[-1])
    nine: dict[str, Any] = {**a, "id": "T-9", "f": {**a["f"], "title": "theirs"}}
    fill(repo, a, nine, listed, weekly=False)
    got: tuple[list[str], str, str] = judged(repo, True)["T-1 and T-9: both"]
    assert got == (["T-1", "T-9"], "text", ""), got


def test_no_list_of_old_commits() -> None:
    """None without git, without a commit to list, and in a project with its own type
    `event`; none of them is an error."""
    bare: Path = ROOT[0] / "old-list-bare"
    fill(bare, two_tasks()[0], weekly=False)
    empty: Path = trail_repo("old-list-empty", 1)
    own: Path = trail_repo("old-list-own", 1)
    commit(own, "T-1: x")
    (own / "pm/kinds").mkdir()
    (own / "pm/kinds/x.md").write_text("<!-- rk:type event E -->\n")
    for repo in (bare, empty, own):
        assert trail().old_commits(repo, ledger_store.load(repo)).line is None, repo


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
        put(repo, "pm/ledger.jsonl", "".join(
            json.dumps(x) + "\n" for x in held if "now" in name
        ))
        commit(repo, "start", **jan(1))
        git(repo, "checkout", "-q", "-b", "t/T-1", **jan(day))
        put(repo, "work.txt", "x\n")
        put(repo, "pm/ledger.jsonl", "".join(json.dumps(x) + "\n" for x in held))
        commit(repo, "work", *([line] if line else []), args=("--no-verify",),
               **jan(then))
        git(repo, "checkout", "-q", "main")
        put(repo, "pm/ledger.jsonl", "".join(
            json.dumps(x) + "\n" for x in (a, b, moved)
        ))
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


def test_settle_refusals_write_nothing() -> None:
    repo: Path = trail_repo("settle-no")
    one: str = commit(repo, "a")
    line: str = commit(repo, "T-2: b")
    none: str = commit(repo, "c", "Task: none")
    held: str = commit(repo, "d")
    blob: str = git(repo, "rev-parse", "HEAD:f").stdout.decode().strip()
    rk_out(repo, "add", "stage", "software-x", "--desc", "d")
    rk_out(repo, "trail", "--settle", f"{held}=T-3")
    ledger: Path = repo / "pm/ledger.jsonl"
    before: bytes = ledger.read_bytes()
    for bad, why in (
        (f"{held}=T-3", "T-3"), (f"{held}=T-1", "T-3"), (f"{line}=T-1", "T-2"),
        (f"{none}=T-1", "none"), ("deadbeef=T-1", "no such commit"),
        (f"{blob}=T-1", "no such commit"), ("HEAD=T-1", "commit hash"),
        ("--settle=a", "HASH=T-5"), (f"{one}=T-99", "T-99"), (f"{one}=", "HASH=T-5"),
        (f"{one}=S-1", "stage"), (f"{one[:7]}=T-2", "twice"),
    ):  # fmt: skip
        argv: tuple[str, ...] = (
            ("trail", bad) if bad.startswith("--")
            else ("trail", "--settle", f"{one}=T-1", bad)
        )
        out: str = rk_out(repo, *argv, rc=1)
        assert why in out and ledger.read_bytes() == before, (bad, out)
    assert judged(repo)["a"] == NO_TASK


def test_close_records_commits_by_itself() -> None:
    repo: Path = trail_repo("records", 4)
    put(repo, "one.txt", "1\n")
    one: str = commit(repo, "T-1: a")
    put(repo, "one.txt", "2\n")
    two: str = commit(repo, "b", "Task: T-1")
    commit(repo, "c")
    out: str = rk_out(repo, "close", "T-1", *TASK)
    e: Any = entry(repo, "T-1")
    assert e.commits == [one[:7], two[:7]] and "warning" not in out, (e.commits, out)
    assert [(x["path"], x["commit"]) for x in e.files] == [
        ("f", one[:7]), ("one.txt", one[:7]), ("one.txt", two[:7])
    ], e.files
    # staged: the branch, and what is on the base already
    put(repo, "early.txt", "1\n")
    early: str = commit(repo, "T-2: early")
    git(repo, "checkout", "-q", "-b", "t/T-2")
    put(repo, "late.txt", "1\n")
    late: str = commit(repo, "late")
    rk_out(repo, "staged", "T-2", *TASK)
    e = entry(repo, "T-2")
    assert sorted(e.commits) == sorted([late[:7], early[:7]]), e.commits
    assert {(x["path"], x["commit"]) for x in e.files} == {
        ("late.txt", ""), ("early.txt", early[:7])
    }, e.files
    # landed by a merge: its own commit adds nothing to those it brought in
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "t/T-2")
    assert trailers(repo) == "Task: T-2", message(repo)
    files: list[dict[str, Any]] = e.files
    assert "warning" not in rk_out(repo, "land", "T-2", *TASK)
    e = entry(repo, "T-2")
    assert sorted(e.commits) == sorted([late[:7], early[:7]]) and e.files == files, e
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


def message_hash(repo: Path) -> str:
    return git(repo, "rev-parse", "--short", "HEAD").stdout.decode().strip()


def test_close_before_the_trail_started() -> None:
    repo: Path = trail_repo("not-started", hook=False)
    commit(repo, "a", "Task: T-1")
    rk_out(repo, "close", "T-1", *TASK)
    assert entry(repo, "T-1").commits == []


def test_landed_after_a_rebase() -> None:
    """The hashes of the branch are gone, those on the base are recorded."""
    repo: Path = trail_repo("rebased")
    commit(repo, "start", "Task: none")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "one.txt", "1\n")
    old: str = commit(repo, "a")
    rk_out(repo, "staged", "T-1", *TASK)
    git(repo, "checkout", "-q", "main")
    put(repo, "two.txt", "1\n")
    commit(repo, "T-2: b")
    git(repo, "rebase", "-q", "main", "t/T-1")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--ff-only", "t/T-1")
    rk_out(repo, "land", "T-1", *TASK)
    e: Any = entry(repo, "T-1")
    assert e.commits == [old[:7], message_hash(repo)], e.commits
    assert [x["path"] for x in e.files] == ["one.txt"], e.files


def test_commit_with_two_tasks() -> None:
    repo: Path = trail_repo("two")
    both: str = commit(repo, "T-1, T-2: x")
    for i in ("T-1", "T-2"):
        assert "already recorded" not in rk_out(repo, "close", i, *TASK)
        assert entry(repo, i).commits == [both[:7]]
        assert f"commits {both[:7]}" in rk_out(repo, "show", i)
    rk_out(repo, "set", "T-3", "--commit", both)
    assert judged(repo) == {"T-1, T-2: x": (["T-1", "T-2", "T-3"], "line", "")}
    # recorded when git's short form had another length: not a second time
    long: str = commit(repo, "T-3: y")[:9]
    ledger_store.append(repo, lambda state: [
        model.make_event("lead", "set", "T-3", {"commits": [long]})
    ])
    rk_out(repo, "close", "T-3", *TASK)
    assert entry(repo, "T-3").commits == [long]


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


def test_a_hash_given_by_hand_leaves_its_change() -> None:
    repo: Path = trail_repo("changes", 4)
    marks: list[str] = []
    hashes: list[str] = []
    for n in range(7):
        put(repo, f"{n}.txt", f"{n}\n")
        hashes.append(commit(repo, f"c{n}"))
        shown: bytes = git(repo, "show").stdout
        said: str = git(repo, "patch-id", "--stable", stdin=shown).stdout.decode()
        marks.append(f"{hashes[-1][:7]}:{said[:16]}")

    def changes(eid: str) -> object:
        return entry(repo, eid).extra.get("changes")

    rk_out(repo, "set", "T-1", "--commit", hashes[0])
    assert changes("T-1") == marks[0], changes("T-1")
    rk_out(repo, "trail", "--settle", f"{hashes[1]}=T-1", f"{hashes[2]}=none")
    assert changes("T-1") == f"{marks[0]}, {marks[1]}", changes("T-1")
    assert changes("E-1") == marks[2], changes("E-1")
    rk_out(repo, "set", "T-1", "--commit", hashes[0])  # not a second time
    assert changes("T-1") == f"{marks[0]}, {marks[1]}", changes("T-1")
    rk_out(repo, "close", "T-2", *TASK, "--commit", hashes[3])
    assert changes("T-2") == marks[3], changes("T-2")
    rk_out(repo, "staged", "T-3", *TASK, "--commit", hashes[4])
    assert changes("T-3") == marks[4], changes("T-3")
    rk_out(repo, "land", "T-3", *TASK, "--commit", hashes[5])
    assert changes("T-3") == f"{marks[4]}, {marks[5]}", changes("T-3")
    rk_out(repo, "add", "event", "x", "--desc", "d", "--commit", hashes[6])
    assert changes("E-2") == marks[6], changes("E-2")
    # an empty commit has no change; one with a line needs none
    rk_out(repo, "set", "T-4", "--commit", commit(repo, "empty"))
    put(repo, "line.txt", "1\n")
    commit(repo, "T-4: line")
    rk_out(repo, "close", "T-4", *TASK)
    assert len(entry(repo, "T-4").commits) == 2 and changes("T-4") is None


def test_only_what_an_entry_holds_is_known_again() -> None:
    repo: Path = trail_repo("holds", 2)

    def reworded(subject: str) -> tuple[list[str], str, str]:
        git(repo, "commit", "-q", "--amend", "-m", subject)
        return judged(repo)[subject]

    def store(eid: str, commits: list[str]) -> None:
        ledger_store.append(repo, lambda state: [
            model.make_event("lead", "set", eid, {"commits": commits})
        ])

    put(repo, "a.txt", "1\n")
    store("T-1", [commit(repo, "a")[:7]])  # as kit 0.3.8 did: the hash and no more
    assert judged(repo)["a"] == (["T-1"], "ledger", "") and reworded("b") == NO_TASK
    rk_out(repo, "trail", "--settle", f"{message_hash(repo)}=T-2")
    assert reworded("c") == (["T-2"], "ledger", "")
    store("T-2", [])  # no longer its commit
    assert judged(repo)["c"] == NO_TASK
    rk_out(repo, "trail", "--settle", f"{message_hash(repo)}=none")
    assert reworded("d") == ([], "none", "")
    rk_out(repo, "drop", "E-1", "--note", "wrong")
    assert judged(repo)["d"] == NO_TASK


def test_a_dropped_decision_or_debt_is_no_reason() -> None:
    repo: Path = trail_repo("dropped-reason", 4)
    for then in ("nothing:x", "T-3", "nothing:y"):
        rk_out(repo, "add", "decision", "x", *DECIDED, "--then", then)
    rk_out(repo, "add", "debt", "y", *TASK)
    for eid, reason in (("T-1", "D-1"), ("T-2", "DB-1"), ("T-4", "D-3")):
        rk_out(repo, "set", eid, "--link", reason)
    assert "tasks without" not in rk_out(repo, "trail")
    for eid in ("D-1", "D-2", "DB-1"):
        rk_out(repo, "drop", eid, *TASK)
    rk_out(repo, "supersede", "D-3", "new", *DECIDED, "--then", "nothing:x")
    assert (  # a superseded decision was the reason when the work began
        "decision or debt\n  T-3 work 3\n  T-2 work 2\n  T-1 work 1\n\"nothing"
        in rk_out(repo, "trail")
    ), rk_out(repo, "trail")


def test_the_newest_tasks_are_shown() -> None:
    repo: Path = trail_repo("many-tasks", 23)
    out: str = rk_out(repo, "trail")
    assert "decision or debt\n  T-23 work 23\n  T-22 work 22\n" in out, out
    assert "  T-4 work 4\n  3 more: --json" in out and "T-3 " not in out, out


def test_project_in_a_subfolder() -> None:
    """Two projects in one git repo, each with its own ledger and its own T-1."""
    top: Path = new_repo("mono", "main", hook=False)
    paper: Path = top / "paper"
    for repo in (paper, top / "code"):
        (repo / "pm").mkdir(parents=True)
        (repo / "pm/ledger.jsonl").write_text("")
        trail("commit_hook").install_hook(repo)
        rk_out(repo, "add", "task", "work", *TASK)
    put(top, "code/x.txt", "1\n")
    theirs: str = commit(top, "T-1: theirs")
    put(top, "code/y.txt", "1\n")
    commit(top, "theirs")
    put(top, "paper/x.txt", "1\n")
    ours: str = commit(top, "T-1: ours")
    put(top, "paper/y.txt", "1\n")
    put(top, "code/z.txt", "1\n")
    commit(top, "both")
    # a branch whose merge changes nothing here: its commits did
    git(top, "checkout", "-q", "-b", "side")
    put(top, "paper/w.txt", "1\n")
    commit(top, "tried")
    git(top, "rm", "-q", "paper/w.txt")
    commit(top, "taken back")
    git(top, "checkout", "-q", "main")
    git(top, "merge", "-q", "--no-ff", "-m", "merge", "side")
    assert judged(paper) == {
        "T-1: ours": (["T-1"], "line", ""), "both": NO_TASK, "tried": NO_TASK,
        "taken back": NO_TASK,
    }, judged(paper)
    assert set(judged(top / "code")) == {"T-1: theirs", "theirs", "both"}
    rk_out(paper, "close", "T-1", *TASK)
    assert entry(paper, "T-1").commits == [ours[:7]], entry(paper, "T-1").commits
    rk_out(top / "code", "close", "T-1", *TASK)
    assert entry(top / "code", "T-1").commits == [theirs[:7]]


def test_a_short_hash_that_several_have() -> None:
    repo: Path = trail_repo("ambiguous", 1)
    tree: str = git(repo, "write-tree").stdout.decode().strip()
    who: str = "tester <t@example.invalid> 1800000000 +0000"
    head: str = f"tree {tree}\nauthor {who}\ncommitter {who}\n\n"
    several: str = "names several commits, give more digits"
    for kind, start, why in (
        ("commit", head, several), ("blob", "", "no such commit in this repo"),
    ):
        seen: dict[str, bytes] = {}
        for n in range(65537):  # two hashes that start with the same four digits
            text: bytes = f"{start}{n}\n".encode()
            key: str = hashlib.sha1(
                f"{kind} {len(text)}\0".encode() + text
            ).hexdigest()[:4]
            if key in seen:
                break
            seen[key] = text
        for raw in (seen[key], text):
            git(repo, "hash-object", "-t", kind, "-w", "--stdin", stdin=raw)
        for argv in (
            ("trail", "--settle", f"{key}=T-1"), ("set", "T-1", "--commit", key),
        ):  # fmt: skip
            out: str = rk_out(repo, *argv, rc=1)
            assert why in out and (why == several) == (several in out), (argv, out)


def test_what_came_from_main_is_not_the_work_of_a_task() -> None:
    """main merged into the task branch, then landed by a merge or a fast-forward: git
    does not say on which branch a merge commit was made."""
    for land in ("--no-ff", "--ff"):
        repo: Path = trail_repo(f"main-into-branch{land}")
        commit(repo, "start", "Task: none")
        git(repo, "checkout", "-q", "-b", "t/T-2")
        put(repo, "two.txt", "1\n")
        two: str = commit(repo, "two")
        rk_out(repo, "staged", "T-2", *TASK)
        git(repo, "checkout", "-q", "main")
        put(repo, "readme.txt", "1\n")
        commit(repo, "readme on main", "Task: none")
        git(repo, "checkout", "-q", "t/T-2")
        git(repo, "merge", "-q", "--no-edit", "main")
        assert trailers(repo) == "Task: T-2", message(repo)
        git(repo, "checkout", "-q", "main")
        git(repo, "merge", "-q", land, "--no-edit", "t/T-2")
        rk_out(repo, "land", "T-2", *TASK)
        e: Any = entry(repo, "T-2")
        assert [x["path"] for x in e.files] == ["two.txt"], (land, e.files)
        assert two[:7] in e.commits, (land, e.commits)
        # its own commit may lack a line, as one from before the trail started does
        git(repo, "checkout", "-q", "-b", "t/T-1")
        put(repo, "one.txt", "1\n")
        git(repo, "commit", "-q", "--no-verify", "-m", "one")
        rk_out(repo, "staged", "T-1", *TASK)
        git(repo, "checkout", "-q", "main")
        put(repo, "news.txt", "1\n")
        commit(repo, "news on main", "Task: none")
        git(repo, "checkout", "-q", "t/T-1")
        git(repo, "merge", "-q", "--no-edit", "main")
        git(repo, "checkout", "-q", "main")
        git(repo, "merge", "-q", land, "--no-edit", "t/T-1")
        rk_out(repo, "land", "T-1", *TASK)
        e = entry(repo, "T-1")
        assert [x["path"] for x in e.files] == ["one.txt"], (land, e.files)
    # a task with nothing but the merge has the merge
    git(repo, "checkout", "-q", "-b", "feature")
    put(repo, "big.txt", "1\n")
    commit(repo, "work", "Task: none")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "T-3: landed", "feature")
    rk_out(repo, "close", "T-3", *TASK)
    assert entry(repo, "T-3").commits == [message_hash(repo)], entry(repo, "T-3")


def test_one_commit_is_judged_as_in_the_list() -> None:
    """of_commit (rk trace HASH) and rk trail name the same task, also for a commit
    that was settled and then rebased."""
    repo: Path = trail_repo("one-commit")
    commit(repo, "start", "Task: none")
    git(repo, "checkout", "-q", "-b", "t/T-2")
    put(repo, "typo.txt", "1\n")
    git(repo, "commit", "-q", "--no-verify", "-m", "typo")
    rk_out(repo, "set", "T-1", "--commit", message_hash(repo))
    git(repo, "checkout", "-q", "main")
    commit(repo, "more", "Task: none")
    git(repo, "checkout", "-q", "t/T-2")
    git(repo, "rebase", "-q", "main")
    assert judged(repo)["typo"][:2] == (["T-1"], "ledger"), judged(repo)
    one: Any = trail().of_commit(repo, message_hash(repo))
    assert (one.tasks, one.source) == (["T-1"], "ledger"), one


def test_staged_and_land_keep_a_settled_commit() -> None:
    repo: Path = trail_repo("settled-staged")
    commit(repo, "start", "Task: none")
    put(repo, "typo.txt", "1\n")
    typo: str = commit(repo, "typo")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "one.txt", "1\n")
    commit(repo, "one")
    put(repo, "mine.txt", "1\n")
    mine: str = commit(repo, "by hand")
    rk_out(repo, "set", "T-1", "--commit", typo, "--commit", mine)
    rk_out(repo, "staged", "T-1", *TASK)
    paths: list[str] = ["mine.txt", "one.txt", "typo.txt"]
    e: Any = entry(repo, "T-1")
    assert typo[:7] in e.commits, e.commits
    assert sorted(x["path"] for x in e.files) == paths, e.files
    # rebased and staged again: the commit of the branch does not stand there twice
    git(repo, "checkout", "-q", "main")
    commit(repo, "more", "Task: none")
    git(repo, "checkout", "-q", "t/T-1")
    git(repo, "rebase", "-q", "main")
    rk_out(repo, "start", "T-1")
    rk_out(repo, "staged", "T-1", *TASK)
    e = entry(repo, "T-1")
    assert len(e.commits) == 3 and mine[:7] not in e.commits, e.commits
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--squash", "t/T-1")
    git(repo, "commit", "-q", "-m", "T-1: landed")
    rk_out(repo, "land", "T-1", *TASK)
    e = entry(repo, "T-1")
    assert typo[:7] in e.commits, e.commits
    assert sorted(x["path"] for x in e.files) == paths, e.files
    assert judged(repo)["typo"][0] == ["T-1"], judged(repo)["typo"]


def test_staged_reads_the_files_of_a_kept_commit_again() -> None:
    """The branch trace stores a file without a hash. Once the branch no longer holds
    it, the commit given by hand does: landed in parts, or taken back on the branch."""
    repo: Path = trail_repo("landed-in-parts")
    commit(repo, "start", "Task: none")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "one.txt", "1\n")
    commit(repo, "one")
    rk_out(repo, "staged", "T-1", *TASK)
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--squash", "t/T-1")
    git(repo, "commit", "-q", "-m", "T-1: first part")
    part: str = message_hash(repo)
    rk_out(repo, "set", "T-1", "--commit", part)
    git(repo, "checkout", "-q", "t/T-1")
    git(repo, "rebase", "-q", "main")
    put(repo, "two.txt", "1\n")
    commit(repo, "two")
    rk_out(repo, "start", "T-1")
    rk_out(repo, "staged", "T-1", *TASK)
    e: Any = entry(repo, "T-1")
    assert part in e.commits, e.commits
    assert sorted(x["path"] for x in e.files) == ["one.txt", "two.txt"], e.files
    # the branch changes a file of the commit given by hand, then takes that back
    put(repo, "one.txt", "1\n2\n")
    commit(repo, "more")
    rk_out(repo, "start", "T-1")
    rk_out(repo, "staged", "T-1", *TASK)
    put(repo, "one.txt", "1\n")
    commit(repo, "less")
    rk_out(repo, "start", "T-1")
    rk_out(repo, "staged", "T-1", *TASK)
    e = entry(repo, "T-1")
    assert part in e.commits, e.commits
    assert sorted(x["path"] for x in e.files) == ["one.txt", "two.txt"], e.files


def test_a_settled_squash_commit_stays_at_land() -> None:
    """It has the same change as the one commit of the branch, but it is on main: it is
    the landing, no older form of that commit."""
    repo: Path = trail_repo("settled-squash")
    commit(repo, "start", "Task: none")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "one.txt", "1\n")
    commit(repo, "one")
    rk_out(repo, "staged", "T-1", *TASK)
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--squash", "t/T-1")
    git(repo, "commit", "-q", "--no-verify", "-m", "Add the first part")  # no line
    squash: str = message_hash(repo)
    assert judged(repo)["Add the first part"] == NO_TASK
    rk_out(repo, "set", "T-1", "--commit", squash)
    rk_out(repo, "land", "T-1", *TASK)
    e: Any = entry(repo, "T-1")
    assert squash in e.commits, e.commits
    assert [x["path"] for x in e.files] == ["one.txt"], e.files
    assert judged(repo)["Add the first part"][0] == ["T-1"], judged(repo)


def test_a_settled_commit_is_found_when_short_hashes_grow() -> None:
    """git shows more digits in a grown repo, or on a computer set up that way."""
    repo: Path = trail_repo("longer-hashes")
    commit(repo, "start", "Task: none")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "one.txt", "1\n")
    commit(repo, "one")
    git(repo, "checkout", "-q", "main")
    put(repo, "typo.txt", "1\n")
    typo: str = commit(repo, "typo")
    rk_out(repo, "set", "T-1", "--commit", typo)
    git(repo, "config", "core.abbrev", "9")
    git(repo, "checkout", "-q", "t/T-1")
    for _ in range(2):
        rk_out(repo, "start", "T-1")
        rk_out(repo, "staged", "T-1", *TASK)
        e: Any = entry(repo, "T-1")
        assert [h for h in e.commits if typo.startswith(h)] == [typo[:9]], e.commits
        assert sorted(x["path"] for x in e.files) == ["one.txt", "typo.txt"], e.files
    # rebased: `changes` still has the short form, `commits` the long one
    git(repo, "checkout", "-q", "-b", "side", typo)
    git(repo, "checkout", "-q", "main")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    commit(repo, "before it", "Task: none")
    git(repo, "checkout", "-q", "side")
    git(repo, "rebase", "-q", "main")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--ff-only", "side")
    assert judged(repo)["typo"][0] == ["T-1"], judged(repo)["typo"]


def test_land_knows_the_base_it_is_given() -> None:  # T-532
    """main is the base of the config, dev the one of the command: a squash commit on
    dev, settled by hand, is the landing there too."""
    repo: Path = trail_repo("base-option")
    commit(repo, "start", "Task: none")
    git(repo, "branch", "dev")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "one.txt", "1\n")
    commit(repo, "one")
    rk_out(repo, "staged", "T-1", "--base", "dev", *TASK)
    git(repo, "checkout", "-q", "dev")
    git(repo, "merge", "-q", "--squash", "t/T-1")
    git(repo, "commit", "-q", "-m", "Add the first part")
    squash: str = message_hash(repo)
    rk_out(repo, "set", "T-1", "--commit", squash)
    rk_out(repo, "land", "T-1", "--base", "dev", *TASK)
    assert squash in entry(repo, "T-1").commits, entry(repo, "T-1").commits


def test_one_commit_under_two_lengths_is_stored_once() -> None:  # T-532
    """Given again after git's short hashes grew, or twice in one command."""
    repo: Path = trail_repo("again-longer")
    put(repo, "typo.txt", "1\n")
    typo: str = commit(repo, "typo")
    rk_out(repo, "set", "T-1", "--commit", typo)
    first: Any = entry(repo, "T-1")
    git(repo, "config", "core.abbrev", "9")
    for given in ((typo,), (typo[:7], typo)):
        rk_out(repo, "set", "T-1", *(x for h in given for x in ("--commit", h)))
        e: Any = entry(repo, "T-1")
        assert (e.commits, e.files, e.extra["changes"]) == (
            first.commits, first.files, first.extra["changes"]), (given, e)
    rk_out(repo, "set", "T-2", "--commit", typo[:7], "--commit", typo)
    e = entry(repo, "T-2")
    assert e.commits == [typo[:9]] and len(e.files) == len(first.files), e
    out: str = rk_out(repo, "add", "event", "x", "--desc", "d", "--commit", typo[:7],
                      "--commit", typo)
    assert len(entry(repo, "E-1").files) == len(first.files), out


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
    ledger_store.append(repo, lambda state: [model.make_event("lead", "set", eid, f)])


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
    assert e.commits == [one[:7]] and e.status == "done", e
    assert counts(repo, "T-1") == [("A", "one.txt", 2, 0, one[:7])]
    assert two[:7] not in head_part(repo, "T-1"), head_part(repo, "T-1")
    assert two[:7] in rk_out(repo, "show", "T-1").partition("history:")[2]
    assert e.extra["changes"].startswith(f"{one[:7]}:"), e.extra
    assert rk_out(repo, "search", "--file", "two.txt") == ""
    assert "T-1" not in rk_out(repo, "trace", "two.txt")
    assert judged(repo)["b"] == NO_TASK and judged(repo)["a"][0] == ["T-1"]
    rk_out(repo, "set", "T-1", "--commit", two)  # on purpose it comes back
    assert entry(repo, "T-1").commits == [one[:7], two[:7]]
    assert len(counts(repo, "T-1")) == 3 and judged(repo)["b"][0] == ["T-1"]
    # old out and new in, in one call; both out; the same one out and in
    rk_out(repo, "set", "T-2", "--commit", one)
    lines: int = (repo / "pm/ledger.jsonl").read_bytes().count(b"\n")
    rk_out(repo, "set", "T-2", "--commit-drop", one, "--commit", two)
    assert (repo / "pm/ledger.jsonl").read_bytes().count(b"\n") == lines + 1
    assert entry(repo, "T-2").commits == [two[:7]]
    assert one[:7] not in head_part(repo, "T-2"), head_part(repo, "T-2")
    assert {x[4] for x in counts(repo, "T-2")} == {two[:7]}, counts(repo, "T-2")
    rk_out(repo, "set", "T-2", "--commit-drop", two, "--commit", two)
    assert entry(repo, "T-2").commits == [two[:7]] and len(counts(repo, "T-2")) == 2
    rk_out(repo, "set", "T-1", "--commit-drop", one, "--commit-drop", two)
    assert (entry(repo, "T-1").commits, entry(repo, "T-1").files) == ([], [])
    assert "changes:" not in head_part(repo, "T-1"), head_part(repo, "T-1")


def test_commit_drop_refusals() -> None:
    repo: Path = trail_repo("drop-refused")
    store(repo, "T-1", commits=["abcd111", "abcd222", "fedc333"])
    before: bytes = (repo / "pm/ledger.jsonl").read_bytes()
    for given, want in (
        ("1234567", "--commit-drop 1234567: not a commit of T-1 "
         "(commits: abcd111, abcd222, fedc333)"),
        ("abcd", "--commit-drop abcd: names several commits of T-1 "
         "(abcd111, abcd222), give more digits"),
        ("HEAD", "--commit-drop HEAD: want a commit hash (4 to 40 hex digits)"),
    ):  # fmt: skip
        out: str = rk_out(repo, "set", "T-1", "--commit-drop", given, rc=1)
        assert out == f"error: {want}\n", out
    out = rk_out(repo, "set", "T-2", "--commit-drop", "abcd111", rc=1)
    assert "not a commit of T-2 (commits: none)" in out, out
    out = rk_out(repo, "set", "T-1", "T-2", "--commit-drop", "abcd111", rc=1)
    assert "--commit-drop sets one entry: give one ID" in out, out
    assert (repo / "pm/ledger.jsonl").read_bytes() == before
    # git has none of them: they go all the same, without a word about it
    out = rk_out(repo, "set", "T-1", "--commit-drop", "fedc3334444", "--commit-drop",
                 "abcd1")
    assert "warning" not in out, out
    assert entry(repo, "T-1").commits == ["abcd222"]


def test_commit_drop_after_staged() -> None:
    """rk staged stores the files of the whole branch in one: without one commit they
    are those of the others, each with its own lines."""
    repo: Path = trail_repo("drop-staged")
    put(repo, "old.txt", "".join(f"{n}\n" for n in range(9)))
    commit(repo, "start", "Task: none")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    git(repo, "mv", "old.txt", "new.txt")
    put(repo, "one.txt", "1\n2\n")
    put(repo, "a.txt", "1\n")
    one: str = commit(repo, "a")
    put(repo, "one.txt", "1\n3\n4\n")
    put(repo, "new.txt", "".join(f"{n}\n" for n in range(10)))
    two: str = commit(repo, "b")
    git(repo, "branch", "t/T-2")
    for eid in ("T-1", "T-2"):
        rk_out(repo, "staged", eid, *TASK)
        assert [x[:4] for x in counts(repo, eid)] == [
            ("A", "a.txt", 1, 0), ("A", "one.txt", 3, 0), ("R", "new.txt", 1, 0)
        ]
    rk_out(repo, "set", "T-1", "--commit-drop", one)
    assert counts(repo, "T-1") == [
        ("M", "new.txt", 1, 0, two[:7]), ("M", "one.txt", 2, 1, two[:7])
    ], counts(repo, "T-1")
    rk_out(repo, "set", "T-2", "--commit-drop", two)
    assert counts(repo, "T-2") == [
        ("A", "a.txt", 1, 0, one[:7]), ("A", "one.txt", 2, 0, one[:7]),
        ("R", "new.txt", 0, 0, one[:7]),
    ], counts(repo, "T-2")
    # the branch still has the commit: read again, it is there again
    rk_out(repo, "start", "T-1")
    rk_out(repo, "staged", "T-1", *TASK)
    assert entry(repo, "T-1").commits == [one[:7], two[:7]], entry(repo, "T-1")
    # landed by a merge that the entry holds too: no file counts twice
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "landed", "t/T-1")
    rk_out(repo, "land", "T-1", *TASK, "--commit", message_hash(repo))
    rk_out(repo, "set", "T-1", "--commit-drop", one)
    assert [x[1] for x in counts(repo, "T-1")] == ["a.txt", "new.txt", "one.txt"], (
        counts(repo, "T-1"))


def test_commit_drop_leaves_out_what_a_merge_of_the_base_brought() -> None:
    """The base was merged into the task's branch: without one commit the task has the
    files of its other commits, not those of the tasks that came in with the base."""
    repo: Path = trail_repo("drop-back-merge")
    commit(repo, "start", "Task: none")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "mine.txt", "1\n")
    one: str = commit(repo, "a")
    git(repo, "checkout", "-q", "main")
    put(repo, "other.txt", "x\n" * 50)
    commit(repo, "work of T-2", "Task: T-2")
    git(repo, "checkout", "-q", "t/T-1")
    git(repo, "merge", "-q", "--no-ff", "-m", "main into t/T-1", "main")
    put(repo, "mine2.txt", "1\n")
    two: str = commit(repo, "b")
    rk_out(repo, "staged", "T-1", *TASK)
    assert [x[1] for x in counts(repo, "T-1")] == ["mine.txt", "mine2.txt"]
    rk_out(repo, "set", "T-1", "--commit-drop", one)
    assert counts(repo, "T-1") == [("A", "mine2.txt", 1, 0, two[:7])], (
        counts(repo, "T-1"))


def test_commit_drop_keeps_the_files_of_a_merge_given_by_hand() -> None:
    """A fix after rk staged is in the task by the merge given at the landing: a drop
    of another commit does not take it."""
    repo: Path = trail_repo("drop-merge-given")
    commit(repo, "start", "Task: none")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "a.txt", "1\n")
    one: str = commit(repo, "a")
    put(repo, "b.txt", "1\n")
    commit(repo, "b")
    rk_out(repo, "staged", "T-1", *TASK)
    put(repo, "fix.txt", "1\n")
    commit(repo, "c", "Task: none")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "landed", "t/T-1")
    rk_out(repo, "land", "T-1", *TASK, "--commit", message_hash(repo))
    assert "fix.txt" in [x[1] for x in counts(repo, "T-1")], counts(repo, "T-1")
    rk_out(repo, "set", "T-1", "--commit-drop", one)
    assert {"b.txt", "fix.txt"} <= {x[1] for x in counts(repo, "T-1")}, (
        counts(repo, "T-1"))


def test_commit_drop_after_a_rebase() -> None:
    """The case of DB-311: staged, rebased, landed. The old commit goes, the rows of
    the new one stay; no later command brings the old one back."""
    repo: Path = trail_repo("drop-rebased")
    commit(repo, "start", "Task: none")
    git(repo, "checkout", "-q", "-b", "t/T-1")
    put(repo, "one.txt", "1\n")
    old: str = commit(repo, "a")
    rk_out(repo, "staged", "T-1", *TASK)
    git(repo, "checkout", "-q", "main")
    put(repo, "two.txt", "1\n")
    commit(repo, "more", "Task: none")
    git(repo, "rebase", "-q", "main", "t/T-1")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--ff-only", "t/T-1")
    new: str = message_hash(repo)
    rk_out(repo, "land", "T-1", *TASK)
    assert entry(repo, "T-1").commits == [old[:7], new]
    git(repo, "reflog", "expire", "--expire=now", "--all")
    git(repo, "gc", "-q", "--prune=now")
    assert git(repo, "cat-file", "-e", old, ok=False).returncode != 0
    assert "warning" not in rk_out(repo, "set", "T-1", "--commit-drop", old)
    want: list[tuple[str, str, int, int, str]] = [("A", "one.txt", 1, 0, new)]
    assert entry(repo, "T-1").commits == [new] and counts(repo, "T-1") == want
    for verbs in (("close",), ("staged", "land")):
        rk_out(repo, "reopen", "T-1", "--note", "again")
        for verb in verbs:
            rk_out(repo, verb, "T-1", *TASK)
            assert entry(repo, "T-1").commits == [new], (verb, entry(repo, "T-1"))
            assert counts(repo, "T-1") == want, (verb, counts(repo, "T-1"))


def test_commit_drop_and_the_task_line() -> None:
    """rk keeps no list of what was taken out: a commit that is on main and names the
    task by its line is recorded again when the task is closed again, one without the
    line is not."""
    repo: Path = trail_repo("drop-line")
    put(repo, "one.txt", "1\n")
    one: str = commit(repo, "a", "Task: T-1")
    put(repo, "two.txt", "1\n")
    two: str = commit(repo, "b")
    rk_out(repo, "close", "T-1", *TASK)
    rk_out(repo, "set", "T-1", "--commit", two)
    assert entry(repo, "T-1").commits == [one[:7], two[:7]]
    rk_out(repo, "set", "T-1", "--commit-drop", one, "--commit-drop", two)
    assert entry(repo, "T-1").commits == [] and counts(repo, "T-1") == []
    rk_out(repo, "reopen", "T-1", "--note", "again")
    rk_out(repo, "close", "T-1", *TASK)
    assert entry(repo, "T-1").commits == [one[:7]], entry(repo, "T-1")


def test_commit_drop_when_git_lacks_the_others() -> None:
    """The branch's rows cannot be read again: they stay, and a warning says so."""
    repo: Path = trail_repo("drop-lacks")
    row: dict[str, object] = {
        "path": "x.txt", "old": "", "status": "M", "add": 3, "del": 0, "commit": ""
    }
    own: dict[str, object] = {**row, "path": "y.txt", "commit": "fedc333"}
    store(repo, "T-1", commits=["abcd111", "abcd222", "fedc333"], files=[row, own])
    assert "warning" not in rk_out(repo, "set", "T-1", "--commit-drop", "fedc333")
    assert entry(repo, "T-1").files == [row]
    out: str = rk_out(repo, "set", "T-1", "--commit-drop", "abcd111")
    assert "warning: git does not have abcd222" in out, out
    assert entry(repo, "T-1").commits == ["abcd222"]
    assert entry(repo, "T-1").files == [row]
    out = rk_out(repo, "set", "T-1", "--commit-drop", "abcd222")
    assert "warning" not in out and entry(repo, "T-1").files == [], out


def test_change_of_very_many_commits() -> None:
    """More hashes than a command line holds (Windows: about 780) give their changes
    all the same; before, git did not start, which read as `no change`."""
    repo: Path = trail_repo("many-hashes")
    put(repo, "a.txt", "1\n")
    one: str = commit(repo, "a")
    want: dict[str, str] = trail()._patch_ids(repo, one)
    assert list(want) == [one], want
    assert trail()._patch_ids(repo, *[one] * 60000) == want


def test_a_change_that_git_cannot_read_is_said() -> None:
    """A settled commit that was rebased is known again by its change. When git cannot
    read that (here a file's content is missing, as in a partial clone without network)
    rk trail lists it as a gap: a warning says that this may be wrong."""
    repo: Path = trail_repo("lacks-content", 1)
    put(repo, "a.txt", "1\n")
    rk_out(repo, "trail", "--settle", f"{commit(repo, 'a')}=T-1")
    git(repo, "commit", "-q", "--amend", "-m", "b")
    assert "warning" not in rk_out(repo, "trail") and "0 gaps" in rk_out(repo, "trail")
    blob: str = git(repo, "rev-parse", "HEAD:a.txt").stdout.decode().strip()
    content: Path = repo / ".git/objects" / blob[:2] / blob[2:]
    content.chmod(0o644)  # git writes it read-only, Windows deletes no such file
    content.unlink()
    out: str = rk_out(repo, "trail")
    assert "1 gap" in out, out
    assert "warning: git cannot read what 1 commit changed (" in out, out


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
