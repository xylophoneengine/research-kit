import { CloseDetail, type Arrow } from "@/components/CloseDetail";
import { EntryDetail } from "@/components/pane/EntryDetail";
import { EntryIndex } from "@/components/shared/IdLink";
import { ItemDetail, NoteDetail } from "@/components/notes/Notes";
import { neighbour, NO_FILTERS } from "@/lib/list";
import type { Route } from "@/lib/route";
import type { Ledger, Note, NotesData } from "@/lib/types";
import { useContext, type RefObject } from "react";

// the page's pane beside or below the tab: what `e` names, with the arrows and the x
export function DetailPane({
  ledger,
  route,
  e,
  patch,
  back,
  forward,
  notes,
  notesError,
  onNotes,
  rows,
  shown,
  onSettled,
}: {
  ledger: Ledger;
  route: Route;
  e: string; // the open entry, note or item
  patch: (p: Partial<Route>) => void;
  back?: Arrow;
  forward?: Arrow;
  notes: NotesData | null;
  notesError: string | null;
  onNotes: (d: NotesData) => void;
  rows: Note[]; // the notes tab's rows
  shown: RefObject<string[]> | null; // their ids as the table shows them; null: no table up
  onSettled: () => void;
}) {
  const { entries } = useContext(EntryIndex);
  const note = route.tab === "notes" ? notes?.notes.find((n) => n.id === e) : undefined;
  const item = route.tab === "inbox" ? notes?.inbox.find((x) => x.id === e) : undefined;
  const ownTab = route.tab === "notes" || route.tab === "inbox";
  return (
    <div className="relative">
      <CloseDetail back={back} forward={forward} onClick={() => patch({ e: null })} />
      {/* the notes and inbox tabs show their own note or item; a link in it opens the entry here */}
      {note ? (
        <NoteDetail
          key={note.id}
          n={note}
          entries={entries}
          onNotes={onNotes}
          // crit3 m10: a removed note leaves the rows: the pane moves on, no "no such note"
          // by the table's own order only while the table is up (else the ref is stale, DB-198)
          onRemoved={() =>
            patch({ e: neighbour(shown ? shown.current.map((id) => ({ id })) : rows, note.id) })
          }
        />
      ) : item ? (
        <ItemDetail key={item.id} it={item} onNotes={onNotes} />
      ) : ownTab && !entries.has(e) ? (
        // not loaded yet, or gone (a removed note): say so, not "no such entry"
        notes && <p className="p-4 text-sm">no such {route.tab === "notes" ? "note" : "item"}: {e}</p>
      ) : (
        <EntryDetail
          key={e}
          ledger={ledger}
          id={e}
          onSettled={onSettled}
          notes={notes}
          notesError={notesError}
          onNotes={onNotes}
          // the list of every entry that touched the file: all statuses, no other filter
          onFile={(file) => patch({ ...NO_FILTERS, tab: "list", file, whole: file, status: [], q: "" })}
        />
      )}
    </div>
  );
}
