"""The data of the story, of a thread and of a trace: one class for each box of their
JSON, and one for each record that the files of this folder hand to each other.

At run time every box is a plain dict; the classes say which fields it has. A class
that builds on others has their fields too. Days are `YYYY-MM-DD`, "" stands for none.
"""

from __future__ import annotations

from typing import Literal, TypedDict, Union

# ---- an entry, in few fields --------------------------------------------------------


class Ref(TypedDict):
    """An entry by its id and title."""

    id: str
    title: str


class MaybeRef(TypedDict, total=False):
    """An entry by its id and title, or {} for none."""

    id: str
    title: str


class Brief(Ref):
    """The few fields of an entry that a story line needs."""

    type: str
    status: str
    owner: str


# ---- what the ledger and its index hold ---------------------------------------------


class LogLine(TypedDict):
    """A line of the ledger, as the index has it."""

    line: int
    ts: str
    ev: str  # "add", "set", "claim" or "renumber"
    id: str
    sid: str  # the session that wrote it
    status: str  # the one it gives the entry, "" for a line that gives none
    keys: str  # the fields it sets, with commas between them


# lines added and removed; -1 in the ledger for a binary file. No class, since `del` is
# a word of Python
Size = TypedDict("Size", {"add": int, "del": int})


class FileChange(Size):
    """A file that a task changed, as the ledger has it."""

    path: str
    old: str  # its path before a rename
    status: str  # A, M, D or R
    commit: str


class Visits(TypedDict, total=False):
    """The file with the user's visits to the status page. An older viewer wrote no
    `lines` and `had`, a broken file counts as {}."""

    last: str  # the newest visit
    before: str  # the one before it
    lines: str  # the hashes of the ledger's lines, in the order in which they came
    had: dict[str, int]  # how many of them there were at each visit


# ---- the story: releases ------------------------------------------------------------


class Release(TypedDict):
    """A release; `id` is the entry that marks it."""

    name: str
    date: str
    id: str
    stage: str


class MarkedRelease(Release):
    """A release with its place in the ledger (not in the JSON)."""

    line: int  # of the moment it stands for
    ts: str
    mark: LogLine  # that set the milestone
    first: int  # the line that set it first


class SinceRelease(TypedDict, total=False):
    """What happened since the newest release, {} when none is marked."""

    name: str
    done: int  # tasks
    decisions: int


# ---- the story: a stage -------------------------------------------------------------


class Counted(TypedDict):
    """How many entries, and of which types."""

    entries: int
    by_type: dict[str, int]  # by the prefix of the ids: {"T": 38, "D": 14}


class Goal(TypedDict):
    """What a stage is for."""

    goal: str  # its own description
    spec: MaybeRef  # the decision that approved its spec


class Decided(Brief):
    """A decision, and why it is listed."""

    cites: int
    pin: bool
    replaced_by: str


class Decisions(TypedDict):
    """The first decisions of a stage, and how many it has."""

    decided: list[Decided]
    decided_total: int


class Replaced(TypedDict):
    """A decision that took the place of another."""

    old: str
    new: str


class AllDecisions(Decisions):
    """The decisions of a stage, and which replaced which."""

    replaced: list[Replaced]
    replaced_total: int


class LeftOpen(TypedDict):
    """What of a stage is not finished."""

    left_open: list[Brief]
    left_open_total: int


class ChangedFile(Size):
    """A file with all that a stage added and removed in it."""

    path: str


class ChangedFiles(TypedDict):
    """The files that a stage changed most."""

    files: list[ChangedFile]
    files_more: int
    files_coverage: list[int]  # [done tasks that name their files, done tasks]


class Made(TypedDict):
    """The tasks of a stage in numbers; `dropped`: all that ended without being done."""

    done: int
    dropped: int
    open: int


# the first and the last day of a stage; no class, since `from` is a word of Python
Window = TypedDict("Window", {"from": str, "to": str})


class Digest(Ref, Window, Counted, Goal, AllDecisions, LeftOpen, ChangedFiles):
    """A stage in numbers and short lists."""

    status: str
    open: bool
    last: str  # the last day on which something happened
    claim: str  # the session that works on it
    claim8: str  # the same, short
    active_days: int
    sessions: list[str]
    reopened: int  # how often
    first_decision: MaybeRef  # of the user
    reason: str  # why it ended or paused
    releases: list[str]  # their names, newest first
    made: Made


