// @vitest-environment jsdom
// The overview (T-522) in the whole app on the fake server: what a user who comes back sees,
// what a click opens, and when the page tells the server that it is open.
import { act, cleanup, fireEvent, render, within, type RenderResult } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import App from "@/App";
import { QUIET_MS } from "@/components/status/Thread";
import { VISIT_MS } from "@/components/status/Overview";
import {
  block, chapter, entry, item, newServer, row, story, stubFetch, thread, work, type FakeServer,
} from "@/lib/fakeServer";
import { parseRoute } from "@/lib/route";
import type { Step, Strip } from "@/lib/overview";
import { POLL_MS } from "@/useLedger";

const hidden = (v: boolean): void => {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (v ? "hidden" : "visible") });
};
const settle = (): Promise<void> => act(async () => {
  await vi.advanceTimersByTimeAsync(0);
});
const advance = (ms: number): Promise<void> => act(async () => {
  await vi.advanceTimersByTimeAsync(ms);
});
const show = (v: boolean): Promise<void> => {
  hidden(!v);
  return act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(0);
  });
};
const click = (el: Element): Promise<void> => act(async () => {
  fireEvent.click(el);
  await vi.advanceTimersByTimeAsync(0);
});

let server: FakeServer;
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-22T17:00:00+01:00") });
  Element.prototype.scrollIntoView = (): void => {};
  localStorage.clear();
  location.hash = "";
  hidden(false);
  server = newServer([
    entry("S-10", { type: "stage", title: "08-software-tools", status: "done" }),
    entry("S-11", { type: "stage", title: "09-software-recall", status: "open", shown: "running" }),
    entry("D-1", { type: "decision", status: "done", owner: "user" }),
    entry("D-2", { type: "decision", status: "superseded", owner: "user" }),
    entry("T-1"), entry("T-2"), entry("E-1", { type: "event" }),
  ]);
  stubFetch(server);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete (document as { visibilityState?: unknown }).visibilityState;
});

const open = async (hash = ""): Promise<RenderResult> => {
  location.hash = hash;
  const v = render(<App />);
  await settle();
  return v;
};
const strip = (o: Partial<Strip>): Strip => {
  const counts: Record<string, number> = {}; // as the kit counts, unless a test says that some were cut
  for (const x of o.items ?? []) counts[x.kind] = (counts[x.kind] ?? 0) + 1;
  return { ...story().strip, counts, ...o };
};
const text = (v: RenderResult, sel: string): string => v.container.querySelector(sel)?.textContent ?? "";
const STORED = "rk-ui-overview-stages";
// stages are folded at first: this opens them, as the page remembers them
const unfolded = (...open: string[]): void => localStorage.setItem(STORED, JSON.stringify({ newest: true, open }));
// the same with the outside-a-stage section shown, as its bar button leaves it (hidden at
// first); merges with what a describe's beforeEach has already stored
const withOutside = (...open: string[]): void => {
  const cur = JSON.parse(localStorage.getItem(STORED) ?? "{}") as {
    newest?: boolean; open?: string[]; planned?: boolean;
  };
  localStorage.setItem(STORED, JSON.stringify({
    newest: cur.newest ?? true,
    open: [...(cur.open ?? []), ...open],
    planned: cur.planned ?? true,
    outside: true,
  }));
};
const rows = (v: RenderResult): Element[] => [...v.container.querySelectorAll("[data-items] tbody tr:not([data-group])")];
const cells = (tr: Element): (string | null)[] => [...tr.children].map((td) => td.textContent);
// a line of a stage by its name on the left ("Why", "Turns")
const line = (v: RenderResult, sid: string, name: string): HTMLElement =>
  within(v.container.querySelector(`[data-chapter="${sid}"]`) as HTMLElement).getByText(name, { selector: "dt" })
    .nextElementSibling as HTMLElement;
const links = (el: Element): (string | null)[] => [...el.querySelectorAll("a")].map((a) => a.textContent);
const posts = (): number => server.calls["/api/visit"] ?? 0;
const stories = (): string[] => server.log.filter((p) => p.startsWith("/api/story"));

describe("one column or two (T-688)", () => {
  // jsdom has no layout: the test says where a line stands, how wide the page is and its columns
  test("another width leaves the clicked line, else the topmost one in view, at its height", async () => {
    let resized = (): void => {};
    vi.stubGlobal("ResizeObserver", class {
      cb: () => void;
      constructor(cb: () => void) {
        this.cb = cb;
      }
      observe(el: Element): void {
        if (el.hasAttribute("data-overview")) resized = this.cb;
      }
      unobserve(): void {}
      disconnect(): void {}
    });
    server.story = story({ stages: [block("S-10"), block("S-11")] });
    const v = await open();
    const get = (sel: string): HTMLElement => v.container.querySelector<HTMLElement>(sel) ?? expect.fail(sel);
    const scroller = get("[data-overview]").parentElement as HTMLElement;
    let shift = 0; // how far the strip above pushes the stages down
    const at = (el: Element, y: number, more = 0): void => { // `more`: the text above it wraps too
      el.getBoundingClientRect = () => new DOMRect(0, y + shift + (shift && more) - scroller.scrollTop, 100, 20);
    };
    scroller.getBoundingClientRect = () => new DOMRect(0, 0, 100, 1000);
    at(get('[data-chapter="S-11"] h3'), 950);
    at(get('[data-chapter="S-10"] h3'), 1400);
    const link = get('[data-chapter="S-10"] a');
    at(link, 1450, 50);
    const shown: Element[] = [];
    Element.prototype.scrollIntoView = function (this: Element): void {
      shown.push(this);
    };
    const layout = (columns: number, width = columns * 1000): void => {
      Object.defineProperty(get("[data-overview]"), "clientWidth", { configurable: true, value: width });
      get("[data-columns]").style.gridTemplateColumns = Array(columns).fill("1px").join(" ");
      shift = columns === 1 ? 1800 - width : 0; // a wider strip is lower
      resized();
    };
    const scroll = (y: number): void => {
      scroller.scrollTop = y;
      fireEvent.scroll(scroller);
    };
    layout(2);
    expect(scroller.scrollTop).toBe(0);
    layout(1); // not scrolled, nothing clicked: the page stays at its top
    expect(scroller.scrollTop).toBe(0);
    layout(2);
    scroll(900);
    layout(1); // the pane opened by the keyboard, say
    expect(scroller.scrollTop).toBe(1700);
    layout(1, 1100); // the divider: still one column
    expect(scroller.scrollTop).toBe(1600);
    layout(1, 1100); // the page got longer or shorter only
    expect(scroller.scrollTop).toBe(1600);
    layout(2);
    expect(scroller.scrollTop).toBe(900);
    await click(get("[data-columns]")); // no link: the topmost line counts
    layout(1);
    expect(scroller.scrollTop).toBe(1700);
    layout(2);
    scroll(600);
    await click(link); // it opens in the pane
    layout(1);
    expect(scroller.scrollTop).toBe(1450);
    expect(shown).toEqual([]); // it stayed in view
    scroll(9000); // read on far away from it, then the divider is dragged
    layout(1, 1100);
    expect(shown).toEqual([]); // the same columns: nothing moves
    link.checkVisibility = () => false; // in a closed fold
    layout(2);
    expect(shown).toEqual([]);
    link.checkVisibility = () => true;
    layout(1);
    expect(shown).toEqual([link]);
  });
});

