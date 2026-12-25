// Viewer notes and the inbox (DF-3, arch1-r2 R11): the Notes section of the detail pane
// and the `notes` tab. Writes go to the four POST routes; the answer is the new data.
// The user's notes (author "user") are edited and removed here; agent notes (rk note add)
// are removed only. Inbox items are suggestions the lead takes into the ledger.
import { useEffect, useState, useSyncExternalStore } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { useRowWalk } from "@/components/EntryTable";
import { IdLink } from "@/components/IdLink";
import { StatusBadge } from "@/components/StatusBadge";
import { TypeBadge } from "@/components/TypeBadge";
import {
  dismissReason,
  firstLine,
  fmtTs,
  ITEM_TYPES,
  NONE,
  noteGroups,
  parseLinks,
  postNotes,
  shownLabel,
  shownStatus,
  sortRows,
  USER,
  type Entry,
  type InboxItem,
  type Note,
  type NotesData,
  type NotesRoute,
} from "@/lib/ledger";

type OnNotes = (d: NotesData) => void;
type Send = (path: NotesRoute, body: Record<string, unknown>, done?: () => void) => void;

// one write at a time per place; a refused write shows its error there
function useWrite(onNotes: OnNotes): { busy: boolean; error: string; send: Send } {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send: Send = (path, body, done) => {
    setBusy(true);
    setError("");
    postNotes(path, body).then(
      (d) => {
        setBusy(false);
        onNotes(d);
        done?.();
      },
      (err: unknown) => {
        setBusy(false);
        setError(err instanceof Error ? err.message : String(err));
      },
    );
  };
  return { busy, error, send };
}

const day = (ts: string): string => fmtTs(ts).slice(0, 10); // the local day (DB-189)
const linkBtn = "text-primary hover:underline disabled:opacity-50";

function Refused({ error }: { error: string }) {
  return error ? <p role="alert" className="text-xs text-destructive">{error}</p> : null;
}

function LoadError({ what, error }: { what: string; error: string }) {
  return (
    <p role="alert" className="text-xs text-destructive">
      could not load {what}: {error}
    </p>
  );
}

// a link of a note: id, the entry's shown status, a superseded entry's successor
function LinkLine({ id, entries, ids }: { id: string; entries: Map<string, Entry>; ids: Set<string> }) {
  const e = entries.get(id);
  const next = e?.extra.superseded_by;
  return (
    <span className="mr-3 inline-flex flex-wrap items-center gap-1 text-xs">
      <IdLink id={id} ledgerIds={ids} />
      {e && <StatusBadge status={shownStatus(e)} />}
      {typeof next === "string" && (
        <span>
          by <IdLink id={next} ledgerIds={ids} />
        </span>
      )}
    </span>
  );
}

// the word at a note or item that may mean another entry, as `rk note list` says it
const doubt = (x: { maybe?: string[][] }): string =>
  x.maybe?.length ? `(${x.maybe.map((ids) => ids.join(" or ")).join(", ")}: an older kit did not say which)` : "";

// what is typed and not stored yet: beside the boxes, so that closing a pane loses none, and two
// boxes of one entry (pane and trace layer) show one text; gone with a reload of the page
const drafts = new Map<string, string>(); // new notes, by project and entry (DB-310)
// changed notes (DB-375); `base`: what the note said when its box was opened
// `typed`: something was typed, also if it says what the note said before
type Edit = { text: string; base: string; typed?: boolean };
const edits = new Map<string, Edit>();
// whether its box may go by itself: nothing is typed, or it says what the note says now
const idle = (e: Edit, n: Note): boolean => !e.typed || e.text === n.text;
const boxes = new Set<() => void>();
const watchBoxes = (changed: () => void): (() => void) => {
  boxes.add(changed);
  return () => boxes.delete(changed);
};
function setDraft(key: string, text: string): void {
  drafts.set(key, text);
  boxes.forEach((changed) => changed());
}
function setEdit(key: string, edit: Edit | null): void {
  if (edit) edits.set(key, edit);
  else edits.delete(key);
  boxes.forEach((changed) => changed());
}

