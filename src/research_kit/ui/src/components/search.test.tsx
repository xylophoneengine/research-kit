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

  test("Down and Up mark a row, Enter opens it and keeps the text", async () => {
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
    expect(location.hash).toBe("#/board?q=t55&e=T-551");
    expect(box.value).toBe("t55");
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
    expect(location.hash).toBe("#/list?q=t-55&e=T-55");
    expect(box.value).toBe("t-55");
    expect(list()).toBeNull();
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
    expect(location.hash).toBe("#/list?q=t55&e=T-550");
    expect(box.value).toBe("t55");
    expect(list()).toBeNull();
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

// T-808: in a narrow header a button stands for the field, which is on screen while it has the
// focus. jsdom knows no widths: here the button is always there, as in the narrow header
describe("the field shrunk to its icon", () => {
  const icon = (): HTMLElement =>
    document.querySelector('header button:is([aria-label="open search"], [aria-label^="search: "])') as HTMLElement;
  const press = (init: KeyboardEventInit): boolean => {
    let free = true; // true: the browser does its own with the key
    act(() => {
      free = fireEvent.keyDown(document.activeElement ?? document.body, init);
    });
    return free;
  };
  const on = (platform: string): void =>
    void Object.defineProperty(navigator, "platform", { value: platform, configurable: true });
  afterEach(() => {
    Reflect.deleteProperty(navigator, "platform"); // jsdom's own stands on the prototype
  });

  test("a click on it puts the cursor into the field", async () => {
    const v = await open();
    await act(async () => icon().click());
    expect(document.activeElement).toBe(field(v));
  });

  test("the find shortcut goes to the field and selects its text; once more it is the browser's", async () => {
    for (const [platform, own, other] of [
      ["MacIntel", { key: "f", metaKey: true }, { key: "f", ctrlKey: true }],
      ["Win32", { key: "f", ctrlKey: true }, { key: "f", metaKey: true }],
    ] as const) {
      on(platform);
      const v = await open("#/list?q=lantern");
      expect(press(other)).toBe(true);
      expect(press({ ...own, shiftKey: true })).toBe(true);
      expect(press({ ...own, altKey: true })).toBe(true);
      expect(press({ key: "f", metaKey: true, ctrlKey: true })).toBe(true);
      expect(document.activeElement).toBe(document.body);
      expect(press({ ...own, key: "F" })).toBe(false); // caps lock
      const box = field(v);
      expect(document.activeElement).toBe(box);
      expect([box.selectionStart, box.selectionEnd]).toEqual([0, "lantern".length]);
      expect(press({ ...own, repeat: true })).toBe(false); // the key held, not pressed once more
      expect(press(own)).toBe(true);
      cleanup();
    }
  });

  test("under a dialog or a menu the find shortcut is left to the browser, and so is a key already taken", async () => {
    on("Win32");
    const find = { key: "f", ctrlKey: true };
    await open();
    press({ key: "k", ctrlKey: true });
    await advance();
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();
    expect(press(find)).toBe(true);
    cleanup();
    const w = await open();
    await key(w.getByRole("button", { name: /^sort:/ }), "Enter");
    expect(document.querySelector('[role="menu"]')).not.toBeNull();
    expect(press(find)).toBe(true);
    cleanup();
    await open();
    const take = (ev: Event): void => ev.preventDefault();
    document.body.addEventListener("keydown", take);
    press(find);
    document.body.removeEventListener("keydown", take);
    expect(document.activeElement).toBe(document.body);
  });

  test("/ goes to the field too, with or without Shift, and is no letter there while it is held", async () => {
    for (const shiftKey of [false, true]) {
      const v = await open("#/list?q=lantern");
      for (const other of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }]) {
        expect(press({ key: "/", ...other })).toBe(true);
      }
      expect(document.activeElement).toBe(document.body);
      expect(press({ key: "/", shiftKey })).toBe(false);
      const box = field(v);
      expect(document.activeElement).toBe(box);
      expect([box.selectionStart, box.selectionEnd]).toEqual([0, "lantern".length]);
      expect(press({ key: "/", shiftKey, repeat: true })).toBe(false);
      expect(press({ key: "/", shiftKey })).toBe(true); // a letter, as in src/a.py
      box.setSelectionRange(7, 7);
      press({ key: "/", shiftKey, repeat: true }); // held a little long: what is typed is not marked
      expect([box.selectionStart, box.selectionEnd]).toEqual([7, 7]);
      cleanup();
    }
  });

  test("/ is a letter in a note's box, and left alone under a dialog or a menu", async () => {
    const v = await open("#/list?e=T-31");
    const note = v.getByLabelText("new note on T-31");
    await act(async () => note.focus());
    expect(press({ key: "/" })).toBe(true);
    expect(document.activeElement).toBe(note);
    await key(v.getByRole("button", { name: /^sort:/ }), "Enter");
    expect(document.querySelector('[role="menu"]')).not.toBeNull();
    expect(fireEvent.keyDown(document.body, { key: "/" })).toBe(true);
    cleanup();
    await open();
    press({ key: "k", ctrlKey: true });
    await advance();
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();
    expect(fireEvent.keyDown(document.body, { key: "/" })).toBe(true);
  });

  test("the key is named: by the icon, by the field, and by a sign in the empty field", async () => {
    const v = await open();
    const sign = (): Element | null => document.querySelector("header kbd");
    expect([icon().title, field(v).title, sign()?.textContent]).toEqual(["search (/)", "search (/)", "/"]);
    await type(field(v), "lantern");
    expect(sign()).toBeNull();
  });

  test("Tab does not stop at the icon: it goes to the field, which opens", async () => {
    await open();
    expect(icon().tabIndex).toBe(-1);
  });

  test("Esc closes the proposals, then the field, and only then the open entry", async () => {
    const v = await open("#/list?e=T-31");
    await act(async () => icon().click());
    await type(field(v), "t55");
    expect(list()).not.toBeNull();
    press({ key: "Escape" });
    expect([list(), document.activeElement]).toEqual([null, field(v)]);
    press({ key: "Escape" });
    expect(document.activeElement).toBe(icon());
    expect(location.hash).toContain("e=T-31");
    press({ key: "Escape" });
    expect(location.hash).toBe("#/list?q=t55");
  });

  test("beside a wide field, where the icon is hidden, Esc too leaves the field first, then closes the entry", async () => {
    const v = await open("#/list?e=T-31");
    icon().focus = (): void => {}; // what a browser does with a hidden button
    await act(async () => field(v).focus());
    press({ key: "Escape" });
    expect(document.activeElement).toBe(document.body);
    expect(location.hash).toBe("#/list?e=T-31");
    press({ key: "Escape" });
    expect(location.hash).toBe("#/list");
  });

  test("Esc on the x inside the field closes the field, not the entry", async () => {
    await open("#/list?e=T-31&q=t55");
    await act(async () => clear()?.focus());
    press({ key: "Escape" });
    expect(document.activeElement).toBe(icon());
    expect(location.hash).toContain("e=T-31");
  });

  test("a search that is on: the button is pressed and says the text, the x beside it clears it", async () => {
    await open();
    const beside = (): HTMLElement | null => icon().parentElement?.querySelector(':scope > [aria-label="clear search"]') ?? null;
    expect([icon().getAttribute("aria-pressed"), icon().title, beside()]).toEqual([null, "search (/)", null]);
    cleanup();
    const v = await open("#/list?q=lantern");
    expect(icon().getAttribute("aria-pressed")).toBe("true");
    expect(icon().getAttribute("aria-label")).toBe("search: lantern");
    expect(icon().title).toBe("search: lantern (/)");
    await act(async () => beside()?.click());
    expect(location.hash).toBe("#/list");
    expect(field(v).value).toBe("");
    expect(document.activeElement).toBe(icon()); // the field stays closed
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
    expect(location.hash).toBe("#/list?q=lantern&e=T-550");
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  });
});