describe("the strip", () => {
  test("an empty address opens it: what we were on, what happened, the next step, what waits", async () => {
    server.story = story({
      strip: strip({
        on: { id: "E-1", title: "closing the gaps in the trail", stage: "S-11", ts: "2026-12-21T18:00:00+01:00" },
        next: "approve the spec",
        items: [
          item("decision", "D-1", { what: "decided", ts: "2026-12-21T19:00:00+01:00" }),
          item("done", "T-1", { what: "finished", stage: "S-11" }),
          item("other", "T-2", { what: "started", shown: false }),
        ],
        items_total: 3,
        needs: [{ id: "T-2", title: "read nine texts", stage: "S-11", why: "task for you, open" }],
      }),
    });
    const v = await open();
    expect(v.getByRole("tab", { name: "status" }).getAttribute("aria-selected")).toBe("true");
    expect(v.getByRole("heading", { name: /Since your last visit/ }).textContent).toContain("2026-12-21 18:40");
    const s = text(v, "[data-strip]");
    for (const want of ["closing the gaps in the trail", "approve the spec", "read nine texts", "task for you, open",
      "2026-12-21 19:00", "decided", "title D-1", "finished", "title T-1"]) expect(s, want).toContain(want);
    expect(s).not.toContain("title T-2"); // what only started is not in the default view
    // a click on an id opens its pane beside the overview
    await click(within(rows(v)[1] as HTMLElement).getByRole("link", { name: "T-1" }));
    await act(async () => {
      window.dispatchEvent(new Event("hashchange"));
    });
    expect(location.hash).toBe("#/overview?e=T-1");
    expect(v.getByRole("button", { name: "close detail" })).toBeTruthy();
    expect(v.container.querySelector("[data-strip]")).toBeTruthy();
  });

  test("what arrived after the visit keeps its own date and says so; a release stands where it was marked", async () => {
    server.story = story({
      strip: strip({
        since: "2026-12-21T13:49:00+01:00",
        items: [
          item("decision", "D-1", { what: "decided, arrived since", ts: "2026-12-20T09:30:00+01:00" }),
          item("release", "D-2", { what: "released 0.3.4", ts: "2026-12-21T16:14:00+01:00" }),
        ],
        items_total: 2,
      }),
    });
    const v = await open();
    expect(rows(v).map(cells)).toEqual([ // no stage in any row: no column for it
      ["D-2", "title D-2", "released 0.3.4", "2026-12-21 16:14"],
      ["D-1", "title D-1", "decided, arrived since", "2026-12-20 09:30"],
    ]);
    expect(v.getByRole("button", { name: /^releases/ }).textContent).toBe("releases 1");
  });

  test("a visit dated ahead of the clock says so instead of a date to come", async () => {
    server.story = story({ strip: strip({ since: "2027-12-22T17:00:00+01:00", items: [item("decision", "D-1")], items_total: 1 }) });
    const v = await open();
    const head = v.getByRole("heading", { name: /Since your last visit/ }).textContent;
    expect(head).toContain("dated ahead of this computer's clock");
    expect(head).not.toContain("2027");
    expect(rows(v).length).toBe(1);
  });

  test("deferred questions are counted and lead to the list of all that is the user's; `nothing` only without any", async () => {
    server.story = story({ strip: strip({ put_off: 1 }) });
    const v = await open();
    expect(text(v, "[data-strip]")).toContain("1 deferred question");
    expect(text(v, "[data-strip]")).not.toContain("nothing waits for you");
    cleanup();
    server.story = story({ strip: strip({ put_off: 12, needs: [{ id: "T-2", title: "read", stage: "", why: "task for you, open" }] }) });
    const w = await open();
    const link = w.getByRole("link", { name: "and 12 deferred questions" });
    const r = parseRoute(link.getAttribute("href") ?? "");
    expect([r.tab, r.type, r.owner, r.status]).toEqual(["list", [], ["user"], null]); // every type; null: what is open
  });

  test("no earlier visit, nothing written down, nothing happened: it says so", async () => {
    server.story = story({ strip: strip({ known: false, since: "2026-12-15T00:00:00+01:00" }) });
    const v = await open();
    const s = text(v, "[data-strip]");
    expect(s).toContain("The last seven days");
    expect(s).toContain("no earlier visit is known");
    expect(s).not.toContain("Since your last visit");
    expect(s).toContain("no task or debt is in work");
    expect(s).toContain("no task is open");
    expect(s).toContain("nothing waits for you");
    expect(s).toContain("nothing");
  });

  // a block of the strip by its name: its table's rows as texts, and the element itself
  const part = (v: RenderResult, name: string): { el: HTMLElement; of: (string | null)[][] } => {
    const el = within(v.container.querySelector("[data-strip]") as HTMLElement).getByText(name, { selector: "dt" })
      .nextElementSibling as HTMLElement;
    return { el, of: [...el.querySelectorAll("tbody tr")].map(cells) };
  };
  const step = (id: string, status: string): Step => (
    { id, title: `title ${id}`, status, stage: "S-11", ts: "2026-12-22T09:40:00+01:00" }
  );

  test("what is in work and what comes next: id as a link, title, time, and a way to the ones left out", async () => {
    server.story = story({
      strip: strip({
        work: { items: [step("T-1", "running")], total: 5 },
        coming: { items: [step("T-2", "staged"), step("E-1", "open")], total: 2 },
      }),
    });
    const v = await open();
    const on = part(v, "You were on");
    expect(on.of).toEqual([["T-1", "title T-1", "2026-12-22 09:40"]]);
    expect(links(on.el)).toEqual(["T-1", "+4 more"]);
    const r = parseRoute(within(on.el).getByRole("link", { name: "+4 more" }).getAttribute("href") ?? "");
    expect([r.tab, r.status, r.type]).toEqual(["list", ["running"], ["task", "debt"]]);
    expect(on.el.textContent).not.toContain("last finished");
    const next = part(v, "Next");
    expect(next.of).toEqual([
      ["T-2", "title T-2", "staged","2026-12-22 09:40"], ["E-1", "title E-1", "", "2026-12-22 09:40"],
    ]);
    expect(links(next.el)).toEqual(["T-2", "E-1"]);
  });

  test("of what comes next the first three; `show more` has exactly the others", async () => {
    const all = ["T-1", "T-2", "E-1", "D-1", "D-2"];
    server.story = story({ strip: strip({ coming: { items: all.map((id) => step(id, "open")), total: all.length } }) });
    const v = await open();
    const ids = (): (string | null)[] => part(v, "Next").of.map((r) => r[0]);
    expect(ids()).toEqual(all.slice(0, 3));
    await click(within(part(v, "Next").el).getByRole("button", { name: "show 2 more" }));
    expect(ids()).toEqual(all);
  });

  test("nothing runs: what was finished last, and the line says so", async () => {
    server.story = story({ strip: strip({ work: { items: [step("T-1", "done")], total: 1 } }) });
    const on = part(await open(), "You were on");
    expect(on.of.length).toBe(1);
    expect(on.el.textContent).toContain("last finished");
  });

  test("an agent's note stands with its time above what the ledger says by itself", async () => {
    server.story = story({
      strip: strip({
        on: { id: "E-1", title: "stopped here", stage: "", ts: "2026-12-21T18:00:00+01:00" }, next: "ask first",
        work: { items: [step("T-1", "running")], total: 1 }, coming: { items: [step("T-2", "open")], total: 1 },
      }),
    });
    const v = await open();
    expect(part(v, "You were on").el.textContent).toMatch(/stopped here.*2026-12-21 18:00.*title T-1/);
    expect(part(v, "Next").el.textContent).toMatch(/ask first.*title T-2/);
  });

  test("beside an agent's note no line says that there is nothing", async () => {
    server.story = story({
      strip: strip({ on: { id: "E-1", title: "stopped here", stage: "", ts: "2026-12-21T18:00:00+01:00" }, next: "ask first" }),
    });
    const v = await open();
    expect(part(v, "You were on").el.textContent).toBe("stopped here E-1, 2026-12-21 18:00");
    expect(part(v, "Next").el.textContent).toBe("ask first");
  });

  test("the filter stands in the strip's box, right before the list it filters", async () => {
    server.story = story({ strip: strip({ items: [item("decision", "D-1")], items_total: 1 }), stages: [block("S-10")] });
    const v = await open();
    const filter = v.getByRole("group", { name: "Show in this list:" });
    expect(filter.closest("[data-strip]")).toBeTruthy();
    expect(filter.nextElementSibling).toBe(v.container.querySelector("[data-items]"));
    // the stages follow outside the box, under a heading of their own
    const head = v.getByRole("heading", { name: "Stages" });
    expect(head.closest("[data-strip]")).toBeNull();
    expect(head.classList.contains("sr-only")).toBe(false);
  });

  test("a row: the id and what happened to it are links, the title is plain text", async () => {
    server.story = story({
      strip: strip({
        items: [item("decision", "D-2", { title: "as D-1 says", what: "replaced by D-1", stage: "S-11" })],
        items_total: 1,
        needs: [{ id: "T-2", title: "read T-1", stage: "", why: "task for you, open" }],
      }),
    });
    const v = await open();
    const [tr] = rows(v);
    expect(cells(tr)).toEqual(["D-2", "as D-1 says", "replaced by D-1", "S-11", "2026-12-22 09:40"]);
    expect([...tr.children].map(links)).toEqual([["D-2"], [], ["D-1"], ["S-11"], []]);
    const need = v.getByText("read T-1").closest("tr") as Element;
    expect(cells(need)).toEqual(["T-2", "read T-1", "task for you, open"]);
    expect(links(need)).toEqual(["T-2"]);
  });

  test("`what happened` names each kind, and the time is chosen and remembered", async () => {
    server.story = story({
      strip: strip({
        items: [item("done", "T-1"), item("decision", "D-1"), item("decision", "D-2")], items_total: 3,
      }),
    });
    const v = await open();
    const heads = (): (string | null)[] =>
      [...v.container.querySelectorAll("[data-items] tr[data-group]")].map((t) => t.textContent);
    expect(heads()).toEqual(["decisions", "finished work"]);
    const since = (name: string): HTMLElement => v.getByRole("button", { name });
    expect(since("since my last visit").getAttribute("aria-pressed")).toBe("true");
    await click(since("two days"));
    const asked = Object.keys(server.calls)
      .map((c) => new URLSearchParams(c.split("?")[1]).get("visit"))
      .map((t) => (t ? new Date(t).getTime() : 0));
    expect(asked).toContain(new Date(2026, 11, 20).getTime()); // two days before 2026-12-22, from that day's start
    expect(text(v, "[data-strip] h2")).toContain("The last two days");
    // the form it had before: a user's choice survives an update
    expect(localStorage.getItem("rk-ui-overview-since")).toBe('"2"');
    cleanup();
    const again = await open();
    expect(again.getByRole("button", { name: "two days" }).getAttribute("aria-pressed")).toBe("true");
    expect(again.getByRole("heading", { name: /The last two days/ })).toBeTruthy();
  });

  test("a click closes the preview card", async () => {
    server.story = story({ strip: strip({ items: [item("decision", "D-1")], items_total: 1 }) });
    const v = await open();
    const link = within(rows(v)[0] as HTMLElement).getByRole("link", { name: "D-1" });
    const card = (): Element | null => document.querySelector('[data-slot="hover-card-content"]');
    fireEvent.pointerEnter(link, { pointerType: "mouse" });
    fireEvent.focus(link);
    await advance(400);
    expect(card()).toBeTruthy();
    fireEvent.pointerDown(link, { pointerType: "mouse" });
    await click(link);
    await advance(1000);
    expect(card()).toBeNull();
  });

  test("the list of one file says where it comes from, as far as that is known", async () => {
    server.origins = { "src/a.py": { made: "T-1", because: "D-1", checked: "T-2" }, "b.md": { made: "T-1" } };
    const v = await open("#/list?status=all&file=src%2Fa.py&whole=1");
    const line = v.container.querySelector("[data-origin]") as HTMLElement;
    expect(line.textContent).toBe("made by T-1, because of D-1, checked in T-2");
    expect(links(line)).toEqual(["T-1", "D-1", "T-2"]);
    cleanup();
    const w = await open("#/list?status=all&file=b.md&whole=1");
    expect(w.container.querySelector("[data-origin]")?.textContent).toBe("made by T-1");
    cleanup();
    const x = await open("#/list?status=all&file=a.py"); // a part of a path: no one file
    expect(x.container.querySelector("[data-origin]")).toBeNull();
  });

  // what a layout engine would show is not seen here: the parts that the narrow layout stands on
  test("beside an open pane: the layout follows the overview's own width, with one set of cells", async () => {
    server.story = story({
      strip: strip({
        items: [
          item("release", "D-2", { what: "released 0.3.8", stage: "S-10" }), item("decision", "D-1", { what: "decided" }),
        ],
        items_total: 2,
      }),
    });
    const v = await open();
    expect(v.container.querySelector("[data-strip]")?.closest(".\\@container")).toBeTruthy();
    // each text stands there once, and a table laid out as blocks is still one for a screen reader
    expect(v.getAllByText("2026-12-22 09:40").length).toBe(2); // one per row
    const table = v.container.querySelector("[data-items] table") as HTMLElement;
    expect(table.getAttribute("role")).toBe("table");
    expect([...table.querySelectorAll("tr:not([data-group])")].map((r) => [r.getAttribute("role"), r.children.length])).toEqual([
      ["row", 5], ["row", 5], ["row", 5],
    ]);
    expect([...table.querySelectorAll("td")].every((c) => c.getAttribute("role") === "cell")).toBe(true);
    // the one line under a title has a dot between two things, none for the stage that is missing
    const dots = rows(v).map((r) => [...r.children].map((c) => c.hasAttribute("data-dot")));
    expect(dots).toEqual([[false, false, false, true, true], [false, false, false, false, true]]);
    // a row is lines that wrap, its cells parts of them; as a table the side cells shrink to a letter's width
    const has = (el: Element, ...names: string[]): void =>
      names.forEach((n) => expect([...el.classList], `${el.tagName} ${n}`).toContain(`@max-2xl:${n}`));
    has(table, "block");
    has(table.querySelector("tbody") as Element, "block");
    for (const r of rows(v)) {
      has(r, "flex", "flex-wrap", "pl-17", "pr-3");
      has(r.children[0], "-ml-17", "w-17");
      expect(r.children[1].classList.contains("w-full")).toBe(true); // the title fills its line, the rest goes below
      for (const side of [...r.children].slice(2)) has(side.firstElementChild as Element, "inline");
    }
  });

  test("no block has a column for its name: in the strip and above a list it is a head line, else beside the text", async () => {
    unfolded("S-10");
    server.story = story({
      strip: strip({ items: [item("decision", "D-1")], items_total: 1, next: "approve the spec" }),
      stages: [block("S-10", { chapter: chapter({ why: "It broke.", turns: [{ id: "D-2", title: "a turn", how: "" }], open: 2 }) })],
    });
    const v = await open();
    const oneLine = [...v.container.querySelectorAll("dt")].map((x) => [x.textContent, x.classList.contains("inline")]);
    expect(oneLine).toEqual([
      ["Needs you", false], ["You were on", false], ["What happened", false], ["Next", false], // each its own bar (D-702)
      ["Why", false], ["Turns", false], ["Now", true],
    ]);
    expect(v.container.querySelector("dl .grid")).toBeNull();
  });

  test("`all` and `reset` stay with the last of the filter's buttons when they wrap", async () => {
    server.story = story({ strip: strip({ items: [item("decision", "D-1")], items_total: 1 }) });
    const v = await open();
    await click(v.getByRole("button", { name: /^decisions/ }));
    const last = v.getByRole("button", { name: /^the rest/ }).parentElement as HTMLElement;
    expect(within(last).getAllByRole("button").map((b) => b.textContent)).toEqual(["the rest 0", "all", "reset"]);
    expect(last.classList.contains("whitespace-nowrap")).toBe(true);
  });

  test("the switches: all, one kind, reset; the choice is remembered", async () => {
    server.story = story({
      strip: strip({
        items: [item("decision", "D-1"), item("event", "E-1", { shown: false }), item("other", "T-2", { shown: false })],
        items_total: 3,
      }),
    });
    const v = await open();
    const s = (): string => text(v, "[data-strip] [data-items]");
    const sw = (name: RegExp): HTMLElement => v.getByRole("button", { name });
    expect(s()).toContain("title D-1");
    expect(s()).not.toContain("title E-1");
    expect(v.queryByRole("button", { name: "reset" })).toBeNull(); // nothing is set by hand yet
    expect(sw(/^events/).textContent).toBe("events 1"); // hidden ones are counted, not concealed
    expect(sw(/^events/).getAttribute("aria-pressed")).toBe("false");
    await click(sw(/^all/));
    for (const want of ["title D-1", "title E-1", "title T-2"]) expect(s()).toContain(want);
    expect(sw(/^all/).getAttribute("aria-pressed")).toBe("true");
    await click(sw(/^decisions/));
    expect(s()).not.toContain("title D-1");
    v.unmount();
    const again = await open();
    expect(text(again, "[data-strip] [data-items]")).not.toContain("title D-1");
    expect(text(again, "[data-strip] [data-items]")).toContain("title T-2");
    await click(again.getByRole("button", { name: "reset" }));
    expect(text(again, "[data-strip] [data-items]")).toContain("title D-1");
    expect(text(again, "[data-strip] [data-items]")).not.toContain("title T-2");
    expect(again.queryByRole("button", { name: "reset" })).toBeNull();
  });

  test("a stored choice that is no choice counts as none", async () => {
    server.story = story({ strip: strip({ items: [item("decision", "D-1")], items_total: 1 }) });
    for (const junk of ["not json", "[true]", '{"decision":"no"}', "null"]) {
      localStorage.setItem("rk-ui-overview-kinds", junk);
      const v = await open();
      expect(text(v, "[data-items]"), junk).toContain("title D-1");
      v.unmount();
    }
  });

  test("a long strip shows the first 12 and a button for the rest; the switches count what was cut too", async () => {
    const items = Array.from({ length: 200 }, (_, i) => item("decision", `D-${i + 1}`));
    server.story = story({ strip: strip({ items, items_total: 340, counts: { decision: 260, other: 80 } }) });
    const v = await open();
    expect(rows(v).length).toBe(12);
    expect(cells(rows(v)[0])[1]).toBe("title D-200");
    expect(v.getByText("200 of 340 changes; the timeline tab has them all")).toBeTruthy();
    expect(v.getByRole("button", { name: /^decisions/ }).textContent).toBe("decisions 260");
    expect(v.getByRole("button", { name: /^the rest/ }).textContent).toBe("the rest 80");
    expect(v.getByRole("button", { name: /^stages/ }).textContent).toBe("stages 0"); // a kind without a number has none
    const more = v.getByRole("button", { name: "show 188 more" });
    expect(more.classList.contains("underline")).toBe(true); // as every button that opens or closes a text
    await click(more);
    expect(rows(v).length).toBe(200);
  });

  test("what matters stands first, and every row has its date", async () => {
    const at = (day: string): { ts: string } => ({ ts: `2026-12-${day}T12:00:00+01:00` });
    server.story = story({
      strip: strip({
        items: [
          item("stage", "S-10", at("20")), item("decision", "D-1", at("20")), item("release", "D-2", at("20")),
          item("done", "T-1", at("21")), item("decision", "D-3", at("21")), item("done", "T-2", at("22")),
        ],
        items_total: 6,
      }),
    });
    const v = await open();
    expect(rows(v).map((r) => cells(r)[0])).toEqual(["D-2", "S-10", "D-3 unknown", "D-1", "T-2", "T-1"]);
    expect(rows(v).map((r) => cells(r).at(-1))).toEqual(
      ["20", "20", "21", "20", "22", "21"].map((d) => `2026-12-${d} 12:00`),
    );
  });

  test("an id does not break at its hyphen", async () => {
    server.story = story({ strip: strip({ items: [item("decision", "D-1")], items_total: 1 }) });
    const v = await open();
    const a = within(rows(v)[0] as HTMLElement).getAllByRole("link", { name: "D-1" })[0];
    expect(a.classList.contains("whitespace-nowrap")).toBe(true);
  });
});

