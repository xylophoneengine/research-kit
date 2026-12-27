// @vitest-environment jsdom
// The back and forward arrows of the detail pane (D-713), in the whole app on the fake
// server: on the page and in the trace over it.
import { act, cleanup, fireEvent, render, within, type RenderResult } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import App from "@/App";
import { entry, newServer, stubFetch, tnode, traced, type FakeServer } from "@/lib/fakeServer";
import { POLL_MS } from "@/useLedger";

const advance = (ms = 0): Promise<void> => act(async () => {
  await vi.advanceTimersByTimeAsync(ms);
});
// what a followed link does: the address changes, the page hears of it
const go = (hash: string): Promise<void> => act(async () => {
  location.hash = hash;
  window.dispatchEvent(new Event("hashchange"));
  await vi.advanceTimersByTimeAsync(20);
});
const click = (a: Element): Promise<void> => act(async () => {
  fireEvent.click(a);
  await vi.advanceTimersByTimeAsync(20);
});
const key = (k: string): Promise<void> => act(async () => {
  fireEvent.keyDown(window, { key: k });
  await vi.advanceTimersByTimeAsync(20);
});

const IDS = ["D-1", "T-2", "T-3", "T-4"];
let server: FakeServer;
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-22T17:00:00+01:00") });
  Element.prototype.scrollIntoView = function (): void {};
  localStorage.clear();
  location.hash = "";
  server = newServer(IDS.map((id) => entry(id, { type: id.startsWith("D-") ? "decision" : "task" })));
  server.notes = {
    notes: [{ id: "N-1", text: "a note", links: [], author: "user", created: "2026-12-22", updated: "2026-12-22", history: [] }],
    inbox: [],
  };
  for (const root of IDS) {
    server.traces[root] = traced(root, {
      nodes: IDS.filter((id) => id !== root).map((id) => tnode(id, "up", root, "FOLLOWS")),
    });
  }
  stubFetch(server);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const open = async (hash: string): Promise<RenderResult> => {
  location.hash = hash;
  const v = render(<App />);
  await advance();
  return v;
};
// the arrows of the pane that is on top
const arrow = (word: "back" | "forward"): HTMLElement => {
  const top = document.querySelector('[role="dialog"]') ?? document.body;
  return top.querySelector<HTMLElement>(`button[aria-label^="${word}"]`) ?? expect.fail(`no ${word} arrow`);
};
const says = (word: "back" | "forward"): string => {
  const a = arrow(word);
  expect(a.getAttribute("title")).toBe(a.getAttribute("aria-label"));
  expect(a.getAttribute("aria-disabled")).toBe(String(a.getAttribute("aria-label") === word));
  return a.getAttribute("aria-label") ?? "";
};
const both = (): string[] => [says("back"), says("forward")];
const card = (id: string): Element =>
  document.querySelector(`[role="dialog"] [data-card="${id}"]`) ?? expect.fail(`no card ${id}`);
const traceButton = (): Element => {
  const top = document.querySelector<HTMLElement>('[role="dialog"]') ?? document.body;
  return within(top).getByRole("link", { name: "trace" });
};
const select = async (...ids: string[]): Promise<void> => {
  for (const id of ids) await go(`#/list?e=${id}`);
};

