"""Which reason a task has, and which decisions follow each other.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types


# ---- the reason of a task -----------------------------------------------------------
class Reasons:
    """Finds the reason of a piece of work: a decision, a debt or an event of rk that
    was not dropped."""

    def __init__(self, state: core.entry.State, events: dict[str, bool]) -> None:
        """`events`: rk's events and whether they stand (`git.commits.rk_events`)."""
        self.state: core.entry.State = state
        self.rank: dict[str, int] = {i: k for k, i in enumerate(state)}
        self.stands: set[str] = {
            e.id for e in state.values() if events.get(e.id)
            or (e.type in ("decision", "debt") and e.status != "dropped")
        }
        self.named: dict[str, str] = {}  # work -> the decision that says it follows
        self.linked: dict[str, str] = {}  # work -> the debt or event that links it
        for e in state.values():
            if e.id not in self.stands:
                continue
            if e.type == "decision":  # its links do not say that it follows
                for i in entry_types.status.then_ids(e):
                    self.named.setdefault(i, e.id)
            else:
                for i in e.links:
                    self.linked.setdefault(i, e.id)

    def _links(self, i: str) -> list[str]:
        """The entries that `i` links, in ledger order."""
        links: list[str] = [x for x in self.state[i].links if x in self.rank]
        return sorted(links, key=lambda x: self.rank[x])

    def _own(self, i: str) -> str:
        """The reason that `i` has itself, "" for none: a decision that names it or that
        it links, else a debt or an event at either end of a link."""
        mine: list[str] = [x for x in self._links(i) if x in self.stands]
        return (
            self.named.get(i)
            or next((x for x in mine if self.state[x].type == "decision"), "")
            or next(iter(mine), "")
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


# ---- in words -----------------------------------------------------------------------
def chain_of(ents: core.entry.State, root: str) -> list[str]:
    """The supersede chain through `root`, oldest first: [D-1, D-3, D-8]."""
    out: list[str] = [root]
    for field, at in (("supersedes", 0), ("superseded_by", -1)):
        cur: object = ents[root].extra.get(field)
        while isinstance(cur, str) and cur in ents and cur not in out:
            out = [cur, *out] if at == 0 else [*out, cur]
            cur = ents[cur].extra.get(field)
    return out
