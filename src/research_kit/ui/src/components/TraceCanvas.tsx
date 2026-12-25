// How one gets around in the trace's chart (T-815, T-823): the zoom, the moving, the keys, and the
// bar with their buttons. The chart itself is Trace.tsx's: here it is only `area`, the box that
// scrolls, whose one child is zoomed by the CSS property `zoom`, so the layout follows by itself.
import { useCallback, useContext, useEffect, useLayoutEffect, useState, type RefObject } from "react";
import { InOverlay } from "@/components/IdLink";
import { Button } from "@/components/ui/button";
import { CrosshairIcon, MinusIcon, PlusIcon, SquareSplitHorizontalIcon } from "lucide-react";

const ZOOM_KEY = "rk-ui-trace-zoom";
const ZOOMS = [30, 40, 50, 67, 80, 90, 100, 110, 125, 150, 175, 200]; // %, the steps of buttons and keys
const inRange = (z: number): number => Math.min(ZOOMS[ZOOMS.length - 1], Math.max(ZOOMS[0], z));
// a pinch stops between two steps: the next one is told from the number that is shown
const larger = (z: number): number => ZOOMS.find((s) => s > Math.round(z)) ?? z;
const smaller = (z: number): number => ZOOMS.findLast((s) => s < Math.round(z)) ?? z;

function loadZoom(): number {
  try {
    const z = Number(localStorage.getItem(ZOOM_KEY));
    return z === inRange(z) ? z : 100;
  } catch {
    return 100; // storage blocked
  }
}

function saveZoom(z: number): void {
  try {
    localStorage.setItem(ZOOM_KEY, String(z));
  } catch {
    // storage blocked: the zoom just does not persist
  }
}

const GROUND_KEY = "rk-ui-trace-ground";

// whether the ground of the chart shows its two sides (trace-ground.css), and the turning of it
export function useGround(): [boolean, () => void] {
  const [on, set] = useState(() => {
    try {
      return localStorage.getItem(GROUND_KEY) !== "off";
    } catch {
      return true; // storage blocked
    }
  });
  const turn = (): void => {
    set(!on);
    try {
      localStorage.setItem(GROUND_KEY, on ? "off" : "on");
    } catch {
      // storage blocked: it just does not persist
    }
  };
  return [on, turn];
}

// Where `el`, a part of the zoomed content of `area`, is in the window. Some embedded browsers
// give sizes as they were before the zoom. The content fills the area's width, so if its width
// fits only after times `z`, this is such a browser. Hence no padding and no width on either
function rectOf(el: Element, area: HTMLElement): { left: number; top: number; width: number; height: number } {
  const content = area.firstElementChild as HTMLElement;
  const z = Number(content.style.zoom);
  const w = content.getBoundingClientRect().width;
  const k = Math.abs(w * z - area.clientWidth) < Math.abs(w - area.clientWidth) ? z : 1;
  const r = el.getBoundingClientRect();
  return { left: r.left * k, top: r.top * k, width: r.width * k, height: r.height * k };
}

// a point of the window and where it lies on the nearest card, in widths and heights of that
// card: the room beside the chart does not grow with the zoom, the cards do
type Hold = { card: Element; x: number; y: number; fx: number; fy: number };
function holdAt(area: HTMLElement, x: number, y: number): Hold | null {
  let best: Hold | null = null;
  let least = Infinity;
  for (const card of area.querySelectorAll("[data-card]")) {
    const r = rectOf(card, area);
    if (!r.width || !r.height) continue; // not laid out
    const off = Math.hypot(
      Math.max(r.left - x, 0, x - r.left - r.width), Math.max(r.top - y, 0, y - r.top - r.height),
    );
    if (off >= least) continue;
    least = off;
    best = { card, x, y, fx: (x - r.left) / r.width, fy: (y - r.top) / r.height };
  }
  return best;
}

