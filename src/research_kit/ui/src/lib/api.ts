// the calls to the server
import { cutTitles } from "@/lib/links";
import type { Ev, FullEntry, Ledger, NotesData } from "@/lib/types";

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

export type NotesRoute =
  | "/api/notes/add" | "/api/notes/edit" | "/api/notes/remove" | "/api/inbox/add" | "/api/inbox/withdraw";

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