class Sentence(TypedDict):
    """A sentence of a stage's result, with the entries that show it is true."""

    text: str
    ids: list[str]
    verdict: str  # "supported" or what is wrong, "" while nobody checked it


class Turn(Ref):
    """A turning point; `how`: what made it one."""

    how: str


class Chapter(TypedDict):
    """A stage as it is told: why, result, turning points, what is left."""

    why: str
    why_by: str  # who wrote it down: "user", "agent" or "afterwards"
    why_from: list[str]  # ids
    result: list[Sentence]
    checked: str  # "yes", "not checked", "not recorded then" or ""
    unchecked: str  # why the stage was closed without a checked result
    again: list[str]  # sentences whose entries changed since the check
    turns: list[Turn]
    turns_picked: bool  # by hand
    dropped: list[Ref]
    open: int
    to_do: int  # decisions still to carry out
    proof: list[int]  # [checked tasks, finished tasks]
    unrecorded: int  # tasks finished before rk asked for a check
    finished: dict[str, int]  # what is finished beside the tasks, by type
    corrections: list[str]


class Block(Digest):
    """A stage of the story."""

    chapter: Chapter


# ---- the story: where the project is now --------------------------------------------


class Running(Brief):
    """A running entry of an open stage."""

    started: str


class LooseRunning(Brief):
    """A running entry outside the open stages."""

    stage: str


class NowStage(Ref, Goal, Decisions):
    """An open stage: who works on it, what runs, what waits for the user."""

    claim: str
    claim8: str
    since: str  # the day of the claim
    running: list[Running]
    running_total: int
    needs_you: list[Brief]
    needs_you_total: int


class Now(TypedDict):
    """Where the project is now."""

    stages: list[NowStage]
    planned: list[Ref]
    other_running: list[LooseRunning]
    other_running_total: int


# ---- the story: the strip, what happened since the last visit -----------------------


class StoppedOn(TypedDict, total=False):
    """The event in which whoever stopped last named the next step; {} for none, or when
    a task or a debt has changed since."""

    id: str
    title: str
    stage: str
    ts: str


class Step(Ref):
    """An entry that is in work or comes next."""

    status: str
    stage: str
    ts: str  # its last change; of a finished one, when it was finished


class Steps(TypedDict):
    """What is in work or comes next."""

    items: list[Step]  # in work: at most overview.STEPS_MAX; coming next: all
    total: int  # with those that are left out


class Item(Ref):
    """A change since the visit."""

    ts: str
    kind: str  # one of overview.KINDS, or "other"
    what: str  # the word to print: "decided", "released 0.3.8"
    stage: str
    shown: bool  # by default


class Need(Ref):
    """An entry that waits for the user."""

    stage: str
    why: str


class Strip(TypedDict):
    """What happened since the user's last visit, and the next step."""

    since: str
    known: bool  # False: no earlier visit is known, `since` is seven days ago
    on: StoppedOn
    next: str  # as `on` says it, "" without that
    work: Steps  # running tasks and debts, else those finished last
    coming: Steps  # what waits to land, then all open tasks; none of the user's
    items: list[Item]  # oldest first, at most overview.ITEMS_MAX
    items_total: int
    counts: dict[str, int]  # by kind, of all items
    needs: list[Need]
    put_off: int  # questions the user put off, which are not in `needs`


# ---- the story as a whole -----------------------------------------------------------


class Query(TypedDict):
    """What `rk story` was asked for."""

    stage: str
    since: str


class Project(TypedDict):
    """The whole ledger in numbers."""

    entries: int
    events: int
    stages: int
    first: str
    last: str
    active_days: int
    sessions: int


class Unstaged(Counted):
    """What stands outside a stage; `items`: the first few."""

    items: list[Brief]


class Story(TypedDict):
    """What `rk story --format json` prints and GET /api/story answers."""

    version: int
    query: Query
    project: Project
    releases: list[Release]  # newest first
    since_release: SinceRelease
    strip: Strip
    now: Now
    stages: list[Block]  # those asked for, oldest first
    unstaged: Unstaged


# ---- a thread: from the decisions of a stage to the proof ---------------------------


class Commit(TypedDict):
    """A commit in a thread."""

    short: str
    date: str
    subject: str
    mark: str  # what is odd about where it is: "not on main", "not in git now"