// Esc in a note's box only leaves it: the entry stays open, the text too (DB-374)
const leaveBox = (ev: React.KeyboardEvent): void => {
  if (ev.key !== "Escape") return;
  ev.preventDefault();
  if (ev.target instanceof HTMLElement) ev.target.blur();
};

// the edit box of note `n`, with what is typed in it (`edits`, under `boxKey`)
function EditForm({ n, boxKey, edit, onNotes }: { n: Note; boxKey: string; edit: Edit; onNotes: OnNotes }) {
  const w = useWrite(onNotes);
  // nothing typed in it yet: it follows the note
  const { text, base } = edit.typed ? edit : { text: n.text, base: n.text };
  // another window stored a new text since: saving would replace a text the user has not seen
  const clash = n.text !== base && n.text !== text.trim();
  const saved = (): void => {
    const now = edits.get(boxKey);
    if (!now) return;
    // what was typed on while it was on its way stays, as a change to what is stored now
    const same = now.text === text || (!edit.typed && !now.typed);
    setEdit(boxKey, same ? null : { text: now.text, base: text.trim(), typed: true });
  };
  return (
    <form
      className="mt-1 space-y-1"
      onKeyDown={(ev) => {
        leaveBox(ev);
        if (ev.key === "Escape" && idle(edit, n)) setEdit(boxKey, null);
      }}
      onSubmit={(ev) => {
        ev.preventDefault();
        // the links stay; the server refuses when the note no longer says `was`
        w.send("/api/notes/edit", { id: n.id, text, was: n.text }, saved);
      }}
    >
      {clash && (
        <div role="status" className="text-xs">
          <p className="font-semibold">changed elsewhere since you began, it now says:</p>
          <p className="break-words whitespace-pre-wrap">{n.text}</p>
        </div>
      )}
      <Textarea
        aria-label={`edit ${n.id}`}
        value={text}
        onChange={(ev) => setEdit(boxKey, { text: ev.target.value, base, typed: true })}
      />
      <div className="flex gap-2 text-xs">
        <button type="submit" className={linkBtn} disabled={w.busy || !text.trim()}>
          {clash ? "replace it with yours" : "save"}
        </button>
        <button type="button" className={linkBtn} disabled={w.busy} onClick={() => setEdit(boxKey, null)}>
          cancel
        </button>
      </div>
      <Refused error={w.error} />
    </form>
  );
}

// one note: who and when, the text; edit (the user's notes only) and remove; `bare` (the
// notes tab's detail pane, whose fields say who and when): the actions and the text only
function NoteItem({
  n,
  onNotes,
  from,
  bare = false,
  onRemoved,
}: {
  n: Note;
  onNotes: OnNotes;
  // D-210: a note on an entry this one supersedes ("from"); D-340: on an entry of this stage (its type: "task", "debt", ...)
  from?: { id: string; ids: Set<string>; word?: string };
  bare?: boolean;
  onRemoved?: () => void; // after a remove went through (the notes tab's pane moves on)
}) {
  const key = `${n.id} ${n.created}`; // the id alone may be another project's note
  const kept = (): Edit | undefined => edits.get(key);
  const edit = useSyncExternalStore(watchBoxes, kept, kept); // its box is open while there is one
  useEffect(() => {
    // the entry was closed over a box in which nothing was changed: it does not open again
    const left = edits.get(key);
    if (left && idle(left, n)) setEdit(key, null);
  }, [key]);
  const w = useWrite(onNotes);
  const remove = (): void => {
    if (window.confirm(`Remove ${n.id}? It is hidden, never deleted.`)) {
      w.send("/api/notes/remove", { id: n.id }, onRemoved);
    }
  };
  return (
    <li data-note={n.id} data-author={n.author} className="text-sm">
      <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground">
        {!bare && (
          <>
            <span className="font-mono">{n.id}</span>
            <span className={n.author === USER ? "" : "font-semibold text-foreground"}>{n.author}</span>
            <span>
              {day(n.created)}
              {n.updated !== n.created && " (changed)"}
            </span>
          </>
        )}
        {from && (
          <span>
            {from.word ?? "from"} <IdLink id={from.id} ledgerIds={from.ids} />
          </span>
        )}
        {doubt(n) && <span>{doubt(n)}</span>}
        {n.author === USER && !edit && (
          <button
            type="button"
            className={linkBtn}
            disabled={w.busy}
            onClick={() => setEdit(key, { text: n.text, base: n.text })}
          >
            edit
          </button>
        )}
        {!edit && (
          <button type="button" className={linkBtn} disabled={w.busy} onClick={remove}>
            remove
          </button>
        )}
      </div>
      {edit ? (
        <EditForm n={n} boxKey={key} edit={edit} onNotes={onNotes} />
      ) : (
        <p className="break-words whitespace-pre-wrap">{n.text}</p>
      )}
      <Refused error={w.error} />
    </li>
  );
}

