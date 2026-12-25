import { ChevronLeftIcon, ChevronRightIcon, EyeOffIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { TypeBadge } from "@/components/TypeBadge";
import { Button } from "@/components/ui/button";
import {
  BOARD_COLS,
  boardCol,
  cardDate,
  cardStage,
  choiceFromFolded,
  colShown,
  dropCol,
  moveCol,
  narrowed,
  normOrder,
  shortSid,
  sortBy,
  underStages,
  type Entry,
  type Ev,
  type SortKey,
} from "@/lib/ledger";

// the columns switched by hand, {"<column>": true|false} (true = on the board); the old
// key (an array of hidden columns) is read only while this one is absent, never written
const KEY = "rk-ui-board-cols";
const OLD_KEY = "rk-ui-board-folded";
const ORDER_KEY = "rk-ui-board-order"; // the column order by hand: an array of column names
const PAGE = 30;

type Tag = ReturnType<typeof cardStage>;

// the chip that links an item to its stage, at the end of its row (cardStage)
export function StageChip({ chip, stageTitle, planned }: { chip: string; stageTitle: string; planned: boolean }) {
  return (
    <span
      data-chip={chip}
      title={stageTitle}
      className={
        "ml-auto rounded border bg-secondary px-1 font-mono whitespace-nowrap text-secondary-foreground " +
        (planned ? "border-dashed border-muted-foreground" : "border-transparent")
      }
    >
      {chip}
    </span>
  );
}

function Card({
  e,
  date,
  chip,
  stageTitle,
  planned,
  dim,
  selected,
  onSelect,
}: {
  e: Entry;
  date: string; // "created 2026-11-22" (cardDate)
  chip: string; // the stage chip text (the stage id), "" for none
  stageTitle: string; // the chip's tooltip
  planned: boolean; // the card's stage is planned: dashed chip
  dim: boolean; // the card's stage is planned or shelved
  selected: boolean;
  onSelect: (id: string) => void;
}) {
  const claim = e.claim ? shortSid(e.claim) : undefined;
  return (
    <button
      type="button"
      data-row={e.id}
      onClick={() => onSelect(e.id)}
      className={
        "block w-full rounded-md border p-2 text-left text-xs hover:bg-muted " +
        (selected ? "bg-muted ring-1 ring-ring " : "") +
        (dim ? "opacity-60" : "")
      }
    >
      <div className="flex flex-wrap items-center gap-1">
        {/* the badge says the number only: the whole id for a screen reader */}
        <span className="sr-only">{e.id} </span>
        <TypeBadge
          type={e.type}
          id={e.id}
          data-claim={claim}
          title={claim ? `${e.id}, claimed by session ${claim}` : e.id}
        />
        {chip && chip !== e.id && <StageChip chip={chip} stageTitle={stageTitle} planned={planned} />}
      </div>
      <div className="mt-1 line-clamp-2 break-words">{e.title}</div>
      <div className="mt-1 flex flex-wrap justify-between gap-x-2 text-muted-foreground">
        <span>{e.owner || "-"}</span>
        <span data-date={date} className="ml-auto whitespace-nowrap">{date}</span>
      </div>
    </button>
  );
}

function Cards({
  entries,
  stageOf,
  dateOf,
  selected,
  onSelect,
}: {
  entries: Entry[]; // in the column's order
  stageOf: (e: Entry) => Tag;
  dateOf: (e: Entry) => string;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const [n, setN] = useState(PAGE);
  return (
    <div className="space-y-2">
      {entries.slice(0, n).map((e) => (
        <Card key={e.id} e={e} date={dateOf(e)} {...stageOf(e)} selected={e.id === selected} onSelect={onSelect} />
      ))}
      {entries.length > n && (
        <Button variant="outline" size="sm" onClick={() => setN(n + PAGE)}>
          show {PAGE} more
        </Button>
      )}
    </div>
  );
}

// The hand choices: the new key when it is there (anything but an object of booleans
// counts as none), else the old array migrated (choiceFromFolded), else none.
function load(): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw !== null) {
      const v: unknown = JSON.parse(raw);
      const ok =
        typeof v === "object" && v !== null && !Array.isArray(v) &&
        Object.values(v).every((x) => typeof x === "boolean");
      return ok ? (v as Record<string, boolean>) : {};
    }
    const old: unknown = JSON.parse(localStorage.getItem(OLD_KEY) ?? "null");
    if (Array.isArray(old) && old.every((x) => typeof x === "string")) return choiceFromFolded(old);
  } catch {
    // storage blocked or not JSON: no choice
  }
  return {};
}

function save(choice: Record<string, boolean>): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(choice));
  } catch {
    // storage blocked: the choice just does not persist
  }
}

// the stored column order, completed and cleaned (normOrder); the default when none
function loadOrder(): string[] {
  try {
    return normOrder(JSON.parse(localStorage.getItem(ORDER_KEY) ?? "null"));
  } catch {
    return [...BOARD_COLS]; // storage blocked or not JSON
  }
}

function saveOrder(order: string[]): void {
  try {
    localStorage.setItem(ORDER_KEY, JSON.stringify(order));
  } catch {
    // storage blocked: the order just does not persist
  }
}