// T-563 (D-674): the text stays, and the views hold what the proposals found
const rowsShown = (v: RenderResult): (string | null)[] =>
  [...v.container.querySelectorAll("[data-row]")].map((r) => r.getAttribute("data-row"));
const counted = (v: RenderResult): string =>
  /\d+ of \d+ entries/.exec(v.container.textContent ?? "")?.[0] ?? "";
const clear = (): HTMLElement | null => document.querySelector('header [aria-label="clear search"]');

describe("what stands behind the field", () => {
  test("an entry fits by its text or by the search's answer, with one call", async () => {
    server.found["lantern"] = ["D-31"];
    const v = await open();
    await type(field(v), "lantern");
    expect(rowsShown(v)).not.toContain("D-31");
    expect(counted(v)).toBe("3 of 9 entries");
    await advance(250);
    expect(rowsShown(v)).toContain("D-31");
    expect(counted(v)).toBe("4 of 9 entries");
    expect(finds()).toEqual(["/api/find?q=lantern&limit=20"]);
  });

  test("an error leaves the text match; an answer to an older text is thrown away", async () => {
    server.found["lantern"] = ["D-31"];
    server.failFind = 1;
    const v = await open();
    await type(field(v), "lantern");
    await advance(250);
    expect(rowsShown(v)).toHaveLength(3);
    let release = (): void => {};
    server.holdFind["zeb"] = new Promise<void>((r) => (release = r));
    server.found["zeb"] = ["T-31"];
    await type(field(v), "zeb");
    await advance(250);
    await type(field(v), "zebra");
    await act(async () => release());
    await advance(250);
    expect(rowsShown(v)).toEqual([]);
  });

  test('"Match ids only": nothing is asked', async () => {
    server.found["lantern"] = ["D-31"];
    const v = await open("#/list?idonly=1&q=lantern");
    await advance(500);
    expect(finds()).toEqual([]);
    expect(rowsShown(v)).toEqual([]);
  });

  test('"Match ids only" keeps the list\'s own order', async () => {
    const v = await open("#/list?idonly=1&q=t-31");
    expect(rowsShown(v)).toEqual(["T-31", "T-310"]);
    cleanup();
    const w = await open("#/list?idonly=1&q=t-5");
    expect(rowsShown(w)).toEqual(["T-550", "T-551", "T-55"]); // open ones by number, done last
  });

  test("ids, titles, by meaning, then the rest; a chosen sort wins", async () => {
    server.ledger.entries.push(entry("T-800", { title: "plain", note: "guard the lantern" }));
    server.ledger.entries.push(entry("T-801", { title: "guard the lantern too" }));
    server.found["guard the lantern"] = ["D-31"];
    const v = await open("#/list?q=guard%20the%20lantern");
    await advance(250);
    expect(rowsShown(v)).toEqual(["D-9", "T-801", "T-550", "D-31", "T-800"]);
    cleanup();
    const w = await open("#/list?q=guard%20the%20lantern&sort=id");
    await advance(250);
    expect(rowsShown(w)).toEqual(["D-9", "D-31", "T-550", "T-800", "T-801"]);
  });

  test("every entry the proposals name stands in the list behind them", async () => {
    server.found["guard the lantern"] = ["D-31"];
    for (const q of ["guard the lantern", "t55", "31", "b1"]) {
      const v = await open();
      await type(field(v), q);
      await advance(250);
      expect(listed().length).toBeGreaterThan(0);
      expect(rowsShown(v)).toEqual(expect.arrayContaining(listed()));
      cleanup();
    }
  });

  test("while the search orders the list, no column has an arrow and the menu says so", async () => {
    const v = await open();
    const arrows = (): string[] =>
      [...v.container.querySelectorAll("th")].filter((h) => /[▲▼△▽]/.test(h.textContent ?? "")).map((h) => h.textContent ?? "");
    const menu = (): string => v.container.querySelector('header [aria-label^="sort:"]')?.textContent ?? "";
    const sorts = (): number => v.container.querySelectorAll('th[aria-sort]:not([aria-sort="none"])').length;
    expect([arrows(), menu(), sorts()]).toEqual([["status △"], "default", 1]);
    await type(field(v), "lantern");
    expect([arrows(), menu(), sorts()]).toEqual([[], "search order", 0]);
    await act(async () => {
      fireEvent.click(v.getByRole("button", { name: "id" }));
    });
    expect([arrows(), menu(), sorts()]).toEqual([["id ▲"], "id ↑", 1]); // a chosen sort
    await act(async () => {
      fireEvent.click(clear() as HTMLElement);
    });
    expect(menu()).toBe("id ↑");
    cleanup();
    const w = await open("#/list?q=lantern");
    expect(w.container.querySelector('header [aria-label^="sort:"]')?.textContent).toBe("search order");
    await act(async () => {
      fireEvent.click(clear() as HTMLElement);
    });
    expect(w.container.querySelector('header [aria-label^="sort:"]')?.textContent).toBe("default");
    cleanup();
    const x = await open("#/list?q=t-31&idonly=1"); // ids only: the list keeps its own order
    expect(x.container.querySelector('header [aria-label^="sort:"]')?.textContent).toBe("default");
    cleanup();
    const y = await open("#/board?q=lantern"); // the board keeps its own, too
    expect(y.container.querySelector('header [aria-label^="sort:"]')?.textContent).toBe("default");
  });

  test("a title pasted as it was written finds its entry, in the list and the proposals", async () => {
    server.ledger.entries.push(
      entry("T-900", { title: "DB-268: build the thing" }),
      entry("T-901", { title: "DF-8 dropped: no fast parser" }),
    );
    const v = await open();
    for (const [q, id] of [["DB-268: build the thing", "T-900"], ["DF-8 dropped: no fast", "T-901"], ["thing DB-268: build", "T-900"]]) {
      await type(field(v), q);
      await advance(250);
      expect(listed()).toEqual([id]);
      expect(rowsShown(v)).toEqual([id]);
    }
    expect(v.container.querySelector('[data-row="T-900"]')?.textContent).toContain("build the thing");
  });

  test("an id that left a title still finds its entry, shown without it", async () => {
    server.ledger.entries.push(entry("T-900", { title: "DB-268: build the thing" }));
    const v = await open("#/list?q=DB-268");
    expect(rowsShown(v)).toEqual(["T-900"]);
    expect(v.container.querySelector('[data-row="T-900"]')?.textContent).toContain("build the thing");
    expect(v.container.textContent).not.toContain("DB-268: build");
  });
});