describe("chapters", () => {
  beforeEach(() => unfolded("S-10", "S-11"));

  test("newest first, with why, result, turning points and what is left; each mark is a word", async () => {
    server.story = story({
      stages: [
        block("S-10", {
          title: "08-software-tools", releases: ["0.3.8", "0.3.2"],
          chapter: chapter({
            why: "Four tools should work alike.", why_by: "afterwards", why_from: ["D-1"],
            result: [
              { text: "Four tools work.", ids: ["T-1", "D-2"], verdict: "supported" },
              { text: "It is fast.", ids: ["T-99"], verdict: "too strong: nobody measured it" },
            ],
            checked: "not checked", unchecked: "no time left",
            again: ["1. Four tools work. (D-2 superseded by D-3)"],
            turns: [{ id: "T-2", title: "Windows sandbox", how: "put aside" }],
            dropped: [{ id: "T-2", title: "Windows sandbox" }], open: 14, to_do: 0, proof: [3, 9], unrecorded: 4,
            corrections: ["it was three tools at first"],
          }),
        }),
        block("S-11", {
          title: "09-software-recall", status: "open", open: true, from: "2026-12-22", to: "",
          chapter: chapter({ why: "Traceability is the core.", why_by: "agent", why_from: ["D-1"], to_do: 3, proof: [2, 2] }),
        }),
      ],
    });
    withOutside();
    const v = await open();
    expect([...v.container.querySelectorAll("[data-chapter]")].map((x) => x.getAttribute("data-chapter"))).toEqual([
      "", "S-11", "S-10", // outside a stage stands on top
    ]);
    const s11 = text(v, '[data-chapter="S-11"]');
    for (const want of ["09-software-recall", "running", "since 2026-12-22", "Traceability is the core.",
      "written by the agent", "3 decisions to carry out", "2 of 2 finished tasks checked"]) expect(s11, want).toContain(want);
    expect(s11).not.toContain("Result");
    const s10 = text(v, '[data-chapter="S-10"]');
    for (const want of ["2026-12-12 to 2026-12-22", "released 0.3.2 to 0.3.8", "written afterwards", "Four tools work.",
      "check again", "D-2 superseded by D-3", "too strong: nobody measured it", "not checked", "no time left",
      "Windows sandbox", "put aside", "14 open", "3 of 9 finished tasks checked, 4 without a record",
      "it was three tools at first"]) expect(s10, want).toContain(want);
    expect(s10).toContain("T-99 unknown"); // an id that does not exist says so
    expect(s10.match(/Windows sandbox/g)?.length).toBe(1); // a turning point is not listed again as dropped
  });

  test("a turning point: its id is a link, its title holds none; a sentence of the result has its ids beside it", async () => {
    server.story = story({
      stages: [block("S-10", {
        chapter: chapter({
          result: [{ text: "D-1 holds.", ids: ["D-1", "T-1"], verdict: "too strong" }, { text: "It is fast.", ids: [], verdict: "" }],
          again: ["1. D-1 holds. (T-1 reopened)"],
          turns: [{ id: "D-2", title: "T-1 is not enough", how: "replaced by D-1" }, { id: "T-2", title: "a try", how: "" }],
          dropped: [{ id: "E-1", title: "as in T-1" }],
        }),
      })],
    });
    const v = await open();
    const table = (name: string): Element[] => [...line(v, "S-10", name).querySelectorAll("tbody tr")];
    expect(table("Turns").map(cells)).toEqual([["D-2", "T-1 is not enough", "replaced by D-1"], ["T-2", "a try", ""]]);
    expect([...table("Turns")[0].children].map(links)).toEqual([["D-2"], [], ["D-1"]]);
    expect(table("Dropped").map(cells)).toEqual([["E-1", "as in T-1"]]); // nothing to say about it: no third column
    expect(links(table("Dropped")[0])).toEqual(["E-1"]);
    const [first, second] = table("Result");
    expect(cells(first)[1]).toBe("D-1, T-1");
    expect(links(first.children[1])).toEqual(["D-1", "T-1"]);
    for (const want of ["D-1 holds.", "too strong", "check again", "T-1 reopened"]) expect(cells(first)[0]).toContain(want);
    expect(cells(second).map((x) => x?.trim())).toEqual(["It is fast.", ""]);
  });

  test("the ids of a sentence stand by type, then by number", async () => {
    server.story = story({
      stages: [block("S-10", {
        chapter: chapter({ result: [{ text: "It works.", ids: ["D-250", "T-312", "DB-7", "D-1404", "D-303"], verdict: "" }] }),
      })],
    });
    const v = await open();
    const cell = line(v, "S-10", "Result").querySelector("tbody tr")?.children[1];
    expect(cell?.textContent?.replaceAll(" unknown", "")).toBe("D-250, D-303, D-1404, DB-7, T-312");
  });

  test("the why of a stage: its mark is there at once, its ids and the way back after a click", async () => {
    server.story = story({
      stages: [block("S-10", { chapter: chapter({ why: "Four tools, see T-1.", why_by: "afterwards", why_from: ["D-1"] }) })],
    });
    const v = await open();
    const why = line(v, "S-10", "Why");
    expect(why.textContent).toContain("Four tools, see T-1.");
    expect(why.textContent).toContain("written afterwards");
    expect(links(why)).toEqual([]); // no link that the cut could hide from the eye but not from the Tab key
    const b = within(why).getByRole("button", { name: "show more" });
    expect(b.classList.contains("underline")).toBe(true);
    expect(b.getAttribute("aria-expanded")).toBe("false");
    await click(b);
    expect(links(why)).toEqual(["T-1", "D-1"]);
    expect(b.getAttribute("aria-expanded")).toBe("true");
    expect(b.textContent).toBe("show less");
    await click(b);
    expect(links(why)).toEqual([]);
  });

  test("a why without ids: the button is there only when the text is longer than the two lines", async () => {
    let tall = 40;
    let measure = (): void => {};
    vi.stubGlobal("ResizeObserver", class {
      constructor(f: () => void) {
        measure = f;
      }
      observe(): void {
        measure();
      }
      disconnect(): void {}
    });
    vi.spyOn(Element.prototype, "scrollHeight", "get").mockImplementation(() => tall);
    vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(40);
    server.story = story({ stages: [block("S-10", { chapter: chapter({ why: "Four tools should work alike." }) })] });
    const v = await open();
    const why = within(line(v, "S-10", "Why"));
    expect(why.queryByRole("button")).toBeNull();
    tall = 60; // the window got narrower
    await act(async () => measure());
    expect(why.getByRole("button", { name: "show more" })).toBeTruthy();
    vi.restoreAllMocks();
  });

  test("an old stage: `not recorded then`, no mark beside it", async () => {
    server.story = story({
      stages: [block("S-10", { chapter: chapter({ why: "not recorded then", checked: "not recorded then" }) })],
    });
    const s = text(await open(), '[data-chapter="S-10"]');
    expect(s.match(/not recorded then/g)?.length).toBe(2);
    expect(s).not.toContain("not checked");
  });

  test("a dropped stage tells its reason; a planned one with nothing to tell has no triangle", async () => {
    server.story = story({
      stages: [
        block("S-10", { status: "dropped", chapter: chapter({ result: [{ text: "Nobody needed it.", ids: [], verdict: "" }] }) }),
        block("S-12", { status: "planned", title: "orca", from: "", to: "" }),
      ],
    });
    const v = await open();
    expect(text(v, '[data-chapter="S-10"]')).toContain("Nobody needed it.");
    expect(text(v, '[data-chapter="S-12"]')).toContain("orca");
    expect(v.container.querySelector('[data-chapter="S-12"] button')).toBeNull();
  });

  test("no stage at all: the strip and what stands outside a stage, no error", async () => {
    server.story = story({ unstaged: { entries: 7 } });
    withOutside();
    const v = await open();
    expect(v.container.querySelectorAll("[data-chapter]").length).toBe(1);
    expect(text(v, '[data-chapter=""]')).toContain("outside a stage");
    expect(text(v, '[data-chapter=""]')).toContain("7 entries");
    expect(v.queryByRole("alert")).toBeNull();
  });

  test("titles and texts with HTML stay text", async () => {
    const evil = '<img src=x onerror="boom()"><b>bold</b>';
    server.story = story({
      strip: strip({ on: { id: "E-1", title: evil, stage: "", ts: "2026-12-21T18:00:00+01:00" }, next: evil,
        items: [item("decision", "D-1", { title: evil, what: evil })], items_total: 1,
        needs: [{ id: "T-2", title: evil, stage: "", why: evil }] }),
      stages: [block("S-10", { title: evil, chapter: chapter({ why: evil, result: [{ text: evil, ids: [], verdict: evil }],
        unchecked: evil, checked: "not checked", turns: [{ id: "T-1", title: evil, how: evil }], corrections: [evil] }) })],
    });
    server.threads["S-10"] = thread("S-10", {
      rows: [row("D-1", { because: evil, then: evil, state: evil, work: [work("T-1", { title: evil, proof: evil,
        commits: [{ short: evil, date: "2026-12-22", subject: evil, mark: evil }] })] })],
    });
    const v = await open();
    await click(toggle(v, "S-10"));
    expect(v.container.querySelector("[data-thread]")).toBeTruthy();
    expect(v.container.querySelector("img, b")).toBeNull();
    expect(text(v, "[data-thread]")).toContain(evil);
  });
});

