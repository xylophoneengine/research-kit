"""What test_trail.py and test_commit_hook.py share: rk loaded, git kept from this
computer's config, and the throwaway repos of a run."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
# pyrefly: ignore[missing-import] -- tests/ is on sys.path at run time
import ledger_lines  # noqa: E402

# pyrefly: ignore[missing-import] -- tests/ is on sys.path at run time
import test_stand_in as stand  # noqa: E402

if TYPE_CHECKING:
    from research_kit.scripts.ledger.core.entry import Entry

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
ledger_git: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.git.reading"
)
git_call_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.git_call"
)
reading_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.reading"
)
change_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.change"
)
writing_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.writing"
)
session_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.session"
)
naming_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.naming"
)
if stand.WINDOWS:  # sh, awk and sed are Git's own there
    os.environ["PATH"] = stand.bare_path() + os.pathsep + os.environ["PATH"]

for _var in git_call_mod.GIT_LOCAL_ENV:  # the suite may run inside a git hook
    os.environ.pop(_var, None)
# no config of this computer (a global core.hooksPath), here and in the kit's
# calls
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
os.environ["RK_HARNESS"] = "claude-code"

ROOT: list[Path] = []  # the run's temp folder, set by main()
GIT: str = shutil.which("git") or "git"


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
    if stand.WINDOWS:  # a shell reads the two editors
        for x in {"GIT_EDITOR", "GIT_SEQUENCE_EDITOR"} & env.keys():
            env[x] = env[x].replace("\\", "/")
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
    """A file `name`, staged."""
    (repo / name).write_text(f"{name}\n")
    git(repo, "add", name)


def message(repo: Path) -> str:
    """The message of HEAD."""
    return git(repo, "log", "-1", "--format=%B").stdout.decode().strip()


def trailers(repo: Path) -> str:
    """What git itself reads as the trailers of HEAD."""
    return git(repo, "log", "-1", "--format=%(trailers)").stdout.decode().strip()


def listed(*items: str) -> str:
    """The end of a message that names `items`: "T-5", or "T-5 <lasting id>"."""
    lines: list[str] = [
        f"\n  - {number}{f' ({uid})' if uid else ''}"
        for number, _, uid in (x.partition(" ") for x in items)
    ]
    return f"Ledger:{''.join(lines)}"


def made(repo: Path) -> bool:
    """Whether the repo has a commit."""
    return git(repo, "rev-parse", "-q", "--verify", "HEAD", ok=False).returncode == 0


TASK: tuple[str, ...] = ("--note", "n", "--desc", "d")


def rk_out(repo: Path, *argv: str, rc: int = 0) -> str:
    """What `rk <argv>` prints, stderr too."""
    # in this process: a new Python for each call makes the suites far slower
    code, out = rk._inproc([*argv, "--repo", str(repo)], True)  # noqa: SLF001
    assert code == rc, (argv, code, out)
    return str(out)


def trail_repo(name: str, tasks: int = 3, hook: bool = True) -> Path:
    """new_repo on main with a ledger that holds T-1 ... T-<tasks>."""
    repo: Path = new_repo(name, "main", hook=False)
    (repo / "pm").mkdir(parents=True, exist_ok=True)
    ledger_lines.init(repo)
    if hook:  # first: a task from before is not asked for its reason
        trail("commit_hook").install_hook(repo)
    for n in range(1, tasks + 1):
        rk_out(repo, "add", "task", f"work {n}", *TASK)
    return repo


def config(repo: Path, **keys: str) -> None:
    """Sets `keys` in pm/config.json."""
    path: Path = repo / "pm/config.json"
    old: dict[str, str] = json.loads(path.read_text()) if path.exists() else {}
    path.write_text(json.dumps({**old, **keys}))


def commit(repo: Path, *parts: str, args: tuple[str, ...] = (), **env: str) -> str:
    """A commit with the message paragraphs `parts`; its full hash."""
    flags: list[str] = [x for p in parts for x in ("-m", p)]
    # pyrefly: ignore[bad-argument-type] -- env holds only environment variables
    git(repo, "commit", "--allow-empty", *args, *flags, **env)
    return git(repo, "rev-parse", "HEAD").stdout.decode().strip()


def put(repo: Path, name: str, text: str) -> None:
    """A file with `text`, staged."""
    (repo / name).write_text(text)
    git(repo, "add", name)


def entry(repo: Path, eid: str) -> Read:
    """The entry `eid` of the ledger."""
    return reading_mod.load(repo)[eid]


def judged(repo: Path, older: bool = False) -> dict[str, tuple[list[str], str, str]]:
    """Subject -> (tasks, source, why) of the commits rk trail judges."""
    got: list[Any] = trail().commits(repo, reading_mod.load(repo), older)
    assert len({c.subject for c in got}) == len(got), got
    return {c.subject: (c.tasks, c.source, c.why) for c in got}


NO_TASK: tuple[list[str], str, str] = ([], "gap", "no task named")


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
    moved: list[str] = [change_mod.line_key(b)]
    return a, b, *(
        ledger_line("renumber", day, to=to, lines=moved)
        for day, to in ((5, "T-2"), (6, "T-3"))
    )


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
        return {**line, "ids": {line["id"]: change_mod.line_key(line)}}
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


def key(n: int) -> str:
    """The lasting id of the entry made up as number `n`."""
    return f"{n:016x}"


def left(eid: str, to: str, n: int, day: int) -> dict[str, Any]:
    """The line of January `day` by which the entry key(n) gets the number `to`."""
    line: dict[str, Any] = ledger_line("renumber", day, to=to)
    return {**line, "id": eid, "ids": {eid: key(n), to: key(n)}}
