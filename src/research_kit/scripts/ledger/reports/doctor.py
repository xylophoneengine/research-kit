"""rk doctor: what is wrong with the ledger, its files and its commits.

A part of the ledger store: __init__.py lists all of them.

A `Look` holds what the checks ask about. Each check is a function that gives a line for
everything it finds; CHECKS lists them in the order they print. A new check is one
function and one row there.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os.path
import posixpath
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import cached_property
from pathlib import Path

from research_kit.scripts import harness, ledger
from research_kit.scripts.ledger import arguments, core, git, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import importing, jsonl, sqlite
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

# refs the kit prescribes into a folder its .gitignore block ignores on purpose
# (stage chat archive, research-kit skill mode close, checklist step 6:
# transcripts stay local): no finding.
# pm/reviews/ (older repos; team reviews now go to pm/logs/team/) stays a finding.
KIT_IGNORED_RE: re.Pattern[str] = re.compile(r"^pm/stages/[^/]+/chat(/|$)")
# rule files the local-only exclude block hides on purpose (rk.py _EXCL_LINES)
RULE_FILES: frozenset[str] = frozenset({"AGENTS.md", "CLAUDE.md"})
RUNNING_MAX_H: int = 24
STATUS_WORD_RE: re.Pattern[str] = re.compile(r"^(open|done|todo)[:\s]", re.I)
# "open access check" is a title; "OPEN: ..." / "OPEN ..." is a status
DONE_OPEN_RE: re.Pattern[str] = re.compile(r"^(?:(?i:open):|OPEN\s)")
HALF_FIX: dict[str, str] = {  # field -> the option of rk set that replaces it
    "title": "--title TEXT", "note": "--note-replace TEXT", "desc": "--desc TEXT",
    "because": "--because TEXT", "rejected": "--rejected TEXT",
    "refs": "--ref-drop PATH",
}
_LOCAL_NOTICE: str = (
    f"pm: local only ({ledger.constants.CONFIG_REL}): git checks on pm/ skipped"
)

Events = list[tuple[int, dict[str, object]]]  # (line in the file, event)
Line = tuple[str, str]  # (group, one line)
Finding = tuple[bool, str, str]  # (hard, group, one line)


# ---- the groups ---------------------------------------------------------------------


G_PARSE: str = "ledger does not parse"
G_REF: str = "missing ref"
G_FOLDER: str = "missing stage folder"
G_HEAD: str = "ledger not append-only against HEAD"
G_IGNORED: str = (
    "ref in a git-ignored or waste folder (move the file to the stage's "
    "notes/team/ or pm/logs/team/, then rk reref)"
)
G_UNCOMMITTED: str = "done stage not in HEAD (the user commits it)"
G_NOSTAGE: str = (
    "entry without stage, made while one or more stages were open (set ID "
    "--stage S-n)"
)
G_LATE: str = (
    "entry without stage, made while no stage was open, after one closed "
    "(set ID --stage S-n; an open task only into an open stage)"
)
G_RUNNING: str = (
    f"task running over {RUNNING_MAX_H} h (close, drop or shelve it, or set ID "
    "--note why)"
)
G_IMPORTED: str = (
    "missing refs of imported entries (rk set ID --ref-drop PATH, or rk reref "
    "after a move)"
)
G_SOURCES: str = (
    "imported entries whose source file is gone (where the row came from, kept "
    "as history; nothing to fix, rk search --source finds them)"
)
G_CLAIM_IGNORED: str = (
    "claim line on a stage that is not open, ignored (harmless after a union "
    "merge that put it behind the stage's close; otherwise a damaged line)"
)
G_ON: str = (
    "line whose `on` is the key of no entry (it counts for the number it names; a "
    "damaged line, or the entry's first line is gone)"
)
G_GUESS: str = (
    "line of an older kit that does not say which of two entries it means (rk goes by "
    "its session, else by the order; nothing to do when it is right)"
)
G_COPY: str = "second ledger file in pm/ (rk deletes none; one without use can go)"
G_WEEKS: str = "file or line of the weekly ledger with a fault (the rest counts)"
G_MARKS: str = (
    "conflict mark that git left in a weekly file (a line that begins with seven of "
    "one sign: <, |, = or >; both sides' lines count, no entry is wrong or missing; "
    "you, not the agent, delete these lines in an editor, each whole and nothing else, "
    "the last one first, as the line numbers shift, then commit the file; rk sync "
    "--write gives git the rule that avoids them)"
)
G_UNTRACKED: str = (
    "weekly ledger file that git does not track (git commit -a leaves it out, and "
    "other computers miss it)"
)
G_LINES: str = (
    "ledger lines that the last commit lacks (they go into git together with the work, "
    "never alone; no work left: with the next commit)"
)
JOIN_RULE: str = "pm/ledger/**/*.jsonl merge=union text eol=lf"  # as in the template
G_JOIN: str = (
    "line missing in .gitattributes (without it git stops with a conflict when two "
    "computers have written; an rk before 0.3.10 takes it out: update rk there)"
)
G_SIDE: str = (
    "folder of a move of the ledger that was broken off (nothing in it counts; rk "
    "migrate finishes the move, or puts the folder into pm/backups/ when the ledger "
    "has moved already)"
)
G_TWICE: str = (
    "old ledger line that counts for two entries (two computers moved the ledger, each "
    "by itself; put the wrong one of the two entries right with rk set)"
)
G_HALF: str = (
    "text with a character that is not valid UTF-8, shown as ? (an older kit took it; "
    "give the text again)"
)
G_WASTE_GONE: str = (
    "ref into the waste folder, file gone (rk set ID --ref-drop PATH)"
)
G_IGNORED_GONE: str = (
    "ref to a git-ignored file that is not here (a clone has none; lost if this "
    "is the main checkout: git keeps no copy; if gone for good: rk set ID "
    "--ref-drop PATH)"
)
G_FOLDER_EMPTY: str = (
    "stage folder not here, and git has no file of it (a clone has no empty "
    "folders; mkdir it when work starts)"
)
G_OUTSIDE: str = (
    "ref outside the repo or absolute (breaks in a clone: rk set ID --ref-drop "
    "PATH --ref <repo-relative path>, or rk reref)"
)
G_STATUS_WORD: str = (
    "imported entry titled with a status word, the old system's state (rk set "
    "ID --title TEXT; the entry's own status is the real one)"
)
G_DONE_OPEN: str = (
    "done entry whose title starts with 'open:' or 'OPEN ' (rk set ID --title TEXT)"
)
G_REPAIRED: str = "debt behind the tasks that repair it (the line has the command)"
G_DECISIONS: str = "decisions of the stage not owned by user (for the sign-off)"
G_HOOK: str = "commits of this clone do not name their entries by themselves"
G_OLD_HOOK: str = "commit hook of an older rk (it still writes Task: lines)"
_G_CONFIG: str = f"{ledger.constants.CONFIG_REL} does not parse"
# damage: rk doctor exits 1 and stage-close refuses; every other group is a hint
HARD: frozenset[str] = frozenset({G_PARSE, G_REF, G_FOLDER, G_HEAD, _G_CONFIG})


def _g_stamps() -> str:
    """The group of the rule files behind the kit; it names what to run here."""
    return f"rule file behind the kit (run {_sync_hint()})"


def _sync_hint() -> str:
    """What the doctor tells the user to run for a rule file behind the kit
    (DB-227): the /rk-sync skill under Claude Code, else the plain command."""
    return "/rk-sync" if harness.detect_loadable() == "claude-code" else "rk sync"


# ---- asking git ---------------------------------------------------------------------


@dataclass(frozen=True)
class _Weeks:
    """The ledger here against HEAD."""

    lost: dict[str, list[bytes]]  # file -> its lines in HEAD that the ledger here lacks
    new: list[bytes]  # the lines here that HEAD does not have


def _lines_here(repo: Path, project_id: str, names: list[str]) -> list[bytes]:
    """The lines of the files `names` of the ledger `project_id`, those of them that are
    there and that rk reads."""
    out: list[bytes] = []
    for name in names:
        try:
            data: bytes = (repo / name).read_bytes()
        except FileNotFoundError:
            continue
        fault: jsonl.weekly.Fault | None = jsonl.weekly.fault(
            data, project_id, name.removeprefix(f"{ledger.constants.DIR_REL}/")
        )
        if fault is None or fault.counts:
            out += jsonl.weekly.lines_in(data)
    return out


def _lost(head: dict[str, list[bytes]], here: list[bytes]) -> dict[str, list[bytes]]:
    """File -> those of its lines in `head` that are not among the lines `here`,
    also when HEAD has the ledger from before the move."""
    own: set[bytes] = set(here)
    old: set[bytes] = {jsonl.line.without_ids(x) for x in here}
    lost: dict[str, list[bytes]] = {
        name: [
            x for x in lines
            if x not in own and x not in old and jsonl.line.without_ids(x) not in own
        ] for name, lines in head.items()
    }
    return {name: left for name, left in lost.items() if left}


def _weeks_against_head(repo: Path) -> _Weeks:
    """What HEAD has and the ledger here lacks, and the other way round, wherever a line
    stands. Reads only the files that git says differ, all of them only when a line is
    missing: it may stand in another week."""
    project_id: str = jsonl.weekly.weekly(repo)
    names: list[str] = git.reading.changed_weeks(repo)
    head: dict[str, list[bytes]] = {
        x: jsonl.weekly.lines_in(project.git_call.ledger_at(repo, "HEAD", x))
        for x in names
    }
    before: bytes = project.git_call.ledger_at(repo, "HEAD")
    if jsonl.weekly.marker_of(before) is None:  # the move is not committed yet
        head[ledger.constants.LEDGER_REL] = jsonl.weekly.lines_in(before)
    changed: list[bytes] = _lines_here(repo, project_id, names)
    lost: dict[str, list[bytes]] = _lost(head, changed)
    if lost:
        # of all lines again: one here that stands for another must not count twice
        lost = _lost(head, _lines_here(repo, project_id, [
            f"{ledger.constants.DIR_REL}/{x}" for x in jsonl.weekly.stats(repo)
        ]))
    known: set[bytes] = {x for lines in head.values() for x in lines}
    return _Weeks(lost, [
        x for x in changed
        if x not in known and jsonl.line.without_ids(x) not in known
    ])


def _asked(repo: Path, path: str, stops: dict[str, bool]) -> str:
    """What git can be asked instead of `path`: the first folder above it that is a
    link or a submodule (behind one git refuses every path, and with it the whole
    call), else `path`. `stops`: the submodules, and the folders looked at so far."""
    parts: list[str] = path.split("/")
    for n in range(1, len(parts)):
        up: str = "/".join(parts[:n])
        if up not in stops:
            stops[up] = os.path.islink(os.path.join(repo, up))
        if stops[up]:
            return up
    return path


def _ignored(repo: Path, refs: list[str]) -> set[str]:
    """Those of `refs` git ignores (`check-ignore`; works for missing files too;
    tracked files are never ignored; what lies behind an ignored link is). Empty set
    when git cannot tell."""
    if not refs:
        return set()
    ls: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
        repo, ["ls-files", "-s", "-z"])
    stops: dict[str, bool] = {
        x.split("\t", 1)[1]: True
        for x in (ls.stdout.decode(errors="replace") if ls else "").split("\0")
        if x.startswith("160000 ")  # a submodule, fetched or not
    }
    asked: dict[str, str] = {r: _asked(repo, r, stops) for r in refs}
    paths: list[str] = list(dict.fromkeys(asked.values()))
    res: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
        repo, ["check-ignore", "--stdin", "-z"], "\0".join(paths).encode() + b"\0"
    )
    if res is None or res.returncode not in (0, 1):  # 1: none ignored
        return set()
    said: set[str] = set(res.stdout.decode(errors="replace").split("\0"))
    return {r for r, p in asked.items() if p in said}


# ---- what the checks ask about ------------------------------------------------------


@dataclass
class Look:
    """The ledger and the part of it that is asked about; what several checks need is
    worked out once, when the first of them asks."""

    repo: Path
    events: Events  # by time
    state: core.entry.State
    only: str | None  # the one stage asked about, None: everything
    local: bool  # pm/ is local only: in no clone, and git knows nothing of it

    @cached_property
    def skip(self) -> str:
        """Why git cannot be asked, '' when it can."""
        return project.git_call.skip_reason(self.repo)

    @cached_property
    def pm_unknown(self) -> bool:
        """Whether git can say nothing about pm/."""
        return bool(self.skip) or self.local

    @cached_property
    def entries(self) -> list[core.entry.Entry]:
        """The entries asked about, in the order they were added."""
        return sorted(
            (e for e in self.state.values() if self.only in (None, e.id, e.stage)),
            key=lambda e: e.lines[0],
        )

    @cached_property
    def imported(self) -> list[core.entry.Entry]:
        """Those of `entries` that are history from elsewhere."""
        return [e for e in self.entries if core.entry.is_imported(e)]

    @cached_property
    def at(self) -> dict[int, int]:
        """The place in time of each line of the file."""
        return {n: k for k, (n, _) in enumerate(self.events, 1)}

    def made(self, e: core.entry.Entry) -> int:
        """The place in time at which `e` was added."""
        return self.at[e.lines[0]]

    @cached_property
    def spans(self) -> dict[str, list[tuple[int, int | None]]]:
        """When each stage of the ledger was open."""
        found: dict[str, list[tuple[int, int | None]]] = entry_types.stage.stage_spans(
            [(self.at[n], ev) for n, ev in self.events],
            {x.id for x in self.state.values() if x.type == "stage"},
        )
        return found

    @cached_property
    def stages(self) -> list[core.entry.Entry]:
        """The stages that must have a folder: an imported one only once it was
        reopened here (a span that does not start at its import line); not a dropped
        one, its folder goes to pm/waste."""
        return [
            e
            for e in self.entries
            if e.type == "stage"
            and e.status != "dropped"
            and (
                not core.entry.is_imported(e)
                or any(lo != self.made(e) for lo, _ in self.spans[e.id])
            )
        ]

    @cached_property
    def refs(self) -> list[tuple[str, str, str]]:
        """(place, id, ref) of every ref that names a file; the place as in `_place`.
        Not the own folder of a stage, which has its own check, and not an empty ref of
        another entry."""
        return [
            (self._place(e, r), e.id, r)
            for e in self.entries
            for r in e.refs
            if core.refs.is_path(r)
            and r != (entry_types.stage.stage_dir(e) if e.type == "stage" else "")
        ]

    def _place(self, e: core.entry.Entry, ref: str) -> str:
        """Where `ref` is: "outside" the repo (it breaks in a clone and is never looked
        for) or "here"; else what its absence means: "imported" history, gone from the
        "waste" (an older kit put reports there; the user empties it), or "gone"."""
        if core.refs.is_outside(ref):
            return "outside"
        if arguments.refs.exists(self.repo / ref):
            return "here"
        if core.entry.is_imported(e):
            return "imported"
        return "waste" if _waste(ref) else "gone"

    def refs_at(self, place: str) -> list[tuple[str, str]]:
        """(id, ref) of the refs in one `_place`."""
        return [(i, r) for where, i, r in self.refs if where == place]

    def local_pm(self, ref: str) -> bool:
        """Whether `ref` lies in a pm/ that is in no clone."""
        return self.local and core.refs.under_pm(ref)

    @cached_property
    def openings(self) -> list[tuple[int, int | None, core.entry.Entry]]:
        """(opened, closed or None, stage), opened most recently first. Every stage of
        the ledger, also when only one is asked about (stage-close pre-check, doctor
        --stage): each entry gets one hint, the same line either way, and `only` keeps
        just the hints that name it. Imported ones too: the record's spans, no
        exception."""
        return sorted(
            (
                (lo, hi, st)
                for st in self.state.values() if st.type == "stage"
                for lo, hi in self.spans[st.id]
            ),
            key=lambda x: -x[0],
        )

    @cached_property
    def loose(self) -> list[tuple[int, core.entry.Entry, list[str]]]:
        """(when it was made, entry, the stages open then) of the entries without a
        stage; not from `entries`, which has none of them when a stage is asked for."""
        return [
            (self.made(e), e, self._open_at(self.made(e)))
            for e in self.state.values()
            if e.type != "stage" and not e.stage and not core.entry.is_imported(e)
            and not e.extra.get("old_commits")  # rk's own, about the whole project
        ]

    def _open_at(self, when: int) -> list[str]:
        """The stages that were open at `when`, each once."""
        return list(dict.fromkeys(
            st.id
            for lo, hi, st in self.openings
            if lo < when and (hi is None or when < hi)
        ))

    @cached_property
    def lines(self) -> list[tuple[int, bytes]]:
        """The lines that count, as they stand in their files."""
        with contextlib.closing(persistence.reading.open_index(self.repo)) as con:
            return sqlite.lines.counted(con, self.repo)

    @cached_property
    def weeks(self) -> _Weeks:
        """The ledger here against HEAD."""
        return _weeks_against_head(self.repo)

    def uncommitted(self, sid: str) -> int:
        """How many ledger lines up to the one that closed stage `sid` HEAD lacks."""
        close: int = entry_types.stage.close_line(self.events, sid) or 0
        # by the order in which the lines count: several may have the time of the close
        end: int = self.at.get(close, 0)
        return sum(0 < self.at.get(n, 0) <= end for n in self.uncommitted_lines)

    @cached_property
    def uncommitted_lines(self) -> set[int]:
        """The numbers of the ledger lines that HEAD lacks."""
        return persistence.reading.numbers_of(self.repo, self.weeks.new)


def _waste(ref: str) -> bool:
    """Whether `ref` lies in a waste folder."""
    return (posixpath.normpath(ref) + "/").startswith(ledger.constants.WASTE_DIRS)


def _kit_ignored(ref: str) -> bool:
    """Whether the kit itself keeps the place of `ref` out of git."""
    return KIT_IGNORED_RE.match(posixpath.normpath(ref)) is not None


def _ref_line(eid: str, ref: str) -> str:
    """The line for a ref, cut to the length of a title."""
    return entry_types.status.clip(f"{eid} {ref}", ledger.constants.TITLE_MAX)


# ---- the checks: refs and folders ---------------------------------------------------


def _unusable_refs(look: Look) -> Iterator[Line]:
    """Refs that lead out of the repo, and those into the waste that was emptied."""
    groups: dict[str, str] = {"outside": G_OUTSIDE, "waste": G_WASTE_GONE}
    for place, i, r in look.refs:
        if place in groups:
            yield groups[place], _ref_line(i, r)


def _gone_refs(look: Look) -> Iterator[Line]:
    """Refs without a file. A clone has no git-ignored files: such a missing ref is no
    damage; a local pm/ is in no clone, so a missing ref there is (D-67)."""
    gone: list[tuple[str, str]] = look.refs_at("gone")
    ignored: set[str] = set() if look.skip else _ignored(
        look.repo, [r for _, r in gone if not look.local_pm(r)]
    )
    for i, r in gone:
        in_no_clone: bool = r in ignored or _kit_ignored(r)
        harmless: bool = in_no_clone and not look.local_pm(r)
        yield G_IGNORED_GONE if harmless else G_REF, _ref_line(i, r)


def _waste_refs(look: Look) -> Iterator[Line]:
    """Refs to files that lie in the waste."""
    for i, r in look.refs_at("here"):
        if _waste(r):
            yield G_IGNORED, _ref_line(i, f"{r} (waste)")


def _ignored_refs(look: Look) -> Iterator[Line]:
    """Refs to files that git ignores, but for the places the kit ignores by design."""
    if look.skip:
        return
    refs: list[tuple[str, str]] = [
        (i, r)
        for i, r in look.refs_at("here")
        if not (_waste(r) or _kit_ignored(r) or look.local_pm(r))
        # local-only: the kit's own exclude block hides the rule files (DB-64)
        and not (look.local and posixpath.normpath(r) in RULE_FILES)
    ]
    ignored: set[str] = _ignored(look.repo, [r for _, r in refs])
    for i, r in refs:
        if r in ignored:
            yield G_IGNORED, _ref_line(i, f"{r} (ignored)")


def _imported_refs(look: Look) -> Iterator[Line]:
    """One line for all missing refs of imported entries."""
    gone: list[tuple[str, str]] = look.refs_at("imported")
    if gone:
        n: int = len({i for i, _ in gone})
        yield G_IMPORTED, (
            f"{len(gone)} refs of {n} imported entries missing, e.g. "
            f"{gone[0][0]} {gone[0][1]}"
        )


def _gone_sources(look: Look) -> Iterator[Line]:
    """Files that imported entries were read from and that are not here (DB-94):
    history, not damage, so one line whatever the count."""
    lost: list[tuple[str, str]] = []
    for e in look.imported:
        src: str = re.sub(r":\d[\d,-]*$", "", str(e.extra.get("source", "")))
        if (
            src
            and core.refs.is_path(src)
            and not core.refs.is_outside(src)
            and not arguments.refs.exists(look.repo / src)
        ):
            lost.append((e.id, src))
    if lost:
        yield G_SOURCES, (
            f"{len(lost)} sources of {len(look.imported)} imported entries point at "
            f"missing files, e.g. {lost[0][0]} {lost[0][1]}"
        )


def _gone_folders(look: Look) -> Iterator[Line]:
    """Stages without their folder. git keeps no empty folder, so a clone of a stage
    with no files yet lacks it; a local pm/ is in no clone, so there it is damage
    (D-67)."""
    for st in look.stages:
        folder: str = entry_types.stage.stage_dir(st)
        if (look.repo / folder).is_dir():
            continue
        tracked: subprocess.CompletedProcess[bytes] | None = (
            None
            if look.pm_unknown
            else project.git_call.run_git(look.repo, ["ls-files", "--", folder])
        )
        empty: bool = (
            tracked is not None and tracked.returncode == 0 and not tracked.stdout
        )
        yield G_FOLDER_EMPTY if empty else G_FOLDER, f"{st.id} {folder}"


# ---- the checks: the ledger against HEAD --------------------------------------------


def _rewritten(look: Look) -> Iterator[Line]:
    """Each file whose lines in HEAD are gone; their order and place do not count."""
    if look.pm_unknown:
        return
    for name, lost in look.weeks.lost.items():
        s, are = ("", "is") if len(lost) == 1 else ("s", "are")
        about: str = jsonl.written.ids_in(lost)
        yield G_HEAD, (
            f"{name}: {len(lost)} line{s} of HEAD{f' ({about})' * bool(about)} "
            f"{are} in no file of {ledger.constants.DIR_REL}/ here"
        )


def _uncommitted(look: Look) -> Iterator[Line]:
    """Closed stages with ledger lines or files that are not in HEAD."""
    if look.pm_unknown:
        return
    for st in look.stages:
        if st.status != "done":
            continue
        lines: int = look.uncommitted(st.id)
        r: subprocess.CompletedProcess[bytes] | None = project.git_call.run_git(
            look.repo,
            ["status", "--porcelain", "--untracked-files=all", "--",
             entry_types.stage.stage_dir(st)],
        )
        files: int = len(r.stdout.splitlines()) if r and r.returncode == 0 else 0
        if lines or files:
            yield G_UNCOMMITTED, (
                f"{st.id} {st.title}: {lines} ledger lines and {files} folder files "
                "not in HEAD"
            )


def _untracked_weeks(look: Look) -> Iterator[Line]:
    """Weekly files that no commit will get by itself."""
    if not look.pm_unknown:
        if names := git.reading.untracked_weeks(look.repo):
            yield G_UNTRACKED, f"{', '.join(names)}: {_add_weeks(look.repo)}"


def _new_lines(look: Look) -> Iterator[Line]:
    """Ledger lines that wait for a commit. Not beside `_untracked_weeks`, whose command
    takes them too, nor where the ledger here lacks lines of HEAD: no commit then."""
    if look.pm_unknown or look.weeks.lost or git.reading.untracked_weeks(look.repo):
        return
    if n := len(look.uncommitted_lines):
        command: str = project.git_call.add_line(
            look.repo, ledger.constants.LEDGER_REL, ledger.constants.DIR_REL
        )
        yield G_LINES, f"{n} line{'s' * (n > 1)}: {command}, then commit"


def _no_join(look: Look) -> Iterator[Line]:
    """The rule by which git joins the weekly files of two computers is missing: an rk
    0.3.9 that syncs the project takes it out. git itself is asked, as the rule may
    stand in any file that it reads."""
    if look.pm_unknown or not project.git_call.git_tracked(
        look.repo, ledger.constants.DIR_REL
    ):
        return
    week: str = f"{ledger.constants.DIR_REL}/2026/12-W52-ledger.jsonl"
    said: subprocess.CompletedProcess[bytes] | None = project.git_call.git_ok(
        look.repo, ["check-attr", "merge", "--", week]
    )
    if said is not None and not said.stdout.rstrip().endswith(b": union"):
        yield G_JOIN, f"{JOIN_RULE}: rk sync --write puts it back, then commit"


def _add_weeks(repo: Path) -> str:
    """The command that gives git the weekly files."""
    return project.git_call.add_line(
        repo, ledger.constants.DIR_REL, ledger.constants.LEDGER_REL
    )


# ---- the checks: entries ------------------------------------------------------------


def _no_stage(look: Look) -> Iterator[Line]:
    """Entries made outside every stage while some were open; all of these are named."""
    for _, e, found_stages in look.loose:
        if found_stages and (look.only is None or look.only in found_stages):
            yield G_NOSTAGE, entry_types.status.clip(
                f"{e.id} ({', '.join(found_stages)}) {e.title}"
            )


def _late(look: Look) -> Iterator[Line]:
    """Entries made while no stage was open, with the stage that closed last before."""
    closes: list[tuple[int, core.entry.Entry]] = sorted(
        ((hi, st) for _, hi, st in look.openings if hi is not None), key=lambda x: -x[0]
    )
    for made, e, open_then in look.loose:
        if open_then:
            continue
        st: core.entry.Entry | None = next((s for hi, s in closes if hi < made), None)
        if st is not None and look.only in (None, st.id):
            yield G_LATE, entry_types.status.clip(f"{e.id} (after {st.id}) {e.title}")


def _long_running(look: Look) -> Iterator[Line]:
    """Tasks that are running for more than RUNNING_MAX_H hours."""
    now: datetime = datetime.now().astimezone()
    for e in look.entries:
        if e.type != "task" or e.status != "running" or not e.started:
            continue
        try:
            then: datetime = datetime.fromisoformat(e.started).astimezone()
        except (ValueError, OverflowError, OSError):  # as core.entry_types.status.age
            continue
        if (now - then).total_seconds() > RUNNING_MAX_H * 3600:
            age: str = entry_types.status.age(e.started, now)
            yield (
                G_RUNNING,
                entry_types.status.clip(f"{e.id} ({e.owner}, {age}) {e.title}"),
            )


def _status_titles(look: Look) -> Iterator[Line]:
    """Titles that still carry the old system's state."""
    for e in look.entries:
        if e.status in ("dropped", "superseded"):
            continue
        if core.entry.is_imported(e) and STATUS_WORD_RE.match(e.title):
            yield (
                G_STATUS_WORD,
                entry_types.status.clip(f"{e.id} ({e.status}) {e.title}"),
            )
        elif e.status == "done" and DONE_OPEN_RE.match(e.title):
            yield G_DONE_OPEN, entry_types.status.clip(f"{e.id} {e.title}")


