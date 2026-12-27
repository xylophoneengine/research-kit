// one stage of the tab `stages`, with its branches and cards
import { StatusBadge as SharedBadge } from "@/components/shared/StatusBadge";
import { IdLink } from "@/components/shared/IdLink";
import {
  byType,
  type Group,
  milestoneOf,
  releaseDay,
  revealTarget,
  stageSpan,
} from "@/components/stages/groups";
import { useEffect, useMemo, useRef, useState } from "react";
import { typeClasses } from "@/lib/typeColor";
import { entryDay, shownLabel, shownStatus } from "@/lib/entry";
import type { SortKey } from "@/lib/route";
import { Button } from "@/components/ui/button";
import type { Entry } from "@/lib/types";

export const PAGE = 200;

// done, staged and planned are muted, open/running strong, dropped/superseded/shelved faint and struck
export function statusClass(status: string): string {
  if (status === "done" || status === "staged" || status === "planned") return "text-muted-foreground";
  if (status === "open" || status === "running") return "font-medium";
  return "text-muted-foreground/60 line-through";
}

// `label`: the text when it differs from the status (`running <sid8>` of a claimed stage)
export function StatusBadge({ status, label }: { status: string; label?: string }) {
  return (
    <SharedBadge
      status={status}
      className={"shrink-0 " + (status === "open" || status === "running" ? "" : "text-muted-foreground")}
    >
      {label}
    </SharedBadge>
  );
}

// an id that never wraps; a click on it does not reach the row behind it
export function Id({ id }: { id: string }) {
  return (
    <span className="shrink-0 whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
      <IdLink id={id} />
    </span>
  );
}

export function Chev({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-label={open ? "collapse" : "expand"}
      className="w-4 shrink-0 text-muted-foreground"
      onClick={(e) => {
        e.stopPropagation();
        onToggle();
      }}
    >
      {open ? "▾" : "▸"}
    </button>
  );
}

const PLURAL: Record<string, string> = { task: "tasks", decision: "decisions" };

export const plural = (type: string): string => PLURAL[type] ?? type;

const FIRST_LINE = 40; // cards rendered in a collapsed (one line) branch

// a release marker (DB-219): the milestone chip of a block and of a card
const RELEASE = "rounded border border-amber-500 bg-amber-500/15 text-amber-700 dark:text-amber-300";

// the dot of a stage block: data-dot names it, the class draws it; a planned stage is
// hollow (background fill, solid border), the unstaged group dashed
const DOTS: Record<string, string> = {
  selected: "bg-primary ring-4 ring-primary/25",
  unstaged: "border border-dashed border-muted-foreground bg-background",
  planned: "border border-muted-foreground bg-background",
  live: "bg-primary",
  closed: "bg-muted-foreground/50",
};

// When the selection changes to something in this stage: open the stage and,
// if the card is clipped out of its one-line branch, expand that branch and
// scroll the card into view. Nothing is closed. Again when the sort changes (the
// card moved) or the card comes back into this block (a filter cleared); not when
// it leaves (typing, a filter, a reload), nor on a reload that keeps it.
function useReveal(
  at: { items: Entry[]; selected: string | null; holds: boolean; sort: SortKey; desc: boolean },
  root: React.RefObject<HTMLDivElement | null>,
  setOpen: (open: boolean) => void,
  setShown: React.Dispatch<React.SetStateAction<Record<string, number>>>,
): void {
  const { items, selected, holds, sort, desc } = at;
  const held = items.some((x) => x.id === selected);
  const reveal = (): (() => void) | undefined => {
    const t = revealTarget(items, selected, holds);
    if (t === null || selected === null) return;
    const sel = selected;
    if (!t.card) {
      root.current?.scrollIntoView({ block: "nearest" }); // the stage itself
      return;
    }
    setOpen(true);
    const { type, idx } = t;
    const card = (): HTMLElement | null =>
      root.current?.querySelector<HTMLElement>(`[data-eid="${sel}"]`) ?? null;
    const clipped = (el: HTMLElement | null): boolean => {
      const grid = el?.parentElement;
      return !el || !grid || el.getBoundingClientRect().top >= grid.getBoundingClientRect().bottom - 1;
    };
    const frame = requestAnimationFrame(() => {
      if (clipped(card())) {
        const n = (Math.floor(idx / PAGE) + 1) * PAGE;
        setShown((s) => ((s[type] ?? 0) > idx ? s : { ...s, [type]: n }));
      }
      requestAnimationFrame(() => {
        const el = card();
        if (el && !clipped(el)) el.scrollIntoView({ block: "nearest" });
      });
    });
    return () => cancelAnimationFrame(frame);
  };
  // not on the items: a new array on every reload, keystroke and filter change
  useEffect(reveal, [selected, sort, desc]);
  useEffect(() => (held ? reveal() : undefined), [held]);
}

