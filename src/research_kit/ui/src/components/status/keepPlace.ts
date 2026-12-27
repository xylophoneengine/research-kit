// the scroll position stays when the page changes
import { parseRoute } from "@/lib/route";

// When the page gets another width (the detail pane opens or closes, its divider or the window is
// dragged) it may change between one column and two, and its text wraps anew. What one was
// looking at stays at its height: the clicked line, else the topmost line of the stages in view.
// Where it stood has to be known before the change, so it is noted at each scroll, size change
// and click. The observer runs before the page is painted: nothing jumps. A page that is not
// scrolled stays at its top, unless a line was clicked. After a change of the columns the entry
// that is open in the pane is in view, if the page has a line of it.
type Place = { el: Element; top: number };

const topOf = (el: Element): number => el.getBoundingClientRect().top;

const barEnd = (page: Element): number => page.querySelector("[data-bar]")?.getBoundingClientRect().bottom ?? 0;

// the entry that a link opens in the pane; other links only carry the open one along
const opens = (a: Element): string | null => {
  const to = parseRoute(a.getAttribute("href") ?? "");
  return to.tab === "overview" && !to.trace ? to.e : null;
};

function showOpen(page: Element, scroller: Element): void {
  const id = parseRoute(location.hash).e;
  if (!id) return;
  const lines = [...page.querySelectorAll("a[href^='#']")].filter(
    (a) => opens(a) === id && (a.checkVisibility?.() ?? true), // not in a closed fold; jsdom has none
  );
  const { top, bottom } = scroller.getBoundingClientRect();
  const inView = (a: Element): boolean =>
    topOf(a) >= (a.closest("[data-stages]") ? barEnd(page) : top) && a.getBoundingClientRect().bottom <= bottom;
  if (lines.some(inView)) return;
  const off = (a: Element): number => Math.abs(topOf(a) - (top + bottom) / 2);
  lines.sort((a, b) => off(a) - off(b))[0]?.scrollIntoView({ block: "center" });
}

export function keepPlace(page: HTMLDivElement): () => void {
  const scroller = page.parentElement;
  const grid = page.querySelector("[data-columns]");
  if (!scroller || !grid || typeof ResizeObserver === "undefined") return () => {}; // jsdom has none
  let width = 0;
  let columns = 0;
  let clicked: Place | undefined;
  let seen: Place | undefined;
  const note = (): void => {
    clicked = undefined;
    const bar = barEnd(page);
    const el =
      scroller.scrollTop > 0
        ? [...page.querySelectorAll("[data-stages] :is(h3,h4,dt,tr,li,p)")].find((x) => x.getBoundingClientRect().bottom > bar)
        : undefined;
    seen = el && { el, top: topOf(el) };
  };
  const click = (ev: Event): void => {
    const el = (ev.target as Element).closest("a[href^='#']");
    if (el && opens(el)) clicked = { el, top: topOf(el) };
  };
  const sized = new ResizeObserver(() => {
    // in two columns the strip does not move with the page: no line of it can be held there
    const now = getComputedStyle(grid).gridTemplateColumns.split(" ").length;
    const held = now > 1 && !clicked?.el.closest("[data-stages]") ? seen : (clicked ?? seen);
    if (width > 0 && page.clientWidth !== width && held?.el.isConnected) scroller.scrollTop += topOf(held.el) - held.top;
    if (width > 0 && now !== columns) showOpen(page, scroller);
    width = page.clientWidth;
    columns = now;
    note();
  });
  sized.observe(page);
  scroller.addEventListener("scroll", note, { passive: true });
  page.addEventListener("click", click, true);
  return () => {
    sized.disconnect();
    scroller.removeEventListener("scroll", note);
    page.removeEventListener("click", click, true);
  };
}