def _repaired_debts(look: Look) -> Iterator[Line]:
    """Debts that are less far than all tasks that say they repair them."""
    tasks: dict[str, list[core.entry.Entry]] = entry_types.status.repairers(look.state)
    for e in look.entries:
        if e.id not in tasks or e.status not in ledger.constants.OPEN_STATUSES:
            continue
        said: str = entry_types.status.repaired(tasks[e.id])
        if entry_types.status.STEPS.index(said) > entry_types.status.step(e):
            # someone may have reopened it by hand: then the tasks are wrong, not it
            drop: str = "; ".join(
                f"rk set {t.id} --fixes-drop {e.id}" for t in tasks[e.id]
            )
            # not clipped: the end of the line is the command
            yield (
                G_REPAIRED,
                (
                    f"{e.id} ({e.status}, its tasks: {said}): "
                    f"{entry_types.status.repair_command(e, tasks[e.id])}; if the "
                    "repair did not "
                    f"hold: {drop}"
                ),
            )


def _agent_decisions(look: Look) -> Iterator[Line]:
    """Decisions in the stage asked about that the user did not make, each with the
    user's decisions it links (does it narrow one?)."""
    if look.only is None:
        return
    for e in look.entries:
        if (e.type, e.stage, e.status) != ("decision", look.only, "done"):
            continue
        if e.owner == "user":
            continue
        users: list[str] = [
            x
            for x in e.links
            if (d := look.state.get(x)) is not None
            and d.type == "decision"
            and d.owner == "user"
        ]
        by: str = f"{e.owner}; links {', '.join(users)}" if users else e.owner
        yield G_DECISIONS, entry_types.status.clip(f"{e.id} ({by}) {e.title}")


