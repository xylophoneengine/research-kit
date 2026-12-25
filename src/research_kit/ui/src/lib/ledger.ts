// one file an entry changed (the kit's `files`, D2): `old` only for status R; add and
// del are -1 for a binary file; `commit` is the short hash for a `--commit` entry
export type FileChange = {
  path: string; old: string; status: "A" | "M" | "D" | "R"; add: number; del: number; commit: string;
};
// what the list (GET /api/entries) says of an entry; what is empty is left out of the second half
export type Entry = {
  // cutTitles: the title as written where `title` differs, and the ids that left it
  written?: string; about?: string[];
  id: string; type: string; title: string; status: string;
  owner: string; stage: string; links: string[];
  created: string; updated: string;
  extra: Record<string, string | boolean>; // only the keys that the page reads outside the opened entry
  shown?: string; // the kit's status to display (an open entry of a planned stage: planned); see shownStatus
  started?: string;
  claim?: string; // full session id, empty when unclaimed
  unclaimed?: string; // an open stage rk stage-unclaim freed: the old holder's session id (0.2.10)
  text?: "desc" | "note"; // which text about it there is to ask for (see `about`)
  status_at?: string; // when it got its status; none for one that an import brought with it
  opened_at?: string; // when a planned stage was opened
  released_at?: string; // the moment of a release that has no date of its own
};
// an opened entry (GET /api/entry)
export type FullEntry = Entry & {
  note: string; refs: string[];
  // from a kit with human descriptions and file tracing (0.2.8); absent in older ledgers
  desc?: string; files?: FileChange[]; branch?: string; commits?: string[];
};
export type Ev = {
  ts: string; who: string; ev: "add" | "set" | "claim" | "renumber";
  id: string; f: Record<string, unknown>;
  kit?: string; sid?: string; rules?: Record<string, string>;
  held?: string; // a claim that was given up: the session that had it, "" for none
};
export type Ledger = {
  repo: string; entries: Entry[];
  types: Record<string, string>;
  // from the kit: planned stage ids in queue order and their `~NN` strings;
  // missing from an older kit
  plan?: { queue: string[]; forecast: Record<string, string> };
};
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
  "default", "id", "label", "type", "status", "title", "owner", "stage", "age",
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

export const NONE = "-"; // filter token for an empty owner / stage
// A facet list that holds ALL means "all, also what comes later": it restricts nothing.
// Only `Filters` reads the raw list (to show the checks); everyone else reads `narrowed`.
export const ALL = "*";
export function narrowed(sel: string[]): string[] {
  return sel.includes(ALL) ? [] : sel;
}
export const STATUSES = ["open", "running", "staged", "done", "dropped", "superseded", "shelved", "planned"];

// the default column order; the hand order (normOrder) is a permutation of it
export const BOARD_COLS = ["running", "open", "staged", "planned", "deferred", "done", "shelved", "superseded", "dropped"];

// The column order from a stored value: its known columns once each in stored order,
// then the ones it lacks in default order; anything but an array counts as none.
export function normOrder(v: unknown): string[] {
  const got = Array.isArray(v) ? v.filter((c, i): c is string => BOARD_COLS.includes(c) && v.indexOf(c) === i) : [];
  return [...got, ...BOARD_COLS.filter((c) => !got.includes(c))];
}

// `order` with `col` swapped with its neighbour among the `shown` columns (in order's
// order) on side `dir`; unchanged at the edge, so a hidden column never eats a click.
export function moveCol(order: string[], col: string, dir: -1 | 1, shown: string[]): string[] {
  const other = shown[shown.indexOf(col) + dir];
  if (other === undefined || !order.includes(col)) return order;
  const out = [...order];
  out[order.indexOf(col)] = other;
  out[order.indexOf(other)] = col;
  return out;
}

// `order` with `col` dragged onto `onto`: it takes that column's place, the ones
// between shift by one.
export function dropCol(order: string[], col: string, onto: string): string[] {
  if (col === onto || !order.includes(col) || !order.includes(onto)) return order;
  const out = order.filter((c) => c !== col);
  out.splice(order.indexOf(onto), 0, col);
  return out;
}

// A board card's stage chip and dimming: the stage of the entry (a stage card is its
// own), its id as the chip (`S-5`), its title for the chip's tooltip, whether it is
// planned (dashed chip) and whether it is planned or shelved (dimmed card). No stage
// (backlog): no chip, not dimmed.
export function cardStage(
  e: Entry,
  stages: Map<string, Entry>,
): { chip: string; stageTitle: string; planned: boolean; dim: boolean } {
  const st = e.type === "stage" ? e : stages.get(e.stage);
  if (!st) return { chip: "", stageTitle: "", planned: false, dim: false };
  const s = shownStatus(st);
  return { chip: st.id, stageTitle: st.title, planned: s === "planned", dim: s === "planned" || s === "shelved" };
}

// the word before a board card's date, by column; every other column is "closed"
const DATE_WORD: Record<string, string> = {
  open: "created", planned: "created", deferred: "created", running: "started", staged: "staged",
};

// A board card's date line, "<word> YYYY-MM-DD": created (open, planned, deferred),
// started, staged, or closed (done, dropped, shelved, superseded), the day it got the
// column's status (`status_at`). An entry shown with its stage's status (open in a shelved
// stage) takes the stage's day. Without one (an import, a claimed stage: it shows running
// and is stored open) the day it was created (entryDay), for a running one its `started`.
export function cardDate(e: Entry, stages: Map<string, Entry>): string {
  const word = DATE_WORD[boardCol(e)] ?? "closed";
  const shown = shownStatus(e);
  const src = shown !== e.status ? (stages.get(e.stage) ?? e) : e;
  const at = src.status === shown ? tsDay(src.status_at ?? "") : "";
  const day = word === "created" ? entryDay(e) : at || (word === "started" && tsDay(e.started ?? "")) || entryDay(e);
  return day ? `${word} ${day}` : word;
}

// The status shown for an entry (badge, filter, counts, board, sort): the kit's
// `shown`, which differs from `status` for an open entry in a planned or shelved
// stage; `status` when the kit sends none. Nothing is inherited here.
export function shownStatus(e: Entry): string {
  return e.shown ?? e.status;
}

// A session id as short as rk shows it (core/model.py `sid_token`, D-497): an opencode id
// (`ses_` and 8 or more letters or digits) gives its last 8 characters, its head is
// the same for every session; any other id gives its first 8.
export function shortSid(sid: string): string {
  return /^ses_[0-9A-Za-z]{8,}$/.test(sid) ? sid.slice(-8) : sid.slice(0, 8);
}

export function shownLabel(e: Entry): string {
  const status = shownStatus(e);
  return e.claim ? `${status} ${shortSid(e.claim)}` : status;
}

