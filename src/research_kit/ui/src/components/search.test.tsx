// @vitest-environment jsdom
// The search field's proposals (T-554) in the whole app on the fake server: ids, titles and
// matches by meaning, by keys and mouse, in the header field and in Ctrl/Cmd-K.
import { act, cleanup, fireEvent, render, type RenderResult } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import App from "@/App";
import { entry, newServer, stubFetch, type FakeServer } from "@/lib/fakeServer";

const advance = (ms = 0): Promise<void> => act(async () => {
  await vi.advanceTimersByTimeAsync(ms);
});

let server: FakeServer;
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-22T17:00:00+01:00") });
  Element.prototype.scrollIntoView = (): void => {};
  vi.stubGlobal("ResizeObserver", class {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  });
  localStorage.clear();
  location.hash = "";
  server = newServer([
    entry("T-55", { status: "done", title: "old lantern", stage: "S-11" }),
    entry("T-550", { title: "guard the lantern" }),
    entry("T-551", { title: "<b>bold</b> claim", created: "2026-12-01T09:00:00+01:00" }),
    entry("D-31", { type: "decision" }),
    entry("DB-31", { type: "debt" }),
    entry("T-31"),
    entry("T-310"),
    entry("T-7", { title: "labelled", extra: { legacy_id: "B1" } }),
    entry("D-9", { type: "decision", title: "Lantern rule for the guard", created: "2026-12-20T09:00:00+01:00" }),
  ]);
  stubFetch(server);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const open = async (hash = "#/list"): Promise<RenderResult> => {
  location.hash = hash;
  const v = render(<App />);
  await advance();
  return v;
};
const field = (v: RenderResult): HTMLInputElement => v.container.querySelector("header input") as HTMLInputElement;
const type = async (box: HTMLInputElement, text: string): Promise<void> => {
  await act(async () => {
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: text } });
  });
};
const key = async (box: Element, k: string): Promise<void> => {
  await act(async () => {
    fireEvent.keyDown(box, { key: k });
  });
};
const options = (): HTMLElement[] => [...document.querySelectorAll<HTMLElement>('[role="option"][data-id]')];
const listed = (): (string | null)[] => options().map((o) => o.getAttribute("data-id"));
const list = (): HTMLElement | null => document.querySelector('[role="listbox"]');
const groups = (): string[] =>
  [...document.querySelectorAll('[role="group"][aria-labelledby]')].map(
    (g) => document.getElementById(g.getAttribute("aria-labelledby") ?? "")?.textContent ?? "",
  );
const panel = (): string => document.querySelector("[data-proposals]")?.textContent ?? "";
const finds = (): string[] => server.log.filter((p) => p.startsWith("/api/find"));

describe("ids", () => {
  test("a prefix without the dash, the highest number first after the exact id", async () => {
    const v = await open();
    await type(field(v), "t55");
    expect(listed()).toEqual(["T-55", "T-551", "T-550"]);
    expect(groups()).toEqual(["ids"]);
    await type(field(v), "T-31");
    expect(listed()).toEqual(["T-31", "T-310"]);
  });

  test("a bare number finds that number of every type", async () => {
    const v = await open();
    await type(field(v), "31");
    expect(listed()).toEqual(["D-31", "DB-31", "T-31"]);
  });

  test("a label, in either case; the row shows it, the status and the stage", async () => {
    const v = await open();
    await type(field(v), "b1");
    expect(listed()).toEqual(["T-7"]);
    expect(options()[0].textContent).toBe("T-7B1openlabelled");
    await type(field(v), "t-55");
    expect(options()[0].textContent).toBe("T-55old lanternS-11"); // done: no status
  });

  test("at most 8", async () => {
    server.ledger.entries.push(...[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => entry(`F-${n}`)));
    const v = await open();
    await type(field(v), "f-");
    expect(listed()).toEqual(["F-9", "F-8", "F-7", "F-6", "F-5", "F-4", "F-3", "F-2"]);
  });

  test("an id is not looked up by title or meaning", async () => {
    const v = await open();
    for (const q of ["T-55", "t55", "310", "B1"]) {
      await type(field(v), q);
      await advance(500);
    }
    expect(finds()).toEqual([]);
  });
});