# ---- the checks: lines of the ledger, and the kit -----------------------------------


def _ignored_claims(events: Events) -> list[tuple[int, str]]:
    """(ledger line, stage id) of each claim line the fold ignores (the stage is
    not open when the line comes). `events` must fold."""
    state: core.entry.Folding = {}
    out: list[tuple[int, str]] = []
    for n, ev in core.change.by_time(events):
        e: core.entry.Entry | None = state.get(str(ev.get("id")))
        if ev.get("ev") == "claim" and e is not None and e.status != "open":
            out.append((n, e.id))
        entry_types.fold.fold_as_given([(n, ev)], state)
    return out


def _idle_claims(look: Look) -> Iterator[Line]:
    """Claims that count for nothing (DB-113 F1)."""
    found: list[tuple[int, str]] = [
        (n, sid) for n, sid in _ignored_claims(look.events) if look.only in (None, sid)
    ]
    places: dict[int, str] = persistence.reading.places_of(
        look.repo, [n for n, _ in found]
    )
    for n, sid in found:
        yield G_CLAIM_IGNORED, f"{sid} line {places.get(n, n)}"


def _old_rules(look: Look) -> Iterator[Line]:
    """Rule files that are behind the kit."""
    for line in project.config.rules_behind(look.repo):
        yield _g_stamps(), line


