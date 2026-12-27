// A fake rk-ui server for the DOM tests (DB-187): `fetch` answers GET /api/head, /api/entries,
// /api/entry, /api/log, /api/match, /api/notes, /api/story, /api/thread and /api/trace and
// POST /api/visit from this object, counts the calls, and can be taken down or made to fail.
// The data of the overview (T-522) has every key the kit sends. What the server works out of
// the lines (`status_at`, `day`, `held`) a test writes itself: tests/test_ui.py has its rules.
import { createElement, type ReactElement, type ReactNode } from "react";
import { vi } from "vitest";
import { EntryIndex } from "@/components/shared/IdLink";
import type { Head, LogLine } from "@/lib/api";
import type { Entry, Ev, FullEntry, Ledger, NotesData } from "@/lib/types";
import type { Block, Chapter, Item, Row, Story, Thread, Work } from "@/lib/overview";
import type { EntryTrace, TraceData, TraceNode } from "@/lib/trace";

// the whole ledger as the server has it; the page gets it in pieces
export type World = Omit<Ledger, "entries"> & { entries: FullEntry[]; events: Ev[] };

export type FakeServer = {
  head: Head;
  ledger: World;
  notes: NotesData;
  story: Story;
  threads: Record<string, Thread>; // by stage id, "" = outside a stage
  traces: Record<string, TraceData>; // by root (an entry id, a path or a commit), "+" the ids of `with`
  down: boolean; // every request fails like a stopped server (fetch rejects)
  failLedger: number; // the next n GET /api/entries answer HTTP 500
  failEntry: number; // the same for GET /api/entry
  failLog: number; // the same for GET /api/log
  failMatch: number; // the same for GET /api/match
  origins: Record<string, Record<string, string>>; // GET /api/origin, by path; none: {}
  hold: Record<string, Promise<void>>; // by path as asked: that answer waits for this
  failNotes: number; // the next n GET /api/notes answer HTTP 500
  failStory: number; // the same for GET /api/story
  failThread: number; // the same for GET /api/thread
  gate: Promise<void> | null; // GET /api/head answers only when this settles (a slow probe)
  found: Record<string, string[]>; // GET /api/find: the ids of the hits, by q
  backend: string; // the backend that route names
  failFind: number; // the next n GET /api/find answer HTTP 500
  holdFind: Record<string, Promise<void>>; // by q: that answer waits for this
  calls: Record<string, number>; // by path as asked, the query included
  log: string[]; // the same paths in the order asked, "POST " before a write
};

export const chapter = (o: Partial<Chapter> = {}): Chapter => ({
  why: "", why_by: "", why_from: [], result: [], checked: "", unchecked: "", again: [],
  turns: [], dropped: [], open: 0, to_do: 0, proof: [0, 0], unrecorded: 0,
  finished: {}, corrections: [], ...o,
});
export const block = (id: string, o: Partial<Block> = {}): Block => ({
  id, title: `title ${id}`, status: "done", open: false, from: "2026-12-12", to: "2026-12-22",
  releases: [], chapter: chapter(), ...o,
});
export const item = (kind: string, id: string, o: Partial<Item> = {}): Item => ({
  ts: "2026-12-22T09:40:00+01:00", kind, what: kind, id, title: `title ${id}`, stage: "", shown: true, ...o,
});
export const work = (id: string, o: Partial<Work> = {}): Work => ({
  id, title: `title ${id}`, status: "done", by: "exp1", commits: [], files: 0, proof: "", via: "", ...o,
});
export const row = (id: string, o: Partial<Row> = {}): Row => ({
  decision: { id, title: `title ${id}`, type: "decision", by: "user", stage: "" },
  because: "", then: "", state: "carried out", work: [], gaps: [], ...o,
});
export const thread = (stage: string, o: Partial<Thread> = {}): Thread => ({
  stage, why: "", origin: [], rows: [], silent: [], rest: [], commits: [], ...o,
});
export const story = (o: Partial<Story> = {}): Story => ({
  strip: {
    since: "2026-12-21T18:40:00+01:00", known: true, on: {}, next: "", items: [], items_total: 0, counts: {}, needs: [], put_off: 0,
  },
  stages: [], unstaged: { entries: 0 }, ...o,
});
export const tnode = (
  id: string, side: "up" | "down", parent: string, label: string, o: Partial<TraceNode> = {},
): TraceNode => ({
  id, side, parent, label, title: `title ${id}`, type: "task", status: "done", owner: "exp1", depth: 1,
  date: "2026-12-22", more: 0, ...o,
});
export const traced = (
  root: string, o: Partial<Omit<EntryTrace, "head">> & { head?: Partial<EntryTrace["head"]> } = {},
): EntryTrace => ({
  root, kind: "entry", nodes: [], cut: [], ...o,
  head: {
    id: root, title: `title ${root}`, type: "task", status: "done", owner: "exp1", created: "2026-12-22", desc: "",
    chain: [root], superseded_by: "", in_force: "", ...o.head,
  },
});