// the chart without the room around it: from the first column to the last, from the first card to
// the last one; `head`: the height of the row of headings, which lies over the top of the area
function span(area: HTMLElement): { left: number; width: number; top: number; height: number; head: number } {
  const all = (of: string): ReturnType<typeof rectOf>[] => [...area.querySelectorAll(of)].map((x) => rectOf(x, area));
  const columns = all("section");
  const cards = all("[data-cards] > *");
  const left = Math.min(...columns.map((r) => r.left));
  const top = Math.min(...cards.map((r) => r.top));
  return {
    left, width: Math.max(...columns.map((r) => r.left + r.width)) - left,
    top, height: Math.max(...cards.map((r) => r.top + r.height)) - top,
    head: all("section > :first-child")[0]?.height ?? 0,
  };
}

// the middle of what one sees of the chart: below the row of headings
function middle(area: HTMLElement): { x: number; y: number } {
  const r = area.getBoundingClientRect();
  return { x: r.left + area.clientWidth / 2, y: r.top + (span(area).head + area.clientHeight) / 2 };
}

// The room above and below the chart (T-823), as a part of the area's height: half would bring every
// card to the middle, but a low chart then hardly moves. It is a length inside the zoomed content;
// `--high` is the height of the area (useZoom), 1rem half the row of headings (Trace.tsx, HEAD)
const ROOM = 0.85;
export const roomAt = (z: number): string => `max(0px, var(--high, 0px) * ${(100 * ROOM) / z} - 1rem)`;

// How much a wheel event zooms: by e^(delta / per), no delta counts as more than `most`. A pinch
// comes in many small parts. A swipe on a trackpad comes in large ones and goes on by itself:
// a fifth of that, or one swipe would run from one end to the other. A mouse wheel cannot be told
// from it: its notch of 100 or more is about 6 %
const PINCH = { most: 20, per: 100 };
const WHEEL = { most: 30, per: 500 };

type Zoom = { z: number; step: (to: (z: number) => number) => void; fit: () => void };

