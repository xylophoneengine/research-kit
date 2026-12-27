// Above the list of one file: from the file to its reason, as far as the ledger tells
// (GET /api/origin, viewer/entries.py `origin`).
import { useCallback } from "react";
import { IdLink } from "@/components/shared/IdLink";
import { fetchJson } from "@/lib/api";
import type { Ledger } from "@/lib/types";
import { useOfLedger } from "@/useLedger";

const PARTS = [["made", "made by"], ["because", "because of"], ["checked", "checked in"]] as const;
type Origin = Partial<Record<(typeof PARTS)[number][0], string>>;

export function FileOrigin({ path, ledger }: { path: string; ledger: Ledger }) {
  const load = useCallback(() => fetchJson<Origin>(`/api/origin?file=${encodeURIComponent(path)}`), [path]);
  const { data } = useOfLedger(load, ledger); // no answer: no line, the list stands without it
  if (!data?.made) return null;
  return (
    <p data-origin className="px-3 py-1 text-sm">
      {PARTS.filter(([k]) => data[k]).map(([k, word], i) => (
        <span key={k}>
          {i > 0 && ", "}
          {word} <IdLink id={data[k] as string} />
        </span>
      ))}
    </p>
  );
}
