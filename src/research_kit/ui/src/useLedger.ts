import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchHead, fetchLedger, fetchNotes, nextLoad, type Head, type Ledger, type LiveState, type NotesData,
} from "@/lib/ledger";

// how often an open, visible viewer asks GET /api/head whether the ledger or the notes changed
export const POLL_MS = 2000;

// data fetched when `reload` is called (useLive calls it); a failed fetch keeps the last
// good data and sets `error`; `set` puts in data a write answered with (newer than any
// fetch in flight)
export function useFetched<T>(load: () => Promise<T>): {
  data: T | null;
  error: string | null;
  reload: () => void;
  set: (d: T) => void;
} {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const seq = useRef(0);

  const reload = useCallback((): void => {
    const mine = ++seq.current;
    load().then(
      (d) => {
        if (mine !== seq.current) return; // a newer request is in flight
        setData(d);
        setError(null);
      },
      (err: unknown) => {
        if (mine !== seq.current) return;
        // keep the previous data: last good data stays on screen
        setError(err instanceof Error ? err.message : String(err));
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

// B1: the first load, then a probe of GET /api/head every POLL_MS while the page is
// visible, and at once on focus or when the page shows again; a part is fetched again
// only when its stamp changed (nextLoad). A reload replaces the data in place: nothing
// remounts, so a typed draft, the selection, filters (the route) and scroll stay.
export function useLive(reloadLedger: () => void, reloadNotes: () => void): void {
  useEffect(() => {
    let state: LiveState = { last: null, down: false };
    let busy = false; // one probe at a time
    let gone = false;
    const apply = (got: Head | null): void => {
      if (gone) return;
      const r = nextLoad(state, got);
      state = r.state;
      for (const k of r.load) (k === "ledger" ? reloadLedger : reloadNotes)();
    };
    const probe = (first = false): void => {
      if (busy || (!first && document.visibilityState !== "visible")) return;
      busy = true;
      fetchHead()
        .then(apply, () => apply(null))
        .finally(() => {
          busy = false;
        });
    };
    const now = (): void => probe();
    probe(true); // the first load, also in a tab opened in the background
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
  reload: () => void;
} {
  const { data, error, reload } = useFetched(fetchLedger);
  return { ledger: data, error, reload };
}

// the viewer notes and the inbox (DF-3): fetched with the ledger, failing alone
export function useNotes(): {
  notes: NotesData | null;
  error: string | null;
  reload: () => void;
  set: (d: NotesData) => void;
} {
  const { data, error, reload, set } = useFetched(fetchNotes);
  return { notes: data, error, reload, set };
}