def _commit_hook(look: Look) -> Iterator[Line]:
    """What is wrong with the commit hook of this clone; nothing without git."""
    hook: git.commit_hook.Hook = git.commit_hook.hook_state(look.repo)
    said: str = hook.said(
        missing="commit hook missing: rk sync --write",
        old="rk sync --write brings the new one",
    )
    if said:
        yield G_OLD_HOOK if hook.state == "old" else G_HOOK, said


def _unknown_keys(look: Look) -> Iterator[Line]:
    """Lines that say they mean an entry which is not in the ledger."""
    with contextlib.closing(persistence.reading.open_index(look.repo)) as con:
        keys: set[str] = {  # the fixed id of an entry is the line key of its old add
            r["uid"][:ledger.constants.ON_HEX]
            for r in con.execute("SELECT uid FROM entries")
        }
    found: list[tuple[int, str]] = [
        (n, x)
        for n, ev in look.events
        for x, key in core.numbers.on_field(ev).items()
        if key not in keys
    ]
    places: dict[int, str] = persistence.reading.places_of(
        look.repo, [n for n, _ in found]
    )
    for n, x in found:
        yield G_ON, f"{x} line {places.get(n, n)}"


def _guesses(look: Look) -> Iterator[Line]:
    """Lines for which rk had to guess which of two entries they mean."""
    guessed: list[git.old_numbers.Guess] = []
    git.old_numbers.renumbered(_guessable(look.lines), guessed)
    places: dict[int, str] = persistence.reading.places_of(
        look.repo, [x[0] for x in guessed]
    )
    for line in v0_3_9_to_v0_3_10.old_ledger.guess_lines(look.state, guessed, places):
        yield G_GUESS, line


