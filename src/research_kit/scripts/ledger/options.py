"""Options and help texts that several commands share.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse

from research_kit.scripts import ledger

DESC: str = (
    "for a human reader, full sentences: what was done, why, which files in "
    "words (--note is the agent trace)"
)
DESC_REQUIRED: str = "required (imports exempt): " + DESC
DESC_NEEDED: str = "required unless the entry has a desc: " + DESC
DESC_REPLACES: str = "replaces the desc: " + DESC
NOTE_REASON: str = (
    "required: why it has this status now (added as a new line of the note and "
    "stored as the entry's `reason`)"
)
COMMIT: str = (
    "a commit that holds the work (repeatable): its files are stored; for a "
    "fix made without a task branch"
)
CHECKED: str = (
    "how we know it worked: a test, a run, or the user looked at it; without it the "
    f"finished entry shows as `{ledger.constants.NOT_CHECKED}` (land and close keep "
    "what "
    "staged stored)"
)
PIN: str = (
    "pin it: it matters beyond its moment (a standing rule, a change of direction)"
)
MILESTONE: str = "a release or submission this entry marks, e.g. 0.3.0"


def link(p: argparse.ArgumentParser) -> None:
    """The entries it links to."""
    p.add_argument(
        "--link", "--links", dest="link", action="append", default=[],
        metavar="ID[,ID...]", help="link to these entries (repeatable)",
    )


def fixes(p: argparse.ArgumentParser) -> None:
    """The debts a task repairs."""
    p.add_argument(
        "--fixes", action="append", default=[], metavar="DB-n[,DB-n]",
        help="on a task: the debts it repairs (repeatable); they are staged and closed "
        "with it, once all tasks that repair them are as far",
    )


def place(p: argparse.ArgumentParser) -> None:
    """Where a planned stage stands in the queue."""
    one = p.add_mutually_exclusive_group()
    one.add_argument("--before", default=None, metavar="S")
    one.add_argument("--after", default=None, metavar="S")


def decision(p: argparse.ArgumentParser) -> None:
    """What follows from a decision, and why it was made."""
    p.add_argument(
        "--then", action="append", default=[], metavar="WHAT",
        help="a decision needs it, what follows (repeatable): "
        f"{ledger.constants.THEN_FORMS}",
    )
    p.add_argument(
        "--then-task", action="append", default=[], metavar="TITLE",
        help="log this task with the decision and name it as what follows "
        "(repeatable)",
    )
    p.add_argument(
        "--because", default=None, metavar="TEXT",
        help="a decision needs it: what triggered it, in the user's words where "
        "there are any",
    )
    p.add_argument(
        "--rejected", default=None, metavar="TEXT",
        help="the options a decision turned down, one line",
    )


def opening(p: argparse.ArgumentParser) -> None:
    """Why a stage opens."""
    p.add_argument(
        "--why", default=None, metavar="TEXT",
        help="a stage that opens needs it: why, in one or two sentences, in the "
        "user's words when they gave a reason; it is never changed later",
    )
    p.add_argument(
        "--why-by", choices=("user", "agent"), default=None,
        help="a stage that opens needs it: whose words --why holds",
    )
    origin(p)


def origin(p: argparse.ArgumentParser) -> None:
    """The decisions a stage comes from."""
    p.add_argument(
        "--from", dest="from_", action="append", default=[], metavar="D-n[,D-n]",
        help="the decisions the stage comes from (repeatable)",
    )