// what opens a stage's thread: a line of its own; outside a stage there is nothing else, so the title does
const toggle = (v: RenderResult, sid: string): HTMLElement =>
  v.container.querySelector(`[data-chapter="${sid}"] ${sid ? "h4" : "h3"} button`) as HTMLElement;

describe("threads", () => {
  beforeEach(() => {
    unfolded("S-10");
    server.story = story({ stages: [block("S-10")], unstaged: { entries: 2 } });
    server.threads["S-10"] = thread("S-10", {
      origin: [{ id: "D-1", title: "make it one tool", by: "user" }],
      rows: [
        row("D-1", {
          because: "hooks miss commits",
          work: [work("T-1", {
            title: "the git hook", by: "exp14", proof: "test_hook: 120 passed", files: 5, via: "T-2",
            commits: [{ short: "c6366c6", date: "2026-12-22", subject: "a lookup", mark: "" },
              { short: "dead111", date: "", subject: "", mark: "not in git now" }],
          })],
        }),
        row("D-2", { state: "to do", then: "after the release", gaps: ["to do"] }),
        row("", { decision: {}, state: "", work: [work("T-2", { proof: "done, not checked" })], gaps: ["not checked", "no reason"] }),
      ],
      silent: Array.from({ length: 300 }, (_, i) => ({ id: `D-${i + 100}`, title: `silent ${i}` })),
    });
  });

  test("the title of a stage folds all of it but its head; opened again it is as it was", async () => {
    server.story = story({ stages: [block("S-10", { title: "08-tools", chapter: chapter({ why: "One tool for all." }) })] });
    const v = await open();
    const b = v.container.querySelector('[data-chapter="S-10"] h3 button') as HTMLElement;
    expect(b.getAttribute("aria-expanded")).toBe("true");
    expect(text(v, '[data-chapter="S-10"]')).toContain("One tool for all.");
    await click(toggle(v, "S-10"));
    await click(b);
    expect(b.getAttribute("aria-expanded")).toBe("false");
    expect(v.container.querySelector('[data-chapter="S-10"]')?.children.length).toBe(1);
    const s = text(v, '[data-chapter="S-10"]');
    for (const want of ["08-tools", "S-10", "2026-12-12 to 2026-12-22"]) expect(s, want).toContain(want);
    await click(b);
    expect(text(v, '[data-chapter="S-10"]')).toContain("One tool for all.");
    expect(text(v, "[data-thread]")).toContain("the git hook");
  });

  test("a line of the stage opens the way from its decisions to the proof, in place", async () => {
    const v = await open();
    const b = toggle(v, "S-10");
    expect(b.getAttribute("aria-expanded")).toBe("false");
    expect(server.calls["/api/thread?stage=S-10"]).toBeUndefined(); // it asks git: only on a click
    await click(b);
    expect(b.getAttribute("aria-expanded")).toBe("true");
    const t = text(v, "[data-thread]");
    for (const want of ["make it one tool", "by the user", "hooks miss commits", "carried out", "the git hook",
      "by agent exp14", "test_hook: 120 passed", "5 files", "through T-2", "c6366c6", "a lookup", "not in git now",
      "to do", "after the release", "not checked", "no reason"]) expect(t, want).toContain(want);
    // a commit leads to its trace; one that git no longer has leads nowhere
    const traces = [...v.container.querySelectorAll<HTMLAnchorElement>('[data-thread] a[href*="trace="]')];
    expect(traces.map((a) => [a.textContent, a.getAttribute("href"), a.target])).toEqual([["c6366c6", "#/overview?trace=c6366c6", ""]]);
    await click(b);
    expect(v.container.querySelector("[data-thread]")).toBeNull();
  });

  test("what was not recorded then is one line at the end, real gaps stay at their place", async () => {
    const old = "not recorded then";
    server.threads["S-10"] = thread("S-10", {
      rows: [
        row("D-1", { because: old, state: old, work: [work("T-1", { proof: old }), work("T-2", { proof: old, files: 3 })] }),
        row("D-2", { because: "a reason", state: "to do", gaps: ["to do", "not checked"], work: [work("E-1", { proof: "done, not checked" })] }),
      ],
    });
    const v = await open();
    await click(toggle(v, "S-10"));
    const t = text(v, "[data-thread]");
    expect(t.match(/not recorded then/g)?.length).toBe(1);
    expect(t).toMatch(/not recorded then: the reason of 1 decision, what followed from 1 decision, the check of 2 finished tasks$/);
    const first = text(v, "[data-thread] li");
    for (const not of ["because", "what followed", "how it was checked", "·"]) expect(first, not).not.toContain(not);
    expect(first).toContain("3 files");
    for (const want of ["a reason", "to do", "not checked", "how it was checked: done, not checked"]) expect(t, want).toContain(want);
    await click(v.getByRole("button", { name: /gaps only/ }));
    expect(text(v, "[data-thread]")).not.toContain("not recorded then"); // no gap: rk did not ask yet
  });

  test("work that came from a debt: the debt shows its status, not a `what followed`", async () => {
    server.threads["S-10"] = thread("S-10", {
      rows: [row("DB-7", { decision: { id: "DB-7", title: "sessions are missed", type: "debt", by: "lead", stage: "" }, state: "open" })],
    });
    const v = await open();
    await click(toggle(v, "S-10"));
    const t = text(v, "[data-thread]");
    expect(t).toContain("debt by agent lead");
    expect(t).toContain("open");
    expect(t).not.toContain("what followed");
  });

  test("300 decisions without work are one folded line", async () => {
    const v = await open();
    await click(toggle(v, "S-10"));
    const d = v.container.querySelector("[data-thread] details") as HTMLDetailsElement;
    expect(d.open).toBe(false);
    expect(d.querySelector("summary")?.textContent).toBe(
      "300 decisions without work that names them, and no word on what followed",
    );
  });

  test("a commit on another branch says so and still leads to its trace; one that git lost leads nowhere", async () => {
    const commits = [
      { short: "aaaa111", date: "2026-12-22", subject: "landed", mark: "" },
      { short: "bbbb222", date: "2026-12-22", subject: "on a feature branch", mark: "not on main" },
      { short: "cccc333", date: "", subject: "", mark: "not in git now" },
    ];
    server.threads["S-10"] = thread("S-10", { rows: [row("D-1", { work: [work("T-1", { commits })] })] });
    const v = await open();
    await click(toggle(v, "S-10"));
    const lines = [...v.container.querySelectorAll("[data-thread] li li li")];
    expect(lines.map((li) => [li.textContent, li.querySelector("a")?.getAttribute("href") ?? ""])).toEqual([
      ["aaaa111 2026-12-22 landed ", "#/overview?trace=aaaa111"],
      ["bbbb222 2026-12-22 on a feature branch not on main", "#/overview?trace=bbbb222"],
      ["cccc333   not in git now", ""],
    ]);
  });

  test("finished entries that stand in no line are one folded list, each id a link", async () => {
    server.threads["S-10"] = thread("S-10", {
      rows: [row("D-1")],
      rest: [
        { id: "T-1", title: "repaired on the way", type: "debt" }, { id: "T-2", title: "that too", type: "debt" },
        { id: "E-1", title: "came after all", type: "deferred" },
      ],
    });
    withOutside();
    const v = await open();
    await click(toggle(v, "S-10"));
    const d = v.container.querySelector("[data-thread] details") as HTMLDetailsElement;
    expect(d.open).toBe(false);
    expect(d.querySelector("summary")?.textContent).toBe("2 debts and 1 deferred entry finished, in no line above");
    expect(links(d)).toEqual(["E-1", "T-1", "T-2"]); // by type, then by number
    expect(d.textContent).toContain("repaired on the way");
    // the only thing in a stage: it is not empty
    server.threads[""] = thread("", { rest: [{ id: "T-1", title: "alone", type: "debt" }] });
    await click(toggle(v, "S-10"));
    await click(toggle(v, ""));
    const t = text(v, "[data-thread]");
    expect(t).toContain("1 debt finished, in no line above");
    expect(t).not.toContain("no decisions and no work recorded here");
  });

  test("commits that nobody judged: the reason stands there, never `no gaps`", async () => {
    const why = "not started here: rk sync --write installs the commit hook";
    server.threads["S-10"] = thread("S-10", { why, rows: [row("D-1")] });
    server.threads[""] = thread("", { why, rows: [row("D-2", { state: "to do", gaps: ["to do"] })] });
    withOutside();
    const v = await open();
    await click(toggle(v, "S-10"));
    expect(text(v, "[data-thread]")).toContain(`commits were not judged: ${why}`);
    expect(text(v, "[data-thread]")).not.toContain("no gaps");
    await click(toggle(v, "S-10"));
    await click(toggle(v, ""));
    await click(v.getByRole("button", { name: "gaps only (1)" })); // the gaps there are, and what was not looked for
    expect(text(v, "[data-thread]")).toContain(`commits were not judged: ${why}`);
  });

  test("`no gaps` only when there is none; the number counts decisions, work and commits", async () => {
    const lost = { short: "abc1234", date: "2026-12-22", subject: "a quick fix", mark: "" };
    server.threads["S-10"] = thread("S-10", { rows: [row("D-1")] });
    server.threads[""] = thread("", {
      rows: [row("D-1"), row("D-2", { state: "to do", gaps: ["to do"] })], commits: [lost, { ...lost, short: "abc1235" }],
    });
    withOutside();
    const v = await open();
    await click(toggle(v, "S-10"));
    expect(text(v, "[data-thread]")).toContain("no gaps");
    expect(v.queryByRole("button", { name: /gaps only/ })).toBeNull();
    await click(toggle(v, "S-10"));
    await click(toggle(v, ""));
    expect(v.getByRole("button", { name: /gaps only/ }).textContent).toBe("gaps only (3)");
    expect(text(v, "[data-thread]")).not.toContain("no gaps");
  });

  test("gaps only", async () => {
    const v = await open();
    await click(toggle(v, "S-10"));
    const sw = v.getByRole("button", { name: /gaps only/ });
    expect(sw.getAttribute("aria-pressed")).toBe("false");
    expect(sw.textContent).toContain("2");
    await click(sw);
    expect(sw.getAttribute("aria-pressed")).toBe("true");
    const t = text(v, "[data-thread]");
    expect(t).not.toContain("the git hook");
    expect(t).toContain("after the release");
    expect(t).not.toContain("300 decisions");
  });

  test("outside a stage: commits that name no task", async () => {
    server.threads[""] = thread("", { commits: [{ short: "abc1234", date: "2026-12-22", subject: "a quick fix", mark: "" }] });
    withOutside();
    const v = await open();
    await click(toggle(v, ""));
    expect(text(v, "[data-thread]")).toContain("a quick fix");
    expect(server.calls["/api/thread?stage="]).toBe(1);
  });

  test("a thread that fails to load says so and can be tried again", async () => {
    server.failThread = 1;
    const v = await open();
    await click(toggle(v, "S-10"));
    expect(v.getByRole("alert").textContent).toContain("thread read failed");
    await click(within(v.getByRole("alert")).getByRole("button", { name: "try again" }));
    expect(v.queryByRole("alert")).toBeNull();
    expect(text(v, "[data-thread]")).toContain("the git hook");
  });

  test("an open thread follows the ledger once it has been quiet for a while", async () => {
    const v = await open();
    await click(toggle(v, "S-10"));
    server.threads["S-10"] = thread("S-10", { rows: [row("D-1", { because: "a new reason" })] });
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(server.calls["/api/thread?stage=S-10"]).toBe(1); // git is not asked at every line an agent writes
    await advance(QUIET_MS);
    expect(server.calls["/api/thread?stage=S-10"]).toBe(2);
    expect(text(v, "[data-thread]")).toContain("a new reason");
    expect(toggle(v, "S-10").getAttribute("aria-expanded")).toBe("true");
  });
});

