// which entries the list holds, and in what order
import { entryDay, labelOf, namesEntry, namesId, nat, shownStatus } from "@/lib/entry";
import { backlinks, parseLinks } from "@/lib/links";
import type { Route, SortKey } from "@/lib/route";
import type { Entry, Ledger } from "@/lib/types";

export const NONE = "-"; // filter token for an empty owner / stage

// crit3 m10: the row the pane moves to when row `id` goes away (a removed note): the next
// one, else the one before, else none
export function neighbour(rows: { id: string }[], id: string): string | null {
  const i = rows.findIndex((r) => r.id === id);
  return i < 0 ? null : rows[i + 1]?.id ?? rows[i - 1]?.id ?? null;
}

// the one text for what id mode matches (the switches in "More filters")
export const idHint = (exact: boolean): string =>
  `ids and labels match ${exact ? "whole" : "by prefix"}`;

// the search box placeholder; `exact` belongs to id mode
export const searchPlaceholder = (idOnly: boolean, exact: boolean): string =>
  !idOnly ? "search id, title, desc, note..." : exact ? "whole ids and labels" : "id or label prefixes";

// idOnly: the query is a list of ids / labels (split on spaces and commas);
// an entry matches when its id or label starts with a term (equals it with `exact`).
// Else a text in what the list holds; the server looks in the rest (`Found`).
export function matches(e: Entry, q: string, idOnly = false, exact = false): boolean {
  const n = q.trim().toLowerCase();
  if (!n) return true;
  if (idOnly) {
    return parseLinks(n).some((t) => namesEntry(e, t, exact));
  }
  const hay = [e.id, ...(e.about ?? []), e.title, e.written, e.extra.legacy_id];
  return hay.some((h) => typeof h === "string" && h.toLowerCase().includes(n));
}

// What the server found in the texts, files and commits, which the list does not hold: an
// entry in `text` fits as one whose title holds the search text; `exact` alone decides what
// fits the fields File and Commit, null = no answer yet
export type Found = { text: string[]; exact: string[] | null };

const MOST_TEXT = 500; // characters that the server takes

const given = (key: string, v: string): string[] =>
  v.trim() ? [`${key}=${encodeURIComponent(v.trim().slice(0, MOST_TEXT))}`] : [];

// the two questions behind Found, as addresses for fetchMatch; "" = nothing to ask
export const textQuery = (r: Route): string => (r.idOnly ? "" : given("text", r.q).join("&"));

export const exactQuery = (r: Route): string =>
  [...given("file", r.file), ...(r.file.trim() && r.file === r.whole ? ["whole=1"] : []), ...given("commit", r.commit)].join("&");

// the entry links to the id `want` or is linked from it, as the pane's "links" and
// "linked from" show them; the entry `want` itself is not in the list
function isLinked(e: Entry, back: Map<string, string[]>, want: string): boolean {
  if (!want.trim()) return true;
  const is = (id: string): boolean => namesId(id, want, true);
  return !is(e.id) && (e.links.some(is) || (back.get(e.id) ?? []).some(is));
}

// created on the days from ... to (both included, "" = open end), the day as the viewer shows it
function madeIn(e: Entry, from: string, to: string): boolean {
  if (!from && !to) return true;
  const d = entryDay(e);
  return d !== "" && (!from || d >= from) && (!to || d <= to);
}

// an exact field of "More filters" is in use
const exactFields = (r: Route): boolean => [r.commit, r.file, r.linked, r.from, r.to].some((v) => v.trim() !== "");

// a filter of the filter row is in use: what "clear" empties
export const filtered = (r: Route): boolean =>
  r.status !== null || r.idOnly || exactFields(r) || [r.type, r.stage, r.owner].some((v) => v.length > 0);

// what a new search text empties: the exact fields, which the row does not show as such
export const NEW_SEARCH: Partial<Route> = { commit: "", file: "", linked: "", from: "", to: "" };

