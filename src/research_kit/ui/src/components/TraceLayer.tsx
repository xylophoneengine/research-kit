import { arrowTo, CloseDetail } from "@/components/CloseDetail";
import { EntryDetail } from "@/components/pane/EntryDetail";
import { EntryIndex } from "@/components/shared/IdLink";
import { TraceOverlay } from "@/components/trace/Trace";
import { lost } from "@/lib/links";
import type { Route } from "@/lib/route";
import type { Ledger, NotesData } from "@/lib/types";
import { useTrail, type Place } from "@/useTrail";
import { useContext, useEffect, useRef } from "react";

// The trace lying over the page, with its own pane and arrows. Mounted also while it is
// closed: it watches the address for its opening.
export function TraceLayer({
  ledger,
  route,
  patch,
  notes,
  notesError,
  onNotes,
}: {
  ledger: Ledger | null;
  route: Route;
  patch: (p: Partial<Route>) => void;
  notes: NotesData | null;
  notesError: string | null;
  onNotes: (d: NotesData) => void;
}) {
  const { entries } = useContext(EntryIndex);
  // Opened from the page it is one history step, marked so: x, Esc and Back
  // lead back. Loaded with it (reload, a copied address) there may be nothing to go back to.
  const wasTrace = useRef(route.trace);
  useEffect(() => {
    if (route.trace && !wasTrace.current) history.replaceState({ over: true }, "");
    wasTrace.current = route.trace;
  }, [route.trace]);
  const closeTrace = (): void => {
    if (history.state?.over) history.back();
    else patch({ trace: "", te: null });
  };
  // the trace layer's trail starts anew with the layer
  const layer = useTrail(route.te, route.trace, !route.trace);
  const toLayer = (p: Place): Partial<Route> | null =>
    !entries.has(p.e) || lost(p.root, entries) ? null : { te: p.e, trace: p.root };
  if (!ledger || !route.trace) return null;
  return (
    <TraceOverlay
      root={route.trace}
      selected={route.te}
      ledger={ledger}
      patch={patch}
      onClose={closeTrace}
      pane={
        route.te ? (
          <div className="relative">
            <CloseDetail
              back={arrowTo(layer, -1, toLayer, route, patch)}
              forward={arrowTo(layer, 1, toLayer, route, patch)}
              onClick={() => patch({ te: null })}
            />
            <EntryDetail
              key={route.te}
              ledger={ledger}
              id={route.te}
              notes={notes}
              notesError={notesError}
              onNotes={onNotes}
              onFile={(file) => patch({ trace: file, te: null })}
            />
          </div>
        ) : null
      }
    />
  );
}
