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
    calls: { "/api/head": 0, "/api/ledger": 0, "/api/notes": 0 },
  };
}

// installs the fake as the global fetch; vi.unstubAllGlobals() takes it away
export function stubFetch(s: FakeServer): void {
  vi.stubGlobal("fetch", async (path: string): Promise<Response> => {
    s.calls[path] = (s.calls[path] ?? 0) + 1;
    if (s.down) throw new TypeError("fetch failed");
    const answer = (status: number, body: unknown): Response =>
      ({ ok: status < 400, status, text: async () => JSON.stringify(body) }) as Response;
    if (path === "/api/head") return answer(200, s.head);
    if (path === "/api/notes") return answer(200, s.notes);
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