describe("the visit", () => {
  test("it is posted before the story is asked for, then once a minute", async () => {
    await open();
    const own = server.log.filter((p) => p.includes("visit") || p.startsWith("/api/story"));
    expect(own).toEqual(["POST /api/visit", "/api/story"]);
    await advance(VISIT_MS - 1);
    expect(posts()).toBe(1);
    await advance(1);
    expect(posts()).toBe(2);
    await advance(VISIT_MS * 3);
    expect(posts()).toBe(5);
  });

  test("none while the page is hidden; a page opened hidden waits until it is seen", async () => {
    hidden(true);
    await open();
    await advance(VISIT_MS * 3);
    expect(posts()).toBe(0);
    expect(stories()).toEqual([]);
    await show(true);
    expect(posts()).toBe(1);
    expect(stories()).toEqual(["/api/story"]);
    await show(false);
    await advance(VISIT_MS * 3);
    expect(posts()).toBe(1);
    await show(true);
    expect(posts()).toBe(2);
    expect(stories().length).toBe(1); // shown again is no new story by itself
  });

  test("none on another tab", async () => {
    const v = await open("#/list");
    await advance(VISIT_MS * 2);
    expect(posts()).toBe(0);
    expect(stories()).toEqual([]);
    expect(v.container.querySelector("[data-strip]")).toBeNull();
  });

  test("a live update keeps the start of the strip; opening the tab again asks anew", async () => {
    const v = await open();
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(stories()).toEqual(["/api/story", "/api/story?visit=2026-12-21T18%3A40%3A00%2B01%3A00"]);
    const tab = async (name: string): Promise<void> => {
      await act(async () => {
        fireEvent.mouseDown(v.getByRole("tab", { name }), { button: 0 });
        await vi.advanceTimersByTimeAsync(0);
      });
    };
    await tab("list");
    await tab("status");
    expect(stories().at(-1)).toBe("/api/story");
    expect(posts()).toBe(2);
  });

  test("a first visit stays one through a live update", async () => {
    server.story = story({ strip: strip({ known: false, since: "2026-12-15T00:00:00+01:00" }) });
    await open();
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(stories().at(-1)).toBe("/api/story?visit=");
  });

  test("a story that fails to load says so and can be tried again; the last good one stays", async () => {
    server.failStory = 1;
    const v = await open();
    expect(v.getByRole("alert").textContent).toContain("story read failed");
    await click(v.getByRole("button", { name: "try again" }));
    expect(v.queryByRole("alert")).toBeNull();
    server.failStory = 1;
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(v.getByRole("alert").textContent).toContain("story read failed");
    expect(v.container.querySelector("[data-strip]")).toBeTruthy();
  });
});

