import { useCallback, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Val } from "@/components/EntryDetail";
import { IdLink, Linked } from "@/components/IdLink";
import { LoadError } from "@/components/LoadError";
import { byId, claimText, fetchLog, logTime, type Entry, type Ledger, type LogLine } from "@/lib/ledger";
import { useSettled } from "@/lib/search";
import { useOfLedger } from "@/useLedger";

const PAGE = 200;

// a name for each line that stays when newer ones come above it: entries can have two lines
// of one second
function keyed(lines: LogLine[]): [string, LogLine][] {
  const seen = new Map<string, number>();
  return lines.map((v) => {
    const k = `${v.id} ${v.ts} ${v.ev}`;
    const n = seen.get(k) ?? 0;
    seen.set(k, n + 1);
    return [`${k} ${n}`, v];
  });
}

// `entries`: those of `ledger` that fit the filters; their lines are asked for piece by piece,
// and again when the ledger changes
export function Log({
  ledger,
  entries,
  ledgerIds,
}: {
  ledger: Ledger;
  entries: Entry[];
  ledgerIds: Set<string>;
}) {
  const [n, setN] = useState(PAGE);
  const [oldest, setOldest] = useState(false); // B11: newest first unless switched
  const idx = useMemo(() => byId(ledger), [ledger]);
  const which = useSettled(
    entries.length === ledger.entries.length ? "all" : entries.map((e) => e.id).join(" "),
  );
  const load = useCallback(
    () =>
      which === ""
        ? Promise.resolve({ events: [], total: 0 })
        : fetchLog(which === "all" ? null : which.split(" "), n, oldest),
    [which, n, oldest],
  );
  const { data, error, reload } = useOfLedger(load, ledger);
  const order = oldest ? "oldest first" : "newest first";

  let last = "";
  return (
    <div className="p-3">
      <div className="mb-2 flex items-center gap-2 text-xs text-muted-foreground">
        <span>imported entries sit on their original date when known</span>
        <Button
          className="ml-auto"
          variant="outline"
          size="sm"
          aria-label={`order: ${order}`}
          title="switch between newest and oldest first"
          onClick={() => setOldest(!oldest)}
        >
          {order}
        </Button>
      </div>
      {error && <LoadError what="the log" error={error} retry={() => void reload()} className="text-xs" />}
      {!data && !error && <p role="status" className="text-xs text-muted-foreground">loading...</p>}
      {keyed(data?.events ?? []).map(([key, v]) => {
        const e = idx.get(v.id);
        if (!e) return null; // newer than the list, which comes in a moment
        const head = v.day !== last;
        last = v.day;
        return (
          <div key={key}>
            {head && <h3 className="mt-3 mb-1 text-xs font-semibold">{v.day}</h3>}
            <div className="flex gap-2 text-xs">
              <span className="w-10 shrink-0 font-mono text-muted-foreground">{logTime(v, e)}</span>
              <span className="w-12 shrink-0">{v.who}</span>
              <span className="min-w-0">
                <IdLink id={e.id} ledgerIds={ledgerIds} /> <Linked text={e.title} ledgerIds={ledgerIds} />{" "}
                <span className="text-muted-foreground">
                  {/* a claim line as the detail pane's history says it (DB-112 F4, D-217) */}
                  {v.ev === "add" ? "added" : v.ev === "claim" ? claimText(v) : null}
                </span>
                {/* B2: what a set wrote, as the detail pane's history line shows it */}
                {v.ev !== "add" && v.ev !== "claim" &&
                  Object.entries(v.f).map(([k, x]) => (
                    <span key={k} className="ml-2">
                      <span className="text-muted-foreground">{k}=</span>
                      <Val v={x} ids={ledgerIds} />
                    </span>
                  ))}
              </span>
            </div>
          </div>
        );
      })}
      {data && data.total > data.events.length && (
        <Button className="mt-3" variant="outline" size="sm" onClick={() => setN(n + PAGE)}>
          show {PAGE} more
        </Button>
      )}
    </div>
  );
}
