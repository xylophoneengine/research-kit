// The trace as a flowchart (T-546, D-660), read from left to right in the order of time: why
// an entry exists, the entry, what came of it. Nested flex rows and CSS borders, nothing is
// measured: it looks the same at every zoom. A click on a card shows its entry in the pane.
import { Fragment, useCallback, useContext, useEffect, useRef, type ReactNode } from "react";
import { EntryIndex, IdLink, InOverlay } from "@/components/IdLink";
import { Split } from "@/components/Split";
import { StatusBadge } from "@/components/StatusBadge";
import { TypeBadge } from "@/components/TypeBadge";
import { buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { chainEnd, formatRoute, parseRoute, shownStatus, type Ledger, type Route } from "@/lib/ledger";
import { Maximize2Icon } from "lucide-react";
import {
  fetchTrace, notDrawn, traceHref, trees, type Brief, type CommitTrace, type EntryTrace, type PathTrace,
  type TraceNode, type Twig,
} from "@/lib/trace";
import { typeClasses } from "@/lib/typeColor";
import { cn } from "@/lib/utils";
import { useFetched } from "@/useLedger";

const FEW = 8; // ids named in the line about what is not drawn
const BOX = "block w-56 shrink-0 rounded-md border bg-card px-2 py-1.5 text-left";
const LINK = "outline-none hover:bg-muted focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50";
// The looks of the relations (T-561): a colour, the shade of the type badges, and as a second
// sign the kind of line, for the arrow into a box (`line`), the box's left edge (`edge`), its
// label and the legend. Contrast on the background, light / dark: blue 7:1 / 11:1, green
// 5:1 / 14:1, red 6.5:1 / 10:1, violet 7:1 / 11:1, grey 4.7:1 / 7.6:1. Dashes and dots are
// gradients: a border's own are as long as the browser likes.
type Look = { color: string; line: string; edge: string };
const SOLID = { line: "h-1 bg-current", edge: "w-1 bg-current" };
const DOUBLE = { line: "h-1.5 border-y-2 border-current", edge: "w-1.5 border-x-2 border-current" };
const DASHED = {
  line: "h-1 bg-[repeating-linear-gradient(90deg,currentColor_0_8px,transparent_8px_13px)]",
  edge: "w-1 bg-[repeating-linear-gradient(180deg,currentColor_0_8px,transparent_8px_13px)]",
};
const DOTTED = {
  line: "h-1 bg-[repeating-linear-gradient(90deg,currentColor_0_4px,transparent_4px_8px)]",
  edge: "w-1 bg-[repeating-linear-gradient(180deg,currentColor_0_4px,transparent_4px_8px)]",
};
const GREY: Look = { color: "text-muted-foreground", line: "h-0.5 bg-current", edge: "w-0.5 bg-current" };
const RED: Look = { color: typeClasses("debt").text, ...DASHED };
const VIOLET: Look = { color: typeClasses("decision").text, ...DOTTED };
// in the order of the legend
const LOOKS: Record<string, Look> = {
  "BUILT BY": { color: typeClasses("task").text, ...SOLID },
  "CHECKED BY": { color: "text-green-700 dark:text-green-300", ...DOUBLE },
  THEN: GREY,
  RAISED: RED,
  "DECIDED AFTER": VIOLET,
  "BECAUSE OF": RED,
  "RULED BY": VIOLET,
  FOLLOWS: GREY,
  EARLIER: GREY,
  LATER: GREY,
  "CHANGED BY": GREY,
  "RENAMED BY": GREY,
  "NAMED BY": GREY,
};
const lookOf = (rel: string): Look => LOOKS[rel] ?? GREY;
// the lines that join several boxes
const WIRE = "bg-muted-foreground";
// the row of headings stays on top while the chart scrolls under it; the area that scrolls has
// no padding of its own, else the cards would show above the row
const HEAD = "sticky top-0 z-10 bg-background pt-3 pb-1 text-xs font-semibold uppercase text-muted-foreground";

const FOOT = "px-2 pb-1.5 pl-3 text-xs break-words"; // below a box's link

// Who stands behind an entry (T-561): who decided, who reviewed, or who built a task and
// who checked it. Of a task that is not finished nothing is said about checks; of a task a
// server of an older kit says nothing at all.
function Foot({ n }: { n: Brief }) {
  const { entries } = useContext(EntryIndex);
  const said = (by: string, who: string): ReactNode =>
    who && (
      <div data-foot className={FOOT}>
        {by} {who}
      </div>
    );
  if (n.type === "decision" || n.type === "event")
    return said(n.type === "decision" ? "decided by" : "by", n.owner === "user" ? "the user" : n.owner);
  if (n.review) return said("reviewed by", n.owner);
  if (n.built === undefined) return null;
  const text = n.checked?.replace(/\s+/g, " ");
  return (
    <div data-foot className={FOOT}>
      {n.built && <div>built by {n.built}</div>}
      {(n.status === "done" || n.status === "staged") &&
        (n.checks?.length ? (
          <div>
            checked by{" "}
            {n.checks.map((c, i) => (
              <Fragment key={c.id}>
                {i > 0 && ", "}
                {c.owner || "-"} (<IdLink id={c.id} ledgerIds={new Set(entries.has(c.id) ? [c.id] : [])} />
                {c.status !== "done" && `, ${c.status}`})
              </Fragment>
            ))}
          </div>
        ) : text ? (
          <div title={n.checked} className="truncate">
            checked: {text}
          </div>
        ) : (
          <div className="text-muted-foreground">no check recorded</div>
        ))}
    </div>
  );
}

// An entry in a box: its content is one link that shows it in the pane and keeps the chart,
// below it who stands behind it. Title and status are the ledger's own where it has
// them: the trace cuts a long title.
function Card({
  n,
  rel,
  date,
  selected,
  children,
  main,
}: {
  n: Brief;
  rel?: string; // its relation to the card it is tied to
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
  const look = rel === undefined ? undefined : lookOf(rel);
  // a review is named in its label, not again below it
  const review = rel === "CHECKED BY";
  return (
    <div
      data-box
      data-rel={rel}
      className={cn(BOX, "relative overflow-hidden p-0", main && "border-primary", here && "bg-muted")}
    >
      {look && <span aria-hidden="true" data-edge className={cn("absolute inset-y-0 left-0", look.color, look.edge)} />}
      <a
        ref={main}
        data-card={n.id}
        href={formatRoute({ ...parseRoute(location.hash), ...(over ? { te: n.id } : { e: n.id }) })}
        aria-current={here ? "true" : undefined}
        className={cn("block px-2 py-1.5 pl-3", LINK, "focus-visible:ring-inset")}
      >
        <span className="flex justify-between gap-2 text-xs text-muted-foreground">
          <span data-label className={cn("font-medium", look?.color)}>
            {review ? `checked by ${n.owner}` : rel?.toLowerCase()}
          </span>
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
      {!review && <Foot n={n} />}
    </div>
  );
}

// a piece of a connecting line in the look of the relation `rel`, grey and solid without one;
// `head`: with the arrow head (filled, 10px, its tip on the card's edge), always towards the
// later entry
function Line({ head, rel }: { head?: boolean; rel?: string }) {
  const look = rel === undefined ? GREY : lookOf(rel);
  return (
    <span
      aria-hidden="true"
      data-wire
      data-rel={rel}
      className={cn("relative flex h-2.5 w-10 shrink-0 items-center", look.color)}
    >
      <span className={cn("w-full", look.line)} />
      {head && (
        <span
          data-head
          className="absolute top-0 right-0 size-0 border-y-[5px] border-l-[10px] border-y-transparent border-l-current"
        />
      )}
    </span>
  );
}

// one row above the chart: the relations that this chart holds, each with its line and word
function Legend({ t }: { t: EntryTrace | PathTrace | CommitTrace }) {
  const nodes = t.kind === "commit" ? t.entries.flatMap((x) => x.nodes) : t.nodes;
  const rels = Object.keys(LOOKS).filter((r) => nodes.some((n) => n.label === r));
  if (rels.length === 0) return null;
  return (
    <ul data-legend aria-label="relations in this chart" className="flex flex-wrap gap-x-4 border-b px-4 py-1 text-xs">
      {rels.map((r) => (
        <li key={r} className="flex items-center gap-1.5">
          <Line head rel={r} />
          <span className={lookOf(r).color}>{r.toLowerCase()}</span>
        </li>
      ))}
    </ul>
  );
}

// "+50 -2 in abc1234": what an entry changed in the file, "" when it only names it
const changed = (n: TraceNode): string =>
  [n.add || n.del ? `+${n.add} -${n.del}` : "", n.commit ? `in ${n.commit}` : ""].filter(Boolean).join(" ");

// The cards tied to one card, below each other, with the lines to it: left of it what led
// there (`up`), right of it what came of it.
function Kids({ of, rest, up, selected }: { of: Twig[]; rest?: ReactNode; up: boolean; selected: string | null }) {
  const rows: { key: string; rel?: string; el: ReactNode }[] = of.map(({ n, kids, rest: left }) => {
    const more = left && (
      <a href={traceHref(n.id)} className={cn(BOX, LINK, "w-auto text-xs text-muted-foreground")}>
        {left}
      </a>
    );
    const under = <Kids of={kids} rest={more} up={up} selected={selected} />;
    return {
      key: n.id,
      rel: n.label,
      el: (
        <>
          {up && under}
          <Card n={n} rel={n.label} date={n.date} selected={selected}>
            {changed(n) && <span className="block text-xs text-muted-foreground">{changed(n)}</span>}
          </Card>
          {!up && under}
        </>
      ),
    };
  });
  if (rest) rows.push({ key: "", el: rest });
  if (rows.length === 0) return null;
  // the piece they share is grey; one box alone has its look from end to end
  const many = rows.length > 1;
  const only = many ? undefined : rows[0].rel;
  return (
    <>
      {!up && <Line rel={only} />}
      <ul>
        {rows.map(({ key, rel, el }, i) => (
          <li key={key} className={cn("relative flex items-center py-1", up && "justify-end")}>
            {!up && <Line head rel={rel} />}
            {el}
            {/* left of the root the arrow leaves the box: among several each has its own head */}
            {up && <Line head={many} rel={rel} />}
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
      {up && <Line head rel={only} />}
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
        pad="pr-10"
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
          pad="pl-20"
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
      {t && <Legend t={t} />}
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
