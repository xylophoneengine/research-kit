// The search field's proposals while typing (T-554): ids and labels, then titles, then
// what GET /api/find (rk's own lookup, by meaning where it can) finds.
import { useEffect, useMemo, useState } from "react";
import { labelOf, type Entry } from "@/lib/ledger";

export type Group = { heading: string; rows: Entry[] };

const num = (e: Entry): number => Number(/\d+$/.exec(e.id)?.[0] ?? 0);

const MOST_IDS = 8;
const MOST_TITLES = 5;

// ids and labels that start with the text, also typed without the dash ("t55"); a bare
// number: that number of every type. The exact one first, then the highest number. In
// id mode with `exact` on, whole ids and labels only.
export function idRows(entries: Entry[], q: string, idOnly: boolean, exact: boolean): Entry[] {
  const n = q.trim().toLowerCase();
  if (!n) return [];
  const names = (e: Entry): string[] => [e.id.toLowerCase(), labelOf(e).toLowerCase()];
  const starts = (s: string): boolean =>
    s.startsWith(n) || (!n.includes("-") && s.replace("-", "").startsWith(n));
  const hit = (e: Entry): boolean => {
    if (idOnly && exact) return names(e).includes(n);
    const [id, label] = names(e);
    if (/^\d+$/.test(n)) return id.replace(/^\D+/, "") === n || label.startsWith(n);
    return starts(id) || starts(label);
  };
  const bare = (s: string): string => (n.includes("-") ? s : s.replace("-", ""));
  const own = (e: Entry): number => Number(names(e).map(bare).includes(n));
  return entries.filter(hit).sort((a, b) => own(b) - own(a) || num(b) - num(a) || a.id.localeCompare(b.id));
}

// A text meant as an id is not looked up by title or meaning: one that `ids` has rows
// for, or the letters of a type in this ledger with a number ("T-9999", a slip). Words
// of the same shape are looked up ("x64", "utf-8").
function isId(entries: Entry[], q: string, ids: Entry[]): boolean {
  const n = q.trim().toLowerCase();
  const kind = /^([a-z]+)-?\d+$/.exec(n)?.[1];
  if (kind && entries.some((e) => e.id.toLowerCase().startsWith(`${kind}-`))) return true;
  return ids.some(
    (e) =>
      /^([a-z]{1,4}-\d*|[a-z]{0,2}\d+)$/.test(n) || e.id.toLowerCase() === n || labelOf(e).toLowerCase() === n,
  );
}

// every typed word in the title or label, newest first
function titleRows(entries: Entry[], q: string, above: Entry[]): Entry[] {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return entries
    .filter((e) => {
      const hay = `${e.title} ${labelOf(e)} ${(e.about ?? []).join(" ")}`.toLowerCase();
      return !above.includes(e) && words.every((w) => hay.includes(w));
    })
    .sort((a, b) => b.created.localeCompare(a.created) || num(b) - num(a));
}

type Found = { q: string; ids: string[]; backend: string; error: string };

const PAUSE_MS = 250;

type Answer = { hits?: { id: string }[]; backend?: string; error?: string };

// a server without the route answers with a page, not with JSON
function answerOf(body: string): Answer {
  try {
    return JSON.parse(body) as Answer;
  } catch {
    return {};
  }
}

// GET /api/find, PAUSE_MS after the last key; "" asks nothing. `null` while it runs.
function useFind(q: string): Found | null {
  const [found, setFound] = useState<Found | null>(null);
  useEffect(() => {
    if (!q) return;
    let stale = false; // an answer to an older text is thrown away
    const ask = async (): Promise<void> => {
      let got: Found = { q, ids: [], backend: "", error: "" };
      try {
        const res = await fetch(`/api/find?q=${encodeURIComponent(q)}&limit=20`);
        const data = answerOf(await res.text());
        if (!res.ok || !data.hits) throw new Error(data.error ?? `HTTP ${res.status}`);
        got = { ...got, ids: data.hits.map((h) => h.id), backend: data.backend ?? "" };
      } catch (err) {
        got.error = err instanceof Error ? err.message : String(err);
      }
      if (!stale) setFound(got);
    };
    const timer = setTimeout(() => void ask(), PAUSE_MS);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [q]);
  return q && found?.q === q ? found : null;
}

const NONE_FOUND: string[] = []; // one array, so that the views do not compute anew

// the three groups for `text` (empty ones left out); `on` false: nothing is asked. For the
// views behind the field (T-563): `meant`, the ids of GET /api/find for this text, and
// `order`, every id in the order of the groups, uncut
export function useProposals(
  entries: Entry[],
  text: string,
  idOnly: boolean,
  exact: boolean,
  on: boolean,
): { groups: Group[]; searching: boolean; error: string; meant: string[]; order: string[] } {
  const q = on ? text.trim() : "";
  const [allIds, allTitles, words] = useMemo(() => {
    const all = idRows(entries, q, idOnly, exact);
    const words = !idOnly && !isId(entries, q, all.slice(0, MOST_IDS));
    return [all, words ? titleRows(entries, q, all.slice(0, MOST_IDS)) : [], words];
  }, [entries, q, idOnly, exact]);
  const asked = words && q.length >= 3 ? q.slice(0, 200) : "";
  const found = useFind(asked);
  const meantIds = found?.ids ?? NONE_FOUND;
  // "Match ids only" keeps the list's own order
  const order = useMemo(
    () => (idOnly ? NONE_FOUND : [...[...allIds, ...allTitles].map((e) => e.id), ...meantIds]),
    [idOnly, allIds, allTitles, meantIds],
  );
  const ids = allIds.slice(0, MOST_IDS);
  const titles = allTitles.slice(0, MOST_TITLES);
  const above = new Set([...ids, ...titles].map((e) => e.id));
  const byId = new Map(entries.map((e) => [e.id, e]));
  // a hit the loaded ledger does not have yet is left out
  const byMeaning = meantIds.flatMap((id) => (above.has(id) ? [] : byId.get(id) ?? [])).slice(0, 8);
  const groups = [
    { heading: "ids", rows: ids },
    { heading: "titles", rows: titles },
    { heading: found?.backend.includes("+vec") ? "by meaning" : "by words", rows: byMeaning },
  ].filter((g) => g.rows.length > 0);
  return { groups, searching: asked !== "" && !found, error: found?.error ?? "", meant: meantIds, order };
}
