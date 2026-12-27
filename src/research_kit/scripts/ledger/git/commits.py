"""Commits and the entries they belong to: every commit names its entries in a list at
its end (D-773, message.py), each with its lasting id, for the number can change;
older ones have a line `Task: T-n`.

git is read each time (rewritten history is right by itself); an entry also keeps the
fingerprints of its commits, by which they are known again after a rebase.
"""

from __future__ import annotations

import dataclasses
import functools
import math
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, git, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import jsonl, sqlite

# ---- reading commits ----------------------------------------------------------------

ANY_TASK: re.Pattern[str] = re.compile(  # an id in the text of an older commit
    r"(?<![A-Za-z0-9-])T-[1-9][0-9]*(?![A-Za-z0-9])"
)
OLD_HEX: int = core.change.COMMIT_HEX  # digits of one in the list of old commits
OLD_ITEM: re.Pattern[str] = re.compile(  # an item of it, without the ids at its end
    rf"\b([0-9a-f]{{{OLD_HEX}}}):(T-[1-9][0-9]*):"
)
OLD_DESC: str = (
    "These commits were made before rk wrote the lasting id of an entry into each "
    "commit. Each item gives the start of a commit's hash, the number its message "
    "names, and the lasting id of the entry that had this number. Two ids mean that "
    "two entries had it and nothing says which one was meant."
)


@dataclasses.dataclass
class Commit:
    """A commit with the tasks it belongs to, or the stage, and how that is known."""

    hash: str
    short: str
    date: str  # ISO, when it was written (a rebase keeps it)
    subject: str
    tasks: list[str]  # [] for "none" and for a gap, but a number of two entries: both
    source: str  # "line", "ledger", "none", "text" (an older commit only), "gap"
    why: str  # for a gap: "no task named", "T-999 is not in the ledger" or "T-12 is
    # one of the two: T-12 or T-15"


class Raw(NamedTuple):
    """A commit as git has it."""

    hash: str
    short: str
    at: int  # when it was written, in seconds
    last: int  # when git wrote it as it is now, maybe with another message
    date: str
    parents: str
    subject: str
    body: str  # the whole message

    @property
    def redone(self) -> bool:
        """git wrote it anew later: a rebase, --amend, a cherry-pick."""
        return self.at != self.last


def when(text: str) -> datetime | None:
    """An ISO time, or a day (its local midnight); None for anything else, also for one
    that this computer's calendar cannot hold (the year 1 in another zone)."""
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def trail_since(repo: Path) -> datetime | None:
    """`trail_since` of pm/config.json; None: the trail has not started here."""
    said: object = project.config.read_config(repo).get("trail_since")
    if not said:
        return None
    at: datetime | None = when(str(said))
    if at is None:
        raise ledger.errors.LedgerError(
            f'{git.commit_hook.CONFIG}: "trail_since" must be a time like '
            f'2026-12-22T14:00:00+01:00'
        )
    return at


def base_branch(repo: Path) -> str:
    """The branch that finished work lands on."""
    return str(project.config.read_config(repo).get("base", "main"))


def _failure(r: subprocess.CompletedProcess[bytes] | None) -> str:
    """The first line of what git said when it failed."""
    said: list[str] = (
        r.stderr.decode("utf-8", "replace").strip().splitlines() if r else [])
    return said[0] if said else "it did not run, or took too long"


def read_log(
    repo: Path, *args: str, here: bool = False, why: list[str] | None = None
) -> list[Raw] | None:
    """The commits `git log <args>` names, newest first; None when git cannot say,
    with the first line of what it said added to `why`. Settings of the user that
    change the output are switched off. `here`: in a project in a subfolder of its git
    repo only those that touch it; at the top git gets no path, which would leave out
    merges and empty commits."""
    sub: bool = here and bool(project.git_call.git_prefix(repo))
    r: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(repo, [
        "log", "-z", "--no-show-signature", "--encoding=UTF-8",
        "--format=%H%n%h%n%at %ct%n%aI%n%P%n%s%n%B", *args,
        *(["--full-history", "--", "."] if sub else ["--"]),
    ])  # fmt: skip
    if r is None or r.returncode != 0:
        if why is not None:
            why.append(_failure(r))
        return None
    out: list[Raw] = []
    for text in r.stdout.decode("utf-8", "replace").replace("\r", "").split("\0"):
        if text:
            full, short, times, *rest = text.split("\n", 6)
            at, last = map(int, times.split())
            out.append(Raw(full, short, at, last, *rest))
    return out


def count(n: int, word: str) -> str:
    """`n` and the word, in the plural unless it is one."""
    return f"{n} {word}{'' if n == 1 else 's'}"


