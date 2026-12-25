"""The way from the decisions of one stage to the proof: which work each decision
led to, its commits and checks (D-637).

The only part of the story that asks git.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, story

# ---- thread: from the decisions of a stage to the proof (D-637) ---------------------


class _Reasons:
    """Finds the reason of a piece of work, as `git.trail.gaps` counts one."""

    def __init__(self, state: core.model.State, events: bool) -> None:
        """`events`: rk's own events exist here (`own_event`)."""
        self.state: core.model.State = state
        self.rank: dict[str, int] = {i: k for k, i in enumerate(state)}
        self.named: dict[str, str] = {}  # work -> the decision that says it follows
        self.linked: dict[str, str] = {}  # work -> the debt or event that links it
        self.other: set[str] = {
            e.id for e in state.values() if e.type == "debt"
            or (e.type == "event" and events and e.status != "dropped")
        }
        for e in state.values():
            if e.type == "decision":
                for i in core.model.then_ids(e):
                    self.named.setdefault(i, e.id)
            elif e.id in self.other:
                for i in e.links:
                    self.linked.setdefault(i, e.id)

    def _links(self, i: str) -> list[str]:
        """The entries that `i` links, in ledger order."""
        links: list[str] = [x for x in self.state[i].links if x in self.rank]
        return sorted(links, key=lambda x: self.rank[x])

    def _own(self, i: str) -> str:
        """The reason that `i` has itself, "" for none: a decision that names it or that
        it links, else a debt or an event at either end of a link."""
        mine: list[str] = self._links(i)
        return (
            self.named.get(i)
            or next((x for x in mine if self.state[x].type == "decision"), "")
            or next((x for x in mine if x in self.other), "")
            or self.linked.get(i, "")
        )

    def of(self, eid: str) -> tuple[str, str]:
        """(the reason of `eid`, the linked task it comes through or ""): its own, else
        that of a task it links; ("", "") for none."""
        seen: set[str] = set()
        todo: list[tuple[str, str]] = [(eid, "")]
        for i, via in todo:  # grows while it is walked: the nearest reason first
            if i in seen:
                continue
            seen.add(i)
            if own := self._own(i):
                return own, via
            todo += [
                (x, via or x) for x in self._links(i) if self.state[x].type == "task"]
        return "", ""


class _Commits:
    """The commits of each piece of work, as git has them now."""

    def __init__(self, repo: Path, state: core.model.State, base: str) -> None:
        """Asks git; `base`: the base branch, where work belongs in the end."""
        self.base: str = base
        # None: git gave no answer
        self.places: dict[str, tuple[git.commits.Raw, set[str]]] | None = (
            git.commits.places(repo))
        self.full: dict[str, list[str]] = {}  # the hashes in it by their first four
        for h in self.places or {}:
            self.full.setdefault(h[:4], []).append(h)
        self.naming: dict[str, list[str]] = {}  # task -> commits that name it
        for c in reversed(git.commits.commits(repo, state, older=True)):  # oldest first
            for i in c.tasks:
                self.naming.setdefault(i, []).append(c.hash)

    def of(self, w: core.model.Entry) -> list[story.shapes.Commit]:
        """Those that name `w`, then the recorded ones git has elsewhere. One that is
        in no branch any more only when there is no other: a rebase replaced it."""
        have: list[str] = self.naming.get(w.id, [])
        more: list[story.shapes.Commit] = [
            self._marked(h, w.id) for h in w.commits
            if not any(x.startswith(h) for x in have)
        ]
        return [self._marked(h, w.id) for h in have] + [
            c for c in more if c["date"] or not have]

    def _marked(self, h: str, eid: str) -> story.shapes.Commit:
        """Commit `h` of entry `eid`, with a mark unless it is on the base branch or
        on the entry's own one."""
        if self.places is None:
            return _commit(h)
        at: str = next((x for x in self.full.get(h[:4], []) if x.startswith(h)), "")
        if not at:
            return _commit(h, mark="not in git now")
        c, on = self.places[at]
        off: str = "" if on & {"", eid} else f"not on {self.base}"
        return _commit(c.short, c.date, c.subject, off)


def _commit(
    short: str, date: str = "", subject: str = "", mark: str = ""
) -> story.shapes.Commit:
    """A commit in a thread; `mark` says what is odd about where it is."""
    return {"short": short, "date": date, "subject": subject, "mark": mark}