describe("titles and meaning", () => {
  test("titles need every word, newest first, at most 5; markup stays text", async () => {
    const v = await open();
    await type(field(v), "guard LANTERN");
    expect(listed()).toEqual(["D-9", "T-550"]);
    expect(groups()).toEqual(["titles"]);
    await type(field(v), "title");
    expect(listed()).toHaveLength(4);
    await type(field(v), "<b>bold");
    expect(listed()).toEqual(["T-551"]);
    expect(options()[0].textContent).toContain("<b>bold</b> claim");
    expect(document.querySelector('[role="option"] b')).toBeNull();
  });

  test("by meaning: from 3 characters, 250 ms after the last key, none twice", async () => {
    server.found["lantern"] = ["D-9", "T-31", "T-999"];
    const v = await open();
    await type(field(v), "la");
    await advance(500);
    await type(field(v), "lan");
    await advance(200);
    await type(field(v), "lantern");
    expect(panel()).toContain("searching...");
    await advance(249);
    expect(finds()).toEqual([]);
    await advance(1);
    expect(finds()).toEqual(["/api/find?q=lantern&limit=20"]);
    expect(panel()).not.toContain("searching...");
    expect(groups()).toEqual(["titles", "by meaning"]);
    expect(listed()).toEqual(["D-9", "T-550", "T-55", "T-31"]);
  });

  test("an rk without the semantic part is headed `by words`", async () => {
    server.backend = "fts5";
    server.found["zebra"] = ["T-31"];
    const v = await open();
    await type(field(v), "zebra");
    await advance(250);
    expect(groups()).toEqual(["by words"]);
  });

  test("an answer to an older text is thrown away", async () => {
    let release = (): void => {};
    server.holdFind["zeb"] = new Promise<void>((r) => (release = r));
    server.found["zeb"] = ["T-31"];
    server.found["zebra"] = ["D-31"];
    const v = await open();
    await type(field(v), "zeb");
    await advance(250);
    await type(field(v), "zebra");
    await advance(250);
    await act(async () => release());
    await advance();
    expect(listed()).toEqual(["D-31"]);
  });

  test("an error is one line, the rest stays", async () => {
    server.failFind = 1;
    const v = await open();
    await type(field(v), "lantern");
    await advance(250);
    expect(panel()).toContain("search failed: find failed");
    expect(listed()).toEqual(["D-9", "T-550", "T-55"]);
  });
});

describe("a text shaped like an id that names no entry", () => {
  test("a slip in an id (its letters are a type of this ledger) gives no match, nothing else", async () => {
    const v = await open();
    for (const q of ["T-9999", "db77"]) {
      await type(field(v), q);
      await advance(500);
      expect(listed()).toEqual([]);
      expect(panel()).toBe("no matchAdvanced search");
    }
    expect(finds()).toEqual([]);
  });

  test("is looked up by title and meaning, in the header and in Ctrl/Cmd-K", async () => {
    server.ledger.entries.push(entry("T-900", { title: "sandbox on Windows x64" }), entry("T-901", { title: "titles in utf-8" }));
    const v = await open();
    for (const [q, id] of [["x64", "T-900"], ["utf-8", "T-901"]]) {
      await type(field(v), q);
      await advance(250);
      expect(listed()).toEqual([id]);
      expect(panel()).not.toContain("no match");
    }
    expect(finds()).toHaveLength(2);
    await act(async () => {
      fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    });
    await advance();
    await type(document.querySelector('[role="dialog"] input') as HTMLInputElement, "x64");
    expect(document.querySelectorAll('[role="dialog"] [data-id="T-900"]')).toHaveLength(1);
  });
});