# ---- which entries a commit means ---------------------------------------------------


def rk_events(repo: Path, state: core.entry.State) -> dict[str, bool]:
    """rk's events -> whether they stand (a dropped one was logged by mistake); none
    in a project with its own type `event`, which is a type like any other."""
    return {} if project.config.own_event(repo) else {
        e.id: e.status != "dropped" for e in state.values() if e.type == "event"
    }


@functools.cache
def _numbers_at(
    repo: Path, full: str, numbers: tuple[str, ...]
) -> tuple[dict[str, str], set[tuple[str, str]]]:
    """git.old_numbers.numbers_in of the ledger that commit `full` holds, an entry by
    the
    start of its lasting id; nothing without one or when it does not parse."""
    try:
        raw: bytes = moves_at(repo, full, numbers)
        at, moved = git.old_numbers.numbers_in(raw, numbers)
        own: dict[str, str] = git.old_numbers.own_ids(raw, numbers)
    except ledger.errors.LedgerError:
        return {}, set()
    return (
        {own.get(x, x): n for x, n in at.items()},
        {(own.get(x, x), n) for x, n in moved},
    )


def _gone(
    state: core.entry.State, number: str, both: list[str], at: float
) -> list[str]:
    """Those of `both` that had `number` and had another one at the time `at`."""
    before: Callable[..., list[str]] = core.entry.numbers_before
    return [
        i for i in both
        if number in before(state[i]) and number not in before(state[i], at)
    ]


def _named(repo: Path, branch: str) -> tuple[int, str]:
    """(when `branch` got its name in this clone, in seconds, the commit it started
    from); 0 when git does not know or it is a copy of one from elsewhere, no commit
    when it was renamed (HOOK reads the same)."""
    r: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(repo, [
        "log", "-g", "--no-show-signature", "--date=unix", "--format=%gd %H %gs",
        f"refs/heads/{branch}", "--",
    ])
    for x in r.stdout.decode("utf-8", "replace").splitlines() if r else []:
        m: re.Match[str] | None = re.match(
            r"\S+@\{(\d+)\} (\S+) [Bb]ranch: (Created from|renamed) (.*)", x
        )
        if m and m[3] == "renamed":
            return int(m[1]), ""
        if m:
            return (0, "") if m[4].endswith(f"/{branch}") else (int(m[1]), m[2])
    return 0, ""