export const NO_FILTERS: Partial<Route> = {
  status: null, type: [], stage: [], owner: [], file: "", commit: "", linked: "", from: "", to: "",
  idOnly: false, exact: false,
};

// What the row "Advanced search" does with the typed text: one with the form of a hash or
// of a path goes into its field, any other stays in the search field (`field` ""). A text
// with a blank inside is a question, not a path ("what changed in README.md").
export function advanced(text: string): { field: "commit" | "file" | ""; text: string } {
  const t = text.trim();
  const field = /^(?=.*[0-9])[0-9a-f]{7,40}$/i.test(t)
    ? "commit"
    : !/\s/.test(t) && (t.includes("/") || /\.[a-z]{1,5}$/i.test(t)) ? "file" : "";
  return { field, text: t };
}

function pick(sel: string[], v: string): boolean {
  return sel.length === 0 || sel.includes(v === "" ? NONE : v);
}

// the list's status filter when the route names none: the kit's open list (staged is
// work done but not landed; the red open badge does not count it)
export const DEFAULT_STATUS = ["open", "running", "staged"];

// logged once and never open: the open list has none of them
const NEVER_OPEN = ["decision", "event"];

// the status filter in force: the chosen one, else on the list without a search text, an
// exact field or a type that is never open the open list; null = every status
export function statusFilter(r: Route): string[] | null {
  const asked = r.q.trim() || exactFields(r) || r.type.some((t) => NEVER_OPEN.includes(t));
  return r.status ?? (r.tab === "list" && !asked ? DEFAULT_STATUS : null);
}

// the search's order decides the list: a text, no chosen sort, and not "Match ids only"
export const searchOrders = (r: Route): boolean =>
  r.tab === "list" && r.q.trim() !== "" && !r.idOnly && r.sort === "default" && !r.desc;

// `order`: every id the search found for this very text, in the order of its proposals
// (T-563, useProposals): they fit like the entries that hold the text
export function visible(l: Ledger, r: Route, order: string[] = [], found: Found = { text: [], exact: null }): Entry[] {
  const q = r.q.trim();
  const inText = new Set(found.text);
  const exact = exactQuery(r) ? new Set(found.exact) : null;
  const at = new Map<string, number>();
  if (q) order.forEach((id, i) => at.has(id) || at.set(id, i));
  const st = statusFilter(r);
  const back = backlinks(l);
  const out = l.entries.filter(
    (e) =>
      (st === null || st.length === 0 || st.includes(shownStatus(e))) &&
      (r.type.length === 0 || r.type.includes(e.type)) &&
      (r.stage.length === 0 || e.type !== "stage" || e.stage !== "") && // a stage entry is never "-" (see backlog)
      pick(r.stage, e.stage) &&
      pick(r.owner, e.owner) &&
      (!exact || exact.has(e.id)) &&
      isLinked(e, back, r.linked) &&
      madeIn(e, r.from, r.to) &&
      (matches(e, q, r.idOnly, r.exact) || at.has(e.id) || inText.has(e.id)),
  );
  // the sort (header click and menu alike) applies on the list and board tabs; the others keep the default order
  let s = r.tab === "list" || r.tab === "board" ? sortBy(sortDefault(out, l.types), r.sort, r.desc) : sortDefault(out, l.types);
  // the search's order, the rest behind it as it was
  if (searchOrders(r)) {
    const place = (e: Entry): number => at.get(e.id) ?? order.length;
    s = s.sort((a, b) => place(a) - place(b));
  }
  return pinExact(s, q);
}

// a click on column `col`: ascending, then descending, then the default order
export function clickSort<K extends string>(sort: K | "default", desc: boolean, col: K): { sort: K | "default"; desc: boolean } {
  if (sort !== col) return { sort: col, desc: false };
  return desc ? { sort: "default", desc: false } : { sort: col, desc: true };
}