describe("the header field", () => {
  test("an answer that is no JSON (a server without the route) says HTTP 404", async () => {
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
      String(url).startsWith("/api/find")
        ? Promise.resolve(new Response("<!DOCTYPE HTML><h1>Error response</h1>", { status: 404 }))
        : real(url, init));
    const v = await open();
    await type(field(v), "guard the");
    await advance(250);
    expect(panel()).toContain("search failed: HTTP 404");
    expect(listed()).toEqual(["D-9", "T-550"]);
  });

  test("the mouse's mark goes when it leaves the list; Up without a mark is the field's own", async () => {
    const v = await open();
    await type(field(v), "t55");
    await act(async () => {
      fireEvent.mouseMove(options()[1]);
    });
    expect(options()[1].getAttribute("aria-selected")).toBe("true");
    await act(async () => {
      fireEvent.mouseLeave(document.querySelector("[data-proposals]") as Element);
    });
    expect(document.querySelectorAll('[role="option"][aria-selected="true"]')).toHaveLength(0);
    expect(fireEvent.keyDown(field(v), { key: "ArrowUp" })).toBe(true); // not prevented
  });

  test("Down and Up mark a row, Enter opens it and empties the field", async () => {
    const v = await open("#/board");
    const box = field(v);
    await type(box, "t55");
    expect(box.getAttribute("role")).toBe("combobox");
    expect(box.getAttribute("aria-expanded")).toBe("true");
    expect(box.getAttribute("aria-activedescendant")).toBeNull();
    await key(box, "ArrowDown");
    await key(box, "ArrowDown");
    expect(box.getAttribute("aria-activedescendant")).toBe(options()[1].id);
    expect(options()[1].getAttribute("aria-selected")).toBe("true");
    await key(box, "ArrowUp");
    await key(box, "ArrowDown");
    await key(box, "Enter");
    expect(location.hash).toBe("#/board?e=T-551");
    expect(box.value).toBe("");
    expect(list()).toBeNull();
  });

  test("Enter with no mark does as before; a new text drops the mark", async () => {
    const v = await open();
    const box = field(v);
    await type(box, "guard");
    await key(box, "Enter");
    expect(location.hash).toBe("#/list?q=guard");
    await key(box, "ArrowDown");
    await type(box, "t-55");
    expect(box.getAttribute("aria-activedescendant")).toBeNull();
    await key(box, "Enter");
    expect(location.hash).toBe("#/list?e=T-55");
    expect(box.value).toBe("");
  });

  test("Esc closes the list, keeps the text and the pane; typing opens it again", async () => {
    const v = await open("#/list?e=T-31");
    const box = field(v);
    await type(box, "t55");
    await key(box, "Escape");
    expect(list()).toBeNull();
    expect(box.value).toBe("t55");
    expect(location.hash).toContain("e=T-31");
    await type(box, "t550");
    expect(listed()).toEqual(["T-550"]);
    await act(async () => {
      fireEvent.blur(box);
    });
    expect(list()).toBeNull();
  });

  test("a click opens the row; the press does not take the focus from the field", async () => {
    const v = await open();
    const box = field(v);
    await type(box, "t55");
    expect(fireEvent.mouseDown(options()[2])).toBe(false);
    await act(async () => {
      fireEvent.click(options()[2]);
    });
    expect(location.hash).toBe("#/list?e=T-550");
    expect(box.value).toBe("");
  });

  test("the notes and inbox tabs have no proposals", async () => {
    for (const tab of ["notes", "inbox"]) {
      const v = await open(`#/${tab}`);
      await type(field(v), "lantern");
      await advance(500);
      expect(list()).toBeNull();
      expect(field(v).getAttribute("role")).toBeNull();
      cleanup();
    }
    expect(finds()).toEqual([]);
  });

  test("with the id switch on: ids only, and exact means whole ids", async () => {
    const v = await open("#/list?idonly=1");
    await type(field(v), "lantern");
    await advance(500);
    expect(listed()).toEqual([]);
    expect(panel()).toContain("no match");
    await type(field(v), "t-31");
    expect(listed()).toEqual(["T-31", "T-310"]);
    cleanup();
    const w = await open("#/list?idonly=1&exact=1");
    await type(field(w), "t-31");
    expect(listed()).toEqual(["T-31"]);
    expect(finds()).toEqual([]);
  });
});

describe("Ctrl/Cmd-K", () => {
  test("the same list; the first row is marked, Enter opens it", async () => {
    server.found["lantern"] = ["T-31"];
    await open();
    await key(document.body, "k"); // without Ctrl: nothing
    await act(async () => {
      fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    });
    await advance();
    const box = document.querySelector<HTMLInputElement>('[role="dialog"] input');
    expect(box).not.toBeNull();
    expect(list()).toBeNull();
    await type(box as HTMLInputElement, "lantern");
    await advance(250);
    expect(groups()).toEqual(["titles", "by meaning"]);
    expect((box as HTMLInputElement).getAttribute("aria-activedescendant")).toBe(options()[0].id);
    await key(box as Element, "ArrowDown");
    await key(box as Element, "Enter");
    await advance(20);
    expect(location.hash).toBe("#/list?e=T-550");
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  });
});
