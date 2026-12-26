// the pane of one entry: loads it, then draws it
import { EntryPane, type PaneProps } from "@/components/pane/EntryPane";
import { useCallback, useEffect, useMemo } from "react";
import { LoadError } from "@/components/shared/LoadError";
import { fetchEntry } from "@/lib/api";
import { useOfLedger } from "@/useLedger";

// The pane of entry `id`: at once what the list says of it, the rest when it is loaded; again
// after a change of the ledger, what was there stays until then. `onSettled`: the first answer,
// or why there is none, is on screen.
export function EntryDetail({ id, onSettled, ...props }: PaneProps & { id: string; onSettled?: () => void }) {
  const { ledger } = props;
  const load = useCallback(() => fetchEntry(id), [id]);
  const { data, error, reload } = useOfLedger(load, ledger);
  const settled = data !== null || error !== null;
  useEffect(() => {
    if (settled) onSettled?.();
  }, [settled]); // the first answer only
  const row = useMemo(() => ledger.entries.find((e) => e.id === id), [ledger, id]);
  if (!row) return <p className="p-4 text-sm">no such entry: {id}</p>;
  return (
    <EntryPane
      {...props}
      e={data?.entry ?? { ...row, note: "", refs: [] }}
      events={data?.events ?? null}
      missing={error && <LoadError what={id} error={error} retry={() => void reload()} className="mt-2 text-sm" />}
    />
  );
}
