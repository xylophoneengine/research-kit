// the address: the tabs, what the page shows and its `#/...` text
import { DAY_RE } from "@/lib/entry";
import { ID_ONLY } from "@/lib/links";

// the tabs in tab-bar order: the one list (B8); the tab bar, the type and parseRoute read it
export const TABS = ["overview", "list", "board", "stages", "timeline", "notes", "inbox"] as const;

export type Tab = (typeof TABS)[number] | "trace"; // the trace is a view with a tab only while it is open

export type Route = {
  root: string; // what the trace view shows: an entry id, a path or a commit; "" on every other tab
  tab: Tab; status: string[] | null; type: string[];
  stage: string[]; owner: string[]; q: string; idOnly: boolean; exact: boolean;
  sort: SortKey; desc: boolean; e: string | null;
  file: string; // "" = no file filter; else only entries with a path or ref that contains it
  // the path the "entries" link asked for: while `file` still is it, only that very path (DB-313)
  whole: string;
  // T-559: the other exact fields of "More filters", "" = not used; from / to: days YYYY-MM-DD
  commit: string; linked: string; from: string; to: string;
  // T-193: the notes tab's filters (author; a linked entry or stage) and the inbox tab's
  // (status, null = the default `pending`; type); own keys, so the ledger filters stay apart
  author: string[]; link: string[]; istatus: string[] | null; itype: string[];
  group: boolean; // the notes tab: rows are the linked entries (`group=item`), not the notes
  trace: string; // the trace lying over the page: its root, "" = none
  te: string | null; // the entry in the pane of that layer; `e` stays the page's own
};

// the table's columns (same names), then the two timestamps that have no column
export const SORT_KEYS = [
  "default", "id", "type", "status", "title", "owner", "stage", "age",
  "updated", "created",
] as const;

export type SortKey = (typeof SORT_KEYS)[number];

// what `default` means on each tab that has the sort menu (the one place for these texts)
export type SortTab = "list" | "board" | "stages";

export const DEFAULT_ORDER: Record<SortTab, string> = {
  list: "status (running, open, rest), then type, then id",
  board: "newest update first",
  stages: "oldest day first (imported date, else created), then id; no day last",
};

// The detail pane opens below the board (the columns need the width), at the right of
// every other tab (DB-90)
export const paneBelow = (tab: Tab): boolean => tab === "board";

function dec(v: string): string {
  try {
    return decodeURIComponent(v);
  } catch {
    return v; // malformed %-escape typed into the URL: keep it raw
  }
}

export function parseRoute(hash: string): Route {
  const body = hash.replace(/^#\/?/, "");
  const cut = body.indexOf("?");
  const path = cut < 0 ? body : body.slice(0, cut);
  const parts: string[] = cut < 0 ? [] : body.slice(cut + 1).split("&");
  // raw values, not URLSearchParams: lists use "," as separator and are
  // decoded per element
  const raw = (k: string): string | undefined => {
    for (const p of parts) {
      const i = p.indexOf("=");
      if ((i < 0 ? p : p.slice(0, i)) === k) return i < 0 ? "" : p.slice(i + 1);
    }
    return undefined;
  };
  const multi = (k: string): string[] =>
    (raw(k) ?? "").split(",").filter((s) => s !== "").map(dec);
  // `*` is how an older page wrote "all": no choice, as an empty one
  const facet = (k: string): string[] => (multi(k).includes("*") ? [] : multi(k));
  const status = raw("status");
  const istatus = raw("istatus");
  const eq = raw("e");
  // a day that does not exist ("2026-02-30", "yesterday") counts as none
  const day = (k: string): string => {
    const d = dec(raw(k) ?? "");
    return DAY_RE.test(d) && !Number.isNaN(Date.parse(d)) && new Date(d).toISOString().startsWith(d) ? d : "";
  };
  return {
    // the viewer opens on the overview; any other address without a tab name is the list's
    // (`#/T-5`, `#/?e=T-5`: old bookmarks)
    tab: path === "trace" ? path : TABS.find((t) => t === path) ?? (body === "" ? "overview" : "list"),
    root: path === "trace" ? dec(raw("root") ?? "") : "",
    status: !status ? null : status === "all" ? [] : facet("status"),
    type: facet("type"),
    stage: facet("stage"),
    owner: facet("owner"),
    q: dec(raw("q") ?? ""),
    idOnly: raw("idonly") === "1",
    exact: raw("exact") === "1",
    sort: SORT_KEYS.find((k) => k === raw("sort")) ?? "default",
    // an unknown sort falls back to the default order, and that is not turned round
    desc: raw("dir") === "desc" && SORT_KEYS.some((k) => k === (raw("sort") ?? "default")),
    e: eq ? dec(eq) : ID_ONLY.test(path.replace(/^e\//, "")) ? path.replace(/^e\//, "") : null, // `#/e/D-7` too
    file: dec(raw("file") ?? ""),
    whole: raw("whole") === "1" ? dec(raw("file") ?? "") : "",
    commit: dec(raw("commit") ?? ""),
    linked: dec(raw("linked") ?? ""),
    from: day("from"),
    to: day("to"),
    author: facet("author"),
    link: facet("link"),
    istatus: !istatus ? null : istatus === "all" ? [] : facet("istatus"),
    itype: facet("itype"),
    group: raw("group") === "item",
    trace: dec(raw("trace") ?? ""),
    te: raw("trace") && raw("te") ? dec(raw("te") as string) : null,
  };
}

export function formatRoute(r: Route): string {
  const enc = (a: string[]): string => a.map(encodeURIComponent).join(",");
  const p: string[] = [];
  if (r.tab === "trace" && r.root) p.push(`root=${encodeURIComponent(r.root)}`);
  if (r.status !== null) p.push(`status=${r.status.length ? enc(r.status) : "all"}`);
  if (r.type.length) p.push(`type=${enc(r.type)}`);
  if (r.stage.length) p.push(`stage=${enc(r.stage)}`);
  if (r.owner.length) p.push(`owner=${enc(r.owner)}`);
  if (r.q) p.push(`q=${encodeURIComponent(r.q)}`);
  if (r.idOnly) p.push("idonly=1");
  if (r.idOnly && r.exact) p.push("exact=1"); // exact belongs to id mode
  if (r.sort !== "default") p.push(`sort=${r.sort}`);
  if (r.desc) p.push("dir=desc");
  for (const k of ["file", "commit", "linked", "from", "to"] as const) {
    if (r[k]) p.push(`${k}=${encodeURIComponent(r[k])}`);
  }
  if (r.file && r.whole === r.file) p.push("whole=1"); // another text in File: parts again
  if (r.author.length) p.push(`author=${enc(r.author)}`);
  if (r.link.length) p.push(`link=${enc(r.link)}`);
  if (r.istatus !== null) p.push(`istatus=${r.istatus.length ? enc(r.istatus) : "all"}`);
  if (r.itype.length) p.push(`itype=${enc(r.itype)}`);
  if (r.group) p.push("group=item");
  if (r.e) p.push(`e=${encodeURIComponent(r.e)}`);
  if (r.trace) p.push(`trace=${encodeURIComponent(r.trace)}`);
  if (r.trace && r.te) p.push(`te=${encodeURIComponent(r.te)}`);
  return `#/${r.tab}${p.length ? "?" + p.join("&") : ""}`;
}

// last segment of the repo path; "/" or "" keep the path as is
export function projectName(repo: string): string {
  return repo.split(/[\\/]/).filter(Boolean).pop() ?? repo;
}
