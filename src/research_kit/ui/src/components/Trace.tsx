// The trace as a flowchart (T-546, D-660), read from left to right in the order of time: why
// an entry exists, the entry, what came of it. Nested flex rows and CSS borders, nothing is
// measured to draw it: it looks the same at every zoom. A click on a card shows its entry in the pane.
import {
  Fragment, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject,
} from "react";
import { EntryIndex, IdLink, InOverlay } from "@/components/IdLink";
import { MORE } from "@/components/Rows";
import { Split } from "@/components/Split";
import { StatusBadge } from "@/components/StatusBadge";
import { Origin, SELECTED, TimeStrip } from "@/components/TimeStrip";
import { TypeBadge } from "@/components/TypeBadge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { cardStage, chainEnd, formatRoute, parseRoute, shownStatus, type Ledger, type Route } from "@/lib/ledger";
import { StageChip } from "@/components/Board";
import { CrosshairIcon, Maximize2Icon, MinusIcon, PlusIcon } from "lucide-react";
import {
  extend, fetchTrace, notDrawn, pathTo, reachable, selectHref, trees, type Brief, type Check, type CommitTrace, type EntryTrace,
  type PathTrace, type TraceNode, type Twig,
} from "@/lib/trace";
import { cn } from "@/lib/utils";
import { useFetched } from "@/useLedger";

const FEW = 8; // ids named in the line about what is not drawn
const BOX = "block w-56 shrink-0 rounded-md border bg-card px-2 py-1.5 text-left";
const LINK = "outline-none hover:bg-muted focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50";
// The looks of the relations (T-561): a colour and a line, for the arrow into a box, the box's
// left edge, its label and the legend. One look is one meaning and one entry of the legend
// (D-678). The colours, `light dark`, were chosen with the dataviz skill's validator: 4.5:1 or
// more on page and card, told apart with a red-green weakness within one chart.
// `width` and `dash` are SVG's, in px; `twin`: two such strokes side by side. A guess has the
// colour of what it guesses, in a thin broken line: it never looks like a record (DB-364)
type Look = { word: string; color: string; width: number; dash?: string; round?: boolean; twin?: boolean };
// what only says the order in time
const ORDER: Look = { word: "earlier / later", color: "text-muted-foreground", width: 2 };
// the word on the box; not by its side of the root: a task that a decision or debt names is
// drawn right of it though it may be older, and so are the older entries behind that task
const WHEN: Record<string, string> = { FOLLOWS: "earlier", EARLIER: "earlier", THEN: "later", LATER: "later" };
// in the order of the legend
export const LOOKS: Record<string, Look> = {
  "BUILT BY": { word: "built by", color: "text-blue-600 dark:text-blue-400", width: 4 },
  "BUILT BY?": { word: "built by? (guess)", color: "text-blue-600 dark:text-blue-400", width: 2, dash: "6 4" },
  "CHECKED BY?": { word: "checked by? (guess)", color: "text-green-700 dark:text-green-300", width: 2, dash: "3 3", twin: true },
  RAISED: { word: "raised", color: "text-red-600 dark:text-red-500", width: 4, dash: "7 4" },
  "BECAUSE OF": { word: "because of", color: "text-amber-900 dark:text-amber-500", width: 4, dash: "12 3 4 3" },
  "BECAUSE OF?": { word: "because of? (guess)", color: "text-amber-900 dark:text-amber-500", width: 2, dash: "12 3 4 3" },
  "DECIDED AFTER": { word: "decided after", color: "text-violet-900 dark:text-[#b355fb]", width: 4, dash: "0.1 7", round: true },
  "RULED BY": { word: "ruled by", color: "text-fuchsia-700 dark:text-fuchsia-200", width: 4, dash: "18 5" },
  "RULED BY?": { word: "ruled by? (guess)", color: "text-fuchsia-700 dark:text-fuchsia-200", width: 2, dash: "18 5" },
  REPAIRS: { word: "repairs", color: "text-cyan-900 dark:text-teal-600", width: 2, dash: "7 4", twin: true },
  LINKED: { word: "linked", color: "text-neutral-600 dark:text-neutral-300", width: 2, dash: "2 4" },
  THEN: ORDER,
  FOLLOWS: ORDER,
  EARLIER: ORDER,
  LATER: ORDER,
  "CHANGED BY": { word: "changed by", color: "text-sky-800 dark:text-cyan-600", width: 8, dash: "2 3" },
  "RENAMED BY": { word: "renamed by", color: "text-lime-900 dark:text-lime-600", width: 2, dash: "0.1 5", round: true, twin: true },
  "NAMED BY": { word: "named by", color: "text-indigo-500 dark:text-yellow-200", width: 2, dash: "10 3 2 3 2 3" },
};
const lookOf = (rel: string): Look => LOOKS[rel] ?? ORDER;