// the zoom of the content of `area`, in %, by buttons, keys and wheel; `shown`: the chart is there
export function useZoom(area: RefObject<HTMLDivElement | null>, shown: boolean): Zoom {
  // `hold`: what stays where it is; "fit": the chart comes to the middle
  const [view, set] = useState<{ z: number; hold: Hold | "fit" | null }>(() => ({ z: loadZoom(), hold: null }));
  const { z } = view;
  // what the user chose is kept for the next trace; "fit" belongs to the chart it was made for
  useEffect(() => {
    if (view.hold !== "fit") saveZoom(view.z);
  }, [view]);
  // not as state: it must stand before the chart's first look at its origin, which is an effect too
  useLayoutEffect(() => {
    const el = area.current;
    if (!el) return;
    let high = 0;
    const measure = (): void => {
      const by = high && el.clientHeight - high; // 0 at first
      high = el.clientHeight;
      el.style.setProperty("--high", `${high}px`);
      el.scrollTop += by * (ROOM - 0.5); // what is in the middle stays there
    };
    measure();
    if (!("ResizeObserver" in window)) return; // jsdom
    const seen = new ResizeObserver(measure);
    seen.observe(el);
    return () => seen.disconnect();
  }, [area, shown]);
  // before the browser paints, else the chart would jump; `view` is new with each use, so a
  // second "fit" at the same zoom brings the chart back to the middle
  useLayoutEffect(() => {
    const el = area.current;
    const { hold } = view;
    if (!el || !hold) return;
    if (hold === "fit") {
      const s = span(el);
      const to = middle(el);
      el.scrollLeft += s.left + s.width / 2 - to.x;
      el.scrollTop += s.top + s.height / 2 - to.y;
      return;
    }
    const r = rectOf(hold.card, el);
    el.scrollLeft += r.left + hold.fx * r.width - hold.x;
    el.scrollTop += r.top + hold.fy * r.height - hold.y;
  }, [area, view]);

  const step = useCallback((to: (z: number) => number): void => {
    const el = area.current;
    if (!el) return;
    const { x, y } = middle(el);
    const hold = holdAt(el, x, y);
    set((v) => ({ z: inRange(to(v.z)), hold }));
  }, [area]);

  const fit = (): void => {
    const el = area.current;
    if (!el) return;
    const s = span(el);
    const by = Math.min(el.clientWidth / s.width, el.clientHeight / (s.head + s.height));
    // a commit without entries has no chart, a window not laid out no size
    if (by > 0 && Number.isFinite(by)) set({ z: inRange(Math.min(100, Math.floor(z * by))), hold: "fit" });
  };

  // not by onWheel: React's listener is passive, and the browser would zoom the whole page
  useEffect(() => {
    const el = area.current;
    if (!el) return;
    const onWheel = (ev: WheelEvent): void => {
      const pinch = ev.ctrlKey || ev.metaKey;
      // Shift and a sideways swipe: the browser scrolls sideways by itself
      if (!pinch && (ev.shiftKey || Math.abs(ev.deltaX) >= Math.abs(ev.deltaY))) return;
      ev.preventDefault();
      const { most, per } = pinch ? PINCH : WHEEL;
      const by = Math.min(most, Math.max(-most, ev.deltaMode === ev.DOM_DELTA_LINE ? ev.deltaY * 16 : ev.deltaY));
      const hold = holdAt(el, ev.clientX, ev.clientY);
      set((v) => ({ z: inRange(v.z * Math.exp(-by / per)), hold }));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [area, shown]);
  return { z, step, fit };
}

const SHAKE = 4; // px that a pressed mouse may move and still click

// The mouse moves the chart: press, also on a card, and drag. Touch and pen scroll as the browser
// does. What a drag must keep from happening: the click at its end, the browser's own dragging of
// a link, and Esc closing the layer
export function useDrag(area: RefObject<HTMLDivElement | null>, shown: boolean): void {
  useEffect(() => {
    const el = area.current;
    if (!el) return;
    let at: { id: number; x: number; y: number } | null = null; // where the pressed mouse was last
    let moving = false; // it has gone far enough
    let noClick = false; // from there until the button is let go

    const stop = (): void => {
      const id = moving ? at?.id : undefined;
      at = null;
      moving = false;
      delete el.dataset.moving;
      if (id !== undefined && el.hasPointerCapture?.(id)) el.releasePointerCapture(id);
    };
    const onDown = (ev: PointerEvent): void => {
      stop();
      noClick = false;
      if (ev.pointerType !== "mouse" || ev.button !== 0 || ev.ctrlKey) return; // Ctrl: a Mac's menu
      const r = el.getBoundingClientRect();
      // on a scroll bar, which lies outside of the client's size
      if (ev.target === el && (ev.clientX - r.left >= el.clientWidth || ev.clientY - r.top >= el.clientHeight)) return;
      at = { id: ev.pointerId, x: ev.clientX, y: ev.clientY };
    };
    const onMove = (ev: PointerEvent): void => {
      if (ev.pointerType !== "mouse") return;
      if (!(ev.buttons & 1)) { // let go where nobody told us
        stop();
        noClick = false;
        return;
      }
      if (!at || ev.pointerId !== at.id) return;
      if (!moving) {
        if (Math.hypot(ev.clientX - at.x, ev.clientY - at.y) < SHAKE) return;
        moving = noClick = true;
        el.dataset.moving = ""; // the closed hand
        el.setPointerCapture?.(ev.pointerId); // its events come also from outside the window
      }
      // step by step, not from where it began: the wheel may zoom meanwhile
      el.scrollLeft -= ev.clientX - at.x;
      el.scrollTop -= ev.clientY - at.y;
      at = { id: at.id, x: ev.clientX, y: ev.clientY };
    };
    const onUp = (ev: PointerEvent): void => {
      if (ev.pointerType !== "mouse") return;
      stop();
      setTimeout(() => { noClick = false; }); // the click comes right after this event, if at all
    };
    const onCancel = (): void => {
      stop();
      noClick = false; // no click follows
    };
    const onClick = (ev: MouseEvent): void => {
      if (!noClick) return;
      noClick = false;
      ev.preventDefault();
      ev.stopPropagation();
    };
    const onKey = (ev: KeyboardEvent): void => {
      if (ev.key !== "Escape" || !moving) return;
      stop();
      ev.preventDefault();
      ev.stopPropagation();
    };
    const onDragStart = (ev: DragEvent): void => ev.preventDefault();

    // all end with `gone`. On the window, as the pointer may leave the chart; click and Esc on
    // their way down, before a card and before the layer, which listens on the document
    const gone = new AbortController();
    const { signal } = gone;
    el.addEventListener("pointerdown", onDown, { signal });
    el.addEventListener("dragstart", onDragStart, { signal });
    el.addEventListener("lostpointercapture", stop, { signal });
    window.addEventListener("pointermove", onMove, { signal });
    window.addEventListener("pointerup", onUp, { signal });
    window.addEventListener("pointercancel", onCancel, { signal });
    window.addEventListener("click", onClick, { signal, capture: true });
    window.addEventListener("keydown", onKey, { signal, capture: true });
    return () => {
      stop();
      gone.abort();
    };
  }, [area, shown]);
}

// the origin's box (of a commit: its first entry's) to the middle, with the focus: the keyboard
// goes on from there
export function toOrigin(area: HTMLElement | null): void {
  const box = area?.querySelector<HTMLElement>("[data-middle]");
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  box?.focus({ preventScroll: true });
  box?.scrollIntoView?.({ block: "center", inline: "center", behavior: still ? "auto" : "smooth" });
}

// the chart's keys: + - 0 for the zoom, o for the origin; not in a text field
export function useKeys(area: RefObject<HTMLDivElement | null>, step: Zoom["step"]): void {
  const over = useContext(InOverlay);
  useEffect(() => {
    const keys = new Map([
      ["+", () => step(larger)], ["-", () => step(smaller)], ["0", () => step(() => 100)],
      ["o", () => toOrigin(area.current)],
    ]);
    const onKey = (ev: KeyboardEvent): void => {
      const act = keys.get(ev.key);
      if (!act || ev.defaultPrevented || ev.ctrlKey || ev.metaKey || ev.altKey) return;
      if (document.activeElement?.closest("input,textarea,select,[contenteditable]")) return;
      // a layer or a menu over the page has the keys
      if (!over && document.querySelector('[role="dialog"], [role="menu"]')) return;
      ev.preventDefault();
      act();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [area, over, step]);
}

// to the origin, the ground, smaller, the number, larger, fit. A step at the end is not `disabled`:
// the button would lose the focus, and the arrow keys would then move the list under the layer
export function ZoomBar({ zoom: { z, step, fit }, ground: [ground, turn], onOrigin }: {
  zoom: Zoom;
  ground: ReturnType<typeof useGround>;
  onOrigin: () => void;
}) {
  const shown = Math.round(z);
  return (
    <div role="group" aria-label="view of the chart" className="relative ml-auto flex shrink-0 items-center gap-1">
      <Button
        variant="outline" size="icon-xs" aria-label="to the origin of this trace" title="to the origin of this trace (o); drag the chart to move it"
        onClick={onOrigin}
      >
        <CrosshairIcon />
      </Button>
      <Button
        variant="outline" size="icon-xs" aria-label="pattern behind the two sides" aria-pressed={ground}
        title={`${ground ? "hide" : "show"} the pattern behind the two sides: lines before the origin, dots after it`}
        className="mr-2 aria-pressed:bg-input dark:aria-pressed:bg-input" onClick={turn}
      >
        <SquareSplitHorizontalIcon />
      </Button>
      <Button
        variant="outline" size="icon-xs" aria-label="zoom out" title="zoom out (-, wheel)"
        aria-disabled={shown <= ZOOMS[0]} className="aria-disabled:opacity-50" onClick={() => step(smaller)}
      >
        <MinusIcon />
      </Button>
      <Button
        variant="outline" size="xs" aria-label={`zoom ${shown} %: back to 100 %`} title="back to 100 % (0)"
        className="w-14" onClick={() => step(() => 100)}
      >
        {shown} %
      </Button>
      <Button
        variant="outline" size="icon-xs" aria-label="zoom in" title="zoom in (+, wheel)"
        aria-disabled={shown >= ZOOMS[ZOOMS.length - 1]} className="aria-disabled:opacity-50" onClick={() => step(larger)}
      >
        <PlusIcon />
      </Button>
      <Button variant="outline" size="xs" title="fit the whole chart in the window, at most 100 %" onClick={fit}>
        fit
      </Button>
      <span aria-live="polite" className="sr-only">zoom {shown} %</span>
    </div>
  );
}