describe("the arrows of the detail pane", () => {
  test("they walk the selected entries as a browser does, and a new one drops what was ahead", async () => {
    await open("#/list?e=T-2");
    expect(both()).toEqual(["back", "forward"]);
    await select("T-3", "T-4");
    expect(both()).toEqual(["back to T-3", "forward"]);
    await click(arrow("back"));
    expect(location.hash).toBe("#/list?e=T-3");
    expect(both()).toEqual(["back to T-2", "forward to T-4"]);
    await click(arrow("back"));
    expect(both()).toEqual(["back", "forward to T-3"]);
    await click(arrow("back")); // off
    expect(location.hash).toBe("#/list?e=T-2");
    await click(arrow("forward"));
    expect(location.hash).toBe("#/list?e=T-3");
    await select("D-1");
    expect(both()).toEqual(["back to T-3", "forward"]);
  });

  test("the keyboard stays on an arrow that was used, at the end too", async () => {
    await open("#/list?e=T-2");
    await select("T-3");
    const back = arrow("back");
    back.focus();
    await click(back);
    expect(document.activeElement).toBe(back);
    expect(back.getAttribute("aria-disabled")).toBe("true");
  });

  test("closing the pane keeps the trail; the same entry again is one place; a reload starts empty", async () => {
    const v = await open("#/list?e=T-2");
    await select("T-3");
    await click(v.getByRole("button", { name: "close detail" }));
    await select("T-3");
    expect(both()).toEqual(["back to T-2", "forward"]);
    await click(arrow("back"));
    await click(v.getByRole("button", { name: "close detail" }));
    await select("T-2"); // where the pane was closed: what was ahead stays
    expect(both()).toEqual(["back", "forward to T-3"]);
    cleanup();
    await open("#/list?e=T-3");
    expect(both()).toEqual(["back", "forward"]);
  });

  test("Up and Down: the rows passed over share one place, a selected one keeps its own", async () => {
    const v = await open("#/list?e=T-2");
    await select("D-1"); // the last row: the rows are T-2, T-3, T-4, D-1
    for (const k of ["ArrowUp", "ArrowUp"]) await key(k);
    expect(location.hash).toBe("#/list?e=T-3");
    expect(both()).toEqual(["back to D-1", "forward"]);
    await click(arrow("back"));
    expect(both()).toEqual(["back to T-2", "forward to T-3"]);
    await key("ArrowUp"); // after an arrow: D-1 stays, what was ahead goes
    expect(both()).toEqual(["back to D-1", "forward"]);
    // the row Up stands on, clicked: it stays from now on
    await click(document.querySelector('[data-row="T-4"]') ?? expect.fail("no row"));
    await key("ArrowUp");
    expect(says("back")).toBe("back to T-4");
    await click(v.getByRole("button", { name: "close detail" })); // the row it showed is kept
    await key("ArrowDown"); // the first row
    expect(location.hash).toBe("#/list?e=T-2");
    expect(says("back")).toBe("back to T-3");
  });

  test.each(["#/notes", "#/notes?group=item"])("%s: a clicked row keeps its place too", async (view) => {
    const first = server.notes.notes[0];
    server.notes.notes = ["D-1", "T-2", "T-3"].map((id, i) => ({ ...first, id: `N-${i + 1}`, links: [id] }));
    await open(view);
    for (const k of ["ArrowDown", "ArrowDown"]) await key(k);
    const second = new URLSearchParams(location.hash.split("?")[1]).get("e") ?? "";
    await click(document.querySelector(`[data-row="${second}"]`) ?? expect.fail("no row"));
    await key("ArrowDown");
    expect(says("back")).toBe(`back to ${second}`);
  });

  test("an entry that is gone is passed over", async () => {
    await open("#/list?e=T-2");
    await select("T-3", "T-4");
    server.ledger = { ...server.ledger, entries: server.ledger.entries.filter((e) => e.id !== "T-3") };
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(both()).toEqual(["back to T-2", "forward"]);
  });

  test("a note is passed over on a tab that cannot show it", async () => {
    await open("#/notes?e=N-1");
    await go("#/notes?e=T-2");
    expect(says("back")).toBe("back to N-1");
    await go("#/list?e=T-2");
    expect(says("back")).toBe("back");
  });

  test("on another tab only the entry changes: tab, search and filters stay", async () => {
    await open("#/list?e=T-2");
    await select("T-3");
    await go("#/board?q=title&type=task&e=T-3");
    await click(arrow("back"));
    expect(location.hash).toBe("#/board?type=task&q=title&e=T-2");
  });

  test.each([[1, "T-4"], [2, "T-3"]])("on the page an arrow is a step of the browser: %i back, then its Back shows %s", async (n, shown) => {
    await open("#/list?e=T-2");
    await select("T-3", "T-4");
    for (let i = 0; i < n; i++) await click(arrow("back"));
    await act(async () => {
      history.back();
      await vi.advanceTimersByTimeAsync(20);
    });
    await advance(20);
    expect(location.hash).toBe(`#/list?e=${shown}`);
  });

  test("on the trace tab a place without a chart leaves the origin", async () => {
    await open("#/list?e=T-2");
    await select("T-3");
    await go("#/trace?root=T-4&e=T-4");
    await click(arrow("back"));
    expect(location.hash).toBe("#/trace?root=T-4&e=T-3");
  });

  test("on the trace tab back brings the chart with it", async () => {
    const v = await open("#/trace?root=T-3&e=T-2");
    await go(traceButton().getAttribute("href") ?? "");
    expect(location.hash).toBe("#/trace?root=T-2&e=T-2");
    await click(arrow("back"));
    expect(location.hash).toBe("#/trace?root=T-3&e=T-2");
    expect(both()).toEqual(["back", "forward to T-2"]);
    await click(arrow("forward"));
    expect(location.hash).toBe("#/trace?root=T-2&e=T-2");
    // an origin that is gone is passed over like an entry
    server.ledger = { ...server.ledger, entries: server.ledger.entries.filter((e) => e.id !== "T-3") };
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(says("back")).toBe("back");
    expect(v.queryByRole("alert")).toBeNull();
  });

  test("the trace over the page has a trail of its own, anew each time; browser Back closes it in one", async () => {
    const v = await open("#/list?e=T-2");
    await select("T-3");
    await go(traceButton().getAttribute("href") ?? "");
    await click(card("T-4"));
    expect(both()).toEqual(["back", "forward"]); // not the page's T-2
    await click(card("D-1"));
    await click(card("T-2"));
    await click(traceButton()); // another origin
    expect(location.hash).toBe("#/list?e=T-3&trace=T-2&te=T-2");
    await click(arrow("back"));
    expect(location.hash).toBe("#/list?e=T-3&trace=T-3&te=T-2");
    await click(arrow("back"));
    expect(location.hash).toBe("#/list?e=T-3&trace=T-3&te=D-1");
    await click(within(v.getByRole("dialog")).getByRole("button", { name: "close detail" }));
    await click(card("T-4"));
    expect(both()).toEqual(["back to D-1", "forward"]); // T-4 is new after D-1
    await act(async () => {
      history.back();
      await vi.advanceTimersByTimeAsync(20);
    });
    await advance(20);
    expect(location.hash).toBe("#/list?e=T-3");
    expect(both()).toEqual(["back to T-2", "forward"]); // the page's own trail, untouched
    await go(traceButton().getAttribute("href") ?? "");
    await click(card("T-4"));
    expect(both()).toEqual(["back", "forward"]);
  });

  test("over the page too an entry that is gone is passed over", async () => {
    await open("#/list?trace=T-3");
    for (const id of ["T-4", "D-1", "T-2"]) await click(card(id));
    server.ledger = { ...server.ledger, entries: server.ledger.entries.filter((e) => e.id !== "D-1") };
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(says("back")).toBe("back to T-4");
  });

  test("over the page the arrows go forward too, and pass over an origin that is gone", async () => {
    await open("#/list?trace=T-3");
    await click(card("T-4"));
    await click(card("D-1"));
    await click(arrow("back"));
    expect(says("forward")).toBe("forward to D-1");
    await click(arrow("forward"));
    expect(location.hash).toBe("#/list?trace=T-3&te=D-1");
    await click(traceButton()); // the origin is D-1 now
    expect(says("back")).toBe("back to D-1");
    server.ledger = { ...server.ledger, entries: server.ledger.entries.filter((e) => e.id !== "T-3") };
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(says("back")).toBe("back"); // every place before was in T-3's chart
  });

  test("a click on the board keeps the place too", async () => {
    await open("#/list?e=T-2");
    for (const k of ["ArrowDown", "ArrowDown"]) await key(k);
    await go("#/board?e=T-4");
    await click(document.querySelector('[data-row="T-4"]') ?? expect.fail("no card"));
    await go("#/list?e=T-4");
    await key("ArrowDown");
    expect(says("back")).toBe("back to T-4");
  });

  test("the first line of the pane leaves the arrows their room", async () => {
    await open("#/list?e=T-2");
    const first = (): string => arrow("back").closest(".relative")?.querySelector(".p-4 .flex-wrap")?.className ?? "";
    expect(first()).toContain("pr-16");
    await go("#/notes?e=N-1");
    expect(first()).toContain("pr-16");
  });
});