// `es` is in default order; ties of a key keep it, also when descending; `default` descending reverses all
export function sortBy(es: Entry[], key: SortKey, desc: boolean): Entry[] {
  // the timestamp of the age / updated / created column; NaN when missing or unusable
  const stamp = (e: Entry): number =>
    Date.parse(
      key === "age" ? (e.status === "running" && e.started ? e.started : e.created)
        : key === "created" ? e.created : e.updated,
    );
  const pre = (id: string): string => id.slice(0, id.lastIndexOf("-"));
  const text = (f: (e: Entry) => string) => (a: Entry, b: Entry): number =>
    f(a).localeCompare(f(b), undefined, { numeric: true });
  const cmp: Record<SortKey, (a: Entry, b: Entry) => number> = {
    default: () => 0,
    id: (a, b) => pre(a.id).localeCompare(pre(b.id)) || num(a.id) - num(b.id),
    label: text(labelOf),
    type: text((e) => e.type),
    status: text(shownStatus),
    title: text((e) => e.title),
    owner: text((e) => e.owner),
    stage: text((e) => e.stage),
    age: (a, b) => stamp(b) - stamp(a), // ascending = youngest first (running: since it started)
    updated: (a, b) => stamp(a) - stamp(b),
    created: (a, b) => stamp(a) - stamp(b),
  };
  if (key === "default") return desc ? [...es].reverse() : [...es]; // its comparator ties everything
  const dated = key === "age" || key === "updated" || key === "created";
  // a missing timestamp sorts last in both directions
  const miss = (e: Entry): number => (dated && Number.isNaN(stamp(e)) ? 1 : 0);
  return [...es].sort((a, b) => miss(a) - miss(b) || (desc ? -1 : 1) * (miss(a) ? 0 : cmp[key](a, b)));
}

// an entry whose id or label equals the query (case-insensitive) goes first; stable otherwise
export function pinExact(es: Entry[], q: string): Entry[] {
  if (!q.trim()) return es;
  const exact = (e: Entry): boolean => namesEntry(e, q, true);
  return [...es.filter(exact), ...es.filter((e) => !exact(e))];
}

// the entry the query names exactly (case-insensitive): its id as written, else its
// label if only one entry has it, else its id with the dash left out
export function exactHit(es: Entry[], q: string): Entry | undefined {
  const n = q.trim().toLowerCase();
  if (!n) return undefined;
  const byLabel = es.filter((e) => labelOf(e).toLowerCase() === n);
  return (
    es.find((e) => e.id.toLowerCase() === n) ??
    (byLabel.length === 1 ? byLabel[0] : es.find((e) => namesId(e.id, n, true)))
  );
}

export function num(id: string): number {
  return Number(id.slice(id.lastIndexOf("-") + 1));
}

export function sortDefault(es: Entry[], types: Record<string, string>): Entry[] {
  const order: string[] = Object.keys(types);
  const rank = (e: Entry): number =>
    shownStatus(e) === "running" ? 0 : shownStatus(e) === "open" ? 1 : 2;
  const tIdx = (e: Entry): number => {
    const i = order.indexOf(e.type);
    return i < 0 ? order.length : i;
  };
  return [...es].sort(
    (a, b) => rank(a) - rank(b) || tIdx(a) - tIdx(b) || num(a.id) - num(b.id),
  );
}

export function facets(l: Ledger): { type: string[]; stage: string[]; owner: string[] } {
  const vals = (f: (e: Entry) => string): string[] => {
    const s = new Set(l.entries.map(f));
    const out = [...s].filter((v) => v !== "").sort(nat);
    return s.has("") ? [...out, NONE] : out;
  };
  const order: string[] = Object.keys(l.types);
  const type = [...new Set(l.entries.map((e) => e.type))].sort(
    (a, b) => {
      const ia = order.indexOf(a);
      const ib = order.indexOf(b);
      return (ia < 0 ? order.length : ia) - (ib < 0 ? order.length : ib) || nat(a, b);
    },
  );
  return { type, stage: vals((e) => e.stage), owner: vals((e) => e.owner) };
}
