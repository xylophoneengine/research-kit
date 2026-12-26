// the notes and inbox tabs: rows, filters and what stays selected
import { byTime, namesId, nat } from "@/lib/entry";
import { parseLinks, supersedeChain } from "@/lib/links";
import { exactHit, NONE } from "@/lib/list";
import type { Route, Tab } from "@/lib/route";
import type { Entry, InboxItem, Note, NotesData } from "@/lib/types";

export const USER = "user";

export const ITEM_TYPES = ["debt", "task", "deferred", "fetch"] as const;

// newest first (created), the higher id first on a tie
export function newestFirst(notes: Note[]): Note[] {
  const k = (n: Note): number => Number(n.id.slice(2));
  return [...notes].sort((a, b) => byTime(b.created, a.created) || k(b) - k(a));
}

export const ITEM_STATUSES: InboxItem["status"][] = ["pending", "migrated", "dismissed"];

export const DEFAULT_ITEM_STATUS = ["pending"]; // the inbox tab's status filter when none is set

// the search box on a note or item: id mode as `matches` (id prefixes, exact: whole ids), else text
function hit(id: string, texts: string[], r: Route): boolean {
  const n = r.q.trim().toLowerCase();
  if (!n) return true;
  if (r.idOnly) return parseLinks(n).some((t) => namesId(id, t, r.exact));
  return [id, ...texts].some((s) => s.toLowerCase().includes(n));
}

// what a note's link filter can match: each linked id, each entry that supersedes one up
// the chain (as noteGroups counts it, DB-125 m14), and the stage of each linked entry;
// NONE = a note without links
function linkKeys(n: Note, entries: Map<string, Entry>): string[] {
  const known = n.links.filter((x) => entries.has(x)); // an id not in the ledger opens nothing
  if (known.length === 0) return [NONE];
  const stages = known.map((x) => entries.get(x)?.stage ?? "").filter(Boolean);
  const up = known.flatMap((x) => {
    const c = supersedeChain(entries, x);
    return c.slice(c.indexOf(x) + 1).filter((y) => entries.has(y));
  });
  return [...new Set([...known, ...up, ...stages])];
}

// the notes tab's rows: author, link (an entry or a stage) and search, newest first
export function noteRows(notes: Note[], entries: Map<string, Entry>, r: Route): Note[] {
  const by = r.author;
  const ln = r.link;
  return newestFirst(notes).filter(
    (n) =>
      (by.length === 0 || by.includes(n.author)) &&
      (ln.length === 0 || linkKeys(n, entries).some((k) => ln.includes(k))) &&
      hit(n.id, [n.author, n.text], r),
  );
}

// the notes tab's filter options: authors, and the linked ids plus their stages (sorted)
export function noteFacets(notes: Note[], entries: Map<string, Entry>): { author: string[]; link: string[] } {
  const link =new Set(notes.flatMap((n) => linkKeys(n, entries)));
  const none = link.delete(NONE);
  return {
    author: [...new Set(notes.map((n) => n.author))].sort(nat),
    link: [...[...link].sort(nat), ...(none ? [NONE] : [])],
  };
}

// crit3 m8: the selection a tab switch keeps: a ledger id on every tab, a note id on the
// notes tab, an item id on the inbox tab; anything else would read "no such ..." there
export function keptSelection(tab: Tab, e: string | null, notes: NotesData | null, ids: { has(id: string): boolean }): string | null {
  if (!e || ids.has(e)) return e;
  if (tab === "notes" && notes?.notes.some((n) => n.id === e)) return e;
  if (tab === "inbox" && notes?.inbox.some((x) => x.id === e)) return e;
  return null;
}

// Enter in the search box: the exact note or item id on its tab, else (crit3 m9, as on
// the list tab) the exact ledger id or label
export function enterHit(tab: Tab, q: string, notes: NotesData | null, entries: Entry[]): string | undefined {
  const n = q.trim().toLowerCase();
  const own: { id: string }[] = tab === "notes" ? notes?.notes ?? [] : tab === "inbox" ? notes?.inbox ?? [] : [];
  return (own.find((x) => namesId(x.id, n, true)) ?? exactHit(entries, q))?.id;
}

// blind10 5: the pane scrolls to the Notes section only for the entry a group row asked
// for (`pending`), not for a link followed inside the pane
export const notesTarget = (pending: string | null, e: string | null): boolean => pending !== null && pending === e;

// the `group by item` toggle; turning it on drops the `(no link)` filter that the `no item`
// row set, so grouping shows every item again (blind10 4)
export function groupToggle(r: Route): Partial<Route> {
  return r.group ? { group: false } : { group: true, link: r.link.filter((x) => x !== NONE) };
}

// the inbox tab's status filter: the route's, else pending (none while searching, as on the list tab)
export const itemStatus = (r: Route): string[] =>
  r.istatus ?? (r.q.trim() ? [] : DEFAULT_ITEM_STATUS);

// the inbox tab's rows: status, type and search; pending, migrated, dismissed, then newest first
export function itemRows(inbox: InboxItem[], r: Route): InboxItem[] {
  const st = itemStatus(r);
  const ty = r.itype;
  const rank = (it: InboxItem): number => ITEM_STATUSES.indexOf(it.status);
  return inbox
    .filter(
      (it) =>
        (st.length === 0 || st.includes(it.status)) &&
        (ty.length === 0 || ty.includes(it.type)) &&
        hit(it.id, [it.title, it.text], r),
    )
    .sort((a, b) => rank(a) - rank(b) || byTime(b.updated, a.updated) || Number(b.id.slice(2)) - Number(a.id.slice(2)));
}
