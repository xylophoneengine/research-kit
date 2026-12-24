"""rk import: history that was written elsewhere becomes imported entries.

A part of the ledger store: __init__.py lists all of them.

A `Batch` holds the rows of one call. Every row is checked by the code of rk add, and
one bad row refuses them all, so that the reader gets every error at once.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, entry_ops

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


def _parse(line: bytes) -> dict[str, Any]:
    """The row in `line`; refuses what is no row."""
    try:
        row: object = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise core.model.LedgerError("not a JSON line") from None
    if not isinstance(row, dict):
        raise core.model.LedgerError("not a JSON object")
    unknown: list[str] = [k for k in row if k not in STR_KEYS + LIST_KEYS]
    if unknown:
        raise core.model.LedgerError(f"unknown key {', '.join(map(repr, unknown))}")
    for key in ("type", "title", "source"):
        if key not in row:
            raise core.model.LedgerError(f"missing key {key!r}")
    return row


def _check_values(row: dict[str, Any]) -> None:
    """Refuses a value of the wrong type, an unknown status, a bad key."""
    for key in STR_KEYS:
        if not isinstance(row.get(key, ""), str):
            raise core.model.LedgerError(f"{key} must be a string")
    for key in LIST_KEYS:
        val: object = row.get(key, [])
        if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
            raise core.model.LedgerError(f"{key} must be a list of strings")
    if row.get("status", "open") not in ledger.constants.STATUSES:
        raise core.model.LedgerError(
            f"status '{row['status']}': one of {', '.join(ledger.constants.STATUSES)}"
        )
    if "key" in row:
        core.model.valid_name(row["key"], "key")
    if "label" in row and "legacy_id" in row:
        raise core.model.LedgerError("give label or legacy_id, not both")


def _new_entry(row: dict[str, Any]) -> ledger.request.NewEntry:
    """The row as the entry that rk add would be asked for."""
    given: dict[str, Any] = {k: v for k, v in row.items() if k not in ("key", "label")}
    if "label" in row:
        given["legacy_id"] = ledger.inputs.valid_label(row["label"], "label")
    return ledger.request.NewEntry(**given, imported=True)


def _same(source: object, legacy: object, title: object) -> tuple[str, str, str]:
    """Two rows with the same of this are one and the same entry."""
    return str(source), "id" if legacy else "title", str(legacy or title)


# ---- all rows of a call -------------------------------------------------------------


class Batch:
    """The rows of one call: read from the files, checked, turned into events."""

    def __init__(self, repo: Path, who: str, files: list[str]) -> None:
        """Reads all files; `who` is the name the events are logged under."""
        self.who: str = who
        self.types: dict[str, str] = core.model.known_types(repo)
        self.own: str = core.model.own_event(repo)
        self.lines: list[tuple[str, bytes]] = []  # (FILE:LINE, its text)
        self.errors: list[tuple[int, str]] = []  # (index of the line, message)
        self.made: dict[int, dict[str, Any]] = {}  # index of the line: its event
        self.keys: dict[str, str] = {}  # key of a row: FILE:LINE
        self.ids: dict[str, str] = {}  # key of a row: the id it got
        self.seen: dict[tuple[str, str, str], str] = {}  # _same of an entry: its id
        for file in files:
            self._read(file)

    def _read(self, file: str) -> None:
        """Adds the lines of `file`; one without rows is an error of the batch."""
        try:
            raw: bytes = Path(file).read_bytes().removeprefix(b"\xef\xbb\xbf")  # BOM
        except OSError as e:
            raise core.model.LedgerError(f"{file}: {e.strerror}") from None
        lines: list[tuple[str, bytes]] = [
            (f"{file}:{n}", b) for n, b in enumerate(raw.split(b"\n"), 1) if b.strip()
        ]
        if not lines:
            self.errors.append((len(self.lines), f"{file}: no rows"))
        self.lines += lines

    def events(self, state: core.model.State) -> list[dict[str, Any]]:
        """The events that add all rows to `state`; refuses the batch when `errors` has
        any."""
        self.seen = {
            _same(e.extra.get("source"), e.extra.get("legacy_id"), e.title): e.id
            for e in state.values()
            if e.extra.get("imported")
        }
        for i, (where, line) in enumerate(self.lines):
            try:
                self.made[i] = self._add(where, _parse(line), state)
                # the next row sees this one, and gets the next number
                core.model.fold([(i + 1, self.made[i])], state)
            except core.model.LedgerError as e:
                self.errors.append((i, f"{where}: {e}"))
        self._link_keys()
        if self.errors:
            raise core.model.LedgerError("import refused")
        return list(self.made.values())

    def _add(
        self, where: str, row: dict[str, Any], state: core.model.State
    ) -> dict[str, Any]:
        """The event that adds `row`."""
        _check_values(row)
        key: str | None = row.get("key")
        if key is not None:
            if key in self.keys:
                raise core.model.LedgerError(
                    f"duplicate key '{key}' (first at {self.keys[key]})"
                )
            self.keys[key] = where
        new, kind = entry_ops.add.check(_new_entry(row), self.types, self.own)
        eid, f = entry_ops.add.build(new, kind, state, self.types[new.type], True)
        same: tuple[str, str, str] = _same(new.source, new.legacy_id, new.title)
        if same in self.seen:
            raise core.model.LedgerError(f"already imported as {self.seen[same]}")
        self.seen[same] = eid
        if key is not None:
            self.ids[key] = eid
        event: dict[str, Any] = core.model.make_event(self.who, "add", eid, f)
        core.model.refuse_half(event)  # here too: the message then names the row
        return event

    def _link_keys(self) -> None:
        """Every link "@KEY" becomes the id of its row, now that every row has one."""
        for i, event in self.made.items():
            links: list[str] = []
            for link in event["f"]["links"]:
                if not link.startswith("@"):  # an id, even if a key reads like its end
                    links.append(link)
                    continue
                if link[1:] not in self.keys:
                    self.errors.append(
                        (i, f"{self.lines[i][0]}: link {link}: no row with that key")
                    )
                links.append(self.ids.get(link[1:], link))
            event["f"]["links"] = list(dict.fromkeys(links))

    def titles(self) -> list[str]:
        """One line per entry."""
        return [
            f"{e['id']} {e['f']['status']} {e['f']['title']}"
            for e in self.made.values()
        ]

    def summary(self, dry_run: bool) -> list[str]:
        """One line per type, with the count of each status and the ids; the total."""
        out: list[str] = []
        events: list[dict[str, Any]] = list(self.made.values())
        for typ in dict.fromkeys(e["f"]["type"] for e in events):
            rows: list[dict[str, Any]] = [e for e in events if e["f"]["type"] == typ]
            count: Counter[str] = Counter(e["f"]["status"] for e in rows)
            said: str = ", ".join(
                f"{s} {count[s]}" for s in ledger.constants.STATUSES if count[s]
            )
            out.append(f"{typ}: {len(rows)} ({said}) {rows[0]['id']}..{rows[-1]['id']}")
        done: str = (
            "would be imported (dry run, nothing written)" if dry_run else "imported"
        )
        return [*out, f"total {len(events)} {done}"]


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
    repo: Path = ledger.inputs.repo_of(a)
    batch: Batch = Batch(repo, core.model.valid_name(a.who, "--who"), a.files)
    try:
        if a.dry_run:
            batch.events(core.store.load(repo))
        else:
            core.store.append(repo, batch.events)
    except core.model.LedgerError:
        if not batch.errors:
            raise
        print("\n".join(text for _, text in sorted(batch.errors, key=lambda x: x[0])))
        return 1
    if a.dry_run:
        print("\n".join(batch.titles()))
    print("\n".join(batch.summary(a.dry_run)))
    return 0
