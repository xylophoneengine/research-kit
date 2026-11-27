import { useCallback, useEffect, useRef, useState } from "react";
import { fetchLedger, fetchNotes, type Ledger, type NotesData } from "@/lib/ledger";

// data fetched on mount and on window focus; a failed fetch keeps the last good data
// and sets `error`; `set` puts in data a write answered with (newer than any fetch in flight)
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

  useEffect(() => {
    reload();
    window.addEventListener("focus", reload);
    return () => window.removeEventListener("focus", reload);
  }, [reload]);

  return { data, error, reload, set };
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