// [status, entries shown with it] for each status in STATUSES that has entries
export function statusCounts(es: Entry[]): [string, number][] {
  return STATUSES.map((s): [string, number] => [s, es.filter((e) => shownStatus(e) === s).length]).filter(
    ([, n]) => n > 0,
  );
}

// Board column of an entry: its shown status, except that an open or running
// `deferred` entry goes to the "deferred" column (it is parked, not open).
export function boardCol(e: Entry): string {
  const s = shownStatus(e);
  return e.type === "deferred" && (s === "open" || s === "running") ? "deferred" : s;
}

// Board columns that are off until the user switches them on by hand
export const BOARD_FOLDED = ["shelved", "dropped", "superseded"];

// Is board column `col` shown? A hand choice (`choice[col]`) wins; else the default:
// off for BOARD_FOLDED, on for `planned` only when `planned` (the entries of the whole
// ledger shown as planned, before any filter) is above 0, on for every other column.
export function colShown(col: string, planned: number, choice: Record<string, boolean>): boolean {
  const c = choice[col];
  if (c !== undefined) return c;
  if (BOARD_FOLDED.includes(col)) return false;
  return col === "planned" ? planned > 0 : true;
}

// The hand choices an old stored value (the array of hidden columns) stands for: of
// BOARD_FOLDED a column missing from it was switched on, of the other columns one in
// it was switched off. `planned` missing is no choice (it was on by default).
export function choiceFromFolded(folded: string[]): Record<string, boolean> {
  const out: Record<string, boolean> = {};
  for (const c of BOARD_COLS) {
    if (BOARD_FOLDED.includes(c)) {
      if (!folded.includes(c)) out[c] = true;
    } else if (folded.includes(c)) {
      out[c] = false;
    }
  }
  return out;
}

// The detail pane opens below the board (the columns need the width), at the right of
// every other tab (DB-90)
export const paneBelow = (tab: Tab): boolean => tab === "board";

export const ID_ONLY = /^[A-Z]{1,3}-[1-9][0-9]*$/;
const ID_TOKEN = /\b[A-Z]{1,3}-[1-9][0-9]*\b/g;