// the detail pane's Notes section: the live notes on entry `id`, the user's first, then
// agent notes under their own heading; an add box for a new note on this entry
export function EntryNotes({
  repo,
  id,
  notes,
  error,
  onNotes,
  before = [],
  tasks = [],
  ids = new Set(),
}: {
  repo: string;
  id: string;
  notes: NotesData | null;
  error: string | null;
  onNotes: OnNotes;
  before?: string[]; // D-210: the ids this entry supersedes, nearest first
  tasks?: { id: string; type: string }[]; // D-340: the entries whose stage this is, of any type (their notes show here too; `type` is the word that names them, DB-210)
  ids?: Set<string>; // the ledger's ids, for the `from` and stage-entry links
}) {
  const key = `${repo}:${id}`;
  const draft = (): string => drafts.get(key) ?? "";
  const text = useSyncExternalStore(watchBoxes, draft, draft); // the third: static renders
  const w = useWrite(onNotes);
  // a note on this entry, else on one it supersedes (`from` names it), else on one of its
  // stage's entries (its type names it: task, debt, decision)
  const fromOf = (n: Note): { id: string; word?: string } | undefined => {
    if (n.links.includes(id)) return { id };
    const b = before.find((x) => n.links.includes(x));
    if (b) return { id: b };
    const t = tasks.find((x) => n.links.includes(x.id));
    return t ? { id: t.id, word: t.type } : undefined;
  };
  const on = (notes?.notes ?? []).filter((n) => fromOf(n) !== undefined);
  const user = on.filter((n) => n.author === USER);
  const agent = on.filter((n) => n.author !== USER);
  const item = (n: Note) => {
    const src = fromOf(n);
    return (
      <NoteItem key={n.id} n={n} onNotes={onNotes} from={src && src.id !== id ? { ...src, ids } : undefined} />
    );
  };
  return (
    <section data-notes className="mt-4">
      <h3 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">Notes</h3>
      {error && <LoadError what="notes" error={error} />}
      {user.length > 0 && (
        <ul className="space-y-2">{user.map(item)}</ul>
      )}
      {agent.length > 0 && (
        <>
          <h4 className="mt-3 mb-1 text-xs font-semibold text-muted-foreground">agent notes</h4>
          <ul className="space-y-2">{agent.map(item)}</ul>
        </>
      )}
      <form
        data-add-note={id}
        className="mt-2 space-y-1"
        onKeyDown={leaveBox}
        onSubmit={(ev) => {
          ev.preventDefault();
          // what was typed on while it was on its way stays
          w.send("/api/notes/add", { text, links: [id] }, () => drafts.get(key) === text && setDraft(key, ""));
        }}
      >
        <Textarea
          aria-label={`new note on ${id}`}
          placeholder="a note on this entry (only you can change it)"
          value={text}
          onChange={(ev) => setDraft(key, ev.target.value)}
        />
        <Button type="submit" size="sm" variant="outline" disabled={w.busy || !text.trim()}>
          add note
        </Button>
      </form>
      <Refused error={w.error} />
    </section>
  );
}

