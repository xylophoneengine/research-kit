// The row table of the list, notes and inbox tabs: heads that sort, `data-row` rows, click to
// open, Up / Down to walk. It draws the rows in the order it is given.
import { useEffect, type ReactNode } from "react";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { parseRoute } from "@/lib/route";

export type Walk = { selected: string | null; onSelect: (id: string) => void; onStep: (id: string) => void };

function inField(t: EventTarget | null): boolean {
  return (
    t instanceof Element &&
    t.closest("input,textarea,select,[contenteditable],[role=menu],[role=dialog]") !== null
  );
}

// Up / Down walk the rows when focus is not in an input or a menu; the selected row scrolls
// into view
function useRowWalk(rows: { id: string }[], selected: string | null, onStep: (id: string) => void): void {
  useEffect(() => {
    const on = (ev: KeyboardEvent): void => {
      if (ev.defaultPrevented || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
      if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
      if (inField(ev.target) || rows.length === 0) return;
      // read the hash, not the prop: key repeat can outrun a re-render
      const cur = parseRoute(location.hash).e;
      const i = rows.findIndex((r) => r.id === cur);
      const j = ev.key === "ArrowDown" ? Math.min(i + 1, rows.length - 1) : Math.max(i - 1, 0);
      ev.preventDefault();
      if (i < 0 && ev.key === "ArrowUp") return;
      if (rows[j].id !== cur) onStep(rows[j].id);
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [rows, onStep]);

  useEffect(() => {
    if (selected) {
      document
        .querySelector(`[data-row="${CSS.escape(selected)}"]`)
        ?.scrollIntoView({ block: "nearest" });
    }
  }, [selected]);
}

export function RowTable<T extends { id: string }>({
  cols,
  rows,
  cells,
  mono = 1,
  wide,
  tip,
  sorted,
  desc,
  byDefault,
  onHead,
  selected,
  onSelect,
  onStep,
}: Walk & {
  cols: readonly string[];
  rows: T[];
  cells: (r: T) => ReactNode[];
  mono?: number; // the first so many columns are ids
  wide: number; // the column that takes the rest of the width and truncates
  tip?: (r: T) => string; // the tooltip of its cells
  sorted: string | null; // the column of the chosen sort
  desc: boolean;
  byDefault?: { col: string; hint: string } | null; // where the default order is marked
  onHead: (col: string) => void;
}) {
  useRowWalk(rows, selected, onStep);
  return (
    <Table className="text-xs">
      <TableHeader>
        <TableRow>
          {cols.map((c) => {
            const chosen = sorted === c;
            const dflt = !chosen && byDefault?.col === c;
            return (
              <TableHead
                key={c}
                className="cursor-pointer select-none"
                aria-sort={chosen ? (desc ? "descending" : "ascending") : dflt ? "other" : "none"}
                onClick={() => onHead(c)}
              >
                {/* the button makes the header keyboard sortable; its click bubbles to the th */}
                <button type="button" className="cursor-pointer select-none">
                  {c}
                  {(chosen || dflt) && (
                    <span
                      className={dflt ? "text-muted-foreground" : "text-foreground"}
                      title={dflt ? byDefault?.hint : undefined}
                    >
                      {/* hollow and muted: the default order; solid: a sort that was chosen */}
                      {dflt ? (desc ? " ▽" : " △") : desc ? " ▼" : " ▲"}
                    </span>
                  )}
                </button>
              </TableHead>
            );
          })}
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => (
          <TableRow
            key={r.id}
            data-row={r.id}
            data-state={r.id === selected ? "selected" : undefined}
            aria-selected={r.id === selected}
            className="cursor-pointer"
            onClick={() => onSelect(r.id)}
          >
            {cells(r).map((c, i) => (
              <TableCell
                key={cols[i]}
                className={i < mono ? "font-mono" : i === wide ? "max-w-0 w-full truncate" : ""}
                title={i === wide ? tip?.(r) : undefined}
              >
                {c}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