describe("a new search", () => {
  const set = "commit=abc&file=a.py&linked=T-31&from=2026-12-01&to=2026-12-22";

  test("a text typed into the empty field empties the exact fields, not the filter row's", async () => {
    for (const blank of ["", "q=%20%20&"]) {
      const v = await open(`#/list?status=open&owner=x&${blank}${set}`);
      await type(field(v), "lantern");
      expect(location.hash).toBe("#/list?status=open&owner=x&q=lantern");
      cleanup();
    }
  });

  test("an address with both opens as written, and a field set beside a text stays", async () => {
    const v = await open("#/list?q=lan&commit=abc");
    expect(field(v).value).toBe("lan");
    await type(field(v), "lant");
    expect(location.hash).toBe("#/list?q=lant&commit=abc");
  });

  test("a text from Ctrl/Cmd-K replaces the whole search: the exact fields go, also beside a text", async () => {
    const palette = async (): Promise<HTMLInputElement> => {
      await act(async () => {
        fireEvent.keyDown(window, { key: "k", ctrlKey: true });
      });
      await advance();
      return document.querySelector('[role="dialog"] input') as HTMLInputElement;
    };
    await open(`#/list?status=open&q=guard&${set}`);
    let box = await palette();
    await type(box, "lantern");
    await key(box, "Enter");
    await advance(20);
    expect(location.hash).toBe("#/list?status=open&q=lantern&e=D-9");
    cleanup();
    for (const [text, hash] of [["zzzz", "#/list?q=zzzz"], ["b1fa970", "#/list?commit=b1fa970"]]) {
      await open(`#/list?q=guard&${set}`); // its row "Advanced search"
      box = await palette();
      await type(box, text);
      await act(async () => {
        fireEvent.click(document.querySelector('[role="dialog"] [data-advanced]') as Element);
      });
      expect(location.hash).toBe(hash);
      cleanup();
    }
  });

  test("on the notes tab the exact fields are left alone", async () => {
    const v = await open(`#/notes?${set}`);
    await type(field(v), "lantern");
    expect(location.hash).toContain("commit=abc");
  });

  test("the x empties the field and keeps the focus; the browser brings no x of its own", async () => {
    const v = await open("#/list?e=T-31");
    const box = field(v);
    expect(clear()).toBeNull();
    expect(box.getAttribute("type")).not.toBe("search");
    await type(box, "lantern");
    expect(fireEvent.mouseDown(clear() as HTMLElement)).toBe(false);
    await act(async () => {
      fireEvent.click(clear() as HTMLElement);
    });
    expect(box.value).toBe("");
    expect(location.hash).toBe("#/list?e=T-31");
    expect(document.activeElement).toBe(box);
    expect(clear()).toBeNull();
  });

  test("on the notes tab Enter on a ledger id empties the field, as before", async () => {
    const v = await open("#/notes");
    await type(field(v), "T-31");
    await key(field(v), "Enter");
    expect(field(v).value).toBe("");
    expect(location.hash).toBe("#/notes?e=T-31");
  });
});