def thread(con: sqlite3.Connection, repo: Path, sid: str) -> story.shapes.Thread:
    """The way from the decisions of stage `sid` to the work, its commits and how we
    know it worked; `sid` "": what stands outside a stage. Asks git. KeyError for an
    id that is no stage."""
    state: core.model.State = story.data.entries(con)
    if sid and (sid not in state or state[sid].type != "stage"):
        raise KeyError(sid)
    lacks: git.trail.Gaps = git.trail.gaps(repo, state, True, sid)
    events: bool = not core.model.own_event(repo)
    part: _Part = _part(state, sid)
    under: dict[str, list[story.shapes.Work]] = _by_reason(
        state, part, _Commits(repo, state, lacks["base"]), _Reasons(state, events))
    # outside a stage commits are asked for their task from the hook on, as rk trail
    judged: git.trail.Gaps = lacks if sid else git.trail.gaps(repo, state)
    bare: set[str] = {x["id"] for x in lacks["no_reason"]}
    return {
        "stage": sid, "why": judged["why"],  # why no commits were judged, or ""
        "origin": _origin(state, sid),
        "rows": [_row(state, i, under[i], bare) for i in (*state, "") if i in under],
        "silent": [
            story.data.ref(e) for e in part.decided if e.id not in under
            and e.status != "dropped"],
        "rest": _rest(part, under, events),
        "commits": [] if sid else [
            _commit(c["short"], c["date"], c["subject"]) for c in judged["gaps"]],
    }


# ---- the steps of a thread ----------------------------------------------------------


class _Part(NamedTuple):
    """The entries that the thread of one stage is about."""

    mine: list[core.model.Entry]  # all that stand in the stage
    decided: list[core.model.Entry]  # its decisions
    work: dict[str, None]  # the ids of its tasks and of what follows from its decisions


def _part(state: core.model.State, sid: str) -> _Part:
    """What belongs to stage `sid`, in ledger order; `sid` "": what is in no stage."""
    mine: list[core.model.Entry] = [
        e for e in state.values() if e.stage == sid and e.type != "stage"]
    decided: list[core.model.Entry] = [e for e in mine if e.type == "decision"]
    return _Part(mine, decided, dict.fromkeys([
        *(e.id for e in mine if e.type == "task"),
        # what follows from a decision stands here too when it is in another stage
        *(i for d in decided for i in core.model.then_ids(d) if i in state),
    ]))


def _by_reason(
    state: core.model.State, part: _Part, commits: _Commits, reasons: _Reasons
) -> dict[str, list[story.shapes.Work]]:
    """The work of `part` by its reason, "" for none; a decision of the stage that says
    what follows is there without work too."""
    under: dict[str, list[story.shapes.Work]] = {
        e.id: [] for e in part.decided if e.extra.get("then")}
    for i in part.work:
        because, via = reasons.of(i)
        under.setdefault(because, []).append(
            _work_row(state, state[i], commits.of(state[i]), via))
    return under


def _origin(state: core.model.State, sid: str) -> list[story.shapes.Origin]:
    """The entries that stage `sid` was opened from; none outside a stage."""
    said: str = str(state[sid].extra.get("why_from", "")) if sid else ""
    return [
        {**story.data.ref(state[i]), "by": state[i].owner}
        for i in said.split(", ") if i in state
    ]


def _rest(
    part: _Part, under: dict[str, list[story.shapes.Work]], events: bool
) -> list[story.shapes.Finished]:
    """What is finished in the stage and in no row, as a debt repaired on the way."""
    return [
        {**story.data.ref(e), "type": e.type} for e in part.mine
        if story.overview.is_finished(e, events) and e.id not in under
        and e.id not in part.work
    ]


def _work_row(
    state: core.model.State, w: core.model.Entry, commits: list[story.shapes.Commit],
    via: str,
) -> story.shapes.Work:
    """A piece of work under its reason, which it may have `via` another task."""
    return {
        **story.data.ref(w), "status": core.status.shown_status(state, w),
        "by": w.owner,
        "commits": commits, "files": len({x["path"] for x in w.files}),
        "proof": core.status.proof(w), "via": via,
    }


def _row(
    state: core.model.State, did: str, work: list[story.shapes.Work], bare: set[str]
) -> story.shapes.Row:
    """One row of a thread: the reason `did` ("": none), what became of it, its work
    and what is missing. `bare`: the tasks without a reason."""
    reason: story.shapes.Reason = {}
    said: story.shapes.Outcome = {"because": "", "then": "", "state": ""}
    if did:
        d: core.model.Entry = state[did]
        reason = {**story.data.ref(d), "type": d.type, "by": d.owner, "stage": d.stage}
        if d.type == "decision":
            said = _became(state, d)
        elif d.type != "event":
            said["state"] = core.status.shown_status(state, d)
    gaps: list[str] = [x for x in ("to do", "partly dropped") if x == said["state"]]
    if any(
        w["proof"] == ledger.constants.NOT_CHECKED and state[w["id"]].type == "task"
        for w in work
    ):
        gaps.append("not checked")
    if not did and any(w["id"] in bare for w in work):
        gaps.append("no reason")
    return {"decision": reason, **said, "work": work, "gaps": gaps}


def _became(state: core.model.State, d: core.model.Entry) -> story.shapes.Outcome:
    """Why decision `d` was made, what followed in words (work has its own lines), and
    where it stands."""
    then: str = str(d.extra.get("then", ""))
    now: str = d.status
    if now == "done":
        now = core.status.decision_state(state, d)
    return {
        "because": str(d.extra.get("because") or ledger.constants.NOT_RECORDED),
        "then": "" if core.model.then_ids(d) else then.partition(":")[2].strip(),
        "state": story.data.replacement(d) if now == "superseded" else now,
    }
