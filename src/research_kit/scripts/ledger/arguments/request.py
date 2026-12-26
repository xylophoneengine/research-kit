"""What rk add was asked to write."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field, fields

# ---- what was asked for -------------------------------------------------------------


@dataclass
class NewEntry:
    """An entry that somebody wants to add, not checked yet."""

    type: str
    title: str
    owner: str | None = None
    stage: str | None = None
    note: str = ""
    desc: str = ""
    link: list[str] = field(default_factory=list)
    ref: list[str] = field(default_factory=list)
    status: str | None = None
    checked: str | None = None
    label: str | None = None
    pin: bool = False
    milestone: str | None = None
    # a stage
    open: bool = False
    follows: str | None = None
    before: str | None = None
    after: str | None = None
    why: str | None = None
    why_by: str | None = None
    from_: list[str] = field(default_factory=list)
    # a decision
    then: list[str] = field(default_factory=list)
    then_task: list[str] = field(default_factory=list)
    because: str | None = None
    rejected: str | None = None
    # a task
    fixes: list[str] = field(default_factory=list)
    # a decision or a task
    rests_on: list[str] = field(default_factory=list)
    # an event
    commit: list[str] = field(default_factory=list)
    next: str | None = None
    # history that was written elsewhere: it is taken as it was
    imported: bool = False
    source: str | None = None
    legacy_id: str | None = None
    date: str | None = None

    @classmethod
    def from_args(cls, a: argparse.Namespace) -> NewEntry:
        """What the command line of rk add asks for."""
        return cls(**{f.name: getattr(a, f.name) for f in fields(cls)})

    def given(self, *options: str) -> bool:
        """Whether one of these options has another value than its default."""
        blank: NewEntry = NewEntry("", "")
        return any(getattr(self, o) != getattr(blank, o) for o in options)
