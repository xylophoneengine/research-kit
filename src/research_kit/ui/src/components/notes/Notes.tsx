// Viewer notes and the inbox (DF-3, arch1-r2 R11): the `notes` tab (an entry's own notes are
// shared/EntryNotes.tsx). Writes go to the four POST routes; the answer is the new data.
// The user's notes (author "user") are edited and removed here; agent notes (rk note add)
// are removed only. Inbox items are suggestions the lead takes into the ledger.
import type { Entry, InboxItem, Note } from "@/lib/types";
import { clickSort, NONE, sortDefault } from "@/lib/list";
import { useState } from "react";
import { RowTable, type Walk } from "@/components/shared/RowTable";
import {
  day,
  doubt,
  LinkLine,
  NoteItem,
  type OnNotes,
  Refused,
  sent,
  setDraft,
  useDraft,
  useWrite,
} from "@/components/shared/EntryNotes";
import { LoadError } from "@/components/shared/LoadError";
import { ITEM_TYPES, USER } from "@/lib/notes";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { TypeBadge } from "@/components/shared/TypeBadge";
import { fmtTs, shownLabel, shownStatus } from "@/lib/entry";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { IdLink } from "@/components/shared/IdLink";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { parseLinks } from "@/lib/links";

// DB-125: a notes or inbox table sorted by one column's text (numbers by value, `N-2`
// before `N-10`); ties keep the incoming order; `key` null: the incoming order
export function sortRows<T>(rows: T[], key: ((r: T) => string) | null, desc: boolean): T[] {
  if (!key) return [...rows];
  return [...rows].sort((a, b) => (desc ? -1 : 1) * key(a).localeCompare(key(b), undefined, { numeric: true }));
}

// why an item was dismissed: its dismiss line's note
export function dismissReason(it: InboxItem): string {
  const f = it.history.find((h) => h.ev === "dismiss")?.f;
  return typeof f?.note === "string" ? f.note : "";
}

export const firstLine = (s: string): string => s.split("\n", 1)[0];

// the notes tab grouped by item (T-193, the user): each ledger entry the notes link, with
// its note count, in the list tab's default order; `none` = the notes with no such link.
// The count is what the entry's Notes section shows (blind10 7): a note on an entry also
// counts under each entry that supersedes it, up the chain (D-210 `from <id>`), and under
// the stage of a linked entry (DB-186: the same notes the `linked=<stage>` filter picks)
export function noteGroups(
  notes: Note[],
  entries: Map<string, Entry>,
  types: Record<string, string>,
): { rows: { id: string; e: Entry; n: number }[]; none: number } {
  const count = new Map<string, number>();
  let none = 0;
  for (const n of notes) {
    const known = n.links.filter((x) => entries.has(x));
    if (known.length === 0) none++;
    const under = new Set<string>(); // once per entry, also with several links on one chain
    for (const x of known) {
      for (let cur: unknown = x; typeof cur === "string" && entries.has(cur) && !under.has(cur); ) {
        under.add(cur);
        cur = entries.get(cur)?.extra.superseded_by;
      }
    }
    // DB-186: the stage of a linked entry counts it too, as the link filter (linkKeys) matches it;
    // after the chains, so a linked stage keeps its own supersede chain (DB-198)
    for (const x of known) {
      const st = entries.get(x)?.stage;
      if (st && entries.has(st)) under.add(st);
    }
    for (const x of under) count.set(x, (count.get(x) ?? 0) + 1); // under each linked entry
  }
  const es = sortDefault([...count.keys()].map((x) => entries.get(x) as Entry), types);
  return { rows: es.map((e) => ({ id: e.id, e, n: count.get(e.id) ?? 0 })), none };
}

// the notes and inbox tabs (T-193): a row table, a filter bar (Filters.tsx) and the
// detail pane, as on the list tab; the pane shows the note or item `route.e` names

