// @vitest-environment jsdom
// The time line under an entry's trace (D-682): the entries of its stage in the order they
// were logged, 15 to each side, and a click that selects one (D-712).
import { act, cleanup, render, type RenderResult } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import App from "@/App";
import { entry, newServer, stubFetch, traced, type FakeServer } from "@/lib/fakeServer";
import type { FullEntry } from "@/lib/types";

const advance = (ms = 0): Promise<void> => act(async () => {
  await vi.advanceTimersByTimeAsync(ms);
});
const go = (hash: string): Promise<void> => act(async () => {
  location.hash = hash;
  window.dispatchEvent(new Event("hashchange"));
  await vi.advanceTimersByTimeAsync(0);
});

// local times: the words on the cards do not depend on the zone of the test machine
const at = (day: number, minute: number): string => new Date(2026, 0, day, 9, minute).toISOString();
const task = (n: number, o: Partial<FullEntry> = {}): FullEntry =>
  entry(`T-${n}`, { stage: "S-9", status: "done", created: at(5, n - 100), ...o });
const FORTY = Array.from({ length: 40 }, (_, i) => task(101 + i));

let server: FakeServer;
const serve = (entries: FullEntry[]): void => {
  server = newServer([entry("S-9", { type: "stage", title: "a stage", status: "open", created: at(1, 0) }), ...entries]);
  for (const e of server.ledger.entries) server.traces[e.id] = traced(e.id);
  stubFetch(server);
};
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-22T17:00:00+01:00") });
  Element.prototype.scrollIntoView = function (): void {};
  localStorage.clear();
  location.hash = "";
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
const strip = (): HTMLElement => document.querySelector<HTMLElement>("[data-strip]") ?? expect.fail("no strip");
const head = (): string => strip().querySelector("h3")?.textContent ?? "";
const cards = (): HTMLElement[] => [...strip().querySelectorAll<HTMLElement>("[data-at]")];
const ids = (): string[] => cards().map((c) => c.getAttribute("data-at") ?? "");
const step = (word: string): HTMLElement =>
  [...strip().querySelectorAll<HTMLElement>("a,button")].find((x) => x.textContent === word) ??
  expect.fail(`no button ${word}`);
const off = (word: string): boolean => step(word).getAttribute("aria-disabled") === "true" && !step(word).hasAttribute("href");
const selected = (): (string | null)[] =>
  cards().filter((c) => c.getAttribute("aria-current") === "true").map((c) => c.getAttribute("data-at"));
const range = (from: number, to: number): string[] => Array.from({ length: to - from + 1 }, (_, i) => `T-${from + i}`);