class Reader:
    """Says which entries the commits of a repo mean: by what each says itself, and by
    the ledger."""

    def __init__(self, repo: Path, state: core.entry.State) -> None:
        """Notes every commit the ledger holds."""
        self.repo: Path = repo
        self.state: core.entry.State = state
        # the first 4 digits of a hash: (hash, id); the id is "" at an event, which
        # says that no task is needed
        self.held: dict[str, list[tuple[str, str]]] = {}
        # the start of an old commit's hash -> the numbers it names (`old_commits`)
        self.listed: dict[str, list[str]] = {}
        events: dict[str, bool] = rk_events(repo, state)
        for e in state.values():
            for h in e.commits if events.get(e.id, True) else []:
                self.hold(h, "" if e.id in events else e.id)
            if events.get(e.id):
                for h, number in OLD_ITEM.findall(str(e.extra.get("old_commits"))):
                    self.listed.setdefault(h, []).append(number)

    def hold(self, h: str, eid: str) -> None:
        """Notes that entry `eid` holds commit `h`."""
        self.held.setdefault(h[:4], []).append((h, eid))

    def kept(self, full: str) -> list[str]:
        """The entries that hold commit `full`."""
        return [i for h, i in self.held.get(full[:4], []) if full.startswith(h)]

    @functools.cached_property
    def _index(self) -> sqlite.book.Book:
        """What knows the lasting ids: the state itself, else the index."""
        if isinstance(self.state, sqlite.book.Book):
            return self.state
        return sqlite.book.Book(
            sqlite.book.Source(persistence.reading.open_index(self.repo))
        )

    def uid(self, eid: str) -> str:
        """The lasting id of the entry `eid`."""
        return self._index.uid(eid)

    def has(self, uid: str) -> list[str]:
        """The entry with the lasting id `uid`, by the number it has now; [] without
        one."""
        eid: str = self._index.id_of(uid)
        return [eid] if eid in self.state else []

    def said_of(
        self, full: str, number: str, both: list[str]
    ) -> tuple[list[str], set[str]]:
        """What the ledger in commit `full` says of `number`: (the entries that have it
        there, those that had it and moved on), each by the number it has today. `both`:
        the entries that have or had it."""
        before: set[str] = {
            n for i in both for n in core.entry.numbers_before(self.state[i])
        }
        numbers: tuple[str, ...] = tuple(sorted({*both, *before}))
        at, moved = _numbers_at(self.repo, full, numbers)
        # an entry may have `number` in `full` only: moved there, and otherwise here
        now: dict[str, str] = {
            self.uid(i)[:ledger.constants.ON_HEX]: i
            for x in numbers for i in git.old_numbers.holders_of(self.state, x)
        }
        return (
            [now.get(x, "") for x, n in at.items() if n == number],
            {now.get(x, "") for x, n in moved if n == number},
        )

    def means(self, r: Raw, number: str, both: list[str]) -> str | None:
        """Which of the entries `both`, that have or had `number`, it means in commit
        `r`: the ledger in `r` itself says it, as its author had it (D-658). "" when it
        does not: two have it there, one that had moved on before `r` was written has it
        there still (another computer, not pulled yet), or git wrote `r` anew since,
        maybe with lines its author did not have. None: it has no such number."""
        there, moved = self.said_of(r.hash, number, both)
        if len(there) != 1 or r.redone:
            return "" if there else None
        left: list[str] = _gone(self.state, number, both, r.at)
        return there[0] if moved.issuperset(left) else ""

    def meant(self, r: Raw, names: list[str]) -> dict[str, list[str]]:
        """The entries each of `names`, which `r` gives (`named`), means. The one place
        where an id in a commit becomes an entry. A lasting id is one entry or, when the
        ledger does not have it, none: never the one that has the number here. Two for a
        number that two computers had used (T-501) when `r` does not say which
        (`means`), until an entry holds `r`: one of the two, or one that `r` does not
        name (`settle`).

        One id can be wrong: a commit made elsewhere by the hook of an older rk names
        T-5 without an id, this ledger lacks its entry and has another T-5. Made again
        here (--amend), or followed here by one on its branch, the hook writes the id of
        that other entry. So an entry that got `r` by its hash (rk trail --settle, rk
        set --commit) overrules the id, when both entries had the number (`rivals`)."""
        kept: list[str] = self.kept(r.hash)
        by_id: dict[str, list[str]] = {
            x: self._by_id(r, x, kept) for x in names if " " in x
        }
        named: set[str] = {*names, *(i for found in by_id.values() for i in found)}
        settled: bool = not named.issuperset(kept)
        out: dict[str, list[str]] = {}
        for i in names:
            if i in by_id:
                number, uid = i.split()
                out[f"{number} ({uid[:ledger.constants.ON_HEX]}...)"] = by_id[i]
                continue
            both: list[str] = git.old_numbers.holders_of(self.state, i)
            if len(both) < 2:
                out[i] = both
            elif settled or not set(both).isdisjoint(kept):
                out[i] = [x for x in both if x in kept]
            else:
                one: str | None = self._one_of(r, i, both)
                out[i] = [one] if one else both
        return out

    def rivals(self, name: str) -> list[str]:
        """The other entries that have or had the number of `name`, "T-5 <lasting id>",
        when the entry with that id had it too: `name` may have been meant for one of
        them."""
        number, uid = name.split()
        own: list[str] = self.has(uid)
        both: list[str] = git.old_numbers.holders_of(self.state, number) if own else []
        return [i for i in both if i not in own] if set(own) <= set(both) else []

    def may_be_of(self, r: Raw, eid: str) -> bool:
        """Whether an id in `r` stands for a rival of `eid`: --settle can put it
        right."""
        names: list[str] = git.message.named(r.body) or []
        return any(eid in self.rivals(x) for x in names if " " in x)

    def _by_id(self, r: Raw, name: str, kept: list[str]) -> list[str]:
        """The entry that `name`, "T-5 <lasting id>" in `r`, means: the one with the id,
        unless a rival is among those that hold `r` (`kept`) and got it by its hash.
        What came along with a branch does not count: nobody looked at that commit. Nor
        does a rival that `r` names by its own id: `r` is of both."""
        own: list[str] = self.has(name.split()[1])
        if set(kept) <= {*own, ""}:
            return own
        names: list[str] = git.message.named(r.body) or []
        named: set[str] = {
            i for x in names if " " in x for i in self.has(x.split()[1])
        }
        return [
            i for i in self.rivals(name) if i in kept and i not in named
            and any(r.hash.startswith(h) for h, _ in _settled(self.state[i]))
        ] or own

    def _one_of(self, r: Raw, number: str, both: list[str]) -> str | None:
        """`means`; where pm/ is not in git, no commit has a ledger, and after the
        repair the number means who has it now."""
        one: str | None = self.means(r, number, both)
        if one is None and both[1:] == _gone(self.state, number, both, r.at) and (
            not project.git_call.git_tracked(self.repo, ledger.constants.LEDGER_REL)
        ):
            return both[0]
        return one

    def named(self, r: Raw, old: bool) -> tuple[list[str], bool]:
        """(what `r` names, whether a line of it says so). Without a line, while no
        entry holds `r`: the numbers that the list of old commits has for it, and any in
        its message when it is `old`, but those of younger entries. The list was written
        when this ledger may not have had every entry yet: it gives the number only,
        never the entry, and a number of the message may be missing in it."""
        line: list[str] | None = git.message.named(r.body)
        if line is not None:
            return line, True
        if self.kept(r.hash):
            return [], False
        listed: list[str] = self.listed.get(r.hash[:OLD_HEX], [])
        said: list[str] = ANY_TASK.findall(r.body) if old else []
        found: list[str] = [*(i for i in said if not self._all_younger(i, r)), *listed]
        return list(dict.fromkeys(found)), False

    def _all_younger(self, number: str, r: Raw) -> bool:
        """Whether `number` is only that of entries made after git wrote `r`, the last
        time: --amend may have named one that was new by then. Not when one is imported:
        its time is that of the import."""
        both: list[core.entry.Entry] = [
            self.state[i] for i in git.old_numbers.holders_of(self.state, number)
        ]
        return bool(both) and all(
            _younger(e, r.last) and not core.entry.is_imported(e) for e in both
        )

    def judge(self, r: Raw, old: bool) -> Commit:
        """`r` with its tasks and where they come from. `old`: written before the trail
        started, so an id anywhere in the message counts."""
        names, line = self.named(r, old)
        kept: list[str] = self.kept(r.hash)
        meant: list[tuple[str, list[str]]] = list(self.meant(r, names).items())
        known: list[str] = [x[0] for _, x in meant if len(x) == 1]
        unsure: list[tuple[str, list[str]]] = [(i, x) for i, x in meant if len(x) > 1]
        tasks: list[str] = list(dict.fromkeys(
            [*known, *(i for _, x in unsure for i in x), *filter(None, kept)]
        ))
        source: str = "gap"
        why: str = ""
        if unsure:
            why = "; ".join(
                f"{i} is one of the {'two' if len(x) == 2 else len(x)}: "
                f"{' or '.join(x)}"
                for i, x in unsure
            )
        elif tasks:
            source = "ledger" if not known else "line" if line else "text"
        elif kept or (line and not names):
            source = "none"
        else:
            be: str = "is" if len(meant) == 1 else "are"
            why = (
                f"{', '.join(i for i, _ in meant)} {be} not in the ledger" if meant
                else "no task named"
            )
        return Commit(r.hash, r.short, r.date, r.subject, tasks, source, why)

    def moved_first(self, number: str, both: list[str], branch: str) -> bool:
        """Whether the others of `both` had left `number` when `branch` got its name, as
        far as this computer knew: the commit it started from says so (crit38 1: by the
        time alone, one made before the pull that brought the repair counts as new). By
        the time when that commit has no ledger (pm/ is not in git) and for a new
        name."""
        at, start = _named(self.repo, branch)
        there: str = f"{start}:./{ledger.constants.LEDGER_REL}"
        if start and project.git_call.git_ok(
            self.repo, ["rev-parse", "--verify", "--quiet", there]
        ):
            return self.said_of(start, number, both)[1] == set(both[1:])
        return both[1:] == _gone(self.state, number, both, at)


