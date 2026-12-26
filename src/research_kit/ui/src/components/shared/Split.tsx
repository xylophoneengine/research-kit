import { useRef, useState } from "react";
import { useStored } from "@/lib/stored";

const KEY = "rk-ui-split";
const KEY_V = "rk-ui-split-v"; // the stacked layout keeps its own size
const DEFAULT = 55;
const MIN = 25;
const MAX = 75;

const read = (v: unknown): number => (typeof v === "number" && v >= MIN && v <= MAX ? v : DEFAULT);

// Left pane | draggable handle | right pane; with `vertical`: top pane over bottom
// pane (`left` = top, `right` = bottom). Pointer events, no library. When the orientation
// changes, the left side starts afresh and the right one stays: a typed draft in it (T-546).
// `right` null: no pane, no divider, left takes the full area
export function Split({
  left,
  right,
  vertical = false,
}: {
  left: React.ReactNode;
  right: React.ReactNode;
  vertical?: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const key: string = vertical ? KEY_V : KEY;
  const across = useStored(KEY, read);
  const down = useStored(KEY_V, read);
  const [pct, setPct] = vertical ? down : across;
  const [drag, setDrag] = useState(false);

  const move = (ev: React.PointerEvent): void => {
    const r = box.current?.getBoundingClientRect();
    const size = vertical ? r?.height : r?.width;
    if (!r || !size) return;
    const at = vertical ? ev.clientY - r.top : ev.clientX - r.left;
    setPct(Math.min(MAX, Math.max(MIN, (at / size) * 100)));
  };

  // same tree with and without `right`: the left side must not remount (it holds view state)
  const solo: boolean = right == null;
  const first = solo ? "100%" : `${pct}%`;
  return (
    <div
      ref={box}
      data-split={vertical ? "vertical" : "horizontal"}
      className={"flex min-h-0 flex-1 " + (vertical ? "flex-col " : "") + (drag ? "select-none" : "")}
    >
      <div
        key={key}
        className="min-h-0 min-w-0 overflow-auto"
        style={vertical ? { height: first } : { width: first }}
      >
        {left}
      </div>
      {!solo && (
      <div
        role="separator"
        aria-orientation={vertical ? "horizontal" : "vertical"}
        title="drag to resize, double-click to reset"
        className={
          "shrink-0 touch-none transition-colors hover:bg-primary/30 " +
          (vertical ? "h-1.5 cursor-row-resize border-t " : "w-1.5 cursor-col-resize border-l ") +
          (drag ? "bg-primary/40" : "")
        }
        onPointerDown={(ev) => {
          ev.currentTarget.setPointerCapture(ev.pointerId);
          setDrag(true);
        }}
        onPointerMove={(ev) => drag && move(ev)}
        onPointerUp={(ev) => {
          ev.currentTarget.releasePointerCapture(ev.pointerId);
          setDrag(false);
        }}
        onDoubleClick={() => setPct(DEFAULT)}
      />
      )}
      {!solo && <div className="min-h-0 min-w-0 flex-1 overflow-auto">{right}</div>}
    </div>
  );
}
