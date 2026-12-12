// A fake rk-ui server for the DOM tests (DB-187): `fetch` answers GET /api/head, /api/ledger
// and /api/notes from this object, counts the calls, and can be taken down or made to fail.
import { vi } from "vitest";
import type { Entry, Head, Ledger, NotesData } from "@/lib/ledger";

export type FakeServer = {
  head: Head;
  ledger: Ledger;
  notes: NotesData;
  down: boolean; // every request fails like a stopped server (fetch rejects)
  failLedger: number; // the next n GET /api/ledger answer HTTP 500
  failNotes: number; // the next n GET /api/notes answer HTTP 500
  gate: Promise<void> | null; // GET /api/head answers only when this settles (a slow probe)
  calls: Record<string, number>;
};

const base = {
  note: "", links: [], refs: [], started: "", extra: {}, lines: [], owner: "x", stage: "",
  created: "2026-11-13T09:00:00+01:00", updated: "2026-11-13T09:00:00+01:00",
};
export const entry = (id: string, o: Partial<Entry> = {}): Entry =>
  ({ ...base, id, type: "task", title: `title ${id}`, status: "open", ...o });

export function newServer(entries: Entry[] = [entry("T-1")]): FakeServer {
  return {
    head: { ledger: "1", notes: "1" },
    ledger: { repo: "/r", entries, events: [], types: { task: "T" } },
    notes: { notes: [], inbox: [] },
    down: false,
    failLedger: 0,
    failNotes: 0,
    gate: null,
    calls: { "/api/head": 0, "/api/ledger": 0, "/api/notes": 0 },
  };
}

// installs the fake as the global fetch; vi.unstubAllGlobals() takes it away
export function stubFetch(s: FakeServer): void {
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit): Promise<Response> => {
    s.calls[path] = (s.calls[path] ?? 0) + 1;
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
    if (path === "/api/notes/remove") {
      // POST {id}: the note leaves the list; the answer is the notes data, as the real server's
      const id = (JSON.parse(String(init?.body ?? "{}")) as { id?: string }).id;
      s.notes = { ...s.notes, notes: s.notes.notes.filter((n) => n.id !== id) };
      return answer(200, s.notes);
    }
    if (path === "/api/ledger") {
      if (s.failLedger > 0) {
        s.failLedger -= 1;
        return answer(500, { error: "ledger read failed" });
      }
      return answer(200, s.ledger);
    }
    return answer(404, { error: `no route ${path}` });
  });
}