const base = {
  note: "", links: [], refs: [], extra: {}, owner: "x", stage: "",
  created: "2026-11-13T09:00:00+01:00", updated: "2026-11-13T09:00:00+01:00",
};
export const entry = (id: string, o: Partial<FullEntry> = {}): FullEntry =>
  ({ ...base, id, type: "task", title: `title ${id}`, status: "open", ...o });

// `e` as the list has it
export function listed({ note, desc, refs: _r, files: _f, branch: _b, commits: _c, ...e }: FullEntry): Entry {
  return { ...e, ...(desc ? { text: "desc" } : note ? { text: "note" } : {}) };
}

// what EntryPane needs to show entry `id` as loaded, for a test without a server
export function opened(world: World, id: string): { ledger: Ledger; e: FullEntry; events: Ev[] } {
  const { events, entries, ...rest } = world;
  return {
    ledger: { ...rest, entries: entries.map(listed) },
    e: entries.find((x) => x.id === id) as FullEntry,
    events: events.filter((v) => v.id === id),
  };
}

// `node` among these entries, as the page has them: without them every id is unknown
export function inIndex(entries: Entry[], node: ReactNode): ReactElement {
  const byId = new Map(entries.map((e) => [e.id, e]));
  const value = { entries: byId, codes: new Map(), labels: new Map() };
  return createElement(EntryIndex.Provider, { value }, node);
}

// the ids that GET /api/match finds: enough of the rules for the page's tests
function matching(entries: FullEntry[], p: URLSearchParams): string[] {
  const want = (k: string): string => (p.get(k) ?? "").toLowerCase();
  const paths = (e: FullEntry): string[] => [...(e.files ?? []).flatMap((f) => [f.path, f.old]), ...e.refs];
  const hashes = (e: FullEntry): string[] => [...(e.commits ?? []), ...(e.files ?? []).map((f) => f.commit)];
  const has = (of: string[], k: string): boolean => !want(k) || of.some((x) => x.toLowerCase().includes(want(k)));
  return entries
    .filter((e) => has([e.id, e.title, e.desc ?? "", e.note], "text") && has(hashes(e), "commit"))
    .filter((e) => // a ref may go on with a line number
      p.get("whole") ? paths(e).some((x) => x.replace(/:\d+$/, "") === p.get("file")) : has(paths(e), "file"))
    .map((e) => e.id);
}

// one piece of the log, by time alone
function logOf(world: World, p: URLSearchParams): { events: LogLine[]; total: number } {
  const ids = p.get("ids")?.split(",");
  const dir = p.get("order") === "oldest" ? 1 : -1;
  const all = world.events
    .filter((v) => !ids || ids.includes(v.id))
    .map((v): LogLine => ({ ...v, day: v.ts.slice(0, 10), ...(v.ev === "add" ? { f: {} } : {}) }))
    .sort((a, b) => dir * a.ts.localeCompare(b.ts));
  const skip = Number(p.get("skip"));
  return { events: all.slice(skip, skip + Number(p.get("limit"))), total: all.length };
}

export function newServer(entries: FullEntry[] = [entry("T-1")]): FakeServer {
  return {
    head: { ledger: "1", notes: "1" },
    ledger: { repo: "/r", entries, events: [], types: { task: "T" } },
    notes: { notes: [], inbox: [] },
    story: story(),
    threads: {},
    traces: {},
    down: false,
    failLedger: 0,
    failEntry: 0,
    failLog: 0,
    failMatch: 0,
    origins: {},
    hold: {},
    failNotes: 0,
    failStory: 0,
    failThread: 0,
    gate: null,
    found: {},
    backend: "bm25+vec",
    failFind: 0,
    holdFind: {},
    calls: { "/api/head": 0, "/api/entries": 0, "/api/notes": 0 },
    log: [],
  };
}

