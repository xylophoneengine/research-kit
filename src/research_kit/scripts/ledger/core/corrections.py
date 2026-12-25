"""The list of the user's corrections, which every session starts with (D-749).

A correction is a decision of the user, pinned with one more field: its title is the
rule, its desc the plain way to do it, its `because` the user's own words. The list is
short on purpose: it is printed whole, and a long one is not read.
"""

from __future__ import annotations

from research_kit.scripts.ledger import core

FIELD: str = "corrections_list"  # true beside `pin`; rk show prints it by this name
ENTRY_MAX: int = 350  # characters of the three parts of one correction together
LIST_MAX: int = 1500  # characters of the printed list: three long or five short ones
HEAD: str = (
    "[rk corrections] what the user corrected in the way agents work here; it holds in "
    "every session"
)


def listed(e: core.model.Entry) -> bool:
    """Whether `e` stands on the list: marked, still pinned and in force. An rk that
    does not know the mark takes an entry off by its unpin alone."""
    return (
        (e.type, e.status) == ("decision", "done")
        and e.extra.get("pin") is True
        and e.extra.get(FIELD) is True
    )


def entries(state: core.model.State) -> list[core.model.Entry]:
    """The corrections on the list, the newest first."""
    return sorted(
        filter(listed, state.values()), key=lambda e: -core.model.num(e.id)
    )


def _parts(e: core.model.Entry) -> tuple[str, str, str]:
    """The rule, the plain way and the user's words, each on one line."""
    rule, way, words = (
        " ".join(x.split()) for x in (e.title, e.desc, str(e.extra.get("because", "")))
    )
    return rule, way, words


def _lines(e: core.model.Entry) -> str:
    """One correction as the list prints it, uncut."""
    rule, way, words = _parts(e)
    return (
        f"- {e.id}: {rule.rstrip('.')}. {way}\n"
        f"  user, {e.created[:10]}: \"{words.strip(chr(34))}\""
    )


def text(some: list[core.model.Entry]) -> str:
    """The list with these corrections, whole."""
    return "\n".join([HEAD, *map(_lines, some)])


def block(state: core.model.State, room: int | None = None) -> str:
    """The list for the start of a session, '' when it is empty or `room` (characters;
    None: no limit but its own) is too small. A correction is never cut: one that has no
    place (`rk set` made it longer, or two computers added one each) is named in a last
    line, beyond LIST_MAX."""
    most: int = LIST_MAX if room is None else min(room, LIST_MAX)
    fit: list[core.model.Entry] = []
    out: list[str] = []
    for e in entries(state):
        if len(text([*fit, e])) <= most:
            fit.append(e)
        else:
            out.append(e.id)
    more: str = f"\nno room for {', '.join(out)}: rk show <ID>" if out else ""
    whole: str = text(fit) + more
    if not (fit or out) or (room is not None and len(whole) > room):
        return ""
    return whole


def unfit(e: core.model.Entry) -> str:
    """Why `e` cannot go on the list, '' when it can."""
    size: int = sum(map(len, _parts(e)))
    _, way, words = _parts(e)
    if e.type != "decision":
        return (
            f"{e.id} is {core.model.with_article(e.type)}: only a decision of the user "
            "goes on the list of corrections"
        )
    if e.status != "done":
        return f"{e.id} is {e.status}, not in force"
    if e.owner != "user":
        return f"{e.id} is a decision of {e.owner}, not of the user"
    if not way:
        return f'{e.id} lacks the plain way to do it: rk set {e.id} --desc "<text>"'
    if not words:
        return f'{e.id} lacks the user\'s own words: rk set {e.id} --because "<text>"'
    if size > ENTRY_MAX:
        return (
            f"{e.id} has {size} characters in title, desc and because together, "
            f"{ENTRY_MAX} at most"
        )
    return ""