// ---- the notes and inbox tabs (T-193): a row table, a filter bar (Filters.tsx) and the
// detail pane, as on the list tab; the pane shows the note or item `route.e` names

type Rows = { selected: string | null; onSelect: (id: string) => void; onStep: (id: string) => void };

// the list tab's row table: `data-row` rows, click to open, Up / Down to walk (useRowWalk);
// column `wide` takes the rest of the width and truncates. A header click sorts by that
// column's `keys` text (DB-125): ascending, descending, then the incoming order again; the
// choice is the table's own (a reload keeps it, a tab switch resets it)
function RowTable<T extends { id: string }>({
  cols,
  keys,
  wide,
  rows: incoming,
  cells,
  selected,
  onSelect,
  onStep,
  shown,
}: Rows & {
  shown?: React.MutableRefObject<string[]>; // gets the row ids as shown, hand sort included (DB-190)
  cols: string[];
  keys: ((r: T) => string)[]; // one per column
  wide: number;
  rows: T[];
  cells: (r: T) => React.ReactNode[];
}) {
  const [sort, setSort] = useState<{ col: number; desc: boolean } | null>(null);
  const rows = sortRows(incoming, sort ? keys[sort.col] : null, sort?.desc ?? false);
  const header = (col: number): void =>
    setSort(sort?.col !== col ? { col, desc: false } : sort.desc ? null : { col, desc: true });
  if (shown) shown.current = rows.map((r) => r.id); // same value on every render: safe to set here
  useRowWalk(rows, selected, onStep);
  return (
    <Table className="text-xs">
      <TableHeader>
        <TableRow>
          {cols.map((c, i) => (
            <TableHead
              key={c}
              className="cursor-pointer select-none"
              aria-sort={sort?.col === i ? (sort.desc ? "descending" : "ascending") : "none"}
              onClick={() => header(i)}
            >
              {/* the button makes the header keyboard sortable; its click bubbles to the th */}
              <button type="button" className="cursor-pointer select-none">
                {c}
                {sort?.col === i && (sort.desc ? " ▼" : " ▲")}
              </button>
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow
            key={r.id}
            data-row={r.id}
            data-state={r.id === selected ? "selected" : undefined}
            aria-selected={r.id === selected}
            className="cursor-pointer"
            onClick={() => onSelect(r.id)}
          >
            {cells(r).map((c, i) => (
              <TableCell key={cols[i]} className={i === 0 ? "font-mono" : i === wide ? "max-w-0 w-full truncate" : ""}>
                {c}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function Count({ n, of, what }: { n: number; of: number; what: string }) {
  return (
    <div className="px-3 py-1 text-xs text-muted-foreground">
      {n} of {of} {what}
    </div>
  );
}

// the detail pane's field list, as in EntryDetail
function Fields({ rows }: { rows: [string, React.ReactNode][] }) {
  return (
    <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

// the notes tab: every live note (filtered by `noteRows`), newest first
export function NotesTab({
  rows,
  total,
  error,
  shown,
  ...walk
}: Rows & { rows: Note[]; total: number; error: string | null; shown?: React.MutableRefObject<string[]> }) {
  if (error) return <div className="p-3"><LoadError what="notes" error={error} /></div>;
  return (
    <div data-block="notes">
      <Count n={rows.length} of={total} what="notes" />
      <RowTable
        cols={["id", "author", "date", "linked", "text"]}
        keys={[(n) => n.id, (n) => n.author, (n) => n.created, (n) => n.links.join(" "), (n) => n.text]}
        wide={4}
        rows={rows}
        shown={shown}
        cells={(n) => [
          n.id,
          <span className={n.author === USER ? "" : "font-semibold"}>{n.author}</span>,
          `${day(n.created)}${n.updated !== n.created ? " (changed)" : ""}`,
          <span className="font-mono">{n.links.join(" ") || "-"}</span>,
          <span title={n.text}>{firstLine(n.text)}</span>,
        ]}
        {...walk}
      />
    </div>
  );
}

// the notes tab grouped by item (`group=item`): one row per linked entry with its note
// count, in the list tab's order, then `no item` for the notes without a ledger link; a row
// opens the entry (App scrolls the pane to its Notes section), `no item` the plain list of
// those notes (`onNone`)
export function NoteGroupsTab({
  notes,
  entries,
  types,
  onNone,
  ...walk
}: Rows & {
  notes: Note[]; // filtered (author, linked, search) before grouping
  entries: Map<string, Entry>;
  types: Record<string, string>;
  onNone: () => void;
}) {
  const g = noteGroups(notes, entries, types);
  type Row = { id: string; e?: Entry; n: number };
  const rows: Row[] = [...g.rows, ...(g.none ? [{ id: NONE, n: g.none }] : [])];
  const pick = (id: string, go: (id: string) => void): void => (id === NONE ? onNone() : go(id));
  return (
    <div data-block="notes" data-group="item">
      <div className="px-3 py-1 text-xs text-muted-foreground">
        {g.rows.length} items with {notes.length} notes
      </div>
      <RowTable
        cols={["id", "type", "status", "title", "notes"]}
        // `no item` (id "-") sorts with the rest by its texts
        keys={[(r) => r.id, (r) => r.e?.type ?? "", (r) => (r.e ? shownStatus(r.e) : ""), (r) => r.e?.title ?? "", (r) => String(r.n)]}
        wide={3}
        rows={rows}
        cells={(r) => [
          r.e ? r.id : "-",
          r.e && <TypeBadge type={r.e.type} />,
          r.e && <StatusBadge status={shownStatus(r.e)}>{shownLabel(r.e)}</StatusBadge>,
          r.e ? <span title={r.e.title}>{r.e.title}</span> : <span className="text-muted-foreground">no item</span>,
          r.n,
        ]}
        selected={walk.selected}
        onSelect={(id) => pick(id, walk.onSelect)}
        onStep={(id) => id !== NONE && walk.onStep(id)} // Up / Down never leave the grouped view
      />
    </div>
  );
}

// a note in the detail pane: who, when, the links (each opens its entry), the full text with
// edit (the user's notes only) and remove
export function NoteDetail({
  n,
  entries,
  ids,
  onNotes,
  onRemoved,
}: {
  n: Note;
  entries: Map<string, Entry>;
  ids: Set<string>;
  onNotes: OnNotes;
  onRemoved?: () => void;
}) {
  return (
    <div data-note-detail={n.id} className="p-4">
      <div className="flex flex-wrap items-center gap-2 pr-16">
        <span className="font-mono text-lg font-semibold">{n.id}</span>
        <Badge variant="outline">{n.author === USER ? "your note" : "agent note"}</Badge>
      </div>
      <Fields
        rows={[
          ["author", n.author],
          ["created", fmtTs(n.created)],
          ...(n.updated !== n.created ? [["changed", fmtTs(n.updated)] as [string, string]] : []),
          [
            "links",
            n.links.length ? n.links.map((x) => <LinkLine key={x} id={x} entries={entries} ids={ids} />) : "-",
          ],
        ]}
      />
      <ul className="mt-3">
        <NoteItem n={n} onNotes={onNotes} bare onRemoved={onRemoved} />
      </ul>
    </div>
  );
}

// an inbox item in the detail pane: type, status, the entry it became or why it was
// dismissed, links, the full text; withdraw while pending (D-211)
export function ItemDetail({ it, ids, onNotes }: { it: InboxItem; ids: Set<string>; onNotes: OnNotes }) {
  const w = useWrite(onNotes);
  // D-211: the user withdraws their own pending suggestion (dismissed, kept)
  const withdraw = (): void => {
    if (window.confirm(`Withdraw ${it.id}? It is kept as dismissed.`)) {
      w.send("/api/inbox/withdraw", { id: it.id });
    }
  };
  const fields: [string, React.ReactNode][] = [
    ["created", fmtTs(it.created)],
    ["updated", fmtTs(it.updated)],
  ];
  if (it.status === "migrated") fields.push(["entry", <IdLink id={it.entry} ledgerIds={ids} />]);
  if (it.status === "dismissed") fields.push(["reason", dismissReason(it) || "-"]);
  fields.push([
    "links",
    it.links.length
      ? it.links.map((x) => (
          <span key={x} className="mr-2">
            <IdLink id={x} ledgerIds={ids} />
          </span>
        ))
      : "-",
  ]);
  if (doubt(it)) fields.push(["unsure", doubt(it)]);
  return (
    <div data-item={it.id} data-status={it.status} className="p-4">
      <div className="flex flex-wrap items-center gap-2 pr-16">
        <span className="font-mono text-lg font-semibold">{it.id}</span>
        <TypeBadge type={it.type} />
        <StatusBadge status={it.status} />
        {it.status === "pending" && (
          <Button size="sm" variant="outline" className="ml-auto" disabled={w.busy} onClick={withdraw}>
            withdraw
          </Button>
        )}
      </div>
      <Refused error={w.error} />
      <h2 className="mt-2 text-base font-medium">{it.title}</h2>
      <Fields rows={fields} />
      <p className="mt-3 break-words whitespace-pre-wrap text-sm">{it.text}</p>
    </div>
  );
}

function ItemForm({ onNotes }: { onNotes: OnNotes }) {
  const [type, setType] = useState<string>(ITEM_TYPES[0]);
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [links, setLinks] = useState("");
  const w = useWrite(onNotes);
  return (
    <form
      data-add-item
      className="mt-2 grid max-w-xl gap-1"
      onSubmit={(ev) => {
        ev.preventDefault();
        w.send("/api/inbox/add", { type, title, text, links: parseLinks(links) }, () => {
          setTitle("");
          setText("");
          setLinks("");
        });
      }}
    >
      <div className="flex gap-1">
        <select
          aria-label="type"
          className="h-8 rounded-lg border border-input bg-transparent px-2 text-sm"
          value={type}
          onChange={(ev) => setType(ev.target.value)}
        >
          {ITEM_TYPES.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
        <Input aria-label="title" placeholder="title (one line)" value={title} onChange={(ev) => setTitle(ev.target.value)} />
      </div>
      <Textarea aria-label="text" placeholder="what and why" value={text} onChange={(ev) => setText(ev.target.value)} />
      <Input
        aria-label="links"
        placeholder="ledger ids, e.g. T-12 D-3 (optional)"
        value={links}
        onChange={(ev) => setLinks(ev.target.value)}
      />
      <div>
        <Button type="submit" size="sm" variant="outline" disabled={w.busy || !title.trim() || !text.trim()}>
          add to inbox
        </Button>
      </div>
      <Refused error={w.error} />
    </form>
  );
}

// the inbox tab: the add form above the rows (the list tab has no add flow to copy), then
// the items (filtered by `itemRows`: pending first by default)
export function InboxTab({
  rows,
  total,
  error,
  onNotes,
  ...walk
}: Rows & { rows: InboxItem[]; total: number; error: string | null; onNotes: OnNotes }) {
  return (
    <div data-block="inbox">
      <div className="border-b px-3 pb-3 pt-2">
        <p className="text-xs text-muted-foreground">
          suggestions for the ledger: the lead turns one into an entry, or dismisses it after asking you;
          withdraw your own while it is pending (to change one, withdraw it and add a new one)
        </p>
        <ItemForm onNotes={onNotes} />
      </div>
      {error ? (
        <div className="p-3">
          <LoadError what="the inbox" error={error} />
        </div>
      ) : (
        <>
          <Count n={rows.length} of={total} what="items" />
          <RowTable
            cols={["id", "type", "date", "status", "title"]}
            keys={[(it) => it.id, (it) => it.type, (it) => it.updated, (it) => it.status, (it) => it.title]}
            wide={4}
            rows={rows}
            cells={(it) => [
              it.id,
              <TypeBadge type={it.type} />,
              day(it.updated),
              <StatusBadge status={it.status} />,
              <span title={it.title}>{it.title}</span>,
            ]}
            {...walk}
          />
        </>
      )}
    </div>
  );
}
