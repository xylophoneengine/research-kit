import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Val } from "@/components/EntryDetail";
import { IdLink, Linked } from "@/components/IdLink";
import { claimText, logRows, type Entry, type Ev } from "@/lib/ledger";

const PAGE = 200;

export function Log({
  entries,
  events,
  ledgerIds,
}: {
  entries: Entry[];
  events: Ev[];
  ledgerIds: Set<string>;
}) {
  const [n, setN] = useState(PAGE);
  const [oldest, setOldest] = useState(false); // B11: newest first unless switched
  const rows = useMemo(() => logRows(entries, events, oldest), [entries, events, oldest]);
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
      {rows.slice(0, n).map(({ v, e, day, time }) => {
        const head = day !== last;
        last = day;
        return (
          <div key={v.line}>
            {head && <h3 className="mt-3 mb-1 text-xs font-semibold">{day}</h3>}
            <div className="flex gap-2 text-xs">
              <span className="w-10 shrink-0 font-mono text-muted-foreground">{time}</span>
              <span className="w-12 shrink-0">{v.who}</span>
              <span className="min-w-0">
                <IdLink id={e.id} ledgerIds={ledgerIds} /> <Linked text={e.title} ledgerIds={ledgerIds} />{" "}
                <span className="text-muted-foreground">
                  {/* a claim line as the detail pane's history says it (DB-112 F4, D-217) */}
                  {v.ev === "add" ? "added" : v.ev === "claim" ? claimText(events, v) : null}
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
      {rows.length > n && (
        <Button className="mt-3" variant="outline" size="sm" onClick={() => setN(n + PAGE)}>
          show {PAGE} more
        </Button>
      )}
    </div>
  );
}
