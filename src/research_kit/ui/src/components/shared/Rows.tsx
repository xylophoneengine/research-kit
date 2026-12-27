// Lists as tables (T-545): the overview's, and the history of an entry.
import { Fragment, useState, type ReactNode } from "react";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

export const TEXT_BUTTON = "text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline";
// what opens or closes a text or a list: underlined, it is told from the text and the names around it
export const MORE = TEXT_BUTTON + " underline";

// a list cut to its first `n` rows, and the button for the rest (false when nothing is cut)
export function useCut<T>(rows: T[], n: number): [T[], ReactNode] {
  const [all, setAll] = useState(false);
  const extra = rows.length - n;
  return [
    all ? rows : rows.slice(0, n),
    extra > 0 && (
      <button type="button" aria-expanded={all} className={MORE} onClick={() => setAll(!all)}>
        {all ? "show fewer" : `show ${extra} more`}
      </button>
    ),
  ];
}

// every second row is shaded, so that one is told from the next; no line, no hover: a row is no button
export const ROW =
  "border-0 even:bg-muted hover:bg-transparent even:hover:bg-muted " +
  "dark:even:bg-muted/40 dark:even:hover:bg-muted/40";
// ui/table.tsx shades a row that holds something opened: here its shade stays as it is
const OPENED =
  " has-aria-expanded:bg-transparent even:has-aria-expanded:bg-muted dark:even:has-aria-expanded:bg-muted/40";
const CELL = "px-3 py-1.5 align-top whitespace-normal";

export type Col<T> = [name: string, cell: (r: T) => ReactNode];

// `first`: what a row is found by (its id, its time), never broken; `main`: its text, which takes
// the room there is; `side`: small at the right what there is to say about it, left out when it
// is empty in every row. The column names are for a screen reader.
// In a narrow container (`@container` of whoever draws it, `@max-2xl`: under 42rem) the same cells
// lie otherwise: `first` in a margin of its own, `main` beside it over the whole width, the `side`
// ones after each other on a small line below, a dot between two. As blocks they would be no table
// for some screen readers any more: hence the roles.
export function Rows<T>({
  rows,
  n = rows.length,
  first,
  main,
  side = [],
  group,
  className,
}: {
  rows: T[];
  n?: number; // rows shown before "show more"
  first?: Col<T>;
  main: Col<T>;
  side?: Col<T>[];
  group?: (r: T) => string; // a heading row where it changes
  className?: string;
}) {
  const [shown, more] = useCut(rows, n);
  const cols = side.filter(([, cell]) => rows.some((r) => cell(r)));
  return (
    <>
      {/* the cells' padding stands out: the texts line up with the lines around them, and in a box
          with the same padding (px-3) the shade runs from edge to edge */}
      <div className="-mx-3 first:-mt-1.5">
        <Table role="table" className={"@max-2xl:block " + (className ?? "")}>
          <TableHeader role="rowgroup" className="sr-only">
            <TableRow role="row">
              {[...(first ? [first] : []), main, ...cols].map(([name]) => (
                <TableHead key={name} role="columnheader">
                  {name}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody role="rowgroup" className="@max-2xl:block">
            {shown.map((r, i) => {
              const says = cols.map(([, cell]) => cell(r));
              const lead = says.findIndex(Boolean); // the first on the small line; -1: there is none
              const head = group && (i === 0 || group(r) !== group(shown[i - 1])) && (
                <TableRow data-group role="row" className="border-0 hover:bg-transparent @max-2xl:block">
                  <TableCell
                    role="cell"
                    colSpan={cols.length + (first ? 2 : 1)}
                    className={CELL + " block text-xs font-semibold uppercase text-muted-foreground @min-2xl:table-cell"}
                  >
                    {group(r)}
                  </TableCell>
                </TableRow>
              );
              const row = (
                <TableRow
                  role="row"
                  className={ROW + OPENED + " @max-2xl:flex @max-2xl:flex-wrap @max-2xl:pr-3" + (first ? " @max-2xl:pl-17" : "")}
                >
                  {first && (
                    <TableCell
                      role="cell"
                      className={
                        CELL + " whitespace-nowrap @max-2xl:-ml-17 @max-2xl:w-17 @max-2xl:pr-0 @max-2xl:whitespace-normal"
                      }
                    >
                      {first[1](r)}
                    </TableCell>
                  )}
                  <TableCell
                    role="cell"
                    className={
                      CELL + " w-full min-w-32 wrap-anywhere @max-2xl:pr-0" + (lead < 0 ? "" : " @max-2xl:pb-0.5")
                    }
                  >
                    {main[1](r)}
                  </TableCell>
                  {cols.map(([name], j) => (
                    <TableCell
                      key={name}
                      role="cell"
                      data-dot={says[j] && j > lead ? "" : undefined}
                      className={
                        CELL + " text-right text-xs leading-5 text-muted-foreground @max-2xl:text-left " +
                        "@max-2xl:data-dot:before:mx-1.5 @max-2xl:data-dot:before:content-['·'] " +
                        (!says[j] ? "@max-2xl:p-0" : "@max-2xl:pt-0 @max-2xl:pr-0" + (j > lead ? " @max-2xl:pl-0" : ""))
                      }
                    >
                      {/* as wide as its text, up to a limit: the title takes the rest */}
                      <div className="ml-auto w-max max-w-40 wrap-anywhere @3xl:max-w-56 @max-2xl:inline">{says[j]}</div>
                    </TableCell>
                  ))}
                </TableRow>
              );
              return (
                <Fragment key={i}>
                  {head}
                  {row}
                </Fragment>
              );
            })}
          </TableBody>
        </Table>
      </div>
      {more}
    </>
  );
}