// the line of a stage block that names it: arrow, id, title and status
function StageName({ stage, holds, open, onToggle }: {
  stage: Group["stage"];
  holds: boolean;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <div className="flex min-w-0 items-center gap-2 text-sm">
      <Chev open={open} onToggle={onToggle} />
      {stage ? (
        <>
          <Id id={stage.id} />
          <span
            className={"min-w-0 truncate " + (holds ? "font-semibold text-foreground" : statusClass(shownStatus(stage)))}
            title={stage.title}
          >
            {stage.title}
          </span>
          <StatusBadge status={shownStatus(stage)} label={shownLabel(stage)} />
        </>
      ) : (
        <span className="font-semibold">unstaged / backlog</span>
      )}
    </div>
  );
}

// the line below it: when, how many of which type, and the releases marked in it
function StageFacts({ g, types, queue }: {
  g: Group;
  types: ReturnType<typeof byType>;
  queue: string[] | undefined;
}) {
  const span = stageSpan(g, queue);
  return (
    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 pl-6 text-xs text-muted-foreground">
      {span && <span className="whitespace-nowrap">{span}</span>}
      <span className="whitespace-nowrap">{g.items.length} entries</span>
      {types.map((t) => (
        <span
          key={t.type}
          className={"rounded border px-1.5 text-[10px] whitespace-nowrap " + typeClasses(t.type).badge}
        >
          {t.type} {t.items.length}
        </span>
      ))}
      {/* DB-219: a release marked in this stage (a marked entry, or the stage itself) */}
      {[...(g.stage ? [g.stage] : []), ...g.items]
        .filter((e) => milestoneOf(e))
        .map((e) => {
          const day = releaseDay(e); // as rk story dates it (DB-221 F3)
          return (
            <span key={e.id} data-release={milestoneOf(e)} className={RELEASE + " px-1.5 text-[10px] whitespace-nowrap"}>
              release {milestoneOf(e)}
              {day && ` · ${day}`}
            </span>
          );
        })}
    </div>
  );
}

// which dot of DOTS a block has
function dotOf(g: Group, holds: boolean): string {
  if (holds) return "selected";
  if (!g.stage) return "unstaged";
  if (g.stage.status === "planned") return "planned";
  return g.live ? "live" : "closed";
}

