// The trace as a flowchart (T-546, D-660), read from left to right in the order of time: why
// an entry exists, the entry, what came of it. Nested flex rows and CSS borders, nothing is
// measured: it looks the same at every zoom. A click on a card shows its entry in the pane.
import { useCallback, useContext, useEffect, useRef, type ReactNode } from "react";
import { EntryIndex, IdLink, InOverlay } from "@/components/IdLink";
import { Split } from "@/components/Split";
import { StatusBadge } from "@/components/StatusBadge";
import { TypeBadge } from "@/components/TypeBadge";
import { buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { chainEnd, formatRoute, parseRoute, shownStatus, type Ledger, type Route } from "@/lib/ledger";
import { Maximize2Icon } from "lucide-react";
import {
  fetchTrace, notDrawn, traceHref, trees, type Brief, type EntryTrace, type PathTrace, type TraceNode, type Twig,
} from "@/lib/trace";
import { cn } from "@/lib/utils";
import { useFetched } from "@/useLedger";

const FEW = 8; // ids named in the line about what is not drawn
const BOX = "block w-56 shrink-0 rounded-md border bg-card px-2 py-1.5 text-left";
const LINK = "outline-none hover:bg-muted focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50";
// lines and arrow heads, 2px: 4.7:1 on the light background, 7.6:1 on the dark one
const WIRE = "bg-muted-foreground";
// the row of headings stays on top while the chart scrolls under it; the area that scrolls has
// no padding of its own, else the cards would show above the row
const HEAD = "sticky top-0 z-10 bg-background pt-3 pb-1 text-xs font-semibold uppercase text-muted-foreground";

// An entry as one link that shows it in the pane and keeps the chart. Title and status are
// the ledger's own where it has them: the trace cuts a long title.
function Card({
  n,
  top,
  date,
  selected,
  children,
  main,
}: {
  n: Brief;
  top?: string; // its relation to the card it is tied to
  date: string;
  selected: string | null;
  children?: ReactNode;
  main?: React.Ref<HTMLAnchorElement>; // the entry in the middle
}) {
  const e = useContext(EntryIndex).entries.get(n.id);
  const status = e ? shownStatus(e) : n.status;
  const title = e?.title ?? n.title;
  const here = selected === n.id;
  const over = useContext(InOverlay);
  return (
    <a
      ref={main}
      data-card={n.id}
      href={formatRoute({ ...parseRoute(location.hash), ...(over ? { te: n.id } : { e: n.id }) })}
      aria-current={here ? "true" : undefined}
      className={cn(BOX, LINK, main && "border-primary", here && "bg-muted")}
    >
      <span className="flex justify-between gap-2 text-xs text-muted-foreground">
        <span>{top}</span>
        <span>{date}</span>
      </span>
      <span className="flex flex-wrap items-center gap-1">
        {/* the badge says the number only: the whole id for a screen reader */}
        <span className="sr-only">{n.id}</span>
        <TypeBadge type={n.type} id={n.id} />
        {status !== "done" && <StatusBadge status={status} />}
      </span>
      <span title={title} className="mt-0.5 line-clamp-3 text-sm break-words">
        {title}
      </span>
      {children}
    </a>
  );
}

// a piece of a connecting line; `head`: with the arrow head (filled, 10px, its tip on the
// card's edge), always towards the later entry
function Line({ head }: { head?: boolean }) {
  return (
    <span aria-hidden="true" data-wire className={"relative block h-0.5 w-6 shrink-0 " + WIRE}>
      {head && (
        <span className="absolute -top-1 right-0 size-0 border-y-[5px] border-l-[10px] border-y-transparent border-l-muted-foreground" />
      )}
    </span>
  );
}

// "+50 -2 in abc1234": what an entry changed in the file, "" when it only names it
const changed = (n: TraceNode): string =>
  [n.add || n.del ? `+${n.add} -${n.del}` : "", n.commit ? `in ${n.commit}` : ""].filter(Boolean).join(" ");

// The cards tied to one card, below each other, with the lines to it: left of it what led
// there (`up`), right of it what came of it.
function Kids({ of, rest, up, selected }: { of: Twig[]; rest?: ReactNode; up: boolean; selected: string | null }) {
  const rows: { key: string; el: ReactNode }[] = of.map(({ n, kids, rest: left }) => {
    const more = left && (
      <a href={traceHref(n.id)} className={cn(BOX, LINK, "w-auto text-xs text-muted-foreground")}>
        {left}
      </a>
    );
    const under = <Kids of={kids} rest={more} up={up} selected={selected} />;
    return {
      key: n.id,
      el: (
        <>
          {up && under}
          <Card n={n} top={n.label.toLowerCase()} date={n.date} selected={selected}>
            {changed(n) && <span className="block text-xs text-muted-foreground">{changed(n)}</span>}
          </Card>
          {!up && under}
        </>
      ),
    };
  });
  if (rest) rows.push({ key: "", el: rest });
  if (rows.length === 0) return null;
  return (
    <>
      {!up && <Line />}
      <ul>
        {rows.map(({ key, el }, i) => (
          <li key={key} className={cn("relative flex items-center py-1", up && "justify-end")}>
            {!up && <Line head />}
            {el}
            {up && <Line />}
            {/* the line along the cards, from the middle of the first to the middle of the last */}
            <span
              aria-hidden="true"
              className={cn(
                "absolute w-0.5",
                WIRE,
                up ? "right-0" : "left-0",
                i === 0 ? "top-[calc(50%-1px)]" : "top-0",
                i === rows.length - 1 ? "bottom-[calc(50%-1px)]" : "bottom-0",
              )}
            />
          </li>
        ))}
      </ul>
      {up && <Line head />}
    </>
  );
}

// one column of the chart: its heading, then its cards in the middle of the chart's height
function Part({
  title,
  empty,
  pad,
  children,
}: {
  title?: string; // none: the middle, a blank of the same height keeps the three columns level
  empty?: string | false;
  pad?: string;
  children?: ReactNode;
}) {
  return (
    <section className="flex flex-col">
      {title ? (
        <h3 className={HEAD}>
          <span className={cn("sticky left-4 block w-fit", pad)}>{title}</span>
        </h3>
      ) : (
        <div aria-hidden="true" className={HEAD}>
          &nbsp;
        </div>
      )}
      <div className="flex flex-1 items-center">
        {empty ? <p data-empty className={cn("w-56 text-xs text-muted-foreground", pad)}>{empty}</p> : children}
      </div>
    </section>
  );
}

function Chart({ t, selected, start }: { t: EntryTrace | PathTrace; selected: string | null; start: boolean }) {
  const { up, down } = trees(t);
  const mid = useRef<HTMLElement>(null);
  useEffect(() => {
    if (start) mid.current?.scrollIntoView?.({ block: "center", inline: "center" }); // jsdom has none
  }, []); // once, when the chart appears: a reload does not move it
  // the kit fills the left side first: an empty one is empty. The right one may be left out
  // (a server still running from an older kit names no side)
  const full = t.cut.some((c) => c.why === "node cap" && c.side !== "up");
  // what it replaced and what replaced it is no card: the line above the chart says it
  const replaces = t.kind === "entry" && t.head.chain.indexOf(t.root) > 0;
  const replaced = t.kind === "entry" && t.head.superseded_by !== "";
  return (
    <div className="flex w-max px-4 pb-4">
      <Part
        title="Why it exists"
        pad="pr-6"
        empty={
          up.length === 0 &&
          (t.kind === "path" ? "no entry names this file" : `nothing ${replaces ? "else " : ""}recorded before it`)
        }
      >
        <Kids of={up} up selected={selected} />
      </Part>
      <Part>
        {t.kind === "path" ? (
          <div ref={mid as React.Ref<HTMLDivElement>} data-card={t.root} className={cn(BOX, "border-primary")}>
            <div className="text-xs text-muted-foreground">file</div>
            <div className="font-mono text-xs break-all">{t.root}</div>
            <div className="mt-0.5 text-xs text-muted-foreground">
              named by {t.head.named_by} {t.head.named_by === 1 ? "entry" : "entries"}, changed by {t.head.traced}
            </div>
          </div>
        ) : (
          <Card n={t.head} date={t.head.created} selected={selected} main={mid as React.Ref<HTMLAnchorElement>}>
            {t.head.desc && <span className="mt-0.5 block text-xs break-words text-muted-foreground">{t.head.desc}</span>}
          </Card>
        )}
      </Part>
      {t.kind === "entry" && (
        <Part
          title="What came of it"
          pad="pl-12"
          empty={
            down.length === 0 &&
            (full ? "not drawn, the chart is full" : replaced ? "nothing else came of it" : "nothing came of it yet")
          }
        >
          <Kids of={down} up={false} selected={selected} />
        </Part>
      )}
    </div>
  );
}

// "replaced by D-8, which holds now: D-1 → D-3 → D-8", or of D-8 itself "replaces D-3: D-1 → ..."
function Chain({ h, ids, className }: { h: EntryTrace["head"]; ids: Set<string>; className: string }) {
  const { entries } = useContext(EntryIndex);
  const at = h.chain.indexOf(h.id);
  if (!h.superseded_by && at < 1) return null;
  const link = (id: string): ReactNode => <IdLink id={id} ledgerIds={ids} />;
  const chain = h.chain.map((x, i) => (
    <span key={x}>
      {i > 0 && " → "}
      {link(x)}
    </span>
  ));
  return (
    <p data-chain className={cn("text-sm", className)}>
      {!h.superseded_by ? (
        <>
          replaces {link(h.chain[at - 1])}
          {h.chain.length > 2 && <>: {chain}</>}
        </>
      ) : at === h.chain.length - 1 ? (
        <>replaced by {link(h.superseded_by)}</> // not in the ledger: the link says "unknown"
      ) : (
        <>
          replaced by {link(h.in_force || h.superseded_by)}, which{" "}
          {chainEnd(entries, h.chain) === "dropped" ? "was dropped" : "holds now"}: {chain}
        </>
      )}
    </p>
  );
}

// `root`: an entry id, a file's path or a commit, as typed in the address: text everywhere
export function Trace({
  root,
  selected,
  ledger,
  ids,
  corner,
}: {
  root: string;
  selected: string | null;
  ledger: Ledger;
  ids: Set<string>;
  corner?: ReactNode; // lies over the chart, bottom right
}) {
  const read = useCallback(() => fetchTrace(root), [root]);
  const { data: t, error, reload } = useFetched(read);
  useEffect(() => void reload(), [ledger, reload]); // at once, then whenever the ledger changed
  const left = t ? notDrawn(t) : [];
  // the kit walks two steps, from a commit's entries one
  const steps = t?.kind === "commit" ? 1 : 2;
  const ends = (t?.kind === "commit" ? t.entries.flatMap((x) => x.nodes) : (t?.nodes ?? [])).some((n) => n.depth >= steps);
  return (
    <div data-trace className="flex h-full flex-col">
      {error && (
        <p role="alert" className="px-4 pt-2 text-sm">
          could not load the trace: {error}
        </p>
      )}
      {!t && !error && (
        <p role="status" className="p-4 text-sm text-muted-foreground">
          loading...
        </p>
      )}
      {t?.kind === "commit" && (
        <p className="px-4 pt-2 text-sm break-words">
          <span className="font-mono">{t.head.short}</span>{" "}
          <span className="text-muted-foreground">{t.head.date.slice(0, 10)}</span> {t.head.subject}
          {(t.head.why || t.entries.length === 0) && (
            <span className="block text-muted-foreground">
              {t.head.source === "none" ? "no task needed" : t.head.why}
            </span>
          )}
        </p>
      )}
      {t?.kind === "entry" && <Chain h={t.head} ids={ids} className="px-4 pt-2" />}
      <div className="relative flex min-h-0 flex-1 flex-col">
        {t && (
          <div data-scroll className="min-h-0 flex-1 scroll-pt-10 overflow-auto">
            {t.kind === "commit" ? (
              t.entries.map((x, i) => (
                <div key={x.root} className="mb-4">
                  <Chain h={x.head} ids={ids} className="sticky left-0 w-fit px-4 pt-3" />
                  <Chart t={x} selected={selected} start={i === 0} />
                </div>
              ))
            ) : (
              <Chart t={t} selected={selected} start />
            )}
          </div>
        )}
        {corner && <div className="absolute right-4 bottom-4 z-20">{corner}</div>}
      </div>
      {left.length > 0 && (
        <p className="border-t px-4 py-1 text-xs text-muted-foreground">
          {left.length} more {left.length === 1 ? "entry is" : "entries are"} not drawn, the chart is full:{" "}
          {left.slice(0, FEW).map((x, i) => (
            <span key={x}>
              {i > 0 && ", "}
              <IdLink id={x} ledgerIds={ids} />
            </span>
          ))}
          {left.length > FEW && ` and ${left.length - FEW} more`}
        </p>
      )}
      {ends && (
        <p className="border-t px-4 py-1 text-xs text-muted-foreground">
          The chart ends {steps === 1 ? "one step" : "two steps"} from the {t?.kind === "path" ? "file" : "entry"}: click a card,
          then its trace link, to go on from there.
        </p>
      )}
    </div>
  );
}

// The trace over the page (D-662): nearly the whole window, the page below stays as it is.
// `pane`: the entry `te` as App shows one. Links in here are followed in place (no history
// step), so the browser Back closes the layer whatever was read in it.
export function TraceOverlay({
  root,
  selected,
  pane,
  ledger,
  ids,
  patch,
  onClose,
}: {
  root: string;
  selected: string | null;
  pane: ReactNode;
  ledger: Ledger;
  ids: Set<string>;
  patch: (p: Partial<Route>) => void;
  onClose: () => void;
}) {
  const own = formatRoute({ ...parseRoute(""), tab: "trace", root, e: selected });
  const follow = (ev: React.MouseEvent): void => {
    if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    const a = (ev.target as Element).closest("a");
    const href = a?.getAttribute("href") ?? "";
    if (!href.startsWith("#") || a?.target) return;
    ev.preventDefault();
    patch(parseRoute(href));
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        aria-describedby={undefined}
        onClick={follow}
        // Esc in a text box only leaves the box: closing the layer would drop what was typed.
        // The layer takes the focus, else the page below would act on the next key
        onEscapeKeyDown={(ev) => {
          const box = (ev.target as Element).closest<HTMLElement>("textarea,input,[contenteditable]");
          if (!box) return;
          ev.preventDefault();
          box.closest<HTMLElement>('[role="dialog"]')?.focus();
        }}
        className="top-4 right-4 bottom-4 left-4 flex w-auto max-w-none translate-x-0 translate-y-0 flex-col gap-0 overflow-hidden rounded-lg border bg-background p-0 text-foreground ring-0 sm:max-w-none"
      >
        <DialogTitle className="shrink-0 truncate border-b py-3 pr-12 pl-4">Trace of {root}</DialogTitle>
        <InOverlay.Provider value={true}>
          <Split
            left={
              <Trace
                key={root}
                root={root}
                selected={selected}
                ledger={ledger}
                ids={ids}
                corner={
                  <a
                    href={"/" + own}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label="open in its own tab"
                    title="open in its own tab"
                    className={buttonVariants({ variant: "outline", size: "icon-sm" })}
                  >
                    <Maximize2Icon />
                  </a>
                }
              />
            }
            right={pane}
          />
        </InOverlay.Provider>
      </DialogContent>
    </Dialog>
  );
}