def heads(repo: Path) -> list[str]:
    """The names of the branches here; [] when git cannot say."""
    return [
        x.removeprefix("refs/heads/") for x in
        git.commit_hook.rev_parse(repo, "--symbolic-full-name", "--branches=*")
    ]


def task_branches(names: Iterable[str]) -> dict[str, list[str]]:
    """The branches of each number by their name, its t/<number> first."""
    out: dict[str, list[str]] = {}
    for name in sorted(set(names)):
        out.setdefault(git.commit_hook.task_of(name), []).append(name)
    out.pop("", None)
    return out


def branch_of(repo: Path, state: core.entry.State, branch: str) -> list[str]:
    """The entries that a task branch t/T-n... may be of. First the ids that its commits
    give that number say it: none, when this ledger lacks the entry of one of them (a
    fetched branch). Else one, when only one had that number, when the others had moved
    before it got its name, or when its commits say so: by what they name; one
    without, when it was written before the others moved (later its ledger says nothing
    about an older name), by its ledger (`Reader.means`)."""
    number: str = git.commit_hook.task_of(branch)
    both: list[str] = git.old_numbers.holders_of(state, number) if number else []
    if not both:
        return both
    reader: Reader = Reader(repo, state)
    raws: list[Raw] = read_log(repo, f"{base_branch(repo)}..refs/heads/{branch}") or []
    by_id: list[list[str]] = [
        x for r in raws for x in reader.meant(r, [
            i for i in git.message.named(r.body) or [] if i.startswith(f"{number} ")
        ]).values()
    ]
    if by_id:
        ids: set[str] = {i for x in by_id for i in x}
        return sorted(ids, key=core.change.num) if all(by_id) else []
    if len(both) < 2 or reader.moved_first(number, both, branch):
        return both[:1]
    found: set[str | None] = set()
    for r in raws:
        names: list[str] | None = git.message.named(r.body)
        if names:
            meant: dict[str, list[str]] = reader.meant(r, names)
            found.update(i for x in meant.values() for i in x if i in both)
        elif _gone(state, number, both, r.at):
            found.add(None)
        else:
            found.add(reader.means(r, number, both))
    return [i for i in both if found == {i}] or both


