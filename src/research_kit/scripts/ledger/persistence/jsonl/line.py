"""How a change is written as one line, with its sum, and read again."""

from __future__ import annotations

import hashlib
import json

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core


# ---- the lines of a ledger ----------------------------------------------------------
def numbered_lines(raw: bytes) -> list[core.change.Line]:
    """(line number, line) of each line, as they stand in the file. The same line a
    second time does not count: git can write one twice (a merge pull, then a rebase
    pull with lines not committed, D-654). Accepted loss: a change that an older kit
    wrote twice within one second, with another one between, counts once (`_date`
    sees to it that this kit writes no such line)."""
    out: list[core.change.Line] = []
    seen: set[bytes] = set()
    raw = raw.removeprefix(b"\xef\xbb\xbf")  # an editor's BOM (bughunt L4)
    for n, bline in enumerate(raw.split(b"\n"), 1):
        bline = bline.strip()
        if not bline or bline in seen:
            continue
        seen.add(bline)
        try:
            obj: object = json.loads(bline.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ledger.errors.bad_line(n, "not a JSON line") from None
        if not isinstance(obj, dict):
            raise ledger.errors.bad_line(n, "not a JSON object")
        out.append((n, obj))
    return out


def has_half(val: object) -> bool:
    """Whether a text in `val` holds a half character, which is no valid UTF-8."""
    text: str = json.dumps(val, ensure_ascii=False)
    return ledger.constants.HALF_RE.search(text) is not None


def refuse_half(ev: core.change.Event) -> None:
    """Refuses a new line `ev` with a half character in one of its texts."""
    f: object = ev["f"]
    assert isinstance(f, dict)
    for key, val in f.items():
        if has_half(val):
            raise ledger.errors.LedgerError(
                f"the {key} of {ev['id']} holds a character that is not valid UTF-8 "
                "(a cut emoji, or a byte of another encoding): nothing was written; "
                "type that text again and repeat the command"
            )


def readable(raw: bytes, events: list[core.change.Line]) -> list[core.change.Line]:
    """`events` of the ledger `raw` with a ? for each half character, which an older
    kit took. Only after `renumbered`: a line_key is made of the text as written."""
    if not ledger.constants.HALF_LINE_RE.search(raw):
        return events
    lines: list[bytes] = raw.split(b"\n")
    out: list[core.change.Line] = []
    for n, ev in events:
        if ledger.constants.HALF_LINE_RE.search(lines[n - 1]) and has_half(ev):
            ev = json.loads(
                ledger.constants.HALF_RE.sub("?", json.dumps(ev, ensure_ascii=False))
            )
        out.append((n, ev))
    return out

IDS: bytes = b', "ids": {'
SUM: bytes = b', "sum": "'
SUM_LEN: int = len(SUM) + 8 + 2  # the digits, then `"}`


def without_ids(line: bytes) -> bytes:
    """An old line as the old rk wrote it, letter for letter; a line whose last field is
    not `ids` was written since and stays as it is."""
    at: int = line.rfind(IDS)
    if at < 0 or line.find(b"}", at) != len(line) - 2:
        return line
    return line[:at] + b"}"


def _digest(before: bytes) -> bytes:
    """The sum over all of a line that stands before its `sum`."""
    return hashlib.sha256(before).hexdigest()[:8].encode("ascii")


def summed(ev: core.change.Event) -> bytes:
    """The new line `ev` as it is written, without its line end: `sum` last."""
    plain: core.change.Event = {k: v for k, v in ev.items() if k != "sum"}
    text: bytes = json.dumps(plain).encode("ascii")
    return text[:-1] + SUM + _digest(text[:-1]) + b'"}'


def sum_fits(line: bytes) -> bool | None:
    """Whether the `sum` of `line` fits (False: somebody changed it); None for a line
    without one, as every old line is."""
    if line[-SUM_LEN:-SUM_LEN + len(SUM)] != SUM or not line.endswith(b'"}'):
        return None
    return line[-10:-2] == _digest(line[:-SUM_LEN])


def sum_of(line: bytes) -> str:
    """What `seen` in a later line calls `line` (D-816): its `sum`, also when somebody
    changed the line since; for an old one, the sum over all of it."""
    old: bool = sum_fits(line) is None
    return (_digest(line[:-1]) if old else line[-10:-2]).decode("ascii", "replace")