// `entries` already passed visible(). A column gets a chip when its status
// passes the status filter (deferred: when open or running does), even with 0
// entries; a column switched off takes no room on the board. Which columns are on:
// colShown, from the hand choices and `planned` (entries of the whole ledger shown
// as planned, before the filters), so an untouched planned column stays put while
// filtering and may stand empty. The columns stand in the hand order (a header drag, or
// its arrow buttons); `all` (the whole ledger) finds the stage of a card for its chip.
export function Board({
  entries,
  all,
  events,
  sort,
  desc,
  statusFilter,
  forecast,
  planned,
  selected,
  onSelect,
}: {
  forecast: Record<string, string> | undefined; // the kit's plan.forecast, for the stage order
  entries: Entry[];
  all: Entry[];
  events: Ev[]; // the ledger's, for the date of a card
  sort: SortKey;
  desc: boolean;
  statusFilter: string[] | null;
  planned: number;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const [choice, setChoice] = useState<Record<string, boolean>>(load);
  const on = (c: string): boolean => colShown(c, planned, choice);
  const flip = (c: string): void => {
    const n = { ...choice, [c]: !on(c) };
    setChoice(n);
    save(n);
  };
  const [order, setOrder] = useState<string[]>(loadOrder);
  const [drag, setDrag] = useState<string | null>(null); // the column being dragged
  const put = (o: string[]): void => {
    setOrder(o);
    saveOrder(o);
  };
  const reset = (): void => {
    setOrder([...BOARD_COLS]);
    try {
      localStorage.removeItem(ORDER_KEY);
    } catch {
      // storage blocked: nothing stored to remove
    }
  };
  const stages = useMemo(() => new Map(all.filter((e) => e.type === "stage").map((e) => [e.id, e])), [all]);
  const stageOf = (e: Entry): Tag => cardStage(e, stages);
  const dateOf = (e: Entry): string => cardDate(e, events, stages);
  const sel = statusFilter && narrowed(statusFilter);
  const pass = (s: string): boolean => !sel || sel.length === 0 || sel.includes(s);
  const cols = order.filter((c) =>
    c === "deferred" ? pass("open") || pass("running") : pass(c),
  );
  const count = (c: string): number => entries.filter((e) => boardCol(e) === c).length;
  const visibleCols = cols.filter(on);
  return (
    <div className="p-3">
      <div className="mb-3 flex flex-wrap gap-1.5">
        {cols.map((c) => {
          const shown = on(c);
          return (
            <button
              key={c}
              type="button"
              aria-pressed={shown}
              title={shown ? `hide ${c} column` : `show ${c} column`}
              onClick={() => flip(c)}
              className={
                "rounded-full border px-2.5 py-0.5 text-xs " +
                (shown
                  ? "bg-secondary font-medium text-secondary-foreground"
                  : "text-muted-foreground hover:bg-muted")
              }
            >
              {c} {count(c)}
            </button>
          );
        })}
        <Button
          variant="outline"
          size="sm"
          className="h-6 rounded-full px-2.5 text-xs"
          disabled={order.every((c, i) => c === BOARD_COLS[i])}
          onClick={reset}
        >
          reset order
        </Button>
      </div>
      {visibleCols.length === 0 && (
        <p className="text-xs text-muted-foreground">all columns hidden</p>
      )}
      {/* relative: it holds the cards' sr-only ids, which else make the page itself scroll (T-752) */}
      <div className="relative flex gap-3 overflow-x-auto">
        {visibleCols.map((c) => {
          // the board's own default: newest `updated` first (descending sort reverses it);
          // any other sort key arrives already applied in `entries` (see visible())
          const col = entries.filter((e) => boardCol(e) === c);
          const sorted = sort === "default" ? sortBy(col, "updated", !desc) : col;
          // planned and shelved: each stage card, then its entries in that order
          const es = c === "planned" || c === "shelved" ? underStages(sorted, forecast) : sorted;
          return (
            <div
              key={c}
              data-col={c}
              className={"min-w-[12rem] flex-1 " + (drag === c ? "opacity-50" : "")}
              onDragOver={(ev) => drag !== null && ev.preventDefault()} // a drop target
              onDrop={(ev) => {
                ev.preventDefault();
                if (drag !== null) put(dropCol(order, drag, c));
                setDrag(null);
              }}
            >
              <div
                draggable
                title="drag to move the column"
                onDragStart={(ev) => {
                  ev.dataTransfer.setData("text/plain", c); // Firefox needs data to start a drag
                  ev.dataTransfer.effectAllowed = "move";
                  setDrag(c);
                }}
                onDragEnd={() => setDrag(null)}
                className="mb-2 flex cursor-grab items-center justify-between gap-1 text-xs font-semibold text-muted-foreground uppercase"
              >
                <span>
                  {c} ({es.length})
                </span>
                <span className="flex items-center">
                  <button
                    type="button"
                    aria-label={`move ${c} column left`}
                    title="move left"
                    disabled={c === visibleCols[0]}
                    onClick={() => put(moveCol(order, c, -1, visibleCols))}
                    className="rounded p-0.5 hover:bg-muted hover:text-foreground disabled:opacity-30"
                  >
                    <ChevronLeftIcon className="size-3.5" />
                  </button>
                  <button
                    type="button"
                    aria-label={`move ${c} column right`}
                    title="move right"
                    disabled={c === visibleCols[visibleCols.length - 1]}
                    onClick={() => put(moveCol(order, c, 1, visibleCols))}
                    className="rounded p-0.5 hover:bg-muted hover:text-foreground disabled:opacity-30"
                  >
                    <ChevronRightIcon className="size-3.5" />
                  </button>
                  <button
                    type="button"
                    aria-label={`hide ${c} column`}
                    title={`hide ${c} column`}
                    onClick={() => flip(c)}
                    className="rounded p-0.5 hover:bg-muted hover:text-foreground"
                  >
                    <EyeOffIcon className="size-3.5" />
                  </button>
                </span>
              </div>
              <Cards entries={es} stageOf={stageOf} dateOf={dateOf} selected={selected} onSelect={onSelect} />
            </div>
          );
        })}
      </div>
    </div>
  );
}