// a look's stroke across its box (a piece of line) or `down` it (a box's left edge): SVG, so
// dashes and dots are as long in every browser
function Stroke({ look: { width, dash, round, twin }, down }: { look: Look; down?: boolean }) {
  const thick = twin ? 3 * width : width;
  return (
    <svg width={down ? thick : "100%"} height={down ? "100%" : thick} className="block">
      {(twin ? [width / 2, thick - width / 2] : [width / 2]).map((at) => (
        <line
          key={at}
          x1={down ? at : 0}
          x2={down ? at : "100%"}
          y1={down ? 0 : at}
          y2={down ? "100%" : at}
          stroke="currentColor"
          strokeWidth={width}
          strokeDasharray={dash}
          strokeLinecap={round ? "round" : undefined}
        />
      ))}
    </svg>
  );
}
// the lines that several boxes share: well visible, but without an arrow head, so they pass
// for no relation (A9)
const WIRE = "bg-muted-foreground";
// a task is built or checked by what is finished; else its box says the plain word (A8)
const FINISHED = new Set(["done", "staged"]);
const UNFINISHED: Record<string, string> = { "BUILT BY": "work", "BUILT BY?": "work?", "CHECKED BY?": "review?" };
// the row of headings stays on top while the chart scrolls under it; the area that scrolls has
// no padding of its own, else the cards would show above the row
const HEAD = "sticky top-0 z-10 bg-background pt-3 pb-1 text-xs font-semibold uppercase text-muted-foreground";

const FOOT = "px-2 pb-1.5 pl-3 text-xs break-words"; // below a box's link

