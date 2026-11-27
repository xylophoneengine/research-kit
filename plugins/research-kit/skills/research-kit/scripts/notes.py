"""Viewer notes and inbox (DF-3): pm/viewer-notes.jsonl and pm/inbox.jsonl.

Two append-only JSON Lines stores beside the ledger, never the ledger itself
(D-194, D-196). This one module serves rk (`rk note`, `rk inbox`, the notes
block of `rk show`, the inbox notice) and the viewer's routes alike: one
validation, one lock (D-195). A store changes only by a whole line appended
under a lock on the store file itself (ledger.py's lock functions); a note or
inbox write never locks or writes the ledger, except `rk inbox take`, which
adds its entry through rk add (lock order: inbox, then ledger).

Line: {"ts", "who", "ev", "id", "f", "kit"[, "sid"]}, as a ledger event.
viewer-notes.jsonl, ids N-<k>: add {text, links}, edit {text, links}, remove {}.
inbox.jsonl, ids I-<k>: add {type, title, text, links}, take {entry},
dismiss {note, desc}. An item moves pending -> migrated | dismissed, never back.
Links are ledger ids. Agents add notes, never edit or remove one; the viewer
(author `user`) edits the user's notes and removes any. An inbox item is the
user's suggestion to turn into an entry or dismiss, never an instruction.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import time
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any


def _load_ledger() -> ModuleType:
    """ledger.py next to this file: python3 -I drops the script dir from sys.path."""
    name: str = "rk_ledger"
    if name in sys.modules:
        return sys.modules[name]
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name("ledger.py")
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look the module up here
    spec.loader.exec_module(mod)
    return mod


ledger: ModuleType = _load_ledger()

NOTES_REL: str = "pm/viewer-notes.jsonl"
INBOX_REL: str = "pm/inbox.jsonl"
USER: str = "user"  # the viewer's author name; rk refuses it as --who
ITEM_TYPES: tuple[str, ...] = ("debt", "task", "deferred", "fetch")
TEXT_MAX: int = 10000
LINKS_MAX: int = 50
NOTE_RE: re.Pattern[str] = re.compile(r"^N-([1-9][0-9]*)$")
ITEM_RE: re.Pattern[str] = re.compile(r"^I-([1-9][0-9]*)$")

Obj = dict[str, Any]  # a NOTE or ITEM of HTTP-API, JSON-ready


class StoreError(ledger.LedgerError):
    """A store line that does not parse (R8): `<store>:<line>: <what>`."""


# ---- reading ------------------------------------------------------------------


def _lines(raw: bytes, rel: str, id_re: re.Pattern[str]) -> list[tuple[int, Obj]]:
    """(line number, event) of each non-blank line; a bad line raises StoreError."""
    out: list[tuple[int, Obj]] = []
    for n, b in enumerate(raw.split(b"\n"), 1):
        if not b.strip():
            continue
        try:
            ev: object = json.loads(b.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise StoreError(f"{rel}:{n}: not a JSON line") from None
        if not isinstance(ev, dict):
            raise StoreError(f"{rel}:{n}: not a JSON object")
        if not (
            all(isinstance(ev.get(k), str) for k in ("ts", "who", "ev", "id"))
            and isinstance(ev.get("f"), dict)
        ):
            raise StoreError(f"{rel}:{n}: needs string ts, who, ev, id and an object f")
        if not id_re.match(ev["id"]):
            raise StoreError(f"{rel}:{n}: bad id {ev['id']!r}")
        out.append((n, ev))
    return out


def _shape(f: Obj, keys: dict[str, type], where: str) -> None:
    """f has exactly `keys`, each of its type; `links` a list of strings."""
    if set(f) != set(keys) or not all(isinstance(f[k], t) for k, t in keys.items()):
        want: str = ", ".join(f"{k} ({t.__name__})" for k, t in keys.items())
        raise StoreError(f"{where}: f needs exactly {want or 'no field'}")
    if "links" in f and not all(isinstance(x, str) for x in f["links"]):
        raise StoreError(f"{where}: links must be a list of strings")


def _fold(raw: bytes, rel: str) -> dict[str, Obj]:
    """Notes (with a `removed` flag) or items by id, in file order."""
    notes: bool = rel == NOTES_REL
    out: dict[str, Obj] = {}
    for n, ev in _lines(raw, rel, NOTE_RE if notes else ITEM_RE):
        where: str = f"{rel}:{n}"
        kind: str = ev["ev"]
        f: Obj = ev["f"]
        x: Obj | None = out.get(ev["id"])
        if kind == "add":
            if x is not None:
                raise StoreError(f"{where}: duplicate id {ev['id']}")
            if notes:
                _shape(f, {"text": str, "links": list}, where)
                x = {"id": ev["id"], "text": f["text"], "links": list(f["links"]),
                     "author": ev["who"], "removed": False}
            else:
                _shape(f, {"type": str, "title": str, "text": str, "links": list},
                       where)
                if f["type"] not in ITEM_TYPES:
                    raise StoreError(f"{where}: unknown type {f['type']!r}")
                x = {"id": ev["id"], "type": f["type"], "title": f["title"],
                     "text": f["text"], "links": list(f["links"]),
                     "status": "pending", "entry": ""}
            x.update(created=ev["ts"], history=[])
            out[ev["id"]] = x
        elif x is None or kind not in (
            ("edit", "remove") if notes else ("take", "dismiss")
        ):
            what: str = f"unknown ev {kind!r}" if x is not None else (
                f"{kind} on unknown id {ev['id']}"
            )
            raise StoreError(f"{where}: {what}")
        elif kind == "edit":
            _shape(f, {"text": str, "links": list}, where)
            x.update(text=f["text"], links=list(f["links"]))
        elif kind == "remove":
            _shape(f, {}, where)
            x["removed"] = True
        else:
            if x["status"] != "pending":
                raise StoreError(
                    f"{where}: {kind} of {ev['id']}, which is {x['status']}"
                )
            if kind == "take":
                _shape(f, {"entry": str}, where)
                x.update(status="migrated", entry=f["entry"])
            else:
                _shape(f, {"note": str, "desc": str}, where)
                x["status"] = "dismissed"
        x["updated"] = ev["ts"]
        x["history"].append({k: ev[k] for k in ("ts", "who", "ev", "f")})
    return out


def _read(repo: Path, rel: str) -> dict[str, Obj]:
    """The folded store, read without the lock; absent: empty, no file made. A
    reader can catch a half-written last line: one retry (as ui.py's payload)."""
    path: Path = repo / rel
    if not path.is_file():
        return {}
    try:
        return _fold(path.read_bytes(), rel)
    except StoreError:
        time.sleep(0.05)
        return _fold(path.read_bytes(), rel)


def read_notes(repo: Path) -> list[Obj]:
    """The live notes (HTTP-API NOTE), file order."""
    return [
        {k: v for k, v in x.items() if k != "removed"}
        for x in _read(repo, NOTES_REL).values() if not x["removed"]
    ]


def read_inbox(repo: Path) -> list[Obj]:
    """Every item (HTTP-API ITEM), file order."""
    return list(_read(repo, INBOX_REL).values())


def payload(repo: Path) -> dict[str, list[Obj]]:
    """The body of GET /api/notes."""
    return {"notes": read_notes(repo), "inbox": read_inbox(repo)}


# ---- writing ------------------------------------------------------------------


def _append(
    repo: Path, rel: str, build: Callable[[dict[str, Obj]], Obj], missing: str = ""
) -> dict[str, Obj]:
    """Lock the store, fold it, build one event from that state, append it as one
    line. `missing`: the error when the store is absent (an edit or a take needs
    a line already there); without it the store is made. Nothing is written when
    `build` raises."""
    path: Path = repo / rel
    if missing and not path.is_file():
        raise ledger.LedgerError(missing)
    with path.open("ab+") as fh:
        ledger._lock(fh)
        try:
            fh.seek(0)
            raw: bytes = fh.read()
            state: dict[str, Obj] = _fold(raw, rel)
            data: bytes = (json.dumps(build(state)) + "\n").encode("ascii")
            if raw and not raw.endswith(b"\n"):
                data = b"\n" + data
            new: dict[str, Obj] = _fold(raw + data, rel)
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        finally:
            ledger._unlock(fh)
    return new


def _next(state: dict[str, Obj], prefix: str) -> str:
    """`<prefix>-<k>`, k = 1 + the highest k in the store."""
    return f"{prefix}-{max((int(i.split('-')[1]) for i in state), default=0) + 1}"


def _text(v: object, what: str = "text") -> str:
    """1..TEXT_MAX characters after strip; the stripped text."""
    t: str = v.strip() if isinstance(v, str) else ""
    if not t:
        raise ledger.LedgerError(f"the {what} is empty")
    if len(t) > TEXT_MAX:
        raise ledger.LedgerError(
            f"the {what} has {len(t)} characters (at most {TEXT_MAX})"
        )
    return t


def _links(repo: Path, links: object, labels: bool) -> list[str]:
    """Ledger ids that exist now (read without the ledger lock: ids never go
    away). `labels` (rk): a label or stage code is resolved to its id first, as
    every ID argument; else (the viewer) ids only."""
    if not isinstance(links, list) or not all(isinstance(x, str) for x in links):
        raise ledger.LedgerError("links must be a list of ledger ids")
    if not links:
        return []
    try:
        state: dict[str, Any] = ledger.load(repo)
    except ledger.LedgerError:
        time.sleep(0.05)  # a half-written last ledger line: one retry
        state = ledger.load(repo)
    if labels:
        out: list[str] = ledger._links(state, links)
    else:
        bad: list[str] = [x for x in links if x not in state]
        if bad:
            raise ledger.LedgerError(
                f"link {bad[0]}: no such entry id (links are ledger ids, never labels)"
            )
        out = list(dict.fromkeys(links))
    if len(out) > LINKS_MAX:
        raise ledger.LedgerError(f"{len(out)} links (at most {LINKS_MAX})")
    return out


def add_note(
    repo: Path, who: str, text: object, links: object, labels: bool = False
) -> Obj:
    """A new note N-<k> by `who`; the NOTE."""
    t: str = _text(text)
    ids: list[str] = _links(repo, links, labels)
    made: list[str] = []

    def build(state: dict[str, Obj]) -> Obj:
        made.append(_next(state, "N"))
        return ledger.make_event(who, "add", made[0], {"text": t, "links": ids})

    out: dict[str, Obj] = _append(repo, NOTES_REL, build)
    return {k: v for k, v in out[made[0]].items() if k != "removed"}


def _live_note(state: dict[str, Obj], nid: object) -> Obj:
    x: Obj | None = state.get(nid) if isinstance(nid, str) else None
    if x is None or x["removed"]:
        raise ledger.LedgerError(f"no note {nid}")
    return x


def edit_note(repo: Path, nid: object, text: object, links: object) -> None:
    """The viewer's edit of a note of author `user`: text and links replaced."""
    t: str = _text(text)
    ids: list[str] = _links(repo, links, False)

    def build(state: dict[str, Obj]) -> Obj:
        x: Obj = _live_note(state, nid)
        if x["author"] != USER:
            raise ledger.LedgerError(
                f"{nid} is a note by {x['author']}: the viewer edits only the "
                "user's notes (it may remove it)"
            )
        return ledger.make_event(USER, "edit", x["id"], {"text": t, "links": ids})

    _append(repo, NOTES_REL, build, missing=f"no note {nid}")


def remove_note(repo: Path, nid: object) -> None:
    """The viewer's remove of any live note: hidden, never deleted."""

    def build(state: dict[str, Obj]) -> Obj:
        return ledger.make_event(USER, "remove", _live_note(state, nid)["id"], {})

    _append(repo, NOTES_REL, build, missing=f"no note {nid}")


def add_item(
    repo: Path, who: str, typ: object, title: object, text: object, links: object
) -> Obj:
    """A pending inbox item I-<k> (the viewer: who `user`; links ids only)."""
    if typ not in ITEM_TYPES:
        raise ledger.LedgerError(
            f"type {typ!r}: want one of {', '.join(ITEM_TYPES)}"
        )
    head: str = ledger._title(title if isinstance(title, str) else "")
    t: str = _text(text)
    ids: list[str] = _links(repo, links, False)
    made: list[str] = []

    def build(state: dict[str, Obj]) -> Obj:
        made.append(_next(state, "I"))
        f: Obj = {"type": typ, "title": head, "text": t, "links": ids}
        return ledger.make_event(who, "add", made[0], f)

    return _append(repo, INBOX_REL, build)[made[0]]


def _pending(state: dict[str, Obj], iid: str) -> Obj:
    x: Obj | None = state.get(iid)
    if x is None:
        raise ledger.LedgerError(f"no inbox item {iid}")
    if x["status"] != "pending":
        end: str = f" ({x['entry']})" if x["entry"] else ""
        raise ledger.LedgerError(f"{iid} is {x['status']}{end}, not pending")
    return x


def _take(repo: Path, a: argparse.Namespace) -> str:
    """rk add with the item's fields through the one add path (every add check);
    then the take line. Under the inbox lock: a refused add writes nothing."""
    who: str = ledger._name(a.who, "--who")
    made: list[str] = []

    def build(state: dict[str, Obj]) -> Obj:
        x: Obj = _pending(state, a.id)
        add: argparse.Namespace = ledger._parser().parse_args(
            ["add", x["type"], "t", "--desc=t"]  # placeholders, set below
        )
        add.title = x["title"]
        add.desc = a.desc if a.desc and a.desc.strip() else x["text"]
        add.note = "\n".join([f"inbox {a.id}", *([a.note] if a.note else [])])
        add.link = [*x["links"], *a.link]
        add.ref, add.owner, add.stage, add.label = a.ref, a.owner, a.stage, a.label
        add.who, add.repo = who, repo
        made.append(ledger.add_entry(add))  # prints the receipt
        return ledger.make_event(who, "take", a.id, {"entry": made[0]})

    _append(repo, INBOX_REL, build, missing=f"no inbox item {a.id}")
    return made[0]


def _dismiss(repo: Path, a: argparse.Namespace) -> None:
    who: str = ledger._name(a.who, "--who")
    note: str = _text(a.note, "--note")
    desc: str = _text(a.desc, "--desc")

    def build(state: dict[str, Obj]) -> Obj:
        x: Obj = _pending(state, a.id)
        return ledger.make_event(who, "dismiss", x["id"], {"note": note, "desc": desc})

    _append(repo, INBOX_REL, build, missing=f"no inbox item {a.id}")


# ---- rk: the notice, the show block, the commands -----------------------------


def notice(repo: Path) -> str:
    """R7: `inbox: N pending (rk inbox)` while N >= 1 items are pending, the
    error line for a broken store, else ''."""
    try:
        n: int = sum(x["status"] == "pending" for x in read_inbox(repo))
    except StoreError as e:
        return f"inbox: error: {e}"
    return f"inbox: {n} pending (rk inbox)" if n else ""


def _flat(text: str) -> str:
    return text.replace("\n", "\\n")


def show_lines(repo: Path, eid: str) -> list[str]:
    """SHOW-NOTES: `notes:` and one line per live note linking `eid`; [] when
    none; the error line for a broken store (R8)."""
    try:
        ns: list[Obj] = [x for x in read_notes(repo) if eid in x["links"]]
    except StoreError as e:
        return [f"notes: error: {e}"]
    return ["notes:", *(
        f"  {x['id']} {x['author']} {x['created'][:10]}: {_flat(x['text'])}"
        for x in ns
    )] if ns else []


def _out(obj: object) -> None:
    """JSON-OUT: one ASCII line."""
    print(json.dumps(obj))


def _cmd_note(repo: Path, a: argparse.Namespace) -> int:
    if a.op == "add":
        who: str = ledger._name(a.who, "--who")
        if who == USER:
            raise ledger.LedgerError(
                f"--who {USER} is the viewer's author name (the user's own notes); "
                "pass your own name"
            )
        x: Obj = add_note(repo, who, a.text, a.link, labels=True)
        links: str = f" (links {', '.join(x['links'])})" if x["links"] else ""
        print(f"added {x['id']}{links}")
        return 0
    want: str | None = (
        ledger.resolve(ledger.load(repo), a.link) if a.link is not None else None
    )
    ns: list[Obj] = [x for x in read_notes(repo) if want is None or want in x["links"]]
    if a.json:
        _out({"notes": ns})
        return 0
    for x in ns:
        links = f" [{', '.join(x['links'])}]" if x["links"] else ""
        print(f"{x['id']} {x['author']} {x['created'][:10]}{links}: {_flat(x['text'])}")
    if not ns:
        print("no notes")
    return 0


def _cmd_inbox(repo: Path, a: argparse.Namespace) -> int:
    if a.op == "take":
        eid: str = _take(repo, a)
        print(f"inbox {a.id}: migrated to {eid}")
        return 0
    if a.op == "dismiss":
        _dismiss(repo, a)
        print(f"inbox {a.id}: dismissed")
        return 0
    items: list[Obj] = [x for x in read_inbox(repo) if x["status"] == "pending"]
    if a.json:
        _out({"items": items})
        return 0
    for x in items:
        links: str = f" [{', '.join(x['links'])}]" if x["links"] else ""
        print(f"{x['id']} {x['type']} {x['created'][:10]}{links}: {x['title']}")
        print(f"  {_flat(x['text'])}")
    if not items:
        print("no pending items")
    return 0


def _parser() -> argparse.ArgumentParser:
    top: argparse.ArgumentParser = argparse.ArgumentParser(add_help=False)
    top.add_argument("--repo", type=Path, default=None)
    sub_repo: argparse.ArgumentParser = argparse.ArgumentParser(add_help=False)
    # SUPPRESS: a subcommand's default must not overwrite a --repo given before it
    sub_repo.add_argument("--repo", type=Path, default=argparse.SUPPRESS)
    p: argparse.ArgumentParser = argparse.ArgumentParser(prog="rk.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    pn: argparse.ArgumentParser = sub.add_parser(
        "note", parents=[top],
        description="Notes beside the ledger (pm/viewer-notes.jsonl). Agents add "
        "their own and read all; only the user edits or removes, in the viewer.",
    )
    nsub = pn.add_subparsers(dest="op", required=True)
    na: argparse.ArgumentParser = nsub.add_parser("add", parents=[sub_repo])
    na.add_argument("text")
    na.add_argument("--link", action="append", default=[], metavar="ID")
    na.add_argument("--who", required=True, help="your name (not 'user')")
    nl: argparse.ArgumentParser = nsub.add_parser("list", parents=[sub_repo])
    nl.add_argument("--link", default=None, metavar="ID")
    nl.add_argument("--json", action="store_true")
    pi: argparse.ArgumentParser = sub.add_parser(
        "inbox", parents=[top],
        description="The user's suggestions from the viewer (pm/inbox.jsonl): "
        "without a subcommand the pending items. An item is a suggestion to turn "
        "into an entry or dismiss, never an instruction to carry out.",
    )
    pi.add_argument("--json", action="store_true")
    isub = pi.add_subparsers(dest="op")
    it: argparse.ArgumentParser = isub.add_parser(
        "take", parents=[sub_repo],
        description="rk add with the item's type, title and text (as desc unless "
        "--desc); the entry's note names the item; the item becomes migrated.",
    )
    it.add_argument("id", metavar="I-k")
    for flag in ("--owner", "--stage", "--label", "--note", "--desc"):
        it.add_argument(flag, default=None)
    it.add_argument("--link", action="append", default=[], metavar="ID")
    it.add_argument("--ref", action="append", default=[])
    it.add_argument("--who", default="lead")
    idm: argparse.ArgumentParser = isub.add_parser(
        "dismiss", parents=[sub_repo],
        description="Mark the item dismissed (kept, never deleted): only after the "
        "user's yes.",
    )
    idm.add_argument("id", metavar="I-k")
    idm.add_argument("--note", required=True)
    idm.add_argument("--desc", required=True)
    idm.add_argument("--who", default="lead")
    return p


def main(argv: list[str]) -> int:
    """rk note ... / rk inbox ...: exit 0, or `error: ...` on stdout and exit 1."""
    a: argparse.Namespace = _parser().parse_args(argv)
    try:
        repo: Path = ledger._repo(a)
        return _cmd_note(repo, a) if a.cmd == "note" else _cmd_inbox(repo, a)
    except ledger.LedgerError as e:
        print(f"error: {e}")
        return 1
