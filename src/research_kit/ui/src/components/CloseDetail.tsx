import { nearest, type Place, type useTrail } from "@/useTrail";
import type { Route } from "@/lib/route";
import { ArrowLeftIcon, ArrowRightIcon } from "lucide-react";

const CORNER = "px-1 text-muted-foreground hover:text-foreground";
export type Arrow = { id: string; go: () => void };

// off without `to`, but it keeps the focus, as the trace button does
function ArrowButton({ word, to }: { word: "back" | "forward"; to?: Arrow }) {
  const label = to ? `${word} to ${to.id}` : word;
  const Icon = word === "back" ? ArrowLeftIcon : ArrowRightIcon;
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-disabled={!to}
      className={CORNER + " flex h-5 items-center aria-disabled:opacity-50 aria-disabled:hover:text-muted-foreground"}
      onClick={to?.go}
    >
      <Icon className="size-4" />
    </button>
  );
}

// top right of the detail pane: the arrows (D-713), then the x. The pane's first line keeps
// clear of them (`pr-16`)
export function CloseDetail({ back, forward, onClick }: { back?: Arrow; forward?: Arrow; onClick: () => void }) {
  return (
    <div className="absolute right-2 top-2 z-10 flex items-center">
      <ArrowButton word="back" to={back} />
      <ArrowButton word="forward" to={forward} />
      <button type="button" aria-label="close detail" title="close" className={CORNER} onClick={onClick}>
        {"\u2715"}
      </button>
    </div>
  );
}

// the arrow of a pane to the next place of its trail that `to` can show; `go` leads there
export function arrowTo(
  pane: ReturnType<typeof useTrail>,
  by: -1 | 1,
  to: (p: Place) => Partial<Route> | null,
  route: Route,
  go: (to: Partial<Route>) => void,
): Arrow | undefined {
  const n = nearest(pane.trail, by, to, route);
  if (!n) return undefined;
  return { id: n.id, go: () => { pane.move(n.at); go(n.go); } };
}
