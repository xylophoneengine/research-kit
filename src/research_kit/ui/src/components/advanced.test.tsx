// @vitest-environment jsdom
// The panel "More filters" (T-559) in the whole app on the fake server: its fields, the
// chips, the address, and the row "Advanced search" that ends the list of proposals.
import { act, cleanup, fireEvent, render, type RenderResult } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import App from "@/App";
import { entry, newServer, stubFetch } from "@/lib/fakeServer";

const advance = (ms = 0): Promise<void> => act(async () => {
  await vi.advanceTimersByTimeAsync(ms);
});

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
  stubFetch(newServer([
    entry("T-1", { status: "done", commits: ["b1fa970"], title: "old lantern" }),
    entry("T-2", { title: "open lantern" }),
  ]));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const open = async (hash = "#/list"): Promise<RenderResult> => {
  location.hash = hash;
  const v = render(<App />);
  await advance(20);
  return v;
};
const click = async (el: Element): Promise<void> => {
  await act(async () => {
    fireEvent.click(el);
  });
  await advance(20);
};
const key = async (el: Element | Window, k: string, o: KeyboardEventInit = {}): Promise<void> => {
  await act(async () => {
    fireEvent.keyDown(el, { key: k, ...o });
  });
  await advance(20);
};
const type = async (box: HTMLInputElement, text: string): Promise<void> => {
  await act(async () => {
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: text } });
  });
};
const $ = <T extends Element = HTMLElement>(q: string): T => document.querySelector(q) as T;
const button = (text: string): HTMLButtonElement =>
  [...document.querySelectorAll("button")].find((b) => b.textContent === text) as HTMLButtonElement;
const header = (): HTMLInputElement => $<HTMLInputElement>("header input");
const box = (id: string): HTMLInputElement => $<HTMLInputElement>(`#more-${id}`);
const panel = (): HTMLElement => $('[data-slot="popover-content"]');
const rows = (): (string | null)[] =>
  [...document.querySelectorAll("tbody [data-row]")].map((r) => r.getAttribute("data-row"));
const chips = (): string[] => [...document.querySelectorAll("[data-filter]")].map((c) => c.textContent ?? "");
const row = (): HTMLElement => $('[role="option"][data-advanced]');

describe("the panel", () => {
  test("stands closed; opens with the focus in the first field; typing narrows, after a word that it looks", async () => {
    const v = await open();
    expect(panel()).toBeNull();
    await click(button("More filters"));
    expect(document.activeElement).toBe(box("commit"));
    expect(box("from").type).toBe("date");
    expect(box("to").type).toBe("date");
    expect(["commit", "file", "linked"].map((k) => box(k).placeholder)).toEqual([
      "start of its hash", "part of its path", "an id, such as T-12",
    ]);
    await type(box("commit"), "b1f");
    expect(v.getByRole("status").textContent).toBe("searching..."); // not "no entry fits"
    expect($("[data-none]")).toBeNull();
    await advance(300); // the server knows the commits
    expect(rows()).toEqual(["T-1"]); // done, shown without a status choice
    expect(location.hash).toBe("#/list?commit=b1f");
    expect(chips()).toEqual(["commit: b1f \u2715"]);
    await type(box("linked"), "T-9");
    expect(rows()).toEqual([]);
  });

  test("Esc closes the panel only, not the detail pane", async () => {
    await open("#/list?e=T-2");
    await click(button("More filters"));
    await key(box("commit"), "Escape");
    expect(panel()).toBeNull();
    expect(location.hash).toBe("#/list?e=T-2");
  });

  test("Match ids only and whole ids: in the panel, not in the header, each as a chip", async () => {
    await open();
    expect($("header [aria-pressed]")).toBeNull();
    await click(button("More filters"));
    expect(button("whole ids")).toBeUndefined();
    await click(button("Match ids only"));
    expect(button("Match ids only").getAttribute("aria-pressed")).toBe("true");
    expect(header().placeholder).toBe("id or label prefixes");
    expect(chips()).toEqual(["ids only \u2715"]);
    await click(button("whole ids"));
    expect(header().placeholder).toBe("whole ids and labels");
    expect(chips()).toEqual(["ids only: whole ids \u2715"]);
    expect(location.hash).toBe("#/list?idonly=1&exact=1");
    await click($('[data-filter="ids"]'));
    expect(location.hash).toBe("#/list");
  });
});

