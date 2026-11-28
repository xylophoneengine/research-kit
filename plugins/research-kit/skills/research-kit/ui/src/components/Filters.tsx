import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  ALL,
  DEFAULT_STATUS,
  ITEM_STATUSES,
  ITEM_TYPES,
  NONE,
  STATUSES,
  byId,
  facets,
  groupToggle,
  itemStatus,
  noteFacets,
  type Entry,
  type Ledger,
  type NotesData,
  type Route,
} from "@/lib/ledger";

type Key = "status" | "type" | "stage" | "owner";

// the status filter that visible() applies when route.status is null
function effectiveStatus(r: Route): string[] {
  return r.status ?? (r.tab === "list" && !r.q.trim() ? DEFAULT_STATUS : []);
}

export function Multi({
  label,
  options,
  selected,
  onChange,
}: {
  label: string;
  options: { value: string; text: string }[];
  selected: string[];
  onChange: (v: string[]) => void;
}) {
  // `all` sets the token ALL: every option checked, also one that appears later;
  // unchecking one then leaves the explicit list of the others
  const all = selected.includes(ALL);
  const has = (v: string): boolean => all || selected.includes(v);
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm">
          {label}
          {selected.length > 0 && (
            <span className="text-muted-foreground">({all ? "all" : selected.length})</span>
          )}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 overflow-y-auto">
        <div className="sticky top-0 z-10 flex gap-1 bg-popover pb-1">
          <DropdownMenuItem
            className="text-muted-foreground"
            onSelect={(ev) => {
              ev.preventDefault(); // keep the menu open
              onChange([ALL]);
            }}
          >
            all
          </DropdownMenuItem>
          <DropdownMenuItem
            className="text-muted-foreground"
            onSelect={(ev) => {
              ev.preventDefault();
              onChange([]);
            }}
          >
            none
          </DropdownMenuItem>
        </div>
        {options.map((o) => (
          <DropdownMenuCheckboxItem
            key={o.value}
            checked={has(o.value)}
            onSelect={(ev) => ev.preventDefault()} // keep the menu open
            onCheckedChange={(on) => {
              const now = all ? options.map((x) => x.value) : selected;
              onChange(on ? [...now, o.value] : now.filter((s) => s !== o.value));
            }}
          >
            <span className="max-w-[32ch] truncate" title={o.text}>
              {o.text}
            </span>
          </DropdownMenuCheckboxItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function Filters({
  ledger,
  route,
  patch,
}: {
  ledger: Ledger;
  route: Route;
  patch: (p: Partial<Route>) => void;
}) {
  const f = facets(ledger);
  const ids = byId(ledger);
  const plain = (vs: string[]) =>
    vs.map((v) => ({ value: v, text: v === NONE ? "(none)" : v }));
  const stages = f.stage.map((v) => ({
    value: v,
    text: v === NONE ? "unstaged" : `${v} ${ids.get(v)?.title ?? ""}`.trim(),
  }));
  const set = (k: Key) => (v: string[]) => patch({ [k]: v });
  const any =
    route.status !== null || route.type.length > 0 ||
    route.stage.length > 0 || route.owner.length > 0 || route.file !== "";
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Multi
        label="status"
        options={plain(STATUSES)}
        selected={effectiveStatus(route)}
        onChange={set("status")}
      />
      <Multi label="type" options={plain(f.type)} selected={route.type} onChange={set("type")} />
      <Multi label="stage" options={stages} selected={route.stage} onChange={set("stage")} />
      <Multi label="owner" options={plain(f.owner)} selected={route.owner} onChange={set("owner")} />
      {route.file && (
        <Button
          variant="secondary"
          size="sm"
          data-filter="file"
          title="remove the file filter"
          onClick={() => patch({ file: "" })}
        >
          <span className="max-w-[40ch] truncate font-mono text-xs">file: {route.file}</span> {"✕"}
        </Button>
      )}
      {any && (
        <Button
          variant="ghost"
          size="sm"
          onClick={() => patch({ status: null, type: [], stage: [], owner: [], file: "" })}
        >
          clear
        </Button>
      )}
    </div>
  );
}

const plainOpts = (vs: readonly string[]) => vs.map((v) => ({ value: v, text: v === NONE ? "(none)" : v }));

function Clear({ show, onClick }: { show: boolean; onClick: () => void }) {
  return show ? (
    <Button variant="ghost" size="sm" onClick={onClick}>
      clear
    </Button>
  ) : null;
}

// the notes tab's filter bar (T-193): author, and a linked entry or stage (a stage also
// picks the notes on its entries)
export function NoteFilters({
  notes,
  entries,
  route,
  patch,
}: {
  notes: NotesData | null;
  entries: Map<string, Entry>;
  route: Route;
  patch: (p: Partial<Route>) => void;
}) {
  const f = noteFacets(notes?.notes ?? [], entries);
  const link = f.link.map((v) => ({
    value: v,
    text: v === NONE ? "(no link)" : `${v} ${entries.get(v)?.title ?? ""}`.trim(),
  }));
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Multi label="author" options={plainOpts(f.author)} selected={route.author} onChange={(v) => patch({ author: v })} />
      <Multi label="linked" options={link} selected={route.link} onChange={(v) => patch({ link: v })} />
      <Button
        variant={route.group ? "secondary" : "outline"}
        size="sm"
        aria-pressed={route.group}
        title="rows are the items the notes are on; a click opens the item with its notes"
        onClick={() => patch(groupToggle(route))}
      >
        group by item
      </Button>
      <Clear show={route.author.length > 0 || route.link.length > 0} onClick={() => patch({ author: [], link: [] })} />
    </div>
  );
}

// the inbox tab's filter bar (T-193): status (pending by default) and type
export function InboxFilters({ route, patch }: { route: Route; patch: (p: Partial<Route>) => void }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Multi
        label="status"
        options={plainOpts(ITEM_STATUSES)}
        selected={itemStatus(route)}
        onChange={(v) => patch({ istatus: v })}
      />
      <Multi label="type" options={plainOpts(ITEM_TYPES)} selected={route.itype} onChange={(v) => patch({ itype: v })} />
      <Clear show={route.istatus !== null || route.itype.length > 0} onClick={() => patch({ istatus: null, itype: [] })} />
    </div>
  );
}