class Work(Ref):
    """A piece of work under its reason."""

    status: str
    by: str
    commits: list[Commit]
    files: int
    proof: str  # how we know it worked
    via: str  # the linked task through which it has the reason


class Reason(MaybeRef, total=False):
    """The decision, debt or event behind a piece of work, {} for none."""

    type: str
    by: str
    stage: str


class Outcome(TypedDict):
    """Why a decision was made, and what became of it."""

    because: str
    then: str  # in words; work that followed has its own lines
    state: str


class Row(Outcome):
    """A reason with its work and what is missing."""

    decision: Reason
    work: list[Work]
    gaps: list[str]


class Origin(Ref):
    """An entry that a stage comes from."""

    by: str


class Finished(Ref):
    """A finished entry that stands in no row."""

    type: str


class Thread(TypedDict):
    """The way from the decisions of a stage to the proof: what GET /api/thread
    answers."""

    stage: str  # "": what stands outside a stage
    why: str  # why no commits were judged
    origin: list[Origin]
    rows: list[Row]
    silent: list[Ref]  # decisions without work and without a word on what followed
    rest: list[Finished]
    commits: list[Commit]  # without a task


# ---- a trace: the way from one entry, commit or file to reasons and results ---------


class Check(TypedDict):
    """A review of a task; `by`: the critic, "" when the owner is another."""

    id: str
    owner: str
    status: str
    by: str


class Proof(TypedDict, total=False):
    """Who built a task and how we know it works, {} for what is no task."""

    built: str
    checks: list[Check]  # its finished reviews, newest first
    checks_more: int
    pending: list[Check]  # those that are open or run
    checked: str  # its own text
    review: bool  # it checks others itself
    by: str  # of a review only: the critic


class Traced(Brief, Proof):
    """An entry in a trace, with its proof when it is a task."""

    pin: bool


class _OfTask(TypedDict, total=False):
    """What only a task has as a node."""

    branch: str
    commits: int
    files: int


# what only an entry that names the traced file has: its change of that file
_InFile = TypedDict("_InFile", {"add": int, "del": int, "commit": str}, total=False)


class Node(Traced, _OfTask, _InFile):
    """An entry around the root of a trace."""

    depth: int  # steps from the root
    side: str  # "up": it led there, "down": it came of it
    label: str  # what it is to its parent: "BUILT BY"
    parent: str  # "": the file itself
    more: int  # entries under it that are not drawn
    date: str


class Edge(TypedDict):
    """A link between two entries, from the older `a` to the newer `b`."""

    a: str
    b: str


class _Left(TypedDict):
    """An entry that was left out or not walked through, and why."""

    id: str
    why: str


class Cut(_Left, total=False):
    """An entry that was left out or not walked through; `side`: on which one, when an
    entry is traced."""

    side: str


class Walked(TypedDict):
    """What was reached from the root of a trace."""

    nodes: list[Node]
    edges: list[Edge]
    cut: list[Cut]
    open_ends: list[str]  # ids of the unfinished


class StageNote(TypedDict):
    """The stage of a traced entry; `closed`: the day."""

    id: str
    status: str
    closed: str


class EntryHead(Traced):
    """The entry that is traced."""

    created: str
    desc: str
    stage: StageNote
    chain: list[str]  # the decisions that replaced each other, oldest first
    superseded_by: str
    in_force: str  # the last of the chain, "" without one


class EntryTrace(Walked):
    """The trace of an entry."""

    root: str
    kind: Literal["entry"]
    head: EntryHead


class PathHead(TypedDict):
    """How many entries name a file, and how many of them changed it."""

    named_by: int
    traced: int


class PathTrace(Walked):
    """The trace of a file."""

    root: str
    kind: Literal["path"]
    head: PathHead


class CommitHead(TypedDict):
    """The commit that is traced."""

    hash: str
    short: str
    date: str
    subject: str
    source: str  # how its tasks are known: "line", "ledger", "none", "text" or "gap"
    why: str  # of a gap: what is missing


class CommitTrace(Walked):
    """The trace of a commit: that of each entry it belongs to; its own is empty."""

    root: str
    kind: Literal["commit"]
    head: CommitHead
    entries: list[EntryTrace]


# what `rk trace --json` prints and GET /api/trace answers
Trace = Union[EntryTrace, PathTrace, CommitTrace]
