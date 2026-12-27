// The time line under a trace (D-682): the entries of a stage in the order they were logged,
// the selected one (else the origin of the trace) among its neighbours. A click selects, as
// one in the chart does (D-712). It says order in time and nothing else, so it has a thin
// grey line and no look of the legend.
import { useContext, useEffect, useRef } from "react";
import { ChevronLeftIcon, ChevronRightIcon, MapPinIcon, SearchIcon } from "lucide-react";
import { InOverlay } from "@/components/shared/IdLink";
import { TypeBadge, typeNumber } from "@/components/shared/TypeBadge";
import { Button } from "@/components/ui/button";
import { fmtTs } from "@/lib/entry";
import type { Entry } from "@/lib/types";
import { selectHref, traceHref } from "@/lib/trace";
import { cn } from "@/lib/utils";

const SIDE = 15; // cards to each side of the present one
// its own stage for a stage, "" without one
const stageOf = (e: Entry): string => (e.type === "stage" ? e.id : e.stage);
const logged = (e: Entry): number => Date.parse(e.created) || 0;
// room to scroll the first and the last card to the middle: half the row less half a card
const ROOM = "w-[calc(50%-5.5rem)] shrink-0";

// the looks in chart and time line (D-712): the selected card has a frame, the entry that the
// trace is of has this mark; one card can have both
export const SELECTED = "border-primary bg-muted ring-2 ring-primary";
export function Origin() {
  return (
    <span
      data-origin
      className="inline-flex items-center gap-0.5 rounded-sm bg-primary px-1 text-xs font-medium text-primary-foreground"
    >
      <MapPinIcon aria-hidden="true" className="size-3" />
      origin<span className="sr-only"> of this trace</span>
    </span>
  );
}

// "earlier" or "later": selects the neighbour. Without one it is off, but the same element
// that can have the focus: the keyboard stays on the button (A11)
function Step({ href, later }: { href?: string; later?: boolean }) {
  return (
    <Button asChild variant="outline" size="xs" className="aria-disabled:pointer-events-none aria-disabled:opacity-50">
      <a href={href} role="link" tabIndex={0} aria-disabled={!href} data-step={later ? "later" : "earlier"}>
        {!later && <ChevronLeftIcon />}
        {later ? "later" : "earlier"}
        {later && <ChevronRightIcon />}
      </a>
    </Button>
  );
}

export function TimeStrip({ root, selected, entries, near }: {
  root: string;
  selected: string | null;
  entries: Entry[];
  near: (id: string) => boolean; // the chart holds it or can grow to it; else its card is pale
}) {
  const over = useContext(InOverlay);
  const row = useRef<HTMLOListElement>(null);
  const present = entries.find((e) => e.id === selected) ?? entries.find((e) => e.id === root);
  // once per entry, not on a reload; scrollIntoView would move the chart too
  useEffect(() => {
    const r = row.current;
    const c = r?.querySelector<HTMLElement>("[data-present]");
    if (r && c) r.scrollLeft = c.offsetLeft - (r.clientWidth - c.offsetWidth) / 2;
  }, [present?.id]);
  if (!present) return null;
  const stage = stageOf(present);
  // a stable sort: entries of one moment keep the ledger's own order
  const all = entries.filter((e) => stageOf(e) === stage).sort((a, b) => logged(a) - logged(b));
  const at = all.indexOf(present);
  const shown = all.slice(Math.max(0, at - SIDE), at + SIDE + 1);
  const to = (e?: Entry): string | undefined => e && selectHref(e.id, over);
  return (
    <section data-strip aria-label="in time" className="shrink-0 border-t">
      <div className="flex items-center gap-2 px-4 py-1 text-xs">
        <h3 className="mr-auto font-medium">
          In time, {stage ? typeNumber("stage", stage) : "without a stage"}: entry {at + 1} of {all.length}
        </h3>
        <Step href={to(all[at - 1])} />
        <Step href={to(all[at + 1])} later />
      </div>
      {/* the padding on top is room for the frame of the selected card */}
      <ol ref={row} className="relative flex overflow-x-auto px-4 pt-0.5 pb-2">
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
                href={to(e)}
                data-at={e.id}
                data-present={e === present || undefined}
                aria-current={e.id === selected ? "true" : undefined}
                className={cn(
                  "block w-44 rounded-md border bg-card px-2 py-1 outline-none hover:bg-muted",
                  !near(e.id) && "border-dashed bg-transparent text-muted-foreground",
                  e.id === selected && SELECTED,
                  "focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:ring-inset",
                )}
              >
                <span data-when className="block text-xs text-muted-foreground">
                  {(same && time.slice(11)) || time}
                </span>
                <span className="sr-only">{e.id}</span>
                <span className="flex items-center gap-1">
                  <TypeBadge type={e.type} id={e.id} />
                  {e.id === root && <Origin />}
                </span>
                <span title={e.title} className="line-clamp-2 text-sm break-words">
                  {e.title}
                </span>
              </a>
              {/* no way to it from the origin: its own trace is one click away. It lies on the
                  card's corner by its margins, which take its whole width back */}
              {!near(e.id) && (
                <Button asChild variant="ghost" size="icon-xs" className="mt-1 mr-1 -ml-7">
                  <a
                    href={traceHref(e.id)}
                    data-own={e.id}
                    aria-label={`trace of ${e.id}`}
                    title="no way straight back or forward in time from the origin: open its own trace"
                  >
                    <SearchIcon />
                  </a>
                </Button>
              )}
            </li>
          );
        })}
        <li aria-hidden="true" className={ROOM} />
      </ol>
    </section>
  );
}