export function Block({
  g,
  holds,
  selected,
  sort,
  desc,
  queue,
  onSelect,
}: {
  g: Group;
  holds: boolean; // the selected entry is this stage or one of its entries
  selected: string | null;
  sort: SortKey;
  desc: boolean;
  queue: string[] | undefined;
  onSelect: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState<Record<string, number>>({});
  const root = useRef<HTMLDivElement>(null);
  const types = useMemo(() => byType(g.items), [g.items]);
  useReveal({ items: g.items, selected, holds, sort, desc }, root, setOpen, setShown);
  const dot = dotOf(g, holds);
  return (
    <div ref={root} className="relative pb-5 pl-5">
      <span data-dot={dot} className={"absolute top-2 -left-[5px] size-2.5 rounded-full " + DOTS[dot]} />
      <div
        className={"-ml-2 cursor-pointer rounded-md py-1 pl-2 " + (holds ? "bg-primary/10" : "")}
        onClick={() => setOpen(!open)}
      >
        <StageName stage={g.stage} holds={holds} open={open} onToggle={() => setOpen(!open)} />
        <StageFacts g={g} types={types} queue={queue} />
      </div>
      {open && (
        <div className="mt-3">
          {types.length === 0 && <p className="pl-6 text-xs text-muted-foreground">no entries</p>}
          {types.map((t) => (
            <Branch
              key={t.type}
              type={t.type}
              items={t.items}
              n={shown[t.type]}
              selected={selected}
              setN={(v) => {
                const { [t.type]: _drop, ...rest } = shown;
                setShown(v === undefined ? rest : { ...rest, [t.type]: v });
              }}
              onSelect={onSelect}
            />
          ))}
        </div>
      )}
    </div>
  );
}

// One branch: an elbow from the path to a fixed-width label column, and a grid
// of cards (equal columns, left to right, then the next line). Collapsed, the
// grid is clipped to one line; `n` (undefined = collapsed) is how many cards the
// expanded branch shows.
function Branch({
  type,
  items,
  n,
  setN,
  selected,
  onSelect,
}: {
  type: string;
  items: Entry[];
  selected: string | null;
  n: number | undefined;
  setN: (v: number | undefined) => void;
  onSelect: (id: string) => void;
}) {
  const open = n !== undefined;
  // ponytail: a collapsed grid renders FIRST_LINE cards and clips to one line;
  // a screen wider than FIRST_LINE columns would show a short first line
  const shown = items.slice(0, open ? n : FIRST_LINE);
  return (
    // -ml-[21px]: back to the path line, which is the border of the wrapper
    <div className="relative -ml-[21px] pb-3 pl-9" style={{ fontSize: "var(--fs)" }}>
      <span className="absolute top-0 left-0 h-[0.85em] w-7 rounded-bl-lg border-b border-l" />
      <div className="flex items-start gap-3">
        <div className="flex w-[9em] shrink-0 flex-col items-start gap-1">
          <span
            title={plural(type)}
            className={"rounded border px-1.5 whitespace-nowrap " + typeClasses(type).badge}
          >
            {type} {items.length}
          </span>
          <button
            type="button"
            aria-expanded={open}
            className="text-[0.85em] whitespace-nowrap text-muted-foreground underline-offset-2 hover:underline"
            onClick={() => setN(open ? undefined : PAGE)}
          >
            {open ? "less" : `all ${items.length}`}
          </button>
        </div>
        <div className="min-w-0 flex-1">
          <div
            // p-1 -m-1: room inside the clip box for the selection ring
            className="-m-1 grid gap-2 overflow-hidden p-1"
            style={{
              gridTemplateColumns: "repeat(auto-fill, minmax(var(--w), 1fr))",
              gridAutoRows: "6.5em",
              maxHeight: open ? undefined : "calc(6.5em + 0.5rem)",
            }}
          >
            {shown.map((e) => (
              <Card key={e.id} e={e} on={e.id === selected} onSelect={onSelect} />
            ))}
          </div>
          {open && items.length > n && (
            <Button className="mt-2" variant="outline" size="sm" onClick={() => setN(n + PAGE)}>
              show {PAGE} more
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}

export function Card({
  e,
  on,
  onSelect,
}: {
  e: Entry;
  on: boolean; // the entry open in the detail pane
  onSelect: (id: string) => void;
}) {
  const release = milestoneOf(e); // DB-219: a card that marks a release stands out
  return (
    <div
      data-eid={e.id}
      data-release={release || undefined}
      onClick={() => onSelect(e.id)}
      className={
        "relative flex min-w-0 cursor-pointer flex-col justify-between overflow-hidden rounded border py-1.5 pr-2 pl-3 " +
        (on ? "bg-primary/10 ring-2 ring-primary" : release ? "border-amber-500 bg-amber-500/10" : "bg-card")
      }
    >
      <span className={"absolute inset-y-0 left-0 w-1 " + typeClasses(e.type).bar} />
      <div className="flex items-baseline justify-between gap-2">
        <Id id={e.id} />
        <span className="text-[0.8em] whitespace-nowrap text-muted-foreground">{entryDay(e) || "?"}</span>
      </div>
      <div className={"line-clamp-2 break-words " + statusClass(shownStatus(e))} title={e.title}>
        {e.title}
      </div>
      <div className="text-[0.8em] text-muted-foreground">
        {shownLabel(e)}
        {release && <span className={RELEASE + " ml-1 px-1 font-medium"}>release {release}</span>}
      </div>
    </div>
  );
}
