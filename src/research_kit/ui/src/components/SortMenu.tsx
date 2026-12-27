import { ArrowUpDownIcon, ChevronDownIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { searchOrders } from "@/lib/list";
import { DEFAULT_ORDER, type Route, SORT_KEYS, type SortKey, type SortTab } from "@/lib/route";

// sort key and direction (list, board and the stages storyline); both live in the route
export function SortMenu({
  tab,
  route,
  patch,
}: {
  tab: SortTab;
  route: Route;
  patch: (p: Partial<Route>) => void;
}) {
  // while a search orders the list, that stands where "default" stands
  const searched = searchOrders(route);
  const unsorted = searched ? "search order" : "default";
  const def = searched ? "ids, titles, by meaning, then the rest" : DEFAULT_ORDER[tab];
  const arrow = route.desc ? "↓" : "↑";
  // `default` ascending is "no sort set": no arrow. `default` descending reverses that order.
  const label = route.sort !== "default" ? `${route.sort} ${arrow}` : route.desc ? "default ↓" : unsorted;
  const state =
    route.sort !== "default"
      ? `sort: ${route.sort}, ${route.desc ? "descending" : "ascending"}`
      : `sort: ${unsorted}${route.desc ? ", reversed" : ""} (${def})`;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm" aria-label={state} title={state}>
          <ArrowUpDownIcon />
          {/* out where the header has no room for it: in its one line below 53rem, and beside the
              tabs in their own line (below 44rem) under 36rem; the button's name and hint say it */}
          <span className="text-xs max-[36rem]:hidden min-[44rem]:max-[53rem]:hidden">{label}</span>
          <ChevronDownIcon />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        <DropdownMenuLabel>sort by</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={route.sort} onValueChange={(v) => patch({ sort: v as SortKey })}>
          {SORT_KEYS.map((k) => (
            <DropdownMenuRadioItem key={k} value={k}>
              {k === "default" ? (
                <span className="flex max-w-56 flex-col">
                  {unsorted}
                  <span className="text-xs whitespace-normal text-muted-foreground">{def}</span>
                </span>
              ) : (
                k
              )}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuRadioGroup
          value={route.desc ? "desc" : "asc"}
          onValueChange={(v) => patch({ desc: v === "desc" })}
        >
          <DropdownMenuRadioItem value="asc">ascending</DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="desc">
            descending{route.sort === "default" ? " (reverses default)" : ""}
          </DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
