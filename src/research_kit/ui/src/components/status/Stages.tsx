// the stages: a time line, and the bar above it
import { HEAD } from "@/components/status/Named";
import { ChapterView, openable, Section } from "@/components/status/Section";
import { type ReactNode, useContext, useRef, useState } from "react";
import { ArrowDownIcon, ArrowUpIcon, XIcon } from "lucide-react";
import { Multi } from "@/components/shared/Multi";
import { EntryIndex } from "@/components/shared/IdLink";
import { Button } from "@/components/ui/button";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { shownStatus, STATUSES } from "@/lib/entry";
import type { Ledger } from "@/lib/types";
import { type Block, chapters, found, type Snip, type Story, words } from "@/lib/overview";
import { count } from "@/lib/utils";
import { useStored } from "@/lib/stored";

const VIEW_KEY = "rk-ui-overview-stages"; // {"newest": bool, "open": ["S-n"], "planned": bool, "outside": bool}

// the order, the opened stages ("" = outside a stage), whether the planned stages show and
// whether the outside-a-stage section shows, kept on this computer; a broken value counts as none
type View = { newest: boolean; open: string[]; planned: boolean; outside: boolean };

function readView(stored: unknown): View {
  const v = stored as Partial<View> | null | undefined;
  if (typeof v?.newest === "boolean" && Array.isArray(v.open) && v.open.every((x) => typeof x === "string")) {
    return {
      newest: v.newest,
      open: v.open,
      planned: v.planned !== false,
      outside: v.outside === true, // hidden unless explicitly shown
    };
  }
  return { newest: true, open: [], planned: true, outside: false };
}

// the line's colour is that of the trace's lines
const END = "pl-7 text-xs text-muted-foreground";

// the newer end of the line: an arrow head, pointing where the newer stages are
function Newest({ up }: { up: boolean }) {
  return (
    <div data-end="newest" className={END + " relative flex h-5 " + (up ? "items-end" : "items-start")}>
      <span
        aria-hidden="true"
        className={
          "absolute left-[5px] size-0 border-x-[5px] border-x-transparent " +
          (up ? "bottom-0 border-b-[9px] border-b-muted-foreground" : "top-0 border-t-[9px] border-t-muted-foreground")
        }
      />
      newest
    </div>
  );
}

type Hit = { b: Block; snip: Snip | null };

// what is kept of the line, and how to change it; `hold` keeps the height of the page
type Kept = { view: View; put: (v: Partial<View>) => void; hold: (on: boolean) => void };

// what the filter of the bar holds, and the one way to change it
type Filter = { q: string; status: string[]; narrow: (q: string, status: string[]) => void };

// the stages that pass the filter, out of `total`; `planned`/`outside`: the bar has a button for them
type Result = { shown: Hit[]; total: number; filtering: boolean; planned: boolean; outside: boolean };

function Clear({ variant, filter }: { variant: "ghost" | "outline"; filter: Filter }) {
  return (
    <Button variant={variant} size="sm" onClick={() => filter.narrow("", [])}>
      clear
    </Button>
  );
}

// the text field of the bar, with the x that empties it
function FilterField({ filter: { q, status, narrow } }: { filter: Filter }) {
  const field = useRef<HTMLInputElement>(null);
  return (
    <InputGroup className="w-56">
      <InputGroupInput
        ref={field}
        type="search"
        aria-label="filter stages"
        placeholder="filter stages"
        // the x beside it is the one of every browser
        className="[&::-webkit-search-cancel-button]:appearance-none"
        value={q}
        onChange={(ev) => narrow(ev.target.value, status)}
        onKeyDown={(ev) => {
          if (ev.key !== "Escape" || !q) return;
          ev.preventDefault(); // the detail pane stays
          narrow("", status);
        }}
      />
      {q && (
        <InputGroupAddon align="inline-end">
          <InputGroupButton
            size="icon-xs"
            aria-label="empty the filter"
            onClick={() => {
              narrow("", status);
              field.current?.focus();
            }}
          >
            <XIcon />
          </InputGroupButton>
        </InputGroupAddon>
      )}
    </InputGroup>
  );
}

// the bar above the line: the filter, the order, all open or folded
function Bar({ filter, kept: { view, put, hold }, result }: { filter: Filter; kept: Kept; result: Result }) {
  const { shown, total, filtering, planned: hasPlanned, outside: hasOutside } = result;
  return (
    // it stays at the top of the page while the stages scroll by; over the marks
    <div data-bar className="sticky top-0 z-20 flex flex-wrap items-center gap-2 border-y bg-background px-3 py-2">
      <FilterField filter={filter} />
      <Multi
        label="status"
        options={STATUSES.map((v) => ({ value: v, text: v }))}
        selected={filter.status}
        onChange={(st) => filter.narrow(filter.q, st)}
      />
      <Button variant="outline" size="sm" title="reverse the order" onClick={() => put({ newest: !view.newest })}>
        {view.newest ? <ArrowUpIcon /> : <ArrowDownIcon />}
        {view.newest ? "newest first" : "oldest first"}
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() => {
          hold(false);
          put({ open: [...new Set([...view.open, ...shown.filter(({ b }) => openable(b)).map(({ b }) => b.id)])] });
        }}
      >
        open all
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() => {
          hold(false);
          const gone = new Set(shown.map(({ b }) => b.id));
          put({ open: filtering ? view.open.filter((x) => !gone.has(x)) : [] });
        }}
      >
        fold all
      </Button>
      {hasPlanned && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            hold(false);
            put({ planned: !view.planned });
          }}
        >
          {view.planned ? "hide planned" : "show planned"}
        </Button>
      )}
      {hasOutside && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            hold(false);
            put({ outside: !view.outside });
          }}
        >
          {view.outside ? "hide outside a stage" : "show outside a stage"}
        </Button>
      )}
      {filtering && (
        <>
          <span className="text-xs text-muted-foreground">
            {shown.length} of {count(total, "stage")}
          </span>
          <Clear variant="ghost" filter={filter} />
        </>
      )}
    </div>
  );
}