export async function fetchJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, { cache: "no-store", ...init });
  const text = await res.text();
  if (!res.ok) {
    let msg = text;
    // rk was updated while the server ran on, and it hands out the new page
    const older = "this viewer runs an older rk: end it and start rk ui again";
    try {
      const j: unknown = JSON.parse(text); // server sends {"error": "..."}
      if (j && typeof j === "object" && "error" in j) msg = String(j.error);
      if (msg.startsWith("want a JSON object with exactly")) msg = older; // it knows other fields
    } catch {
      // not JSON: the raw text; a 404 of that kind: the server does not know the address
      if (res.status === 404) msg = older;
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return JSON.parse(text) as T;
}

// T-563: a title that starts with another entry's id looks like that entry's. Ids at the start,
// before a colon and a blank among the first 40 characters, move: with the colon right behind
// them they leave for `about` ("DB-268: x" -> "x"); with words between they go behind the words,
// where nothing is lost ("DF-8 dropped: x" -> "dropped (DF-8): x"). Words that begin with a
// bracket, hold no letter or hold an id leave the title whole. inputs.py `title_lead` has the
// same rule.
// Only the kit's own prefixes: "UTF-8: x" is no id, and the ids of a type that a project adds
// are left whole.
const PREFIX = "(?:T|D|DF|F|DB|H|S|E)";
const ONE_ID = `${PREFIX}-[0-9]+(?![0-9A-Za-z_-])`;
const LEAD = new RegExp(
  `^${ONE_ID}(?:\\s*\\.\\.\\s*(?:${PREFIX}-)?[0-9]+(?![0-9A-Za-z_-])|(?:\\s*[,/+]\\s*|\\s+and\\s+|\\s+)${ONE_ID})*`,
);
const HOLDS_ID = new RegExp(`\\b${ONE_ID}`);
const MOST_ABOUT = 20;

export function ownTitle(title: string): { title: string; about: string[] } {
  const whole = { title, about: [] };
  const lead = LEAD.exec(title)?.[0];
  const colon = title.search(/:\s/);
  if (!lead || colon < 0 || colon >= 40 || !/^[:\s]/.test(title.slice(lead.length))) return whole;
  const words = title.slice(lead.length, colon).trim();
  const after = title.slice(colon + 1).trim();
  if (!/[\p{L}\p{N}]/u.test(after)) return whole;
  if (words) {
    // an id among the words: the bracket would read as its gloss
    if (/^[([{]/.test(words) || !/\p{L}/u.test(words) || HOLDS_ID.test(words)) return whole;
    return { title: `${words} (${lead})${title.slice(colon)}`, about: [] };
  }
  const about: string[] = [];
  let kind = "", last = 0;
  for (const [, range, prefix = kind, number] of lead.matchAll(/(\.\.\s*)?([A-Z]{1,3}-)?([0-9]+)/g)) {
    const to = Number(number);
    const from = range && prefix === kind && to > last ? last + 1 : to;
    for (let n = from; n <= to && about.length < MOST_ABOUT; n++) about.push(prefix + (n === to ? number : n));
    kind = prefix;
    last = to;
  }
  return { title: after, about: [...new Set(about)] };
}

// every object of a payload that has a title gets its own one; where that differs, `written`
// keeps the title as written and `about` holds the ids that left it. The events stay as
// written: they are the history.
export function cutTitles<T>(v: T): T {
  if (Array.isArray(v)) return v.map(cutTitles) as T;
  if (!v || typeof v !== "object") return v;
  const o: Record<string, unknown> = Object.fromEntries(
    Object.entries(v).map(([k, x]) => [k, k === "events" ? x : cutTitles(x)]),
  );
  if (typeof o.title === "string") {
    const own = ownTitle(o.title);
    if (own.title !== o.title) {
      o.written = o.title;
      o.title = own.title;
      if (own.about.length) o.about = own.about;
    }
  }
  return o as T;
}

// the list: every entry without its texts, files and events, which are asked for one by one
export function fetchEntries(): Promise<Ledger> {
  return fetchJson<Ledger>("/api/entries").then(cutTitles);
}

export type Opened = { entry: FullEntry; events: Ev[] }; // its own events, the earliest first
export function fetchEntry(id: string): Promise<Opened> {
  return fetchJson<Opened>("/api/entry?id=" + encodeURIComponent(id)).then(cutTitles);
}

export type LogLine = Ev & { day: string }; // the day it stands under; `f` is empty for an `add`
export type LogPiece = { events: LogLine[]; total: number };
const MOST_LINES = 1000; // the server gives no more at once

// the first `n` lines of the log; `ids`: only those of these entries, null = of all
export async function fetchLog(ids: string[] | null, n: number, oldest: boolean): Promise<LogPiece> {
  // ponytail: the ids stand in the address, which the server takes up to 64 KB (about 8000 ids);
  // a filter that leaves more gets its error text. Send the filters themselves when a ledger gets there
  const of = `order=${oldest ? "oldest" : "newest"}${ids ? `&ids=${ids.join(",")}` : ""}`;
  const out: LogPiece = { events: [], total: 0 };
  do {
    const limit = Math.min(MOST_LINES, n - out.events.length);
    const got = await fetchJson<LogPiece>(`/api/log?skip=${out.events.length}&limit=${limit}&${of}`);
    out.events.push(...got.events);
    out.total = got.total;
    if (got.events.length < limit) break;
  } while (out.events.length < n);
  return out;
}

// the ids of the entries that hold what `query` names (`text`, `file`, `whole`, `commit`)
export function fetchMatch(query: string): Promise<string[]> {
  return fetchJson<{ ids: string[] }>("/api/match?" + query).then((got) => got.ids);
}

// B1: GET /api/head, the server's stamp of the files behind the ledger and the notes
export type Head = { ledger: string; notes: string };
// a probe that has not answered after this long counts as failed (DB-188 F4)
export const HEAD_TIMEOUT_MS = 5000;
export function fetchHead(ms: number = HEAD_TIMEOUT_MS): Promise<Head> {
  return fetchJson<Head>("/api/head", { signal: AbortSignal.timeout(ms) });
}

// The poll's probe (B1): one at a time; a hidden page is not probed, except the `first`
// probe (the first load, also in a tab opened in the background). `apply` gets the
// answer, null for a failed or timed-out probe; the probe is free again either way
// (DB-188 F4: fetchHead times out, so a probe always ends).
export function makeProbe(
  head: () => Promise<Head>,
  apply: (got: Head | null) => void,
  visible: () => boolean,
): (first?: boolean) => Promise<void> {
  let busy = false;
  return (first = false) => {
    if (busy || (!first && !visible())) return Promise.resolve();
    busy = true;
    // DB-191: a head() that throws at once (no AbortSignal.timeout) is a failed probe too
    return new Promise<Head>((ok) => ok(head()))
      .then(apply, () => apply(null))
      .finally(() => {
        busy = false;
      });
  };
}

// the poll's memory: the last stamp seen, whether the last probe failed, and for a part
// whose reload failed the probes left before it is fetched again (DB-192)
export type LiveState = { last: Head | null; down: boolean; retry: Partial<Record<keyof Head, number>> };
export const LIVE_START: LiveState = { last: null, down: false, retry: {} };
const BOTH: (keyof Head)[] = ["ledger", "notes"];
// a part whose reload failed is fetched again on every 3rd probe (6 s), sooner when its
// stamp changes; not on every probe, which would refetch the whole list every 2 s
export const RETRY_PROBES = 3;

// One poll step: what to fetch again after probe answer `got` (null: the probe failed).
// The first answer loads both; then only a part whose stamp changed, or whose failed
// reload is due again. A failed probe loads both once (their errors show; the first time
// it is the page's first load), and the first answer after it loads both again (clears
// the errors).
// ponytail: that is two full loads for one timed-out probe on a busy server (DB-192
// L3); fine for a local single-user server. Fix if it hurts: a probe failing alone
// (not the data) could load nothing while `last` is known.
export function nextLoad(s: LiveState, got: Head | null): { state: LiveState; load: (keyof Head)[] } {
  if (got === null) return { state: { ...s, down: true, retry: s.down ? s.retry : {} }, load: s.down ? [] : BOTH };
  const all = s.last === null || s.down;
  const retry: LiveState["retry"] = {};
  const load = BOTH.filter((k) => {
    const left = s.retry[k];
    if (all || got[k] !== s.last?.[k] || (left !== undefined && left <= 1)) return true;
    if (left !== undefined) retry[k] = left - 1;
    return false;
  });
  return { state: { last: got, down: false, retry }, load };
}

// DB-188 F3: a reload of part `k` failed: fetch it again after RETRY_PROBES probes even
// when the files did not change (DB-192: not on every probe)
export function loadFailed(s: LiveState, k: keyof Head): LiveState {
  return s.last ? { ...s, retry: { ...s.retry, [k]: RETRY_PROBES } } : s;
}

export type DiffResponse = {
  id: string;
  source: "commits" | "branch" | "none";
  files: { commit: string; header: string; patch: string; truncated: boolean }[];
  missing: string[];
  note: string;
};

export function fetchDiff(id: string): Promise<DiffResponse> {
  return fetchJson<DiffResponse>("/api/diff?id=" + encodeURIComponent(id));
}

// ---- viewer notes and inbox (DF-3): GET /api/notes, the four POST routes ----------
// one line of a note's or item's store, as the kit folds it
export type StoreEv = { ts: string; who: string; ev: string; f: Record<string, unknown> };
// a live note; author "user" = written in the viewer, any other name = an agent (rk note add)
export type Note = {
  id: string; text: string; links: string[]; author: string;
  created: string; updated: string; history: StoreEv[];
  maybe?: string[][]; // two entries had the number it names (T-501): the ids of both, a list for each number
};
export type InboxItem = {
  id: string; type: string; title: string; text: string; links: string[];
  status: "pending" | "migrated" | "dismissed"; entry: string; // entry: the id it became
  created: string; updated: string; history: StoreEv[]; maybe?: string[][];
};
export type NotesData = { notes: Note[]; inbox: InboxItem[] };
export const USER = "user";
export const ITEM_TYPES = ["debt", "task", "deferred", "fetch"] as const;
export type NotesRoute =
  | "/api/notes/add" | "/api/notes/edit" | "/api/notes/remove" | "/api/inbox/add" | "/api/inbox/withdraw";

// D-210: the ids entry `id` supersedes, directly or down a chain, nearest first (the
// kit's `superseded_by` on each old entry); their notes show on `id` too
export function supersededBy(entries: Entry[], id: string): string[] {
  const out: string[] = [];
  for (let i = -1; i < out.length; i++) {
    const cur = i < 0 ? id : out[i];
    for (const e of entries) {
      if (e.extra.superseded_by === cur && e.id !== id && !out.includes(e.id)) out.push(e.id);
    }
  }
  return out;
}

// B4: the supersede chain through entry `id`, oldest first, ending with the one in force
// (nothing supersedes it): back along `supersedes`, on along `superseded_by` (rk supersede
// writes one id each). Just [id] outside a chain; a hand-made loop stops at the repeat.
export function supersedeChain(idx: Map<string, Entry>, id: string): string[] {
  const out = [id];
  const walk = (k: "supersedes" | "superseded_by", add: (x: string) => void): void => {
    for (let v = idx.get(id)?.extra[k]; typeof v === "string" && v && !out.includes(v); v = idx.get(v)?.extra[k]) add(v);
  };
  walk("supersedes", (x) => out.unshift(x));
  walk("superseded_by", (x) => out.push(x));
  return out;
}

// DB-190: what the chain row says of its last entry: "in force", except that a dropped
// one is not (it says "dropped"); a last id the ledger does not hold stays "in force"
export function chainEnd(idx: Map<string, Entry>, chain: string[]): string {
  return idx.get(chain[chain.length - 1])?.status === "dropped" ? "dropped" : "in force";
}

export function fetchNotes(): Promise<NotesData> {
  return fetchJson<NotesData>("/api/notes");
}

// a write; the server answers with the GET /api/notes body after it. The browser adds
// Origin and Sec-Fetch-Site, which the server's write guard checks.
export function postNotes(path: NotesRoute, body: Record<string, unknown>): Promise<NotesData> {
  return fetchJson<NotesData>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// newest first (created), the higher id first on a tie
export function newestFirst(notes: Note[]): Note[] {
  const k = (n: Note): number => Number(n.id.slice(2));
  return [...notes].sort((a, b) => b.created.localeCompare(a.created) || k(b) - k(a));
}

// DB-125: a notes or inbox table sorted by one column's text (numbers by value, `N-2`
// before `N-10`); ties keep the incoming order; `key` null: the incoming order
export function sortRows<T>(rows: T[], key: ((r: T) => string) | null, desc: boolean): T[] {
  if (!key) return [...rows];
  return [...rows].sort((a, b) => (desc ? -1 : 1) * key(a).localeCompare(key(b), undefined, { numeric: true }));
}

// the ids typed into a links field: split on spaces and commas
export function parseLinks(s: string): string[] {
  return s.split(/[\s,]+/).filter(Boolean);
}

// why an item was dismissed: its dismiss line's note
export function dismissReason(it: InboxItem): string {
  const f = it.history.find((h) => h.ev === "dismiss")?.f;
  return typeof f?.note === "string" ? f.note : "";
}

const pad = (n: number): string => String(n).padStart(2, "0");

// local time "YYYY-MM-DD HH:MM"; a date-only or unparsable value stays as is (the detail panes)
export function fmtTs(ts: string): string {
  if (/^\d{4}-\d{2}-\d{2}$/.test(ts)) return ts;
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// the local day "YYYY-MM-DD" of a timestamp (fmtTs, the detail pane's clock; DB-189: not the
// day of whoever wrote it); "" when `ts` is no timestamp or day
export function tsDay(ts: string): string {
  const d = fmtTs(ts).slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(d) ? d : "";
}

// ---- the notes and inbox tabs (T-193): rows and filters as on the list tab ----------
export const ITEM_STATUSES: InboxItem["status"][] = ["pending", "migrated", "dismissed"];
export const DEFAULT_ITEM_STATUS = ["pending"]; // the inbox tab's status filter when none is set
export const firstLine = (s: string): string => s.split("\n", 1)[0];

// the search box on a note or item: id mode as `matches` (id prefixes, exact: whole ids), else text
function hit(id: string, texts: string[], r: Route): boolean {
  const n = r.q.trim().toLowerCase();
  if (!n) return true;
  if (r.idOnly) {
    const lid = id.toLowerCase();
    return n.split(/[\s,]+/).filter(Boolean).some((t) => (r.exact ? lid === t : lid.startsWith(t)));
  }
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

// the notes tab's rows: author, link (an entry or a stage) and search, newest first
export function noteRows(notes: Note[], entries: Map<string, Entry>, r: Route): Note[] {
  const by = narrowed(r.author);
  const ln = narrowed(r.link);
  return newestFirst(notes).filter(
    (n) =>
      (by.length === 0 || by.includes(n.author)) &&
      (ln.length === 0 || linkKeys(n, entries).some((k) => ln.includes(k))) &&
      hit(n.id, [n.author, n.text], r),
  );
}

// by text, a number in it by its value; ids so stand by type, then by number: D-9, D-10, DB-1, T-2
export const nat = (a: string, b: string): number => a.localeCompare(b, undefined, { numeric: true });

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
export function keptSelection(tab: Tab, e: string | null, notes: NotesData | null, ids: Set<string>): string | null {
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
  return (own.find((x) => x.id.toLowerCase() === n) ?? exactHit(entries, q))?.id;
}

// crit3 m10: the row the pane moves to when row `id` goes away (a removed note): the next
// one, else the one before, else none
export function neighbour(rows: { id: string }[], id: string): string | null {
  const i = rows.findIndex((r) => r.id === id);
  return i < 0 ? null : rows[i + 1]?.id ?? rows[i - 1]?.id ?? null;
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
  const st = narrowed(itemStatus(r));
  const ty = narrowed(r.itype);
  const rank = (it: InboxItem): number => ITEM_STATUSES.indexOf(it.status);
  return inbox
    .filter(
      (it) =>
        (st.length === 0 || st.includes(it.status)) &&
        (ty.length === 0 || ty.includes(it.type)) &&
        hit(it.id, [it.title, it.text], r),
    )
    .sort((a, b) => rank(a) - rank(b) || b.updated.localeCompare(a.updated) || Number(b.id.slice(2)) - Number(a.id.slice(2)));
}

// the Diff tab fetches when it opens with nothing loaded yet or after a failed fetch
// (a retry, DB-108 F8); a loaded diff stays until diffKey changes
export function loadDiff(tab: string, status: "loading" | "error" | "ready" | undefined): boolean {
  return tab === "diff" && (status === undefined || status === "error");
}

// the stored diff state while it belongs to the current diffKey; after a change it is
// gone and the Diff tab loads afresh, while the detail pane (a Notes draft, the open
// tab) stays mounted (blind8 v2 1)
export function diffNow<T>(stored: { key: string; state: T } | undefined, key: string): T | undefined {
  return stored?.key === key ? stored.state : undefined;
}

// what the entry's diff is made of: a ledger reload that changes it (a new commit, a
// branch, files) gives a fresh Diff tab (DB-108 F8)
export function diffKey(e: FullEntry): string {
  return JSON.stringify([e.commits ?? [], e.branch ?? "", (e.files ?? []).map((f) => [f.path, f.old, f.commit])]);
}

export function diffLineClass(line: string): "add" | "del" | "hunk" | "meta" | "context" {
  if (/^(diff --git |index |--- |\+\+\+ )/.test(line)) return "meta";
  if (line.startsWith("@@")) return "hunk";
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "del";
  return "context";
}

// One file of a diff for its bar and body: the path, from git's "+++ b/" line (a removed
// file: "--- a/"), else git's whole head line; the lines added and removed; the lines to
// show, without the head lines that only repeat the path.
export function diffParts(header: string, patch: string): { path: string; add: number; del: number; lines: string[] } {
  const all = patch.split("\n");
  const at = all.findIndex((l) => l.startsWith("@@"));
  const head = at < 0 ? all : all.slice(0, at);
  const body = at < 0 ? [] : all.slice(at);
  const named = (re: RegExp): string | undefined => head.map((l) => re.exec(l)?.[1]).find(Boolean);
  return {
    path: named(/^\+\+\+ b\/(.+?)\t?$/) ?? named(/^--- a\/(.+?)\t?$/) ?? header,
    add: body.filter((l) => l.startsWith("+")).length,
    del: body.filter((l) => l.startsWith("-")).length,
    lines: [...head.filter((l) => diffLineClass(l) !== "meta"), ...body],
  };
}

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
    status: !status ? null : status === "all" ? [] : multi("status"),
    type: multi("type"),
    stage: multi("stage"),
    owner: multi("owner"),
    q: dec(raw("q") ?? ""),
    idOnly: raw("idonly") === "1",
    exact: raw("exact") === "1",
    sort: SORT_KEYS.find((k) => k === raw("sort")) ?? "default",
    desc: raw("dir") === "desc",
    e: eq ? dec(eq) : ID_ONLY.test(path) ? path : null,
    file: dec(raw("file") ?? ""),
    whole: raw("whole") === "1" ? dec(raw("file") ?? "") : "",
    commit: dec(raw("commit") ?? ""),
    linked: dec(raw("linked") ?? ""),
    from: day("from"),
    to: day("to"),
    author: multi("author"),
    link: multi("link"),
    istatus: !istatus ? null : istatus === "all" ? [] : multi("istatus"),
    itype: multi("itype"),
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

export function byId(l: Ledger): Map<string, Entry> {
  return new Map(l.entries.map((e) => [e.id, e]));
}

export function backlinks(l: Ledger): Map<string, string[]> {
  const m = new Map<string, string[]>();
  for (const e of l.entries) {
    for (const t of new Set(e.links)) {
      const a = m.get(t);
      if (a) a.push(e.id);
      else m.set(t, [e.id]);
    }
  }
  return m;
}

// the kit's stage title form NN[letter]-<kind>-<topic> (ledger.STAGE_RE)
const STAGE_RE = /^[0-9]{2,}[a-z]?-[a-z][a-z0-9]*-[A-Za-z0-9_.-]+$/;

// The number a stage shows (board chip, stage order): the kit's forecast string as sent
// (`~02`) for a planned stage ("" when `forecast` lacks it); else the code of its
// title as the core reads it (core/model.py `_is_called`): for an imported stage the title up
// to the first "-" ("2026-retro" -> "2026"), for a kit-made one the NN[letter] code
// when the title has the kit's stage form ("03b-paper-x" -> "03b"), else "".
export function stageNumber(e: Entry, forecast: Record<string, string> | undefined): string {
  if (e.status === "planned") return forecast?.[e.id] ?? "";
  if (e.extra.imported === true) return e.title.split("-", 1)[0];
  return STAGE_RE.test(e.title) ? (stageCodeOf(e.title) ?? "") : "";
}

// Stages by number (the "~" ignored): NN, then letter (none before b); `dir` -1
// reverses that. Stages without a number come last, by id number in the same
// direction. Ties by id number. Does not change its input.
export function orderStages(
  stages: Entry[],
  forecast: Record<string, string> | undefined,
  dir: 1 | -1,
): Entry[] {
  const key = (e: Entry): [number, string] | null => {
    const m = /^~?(\d+)([a-z]?)$/.exec(stageNumber(e, forecast));
    return m ? [Number(m[1]), m[2]] : null;
  };
  return stages
    .map((e) => ({ e, k: key(e) }))
    .sort((a, b) => {
      if (a.k && b.k) {
        const c = a.k[0] - b.k[0] || (a.k[1] < b.k[1] ? -1 : a.k[1] > b.k[1] ? 1 : 0);
        if (c) return c * dir;
      } else if (a.k || b.k) {
        return a.k ? -1 : 1;
      }
      return (num(a.e.id) - num(b.e.id)) * dir;
    })
    .map((x) => x.e);
}

// A board column's entries with the stages grouped: the stage entries in no. order
// (orderStages, lowest first), each followed directly by the entries of that stage in
// the incoming order (the caller's sort); entries whose stage card is not in `es` come
// last in their order.
export function underStages(es: Entry[], forecast: Record<string, string> | undefined): Entry[] {
  const stages = orderStages(es.filter((e) => e.type === "stage"), forecast, 1);
  const rest = es.filter((e) => e.type !== "stage");
  const own = (s: Entry): Entry[] => rest.filter((e) => e.stage === s.id);
  const placed = new Set(stages.flatMap(own));
  return [...stages.flatMap((s) => [s, ...own(s)]), ...rest.filter((e) => !placed.has(e))];
}

// The stage-open events among `own` (the events of one entry, in file order): an
// event that sets a title and `status: "open"` on an entry whose status before it was
// `planned`. An event carries only what it sets, so that status is the last one the
// earlier events set; when none set one, the title decides: a title without the
// stage form (STAGE_RE) that becomes one.
function stageOpens(own: Ev[]): Set<Ev> {
  const out = new Set<Ev>();
  let title: string | null = null;
  let before: string | null = null;
  for (const ev of own) {
    const t = ev.f.title;
    const s = ev.f.status;
    if (typeof t === "string") {
      const known = before !== null;
      const moved = title !== null && STAGE_RE.test(t) && !STAGE_RE.test(title);
      if (s === "open" && (known ? before === "planned" : moved)) out.add(ev);
      title = t;
    }
    if (typeof s === "string") before = s;
  }
  return out;
}

// the earlier titles of entry `id` from its events (in file order), newest first;
// each with the day it was replaced. A stage-open (planned name -> NN name, see
// stageOpens) is no rename: not listed.
export function earlierTitles(events: Ev[], id: string): { title: string; until: string }[] {
  const own = events.filter((ev) => ev.id === id);
  const opens = stageOpens(own);
  const out: { title: string; until: string }[] = [];
  let cur: string | null = null;
  for (const ev of own) {
    const t = ev.f.title;
    if (typeof t !== "string") continue;
    if (cur !== null && t !== cur && !opens.has(ev)) out.push({ title: cur, until: tsDay(ev.ts) || ev.ts.slice(0, 10) });
    cur = t;
  }
  return out.reverse();
}

// the one text for what id mode matches (the switches in "More filters", palette hint)
export const idHint = (exact: boolean): string =>
  `ids and labels match ${exact ? "whole" : "by prefix"}`;

// the search box placeholder; `exact` belongs to id mode
export const searchPlaceholder = (idOnly: boolean, exact: boolean): string =>
  !idOnly ? "search id, title, desc, note..." : exact ? "whole ids and labels" : "id or label prefixes";

// the detail pane's `stored:` line: "" unless the stored and the shown status differ;
// the stage is named only when its status is the shown one (it explains the difference)
// a claimed stage gets none: its `claimed` row says why it shows running (DB-112 F3)
export function storedLine(e: Entry, stage: Entry | undefined): string {
  const shown = shownStatus(e);
  if (shown === e.status || e.claim) return "";
  return stage && stage.status === shown
    ? `stored: ${e.status} (stage ${stage.id} is ${shown})`
    : `stored: ${e.status}`;
}

// a claim line in words (DB-112 F4): `claimed by <sid8>`; an empty session is rk
// stage-unclaim (D-217): `unclaimed by <sid8>` of the session that held the stage before it
export function claimText(v: Ev): string {
  const session = typeof v.f.session === "string" ? v.f.session : "";
  if (session) return `claimed by ${shortSid(session)}`;
  return v.held ? `unclaimed by ${shortSid(v.held)}` : "unclaimed";
}

// what an event did to its entry (of type `type`), in the words of the overview's strip
// (story/overview.py `_happened`); a change that gives no status, or an open one, is "changed"
const DID: Record<string, string> = {
  running: "started", done: "finished", dropped: "dropped", shelved: "put aside", superseded: "replaced",
};
const DONE: Record<string, string> = { decision: "decided", stage: "closed", event: "happened" };
export function evText(v: Ev, type: string): string {
  if (v.ev === "claim") return claimText(v);
  if (v.ev !== "set") return v.ev === "add" ? "added" : "renumbered";
  const status = String(v.f.status ?? "");
  return (status === "done" && DONE[type]) || DID[status] || "changed";
}

// the entry's reason was set by rk stage-unclaim: the last event that sets a reason is
// followed by a claim with an empty session (as the kit's `_paused_reason`); the detail
// pane shows such a reason only while the stage is `unclaimed` (crit3 m7)
export function pausedReason(e: Entry, events: Ev[]): boolean {
  const mine = events.filter((v) => v.id === e.id);
  const k = mine.findLastIndex((v) => "reason" in v.f);
  const next = k >= 0 ? mine[k + 1] : undefined;
  return next?.ev === "claim" && next.f.session === "" && Object.keys(next.f).length === 1;
}

// the unclaimed stage's claim row (D-214, D-189): the old holder, the unclaim line's ts and the reason;
// undefined unless the kit says the stage is unclaimed (`unclaimed`, cleared by a claim or a status change)
export function unclaimInfo(e: Entry, events: Ev[]): { by: string; ts: string; reason: string } | undefined {
  if (!e.unclaimed || e.claim) return undefined;
  const ts = events.filter((v) => v.id === e.id && v.ev === "claim" && v.f.session === "").pop()?.ts ?? "";
  const reason = typeof e.extra.reason === "string" ? e.extra.reason : "";
  return { by: shortSid(e.unclaimed), ts, reason };
}

// idOnly: the query is a list of ids / labels (split on spaces and commas);
// an entry matches when its id or label starts with a term (equals it with `exact`).
// Else a text in what the list holds; the server looks in the rest (`Found`).
export function matches(e: Entry, q: string, idOnly = false, exact = false): boolean {
  const n = q.trim().toLowerCase();
  if (!n) return true;
  if (idOnly) {
    const terms = n.split(/[\s,]+/).filter(Boolean);
    const id = e.id.toLowerCase();
    const label = labelOf(e).toLowerCase();
    return terms.some((t) => exact ? id === t || label === t : id.startsWith(t) || label.startsWith(t));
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
// "linked from" show them; the entry `want` itself is not in the list. The dash may be
// left out, as in the search field
function isLinked(e: Entry, back: Map<string, string[]>, want: string): boolean {
  const bare = (id: string): string => id.trim().toLowerCase().replace("-", "");
  const w = bare(want);
  if (!w) return true;
  const is = (id: string): boolean => bare(id) === w;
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

// "+12 -3" for a file's line counts; "binary" when the kit sent -1
export function fileStat(f: FileChange): string {
  return f.add < 0 || f.del < 0 ? "binary" : `+${f.add} -${f.del}`;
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
  const asked = r.q.trim() || exactFields(r) || narrowed(r.type).some((t) => NEVER_OPEN.includes(t));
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
  const sSt = st && narrowed(st);
  const sType = narrowed(r.type);
  const sStage = narrowed(r.stage); // `*` restricts nothing: stage entries stay in too
  const sOwner = narrowed(r.owner);
  const out = l.entries.filter(
    (e) =>
      (sSt === null || sSt.length === 0 || sSt.includes(shownStatus(e))) &&
      (sType.length === 0 || sType.includes(e.type)) &&
      (sStage.length === 0 || e.type !== "stage" || e.stage !== "") && // a stage entry is never "-" (see backlog)
      pick(sStage, e.stage) &&
      pick(sOwner, e.owner) &&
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
export function clickSort(sort: SortKey, desc: boolean, col: SortKey): { sort: SortKey; desc: boolean } {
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
  const n = q.trim().toLowerCase();
  if (!n) return es;
  const exact = (e: Entry): boolean => e.id.toLowerCase() === n || labelOf(e).toLowerCase() === n;
  return [...es.filter(exact), ...es.filter((e) => !exact(e))];
}

// the entry the query names exactly (case-insensitive): its id, else its label if
// only one entry has it
export function exactHit(es: Entry[], q: string): Entry | undefined {
  const n = q.trim().toLowerCase();
  if (!n) return undefined;
  const byLabel = es.filter((e) => labelOf(e).toLowerCase() === n);
  return es.find((e) => e.id.toLowerCase() === n) ?? (byLabel.length === 1 ? byLabel[0] : undefined);
}

// an entry's label: the string in extra.legacy_id ("" when it has none)
export function labelOf(e: Entry): string {
  const l = e.extra.legacy_id;
  return typeof l === "string" ? l : "";
}

// what to show of an entry beside its title: the description, written for people; without one
// the note, written by an agent for agents, and the mark that says so; undefined: neither
export function about(e: FullEntry): { text: string; mark: string } | undefined {
  if (e.desc) return { text: e.desc, mark: "" };
  return e.note ? { text: e.note, mark: NOTE_MARK } : undefined;
}
export const NOTE_MARK = "agent note";

// the release an entry marks (`rk set ID --milestone NAME`): extra.milestone, "" when none
export function milestoneOf(e: Entry): string {
  const m = e.extra.milestone;
  return typeof m === "string" ? m : "";
}

// The day of a release as story/data.py `release` gives it: the entry's own `date`, else the
// day it was finished before it was marked; entryDay without either
export function releaseDay(e: Entry): string {
  const d = e.extra.date;
  if (typeof d === "string" && DAY_RE.test(d)) return d;
  return tsDay(e.released_at ?? "") || entryDay(e);
}

function num(id: string): number {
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

// `text` is set for a stage code, label or work item: the link shows it, the target is the entry
export type Seg = string | { id: string; text?: string } | { label: string };

// key -> entry id, a key claimed twice is dropped: no guessing
function unique(pairs: Iterable<[string, string]>): Map<string, string> {
  const m = new Map<string, string | null>();
  for (const [k, id] of pairs) m.set(k, m.has(k) ? null : id);
  return new Map([...m].filter((kv): kv is [string, string] => kv[1] !== null));
}

// A stage's code is its title up to the first "-" ("07b-software-parser" -> "07b"),
// the kit's rule (core/model.py `_is_called`); a title without "-" has no code for the UI.
export function stageCodeOf(title: string): string | undefined {
  const i = title.indexOf("-");
  return i > 0 ? title.slice(0, i) : undefined;
}

// code -> stage id; a code that two stages claim is dropped
export function stageCodes(entries: Entry[]): Map<string, string> {
  return unique(
    entries.flatMap((e): [string, string][] => {
      const c = e.type === "stage" ? stageCodeOf(e.title) : undefined;
      return c ? [[c, e.id]] : [];
    }),
  );
}

// label -> entry id, for labels held by exactly one entry
export function labelIndex(entries: Entry[]): Map<string, string> {
  return unique(entries.flatMap((e): [string, string][] => (labelOf(e) ? [[labelOf(e), e.id]] : [])));
}

const RICH = /(\b[A-Z]{1,3}-[1-9][0-9]*\b)|(\bW[0-9]+[a-z]?\b)/g;
// a candidate word for a label or stage code: labels may hold / . _ -
const WORD = /[A-Za-z0-9_][A-Za-z0-9_./-]*/g;
const MAX_NAME = 64; // labels and codes longer than this are not looked up
const AFTER_STAGE = /\bstage\s+$/i;

// a name must stand alone: not part of a longer number or word, a date
// (2026-11-13), a time (15:39), a version (1.07b), a path or an id (T-07)
function standalone(t: string, i: number, n: number): boolean {
  const side = (c: string | undefined, beyond: string | undefined): boolean =>
    c === undefined ||
    !(/[\w/\\-]/.test(c) || ((c === "." || c === ":") && beyond !== undefined && /[0-9]/.test(beyond)));
  return side(t[i - 1], t[i - 2]) && side(t[i + n], t[i + n + 1]);
}

// Splits text into plain strings and links. Without `codes` and `labels`: only
// existing entry ids become {id}. Otherwise, in this order of precedence:
// an id -> {id}; a standalone known label (longest first) -> {id, text: label};
// a bare work item (W6b) -> the entry labelled "<own>/W6b" (`own`: stage code of
// the entry whose text this is), else the one label ending in "/W6b", else {label}
// (a search term); a standalone stage code -> {id: stage id, text: code}, a
// pure-digit code only right after the word "stage".
export function linkify(
  text: string,
  ids: Set<string>,
  codes?: Map<string, string>,
  labels?: Map<string, string>,
  own?: string,
): Seg[] {
  const hits: { at: number; end: number; seg: Seg }[] = [];
  const add = (at: number, end: number, seg: Seg): void => void hits.push({ at, end, seg });
  if (!codes && !labels) {
    for (const m of text.matchAll(ID_TOKEN)) {
      if (ids.has(m[0])) add(m.index ?? 0, (m.index ?? 0) + m[0].length, { id: m[0] });
    }
  } else {
    const cd = codes ?? new Map<string, string>();
    const lb = labels ?? new Map<string, string>();
    for (const m of text.matchAll(WORD)) {
      const at = m.index ?? 0;
      for (let n = Math.min(m[0].length, MAX_NAME); n > 0; n--) {
        const sub = m[0].slice(0, n);
        const id = lb.get(sub) ?? cd.get(sub);
        if (!id || ids.has(sub) || !standalone(text, at, n)) continue;
        if (!lb.has(sub)) {
          // a code links only if it has a digit; a pure-digit one only after "stage"
          if (!/[0-9]/.test(sub)) continue;
          if (/^[0-9]+$/.test(sub) && !AFTER_STAGE.test(text.slice(0, at))) continue;
        }
        add(at, at + n, { id, text: sub });
        break;
      }
    }
    for (const m of text.matchAll(RICH)) {
      const at = m.index ?? 0;
      const end = at + m[0].length;
      if (hits.some((h) => at < h.end && h.at < end)) continue;
      if (m[1]) {
        if (ids.has(m[1])) add(at, end, { id: m[1] });
        continue;
      }
      const item = m[2];
      let id = own === undefined ? undefined : lb.get(`${own}/${item}`);
      if (!id) {
        const suf = [...lb].filter(([l]) => l.endsWith(`/${item}`));
        if (suf.length === 1) id = suf[0][1];
      }
      add(at, end, id ? { id, text: item } : { label: item });
    }
  }
  hits.sort((a, b) => a.at - b.at);
  const out: Seg[] = [];
  let last = 0;
  for (const h of hits) {
    if (h.at > last) out.push(text.slice(last, h.at));
    out.push(h.seg);
    last = h.end;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function parseTs(ts: string): Date {
  const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ts);
  // a date-only value counts from local midnight (Date() would read it as UTC)
  return d ? new Date(+d[1], +d[2] - 1, +d[3]) : new Date(ts);
}

export function age(e: Entry, now: Date): string {
  const ts = e.status === "running" && e.started ? e.started : e.created;
  const then = parseTs(ts);
  if (Number.isNaN(then.getTime())) return "?";
  const secs = Math.max(Math.floor((now.getTime() - then.getTime()) / 1000), 0);
  if (secs < 3600) return `${Math.floor(secs / 60)}m`;
  if (secs < 86400) return `${Math.floor(secs / 3600)}h`;
  return `${Math.floor(secs / 86400)}d`;
}

// The time of a line of the log: the local HH:MM as in the detail pane (B6), "" for an add
// that stands on the entry's own date (no meaningful time of day)
export function logTime(v: Ev, e: Entry): string {
  return v.ev === "add" && typeof e.extra.date === "string" ? "" : fmtTs(v.ts).slice(11);
}

// kit, sid and rules of an event as one line ("" when it has none); mirrors show/views.py `_meta`
export function evMeta(ev: Ev): string {
  const parts: string[] = [];
  if (ev.kit !== undefined) parts.push(`kit=${ev.kit}`);
  if (ev.sid !== undefined) parts.push(`sid=${shortSid(ev.sid)}`);
  if (ev.rules !== undefined) {
    const r = Object.entries(ev.rules).map(([f, s]) => `${f}:${s}`).join(",");
    parts.push(`rules=${r || "none"}`);
  }
  return parts.join(" ");
}

// ---- timeline layout (pure; times are epoch ms) ----

const CLOSED = new Set(["done", "dropped", "superseded", "shelved"]);

function push<T>(m: Map<string, T[]>, k: string, v: T): void {
  const l = m.get(k);
  if (l) l.push(v);
  else m.set(k, [v]);
}

const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
// The day an entry sits on: extra.date of an imported entry, else the day it
// was created (its local day, DB-189); "" when neither is a YYYY-MM-DD day.
export function entryDay(e: Entry): string {
  const d = e.extra.date;
  for (const s of [typeof d === "string" ? d : "", tsDay(e.created)]) {
    if (DAY_RE.test(s)) return s;
  }
  return "";
}

export type Group = {
  key: string; // stage id, "" for the unstaged group
  stage: Entry | null;
  items: Entry[]; // by entryDay, then id number
  first: string; // earliest day of the stage and its items, "" when none
  last: string; // latest day; a closed stage counts its own update day too
  live: boolean; // the stage is not closed
};

// One group per stage in plan order (orderStages, lowest number first, as the board;
// B3), then "unstaged" (stage "" and not a stage) when it has entries. `all` supplies
// the stages, `entries` (filtered) the items; a stage is listed when it is in `entries`
// or has an item there. `forecast`: the kit's plan.forecast (a planned stage's number).
export function stageGroups(all: Entry[], entries: Entry[], forecast?: Record<string, string>): Group[] {
  const items = new Map<string, Entry[]>();
  for (const e of entries) {
    if (e.type !== "stage") push(items, e.stage, e);
  }
  const shown = new Set(entries.filter((e) => e.type === "stage").map((e) => e.id));
  const make = (key: string, stage: Entry | null): Group => {
    const its = [...(items.get(key) ?? [])].sort(
      (a, b) =>
        (entryDay(a) || "~").localeCompare(entryDay(b) || "~") || num(a.id) - num(b.id),
    );
    const live = stage !== null && !CLOSED.has(stage.status) && stage.status !== "planned";
    const days = [...its, ...(stage ? [stage] : [])].map(entryDay);
    if (stage && !live && tsDay(stage.updated)) days.push(tsDay(stage.updated));
    const real = days.filter(Boolean).sort();
    return { key, stage, items: its, first: real[0] ?? "", last: real[real.length - 1] ?? "", live };
  };
  const listed = all.filter((e) => e.type === "stage" && (shown.has(e.id) || items.has(e.id)));
  const stages = orderStages(listed, forecast, 1).map((s) => make(s.id, s));
  return items.has("") ? [...stages, make("", null)] : stages;
}

// The span text of a stage block (R18): opened to closed. A planned stage has no dates:
// `queue <k> of <n>` (its 1-based place in the kit's `queue`), "" when the queue lacks it.
// Opened: the day a planned stage was opened (`opened_at`), else its own day (entryDay).
// To: `now` while live; else the day it got its status (`status_at`: done, shelved,
// dropped, ...), else the group's last day. The last update is not in it (the detail pane
// has it). An imported stage that nothing closed since: the start alone (DB-77 L1/F1). The
// unstaged group: the days of its entries.
// "no date" without a start day.
export function stageSpan(g: Group, queue: string[] | undefined): string {
  const st = g.stage;
  if (st?.status === "planned") {
    const k = queue?.indexOf(st.id) ?? -1;
    return queue && k >= 0 ? `queue ${k + 1} of ${queue.length}` : "";
  }
  if (!st) return g.first ? `${g.first} to ${g.last}` : "no date";
  const start = tsDay(st.opened_at ?? "") || entryDay(st);
  if (!start) return "no date";
  if (g.live) return `${start} to now`;
  const closed = tsDay(st.status_at ?? "");
  if (st.extra.imported === true && !closed) return start; // no close known (g.last holds the import day)
  return `${start} to ${closed || g.last || start}`;
}

// What a stage block's reveal reaches: the stage itself, or one card and its place
// (`idx`) among the items of its type.
export type Reveal = { card: false } | { card: true; type: string; idx: number };

// null: the selection is not in this block (`holds` false) or there is none. The stage
// itself when the selection is the stage or a card the filters hide.
export function revealTarget(items: Entry[], selected: string | null, holds: boolean): Reveal | null {
  if (!holds || selected === null) return null;
  const e = items.find((x) => x.id === selected);
  if (!e) return { card: false };
  const idx = items.filter((x) => x.type === e.type).findIndex((x) => x.id === selected);
  return { card: true, type: e.type, idx };
}

// A block's reveal state: `key` (equal keys = no new reveal) and whether the block
// held the selected card last time.
export type RevealState = { key: string; held: boolean };

// The next reveal state from the last one (the caller keeps it; undefined at mount).
// The key changes on a change of the selection, the sort key or direction, and when
// the selected card comes back into the block (held false -> true, all else equal);
// not when it leaves (typing, a filter, a reload), nor on a reload that keeps it.
export function nextReveal(
  prev: RevealState | undefined,
  items: Entry[],
  selected: string | null,
  sort: SortKey,
  desc: boolean,
): RevealState {
  const held = selected !== null && items.some((x) => x.id === selected);
  const base = JSON.stringify([selected, sort, desc]);
  // the key is `<base>#<n>`; n counts the returns of the card under the same base
  const n = prev?.key.startsWith(`${base}#`) ? Number(prev.key.slice(base.length + 1)) : -1;
  const next = n < 0 ? 0 : held && !prev?.held ? n + 1 : n;
  return { key: `${base}#${next}`, held };
}

// the route sort inside every group (the stage path keeps its order); `default`
// ascending keeps the groups' own chronological order, `default` descending reverses it
export function sortGroups(gs: Group[], key: SortKey, desc: boolean): Group[] {
  return gs.map((g) => ({ ...g, items: sortBy(g.items, key, desc) }));
}

export const TYPE_ORDER = ["task", "decision", "deferred", "debt", "fetch", "handoff"];

// entries split by type: builtin types in TYPE_ORDER, declared ones after by name
export function byType(items: Entry[]): { type: string; items: Entry[] }[] {
  const m = new Map<string, Entry[]>();
  for (const e of items) push(m, e.type, e);
  const rank = (t: string): number => {
    const i = TYPE_ORDER.indexOf(t);
    return i < 0 ? TYPE_ORDER.length : i;
  };
  return [...m]
    .map(([type, its]) => ({ type, items: its }))
    .sort((a, b) => rank(a.type) - rank(b.type) || a.type.localeCompare(b.type));
}