def _guessable(lines: list[tuple[int, bytes]]) -> Events:
    """Those of the weekly `lines` that tell for which entry an old one counts: a line
    written since says it itself, but an add and a renumber line are asked about others.
    Of a renumber line only the number: its line keys are of the old form."""
    out: Events = []
    for n, line in lines:
        ev: core.change.Event = json.loads(line)
        if ev["ev"] == "renumber":
            out.append((n, {**ev, "f": {"to": sqlite.check.renumber_to(ev)}}))
        elif "sum" not in ev or ev["ev"] == "add":
            out.append((n, ev))
    return out


def _half_texts(look: Look) -> Iterator[Line]:
    """Texts that are not valid UTF-8, each with the command that replaces it."""
    if not any(ledger.constants.HALF_LINE_RE.search(x) for _, x in look.lines):
        return
    with contextlib.closing(persistence.reading.open_index(look.repo)) as con:
        # as written
        events: Events = sqlite.lines.all_lines(con, look.repo, json.loads)
    for e in entry_types.fold.fold(events).values():
        texts: dict[str, object] = {**e.extra, **asdict(e)}
        for k, fix in HALF_FIX.items():
            if jsonl.line.has_half(texts.get(k, "")):
                yield G_HALF, f"{e.id} {k}: rk set {e.id} {fix}"