// Who stands behind an entry (T-561): who decided, who reviewed, or who built a task and
// who checked it, or whose it is while it is not finished; a server of an older kit says
// nothing of a task. `main`: the box of the chart's own entry
function Foot({ n, main }: { n: Brief; main: boolean }) {
  const { entries } = useContext(EntryIndex);
  const over = useContext(InOverlay);
  const said = (text: string): ReactNode => (
    <div data-foot className={FOOT}>
      {text}
    </div>
  );
  if (n.type === "decision" || n.type === "event") {
    const who = n.owner === "user" ? "the user" : n.owner;
    return who ? said(`${n.type === "decision" ? "decided by" : "by"} ${who}`) : null;
  }
  if (n.built === undefined && !n.review) return null;
  if (!FINISHED.has(n.status)) return n.owner ? said(`owner: ${n.owner}`) : null;
  // a review is known by its title or owner only: a guess, unlike the --checked text
  if (n.review) return said(n.by ? `reviewed by ${n.by}?` : "a review?");
  // a critic is named with the review's id; of another owner's review only the id
  const review = (c: Check): ReactNode => {
    const id = <IdLink id={c.id} ledgerIds={new Set(entries.has(c.id) ? [c.id] : [])} />;
    return c.by ? <>{c.by}? ({id})</> : <>{id}?</>;
  };
  const text = n.checked?.replace(/\s+/g, " ");
  const more = n.checks_more ? `+ ${n.checks_more} more` : "";
  return (
    <div data-foot className={FOOT}>
      {n.built && <div>built by {n.built}</div>}
      {n.checks?.length ? (
        <div>
          checked{" "}
          {n.checks.map((c, i, all) => (
            <Fragment key={c.id}>
              {i > 0 && ", "}
              {(i === 0 || !c.by !== !all[i - 1].by) && (c.by ? "by " : "in ")}
              {review(c)}
            </Fragment>
          ))}
          {more && (
            <>
              , {main ? more : <a href={selectHref(n.id, over)} className={MORE}>{more}</a>}
            </>
          )}
        </div>
      ) : text ? (
        <div title={n.checked} className="truncate">
          checked: {text}
        </div>
      ) : (
        <div className="text-muted-foreground">no check recorded</div>
      )}
      {n.pending?.map((c) => (
        <div key={c.id}>
          review {c.status}: {review(c)}
        </div>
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
  origin,
  home,
}: {
  home?: string; // the stage of the box in the middle: only another one is said
  n: Brief;
  rel?: string; // its relation to the card it is tied to
  date: string;
  selected: string | null;
  children?: ReactNode;
  main?: React.Ref<HTMLAnchorElement>; // the entry in the middle
  origin?: boolean; // the trace is of this entry (not of a commit that it belongs to)
}) {
  const { entries } = useContext(EntryIndex);
  const e = entries.get(n.id);
  const st = e && cardStage(e, entries);
  const status = e ? shownStatus(e) : n.status;
  const title = e?.title ?? n.title;
  const here = selected === n.id;
  const over = useContext(InOverlay);
  const look = rel === undefined ? undefined : lookOf(rel);
  // a finished review is named in its label, not again below it
  const review = rel === "CHECKED BY?" && FINISHED.has(n.status);
  const plain = rel !== undefined && !FINISHED.has(n.status) ? UNFINISHED[rel] : undefined;
  const word = review
    ? n.by ? `checked by ${n.by}?` : `checked in ${n.id}?`
    : plain ?? (rel && (WHEN[rel] ?? rel.toLowerCase()));
  return (
    <div
      data-box
      data-rel={rel}
      className={cn(BOX, "relative overflow-hidden p-0", here && SELECTED)}
    >
      {look && (
        <span aria-hidden="true" data-edge className={cn("absolute inset-y-0 left-0", look.color)}>
          <Stroke look={look} down />
        </span>
      )}
      <a
        ref={main}
        data-middle={main && ""}
        data-card={n.id}
        href={selectHref(n.id, over)}
        aria-current={here ? "true" : undefined}
        className={cn("block px-2 py-1.5 pl-3", LINK, "focus-visible:ring-inset")}
      >
        <span className="flex justify-between gap-2 text-xs text-muted-foreground">
          <span data-label className={cn("font-medium", look?.color)}>
            {origin ? <Origin /> : word}
          </span>
          <span>{date}</span>
        </span>
        <span className="flex flex-wrap items-center gap-1">
          {/* the badge says the number only: the whole id for a screen reader */}
          <span className="sr-only">{n.id}</span>
          <TypeBadge type={n.type} id={n.id} />
          {status !== "done" && <StatusBadge status={status} />}
          {st && st.chip !== "" && st.chip !== n.id && (main || st.chip !== home) && (
            <span className="ml-auto text-xs">
              <StageChip chip={st.chip} stageTitle={st.stageTitle} planned={st.planned} />
            </span>
          )}
        </span>
        <span title={title} className="mt-0.5 line-clamp-3 text-sm break-words">
          {title}
        </span>
        {children}
      </a>
      {!review && <Foot n={n} main={!!main} />}
    </div>
  );
}

// a piece of a connecting line in the look of the relation `rel`; `head`: with the arrow
// head (filled, 10px, its tip on the card's edge), always towards the later entry. Without
// `rel` several boxes share it: plain and never with a head. 48px: enough to tell the
// dashes apart beside the head
function Line({ head, rel }: { head?: boolean; rel?: string }) {
  if (rel === undefined) {
    return (
      <span aria-hidden="true" data-wire className="flex h-2.5 w-12 shrink-0 items-center">
        <span className={cn("h-0.5 w-full", WIRE)} />
      </span>
    );
  }
  const look = lookOf(rel);
  return (
    <span
      aria-hidden="true"
      data-wire
      data-rel={rel}
      className={cn("relative flex h-2.5 w-12 shrink-0 items-center", look.color)}
    >
      <Stroke look={look} />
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
  // each look once, with the first of its relations
  const one = rels.filter((r, i) => rels.findIndex((x) => LOOKS[x] === LOOKS[r]) === i);
  if (one.length === 0) return null;
  return (
    <ul data-legend aria-label="relations in this chart" className="flex min-w-0 flex-wrap gap-x-4 py-1 text-xs">
      {one.map((r) => {
        // the words that stand on the boxes of this chart: "built by / work" (A8)
        const of = nodes.filter((n) => n.label === r);
        const word = UNFINISHED[r]
          ? [of.some((n) => FINISHED.has(n.status)) && lookOf(r).word, of.some((n) => !FINISHED.has(n.status)) && UNFINISHED[r]]
              .filter(Boolean)
              .join(" / ")
          : lookOf(r).word;
        return (
          <li key={r} className="flex items-center gap-1.5">
            <Line head rel={r} />
            <span className={lookOf(r).color}>{word}</span>
          </li>
        );
      })}
    </ul>
  );
}

// "+50 -2 in abc1234": what an entry changed in the file, "" when it only names it
const changed = (n: TraceNode): string =>
  [n.add || n.del ? `+${n.add} -${n.del}` : "", n.commit ? `in ${n.commit}` : ""].filter(Boolean).join(" ");

// The cards tied to one card, below each other, with the lines to it: left of it what led
// there (`up`), right of it what came of it.
function Kids({
  of,
  rest,
  up,
  selected,
  home,
}: {
  of: Twig[];
  rest?: ReactNode;
  up: boolean;
  selected: string | null;
  home?: string;
}) {
  const over = useContext(InOverlay);
  const rows: { key: string; rel?: string; el: ReactNode }[] = of.map(({ n, kids, rest: left }) => {
    const more = left && (
      <a href={selectHref(n.id, over)} className={cn(BOX, LINK, "w-auto text-xs text-muted-foreground")}>
        {left}
      </a>
    );
    const under = <Kids of={kids} rest={more} up={up} selected={selected} home={home} />;
    return {
      key: n.id,
      rel: n.label,
      el: (
        <>
          {up && under}
          <Card n={n} rel={n.label} date={n.date} selected={selected} home={home}>
            {changed(n) && <span className="block text-xs text-muted-foreground">{changed(n)}</span>}
          </Card>
          {!up && under}
        </>
      ),
    };
  });
  if (rest) rows.push({ key: "", el: rest });
  if (rows.length === 0) return null;
  // the piece they share is plain; one box alone has its look from end to end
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

function Chart({ t, selected, start, origin }: {
  t: EntryTrace | PathTrace;
  selected: string | null;
  start: boolean;
  origin?: boolean; // its middle is what the trace is of
}) {
  const { up, down } = trees(t);
  const { entries } = useContext(EntryIndex);
  const root = entries.get(t.root); // none for a file: then every box says its stage
  const home = root && cardStage(root, entries).chip;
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
    // room at both ends to scroll the outermost cards to the middle: half the width less half a card
    <div className="flex w-max px-[max(1rem,calc(50%-7rem))] pb-4">
      <Part
        title="Why it exists"
        pad="pr-12"
        empty={
          up.length === 0 &&
          (t.kind === "path" ? "no entry names this file" : `nothing ${replaces ? "else " : ""}recorded before it`)
        }
      >
        <Kids of={up} up selected={selected} home={home} />
      </Part>
      <Part>
        {t.kind === "path" ? (
          <div
            ref={mid as React.Ref<HTMLDivElement>}
            data-middle=""
            data-card={t.root}
            tabIndex={-1} // no link: it takes the focus only from the button "to the origin"
            className={cn(BOX, LINK, "hover:bg-card")}
          >
            <div className="text-xs text-muted-foreground"><Origin /> file</div>
            <div className="font-mono text-xs break-all">{t.root}</div>
            <div className="mt-0.5 text-xs text-muted-foreground">
              named by {t.head.named_by} {t.head.named_by === 1 ? "entry" : "entries"}, changed by {t.head.traced}
            </div>
          </div>
        ) : (
          <Card
            n={t.head}
            date={t.head.created}
            selected={selected}
            main={mid as React.Ref<HTMLAnchorElement>}
            origin={origin}
          >
            {t.head.desc && <span className="mt-0.5 block text-xs break-words text-muted-foreground">{t.head.desc}</span>}
          </Card>
        )}
      </Part>
      {t.kind === "entry" && (
        <Part
          title="What came of it"
          pad="pl-24"
          empty={
            down.length === 0 &&
            (full ? "not drawn, the chart is full" : replaced ? "nothing else came of it" : "nothing came of it yet")
          }
        >
          <Kids of={down} up={false} selected={selected} home={home} />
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

// ---- the zoom of the chart (T-815): the CSS property `zoom`, so the layout follows by itself ----
const ZOOM_KEY = "rk-ui-trace-zoom";
export const ZOOMS = [30, 40, 50, 67, 80, 90, 100, 110, 125, 150, 175, 200]; // %, the steps of buttons and keys
const inRange = (z: number): number => Math.min(ZOOMS[ZOOMS.length - 1], Math.max(ZOOMS[0], z));
// a pinch stops between two steps: the next one is told from the number that is shown
const larger = (z: number): number => ZOOMS.find((s) => s > Math.round(z)) ?? z;
const smaller = (z: number): number => ZOOMS.findLast((s) => s < Math.round(z)) ?? z;

function loadZoom(): number {
  try {
    const z = Number(localStorage.getItem(ZOOM_KEY));
    return z === inRange(z) ? z : 100;
  } catch {
    return 100; // storage blocked
  }
}

function saveZoom(z: number): void {
  try {
    localStorage.setItem(ZOOM_KEY, String(z));
  } catch {
    // storage blocked: the zoom just does not persist
  }
}

// Where `el`, a part of the zoomed content of `area`, is in the window. Some embedded browsers
// still give the size before the zoom: the content is as wide as the area, which tells them
function rectOf(el: Element, area: HTMLElement): { left: number; top: number; width: number; height: number } {
  const content = area.firstElementChild as HTMLElement;
  const z = Number(content.style.zoom);
  const w = content.getBoundingClientRect().width;
  const k = Math.abs(w * z - area.clientWidth) < Math.abs(w - area.clientWidth) ? z : 1;
  const r = el.getBoundingClientRect();
  return { left: r.left * k, top: r.top * k, width: r.width * k, height: r.height * k };
}

// a point of the window and where it lies on the nearest card, in widths and heights of that
// card: the room beside the chart does not grow with the zoom, the cards do
type Hold = { card: Element; x: number; y: number; fx: number; fy: number };
function holdAt(area: HTMLElement, x: number, y: number): Hold | null {
  let best: Hold | null = null;
  let least = Infinity;
  for (const card of area.querySelectorAll("[data-card]")) {
    const r = rectOf(card, area);
    if (!r.width || !r.height) continue; // not laid out
    const off = Math.hypot(
      Math.max(r.left - x, 0, x - r.left - r.width), Math.max(r.top - y, 0, y - r.top - r.height),
    );
    if (off >= least) continue;
    least = off;
    best = { card, x, y, fx: (x - r.left) / r.width, fy: (y - r.top) / r.height };
  }
  return best;
}

// from the left edge of the first column to the right edge of the last, without the room beside them
function span(area: HTMLElement): { left: number; width: number } {
  const all = [...area.querySelectorAll("section")].map((s) => rectOf(s, area));
  const left = Math.min(...all.map((r) => r.left));
  return { left, width: Math.max(...all.map((r) => r.left + r.width)) - left };
}

type Zoom = { z: number; step: (to: (z: number) => number) => void; fit: () => void };

// the zoom of the content of `area`, in %, by buttons, keys and wheel; `shown`: the chart is there
function useZoom(area: RefObject<HTMLDivElement | null>, shown: boolean): Zoom {
  // `hold`: what stays where it is; "fit": the chart comes to the middle
  const [view, set] = useState<{ z: number; hold: Hold | "fit" | null }>(() => ({ z: loadZoom(), hold: null }));
  const { z } = view;
  useEffect(() => saveZoom(z), [z]);
  // before the browser paints, else the chart would jump; `view` is new with each use, so a
  // second "fit" at the same zoom brings the chart back to the middle
  useLayoutEffect(() => {
    const el = area.current;
    const { hold } = view;
    if (!el || !hold) return;
    if (hold === "fit") {
      const s = span(el);
      el.scrollLeft += s.left + s.width / 2 - el.getBoundingClientRect().left - el.clientWidth / 2;
      el.scrollTop = 0;
      return;
    }
    const r = rectOf(hold.card, el);
    el.scrollLeft += r.left + hold.fx * r.width - hold.x;
    el.scrollTop += r.top + hold.fy * r.height - hold.y;
  }, [area, view]);

  const step = useCallback((to: (z: number) => number): void => {
    const el = area.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const middle = holdAt(el, r.left + el.clientWidth / 2, r.top + el.clientHeight / 2);
    set((v) => ({ z: inRange(to(v.z)), hold: middle }));
  }, [area]);

  const fit = (): void => {
    const el = area.current;
    if (!el?.firstElementChild) return;
    const by = Math.min(el.clientWidth / span(el).width, el.clientHeight / rectOf(el.firstElementChild, el).height);
    if (Number.isFinite(by)) set({ z: inRange(Math.min(100, Math.floor(z * by))), hold: "fit" });
  };

  // not by onWheel: React's listener is passive, and the browser would zoom the whole page
  useEffect(() => {
    const el = area.current;
    if (!el) return;
    const onWheel = (ev: WheelEvent): void => {
      if (!ev.ctrlKey && !ev.metaKey) return; // it scrolls
      ev.preventDefault();
      // a pinch comes in many small parts, a notch of a mouse wheel in one of 100 or more
      const by = Math.min(20, Math.max(-20, ev.deltaMode === ev.DOM_DELTA_LINE ? ev.deltaY * 16 : ev.deltaY));
      const hold = holdAt(el, ev.clientX, ev.clientY);
      set((v) => ({ z: inRange(v.z * Math.exp(-by / 100)), hold }));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [area, shown]);
  return { z, step, fit };
}

// the origin's box (of a commit: its first entry's) to the middle, with the focus: the keyboard
// goes on from there
function toOrigin(area: HTMLElement | null): void {
  const box = area?.querySelector<HTMLElement>("[data-middle]");
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  box?.focus({ preventScroll: true });
  box?.scrollIntoView?.({ block: "center", inline: "center", behavior: still ? "auto" : "smooth" });
}

// the chart's keys: + - 0 for the zoom, o for the origin; not in a text field
function useKeys(area: RefObject<HTMLDivElement | null>, step: Zoom["step"]): void {
  const over = useContext(InOverlay);
  useEffect(() => {
    const keys = new Map([
      ["+", () => step(larger)], ["-", () => step(smaller)], ["0", () => step(() => 100)],
      ["o", () => toOrigin(area.current)],
    ]);
    const onKey = (ev: KeyboardEvent): void => {
      const act = keys.get(ev.key);
      if (!act || ev.defaultPrevented || ev.ctrlKey || ev.metaKey || ev.altKey) return;
      if (document.activeElement?.closest("input,textarea,select,[contenteditable]")) return;
      // a layer or a menu over the page has the keys
      if (!over && document.querySelector('[role="dialog"], [role="menu"]')) return;
      ev.preventDefault();
      act();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [area, over, step]);
}

// to the origin, smaller, the number, larger, fit
function ZoomBar({ zoom: { z, step, fit }, onOrigin }: { zoom: Zoom; onOrigin: () => void }) {
  const shown = Math.round(z);
  return (
    <div role="group" aria-label="view of the chart" className="relative ml-auto flex shrink-0 items-center gap-1">
      <Button
        variant="outline" size="icon-xs" aria-label="to the origin of this trace" title="to the origin of this trace (o)"
        className="mr-2" onClick={onOrigin}
      >
        <CrosshairIcon />
      </Button>
      <Button
        variant="outline" size="icon-xs" aria-label="zoom out" title="zoom out (-)"
        disabled={shown <= ZOOMS[0]} onClick={() => step(smaller)}
      >
        <MinusIcon />
      </Button>
      <Button
        variant="outline" size="xs" aria-label={`zoom ${shown} %: back to 100 %`} title="back to 100 % (0)"
        className="w-14 tabular-nums" onClick={() => step(() => 100)}
      >
        {shown} %
      </Button>
      <Button
        variant="outline" size="icon-xs" aria-label="zoom in" title="zoom in (+)"
        disabled={shown >= ZOOMS[ZOOMS.length - 1]} onClick={() => step(larger)}
      >
        <PlusIcon />
      </Button>
      <Button variant="outline" size="xs" title="fit the whole chart in the window, at most 100 %" onClick={fit}>
        fit
      </Button>
      <span aria-live="polite" className="sr-only">zoom {shown} %</span>
    </div>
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
  const { data: sent, error, reload } = useFetched(read);
  useEffect(() => void reload(), [ledger, reload]); // at once, then whenever the ledger changed

  // the ways to selected entries that the kit did not draw (D-712): kept while the root stays
  const [paths, setPaths] = useState<string[][]>([]);
  // what the kit knows of the entries on them (built, checks, ...), by id
  const [heads, setHeads] = useState<Record<string, Brief>>({});
  const t = useMemo(() => {
    if (sent?.kind !== "entry") return sent;
    const grown = extend(sent, ledger.entries, paths);
    return { ...grown, nodes: grown.nodes.map((n) => ({ ...heads[n.id], ...n })) };
  }, [sent, ledger, paths, heads]);
  const charts = !t ? [] : t.kind === "commit" ? t.entries : [t];
  const drawn = new Set(charts.flatMap((x) => [...(x.kind === "entry" ? [x.root] : []), ...x.nodes.map((n) => n.id)]));
  const has = selected !== null && drawn.has(selected);
  useEffect(() => {
    if (t?.kind !== "entry" || !selected || has) return;
    const path = pathTo(ledger.entries, t.root, selected, drawn);
    if (path) setPaths((p) => [...p, path]);
  }, [t, selected, ledger]);

  // ponytail: one request for each added card after each change of the ledger; a route that
  // answers for several entries if charts with many of them get slow
  const known = new Set(sent?.nodes.map((n) => n.id));
  const added = t?.kind === "entry" ? t.nodes.filter((n) => !known.has(n.id)).map((n) => n.id) : [];
  const asked = useRef(new Map<string, Ledger>());
  useEffect(() => {
    for (const id of added) {
      if (asked.current.get(id) === ledger) continue;
      asked.current.set(id, ledger);
      fetchTrace(id).then(
        (d) => {
          if (d.kind === "entry" && asked.current.get(id) === ledger) setHeads((h) => ({ ...h, [id]: d.head }));
        },
        () => {}, // the card stands without it
      );
    }
  }, [added.join(), ledger]);

  // the selected card comes to the middle once, unless it was clicked in the chart
  const area = useRef<HTMLDivElement>(null);
  const zoom = useZoom(area, !!t);
  useKeys(area, zoom.step);
  const viewed = useRef<string | null>(null);
  useEffect(() => {
    if (has && viewed.current !== selected) {
      area.current?.querySelector(`[data-card="${selected}"]`)?.scrollIntoView?.({ block: "center", inline: "center" });
    }
    viewed.current = has || viewed.current === selected ? selected : null;
  }, [selected, has]);

  const reach = useMemo(() => reachable(ledger.entries, root), [ledger, root]);
  const left = t ? notDrawn(t) : [];
  // the kit walks two steps, from a commit's entries one
  const steps = t?.kind === "commit" ? 1 : 2;
  const ends = charts.some((x) => x.nodes.some((n) => n.depth >= steps));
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
      {t && (
        <div className="flex items-start gap-4 border-b px-4 py-0.5">
          <Legend t={t} />
          <ZoomBar zoom={zoom} onOrigin={() => toOrigin(area.current)} />
        </div>
      )}
      {/* a smallest height for the chart: in a lower window the pane scrolls (A12) */}
      <div className="relative flex min-h-48 flex-1 flex-col">
        {t && (
          <div
            ref={area}
            data-scroll
            className="min-h-0 flex-1 overflow-auto"
            style={{ scrollPaddingTop: `${zoom.z / 40}rem` }} // the row of headings: 2.5rem at 100 %
            onClick={(ev) => {
              const id = (ev.target as Element).closest<HTMLElement>("[data-card]")?.dataset.card;
              if (id) viewed.current = id;
            }}
          >
            <div data-zoom={Math.round(zoom.z)} style={{ zoom: zoom.z / 100 }}>
              {t.kind === "commit" ? (
                t.entries.map((x, i) => (
                  <div key={x.root} className="mb-4">
                    <Chain h={x.head} ids={ids} className="sticky left-0 w-fit px-4 pt-3" />
                    <Chart t={x} selected={selected} start={i === 0} />
                  </div>
                ))
              ) : (
                <Chart t={t} selected={selected} start origin />
              )}
            </div>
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
          The chart ends {steps === 1 ? "one step" : "two steps"} from the {t?.kind === "path" ? "file" : "entry"}
          {added.length > 0 && ", except on the way to an entry you selected"}: click a card, then its trace button, to go on
          from there.
        </p>
      )}
      {/* from the ledger alone: it stands while the trace loads; a file or commit has none until
          an entry is selected */}
      <TimeStrip root={root} selected={selected} entries={ledger.entries} near={(id) => drawn.has(id) || reach.has(id)} />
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
