// The time line under an entry's trace (D-682): the entries of its stage in the order they
// were logged, the traced one among its neighbours. It says order in time and nothing else,
// so it has a thin grey line and no look of the legend.
import { useEffect, useRef } from "react";
import { ChevronLeftIcon, ChevronRightIcon } from "lucide-react";
import { TypeBadge, typeNumber } from "@/components/TypeBadge";
import { Button } from "@/components/ui/button";
import { fmtTs, type Entry } from "@/lib/ledger";
import { traceHref } from "@/lib/trace";
import { cn } from "@/lib/utils";

const SIDE = 15; // cards to each side of the present one
// its own stage for a stage, "" without one
const stageOf = (e: Entry): string => (e.type === "stage" ? e.id : e.stage);
const logged = (e: Entry): number => Date.parse(e.created) || 0;
// room to scroll the first and the last card to the middle: half the row less half a card
const ROOM = "w-[calc(50%-5.5rem)] shrink-0";
// set by a step or a card: the strip of that entry takes the keyboard there (A11). The trace
// is drawn anew for each entry, so a strip cannot keep the focus itself
let due: { to: string; step: string } | null = null;

// "earlier" or "later": a link to the neighbour's trace, off without one
function Step({ to, later }: { to?: Entry; later?: boolean }) {
  const inside = later ? (
    <>
      later
      <ChevronRightIcon />
    </>
  ) : (
    <>
      <ChevronLeftIcon />
      earlier
    </>
  );
  return to ? (
    <Button asChild variant="outline" size="xs">
      <a href={traceHref(to.id)} data-to={to.id} data-step={later ? "later" : "earlier"}>
        {inside}
      </a>
    </Button>
  ) : (
    <Button variant="outline" size="xs" disabled>
      {inside}
    </Button>
  );
}

export function TimeStrip({ id, entries }: { id: string; entries: Entry[] }) {
  const self = useRef<HTMLElement>(null);
  const row = useRef<HTMLOListElement>(null);
  const present = entries.find((e) => e.id === id);
  // once per entry, not on a reload; scrollIntoView would move the chart too
  useEffect(() => {
    const r = row.current;
    const c = r?.querySelector<HTMLElement>("[aria-current]");
    if (r && c) r.scrollLeft = c.offsetLeft - (r.clientWidth - c.offsetWidth) / 2;
    // the same button again, the present card where it is off at an end
    const d = due;
    due = null;
    if (d?.to === id) {
      (self.current?.querySelector<HTMLElement>(`a[data-step="${d.step}"]`) ?? c)?.focus({ preventScroll: true });
    }
  }, [id]);
  const remember = (ev: React.MouseEvent): void => {
    const a = (ev.target as Element).closest("a");
    const to = a?.dataset.to ?? a?.dataset.at;
    if (!to || to === id || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    due = { to, step: a?.dataset.step ?? "" };
  };
  if (!present) return null;
  const stage = stageOf(present);
  // a stable sort: entries of one moment keep the ledger's own order
  const all = entries.filter((e) => stageOf(e) === stage).sort((a, b) => logged(a) - logged(b));
  const at = all.indexOf(present);
  const shown = all.slice(Math.max(0, at - SIDE), at + SIDE + 1);
  return (
    <section ref={self} data-strip aria-label="in time" className="shrink-0 border-t" onClick={remember}>
      <div className="flex items-center gap-2 px-4 py-1 text-xs">
        <h3 className="mr-auto font-medium">
          In time, {stage ? typeNumber("stage", stage) : "without a stage"}: entry {at + 1} of {all.length}
        </h3>
        <Step to={all[at - 1]} />
        <Step to={all[at + 1]} later />
      </div>
      <ol ref={row} className="relative flex overflow-x-auto px-4 pb-2">
        <li aria-hidden="true" className={ROOM} />
        {shown.map((e, i) => {
          const time = fmtTs(e.created);
          // the day only where it differs from the card before; the present card, which the
          // row opens on, always says it (A10)
          const same = e !== present && i > 0 && fmtTs(shown[i - 1].created).slice(0, 10) === time.slice(0, 10);
          return (
            <li key={e.id} className="flex shrink-0">
              {i > 0 && <span aria-hidden="true" className="h-px w-3 self-center bg-muted-foreground" />}
              <a
                href={traceHref(e.id)}
                data-at={e.id}
                aria-current={e === present ? "true" : undefined}
                className={cn(
                  "block w-44 rounded-md border bg-card px-2 py-1 outline-none hover:bg-muted",
                  "focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:ring-inset",
                  e === present && "border-primary",
                )}
              >
                <span data-when className="block text-xs text-muted-foreground">
                  {(same && time.slice(11)) || time}
                </span>
                <span className="sr-only">{e.id}</span>
                <TypeBadge type={e.type} id={e.id} />
                <span title={e.title} className="line-clamp-2 text-sm break-words">
                  {e.title}
                </span>
              </a>
            </li>
          );
        })}
        <li aria-hidden="true" className={ROOM} />
      </ol>
    </section>
  );
}
