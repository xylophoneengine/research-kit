// The entries selected in a detail pane, in order, for its back and forward arrows (D-713).
// In memory only.
import { useEffect, useState } from "react";
import type { Route } from "@/lib/ledger";

// `root`: the origin of the chart around the entry, "" = no chart
export type Place = { e: string; root: string };
// `at`: the place on screen; `passing`: Up / Down made it, no one selected it
export type Trail = { places: Place[]; at: number; passing: boolean };
export const NO_TRAIL: Trail = { places: [], at: -1, passing: false };

const put = (t: Trail, p: Place): Trail => ({ ...t, places: t.places.map((x, i) => (i === t.at ? p : x)) });
// a new place after the current one: what was ahead goes
const add = (t: Trail, p: Place, passing: boolean): Trail =>
  ({ places: [...t.places.slice(0, t.at + 1), p], at: t.at + 1, passing });

// `p` is on screen. The current place again is no new one, also where only one of the two has
// a chart
export function visit(t: Trail, p: Place): Trail {
  const here = t.places[t.at];
  if (here?.e === p.e) {
    if (here.root === p.root || !p.root) return t;
    if (!here.root) return put(t, p);
  }
  return add(t, p, false);
}

// Up / Down went on to `p`: the rows passed over share one place, a selected one keeps its own
export function pass(t: Trail, p: Place): Trail {
  return t.passing ? put(t, p) : add(t, p, true);
}

// the nearest place on side `by` that can be shown and changes the screen; `to` is the change
// of the address that shows a place, null if it cannot be shown
export function nearest(
  t: Trail, by: -1 | 1, to: (p: Place) => Partial<Route> | null, now: Route,
): { at: number; id: string; go: Partial<Route> } | null {
  for (let at = t.at + by; at >= 0 && at < t.places.length; at += by) {
    const go = to(t.places[at]);
    if (go && Object.entries(go).some(([k, v]) => now[k as keyof Route] !== v)) return { at, id: t.places[at].e, go };
  }
  return null;
}

// the trail of one pane. `e`: what it shows, null = nothing (the trail stays); `root`: the
// chart around it; `gone`: there is no such pane, its trail starts anew
export function useTrail(e: string | null, root: string, gone = false): {
  trail: Trail; move: (at: number) => void; keep: () => void; step: (p: Place) => void;
} {
  const [trail, setTrail] = useState(NO_TRAIL);
  useEffect(() => {
    // a closed pane: the place it showed is kept
    setTrail((t) => (gone ? NO_TRAIL : e ? visit(t, { e, root }) : { ...t, passing: false }));
  }, [e, root, gone]);
  return {
    trail,
    move: (at) => setTrail((t) => ({ ...t, at, passing: false })),
    keep: () => setTrail((t) => ({ ...t, passing: false })), // the row on screen was clicked
    step: (p) => setTrail((t) => pass(t, p)),
  };
}
