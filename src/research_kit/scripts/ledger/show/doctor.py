"""Doctor.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import argparse
import os.path
import posixpath
import re
import subprocess
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, stage_ops

# refs the kit prescribes into a folder its .gitignore block ignores on purpose
# (stage chat archive, research-kit skill mode close, checklist step 6:
# transcripts stay local): no finding.
# pm/reviews/ (older repos; team reviews now go to pm/logs/team/) stays a finding.
KIT_IGNORED_RE: re.Pattern[str] = re.compile(r"^pm/stages/[^/]+/chat(/|$)")
# rule files the local-only exclude block hides on purpose (rk.py _EXCL_LINES)
RULE_FILES: frozenset[str] = frozenset({"AGENTS.md", "CLAUDE.md"})
RUNNING_MAX_H: int = 24


# ---- doctor -----------------------------------------------------------------

Finding = tuple[bool, str, str]  # (hard, group, one line)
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
G_GONE: str = (
    "ledger lines this computer wrote are gone (another version of the file took its "
    "place; put an older one from the cloud service beside it, as pm/ledger-old.jsonl: "
    "rk joins it)"
)
G_HALF: str = (
    "text with a character that is not valid UTF-8, shown as ? (an older kit took it; "
    "give the text again)"
)
HALF_FIX: dict[str, str] = {  # field -> the option of rk set that replaces it
    "title": "--title TEXT", "note": "--note-replace TEXT", "desc": "--desc TEXT",
    "because": "--because TEXT", "rejected": "--rejected TEXT",
    "refs": "--ref-drop PATH",
}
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
STATUS_WORD_RE: re.Pattern[str] = re.compile(r"^(open|done|todo)[:\s]", re.I)
# "open access check" is a title; "OPEN: ..." / "OPEN ..." is a status
DONE_OPEN_RE: re.Pattern[str] = re.compile(r"^(?:(?i:open):|OPEN\s)")
G_DECISIONS: str = "decisions of the stage not owned by user (for the sign-off)"
G_HOOK: str = "commits of this clone get no Task: line by themselves"
_G_CONFIG: str = f"{ledger.constants.CONFIG_REL} does not parse"
_LOCAL_NOTICE: str = (
    f"pm: local only ({ledger.constants.CONFIG_REL}): git checks on pm/ skipped"
)


def _head_lines(repo: Path, raw: bytes) -> tuple[int, int | None]:
    """(ledger lines that are in HEAD, first line that differs from HEAD or None).

    A ledger not in HEAD counts as 0 lines committed. git on Windows may write \\r\\n
    into the checkout: that is no difference."""
    r: subprocess.CompletedProcess[bytes] | None = git.reading._git(
        repo, ["show", f"HEAD:./{ledger.constants.LEDGER_REL}"]
    )
    head: bytes = r.stdout if r is not None and r.returncode == 0 else b""
    head, raw = head.replace(b"\r\n", b"\n"), raw.replace(b"\r\n", b"\n")
    tail: bytes = raw[len(head):len(head) + 1]
    if raw.startswith(head) and (not head or head.endswith(b"\n") or tail in b"\n"):
        return head.count(b"\n") + (0 if head.endswith(b"\n") or not head else 1), None
    hl: list[bytes] = head.split(b"\n")
    cl: list[bytes] = raw.split(b"\n")
    same: int = next(
        (i for i, (x, y) in enumerate(zip(hl, cl)) if x != y), min(len(hl), len(cl))
    )
    return same, same + 1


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
    ls: subprocess.CompletedProcess[bytes] | None = git.reading._git(
        repo, ["ls-files", "-s", "-z"])
    stops: dict[str, bool] = {
        x.split("\t", 1)[1]: True
        for x in (ls.stdout.decode(errors="replace") if ls else "").split("\0")
        if x.startswith("160000 ")  # a submodule, fetched or not
    }
    asked: dict[str, str] = {r: _asked(repo, r, stops) for r in refs}
    paths: list[str] = list(dict.fromkeys(asked.values()))
    res: subprocess.CompletedProcess[bytes] | None = git.reading._git(
        repo, ["check-ignore", "--stdin", "-z"], "\0".join(paths).encode() + b"\0"
    )
    if res is None or res.returncode not in (0, 1):  # 1: none ignored
        return set()
    said: set[str] = set(res.stdout.decode(errors="replace").split("\0"))
    return {r for r, p in asked.items() if p in said}


def _waste(ref: str) -> bool:
    return (posixpath.normpath(ref) + "/").startswith(ledger.constants.WASTE_DIRS)


def _ignored_claims(
    events: list[tuple[int, dict[str, object]]],
) -> list[tuple[int, str]]:
    """(ledger line, stage id) of each claim line the fold ignores (the stage is
    not open when the line comes). `events` must fold."""
    state: dict[str, core.model.Entry] = {}
    out: list[tuple[int, str]] = []
    for n, ev in core.model._by_time(events):
        e: core.model.Entry | None = state.get(str(ev.get("id")))
        if ev.get("ev") == "claim" and e is not None and e.status != "open":
            out.append((n, e.id))
        core.model._fold([(n, ev)], state)
    return out


def _findings(
    repo: Path,
    raw: bytes,
    events: list[tuple[int, dict[str, object]]],
    state: dict[str, core.model.Entry],
    only: str | None,
    ledger_wide: bool,
    local: bool = False,
) -> tuple[list[Finding], list[str]]:
    """(findings, notes) for the whole ledger, or for stage `only` and its entries.

    `ledger_wide`: also the checks that are not about one stage (ledger against
    HEAD, rule stamps). `local`: pm/ is local only (design R5, R6): no git check
    on a path under pm/; a missing ref there or stage folder is HARD; nothing
    against HEAD. Read-only: writes nothing, git read-only commands only."""
    out: list[Finding] = []
    skip: str = git.reading._git_skip(repo)
    notes: list[str] = [_LOCAL_NOTICE] * local + ([skip] if skip else [])
    entries: list[core.model.Entry] = sorted(
        (e for e in state.values() if only is None or only in (e.id, e.stage)),
        key=lambda e: e.lines[0],
    )
    at: dict[int, int] = {n: k for k, (n, _) in enumerate(events, 1)}  # by time
    spans: dict[str, list[tuple[int, int | None]]] = {  # as in the record, all
        sid: stage_ops.record._with_add_span(sp, at[state[sid].lines[0]])
        for sid, sp in stage_ops.record._stage_spans(
            [(at[n], ev) for n, ev in events],
            {x.id for x in state.values() if x.type == "stage"},
        ).items()
    }
    # folder and not-in-HEAD checks (scope unchanged): an imported stage only
    # once it was reopened here (a span that does not start at its import line);
    # not a dropped stage: its folder goes to pm/waste
    stages: list[core.model.Entry] = [
        e
        for e in entries
        if e.type == "stage"
        and e.status != "dropped"
        and (
            not core.model._imported(e)
            or any(lo != at[e.lines[0]] for lo, _ in spans[e.id])
        )
    ]
    present: list[tuple[str, str]] = []  # (id, ref) of refs that exist
    imp: list[tuple[str, str]] = []
    gone: list[tuple[str, str]] = []  # missing, not imported, not in waste
    for e in entries:
        own: str = core.model._stage_dir(e) if e.type == "stage" else ""
        for r in e.refs:
            if not git.reading._is_path(r) or r == own:  # own folder: the folder check
                continue
            if git.reading._outside(
                r
            ):  # absolute or ../: breaks in a clone, never checked
                out.append(
                    (
                        False,
                        G_OUTSIDE,
                        core.status._clip(f"{e.id} {r}", ledger.constants.TITLE_MAX),
                    )
                )
            elif git.files._there(repo / r):
                present.append((e.id, r))
            elif core.model._imported(e):
                imp.append((e.id, r))
            elif _waste(r):  # an older kit put reports there; the user empties it
                out.append(
                    (
                        False,
                        G_WASTE_GONE,
                        core.status._clip(f"{e.id} {r}", ledger.constants.TITLE_MAX),
                    )
                )
            else:
                gone.append((e.id, r))
    # a clone has no git-ignored files: such a missing ref is no damage; a
    # local pm/ is in no clone, so a missing ref there is (D-67)
    def local_pm(r: str) -> bool:
        return local and git.reading._under_pm(r)

    ign: set[str] = set() if skip else _ignored(
        repo, [r for _, r in gone if not local_pm(r)]
    )
    for i, r in gone:
        txt: str = core.status._clip(f"{i} {r}", ledger.constants.TITLE_MAX)
        if local_pm(r):
            out.append((True, G_REF, txt))
        elif r in ign or KIT_IGNORED_RE.match(posixpath.normpath(r)):
            out.append((False, G_IGNORED_GONE, txt))
        else:
            out.append((True, G_REF, txt))
    out += [
        (
            False,
            G_IGNORED,
            core.status._clip(f"{i} {r} (waste)", ledger.constants.TITLE_MAX),
        )
        for i, r in present
        if _waste(r)
    ]
    cand: list[tuple[str, str]] = [  # the kit's own ignored places: by design
        (i, r) for i, r in present
        if not _waste(r) and not KIT_IGNORED_RE.match(posixpath.normpath(r))
        and not local_pm(r)
        # local-only: the kit's own exclude block hides the rule files (DB-64)
        and not (local and posixpath.normpath(r) in RULE_FILES)
    ]
    if not skip and cand:
        ignored: set[str] = _ignored(repo, [r for _, r in cand])
        out += [
            (
                False,
                G_IGNORED,
                core.status._clip(f"{i} {r} (ignored)", ledger.constants.TITLE_MAX),
            )
            for i, r in cand
            if r in ignored
        ]
    if imp:
        n: int = len({i for i, _ in imp})
        out.append((False, G_IMPORTED, f"{len(imp)} refs of {n} imported entries "
                    f"missing, e.g. {imp[0][0]} {imp[0][1]}"))
    imported: list[core.model.Entry] = [
        e for e in entries if core.model._imported(e)
    ]
    lost: list[tuple[str, str]] = []  # DB-94: (id, source file) that is not here
    for e in imported:
        src: str = re.sub(r":\d[\d,-]*$", "", str(e.extra.get("source", "")))
        if (
            src
            and git.reading._is_path(src)
            and not git.reading._outside(src)
            and not git.files._there(repo / src)
        ):
            lost.append((e.id, src))
    if lost:  # history, not damage: one soft line, whatever the count
        out.append((False, G_SOURCES, f"{len(lost)} sources of {len(imported)} "
                    f"imported entries point at missing files, e.g. "
                    f"{lost[0][0]} {lost[0][1]}"))
    for st in stages:
        folder: str = core.model._stage_dir(st)
        if (repo / folder).is_dir():
            continue
        tracked: subprocess.CompletedProcess[bytes] | None = (
            None
            if skip or local
            else git.reading._git(repo, ["ls-files", "--", folder])
        )  # local: no clone lacks it, so missing is HARD (D-67)
        if tracked is not None and tracked.returncode == 0 and not tracked.stdout:
            # git keeps no empty folder: a clone of a stage with no files yet
            out.append((False, G_FOLDER_EMPTY, f"{st.id} {folder}"))
        else:
            out.append((True, G_FOLDER, f"{st.id} {folder}"))
    done: list[core.model.Entry] = [st for st in stages if st.status == "done"]
    if not skip and not local and (done or ledger_wide):
        committed, differs = _head_lines(repo, raw)
        if ledger_wide and differs is not None:
            out.append(
                (
                    True,
                    G_HEAD,
                    f"{ledger.constants.LEDGER_REL}:{differs} differs from HEAD: "
                    "lines were changed or removed, not only appended",
                )
            )
        for st in done:
            close: int | None = stage_ops.record._close_line(events, st.id)
            lines: int = sum(1 for k, _ in events if committed < k <= (close or 0))
            st_r: subprocess.CompletedProcess[bytes] | None = git.reading._git(
                repo,
                ["status", "--porcelain", "--untracked-files=all", "--",
                 core.model._stage_dir(st)],
            )
            files: int = (
                len(st_r.stdout.splitlines()) if st_r and st_r.returncode == 0 else 0
            )
            if lines or files:
                out.append((False, G_UNCOMMITTED, f"{st.id} {st.title}: {lines} "
                            f"ledger lines and {files} folder files not in HEAD"))
    # "late" = made after a close made in this ledger (a set to done) and before
    # the next open made in it (an add as open, or a reopen); this holds for
    # every stage. The import line of a stage imported closed (its span 0,
    # (add, add), kept for the record) is neither: it starts and ends no gap.
    opens: list[int] = sorted(
        lo for sp in spans.values() for lo, hi in sp if hi is None or lo < hi
    )
    loose: list[core.model.Entry] = [  # not from `entries`: these carry no stage
        e for e in state.values()
        if e.type != "stage" and not e.stage and not core.model._imported(e)
    ]
    # every stage of the ledger, also under `only` (stage-close pre-check,
    # doctor --stage): each entry gets one hint, the same line either way, and
    # `only` keeps just the hints that name it
    mine: list[tuple[int, int | None, core.model.Entry]] = sorted(
        (
            (lo, hi, st)
            for st in state.values() if st.type == "stage"  # imported too: the
            for lo, hi in spans[st.id]  # record's spans, no exception
        ),
        key=lambda x: -x[0],  # opened most recently first
    )
    seen: set[str] = set()
    for e in loose:  # made while stages were open: every one of them is named
        first: int = at[e.lines[0]]
        open_at: list[str] = list(dict.fromkeys(
            st.id for lo, hi, st in mine if lo < first and (hi is None or first < hi)
        ))
        if not open_at:
            continue
        seen.add(e.id)
        if only is None or only in open_at:
            out.append(
                (
                    False,
                    G_NOSTAGE,
                    core.status._clip(f"{e.id} ({', '.join(open_at)}) {e.title}"),
                )
            )
    by_close: list[tuple[int, int | None, core.model.Entry]] = (
        sorted(  # gaps: the stage
            (x for x in mine if x[1] is not None and x[0] < x[1]),  # closed last
            key=lambda x: -(x[1] or 0),  # before an entry, by a real close (above)
        )
    )
    for _, end, st in by_close:  # then the gaps
        after: int | None = next((k for k in opens if k > (end or 0)), None)
        for e in loose:
            first = at[e.lines[0]]
            if e.id in seen or first <= (end or 0) or (
                after is not None and first >= after
            ):
                continue
            seen.add(e.id)
            if only is None or st.id == only:
                out.append(
                    (
                        False,
                        G_LATE,
                        core.status._clip(f"{e.id} (after {st.id}) {e.title}"),
                    )
                )
    now: datetime = datetime.now().astimezone()
    for e in entries:
        if e.type != "task" or e.status != "running" or not e.started:
            continue
        try:
            then: datetime = datetime.fromisoformat(e.started).astimezone()
        except ValueError:
            continue
        if (now - then).total_seconds() > RUNNING_MAX_H * 3600:
            line: str = (
                f"{e.id} ({e.owner}, {core.status.age(e.started, now)}) {e.title}"
            )
            out.append((False, G_RUNNING, core.status._clip(line)))
    for e in entries:  # a title that still carries the old system's state
        if e.status in ("dropped", "superseded"):
            continue
        if core.model._imported(e) and STATUS_WORD_RE.match(e.title):
            out.append(
                (
                    False,
                    G_STATUS_WORD,
                    core.status._clip(f"{e.id} ({e.status}) {e.title}"),
                )
            )
        elif e.status == "done" and DONE_OPEN_RE.match(e.title):
            out.append((False, G_DONE_OPEN, core.status._clip(f"{e.id} {e.title}")))
    out += [(False, G_CLAIM_IGNORED, f"{sid} line {n}")  # DB-113 F1
            for n, sid in _ignored_claims(events) if only in (None, sid)]
    if ledger_wide:
        out += [(False, _g_stamps(), line) for line in core.config.rules_behind(repo)]
        hook: list[str] = git.commits.doctor_lines(repo)
        out += [(False, G_HOOK, line) for line in hook]
        rows: list[tuple[int, dict[str, object]]] = core.model._rows(raw)
        keys: set[str] = {
            core.model.line_key(ev)[: ledger.constants.ON_HEX]
            for _, ev in rows
            if ev.get("ev") == "add"
        }
        out += [(False, G_ON, f"{x} line {n}") for n, ev in rows
                for x, key in core.clashes._on(ev).items() if key not in keys]
        guessed: list[core.clashes.Guess] = []
        core.clashes._renumbered(rows, guessed)
        out += [
            (False, G_GUESS, x) for x in core.clashes._guess_lines(state, guessed)
        ]
        if ledger.constants.HALF_LINE_RE.search(raw):
            # the texts as written
            for e in core.model.fold(core.clashes._renumbered(rows)).values():
                texts: dict[str, object] = {**e.extra, **asdict(e)}
                out += [
                    (False, G_HALF, f"{e.id} {k}: rk set {e.id} {fix}")
                    for k, fix in HALF_FIX.items()
                    if core.model._has_half(texts.get(k, ""))
                ]
        out += [(False, G_COPY, x) for x in core.merge._left_files(repo, raw)]
        if vanished := core.merge._gone_lines(repo, raw):
            out.append(
                (
                    False,
                    G_GONE,
                    f"{len(vanished)} line{'s' * (len(vanished) != 1)} "
                    f"({core.store._ids_in(vanished)}), text: "
                    f"{core.store._wrote_file(repo, raw)}",
                )
            )
    if only is not None:
        for e in entries:
            if not (e.type == "decision" and e.stage == only and e.status == "done"
                    and e.owner != "user"):
                continue
            users: list[str] = [  # the user decisions it links (narrowed?)
                x for x in e.links
                if (d := state.get(x)) is not None and d.type == "decision"
                and d.owner == "user"
            ]
            by: str = f"{e.owner}; links {', '.join(users)}" if users else e.owner
            out.append(
                (False, G_DECISIONS, core.status._clip(f"{e.id} ({by}) {e.title}"))
            )
    return out, notes


def _print_findings(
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


def _doctor_start(a: argparse.Namespace) -> int:
    """Session start. The kit part, at most 3 lines (the hook cuts it at 3): kit
    line, then up to two rule files behind the kit; with more than two, one and
    '+N more'. A local or broken pm/config.json takes line 2, leaving one line
    (D-71). Then the claim lines (`_claim_lines`) and, unless the repo is in light
    mode, the `spec: ` lines (`_spec_lines`)."""
    print(f"kit {core.model.kit_version()}")
    try:
        repo: Path = ledger.inputs._repo(a)
        behind: list[str] = core.config.rules_behind(repo)
    except (core.model.LedgerError, OSError):
        return 0
    room: int = 2
    try:
        if core.config.read_config(repo)["pm"] == "local":
            print("pm: local only")
            room = 1
    except core.model.LedgerError:
        print(_G_CONFIG)
        room = 1
    shown: list[str] = behind[:room] if len(behind) <= room else behind[:room - 1]
    for line in shown:
        print(f"{line}: run {_sync_hint()}")
    if len(shown) < len(behind):
        print(f"+{len(behind) - len(shown)} more: rk doctor")
    try:  # after the kit part; the hook passes every `spec: ` line (D1)
        state: dict[str, core.model.Entry] = core.store.load(repo)
    except (core.model.LedgerError, OSError):
        return 0
    light: bool = (
        core.config.core_values(repo)["mode"] == "light"
    )  # its AGENTS.md has no 3.3
    for line in _claim_lines(state, core.model.session_id()) + (
        [] if light else _spec_lines(state)
    ):
        print(line)
    return 0


def _claim_lines(state: dict[str, core.model.Entry], sess: str) -> list[str]:
    """R4: the stage this session claims, or none, then each open stage another
    session claims with its take-over command, and each one rk stage-unclaim
    freed with its reason (D-214); [] when no stage is open and without a
    session id (it can claim nothing)."""
    if not sess or not any(
        x.type == "stage" and x.status == "open" for x in state.values()
    ):
        return []
    mine: core.model.Entry | None = core.model._claimed(state, sess)
    out: list[str] = [
        f"stage: {mine.id} {core.model._stage_dir(mine)} (claimed by this session)"
        if mine is not None else "stage: none claimed by this session"
    ]
    for st in sorted(state.values(), key=lambda x: x.lines[0]):
        if st.claim and st.claim != sess:
            out.append(
                f"{st.id} claimed by {core.model.sid_token(st.claim)}; take over: rk "
                f"stage-claim {st.id}"
            )
        elif st.unclaimed:
            why: str = core.model._cut(str(st.extra.get("reason") or "-"))
            out.append(
                f"{st.id} unclaimed by {core.model.sid_token(st.unclaimed)}: {why}; "
                f"take it: rk stage-claim {st.id}"
            )
    return out


def _spec_lines(state: dict[str, core.model.Entry]) -> list[str]:
    """One line per open stage with an NN title and no done user decision
    labelled `<stage code>/SPEC` (design-debt-batch I1, I2), in ledger order.
    A superseded holder counts when its chain of replacements ends in a done
    user decision (DB-67); its own owner does not matter."""

    def held(e: core.model.Entry) -> bool:
        seen: set[str] = set()
        while e.status == "superseded" and e.id not in seen:  # a cycle: False
            seen.add(e.id)
            nxt: core.model.Entry | None = state.get(
                str(e.extra.get("superseded_by"))
            )
            if nxt is None:
                return False
            e = nxt
        return e.status == "done" and e.owner == "user"

    labels: set[object] = {
        e.extra.get("legacy_id")
        for e in state.values()
        if e.type == "decision" and held(e)
    }
    out: list[str] = []
    for st in sorted(state.values(), key=lambda x: x.lines[0]):
        if (
            st.type != "stage"
            or st.status != "open"
            or not ledger.constants.STAGE_RE.match(st.title)
        ):
            continue
        code: str = st.title.split("-", 1)[0]
        if f"{code}/SPEC" not in labels:
            out.append(
                f"spec: {st.id} {st.title} has no user decision labelled "
                f"{code}/SPEC (AGENTS.md 3.3)"
            )
    return out


def _cmd_doctor(a: argparse.Namespace) -> int:
    if a.start:
        return _doctor_start(a)
    repo: Path = ledger.inputs._repo(a)
    cfg: list[Finding] = []  # broken config: listed first, checked as tracked
    local: bool = False
    try:
        local = core.config.read_config(repo)["pm"] == "local"
    except core.model.LedgerError as e:
        cfg = [
            (True, _G_CONFIG, str(e).removeprefix(f"{ledger.constants.CONFIG_REL}: "))
        ]
    try:
        events: list[tuple[int, dict[str, object]]] = core.store.read_events(repo)
        state: dict[str, core.model.Entry] = core.model.fold(events)
    except core.model.LedgerError as e:
        found: list[Finding] = [*cfg, (True, G_PARSE, str(e))]
        return 1 if _print_findings(found, [_LOCAL_NOTICE] * local, "doctor") else 0
    only: str | None = (
        core.model.resolve(state, a.stage, stage=True) if a.stage else None
    )
    raw: bytes = (
        repo / ledger.constants.LEDGER_REL
    ).read_bytes()  # after a repair (`mended`)
    found, notes = _findings(repo, raw, events, state, only, True, local)
    what: str = f"doctor {only or ''}".strip()
    return (
        1
        if _print_findings(
            cfg + found, notes, what, ledger.inputs._nonneg(a.limit, "--limit")
        )
        else 0
    )


def _sync_hint() -> str:
    """What the doctor tells the user to run for a rule file behind the kit
    (DB-227): the /rk-sync skill under Claude Code, else the plain command."""
    return "/rk-sync" if core.model._detected() == "claude-code" else "rk sync"


def _g_stamps() -> str:
    return f"rule file behind the kit (run {_sync_hint()})"
