"""rk commit: the commit of what is staged, with a message that names its entries, and
the note of it at each of them (D-774, D-790).

The text of the message stands in git/message.py. Where only the user commits, rk
prints the message and commits nothing. An amend and the end of a merge, rebase,
cherry-pick or revert stay with git.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, git, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import stages


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk commit."""
    p: argparse.ArgumentParser = arguments.options.add_command(
        commands, common, "commit", "Commits what is staged (git add <files> first), "
        "ends the message with the list of its entries and notes the commit at each."
    )
    p.add_argument(
        "ids", nargs="+", metavar="ID",
        help="the entries that the commit belongs to; none for a release or a typo",
    )
    p.add_argument(
        "--title", required=True,
        help="what changed, in plain words: one line without an entry's number, at "
        f"most {git.message.TITLE_MAX} characters",
    )
    p.add_argument(
        "--body", type=Path, metavar="FILE", help="a file with the text below the title"
    )
    p.add_argument(
        "-C", dest="folder", type=Path, metavar="FOLDER",
        help="commit in this worktree of the project, not in the one you stand in",
    )


# ---- the message --------------------------------------------------------------------


def _check_who(repo: Path, who: str) -> None:
    """Refuses a teammate: only the lead commits (D-301)."""
    sid: str = project.session.session_id()
    if who not in ("lead", "user") or any(
        r.get("role") == "teammate" and r.get("sid") == sid
        for r in (stages.sessions.session_records(repo) if sid else [])
    ):
        raise ledger.errors.LedgerError(
            "a teammate does not commit: list the files in your report, the lead "
            "commits them"
        )


def _entries(state: core.entry.State, refs: list[str]) -> list[str]:
    """The ids that `refs` name; [] for none."""
    if refs == ["none"]:
        return []
    if "none" in refs:
        raise ledger.errors.LedgerError("name entries or none, not both")
    ids, bad = arguments.checks.real_ids(state, refs)
    if bad:
        raise arguments.checks.refuse(bad)
    return ids


def _body(path: Path | None) -> str:
    """The text in the file of --body; "" without one."""
    if path is None:
        return ""
    try:
        text: str = path.read_text(encoding="utf-8-sig").strip("\n")
    except (OSError, UnicodeDecodeError) as e:
        raise ledger.errors.LedgerError(
            f"--body {path}: want a file with UTF-8 text ({e})"
        ) from None
    if git.message.named(text) is not None:
        raise ledger.errors.LedgerError(
            f"--body {path}: a line in it names entries (Ledger: or Task:). Take it "
            "out and name them in the command, rk writes the list"
        )
    return text


def _message(top: Path, title: str, body: str, names: list[str]) -> str:
    """The whole message. The list joins a last paragraph of trailers, so that git still
    reads those; else a blank line stands before it."""
    text: str = f"{title}\n\n{body}" if body else title
    r: subprocess.CompletedProcess[bytes] | None = project.git_call.git_commit(
        top, ["interpret-trailers", "--no-divider", "--parse"], f"{text}\n".encode()
    )
    joins: bool = r is not None and r.returncode == 0 and bool(r.stdout.strip())
    return f"{text}{'' if joins else chr(10)}\n{git.message.listed(names)}\n"


# ---- the commit ---------------------------------------------------------------------


def _worktree(repo: Path, folder: Path) -> Path:
    """The worktree of `repo` that `folder` (-C) is in; refuses any other folder."""
    at: Path = folder.resolve()
    top: Path | None = project.place.checkout(at) if at.is_dir() else None
    if top is not None and top == project.place.checkout(repo):
        return repo
    if top is None or project.place.main_checkout(top) != repo:
        raise ledger.errors.LedgerError(
            f"-C {folder}: no worktree of this project ({repo}); git worktree list "
            "names them"
        )
    return top


def _said(r: subprocess.CompletedProcess[bytes] | None) -> str:
    """What git, and the hooks it ran, said."""
    if r is None:
        return "git cannot run"
    return (r.stdout + r.stderr).decode(errors="replace").strip()