# ---- the commits of the trail -------------------------------------------------------


def judged_commits(
    repo: Path, state: core.entry.State, older: bool
) -> tuple[list[Commit], str]:
    """The commits on the base branch and on open task branches since the trail
    started (`older`: all), newest first; and why there are none to judge, or ''."""
    skip: str = project.git_call.skip_reason(repo)
    if skip:
        return [], f"no commits to judge, {skip.partition(';')[0]}"
    since: datetime | None = trail_since(repo)
    if since is None and not older:
        return [], (
            "not started here: rk sync --write installs the commit hook (rk trail "
            "--older: the commits there are)"
        )
    base: str = base_branch(repo)
    # --since goes by the day of the last rewrite, never earlier than the first one
    why: list[str] = []
    raws: list[Raw] | None = read_log(
        repo, base, "--branches=t/T-*",
        *([] if older or since is None else [f"--since={since.isoformat()}"]),
        here=True, why=why,
    )
    if raws is None:
        return [], _no_log(repo, base, why[0])
    reader: Reader = Reader(repo, state)
    start: float = math.inf if since is None else since.timestamp()
    mine: list[Raw] = [r for r in raws if older or r.at >= start]
    return _judged(reader, mine, start, [r.hash for r in raws]), ""


def _judged(
    reader: Reader, raws: list[Raw], start: float, there: list[str]
) -> list[Commit]:
    """`_without_merges`, once `reader` knows those of `raws` again that an entry held
    before a rebase. `there`: the hashes of all commits."""
    found: list[Commit] = _without_merges(reader, raws, start)
    lost: list[str] = [c.hash for c in found if c.source == "gap"]
    if not lost:
        return found
    for full, eid in _rewritten(reader.repo, reader.state, there, lost):
        reader.hold(full, eid)
    return _without_merges(reader, raws, start)


def _no_log(repo: Path, base: str, said: str) -> str:
    """Why git lists no commits of the branch `base`; `said`: its first line."""
    there: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
        repo, ["rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"]
    )
    if there is not None and there.returncode == 1:  # git's answer: no such name
        return f'git has no branch {base} here ({git.commit_hook.CONFIG}, "base")'
    return f"no commits to judge, git failed: {said}"


def _without_merges(reader: Reader, raws: list[Raw], start: float) -> list[Commit]:
    """The commits `raws`, judged; `start`: when the trail started. A merge without a
    task is no gap and left out: the commits it brings in are judged."""
    judged: list[tuple[Raw, Commit]] = [
        (r, reader.judge(r, r.at < start)) for r in raws
    ]
    return [
        c for r, c in judged if c.source != "gap" or c.tasks or " " not in r.parents
    ]


def _rewritten(
    repo: Path, state: core.entry.State, there: list[str], lost: list[str]
) -> list[tuple[str, str]]:
    """(hash, id) for each of the gaps `lost` that is a commit the ledger holds, after
    a rebase: it has the change stored with one (`changes`) that is not among the
    commits `there`. If two gaps have it, neither is taken."""
    events: dict[str, bool] = rk_events(repo, state)
    rows: list[tuple[str, str, str]] = [  # an entry of kit 0.3.8 stored none
        (h, change, "" if e.id in events else e.id)
        for e in state.values() if events.get(e.id, True)
        for h, change in _settled(e)
    ]
    sizes: set[int] = {len(h) for h, _, _ in rows}
    have: set[str] = {full[:n] for full in there for n in sizes}
    by: dict[str, list[str]] = {}
    for h, change, eid in rows:
        if h not in have:
            by.setdefault(change, []).append(eid)
    now: dict[str, str] = _patch_ids(repo, *lost) if by else {}
    found: list[str] = list(now.values())
    return [
        (full, eid) for full, change in now.items()
        if change in by and found.count(change) == 1 for eid in by[change]
    ]