describe("the search box on the overview", () => {
  const enter = async (v: RenderResult, q: string): Promise<void> => {
    const box = v.getByPlaceholderText(/search/) as HTMLInputElement;
    await act(async () => {
      fireEvent.change(box, { target: { value: q } });
    });
    await act(async () => {
      fireEvent.keyDown(box, { key: "Enter" });
      window.dispatchEvent(new Event("hashchange"));
    });
  };
  test("Enter on an id opens its entry here, as on the other tabs", async () => {
    const v = await open();
    await enter(v, "t-1");
    expect(location.hash).toBe("#/overview?q=t-1&e=T-1"); // T-563: the text stays
  });
  test("Enter on words shows them in the list, which the overview has not", async () => {
    const v = await open();
    await enter(v, "title");
    expect(location.hash).toBe("#/list?q=title");
    expect(v.getByRole("tab", { name: "list" }).getAttribute("aria-selected")).toBe("true");
  });
});

// ---- T-562: the timeline of folded stages, its bar, the chapter in a stage's pane ------

const why = "The hooks miss commits. Every tool should see them.";
const stages = [
  block("S-9", {
    title: "07-first", chapter: chapter({ why: "not recorded then", checked: "not recorded then" }),
  }),
  block("S-10", {
    title: "08-software-tools",
    chapter: chapter({
      why, checked: "yes",
      result: [{ text: "Four tools work, e.g. the hook. Nobody measured the speed of it.", ids: ["T-1"], verdict: "" }],
      corrections: ["it was three tools at first"],
      turns: [{ id: "D-2", title: "Windows sandbox", how: "put aside" }],
      dropped: [{ id: "T-2", title: "a second viewer" }],
    }),
  }),
  block("S-11", {
    title: "09-software-recall", status: "open", open: true, to: "",
    chapter: chapter({ why: "Traceability is the core. Nothing else.", to_do: 3 }),
  }),
  block("S-12", { status: "planned", title: "orca", from: "", to: "" }),
  block("S-13", { status: "planned", title: "later", from: "", to: "", chapter: chapter({ why: "Some day." }) }),
];
const sections = (v: RenderResult): (string | null)[] =>
  [...v.container.querySelectorAll("[data-chapter]")].map((x) => x.getAttribute("data-chapter"));
