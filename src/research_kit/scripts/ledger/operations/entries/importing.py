"""rk import: history that was written elsewhere becomes imported entries.

A part of the ledger store: __init__.py lists all of them.

A `Row` is a line that asks for an entry, a `Batch` all lines of one call. Every row is
checked by the code of rk add, and one bad line refuses them all, so that the reader
gets every error at once.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import arguments, core, persistence, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import entries
from research_kit.scripts.ledger.persistence import jsonl, sqlite

STR_KEYS: tuple[str, ...] = (
    "type", "title", "source", "owner", "stage", "note", "status", "legacy_id", "label",
    "date", "key",
)
LIST_KEYS: tuple[str, ...] = ("link", "ref")
DESCRIPTION: str = """\
Import history as imported entries, all or nothing: every row of every FILE is
checked first; one bad row and nothing is written. Errors print as
FILE:LINE: message. Each FILE is JSON Lines: one JSON object per line, blank
lines skipped. Several FILEs are one batch, read in the order given: a stage
row in an earlier file can be named by "stage" in a later one (--dry-run too).
"stage" takes a stage id, title or code, never @KEY; the stage row must come
before the row that names it in the batch (earlier in the same file, or in a
file given earlier), a stage row further down fails with "no stage".
"""
EPILOG: str = """\
row keys (required: type, title, source; every value a string, link and ref a
list of strings):
  type       entry type: task, decision, stage, ... or a type declared in
             pm/kinds/
  title      one line, at most 160 characters
  source     where the row came from, e.g. "pm/living/TASKS.md:44"
  status     open (default; a decision: done), running, done, dropped,
             superseded or shelved (known, not planned now)
  owner      name, required (who did or decided it; no default)
  stage      a stage id, the exact title of one stage, its code (03b) or
             its label; default: no stage. A done (closed) stage refuses
             only a task or stage row that is open or running (such a row
             fails the whole batch); every other row may name it
             (backfill)
  note       free text; required for a done or dropped row, a decision
             without a status included (it is done): why it ended. The
             same two rules hold for rk add --imported
  legacy_id  the row's id in the old system; it is the entry's label
  label      same as legacy_id (give one of them): letters, digits, _ . - /,
             at most 40 characters; not checked for uniqueness
  date       YYYY-MM-DD, the original date (becomes the entry's created)
  link       entry ids or labels; "@KEY" names the row with that key in this
             batch (it may come later in the batch)
  ref        paths
  key        name for "@KEY" links: letters, digits, _ . - only; unique in
             the batch; not stored in the entry

A row already imported (same source and legacy_id, or same source and title
when it has no legacy_id), in the ledger or earlier in the batch, is refused.
Example FILE, one row per line (the task links the fetch by its key):
  {"type": "stage", "title": "01-pilot", "source": "A.md:3", "status": "done", "owner": "ann", "note": "ok"}
  {"type": "task", "title": "port", "source": "A.md:5", "owner": "ann", "link": ["@s20"]}
  {"type": "fetch", "title": "smith2020", "source": "A.md:9", "owner": "ann", "key": "s20"}
"""  # noqa: E501 (example rows stay one per line)


# ---- one row ------------------------------------------------------------------------


@dataclass
class Row:
    """A line that asks for an entry, and what the ledger gives it."""

    where: str  # FILE:LINE
    key: str | None  # its name for the "@KEY" links of this batch
    new: arguments.request.NewEntry
    id: str = ""
    fields: dict[str, object] = field(default_factory=dict)  # also in its event


def _row(where: str, line: bytes) -> Row:
    """The row in `line`; refuses a wrong value, an unknown status and a bad key."""
    values: dict[str, object] = _parse(line)
    text: dict[str, str] = _texts(values)
    lists: dict[str, list[str]] = _lists(values)
    status: str | None = text.get("status")
    if status is not None and status not in ledger.constants.STATUSES:
        raise ledger.errors.LedgerError(
            f"status '{status}': one of {', '.join(ledger.constants.STATUSES)}"
        )
    key: str | None = text.get("key")
    if key is not None:
        entry_types.naming.valid_name(key, "key")
    return Row(where, key, arguments.request.NewEntry(
        type=text["type"],
        title=text["title"],
        owner=text.get("owner"),
        stage=text.get("stage"),
        note=text.get("note", ""),
        link=lists["link"],
        ref=lists["ref"],
        status=status,
        imported=True,
        source=text["source"],
        legacy_id=_legacy_id(text),
        date=text.get("date"),
    ))


def _parse(line: bytes) -> dict[str, object]:
    """The keys and values in `line`; refuses what is no row."""
    try:
        row: object = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ledger.errors.LedgerError("not a JSON line") from None
    if not isinstance(row, dict):
        raise ledger.errors.LedgerError("not a JSON object")
    unknown: list[str] = [k for k in row if k not in STR_KEYS + LIST_KEYS]
    if unknown:
        raise ledger.errors.LedgerError(f"unknown key {', '.join(map(repr, unknown))}")
    for key in ("type", "title", "source"):
        if key not in row:
            raise ledger.errors.LedgerError(f"missing key {key!r}")
    return row


def _texts(values: dict[str, object]) -> dict[str, str]:
    """The values of STR_KEYS that were given; refuses one that is no string."""
    out: dict[str, str] = {}
    for key in STR_KEYS:
        val: object = values.get(key, "")
        if not isinstance(val, str):
            raise ledger.errors.LedgerError(f"{key} must be a string")
        if key in values:
            out[key] = val
    return out


def _lists(values: dict[str, object]) -> dict[str, list[str]]:
    """The values of LIST_KEYS, [] for one not given; refuses other types."""
    out: dict[str, list[str]] = {}
    for key in LIST_KEYS:
        val: object = values.get(key, [])
        if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
            raise ledger.errors.LedgerError(f"{key} must be a list of strings")
        out[key] = val
    return out


def _legacy_id(text: dict[str, str]) -> str | None:
    """The row's id in the old system, under either of its two names."""
    if "label" not in text:
        return text.get("legacy_id")
    if "legacy_id" in text:
        raise ledger.errors.LedgerError("give label or legacy_id, not both")
    return arguments.checks.valid_label(text["label"], "label")


def _links(state: core.entry.State, links: list[str]) -> list[str]:
    """The ids of the entries that `links` name. An "@KEY" stays: its row may come
    later, and has no number before that."""
    ids: list[str] = []
    for x in links:
        ids += [x] if x.startswith("@") else arguments.checks.real_links(state, [x])
    return list(dict.fromkeys(ids))


def _same(source: object, legacy: object, title: object) -> tuple[str, str, str]:
    """Two rows with the same of this are one and the same entry."""
    return str(source), "id" if legacy else "title", str(legacy or title)


# ---- all rows of a call -------------------------------------------------------------


class Batch:
    """The rows of one call: read from the files, checked, turned into events."""

    def __init__(self, repo: Path, who: str, files: list[str]) -> None:
        """Reads all files; `who` is the name the events are logged under."""
        self.who: str = who
        self.types: dict[str, str] = project.config.known_types(repo)
        self.own: str = project.config.own_event(repo)
        self.lines: list[tuple[str, bytes]] = []  # (FILE:LINE, its text)
        self.errors: list[tuple[int, str]] = []  # (index of the line, message)
        self.made: dict[int, Row] = {}  # index of the line: its row, once accepted
        self.keys: dict[str, str] = {}  # key of a row, also a refused one: FILE:LINE
        self.seen: dict[tuple[str, str, str], str] = {}  # _same of an entry: its id
        for file in files:
            self._read(file)

    def _read(self, file: str) -> None:
        """Adds the lines of `file`; one without rows is an error of the batch."""
        try:
            raw: bytes = Path(file).read_bytes().removeprefix(b"\xef\xbb\xbf")  # BOM
        except OSError as e:
            raise ledger.errors.LedgerError(f"{file}: {e.strerror}") from None
        lines: list[tuple[str, bytes]] = [
            (f"{file}:{n}", b) for n, b in enumerate(raw.split(b"\n"), 1) if b.strip()
        ]
        if not lines:
            self.errors.append((len(self.lines), f"{file}: no rows"))
        self.lines += lines

    def events(self, state: core.entry.State) -> list[core.change.Event]:
        """The events that add all rows to `state`, which itself stays as it is;
        refuses the batch when `errors` has any."""
        now: core.entry.Folding = sqlite.book.layer(state)
        self.seen = {
            _same(e.extra.get("source"), e.extra.get("legacy_id"), e.title): e.id
            for e in now.values()
            if e.extra.get("imported")
        }
        events: list[core.change.Event] = []
        for i, (where, line) in enumerate(self.lines):
            try:
                row: Row = _row(where, line)
                event: core.change.Event = self._add(row, now)
                # the next row sees this one, and gets the next number
                entry_types.fold.fold([(i + 1, event)], now)
            except ledger.errors.LedgerError as e:
                self.errors.append((i, f"{where}: {e}"))
                continue
            self.made[i] = row
            events.append(event)
        self._link_keys()
        if self.errors:
            raise ledger.errors.LedgerError("import refused")
        return events

    def _add(self, row: Row, state: core.entry.State) -> core.change.Event:
        """The event that adds `row`, which gets its id and fields. Refuses a key that
        another row has, what rk add refuses, and an entry that is there already."""
        if row.key is not None:
            if row.key in self.keys:
                raise ledger.errors.LedgerError(
                    f"duplicate key '{row.key}' (first at {self.keys[row.key]})"
                )
            self.keys[row.key] = row.where
        new, kind = entries.add.check(row.new, self.types, self.own)
        row.new = replace(new, link=_links(state, new.link))
        row.id, row.fields = entries.add.build(
            replace(new, link=[]), kind, state, self.types[new.type]
        )
        row.fields["links"] = row.new.link  # rk add would not know an "@KEY"
        same: tuple[str, str, str] = _same(new.source, new.legacy_id, new.title)
        if same in self.seen:
            raise ledger.errors.LedgerError(f"already imported as {self.seen[same]}")
        self.seen[same] = row.id
        event: core.change.Event = project.session.make_event(
            self.who, "add", row.id, row.fields
        )
        jsonl.line.refuse_half(event)  # here too: the message then names the row
        return event

    def _link_keys(self) -> None:
        """Every link "@KEY" becomes the id of its row, now that every row has one;
        a key that no row has is an error."""
        ids: dict[str, str] = {
            f"@{row.key}": row.id for row in self.made.values() if row.key is not None
        }
        for i, row in self.made.items():
            self.errors += [
                (i, f"{row.where}: link {x}: no row with that key")
                for x in row.new.link
                if x.startswith("@") and x[1:] not in self.keys
            ]
            row.new.link = list(dict.fromkeys(ids.get(x, x) for x in row.new.link))
            row.fields["links"] = row.new.link

    def titles(self) -> list[str]:
        """One line per entry."""
        return [f"{r.id} {r.new.status} {r.new.title}" for r in self.made.values()]

    def summary(self, dry_run: bool) -> list[str]:
        """One line per type, with the count of each status and the ids; the total."""
        out: list[str] = []
        by_type: dict[str, list[Row]] = {}
        for row in self.made.values():
            by_type.setdefault(row.new.type, []).append(row)
        for typ, rows in by_type.items():
            count: Counter[str | None] = Counter(row.new.status for row in rows)
            said: str = ", ".join(
                f"{s} {count[s]}" for s in ledger.constants.STATUSES if count[s]
            )
            out.append(f"{typ}: {len(rows)} ({said}) {rows[0].id}..{rows[-1].id}")
        done: str = (
            "would be imported (dry run, nothing written)" if dry_run else "imported"
        )
        return [*out, f"total {len(self.made)} {done}"]


# ---- rk import ----------------------------------------------------------------------


def options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk import."""
    p: argparse.ArgumentParser = commands.add_parser(
        "import",
        parents=[common],
        description=DESCRIPTION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("files", nargs="+", metavar="FILE", help="JSON Lines file")
    p.add_argument("--dry-run", action="store_true")


def run(a: argparse.Namespace) -> int:
    """rk import: writes all rows, or prints every error and writes nothing."""
    repo: Path = arguments.checks.repo_of(a)
    batch: Batch = Batch(repo, entry_types.naming.valid_name(a.who, "--who"), a.files)
    try:
        if a.dry_run:
            batch.events(persistence.reading.load(repo))
        else:
            persistence.writing.append(repo, batch.events)
    except ledger.errors.LedgerError:
        if not batch.errors:
            raise
        print("\n".join(text for _, text in sorted(batch.errors, key=lambda x: x[0])))
        return 1
    if a.dry_run:
        print("\n".join(batch.titles()))
    print("\n".join(batch.summary(a.dry_run)))
    return 0