// The row table with a sort of its own. A header click sorts by that column's `keys`
// text (DB-125): ascending, descending, then the incoming order again; a reload keeps
// the choice, a tab switch resets it
function SortedTable<T extends { id: string }>({
  cols,
  keys,
  wide,
  rows: incoming,
  cells,
  shown,
  ...walk
}: Walk & {
  shown?: React.MutableRefObject<string[]>; // gets the row ids as shown, hand sort included (DB-190)
  cols: string[];
  keys: ((r: T) => string)[]; // one per column
  wide: number;
  rows: T[];
  cells: (r: T) => React.ReactNode[];
}) {
  const [{ sort, desc }, setSort] = useState({ sort: "default", desc: false });
  const rows = sortRows(incoming, sort === "default" ? null : keys[cols.indexOf(sort)], desc);
  if (shown) shown.current = rows.map((r) => r.id); // same value on every render: safe to set here
  return (
    <RowTable
      cols={cols}
      rows={rows}
      cells={cells}
      wide={wide}
      sorted={sort}
      desc={desc}
      onHead={(c) => setSort(clickSort(sort, desc, c))}
      {...walk}
    />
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
}: Walk & { rows: Note[]; total: number; error: string | null; shown?: React.MutableRefObject<string[]> }) {
  if (error) return <div className="p-3"><LoadError what="notes" error={error} className="text-xs text-destructive" /></div>;
  return (
    <div data-block="notes">
      <Count n={rows.length} of={total} what="notes" />
      <SortedTable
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
}: Walk & {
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
      <SortedTable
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
  onNotes,
  onRemoved,
}: {
  n: Note;
  entries: Map<string, Entry>;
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
            n.links.length ? n.links.map((x) => <LinkLine key={x} id={x} entries={entries} />) : "-",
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
export function ItemDetail({ it, onNotes }: { it: InboxItem; onNotes: OnNotes }) {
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
  if (it.status === "migrated") fields.push(["entry", <IdLink id={it.entry} />]);
  if (it.status === "dismissed") fields.push(["reason", dismissReason(it) || "-"]);
  fields.push([
    "links",
    it.links.length
      ? it.links.map((x) => (
          <span key={x} className="mr-2">
            <IdLink id={x} />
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

function ItemForm({ repo, onNotes }: { repo: string; onNotes: OnNotes }) {
  const key = (field: string): string => `${repo}:inbox:${field}`;
  const type = useDraft(key("type")) || ITEM_TYPES[0];
  const title = useDraft(key("title"));
  const text = useDraft(key("text"));
  const links = useDraft(key("links"));
  const w = useWrite(onNotes);
  return (
    <form
      data-add-item
      className="mt-2 grid max-w-xl gap-1"
      onSubmit={(ev) => {
        ev.preventDefault();
        w.send("/api/inbox/add", { type, title, text, links: parseLinks(links) }, () => {
          sent(key("title"), title);
          sent(key("text"), text);
          sent(key("links"), links);
        });
      }}
    >
      <div className="flex gap-1">
        <select
          aria-label="type"
          className="h-8 rounded-lg border border-input bg-transparent px-2 text-sm"
          value={type}
          onChange={(ev) => setDraft(key("type"), ev.target.value)}
        >
          {ITEM_TYPES.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
        <Input aria-label="title" placeholder="title (one line)" value={title} onChange={(ev) => setDraft(key("title"), ev.target.value)} />
      </div>
      <Textarea aria-label="text" placeholder="what and why" value={text} onChange={(ev) => setDraft(key("text"), ev.target.value)} />
      <Input
        aria-label="links"
        placeholder="ledger ids, e.g. T-12 D-3 (optional)"
        value={links}
        onChange={(ev) => setDraft(key("links"), ev.target.value)}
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
  repo,
  rows,
  total,
  error,
  onNotes,
  ...walk
}: Walk & { repo: string; rows: InboxItem[]; total: number; error: string | null; onNotes: OnNotes }) {
  return (
    <div data-block="inbox">
      <div className="border-b px-3 pb-3 pt-2">
        <p className="text-xs text-muted-foreground">
          suggestions for the ledger: the lead turns one into an entry, or dismisses it after asking you;
          withdraw your own while it is pending (to change one, withdraw it and add a new one)
        </p>
        <ItemForm repo={repo} onNotes={onNotes} />
      </div>
      {error ? (
        <div className="p-3">
          <LoadError what="the inbox" error={error} className="text-xs text-destructive" />
        </div>
      ) : (
        <>
          <Count n={rows.length} of={total} what="items" />
          <SortedTable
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