def _copies(look: Look) -> Iterator[Line]:
    """Other ledger files in pm/."""
    for line in importing.copies.left_files(look.repo):
        yield G_COPY, line


def _week_faults(look: Look) -> Iterator[Line]:
    """What is wrong with the weekly files, also what a command told once already."""
    with contextlib.closing(persistence.reading.open_index(look.repo)) as con:
        gone: list[str] = sqlite.check.gone(con, sys.maxsize)
        for said in sqlite.check.trouble(con, sys.maxsize):
            where, _, why = said.partition(": ")
            if why == sqlite.check.GIT_MARK:
                yield G_MARKS, where
                continue
            yield G_WEEKS, said + (
                ". Nothing is missing? Then rk index drop ends this line; does it "
                "come back, first move the file with what this computer wrote away"
            ) * (said in gone)


def _side_folder(look: Look) -> Iterator[Line]:
    """What a broken-off move has left: rk migrate finishes it or clears it away."""
    if (look.repo / jsonl.weekly.SIDE_REL).is_dir():
        names: list[str] = jsonl.weekly.left_beside(look.repo)
        more: str = f" and {len(names) - 3} more" * (len(names) > 3)
        yield G_SIDE, (
            f"{jsonl.weekly.SIDE_REL}/ ({', '.join(names[:3]) or 'no file'}{more})"
        )