def commits(repo: Path, state: core.entry.State, older: bool = False) -> list[Commit]:
    """The commits that rk trail judges, newest first; `older`: also those from before
    the trail started."""
    return judged_commits(repo, state, older)[0]


def places(repo: Path) -> dict[str, tuple[Raw, set[str]]] | None:
    """Every commit that a branch, a tag or another ref holds, by its hash, and which of
    these it is on: "" the base branch, "T-5" the branch of that task (t/T-5...). A
    commit in none of them is not in here, though git may keep it for a while. None
    when git cannot say."""
    raws: list[Raw] | None = read_log(repo, "--topo-order", "--all")
    if raws is None:
        return None
    on: dict[str, set[str]] = {}
    for tip in git.commit_hook.rev_parse(
        repo, "--verify", "--quiet", base_branch(repo)
    ):
        on.setdefault(tip, set()).add("")
    tips: list[str] = git.commit_hook.rev_parse(repo, "--branches=*")
    for name, tip in zip(heads(repo), tips):
        number: str = git.commit_hook.task_of(name)
        if number:
            on.setdefault(tip, set()).add(number)
    for r in raws:  # a commit comes before its parents: what holds it holds them
        for parent in r.parents.split():
            on.setdefault(parent, set()).update(on.get(r.hash, ()))
    return {r.hash: (r, on.get(r.hash, set())) for r in raws}


def commits_of(
    repo: Path, eid: str, branches: bool = True, merges: bool = True,
    left: list[str] | None = None,
) -> list[str]:
    """Short hashes, oldest first, of the commits whose lines name `eid`, since
    the trail started: on the base branch and (`branches`) on its own open ones,
    t/<eid>.... A merge commit only when no other commit names it, and not without
    `merges` (the entry has commits already): the rest is what it brought in, and git
    does not say whether that came from the base. A config that does not parse: none
    (rk close works without it). Not one that may mean another entry
    (`Reader.meant`): `left` gets a line that says so."""
    try:
        since: datetime | None = trail_since(repo)
        base: str = base_branch(repo)
    except ledger.errors.LedgerError:
        return []
    if since is None:
        return []
    state: core.entry.State = persistence.reading.load(repo)
    reader: Reader = Reader(repo, state)
    ids: list[str] = [
        eid,
        *(core.entry.numbers_before(state[eid]) if eid in state else []),
    ]

    def meant(r: Raw) -> list[list[str]]:
        """What the ids in `r` that may mean `eid` mean; [eid] when it is sure."""
        names: list[str] = git.message.named(r.body) or []
        found: dict[str, list[str]] = reader.meant(r, names)
        return [x for x in found.values() if eid in x]

    # by the lasting id too: on another computer the entry may have a number of its own
    words: list[str] = [*ids, *([reader.uid(eid)] if eid in state else [])]
    named: dict[str, list[str]] = task_branches(heads(repo)) if branches else {}
    raws: list[Raw] = [
        r for r in read_log(
            repo, "--reverse", f"--since={since.isoformat()}", "--fixed-strings",
            *(f"--grep={x}" for x in words), base,
            *(f"refs/heads/{b}" for i in ids for b in named.get(i, [])), here=True,
        ) or [] if meant(r)
    ]  # fmt: skip
    own: list[Raw] = [r for r in raws if " " not in r.parents] or (
        raws if merges else []
    )
    unsure: list[Raw] = [r for r in own if [eid] not in meant(r)]
    if unsure and left is not None:
        left.append(
            f"{eid}: {count(len(unsure), 'commit')} not recorded "
            f"({', '.join(r.short for r in unsure)}): "
            f"{reader.judge(unsure[0], False).why}; rk trail --settle "
            f"{unsure[0].short}={eid} settles one"
        )
    return [r.short for r in own if r not in unsure]


# ---- the commits from before there were lasting ids ---------------------------------


class OldCommits(NamedTuple):
    """The commits that name an entry by its number alone: what to log of them, and how
    many there are, for a receipt."""

    line: core.change.Event | None  # the add of the event that lists them
    listed: int = 0
    doubtful: int = 0  # of these, with a number that may be one of several entries
    without: int = 0  # not listed, since they belong to no entry