describe("chips and clear", () => {
  test.each(["notes", "inbox"])("ids only stands on the %s tab too, and can be taken off there", async (tab) => {
    await open(`#/${tab}?q=lantern&idonly=1&exact=1`);
    expect(chips()).toEqual(["ids only: whole ids \u2715"]);
    await click($('[data-filter="ids"]'));
    expect(location.hash).toBe(`#/${tab}?q=lantern`);
    cleanup();
    await open(`#/${tab}?idonly=1`);
    await click(button("clear"));
    expect(location.hash).toBe(`#/${tab}`);
  });

  test("a blank alone is no filter", async () => {
    await open("#/list?commit=%20&file=%20&linked=%20");
    expect(chips()).toEqual([]);
    expect(rows()).toEqual(["T-2"]); // the open list, as without any filter
  });

  test("the panel does not come back by itself after a tab without the filter row", async () => {
    await open();
    await click(button("More filters"));
    await act(async () => {
      location.hash = "#/notes";
    });
    await advance(20);
    await act(async () => {
      location.hash = "#/board";
    });
    await advance(20);
    expect(button("More filters")).toBeDefined();
    expect(panel()).toBeNull();
  });

  const all = "#/list?commit=b1&file=a.py&linked=T-2&from=2026-12-01&to=2026-12-22";

  test("one chip for each field, one for the days; its x empties that field", async () => {
    await open(all);
    expect(chips()).toEqual([
      "file: a.py \u2715", "commit: b1 \u2715", "linked to: T-2 \u2715",
      "created: 2026-12-01 to 2026-12-22 \u2715",
    ]);
    await click($('[data-filter="created"]'));
    expect(location.hash).toBe("#/list?file=a.py&commit=b1&linked=T-2");
    await click($('[data-filter="commit"]'));
    await click($('[data-filter="linked"]'));
    expect(location.hash).toBe("#/list?file=a.py");
  });

  test("one day alone", async () => {
    await open("#/list?from=2026-12-01");
    expect(chips()).toEqual(["created: from 2026-12-01 \u2715"]);
    cleanup();
    await open("#/board?to=2026-12-01"); // the row stands on the other tabs too
    expect(chips()).toEqual(["created: to 2026-12-01 \u2715"]);
  });

  test("clear empties all of them", async () => {
    await open(`${all}&idonly=1&exact=1`);
    await click(button("clear"));
    expect(location.hash).toBe("#/list");
    expect(chips()).toEqual([]);
  });

  test("nothing fits: a line and a button; no line without a filter", async () => {
    const v = await open("#/list?commit=ffff");
    expect(v.container.textContent).toContain("no entry fits these filters");
    await click($("[data-none] button"));
    expect(location.hash).toBe("#/list");
    expect(v.container.textContent).not.toContain("no entry fits these filters");
    await type(header(), "zzzz");
    expect(rows()).toEqual([]);
    expect(v.container.textContent).not.toContain("no entry fits these filters");
  });

  test("the file link of a pane empties the fields", async () => {
    stubFetch(newServer([
      entry("T-1", { files: [{ path: "a.ts", old: "", status: "M", add: 1, del: 0, commit: "" }] }),
    ]));
    await open("#/list?e=T-1&commit=&linked=T-9&from=2026-12-01&idonly=1");
    await click($('[title="list every entry that touched this file"]'));
    expect(location.hash).toBe("#/list?status=all&file=a.ts&whole=1&e=T-1");
  });
});

describe("the row Advanced search", () => {
  test("Down and Enter: plain text stays in the field, the panel opens on the list", async () => {
    await open("#/board?owner=x");
    await type(header(), "lantern");
    expect(row().textContent).toBe("Advanced search");
    for (let i = 0; i < 5; i++) await key(header(), "ArrowDown");
    expect(header().getAttribute("aria-activedescendant")).toBe(row().id);
    expect(row().getAttribute("aria-selected")).toBe("true");
    await key(header(), "Enter");
    expect(location.hash).toBe("#/list?owner=x&q=lantern");
    expect(panel()).not.toBeNull();
    expect(document.activeElement).toBe(box("commit"));
    expect($('[role="listbox"]')).toBeNull();
  });

  test("a hash goes into the field commit, the panel stays shut; by mouse, also at no match", async () => {
    await open();
    await type(header(), "b1fa970");
    expect(row().textContent).toBe("Advanced search: commit b1fa970");
    await advance(250);
    expect($("[data-proposals]").textContent).toContain("no match");
    await click(row());
    expect(location.hash).toBe("#/list?commit=b1fa970");
    expect(header().value).toBe("");
    expect(panel()).toBeNull();
    expect(chips()).toEqual(["commit: b1fa970 \u2715"]);
    await advance(300);
    expect(rows()).toEqual(["T-1"]);
  });

  test("a path goes into the field file, the panel stays shut", async () => {
    await open();
    await type(header(), "vectors.py");
    expect(row().textContent).toBe("Advanced search: file vectors.py");
    await click(row());
    expect(location.hash).toBe("#/list?file=vectors.py");
    expect(panel()).toBeNull();
  });

  test("Enter without a mark does what it did", async () => {
    await open();
    await type(header(), "lantern");
    await key(header(), "Enter");
    expect(location.hash).toBe("#/list?q=lantern");
    expect(panel()).toBeNull();
  });

  test("in Ctrl/Cmd-K: the dialog and the trace layer close; the panel opens for plain text only", async () => {
    for (const [text, hash, opened] of [["zzzz", "#/list?q=zzzz", true], ["b1fa970", "#/list?commit=b1fa970", false]] as const) {
      await open("#/overview?trace=T-1");
      await key(window, "k", { ctrlKey: true });
      await type($<HTMLInputElement>('[aria-label="search"]'), text);
      await click(row());
      await advance(500);
      expect(location.hash).toBe(hash);
      expect($('[data-slot="dialog-content"]')).toBeNull();
      expect(panel() !== null).toBe(opened);
      if (opened) expect(document.activeElement).toBe(box("commit"));
      cleanup();
    }
  });

  test("in Ctrl/Cmd-K with no entry: Down reaches the row, Enter opens it", async () => {
    await open();
    await key(window, "k", { ctrlKey: true });
    const input = $<HTMLInputElement>('[aria-label="search"]');
    await type(input, "zzzz");
    await key(input, "Enter"); // nothing marked: nothing happens
    expect($('[data-slot="dialog-content"]')).not.toBeNull();
    await key(input, "ArrowDown");
    await key(input, "Enter");
    expect(location.hash).toBe("#/list?q=zzzz");
    expect(panel()).not.toBeNull();
  });

  test("not on the notes and inbox tabs", async () => {
    for (const tab of ["notes", "inbox"]) {
      await open(`#/${tab}`);
      await key(window, "k", { ctrlKey: true });
      await type($<HTMLInputElement>('[aria-label="search"]'), "lantern");
      expect(row()).toBeNull();
      cleanup();
    }
  });
});