// the time line: the stages that were told and the planned ones, the newest end marked
function TimeLine({
  done,
  next,
  kept: { view, put, hold },
  statusOf,
  ledger,
}: {
  done: Hit[];
  next: Hit[];
  kept: Kept;
  statusOf: (b: Block) => string;
  ledger: Ledger;
}) {
  const opened = new Set(view.open);
  const item = ({ b, snip }: Hit) => (
    <div key={b.id} className="relative py-1.5 pl-7">
      <ChapterView
        b={b}
        status={statusOf(b)}
        snip={snip}
        open={opened.has(b.id)}
        onToggle={() => {
          hold(true);
          put({ open: opened.has(b.id) ? view.open.filter((x) => x !== b.id) : [...view.open, b.id] });
        }}
        ledger={ledger}
      />
    </div>
  );
  // the parts from the oldest end to the newest
  const parts: ReactNode[] = [
    done.length > 0 && (
      <div key="oldest" data-end="oldest" className={END}>
        oldest
      </div>
    ),
    done.length > 0 && (
      <div key="told" className="relative">
        <span aria-hidden="true" className="absolute inset-y-0 left-[9px] w-0.5 bg-muted-foreground" />
        {done.map(item)}
      </div>
    ),
    done.length > 0 && <Newest key="newest" up={view.newest} />,
    next.length > 0 && (
      <div key="planned" className="relative">
        <span aria-hidden="true" className="absolute inset-y-0 left-[9px] border-l-2 border-dashed border-muted-foreground" />
        {next.map(item)}
      </div>
    ),
  ];
  if (view.newest) parts.reverse();
  return (
    <div data-timeline className="px-3 pt-2 pb-3">
      {parts}
    </div>
  );
}

// the last row below the line: what belongs to no stage
function Unstaged({ entries, kept: { view, put, hold }, ledger }: { entries: number; kept: Kept; ledger: Ledger }) {
  const open = view.open.includes("");
  return (
    <div className="mt-3 pr-3 pb-3 pl-10">
      <Section
        sid=""
        title="outside a stage"
        ledger={ledger}
        open={open}
        onToggle={() => {
          hold(true);
          const rest = view.open.filter((x) => x !== "");
          put({ open: open ? rest : [...rest, ""] });
        }}
        head={
          <span className="text-xs text-muted-foreground">
            {entries} {entries === 1 ? "entry" : "entries"}
          </span>
        }
      />
    </div>
  );
}

export function Stages({ data, ledger }: { data: Story; ledger: Ledger }) {
  const [view, setView] = useStored(VIEW_KEY, readView);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<string[]>([]);
  const root = useRef<HTMLElement>(null);
  const put = (v: Partial<View>): void => {
    setView({ ...view, ...v });
  };
  // Opening or folding leaves the clicked head line where it is: a page that got shorter
  // than the scroll position would be pulled down. So it keeps the height in view, until the
  // filter or "open all" / "fold all" lay it out anew.
  const hold = (on: boolean): void => {
    const el = root.current;
    const page = el?.closest<HTMLElement>("[data-overview]");
    const scroller = page?.parentElement;
    if (page && scroller) page.style.minHeight = on ? `${scroller.scrollTop + scroller.clientHeight}px` : "";
  };
  const narrow = (text: string, st: string[]): void => {
    hold(false);
    setQ(text);
    setStatus(st);
  };

  const by = useContext(EntryIndex).entries;
  const statusOf = (b: Block): string => {
    const e = by.get(b.id);
    return e ? shownStatus(e) : b.status;
  };
  const ws = words(q);
  const only = status;
  const filtering = ws.length > 0 || only.length > 0;
  const { told, planned } = chapters(data.stages); // told: newest first
  const fit = (list: Block[]): Hit[] =>
    list.flatMap((b) => {
      if (only.length > 0 && !only.includes(statusOf(b))) return [];
      const snip = found(b, ws);
      return snip === undefined ? [] : [{ b, snip }];
    });
  const done = fit(view.newest ? told : [...told].reverse());
  // hidden planned stages are out of the line, the counts and open all / fold all; a filter finds them
  const next = view.planned || filtering ? fit(view.newest ? [...planned].reverse() : planned) : []; // the next one first
  const shown = [...next, ...done];
  const kept: Kept = { view, put, hold };
  const filter: Filter = { q, status, narrow };

  return (
    // a box like the strip's; clipped, not hidden: that would keep the bar from staying in view
    <section ref={root} data-stages className="@container overflow-clip rounded-lg border">
      <h2 className={HEAD + " text-base font-medium"}>Stages</h2>
      <Bar
        filter={filter}
        kept={kept}
        result={{
          shown, total: data.stages.length, filtering,
          // with a filter the two buttons would change nothing in view
          planned: !filtering && planned.length > 0, outside: !filtering && data.unstaged.entries > 0,
        }}
      />
      {/* on top of the line in either order, when shown: the bar's button, hidden at first */}
      {!filtering && view.outside && (
        <Unstaged entries={data.unstaged.entries} kept={kept} ledger={ledger} />
      )}
      <TimeLine done={done} next={next} kept={kept} statusOf={statusOf} ledger={ledger} />
      {filtering && shown.length === 0 && (
        <div className="flex items-center justify-center gap-2 p-4 text-sm text-muted-foreground">
          no stage fits
          <Clear variant="outline" filter={filter} />
        </div>
      )}
    </section>
  );
}