// installs the fake as the global fetch; vi.unstubAllGlobals() takes it away
export function stubFetch(s: FakeServer): void {
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit): Promise<Response> => {
    s.calls[path] = (s.calls[path] ?? 0) + 1;
    s.log.push((init?.method === "POST" ? "POST " : "") + path);
    if (s.down) throw new TypeError("fetch failed");
    const answer = (status: number, body: unknown): Response =>
      ({ ok: status < 400, status, text: async () => JSON.stringify(body) }) as Response;
    if (path === "/api/head") {
      const stamp = s.head; // the answer is the stamp as of the request, also when the gate holds it
      if (s.gate) await s.gate;
      return answer(200, stamp);
    }
    if (path === "/api/notes") {
      if (s.failNotes > 0) {
        s.failNotes -= 1;
        return answer(500, { error: "notes read failed" });
      }
      return answer(200, s.notes);
    }
    if (path === "/api/notes/add") {
      // POST {text, links}: the user's note joins the list; the answer is the notes data
      const { text, links } = JSON.parse(String(init?.body ?? "{}")) as { text: string; links: string[] };
      const ts = "2026-12-22T09:00:00+01:00";
      const id = `N-${s.notes.notes.length + 1}`;
      s.notes = { ...s.notes, notes: [...s.notes.notes, { id, text, links, author: "user", created: ts, updated: ts, history: [] }] };
      return answer(200, s.notes);
    }
    if (path === "/api/notes/edit") {
      // POST {id, text, was}: refused, as the real server does, when the note no longer says `was`
      const { id, text, was } = JSON.parse(String(init?.body ?? "{}")) as { id: string; text: string; was: string };
      await s.hold[path];
      if (s.notes.notes.find((n) => n.id === id)?.text !== was) return answer(400, { error: `${id} was changed elsewhere` });
      s.notes = { ...s.notes, notes: s.notes.notes.map((n) => (n.id === id ? { ...n, text: text.trim() } : n)) };
      return answer(200, s.notes);
    }
    if (path === "/api/notes/remove") {
      // POST {id}: the note leaves the list; the answer is the notes data, as the real server's
      const id = (JSON.parse(String(init?.body ?? "{}")) as { id?: string }).id;
      s.notes = { ...s.notes, notes: s.notes.notes.filter((n) => n.id !== id) };
      return answer(200, s.notes);
    }
    const [route, query = ""] = path.split("?");
    const asked = new URLSearchParams(query);
    const world = s.ledger; // as of the request, also when the answer is held back
    await s.hold[path];
    if (route === "/api/entries") {
      if (s.failLedger > 0) {
        s.failLedger -= 1;
        return answer(500, { error: "ledger read failed" });
      }
      const { events: _, entries, ...rest } = world;
      return answer(200, { ...rest, entries: entries.map(listed) });
    }
    if (route === "/api/entry") {
      if (s.failEntry > 0) {
        s.failEntry -= 1;
        return answer(500, { error: "entry read failed" });
      }
      const id = asked.get("id") ?? "";
      const e = world.entries.find((x) => x.id === id);
      return e
        ? answer(200, { entry: e, events: world.events.filter((v) => v.id === id) })
        : answer(404, { error: `no such entry ${id}` });
    }
    if (route === "/api/log") {
      if (s.failLog > 0) {
        s.failLog -= 1;
        return answer(500, { error: "log read failed" });
      }
      return answer(200, logOf(world, asked));
    }
    if (route === "/api/match") {
      if (s.failMatch > 0) {
        s.failMatch -= 1;
        return answer(500, { error: "match failed" });
      }
      return answer(200, { ids: matching(world.entries, asked) });
    }
    if (route === "/api/origin") {
      return answer(200, s.origins[new URLSearchParams(query).get("file") ?? ""] ?? {});
    }
    if (route === "/api/visit") return answer(200, { stored: true });
    if (route === "/api/story") {
      if (s.failStory > 0) {
        s.failStory -= 1;
        return answer(500, { error: "story read failed" });
      }
      const one = new URLSearchParams(query).get("stage"); // `?stage=S-n`: that block only
      if (!one) return answer(200, s.story);
      const stages = s.story.stages.filter((b) => b.id === one);
      return stages.length ? answer(200, { ...s.story, stages }) : answer(404, { error: `no such stage ${one}` });
    }
    if (route === "/api/thread") {
      if (s.failThread > 0) {
        s.failThread -= 1;
        return answer(500, { error: "thread read failed" });
      }
      const sid = new URLSearchParams(query).get("stage") ?? "";
      return s.threads[sid] ? answer(200, s.threads[sid]) : answer(404, { error: `no such stage ${sid}` });
    }
    if (route === "/api/find") {
      const q = new URLSearchParams(query).get("q") ?? "";
      if (s.failFind > 0) {
        s.failFind -= 1;
        return answer(500, { error: "find failed" });
      }
      const hits = (s.found[q] ?? []).map((id) => ({ id }));
      const backend = s.backend;
      await s.holdFind[q];
      return answer(200, { hits, total: hits.length, backend });
    }
    if (route === "/api/trace") {
      const q = new URLSearchParams(query);
      const root = q.get("root") ?? "";
      // "DB-293+D-1": the answer with the way to D-1; else as without it
      const t = s.traces[`${root}+${q.get("with")}`] ?? s.traces[root];
      return t ? answer(200, t) : answer(404, { error: `no such entry ${root}` });
    }
    return answer(404, { error: `no route ${path}` });
  });
}