const section = (v: RenderResult, sid: string): HTMLElement =>
  v.container.querySelector(`[data-chapter="${sid}"]`) as HTMLElement;
const head = (v: RenderResult, sid: string): HTMLButtonElement | null =>
  section(v, sid).querySelector("h3 button");
const unfoldedNow = (v: RenderResult): (string | null)[] =>
  sections(v).filter((s) => s && head(v, s)?.getAttribute("aria-expanded") === "true");
const gistOf = (v: RenderResult, sid: string): string => section(v, sid).querySelector("[data-gist]")?.textContent ?? "";
const type = async (v: RenderResult, value: string): Promise<void> => act(async () => {
  fireEvent.change(v.getByRole("searchbox", { name: "filter stages" }), { target: { value } });
});
const press = (v: RenderResult, name: string): Promise<void> => click(v.getByRole("button", { name }));

describe("the timeline", () => {
  beforeEach(() => {
    server.story = story({ stages });
  });

  test("every stage is folded at first, the running one too: the head and one line of it", async () => {
    const v = await open();
    expect(sections(v)).toEqual(["S-13", "S-12", "S-11", "S-10", "S-9"]); // outside a stage is hidden at first
    expect(unfoldedNow(v)).toEqual([]);
    expect(v.container.querySelector("[data-chapter] dl, [data-thread]")).toBeNull();
    expect(gistOf(v, "S-10")).toBe("Four tools work, e.g. the hook."); // the result, its first sentence
    expect(gistOf(v, "S-11")).toBe("Traceability is the core."); // else the why
    expect(gistOf(v, "S-9")).toBe(""); // a gap of an older rk is not shown here
    expect(head(v, "S-12")).toBeNull(); // planned, nothing to open
    expect(head(v, "S-13")?.getAttribute("aria-expanded")).toBe("false");
  });

  test("the head line opens and folds; its id link does not; planned or not, the mark says which", async () => {
    const v = await open();
    await click(section(v, "S-10").querySelector("h3")?.parentElement as Element);
    expect(unfoldedNow(v)).toEqual(["S-10"]);
    expect(text(v, '[data-chapter="S-10"]')).toContain("it was three tools at first");
    await click(section(v, "S-10").querySelector("[data-gist]") ?? head(v, "S-10") as Element);
    expect(unfoldedNow(v)).toEqual([]);
    await click(within(section(v, "S-10")).getByRole("link", { name: "S-10" }));
    expect(unfoldedNow(v)).toEqual([]);
    expect([...v.container.querySelectorAll("[data-mark]")].map((m) => m.getAttribute("data-mark"))).toEqual(
      ["planned", "planned", "open", "done", "done"],
    );
    expect(server.calls["/api/thread?stage=S-10"]).toBeUndefined();
  });

  test("the line is an order in time: a stage written first and opened last is the newest", async () => {
    server.story = story({
      stages: [
        block("S-1", { status: "open", open: true, from: "2026-12-10", to: "" }),
        block("S-2", { from: "2026-12-02", to: "2026-12-05" }),
      ],
    });
    withOutside();
    const v = await open();
    expect(sections(v)).toEqual(["", "S-1", "S-2"]); // outside a stage on top
    await press(v, "newest first");
    expect(sections(v)).toEqual(["", "S-2", "S-1"]); // on top in either order
  });

  test("an open stage that no session has claimed has the filled mark: filled = not closed", async () => {
    server.story = story({ stages: [block("S-10", { status: "open", open: true }), block("S-9", { status: "shelved" })] });
    server.ledger.entries = [entry("S-10", { type: "stage", status: "open" }), entry("S-9", { type: "stage", status: "shelved" })];
    const v = await open();
    expect(section(v, "S-10").parentElement?.querySelector("[data-mark]")?.getAttribute("data-mark")).toBe("open");
    expect(section(v, "S-9").parentElement?.querySelector("[data-mark]")?.getAttribute("data-mark")).toBe("done");
  });

  test("a folded line shows the warning of the result it shows", async () => {
    server.story = story({
      stages: [block("S-10", {
        chapter: chapter({
          why: "Search was slow.",
          result: [
            { text: "Search is twice as fast.", ids: ["T-1"], verdict: "wrong: it is slower" },
            { text: "It uses A.", ids: [], verdict: "supported" },
          ],
          again: ["1. Search is twice as fast. (T-1 reopened)"],
        }),
      })],
    });
    const v = await open();
    const folded = (): string => section(v, "S-10").textContent ?? "";
    const warns = (): boolean[] => ["wrong: it is slower", "check again"].map((w) => folded().includes(w));
    expect(warns()).toEqual([true, true]);
    await type(v, "twice");
    expect(warns()).toEqual([true, true]);
    await type(v, "uses"); // the second sentence has no warning
    expect(warns()).toEqual([false, false]);
    await type(v, "slow."); // the reason: no result, no warning
    expect(warns()).toEqual([false, false]);
    await type(v, "");
    await click(head(v, "S-10") as Element);
    expect(section(v, "S-10").querySelector("[data-gist]")).toBeNull();
    expect(folded().match(/check again/g)?.length).toBe(1); // opened: at its sentence only
  });

  test("the order turns round, the ends with it, and is remembered", async () => {
    withOutside();
    const v = await open();
    const line = (): string[] =>
      [...(v.container.querySelector("[data-timeline]") as Element).querySelectorAll("[data-chapter], [data-end]")]
        .map((x) => x.getAttribute("data-chapter") ?? x.getAttribute("data-end") ?? "");
    expect(line()).toEqual(["S-13", "S-12", "newest", "S-11", "S-10", "S-9", "oldest"]);
    await press(v, "newest first");
    expect(line()).toEqual(["oldest", "S-9", "S-10", "S-11", "newest", "S-12", "S-13"]);
    v.unmount();
    const w = await open();
    expect(w.getByRole("button", { name: "oldest first" })).toBeTruthy();
    expect(sections(w)).toEqual(["", "S-9", "S-10", "S-11", "S-12", "S-13"]); // outside still on top
  });

  test("the opened stages are remembered; a broken store counts as nothing", async () => {
    const v = await open();
    await click(head(v, "S-11") as Element);
    await click(head(v, "S-9") as Element);
    v.unmount();
    const w = await open();
    expect(unfoldedNow(w)).toEqual(["S-11", "S-9"]);
    w.unmount();
    for (const junk of ["not json", "null", "[]", '{"newest":"no","open":["S-11"]}', '{"newest":false,"open":[1]}']) {
      localStorage.setItem(STORED, junk);
      const x = await open();
      expect(unfoldedNow(x), junk).toEqual([]);
      expect(x.getByRole("button", { name: "newest first" }), junk).toBeTruthy();
      x.unmount();
    }
  });
});