def _twice(look: Look) -> Iterator[Line]:
    """Old lines that stand twice with other ids. Keeps numbers in place of the lines:
    there may be hundreds of megabytes."""
    first: dict[int, tuple[int, str]] = {}  # old line -> (as it stands, where)
    for name in sorted(jsonl.weekly.stats(look.repo)):
        path: Path = look.repo / ledger.constants.DIR_REL / name
        for no, line in enumerate(path.read_bytes().split(b"\n"), 1):
            line = line.strip()
            old: bytes = jsonl.line.without_ids(line)
            if old == line:  # written since the move
                continue
            was, where = first.setdefault(hash(old), (hash(line), f"{name}:{no}"))
            if was != hash(line):
                yield (
                    G_TWICE,
                    f"{jsonl.written.ids_in([line])}: {where} and {name}:{no}",
                )


# ---- all checks ---------------------------------------------------------------------


# (check, only for the whole ledger), in the order they print. Not in the pre-check of
# stage-close: those that are about no stage
CHECKS: tuple[tuple[Callable[[Look], Iterator[Line]], bool], ...] = (
    (_unusable_refs, False),
    (_gone_refs, False),
    (_waste_refs, False),
    (_ignored_refs, False),
    (_imported_refs, False),
    (_gone_sources, False),
    (_gone_folders, False),
    (_rewritten, True),
    (_uncommitted, False),
    (_untracked_weeks, True),
    (_new_lines, True),
    (_no_join, True),
    (_no_stage, False),
    (_late, False),
    (_long_running, False),
    (_status_titles, False),
    (_repaired_debts, False),
    (_idle_claims, False),
    (_old_rules, True),
    (_commit_hook, True),
    (_unknown_keys, True),
    (_guesses, True),
    (_half_texts, True),
    (_copies, True),
    (_week_faults, True),
    (_side_folder, True),
    (_twice, True),
    (_agent_decisions, False),
)


def findings(
    repo: Path,
    events: Events,
    state: core.entry.State,
    only: str | None,
    ledger_wide: bool,
    local: bool = False,
) -> tuple[list[Finding], list[str]]:
    """(findings, notes) for the whole ledger, or for stage `only` and its entries.

    `ledger_wide`: also the checks that are not about one stage (ledger against
    HEAD, rule stamps). `local`: pm/ is local only (design R5, R6): no git check
    on a path under pm/; a missing ref there or stage folder is HARD; nothing
    against HEAD. Read-only: writes nothing, git read-only commands only."""
    look: Look = Look(repo, events, state, only, local)
    notes: list[str] = [_LOCAL_NOTICE] * local + [look.skip] * bool(look.skip)
    return [
        (group in HARD, group, line)
        for check, wide in CHECKS
        if ledger_wide or not wide
        for group, line in check(look)
    ], notes


def print_findings(
    found: list[Finding],
    notes: list[str],
    what: str,
    cap: int = ledger.constants.GROUP_CAP,
) -> int:
    """Notes, then HARD groups, then SOFT groups, one line per finding (at most
    `cap` per group, 0 = all), then a count line. Returns the number of hard ones."""
    for note in notes:
        print(note)
    for hard in (True, False):
        groups: dict[str, list[str]] = {}
        for h, g, line in found:
            if h == hard:
                groups.setdefault(g, []).append(line)
        for g, lines in groups.items():
            print(f"{'HARD' if hard else 'SOFT'} {g} ({len(lines)})")
            shown: list[str] = lines[:cap] if cap else lines
            for line in shown:
                print(f"  {line}")
            if len(shown) < len(lines):
                print(f"  +{len(lines) - len(shown)} more (all: --limit 0)")
    n_hard: int = sum(1 for h, _, _ in found if h)
    print(f"{what}: {n_hard} hard, {len(found) - n_hard} soft" if found
          else f"{what}: no findings")
    return n_hard


# ---- rk doctor --start --------------------------------------------------------------


def _doctor_start(a: argparse.Namespace) -> int:
    """Session start: the kit part (`_kit_lines`), then the claim lines
    (`_claim_lines`) and, unless the repo is in light mode, the `spec: ` lines
    (`_spec_lines`). Refuses nothing: what cannot be read is left out."""
    said: list[str] = [f"kit {ledger.errors.kit_version()}"]
    with contextlib.suppress(ledger.errors.LedgerError, OSError):
        repo: Path = arguments.checks.repo_of(a)
        said += _kit_lines(repo, project.config.rules_behind(repo))
        # after the kit part; the hook passes every `spec: ` line (D1)
        state: core.entry.State = persistence.reading.load(repo)
        said += _claim_lines(state, project.session.session_id())
        # a light repo's AGENTS.md has no 3.3
        if project.config.core_values(repo)["mode"] != "light":
            said += _spec_lines(state)
    print("\n".join(said))
    return 0


def _kit_lines(repo: Path, behind: list[str]) -> list[str]:
    """What follows the kit line, at most 2 lines (the hook cuts the kit part at 3): up
    to two rule files behind the kit; with more than two, one and '+N more'. A local or
    broken pm/config.json takes a line, leaving one (D-71), and so do weekly files that
    git does not track: other computers miss them, a rule file can wait."""
    out: list[str] = []
    try:
        if project.config.read_config(repo)["pm"] == "local":
            out = ["pm: local only"]
        else:
            out = _missed_weeks(repo)
    except ledger.errors.LedgerError:
        out = [_G_CONFIG]
    room: int = 2 - len(out)
    shown: list[str] = behind[:room] if len(behind) <= room else behind[:room - 1]
    out += [f"{line}: run {_sync_hint()}" for line in shown]
    if len(shown) < len(behind):
        out.append(f"+{len(behind) - len(shown)} more: rk doctor")
    return out


