import { EntryTable } from "@/components/list/EntryTable";
import { FileOrigin } from "@/components/list/FileOrigin";
import { Button } from "@/components/ui/button";
import { filtered, NO_FILTERS, searchOrders } from "@/lib/list";
import type { Route } from "@/lib/route";
import type { Entry, Ledger } from "@/lib/types";

// the list tab: what made the file, the count, the table and what stands there without rows
export function ListTab({
  ledger,
  route,
  patch,
  rows,
  searching,
  onSelect,
  onStep,
}: {
  ledger: Ledger;
  route: Route;
  patch: (p: Partial<Route>) => void;
  rows: Entry[];
  searching: boolean; // the search in texts and files is still running
  onSelect: (id: string) => void;
  onStep: (id: string) => void;
}) {
  return (
    <>
      {route.file && route.whole === route.file && <FileOrigin path={route.file} ledger={ledger} />}
      <div className="px-3 py-1 text-xs text-muted-foreground">
        {rows.length} of {ledger.entries.length} entries
        {rows.length > 0 && searching && <span role="status"> searching...</span>}
      </div>
      <EntryTable
        entries={rows}
        searched={searchOrders(route)}
        sort={route.sort}
        desc={route.desc}
        onSort={(sort, desc) => patch({ sort, desc })}
        selected={route.e}
        onSelect={onSelect}
        onStep={onStep}
      />
      {rows.length === 0 && searching && (
        <p role="status" className="p-4 text-center text-muted-foreground">searching...</p>
      )}
      {rows.length === 0 && !searching && filtered(route) && (
        <div data-none className="flex items-center justify-center gap-2 p-4 text-muted-foreground">
          no entry fits these filters
          <Button variant="outline" size="sm" onClick={() => patch(NO_FILTERS)}>
            clear
          </Button>
        </div>
      )}
    </>
  );
}