describe("the bar", () => {
  beforeEach(() => {
    server.story = story({ stages, unstaged: { entries: 2 } });
  });

  test("open all and fold all; the threads stay shut, nothing is kept after fold all", async () => {
    withOutside();
    const v = await open();
    await press(v, "open all");
    expect(unfoldedNow(v)).toEqual(["S-13", "S-11", "S-10", "S-9"]);
    expect(v.container.querySelector("[data-thread]")).toBeNull();
    expect(Object.keys(server.calls).filter((p) => p.startsWith("/api/thread"))).toEqual([]);
    await click(toggle(v, "")); // "outside a stage" is remembered like a stage
    expect(JSON.parse(localStorage.getItem(STORED) ?? "").open).toContain("");
    await press(v, "fold all");
    expect(unfoldedNow(v)).toEqual([]);
    expect(JSON.parse(localStorage.getItem(STORED) ?? "")).toEqual({
      newest: true, open: [], planned: true, outside: true,
    });
  });

  test("with a filter on, open all and fold all act on the stages shown", async () => {
    unfolded("S-9");
    const v = await open();
    await type(v, "recall");
    await press(v, "open all");
    await type(v, "");
    expect(unfoldedNow(v)).toEqual(["S-11", "S-9"]);
    await type(v, "recall");
    await press(v, "fold all");
    await type(v, "");
    expect(unfoldedNow(v)).toEqual(["S-9"]);
  });

  test("hide planned and show planned; the choice is remembered, open all skips them", async () => {
    const v = await open();
    expect(sections(v)).toEqual(["S-13", "S-12", "S-11", "S-10", "S-9"]);
    await press(v, "hide planned");
    expect(sections(v)).toEqual(["S-11", "S-10", "S-9"]);
    expect(v.queryByRole("button", { name: "hide planned" })).toBeNull();
    await press(v, "open all");
    expect(unfoldedNow(v)).toEqual(["S-11", "S-10", "S-9"]); // the planned ones stay out
    v.unmount();
    const w = await open(); // remembered on this computer
    expect(sections(w)).toEqual(["S-11", "S-10", "S-9"]);
    await type(w, "orca"); // a filter looks at the hidden ones too
    expect(sections(w)).toEqual(["S-12"]);
    expect(w.queryByRole("button", { name: /planned|outside a stage/ })).toBeNull(); // they would do nothing
    await type(w, "");
    expect(sections(w)).toEqual(["S-11", "S-10", "S-9"]);
    await press(w, "show planned");
    expect(sections(w)).toEqual(["S-13", "S-12", "S-11", "S-10", "S-9"]);
  });

  test("without planned stages the bar has no button for them", async () => {
    server.story = story({ stages: stages.filter((b) => b.status !== "planned") });
    const v = await open();
    expect(v.queryByRole("button", { name: /planned/ })).toBeNull();
    expect(sections(v)).toEqual(["S-11", "S-10", "S-9"]);
  });

  test("outside a stage: hidden at first, the button shows it on top in either order, remembered", async () => {
    const v = await open();
    expect(sections(v)).toEqual(["S-13", "S-12", "S-11", "S-10", "S-9"]); // no "" at first
    await press(v, "show outside a stage");
    expect(sections(v)).toEqual(["", "S-13", "S-12", "S-11", "S-10", "S-9"]); // on top
    await press(v, "newest first"); // oldest first: still on top
    expect(sections(v)).toEqual(["", "S-9", "S-10", "S-11", "S-12", "S-13"]);
    v.unmount();
    const w = await open(); // remembered, order and all
    expect(sections(w)).toEqual(["", "S-9", "S-10", "S-11", "S-12", "S-13"]);
    await press(w, "hide outside a stage");
    expect(sections(w)).toEqual(["S-9", "S-10", "S-11", "S-12", "S-13"]);
  });

  test("no entries outside a stage: the bar has no button for it", async () => {
    server.story = story({ stages, unstaged: { entries: 0 } });
    const v = await open();
    expect(v.queryByRole("button", { name: /outside a stage/ })).toBeNull();
  });

  test("the filter: title, id, a word of the hidden part, two words; no hit; nothing kept", async () => {
    const v = await open();
    expect(v.queryByText(/of 5 stages/)).toBeNull();
    const fits = async (q: string): Promise<(string | null)[]> => {
      await type(v, q);
      return sections(v);
    };
    expect(await fits("SOFTWARE")).toEqual(["S-11", "S-10"]); // "outside a stage" is hidden with a filter
    expect(v.getByText("2 of 5 stages")).toBeTruthy();
    expect(gistOf(v, "S-10")).toBe("Four tools work, e.g. the hook."); // its head holds the word
    expect(await fits("s-12")).toEqual(["S-12"]);
    expect(await fits("sandbox")).toEqual(["S-10"]); // only in a turn
    expect(unfoldedNow(v)).toEqual([]);
    expect(gistOf(v, "S-10")).toBe("D-2 Windows sandbox: put aside");
    expect(section(v, "S-10").querySelector("mark")?.textContent).toBe("sandbox");
    expect(await fits("Measured")).toEqual(["S-10"]);
    expect(gistOf(v, "S-10")).toBe("Nobody measured the speed of it."); // the sentence that holds it
    expect(await fits("viewer three tools")).toEqual(["S-10"]); // words in different fields
    expect(gistOf(v, "S-10")).toBe("T-2 a second viewer");
    expect(await fits("some day")).toEqual(["S-13"]);
    expect(await fits("recorded")).toEqual([]); // a gap's mark is no text of the stage
    expect(v.getByText("no stage fits")).toBeTruthy();
    expect(v.getByText("0 of 5 stages")).toBeTruthy();
    await click(v.getAllByRole("button", { name: "clear" })[1]);
    expect(sections(v).length).toBe(5);
    expect((v.getByRole("searchbox") as HTMLInputElement).value).toBe("");
    await type(v, "orca");
    await press(v, "empty the filter");
    expect(sections(v).length).toBe(5);
    await type(v, "orca");
    v.unmount();
    expect(sections(await open()).length).toBe(5);
  });

  test("a long sentence is cut before the found word", async () => {
    server.story = story({
      stages: [block("S-10", { chapter: chapter({ why: "word ".repeat(30) + "needle " + "tail ".repeat(30) }) })],
    });
    const v = await open();
    await type(v, "needle");
    expect(gistOf(v, "S-10").indexOf("needle")).toBeLessThan(50);
    expect(gistOf(v, "S-10").startsWith("\u2026word ")).toBe(true);
  });

  test("Esc in the field empties it and leaves the pane open", async () => {
    const v = await open("#/overview?e=T-1");
    await type(v, "orca");
    await act(async () => {
      fireEvent.keyDown(v.getByRole("searchbox"), { key: "Escape" });
      window.dispatchEvent(new Event("hashchange"));
    });
    expect((v.getByRole("searchbox") as HTMLInputElement).value).toBe("");
    expect(location.hash).toBe("#/overview?e=T-1");
  });

  test("status and text must both fit", async () => {
    const v = await open();
    const status = async (name: string): Promise<void> => {
      await act(async () => {
        fireEvent.keyDown(v.getByRole("button", { name: /^status/ }), { key: "Enter" });
      });
      await click(v.getByRole("menuitemcheckbox", { name }));
      await act(async () => {
        fireEvent.keyDown(v.getByRole("menu"), { key: "Escape" });
      });
    };
    await status("running"); // the badge's status: the ledger says `open`
    expect(sections(v)).toEqual(["S-11"]);
    expect(v.getByText("1 of 5 stages")).toBeTruthy();
    await type(v, "tools");
    expect(sections(v)).toEqual([]);
    await click(v.getAllByRole("button", { name: "clear" })[0]); // the bar's
    expect(sections(v).length).toBe(5);
    await status("planned");
    expect(sections(v)).toEqual(["S-13", "S-12"]);
  });
});

describe("the pane of a stage", () => {
  beforeEach(() => {
    server.story = story({ stages });
  });
  const card = (v: RenderResult): string => text(v, "[data-stage-chapter]");
  const asked = (): string[] => Object.keys(server.calls).filter((p) => p.startsWith("/api/story?stage="));

  test("a done stage and a running one show their chapter above the other blocks", async () => {
    const v = await open("#/list?e=S-10");
    for (const want of ["Why", why, "Result", "Four tools work", "Corrected", "Turns", "Windows sandbox", "Dropped",
      "a second viewer"]) expect(card(v), want).toContain(want);
    const all = v.container.querySelector("[data-detail]") as Element;
    const order = [...all.querySelectorAll("dl, [data-stage-chapter], [data-note]")];
    expect(order.findIndex((x) => x.hasAttribute("data-stage-chapter"))).toBe(1);
    expect(order.at(-1)?.hasAttribute("data-note")).toBe(true);
    expect(posts()).toBe(0);
    v.unmount();
    const w = await open("#/list?e=S-11");
    expect(card(w)).toContain("So far");
    expect(card(w)).toContain("3 decisions to carry out");
  });

  test("a planned stage with nothing to tell shows no block; an entry that is no stage asks nothing", async () => {
    server.ledger.entries.push(entry("S-12", { type: "stage", status: "planned" }));
    const v = await open("#/list?e=S-12");
    expect(asked()).toEqual(["/api/story?stage=S-12"]);
    expect(v.container.querySelector("[data-stage-chapter]")).toBeNull();
    expect(v.queryByText(/why and result/)).toBeNull();
    v.unmount();
    server.calls = {};
    await open("#/list?e=T-1");
    expect(asked()).toEqual([]);
  });

  test("an error of the server is one line, the rest stands; it follows the ledger", async () => {
    server.failStory = 1;
    const v = await open("#/list?e=S-10");
    expect(v.getByText(/could not load why and result: story read failed/)).toBeTruthy();
    expect(v.getByText("history")).toBeTruthy();
    await press(v, "try again");
    expect(card(v)).toContain(why);
    server.story = story({ stages: [block("S-10", { chapter: chapter({ why: "A new reason." }) })] });
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(card(v)).toContain("A new reason.");
  });
});

test("the pane of an entry links to its trace", async () => {
  const v = await open("#/T-1");
  const a = v.getByRole("link", { name: "trace" });
  expect(a.getAttribute("href")).toBe("#/list?e=T-1&trace=T-1");
});
