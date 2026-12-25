import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchEntries, fetchHead, fetchNotes, LIVE_START, loadFailed, makeProbe, nextLoad,
  type Head, type Ledger, type LiveState, type NotesData,
} from "@/lib/ledger";

// how often an open, visible viewer asks GET /api/head whether the ledger or the notes changed
export const POLL_MS = 2000;

// data fetched when `reload` is called (useLive calls it); a failed fetch keeps the last
// good data and sets `error`; `set` puts in data a write answered with (newer than any
// fetch in flight). `reload` resolves to false only when its fetch failed and nothing
// newer replaced it (useLive then fetches again on its next probe, DB-188 F3).
export function useFetched<T>(load: () => Promise<T>): {
  data: T | null;
  error: string | null;
  reload: () => Promise<boolean>;
  set: (d: T) => void;
} {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const seq = useRef(0);

  const reload = useCallback((): Promise<boolean> => {
    const mine = ++seq.current;
    return load().then(
      (d) => {
        if (mine !== seq.current) return true; // a newer request is in flight
        setData(d);
        setError(null);
        return true;
      },
      (err: unknown) => {
        if (mine !== seq.current) return true;
        // keep the previous data: last good data stays on screen
        setError(err instanceof Error ? err.message : String(err));
        return false;
      },
    );
  }, [load]);

  const set = useCallback((d: T): void => {
    ++seq.current;
    setData(d);
    setError(null);
  }, []);

  return { data, error, reload, set };
}

// The same for data that belongs to the ledger: asked for at once, and again when `load` or
// `ledger` (a new object on every reload of the list) changes; null: it is not there yet.
export function useOfLedger<T>(
  load: () => Promise<T>,
  ledger: object | null,
): { data: T | null; error: string | null; reload: () => Promise<boolean> } {
  const { data, error, reload } = useFetched(load);
  useEffect(() => {
    if (ledger) void reload();
  }, [ledger, reload]);
  return { data, error, reload };
}

// B1: the first load, then a probe of GET /api/head every POLL_MS while the page is
// visible, and at once on focus or when the page shows again; a part is fetched again
// only when its stamp changed (nextLoad), or when its last reload failed (loadFailed;
// retried every RETRY_PROBES probes, not every probe, DB-192 L2). A
// reload replaces the data in place: nothing remounts, so a typed draft, the selection,
// filters (the route) and scroll stay. One probe at a time; it times out (makeProbe).
// ponytail: while agents append every few seconds, each probe that sees a new stamp
// refetches the whole list (0.8 MB for 2000 entries), so up to one per POLL_MS, and what is
// open of the ledger with it (useOfLedger).
// Two more cost cases (DB-192): a part that keeps failing with unchanged files is
// refetched every RETRY_PROBES probes (6 s); a timed-out probe loads both parts once, and
// both again on the next good probe (nextLoad). Upgrade path if that hurts: only the
// entries that changed (a `since` query on /api/entries), or the list in pages.
export function useLive(reloadLedger: () => Promise<boolean>, reloadNotes: () => Promise<boolean>): void {
  useEffect(() => {
    let state: LiveState = LIVE_START;
    let gone = false;
    const apply = (got: Head | null): void => {
      if (gone) return;
      const r = nextLoad(state, got);
      state = r.state;
      for (const k of r.load) {
        void (k === "ledger" ? reloadLedger : reloadNotes)().then((ok) => {
          if (!ok && !gone) state = loadFailed(state, k);
        });
      }
    };
    const probe = makeProbe(() => fetchHead(), apply, () => document.visibilityState === "visible");
    const now = (): void => void probe();
    void probe(true); // the first load, also in a tab opened in the background
    const timer = window.setInterval(now, POLL_MS);
    window.addEventListener("focus", now);
    document.addEventListener("visibilitychange", now);
    return () => {
      gone = true;
      window.clearInterval(timer);
      window.removeEventListener("focus", now);
      document.removeEventListener("visibilitychange", now);
    };
  }, [reloadLedger, reloadNotes]);
}

export function useLedger(): {
  ledger: Ledger | null;
  error: string | null;
  reload: () => Promise<boolean>;
} {
  const { data, error, reload } = useFetched(fetchEntries);
  return { ledger: data, error, reload };
}

// the viewer notes and the inbox (DF-3): fetched with the ledger, failing alone
export function useNotes(): {
  notes: NotesData | null;
  error: string | null;
  reload: () => Promise<boolean>;
  set: (d: NotesData) => void;
} {
  const { data, error, reload, set } = useFetched(fetchNotes);
  return { notes: data, error, reload, set };
}
