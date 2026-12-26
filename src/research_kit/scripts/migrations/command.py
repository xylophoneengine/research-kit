"""rk migrate: the ledger in the form of today, with all that belongs to it."""

from __future__ import annotations

import argparse
from pathlib import Path

from research_kit.scripts import kit, ledger, migrations
from research_kit.scripts.ledger import git, project, search
from research_kit.scripts.ledger.persistence import jsonl
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

HELP: str = """\
There is no way back. First every computer that uses the project has rk 0.3.10, has
synced, and has closed its sessions. Then one computer moves the ledger, the others only
pull. All steps: rk guide migrate-weeks

The ledger becomes one text file per week, as pm/ledger/2026/12-W52-ledger.jsonl. rk
writes the files beside the old one, compares every line and every entry, and only
then switches; the old file is kept in pm/backups/. Broken off anywhere, the same
command finishes it. An rk before 0.3.10 stops at the new form and changes nothing."""
IN_STEP: str = (  # DB-397: said before the move
    "moving the ledger, without a way back. Every computer that uses this project must "
    "have rk 0.3.10 and the same state of the project by now: what one of them still "
    "writes in the old form can take away links, files and notes"
)


def _parser() -> argparse.ArgumentParser:
    """The options of rk migrate."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk migrate", description=HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--repo", type=Path, default=None)
    p.add_argument(
        "--from", dest="file", type=Path, metavar="FILE",
        help="take in the lines that FILE has more: a backup, a copy, an old ledger",
    )
    return p


def _refresh_git_blocks(repo: Path) -> list[str]:
    """Brings the kit's blocks of .gitattributes and .gitignore up to date, so that git
    joins weekly files and leaves the backup out; which of the two that changed. Not
    where pm/ is local only."""
    if project.config.read_config(repo)["pm"] == "local":
        return []
    changed: dict[str, bool] = {
        ".gitattributes": kit.files.GITATTRIBUTES.refresh(repo / ".gitattributes"),
        ".gitignore": kit.files.ensure_gitignore(repo),
    }
    return [name for name, is_new in changed.items() if is_new]


def _renew_hook(repo: Path) -> None:
    """Brings the commit hook of an older rk up to date: that one does not say when a
    commit leaves out the file of a week. Where rk has no hook it stays so. What goes
    wrong is told, the move stands."""
    if git.commit_hook.hook_state(repo).state != "old":
        return
    kit.setup.install_hook(repo)
    if git.commit_hook.hook_state(repo).state == "old":
        print("the move stands; for the commit hook run rk sync --write")


def _embed(repo: Path) -> None:
    """The new index has no vectors: where search by meaning is on, every entry without
    one is embedded. What goes wrong is told, the move stands."""
    if not search.find.semantic_setup(repo):
        return
    print("search by meaning: rk index --embed", flush=True)
    if ledger.cli.main(["index", "--embed", "--repo", str(repo)]):
        print("the move stands; for search by meaning run rk index --embed later")


def _say_next(repo: Path) -> None:
    """What the user does after a move."""
    print("now: follow rk guide sync")
    local: bool = project.config.read_config(repo)["pm"] == "local"
    if not local and project.place.git_folder(repo) is not None:
        files: list[str] = ["pm/ledger*", ".gitattributes", ".gitignore"]
        # git add refuses the whole line for a path that .gitignore leaves out
        if project.git_call.git_ok(repo, ["check-ignore", jsonl.weekly.FILE]):
            files = files[1:]
        print(f"then commit: {project.git_call.add_line(repo, *files)}")


def _migrate(repo: Path) -> None:
    """The ledger first, since only its move may be refused. Then each step does what is
    missing, also for a move that broke off after the ledger's part."""
    old: bool = bool(migrations.needed(repo))
    if old:
        print(IN_STEP, flush=True)
    print("\n".join(migrations.migrate(repo)), flush=True)
    listed: list[str] = v0_3_9_to_v0_3_10.move.list_old_commits(repo)
    if listed:
        print("\n".join(listed), flush=True)
    changed: list[str] = _refresh_git_blocks(repo)
    if changed:
        print(
            f"changed: rk's block in {' and '.join(changed)}, so that git joins the "
            "weekly files of two computers and leaves the backups out"
        )
    _renew_hook(repo)
    _embed(repo)
    if old or changed or listed:
        _say_next(repo)


def main(argv: list[str]) -> int:
    """rk migrate, or with --from the lines that another file has more."""
    a: argparse.Namespace = _parser().parse_args(argv)
    try:
        repo: Path = project.place.repo_for(a.repo)
        if a.file is not None:
            print("\n".join(v0_3_9_to_v0_3_10.late.from_file(repo, a.file)))
        else:
            _migrate(repo)
    except (OSError, jsonl.weekly.Unreadable) as e:  # ahead of its base LedgerError
        err: OSError = e.err if isinstance(e, jsonl.weekly.Unreadable) else e
        print(
            f"error: {jsonl.weekly.file_error(err)}; put that right, then run the "
            "command again: it finishes what was begun"
        )
        return 1
    except ledger.errors.LedgerError as e:
        print(f"error: {e}")
        return 1
    return 0