def _check_staged(top: Path) -> None:
    """Refuses unless something but the ledger is staged; a commit that only takes the
    ledger out of git may go."""
    if why := project.git_call.skip_reason(top):
        raise ledger.errors.LedgerError(f"{why}: nothing to commit to")
    paths: subprocess.CompletedProcess[bytes] | None = project.git_call.git_ok(
        top, ["rev-parse", *(
            w for x in ledger.constants.GIT_BUSY for w in ("--git-path", x)
        )]
    )
    if paths and any(
        (top / x).exists() for x in os.fsdecode(paths.stdout).splitlines()
    ):
        raise ledger.errors.LedgerError(
            "a merge, rebase, cherry-pick or revert is unfinished: end it with git "
            "(git status says how), then run rk commit"
        )
    r: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
        top, ["status", "--porcelain", "-z", "--no-renames", "--untracked-files=no"]
    )
    if r is None or r.returncode != 0:
        raise ledger.errors.LedgerError(f"git cannot say what is staged: {_said(r)}")
    staged: list[str] = [
        x for x in os.fsdecode(r.stdout).split("\0") if x and x[0] != " "
    ]
    if not staged:
        raise ledger.errors.LedgerError(
            "nothing is staged: git add <files>, then the same rk commit again"
        )
    pre: str = project.git_call.git_prefix(top) or ""
    own: tuple[str, str] = (
        f"{pre}{ledger.constants.LEDGER_REL}", f"{pre}{ledger.constants.DIR_REL}/"
    )
    if any(x[0] != "D" for x in staged) and all(
        x[3:] == own[0] or x[3:].startswith(own[1]) for x in staged
    ):
        raise ledger.errors.LedgerError(
            "only the ledger is staged, and it is never committed alone: git add the "
            "files of the work too, or leave it for the next commit"
        )


def _new_weeks(top: Path) -> list[str]:
    """The weekly files that the commit takes along: those git does not know yet, where
    it has the ledger (D-789)."""
    local: bool = project.config.read_config(top)["pm"] == "local"
    if local or not project.git_call.git_tracked(top, ledger.constants.LEDGER_REL):
        return []
    return git.reading.untracked_weeks(top, ignored=False)


def _commit(top: Path, text: str, weeks: list[str]) -> str:
    """Commits what is staged and `weeks`; the hash as the ledger stores it. When git or
    a hook says no, the index is as before."""
    for x in weeks:
        r = project.git_call.git_commit(top, ["add", "--", x])
        if r is None or r.returncode != 0:
            break
    else:
        r = project.git_call.git_commit(top, ["commit", "-q", "-F", "-"], text.encode())
    if r is None or r.returncode != 0:
        for x in weeks:
            project.git_call.git_commit(top, ["reset", "-q", "--", x])
        raise ledger.errors.LedgerError(
            f"there is no commit, and the ledger is as before: {_said(r)}"
        )
    if said := _said(r):
        print(said, file=sys.stderr)
    return git.reading.stored_hash(top, "HEAD")


def _note(repo: Path, who: str, h: str, uids: list[str]) -> None:
    """Stores commit `h` at the entries with the lasting ids `uids`, in one write."""

    def events(state: core.entry.State) -> list[core.change.Event]:
        found: list[core.entry.Entry] = [
            arguments.checks.entry_of(state, x) for x in uids
        ]
        return [
            project.session.make_event(
                who, "set", e.id, git.reading.trace_fields(repo, state, e, [h])
            )
            for e in found
        ]

    if uids:
        persistence.writing.append(repo, events)


def run(a: argparse.Namespace) -> int:
    """rk commit."""
    repo: Path = arguments.checks.repo_of(a)
    who: str = entry_types.naming.valid_name(a.who, "--who")
    _check_who(repo, who)
    title: str = git.message.valid_title(
        a.title, project.config.known_types(repo).values()
    )
    body: str = _body(a.body)
    state: core.entry.State = persistence.reading.load(repo)
    ids: list[str] = _entries(state, a.ids)
    reader: git.commits.Reader = git.commits.Reader(repo, state)
    uids: dict[str, str] = {i: reader.uid(i) for i in ids}
    top: Path = (
        _worktree(repo, a.folder) if a.folder else git.reading.own_checkout(repo)
    )
    text: str = _message(top, title, body, [f"{i} {x}" for i, x in uids.items()])
    named: str = "\n".join(f"  {i} {state[i].title}" for i in ids) or "  no entry"
    if not project.config.rk_commits(repo):
        print(text, end="")
        print(
            f"nothing is committed: in this project the user commits. Hand them the "
            f"message above, it names\n{named}", file=sys.stderr,
        )
        return 0
    _check_staged(top)
    weeks: list[str] = _new_weeks(top)
    h: str = _commit(top, text, weeks)
    print(f"committed {h}: {title}\n{named}")
    for x in weeks:
        print(f"  with the new ledger file {x}")
    # a stage records no commits: the list in the message names it
    work: list[str] = [i for i in ids if state[i].type != "stage"]
    try:
        _note(repo, who, h, [uids[i] for i in work])
    except Exception as e:  # noqa: BLE001 - whatever it is, the commit is made
        lines: str = "\n".join(f"  rk set {i} --commit {h}" for i in work)
        print(
            f"error: the commit is made, do not repeat it, but the ledger does not "
            f"have it yet ({e}). This notes it:\n{lines}"
        )
        return 1
    return 0