def old_commits(repo: Path, state: core.entry.State) -> OldCommits:
    """The list of the commits that name an entry by its number alone, on the base
    branch and on open task branches: written down once, while the numbers still mean
    what they meant. Left out is what an entry holds or an older list has, and an entry
    made after the commit (DB-406). No line when nothing is left, without git, and in a
    project with its own type `event`.

    An item of it is "<12 digits of the commit>:<the number>:<lasting id>", two ids
    with a | between them when nothing says which of two entries it is."""
    raws: list[Raw] | None = None
    if not project.git_call.skip_reason(repo) and not project.config.own_event(repo):
        raws = read_log(repo, base_branch(repo), "--branches=t/T-*", here=True)
    if not raws:
        return OldCommits(None)
    since: datetime | None = trail_since(repo)
    start: float = math.inf if since is None else since.timestamp()
    reader: Reader = Reader(repo, state)
    found: list[Commit] = _judged(reader, raws, start, [r.hash for r in raws])
    by: dict[str, list[tuple[str, list[str]]]] = {
        r.hash[:OLD_HEX]: _by_number(reader, r, r.at < start) for r in raws
    }
    without: int = sum(c.source == "gap" and not c.tasks for c in found)
    for h, pairs in by.items():  # those with younger entries alone name none
        by[h] = [x for x in pairs if x[1]]
        without += bool(pairs) and not by[h]
    items: list[str] = [
        f"{h}:{number}:{'|'.join(map(reader.uid, both))}"
        for h, pairs in by.items() for number, both in pairs
    ]
    if not items:
        return OldCommits(None, without=without)
    n: int = sum(map(bool, by.values()))
    title: str = f"{count(n, 'old commit')} and {'its' if n == 1 else 'their'} entries"
    eid: str = entry_types.naming.next_id(
        state, project.config.known_types(repo)["event"]
    )
    line: core.change.Event = project.session.make_event("rk", "add", eid, {
        "type": "event", "status": "done", "title": title, "desc": OLD_DESC,
        "stage": arguments.checks.default_stage(state, "event", False),
        "old_commits": ", ".join(items),
    })  # fmt: skip
    doubtful: int = sum(any(len(x) > 1 for _, x in pairs) for pairs in by.values())
    return OldCommits(line, n, doubtful, without)


def _by_number(
    reader: Reader, r: Raw, old: bool
) -> list[tuple[str, list[str]]]:
    """(number, the entries it may mean) for each that `r` names, without those that
    hold `r`, nor any made after `r` was written, which `r` cannot mean (then maybe
    []); none for a commit with a lasting id or in an older list."""
    names: list[str] = reader.named(r, old)[0]
    if r.hash[:OLD_HEX] in reader.listed or any(" " in x for x in names):
        return []
    kept: list[str] = reader.kept(r.hash)
    return [
        (i, [x for x in both if not _younger(reader.state[x], r.at)])
        for i, both in reader.meant(r, names).items()
        if both and set(both).isdisjoint(kept)
    ]


def _younger(e: core.entry.Entry, at: int) -> bool:
    """Whether the entry `e` was made after `at`, a time of a commit in seconds; not
    when its own time cannot be read."""
    made: datetime | None = when(e.created)
    return made is not None and made.timestamp() > at


def listed_of(state: core.entry.State, uid: str) -> list[str]:
    """The hashes (start) of the old commits that a list of `old_commits` gives to the
    entry with the lasting id `uid` and to no other one. From the ledger alone."""
    return [
        item.partition(":")[0]
        for e in state.values() if (e.type, e.status) != ("event", "dropped")
        for item in str(e.extra.get("old_commits", "")).split(", ")
        if item.split(":")[2:] == [uid]
    ]


# ---- a commit known again after a rebase --------------------------------------------


def changes(repo: Path, shorts: list[str], old: str = "") -> dict[str, object]:
    """The field `changes` of an entry that gets the commits `shorts` by their hash:
    "<short>:<fingerprint of the change>" of each, after those in `old`. After a rebase
    only this tells which commits they were, also on a computer that never had them.
    One without a change (an empty commit) has "<short>:"."""
    ids: dict[str, str] = _patch_ids(repo, *shorts)
    new: list[str] = [
        f"{s}:{next((i for full, i in ids.items() if full.startswith(s)), '')}"
        for s in shorts
    ]
    return {"changes": core.change.joined_value(old, new, "changes")}


def _settled(e: core.entry.Entry) -> list[tuple[str, str]]:
    """(hash as `e.commits` has it, fingerprint) of the commits in `e`'s `changes`."""
    pairs: list[tuple[str, str, str]] = [
        x.partition(":") for x in str(e.extra.get("changes", "")).split(", ") if x
    ]
    same: Callable[[str, str], bool] = core.change.same_commit
    return [(c, change) for h, _, change in pairs for c in e.commits if same(c, h)]


