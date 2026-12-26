import { useCallback, useEffect, useRef, useState } from "react";
import { fetchEntries, fetchHead, fetchNotes, type Head } from "@/lib/api";
import type { Ledger, NotesData } from "@/lib/types";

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

// how often an open, visible viewer asks GET /api/head whether the ledger or the notes changed
export const POLL_MS = 2000;
// a part whose reload failed is asked for again with the first probe after this long
const RETRY_MS = 2.5 * POLL_MS;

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
// visible, and at once on focus or when the page shows again. A part is fetched again
// when its stamp is another one than before: the first answer, a server that went
// (the error shows) or came back, and RETRY_MS after a reload of it failed. A
// reload replaces the data in place: nothing remounts, so a typed draft, the selection,
// filters (the route) and scroll stay. One probe at a time; it times out (makeProbe).
// ponytail: while agents append every few seconds, each probe that sees a new stamp
// refetches the whole list (0.8 MB for 2000 entries), so up to one per POLL_MS, and what is
// open of the ledger with it (useOfLedger). Upgrade path if that hurts: only the
// entries that changed (a `since` query on /api/entries), or the list in pages.
export function useLive(reloadLedger: () => Promise<boolean>, reloadNotes: () => Promise<boolean>): void {
  useEffect(() => {
    const seen: Partial<Record<keyof Head, string | null>> = {}; // null: no answer
    const reload = { ledger: reloadLedger, notes: reloadNotes };
    let gone = false;
    const apply = (got: Head | null): void => {
      if (gone) return;
      for (const k of ["ledger", "notes"] as const) {
        const stamp = got ? got[k] : null;
        if (seen[k] === stamp) continue;
        seen[k] = stamp;
        void reload[k]().then((ok) => {
          if (!ok && got) window.setTimeout(() => seen[k] === stamp && delete seen[k], RETRY_MS);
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
