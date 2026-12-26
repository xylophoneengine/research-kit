import { entryDay, shortSid, shownStatus, tsDay } from "@/lib/entry";
import type { Entry } from "@/lib/types";
import { cardStage, underStages } from "@/lib/stages";
import { StageChip } from "@/components/shared/StageChip";
import { TypeBadge } from "@/components/shared/TypeBadge";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { ChevronLeftIcon, ChevronRightIcon, EyeOffIcon } from "lucide-react";
import { sortBy } from "@/lib/list";
import type { SortKey } from "@/lib/route";
import { useStored } from "@/lib/stored";

// the default column order; the hand order (normOrder) is a permutation of it
export const BOARD_COLS = ["running", "open", "staged", "planned", "deferred", "done", "shelved", "superseded", "dropped"];

// The column order from a stored value: its known columns once each in stored order,
// then the ones it lacks in default order; anything but an array counts as none.
export function normOrder(v: unknown): string[] {
  const got = Array.isArray(v) ? v.filter((c, i): c is string => BOARD_COLS.includes(c) && v.indexOf(c) === i) : [];
  return [...got, ...BOARD_COLS.filter((c) => !got.includes(c))];
}

// `order` with `col` swapped with its neighbour among the `shown` columns (in order's
// order) on side `dir`; unchanged at the edge, so a hidden column never eats a click.
export function moveCol(order: string[], col: string, dir: -1 | 1, shown: string[]): string[] {
  const other = shown[shown.indexOf(col) + dir];
  if (other === undefined || !order.includes(col)) return order;
  const out = [...order];
  out[order.indexOf(col)] = other;
  out[order.indexOf(other)] = col;
  return out;
}

// `order` with `col` dragged onto `onto`: it takes that column's place, the ones
// between shift by one.
export function dropCol(order: string[], col: string, onto: string): string[] {
  if (col === onto || !order.includes(col) || !order.includes(onto)) return order;
  const out = order.filter((c) => c !== col);
  out.splice(order.indexOf(onto), 0, col);
  return out;
}

// the word before a board card's date, by column; every other column is "closed"
const DATE_WORD: Record<string, string> = {
  open: "created", planned: "created", deferred: "created", running: "started", staged: "staged",
};

// A board card's date line, "<word> YYYY-MM-DD": created (open, planned, deferred),
// started, staged, or closed (done, dropped, shelved, superseded), the day it got the
// column's status (`status_at`). An entry shown with its stage's status (open in a shelved
// stage) takes the stage's day. Without one (an import, a claimed stage: it shows running
// and is stored open) the day it was created (entryDay), for a running one its `started`.
export function cardDate(e: Entry, stages: Map<string, Entry>): string {
  const word = DATE_WORD[boardCol(e)] ?? "closed";
  const shown = shownStatus(e);
  const src = shown !== e.status ? (stages.get(e.stage) ?? e) : e;
  const at = src.status === shown ? tsDay(src.status_at ?? "") : "";
  const day = word === "created" ? entryDay(e) : at || (word === "started" && tsDay(e.started ?? "")) || entryDay(e);
  return day ? `${word} ${day}` : word;
}

// Board column of an entry: its shown status, except that an open or running
// `deferred` entry goes to the "deferred" column (it is parked, not open).
export function boardCol(e: Entry): string {
  const s = shownStatus(e);
  return e.type === "deferred" && (s === "open" || s === "running") ? "deferred" : s;
}

// Board columns that are off until the user switches them on by hand
export const BOARD_FOLDED = ["shelved", "dropped", "superseded"];

// Is board column `col` shown? A hand choice (`choice[col]`) wins; else the default:
// off for BOARD_FOLDED, on for `planned` only when `planned` (the entries of the whole
// ledger shown as planned, before any filter) is above 0, on for every other column.
export function colShown(col: string, planned: number, choice: Record<string, boolean>): boolean {
  const c = choice[col];
  if (c !== undefined) return c;
  if (BOARD_FOLDED.includes(col)) return false;
  return col === "planned" ? planned > 0 : true;
}

// the columns switched by hand, {"<column>": true|false} (true = on the board)
const KEY = "rk-ui-board-cols";

const ORDER_KEY = "rk-ui-board-order"; // the column order by hand: an array of column names

const PAGE = 30;

type Tag = ReturnType<typeof cardStage>;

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

// The hand choices; anything but an object of booleans counts as none.
function readChoice(v: unknown): Record<string, boolean> {
  const ok =
    typeof v === "object" && v !== null && !Array.isArray(v) &&
    Object.values(v).every((x) => typeof x === "boolean");
  return ok ? (v as Record<string, boolean>) : {};
}

// which columns are on, and the way to switch one
type Switches = { on: (c: string) => boolean; flip: (c: string) => void };