def given(
    repo: Path, e: core.entry.Entry, there: list[str], base: str | None = None
) -> list[str]:
    """The commits that `e` got by their hash (`changes`), without those whose change is
    among the commits `there`, since a rebased branch holds them under another hash;
    one on the base branch (`base`, else the config's) is no such older form, it is
    where the work landed. One without a fingerprint stays only there: a merge that an
    older rk recorded has none, and is known by the files stored with it."""
    files_of: set[object] = {x["commit"] for x in e.files}
    prints: dict[str, str] = {
        **{c: "" for c in e.commits if c in files_of},
        **dict(sorted(_settled(e))),  # "" first: a fingerprint replaces it
    }
    old: dict[str, str] = {
        c: change for c, change in prints.items()
        if not any(core.change.same_commit(c, h) for h in there)
    }
    known: bool = any(old.values()) and bool(there)
    now: set[str] = set(_patch_ids(repo, *there).values()) if known else set()
    return [
        c for c, change in old.items() if (change and change not in now)
        or _on_base(repo, c, base or base_branch(repo))
    ]


def _on_base(repo: Path, h: str, base: str) -> bool:
    """Whether commit `h` has landed on the branch `base`."""
    return read_log(repo, "-1", h, f"^{base}") == []  # nothing the base lacks


def _patch_ids(repo: Path, *hashes: str) -> dict[str, str]:
    """Commit -> the fingerprint of its change: the first 16 digits of `git patch-id
    --stable`. It is compared with one from another computer, so the options fix what
    settings of the user change in a diff (none exists for core.quotePath and
    diff.suppressBlankEmpty: they must be the same on both). The hashes go to git's
    stdin: Windows takes 32,767 characters on a command line, about 780 of them. The
    change of a merge is what it brought into its first parent (none before git 2.31;
    with -m log.diffMerges would change it). {} and a stderr warning when git fails: to
    the callers that reads as "no commit has this change", and what they print or store
    next may be wrong."""
    diff: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(repo, [
        "log", "-p", "--first-parent", "--format=commit %H", "--no-show-signature",
        "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-relative",
        "--full-index", "--src-prefix=a/", "--dst-prefix=b/", "-U3",
        "--inter-hunk-context=0", "--diff-algorithm=myers", "--indent-heuristic",
        "--no-walk", "--stdin", "--",
    ], "".join(f"{h}\n" for h in hashes).encode("ascii"))  # fmt: skip
    r: subprocess.CompletedProcess[bytes] | None = diff
    if diff is not None and diff.returncode == 0:
        if not diff.stdout:
            return {}
        r = project.git_call.run_git(repo, ["patch-id", "--stable"], diff.stdout)
    if r is None or r.returncode != 0:
        print(
            f"warning: git cannot read what {count(len(hashes), 'commit')} changed "
            f"({_failure(r)}): rk does not know a commit again after a rebase",
            file=sys.stderr,
        )
        return {}
    rows: list[list[str]] = [x.split() for x in r.stdout.decode().splitlines()]
    return {row[1]: row[0][:16] for row in rows if len(row) == 2}


def of_commit(repo: Path, h: str) -> Commit | None:
    """Commit `h` (a hash or its start), on whatever branch, with its tasks; None
    when git does not know it."""
    raws: list[Raw] = read_log(repo, "--no-walk", h) or []
    if not raws:
        return None
    state: core.entry.State = persistence.reading.load(repo)
    since: datetime | None = trail_since(repo)
    old: bool = since is None or raws[0].at < since.timestamp()
    c: Commit = Reader(repo, state).judge(raws[0], old)
    if c.source != "gap":
        return c
    # settled, then rebased: only the list of all commits tells (_rewritten)
    return next((x for x in commits(repo, state, True) if x.hash == c.hash), c)


def moves_at(repo: Path, commit: str, numbers: Iterable[str]) -> bytes:
    """The ledger as `commit` holds it, or of weekly files at least the lines that add
    or move an entry with one of `numbers`: reading all files of each commit takes too
    long."""
    raw: bytes = project.git_call.ledger_at(repo, commit)
    if jsonl.weekly.marker_of(raw) is None:
        return raw
    r: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(repo, [
        "grep", "-a", "-h", "-E", "--no-color",
        f'"ev": "(add|renumber)", "id": "({"|".join(numbers)})"', commit, "--",
        f"./{ledger.constants.LEDGER_REL}", f"./{ledger.constants.DIR_REL}",
    ])  # fmt: skip
    # a setting of the user may put the number of the line before it
    return b"\n".join(
        x[x.find(b"{"):] for x in (r.stdout if r else b"").split(b"\n"))
