import { RowTable, type Walk } from "@/components/shared/RowTable";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { TypeBadge } from "@/components/shared/TypeBadge";
import { age, labelOf, shownLabel, shownStatus } from "@/lib/entry";
import { clickSort } from "@/lib/list";
import { DEFAULT_ORDER, type SortKey } from "@/lib/route";
import type { Entry } from "@/lib/types";

// the column names are sort keys (see SORT_KEYS)
const COLS = ["id", "label", "type", "status", "title", "owner", "stage", "age"] as const;
// in the default order the triangle sits on its primary key, the status column
const BY_DEFAULT = { col: "status", hint: `default order: ${DEFAULT_ORDER.list}` };

export function EntryTable({
  entries,
  sort,
  desc,
  onSort,
  searched,
  ...walk
}: Walk & {
  searched?: boolean; // the search orders the rows (searchOrders): no column has the arrow
  entries: Entry[]; // in the order of `sort` / `desc` (see visible())
  sort: SortKey;
  desc: boolean;
  onSort: (key: SortKey, desc: boolean) => void; // header click: writes the route
}) {
  const now = new Date();
  return (
    <RowTable
      cols={COLS}
      rows={entries} // already sorted by visible(): the one sort state is in the route
      mono={2}
      wide={4}
      tip={(e) => e.title}
      sorted={sort}
      desc={desc}
      byDefault={sort === "default" && !searched ? BY_DEFAULT : null}
      onHead={(c) => {
        const n = clickSort(sort, desc, c as SortKey); // asc, then desc, then the default
        onSort(n.sort, n.desc);
      }}
      cells={(e) => [
        e.id,
        labelOf(e),
        <TypeBadge type={e.type} />,
        <StatusBadge status={shownStatus(e)}>{shownLabel(e)}</StatusBadge>,
        e.title,
        e.owner,
        e.stage || (e.type !== "stage" && <span className="text-muted-foreground">unstaged</span>),
        age(e, now),
      ]}
      {...walk}
    />
  );
}