def _missed_weeks(repo: Path) -> list[str]:
    """The line on weekly files that git does not track, [] without one."""
    try:
        jsonl.weekly.weekly(repo)
    except ledger.errors.LedgerError:  # every command says what is wrong
        return []
    names: list[str] = git.reading.untracked_weeks(repo)
    if not names:
        return []
    more: str = f" and {len(names) - 1} more" if len(names) > 1 else ""
    return [
        f"not in git, so other computers miss it: {names[-1]}{more}: "
        f"{_add_weeks(repo)}"
    ]


def _claim_lines(state: core.entry.State, sess: str) -> list[str]:
    """R4: the stage this session claims, or none, then each open stage another
    session claims with its take-over command, and each one rk stage-unclaim
    freed with its reason (D-214); [] when no stage is open and without a
    session id (it can claim nothing)."""
    found_stages: list[core.entry.Entry] = entry_types.stage.stages(state, "open")
    if not sess or not found_stages:
        return []
    mine: core.entry.Entry | None = entry_types.stage.claimed_stage(state, sess)
    out: list[str] = [
        f"stage: {mine.id} {entry_types.stage.stage_dir(mine)} (claimed by this "
        "session)"
        if mine is not None
        else "stage: none claimed by this session"
    ]
    for st in sorted(found_stages, key=lambda x: x.lines[0]):
        if st.claim and st.claim != sess:
            out.append(
                f"{st.id} claimed by {core.entry.sid_token(st.claim)}; take over: rk "
                f"stage-claim {st.id}"
            )
        elif st.unclaimed:
            why: str = core.entry.cut_note(str(st.extra.get("reason") or "-"))
            out.append(
                f"{st.id} unclaimed by {core.entry.sid_token(st.unclaimed)}: {why}; "
                f"take it: rk stage-claim {st.id}"
            )
    return out


def _spec_lines(state: core.entry.State) -> list[str]:
    """One line per open stage with an NN title and no done user decision
    labelled `<stage code>/SPEC` (design-debt-batch I1, I2), in ledger order."""
    found_stages: list[core.entry.Entry] = [
        x
        for x in entry_types.stage.stages(state, "open")
        if ledger.constants.STAGE_RE.match(x.title)
    ]
    wanted: str = ", ".join(
        sqlite.book.text(f"{x.title.split('-', 1)[0]}/SPEC") for x in found_stages
    )
    # leaves out entries without such a label; `_user_stands` fetches what replaced one
    named: core.entry.State = sqlite.book.some(state, f"label IN ({wanted})")
    labels: set[object] = {
        e.extra.get("legacy_id")
        for e in named.values()
        if e.type == "decision" and _user_stands(state, e)
    }
    out: list[str] = []
    for st in sorted(found_stages, key=lambda x: x.lines[0]):
        code: str = st.title.split("-", 1)[0]
        if f"{code}/SPEC" not in labels:
            out.append(
                f"spec: {st.id} {st.title} has no user decision labelled "
                f"{code}/SPEC (AGENTS.md 3.3)"
            )
    return out


def _user_stands(state: core.entry.State, e: core.entry.Entry) -> bool:
    """Whether decision `e` is a done one of the user. A superseded one counts when its
    chain of replacements ends in such a decision (DB-67); its own owner does not
    matter."""
    seen: set[str] = set()
    while e.status == "superseded" and e.id not in seen:  # a cycle: False
        seen.add(e.id)
        after: core.entry.Entry | None = state.get(str(e.extra.get("superseded_by")))
        if after is None:
            return False
        e = after
    return e.status == "done" and e.owner == "user"


# ---- rk doctor ----------------------------------------------------------------------


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk doctor."""
    p: argparse.ArgumentParser = commands.add_parser(
        "doctor",
        parents=[common],
        description="Read-only check of the ledger against folders and git; "
        "writes nothing (a number used twice is repaired first, as by every rk "
        "command). Exit 1 on a HARD finding, else 0.",
    )
    p.add_argument(
        "--stage", default=None, help="only this stage: S-n, its code or title"
    )
    p.add_argument(
        "--limit", type=int, default=ledger.constants.GROUP_CAP,
        help=f"lines per group (default {ledger.constants.GROUP_CAP}; 0 = all)",
    )
    p.add_argument(
        "--start", action="store_true",
        help="session start: kit version and rule files behind the kit; exit 0",
    )


def cmd_doctor(a: argparse.Namespace) -> int:
    """rk doctor: prints what it finds; 1 when some of it is damage."""
    if a.start:
        return _doctor_start(a)
    repo: Path = arguments.checks.repo_of(a)
    broken: list[Finding] = []  # the config: listed first, checked as tracked
    local: bool = False
    try:
        local = project.config.read_config(repo)["pm"] == "local"
    except ledger.errors.LedgerError as e:
        said: str = str(e).removeprefix(f"{ledger.constants.CONFIG_REL}: ")
        broken = [(True, _G_CONFIG, said)]
    try:
        events: Events = persistence.reading.read_events(repo)
        state: core.entry.State = entry_types.fold.fold(events)
    except ledger.errors.LedgerError as e:
        print_findings(
            [*broken, (True, G_PARSE, str(e))], [_LOCAL_NOTICE] * local, "doctor"
        )
        return 1
    only: str | None = (
        entry_types.naming.resolve(state, a.stage, stage=True) if a.stage else None
    )
    found, notes = findings(repo, events, state, only, True, local)
    cap: int = arguments.checks.nonneg(a.limit, "--limit")
    what: str = f"doctor {only or ''}".strip()
    return 1 if print_findings(broken + found, notes, what, cap) else 0
