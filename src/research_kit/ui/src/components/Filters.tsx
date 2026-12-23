import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  ALL,
  ITEM_STATUSES,
  ITEM_TYPES,
  NONE,
  NO_FILTERS,
  STATUSES,
  byId,
  facets,
  filtered,
  groupToggle,
  idHint,
  itemStatus,
  noteFacets,
  statusFilter,
  type Entry,
  type Ledger,
  type NotesData,
  type Route,
} from "@/lib/ledger";

type Key = "status" | "type" | "stage" | "owner";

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

// T-559: the exact fields behind "More filters"; each keystroke narrows the list
function More({
  route,
  patch,
  open,
  onOpenChange,
}: {
  route: Route;
  patch: (p: Partial<Route>) => void;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const field = (
    k: "commit" | "file" | "linked" | "from" | "to",
    label: string,
    placeholder?: string,
    type = "text",
  ) => (
    <Field>
      <FieldLabel htmlFor={`more-${k}`}>{label}</FieldLabel>
      <Input
        id={`more-${k}`}
        type={type}
        placeholder={placeholder}
        value={route[k]}
        onChange={(ev) => patch({ [k]: ev.target.value })}
      />
    </Field>
  );
  const toggle = (on: boolean, text: string, title: string, p: Partial<Route>) => (
    <Button variant={on ? "secondary" : "outline"} size="sm" aria-pressed={on} title={title} onClick={() => patch(p)}>
      {text}
    </Button>
  );
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm">
          More filters
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        aria-label="more filters"
        className="max-h-(--radix-popover-content-available-height) overflow-y-auto"
      >
        <FieldGroup className="gap-3">
          {field("commit", "Commit", "start of its hash")}
          {field("file", "File", "part of its path")}
          {field("linked", "Linked to", "an id, such as T-12")}
          {field("from", "Created from", undefined, "date")}
          {field("to", "Created to", undefined, "date")}
          <div className="flex flex-wrap gap-2">
            {toggle(route.idOnly, "Match ids only", idHint(route.exact), { idOnly: !route.idOnly })}
            {route.idOnly && toggle(route.exact, "whole ids", idHint(route.exact), { exact: !route.exact })}
          </div>
        </FieldGroup>
      </PopoverContent>
    </Popover>
  );
}

// a field in use, as a button that empties it
function Chip({ name, text, onClick }: { name: string; text: string; onClick: () => void }) {
  return (
    <Button variant="secondary" size="sm" data-filter={name} title={`remove the ${name} filter`} onClick={onClick}>
      <span className="max-w-[40ch] truncate font-mono text-xs">{text}</span> {"✕"}
    </Button>
  );
}

// "Match ids only" holds for the search field on every tab, so each filter row shows it
const NO_IDS = { idOnly: false, exact: false };
function IdsChip({ route, patch }: { route: Route; patch: (p: Partial<Route>) => void }) {
  const text = route.exact ? "ids only: whole ids" : "ids only";
  return route.idOnly ? <Chip name="ids" text={text} onClick={() => patch(NO_IDS)} /> : null;
}

export function Filters({
  ledger,
  route,
  patch,
  more,
  onMore,
}: {
  ledger: Ledger;
  route: Route;
  patch: (p: Partial<Route>) => void;
  more?: boolean; // the panel "More filters" is open
  onMore?: (open: boolean) => void;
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
  const { from, to } = route;
  const days = from && to ? `${from} to ${to}` : from ? `from ${from}` : to ? `to ${to}` : "";
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Multi
        label="status"
        options={plain(STATUSES)}
        selected={statusFilter(route) ?? []}
        onChange={set("status")}
      />
      <Multi label="type" options={plain(f.type)} selected={route.type} onChange={set("type")} />
      <Multi label="stage" options={stages} selected={route.stage} onChange={set("stage")} />
      <Multi label="owner" options={plain(f.owner)} selected={route.owner} onChange={set("owner")} />
      <More route={route} patch={patch} open={more} onOpenChange={onMore} />
      {route.file.trim() && <Chip name="file" text={`${route.whole === route.file ? "only this file" : "file"}: ${route.file}`} onClick={() => patch({ file: "" })} />}
      {route.commit.trim() && <Chip name="commit" text={`commit: ${route.commit}`} onClick={() => patch({ commit: "" })} />}
      {route.linked.trim() && <Chip name="linked" text={`linked to: ${route.linked}`} onClick={() => patch({ linked: "" })} />}
      {days && (
        <Chip name="created" text={`created: ${days}`} onClick={() => patch({ from: "", to: "" })} />
      )}
      <IdsChip route={route} patch={patch} />
      <Clear show={filtered(route)} onClick={() => patch(NO_FILTERS)} />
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
      <IdsChip route={route} patch={patch} />
      <Clear
        show={route.idOnly || route.author.length > 0 || route.link.length > 0}
        onClick={() => patch({ ...NO_IDS, author: [], link: [] })}
      />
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
      <IdsChip route={route} patch={patch} />
      <Clear
        show={route.idOnly || route.istatus !== null || route.itype.length > 0}
        onClick={() => patch({ ...NO_IDS, istatus: null, itype: [] })}
      />
    </div>
  );
}
