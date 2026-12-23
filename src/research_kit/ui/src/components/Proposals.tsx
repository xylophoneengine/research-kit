// The proposals under a search field (T-554): one listbox for the header field and
// Ctrl/Cmd-K. The focus stays in the field (ARIA combobox); the keys are read there.
import { useEffect, useState, type KeyboardEvent, type ReactNode } from "react";
import { labelOf, shownLabel, shownStatus, type Entry } from "@/lib/ledger";
import type { useProposals } from "@/lib/search";
import { typeClasses } from "@/lib/typeColor";

// The marked row of the list `id`. `floor` -1: no row is marked until Down (the header,
// where Enter keeps its own meaning); 0: the first one is (the dialog). A new `text`
// drops the mark. `onKeyDown` answers true when it took the key. `more`: a last row below
// the entries (T-559, "Advanced search"), never marked by itself.
const MORE = "more"; // no entry id has this form

export function useMarked(
  id: string,
  found: ReturnType<typeof useProposals>,
  text: string,
  floor: -1 | 0,
  onOpen: (entry: string) => void,
  more?: { label: string; open: () => void },
) {
  const entries = found.groups.flatMap((g) => g.rows).map((e) => e.id);
  const rows = more ? [...entries, MORE] : entries;
  const [mark, setMark] = useState({ text, row: "" });
  const at = mark.text === text ? rows.indexOf(mark.row) : -1;
  const marked: string | undefined = at >= 0 ? rows[at] : floor === 0 ? entries[0] : undefined;
  const active = marked ? `${id}-${marked}` : undefined;
  const set = (row: string): void => setMark({ text, row });
  useEffect(() => {
    if (active) document.getElementById(active)?.scrollIntoView({ block: "nearest" });
  }, [active]);
  const onKeyDown = (ev: KeyboardEvent): boolean => {
    if (ev.nativeEvent.isComposing) return false;
    const step = ev.key === "ArrowDown" ? 1 : ev.key === "ArrowUp" ? -1 : 0;
    if (step < 0 && !marked) return false; // the caret's own key
    if (step) {
      const to = Math.min(Math.max(rows.indexOf(marked ?? "") + step, floor), rows.length - 1);
      set(rows[to] ?? "");
    } else if (ev.key === "Enter" && marked) {
      if (marked === MORE) more?.open();
      else onOpen(marked);
    } else return false;
    ev.preventDefault();
    return true;
  };
  return { id, marked, active, set, onOpen, onKeyDown, more };
}

export function Proposals({
  found,
  list,
  className,
}: {
  found: ReturnType<typeof useProposals>;
  list: ReturnType<typeof useMarked>;
  className?: string;
}) {
  const { groups, searching, error } = found;
  const line = (text: ReactNode): ReactNode => (
    <div role="status" className="px-2 py-1.5 text-xs text-muted-foreground">
      {text}
    </div>
  );
  return (
    // a press in the list keeps the focus in the field
    <div
      data-proposals
      className={className}
      onMouseDown={(ev) => ev.preventDefault()}
      onMouseLeave={() => list.set("")} // Enter must not open a row the mouse only passed
    >
      <div role="listbox" id={list.id} aria-label="proposals">
        {groups.map((g, i) => (
          <div key={g.heading} role="group" aria-labelledby={`${list.id}-g${i}`}>
            <div id={`${list.id}-g${i}`} className="px-2 pt-1.5 pb-0.5 text-xs text-muted-foreground">
              {g.heading}
            </div>
            {g.rows.map((e) => (
              <Row key={e.id} e={e} list={list} />
            ))}
          </div>
        ))}
        {searching && line("searching...")}
        {error && line(`search failed: ${error}`)}
        {!searching && !error && groups.length === 0 && line("no match")}
        {list.more && (
          <div
            role="option"
            id={`${list.id}-${MORE}`}
            data-advanced
            aria-selected={list.marked === MORE}
            className={`mt-1 cursor-default truncate border-t px-2 py-1.5 ${list.marked === MORE ? "rounded-md bg-muted" : ""}`}
            onMouseMove={() => list.marked === MORE || list.set(MORE)}
            onClick={list.more.open}
          >
            {list.more.label}
          </div>
        )}
      </div>
    </div>
  );
}

function Row({ e, list }: { e: Entry; list: ReturnType<typeof useMarked> }) {
  const marked = list.marked === e.id;
  return (
    <div
      role="option"
      id={`${list.id}-${e.id}`}
      data-id={e.id}
      aria-selected={marked}
      className={`flex cursor-default items-center gap-2 rounded-md px-2 py-1.5 ${marked ? "bg-muted" : ""}`}
      onMouseMove={() => marked || list.set(e.id)}
      onClick={() => list.onOpen(e.id)}
    >
      <span className={`font-mono whitespace-nowrap ${typeClasses(e.type).text}`}>{e.id}</span>
      {labelOf(e) && <span className="font-mono whitespace-nowrap text-muted-foreground">{labelOf(e)}</span>}
      {shownStatus(e) !== "done" && (
        <span className="text-xs whitespace-nowrap text-muted-foreground">{shownLabel(e)}</span>
      )}
      <span className="min-w-0 flex-1 truncate" title={e.title}>
        {e.title}
      </span>
      <span className="font-mono text-xs whitespace-nowrap text-muted-foreground">{e.stage}</span>
    </div>
  );
}