// the column order by hand, and the column being dragged
type Hand = {
  order: string[];
  put: (v?: string[]) => void;
  drag: string | null;
  setDrag: (c: string | null) => void;
};

// the row of switches above the columns: one per column, then the way back to the default order
function SwitchRow({
  cols,
  entries,
  switches: { on, flip },
  hand: { order, put },
}: {
  cols: string[];
  entries: Entry[];
  switches: Switches;
  hand: Hand;
}) {
  const count = (c: string): number => entries.filter((e) => boardCol(e) === c).length;
  return (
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
        onClick={() => put()}
      >
        reset order
      </Button>
    </div>
  );
}

// the head of a column: it drags the column, and its buttons move or hide it
function ColumnHead({
  c,
  size,
  visibleCols,
  hand: { order, put, setDrag },
  onHide,
}: {
  c: string;
  size: number; // how many cards the column holds
  visibleCols: string[];
  hand: Hand;
  onHide: () => void;
}) {
  return (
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
        {c} ({size})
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
          onClick={onHide}
          className="rounded p-0.5 hover:bg-muted hover:text-foreground"
        >
          <EyeOffIcon className="size-3.5" />
        </button>
      </span>
    </div>
  );
}

// what the cards of every column are drawn with
type CardsBy = Omit<Parameters<typeof Cards>[0], "entries">;

// one column: its head and its cards, and the place a dragged column can be dropped on
function Column({
  c,
  entries,
  visibleCols,
  hand,
  onHide,
  cards,
}: {
  c: string;
  entries: Entry[]; // the column's, in its order
  visibleCols: string[];
  hand: Hand;
  onHide: () => void;
  cards: CardsBy;
}) {
  const { order, put, drag, setDrag } = hand;
  return (
    <div
      data-col={c}
      className={"min-w-[12rem] flex-1 " + (drag === c ? "opacity-50" : "")}
      onDragOver={(ev) => drag !== null && ev.preventDefault()} // a drop target
      onDrop={(ev) => {
        ev.preventDefault();
        if (drag !== null) put(dropCol(order, drag, c));
        setDrag(null);
      }}
    >
      <ColumnHead c={c} size={entries.length} visibleCols={visibleCols} hand={hand} onHide={onHide} />
      <Cards entries={entries} {...cards} />
    </div>
  );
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
  sort: SortKey;
  desc: boolean;
  statusFilter: string[] | null;
  planned: number;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const [choice, setChoice] = useStored(KEY, readChoice);
  const on = (c: string): boolean => colShown(c, planned, choice);
  const flip = (c: string): void => {
    setChoice({ ...choice, [c]: !on(c) });
  };
  // the stored column order, completed and cleaned (normOrder); none: the default
  const [order, put] = useStored(ORDER_KEY, normOrder);
  const [drag, setDrag] = useState<string | null>(null); // the column being dragged
  const stages = useMemo(() => new Map(all.filter((e) => e.type === "stage").map((e) => [e.id, e])), [all]);
  const stageOf = (e: Entry): Tag => cardStage(e, stages);
  const dateOf = (e: Entry): string => cardDate(e, stages);
  const sel = statusFilter;
  const pass = (s: string): boolean => !sel || sel.length === 0 || sel.includes(s);
  const cols = order.filter((c) =>
    c === "deferred" ? pass("open") || pass("running") : pass(c),
  );
  const visibleCols = cols.filter(on);
  const hand: Hand = { order, put, drag, setDrag };
  const cards: CardsBy = { stageOf, dateOf, selected, onSelect };
  // the board's own default: newest `updated` first (descending sort reverses it);
  // any other sort key arrives already applied in `entries` (see visible())
  const inColumn = (c: string): Entry[] => {
    const col = entries.filter((e) => boardCol(e) === c);
    const sorted = sort === "default" ? sortBy(col, "updated", !desc) : col;
    // planned and shelved: each stage card, then its entries in that order
    return c === "planned" || c === "shelved" ? underStages(sorted, forecast) : sorted;
  };
  return (
    <div className="p-3">
      <SwitchRow cols={cols} entries={entries} switches={{ on, flip }} hand={hand} />
      {visibleCols.length === 0 && (
        <p className="text-xs text-muted-foreground">all columns hidden</p>
      )}
      {/* relative: it holds the cards' sr-only ids, which else make the page itself scroll (T-752) */}
      <div className="relative flex gap-3 overflow-x-auto">
        {visibleCols.map((c) => (
          <Column
            key={c}
            c={c}
            entries={inColumn(c)}
            visibleCols={visibleCols}
            hand={hand}
            onHide={() => flip(c)}
            cards={cards}
          />
        ))}
      </div>
    </div>
  );
}