describe("the time line under an entry's trace (D-682)", () => {
  test("an entry without a way from the origin is pale and has a looking glass for its own trace", async () => {
    serve([task(101), task(102, { links: ["T-101"] }), task(103)]);
    server.traces["T-102"] = traced("T-102", { reach: ["T-101", "T-102"] });
    await open("#/trace?root=T-102");
    const glass = (): string[] => [...strip().querySelectorAll("[data-own]")].map((x) => x.getAttribute("data-own") ?? "");
    expect(glass()).toEqual(["S-9", "T-103"]);
    const pale = cards().filter((c) => c.className.includes("border-dashed")).map((c) => c.getAttribute("data-at"));
    expect(pale).toEqual(["S-9", "T-103"]);
    const own = strip().querySelector('[data-own="T-103"]');
    expect(own?.getAttribute("href")).toBe("#/trace?root=T-103&e=T-103");
    expect(own?.getAttribute("aria-label")).toBe("trace of T-103");
    await go("#/trace?root=T-103&e=T-103"); // now the others have none
    expect(glass()).toEqual(["S-9", "T-101", "T-102"]);
  });

  test("15 to each side of the present one, oldest left; a button is off at its end", async () => {
    serve([...FORTY, task(500, { stage: "" })]);
    await open("#/trace?root=T-120");
    expect(head()).toBe("In time, stage 9: entry 21 of 41"); // the stage's own entry is the oldest
    expect(ids()).toEqual(range(105, 135));
    expect(selected()).toEqual([]); // the origin alone
    expect(cards()[15].querySelector("[data-origin]")).toBeTruthy();
    expect([step("earlier").getAttribute("href"), step("later").getAttribute("href")]).toEqual([
      "#/trace?root=T-120&e=T-119",
      "#/trace?root=T-120&e=T-121",
    ]);
    await go("#/trace?root=T-120&e=T-140"); // the row goes by the selected one
    expect(ids()).toEqual(range(125, 140));
    expect(selected()).toEqual(["T-140"]);
    expect(cards()[15].className).toContain("border-primary");
    expect([off("earlier"), off("later")]).toEqual([false, true]);
    await go("#/trace?root=S-9");
    expect(head()).toBe("In time, stage 9: entry 1 of 41");
    expect(ids()).toEqual(["S-9", ...range(101, 115)]);
    expect(off("earlier")).toBe(true);
  });

  test("a selected entry of another stage: the row is that stage's (D-712)", async () => {
    serve([task(101), task(102), task(500, { stage: "S-8" }), entry("S-8", { type: "stage", created: at(1, 0) })]);
    await open("#/trace?root=T-102&e=T-500");
    expect(head()).toBe("In time, stage 8: entry 2 of 2");
    expect(ids()).toEqual(["S-8", "T-500"]);
    await go("#/trace?root=T-102&e=T-99"); // not in the ledger: the origin's
    expect(head()).toBe("In time, stage 9: entry 3 of 3");
  });

  test("alone in its row; without a stage a row of its own", async () => {
    serve([task(101), task(500, { stage: "" })]);
    await open("#/trace?root=T-500");
    expect(head()).toBe("In time, without a stage: entry 1 of 1");
    expect(ids()).toEqual(["T-500"]);
    expect(["earlier", "later"].map(off)).toEqual([true, true]);
  });

  test("the order is created, then the ledger's own; a card: time, badge, title", async () => {
    const title = "a long title ".repeat(20).trim();
    serve([
      task(103, { created: at(6, 0) }),
      task(102, { created: at(5, 1), title }), // logged in the same second, first in the ledger
      task(101, { created: at(5, 1) }),
      task(104, { created: at(6, 2) }),
    ]);
    await open("#/trace?root=T-101");
    expect(ids()).toEqual(["S-9", "T-102", "T-101", "T-103", "T-104"]);
    // the day only where it changes, and on the present card, which the row opens on
    expect(cards().slice(1).map((c) => c.querySelector("[data-when]")?.textContent)).toEqual(
      ["2026-01-05 09:01", "2026-01-05 09:01", "2026-01-06 09:00", "09:02"],
    );
    expect(cards()[1].querySelector(`[title="T-102"]`)?.textContent).toBe("task 102");
    const said = cards()[1].querySelector(`[title]:not([title="T-102"])`);
    expect([said?.getAttribute("title"), said?.className.includes("line-clamp-2")]).toEqual([title, true]);
  });

  test("a click selects, the origin stays (D-712): in the tab, and over the page in place", async () => {
    serve([task(101), task(102), task(103)]);
    await open("#/trace?root=T-102");
    await go(cards()[3].getAttribute("href") ?? "");
    expect(location.hash).toBe("#/trace?root=T-102&e=T-103");
    expect(head()).toBe("In time, stage 9: entry 4 of 4");
    expect(server.calls["/api/trace?root=T-103"]).toBeUndefined();

    await go("#/list?e=T-101&trace=T-102");
    const before = history.length;
    await act(async () => {
      step("later").click();
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(location.hash).toBe("#/list?e=T-101&trace=T-102&te=T-103");
    expect(head()).toBe("In time, stage 9: entry 4 of 4");
    expect(history.length).toBe(before);
  });

  // Enter on a link clicks it; in the tab jsdom moves the address, the page is told of it
  const press = async (el: HTMLElement): Promise<void> => {
    el.focus();
    await act(async () => {
      el.click();
      await vi.advanceTimersByTimeAsync(0);
    });
    await go(location.hash);
  };
  const focused = (): string => {
    const el = document.activeElement as HTMLElement;
    if (!strip().contains(el)) return `outside the time line: ${el.tagName}`;
    return el.getAttribute("data-step") ?? `card ${el.getAttribute("data-at")}`;
  };

  test("the keyboard stays on the button or card that was pressed (A11)", async () => {
    serve([task(101), task(102), task(103)]);
    await open("#/trace?root=T-101");
    await press(step("later"));
    expect([location.hash, focused()]).toEqual(["#/trace?root=T-101&e=T-102", "later"]);
    await press(step("later"));
    expect(head()).toBe("In time, stage 9: entry 4 of 4");
    expect([focused(), off("later"), step("later").tabIndex]).toEqual(["later", true, 0]); // off, but it holds the focus
    await press(cards()[1]);
    expect(focused()).toBe("card T-101");
  });

  test("over the page too", async () => {
    serve([task(101), task(102), task(103)]);
    await open("#/list?e=T-101&trace=T-102");
    await press(step("earlier"));
    expect([location.hash, focused()]).toEqual(["#/list?e=T-101&trace=T-102&te=T-101", "earlier"]);
    await press(step("earlier"));
    expect([focused(), off("earlier")]).toEqual(["earlier", true]); // the stage's own entry is the first
  });

  test("the focus is not taken on the first load, nor after a click elsewhere (A11)", async () => {
    serve([task(101), task(102), task(103)]);
    await open("#/trace?root=T-102");
    expect(document.activeElement).toBe(document.body);
    step("later").focus();
    await act(async () => cards()[2].click()); // the present card: nothing moves
    (document.activeElement as HTMLElement).blur();
    await go("#/trace?root=T-102&e=T-103");
    expect(document.activeElement).toBe(document.body);
  });

  test("a file's trace has no strip", async () => {
    serve([task(101)]);
    server.traces["src/a.py"] = { root: "src/a.py", kind: "path", head: { named_by: 0, traced: 0 }, cut: [], nodes: [] };
    await open("#/trace?root=src%2Fa.py");
    expect(document.querySelector("[data-trace]")?.textContent).toContain("no entry names this file");
    expect(document.querySelector("[data-strip]")).toBeNull();
  });
});
