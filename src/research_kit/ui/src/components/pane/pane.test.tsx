// @vitest-environment jsdom
// DOM tests (DB-187) of what the static-render tests cannot see: a typed note draft that
// has to survive a live reload (DB-121), and a column sort click in the notes table (DB-125).
import { act, cleanup, fireEvent, render, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "@/App";
import { EntryPane } from "@/components/pane/EntryPane";
import { EntryIndex, IdLink } from "@/components/shared/IdLink";
import { NotesTab } from "@/components/notes/Notes";
import { entry, inIndex, listed, newServer, opened, stubFetch, traced, type World } from "@/lib/fakeServer";
import { noteGroups } from "@/components/notes/Notes";
import { neighbour } from "@/lib/list";
import { TABS } from "@/lib/route";
import type { Ev, FullEntry, Note } from "@/lib/types";
import { POLL_MS } from "@/useLedger";

// the detail pane of a loaded entry
const paneFor = (world: World, id: string): HTMLElement => {
  const p = opened(world, id);
  return render(inIndex(p.ledger.entries, <EntryPane {...p} />)).container;
};

beforeEach(() => {
  vi.useFakeTimers();
  Element.prototype.scrollIntoView = (): void => {};
  location.hash = "";
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("a typed note draft survives a live reload in which the entry gets its first file trace (DB-121)", async () => {
  const server = newServer([entry("T-1")]);
  stubFetch(server);
  location.hash = "#/T-1";
  const v = render(<App />);
  await act(async () => {});
  const draft = v.getByLabelText("new note on T-1") as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: "half a thought" } });
  expect(draft.value).toBe("half a thought");
  expect(v.queryByRole("tab", { name: "Diff" })).toBeNull(); // no trace yet: no tab list

  // the entry gets a branch and a commit; the stamp of the ledger moves
  server.ledger = {
    ...server.ledger,
    entries: [entry("T-1", { branch: "t/T-1", commits: ["abc1234"], files: [{ path: "a.py", old: "", status: "A", add: 1, del: 0, commit: "abc1234" }] })],
  };
  server.head = { ledger: "2", notes: "1" };
  await act(async () => {
    await vi.advanceTimersByTimeAsync(POLL_MS);
  });

  expect(server.calls["/api/entries"]).toBe(2); // the reload did happen
  expect(v.getByRole("tab", { name: "Diff" })).toBeTruthy(); // and the pane shows the trace
  const after = v.getByLabelText("new note on T-1") as HTMLTextAreaElement;
  expect(after).toBe(draft); // the same element: the pane did not remount
  expect(after.value).toBe("half a thought");

  // the Diff tab: asked when opened; no answer is said, with a button to ask again
  const press = async (el: Element): Promise<void> => {
    fireEvent.mouseDown(el);
    fireEvent.click(el);
    await act(async () => {});
  };
  await press(v.getByRole("tab", { name: "Diff" }));
  expect(v.getByRole("alert").textContent).toContain("could not load diff");
  await press(v.getByRole("button", { name: "try again" }));
  expect(server.calls["/api/diff?id=T-1"]).toBe(2);
  expect(v.getByLabelText("new note on T-1")).toBe(draft);
});

test("the head of an entry says what to check again, with links; finished work has the quiet words only (T-906)", () => {
  const world = {
    repo: "/r", types: { task: "T" }, events: [],
    entries: [
      entry("D-1", { type: "decision", status: "superseded" }), entry("D-2", { type: "decision", status: "done" }),
      entry("T-1", { check_again: "check again: D-1 was replaced by D-2", gone: ["D-1"] }),
      entry("T-2", { status: "done", check_again: "its basis D-1 was replaced" }), entry("T-3"),
    ],
  };
  const pane = (id: string): HTMLElement => paneFor(world, id);
  const sign = pane("T-1").querySelector("[data-again]") as HTMLElement;
  expect(sign.textContent).toBe("check again: D-1 was replaced by D-2");
  expect(linksIn(sign)).toEqual(["D-1", "D-2"]);
  const quiet = pane("T-2");
  expect(quiet.querySelector("[data-again]")).toBeNull();
  expect(quiet.textContent).toContain("its basis D-1 was replaced");
  expect(pane("T-3").textContent).not.toContain("D-1 was replaced");
});

// T-545: the history of T-1, one table row per event: [time, who and what, the fields]
const historyOf = (...events: Partial<Ev>[]): HTMLElement[] => {
  const es = [entry("T-1"), entry("D-1", { type: "decision" }), entry("S-1", { type: "stage" })];
  const own = events.map((v): Ev => ({
    ts: "2026-11-27T10:00:00+01:00", who: "lead", ev: "set", id: "T-1", f: {}, ...v,
  }));
  const c = paneFor({ repo: "/r", types: { task: "T" }, entries: es, events: own }, "T-1");
  return [...c.querySelectorAll<HTMLElement>("tbody tr")];
};
const linksIn = (el: Element): (string | null)[] => [...el.querySelectorAll("a")].map((a) => a.textContent);

test("history: an `add` repeats the entry above it, so its fields are folded", () => {
  const [add] = historyOf({ ev: "add", f: { type: "task", title: "read D-1", status: "open", links: ["D-1"] } });
  expect(add.textContent).toMatch(/^2026-11-27 \d\d:00lead added\s*show 4 fields$/);
  const b = within(add).getByRole("button", { name: "show 4 fields" });
  expect(b.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(b);
  expect(b.getAttribute("aria-expanded")).toBe("true");
  expect(b.classList.contains("underline")).toBe(true); // between names of fields: told from them by its line
  expect([...add.querySelectorAll("[data-field]")].map((x) => x.textContent)).toEqual([
    "type task", "title read D-1", "status open", "links D-1",
  ]);
  expect(linksIn(add)).toEqual(["D-1"]); // the link, not the id in the title
  fireEvent.click(b);
  expect(add.querySelector("[data-field]")).toBeNull();
});

test("history: up to four fields of a change stand there at once, more are folded", () => {
  const rows = historyOf(
    { f: { a: "1", b: "2", c: "3", d: "4" } },
    { f: { a: "1", b: "2", c: "3", d: "4", e: "5" } },
  );
  expect(rows.map((r) => r.querySelectorAll("[data-field]").length)).toEqual([4, 0]);
  expect(within(rows[0]).queryByRole("button")).toBeNull();
  expect(within(rows[1]).getByRole("button").textContent).toBe("show 5 fields");
});

test("history: what an event did is a word; an id is a link only where it is the value", () => {
  const rows = historyOf(
    { who: "exp36", did: "started", f: { status: "running" } }, { f: { note: "as D-1 says", stage: "S-1", why_from: "D-1, S-1" } },
    { did: "finished", f: { status: "done" } }, { ev: "renumber", f: { to: "T-9" } },
  );
  const what = ["exp36 started", "lead changed", "lead finished", "lead renumbered"];
  rows.forEach((r, i) => expect(r.textContent).toContain(what[i]));
  expect(linksIn(rows[1])).toEqual(["S-1", "D-1", "S-1"]);
});

test("history: a long value is cut, its rest is one click away", () => {
  const [r] = historyOf({ f: { note: "word ".repeat(40) + "end" } });
  expect(r.textContent).not.toContain("end");
  const b = within(r).getByRole("button", { name: "show more" });
  expect(b.classList.contains("block")).toBe(false); // at the cut end of the text
  fireEvent.click(b);
  expect(r.textContent).toContain("end");
  // note 9: the way back has a line of its own; the same button, so the keyboard stays on it
  expect(within(r).getByRole("button", { name: "show less" })).toBe(b);
  expect(b.classList.contains("block")).toBe(true);
  expect(b.classList.contains("underline")).toBe(true);
  expect(b.getAttribute("aria-expanded")).toBe("true");
  // what is open in a row does not change its shade: every second one has it
  expect(r.className).not.toContain("has-aria-expanded:bg-muted/50");
});

// T-545, note 10: the lists of linked entries, refs and files are tables
const paneOf = (es: FullEntry[]): HTMLElement => {
  const server = newServer(es);
  stubFetch(server); // the text of a linked entry is asked for when its row is opened
  return paneFor(server.ledger, "T-1");
};
const click = (b: HTMLElement): Promise<void> => act(async () => void fireEvent.click(b));
const section = (c: HTMLElement, name: string): HTMLElement =>
  within(c).getByRole("heading", { name }).parentElement as HTMLElement;
const cellsOf = (el: Element): Element[][] => [...el.querySelectorAll("tbody tr")].map((tr) => [...tr.children]);

const LINKED = [
  entry("T-1", { links: ["T-10", "D-2", "X-9", "T-9"] }), entry("T-9", { title: "nine", desc: "why nine", note: "sha ok" }),
  entry("T-10", { title: "ten, see D-2" }), entry("D-2", { type: "decision", title: "two", status: "done", note: "PASS on tip" }),
];

test("links: ids in a column by type, then by number; status, title and the opened description beside it", async () => {
  const rows = cellsOf(section(paneOf(LINKED), "links"));
  expect(rows.map((r) => r.length)).toEqual([2, 2, 2, 2]);
  expect(rows.map((r) => r[0].querySelector("a")?.textContent ?? r[0].textContent)).toEqual(["D-2", "T-9", "T-10", "X-9 unknown"]);
  expect(rows.map((r) => r[1].textContent)).toEqual(["done two", "open nine", "open ten, see D-2", ""]);
  const b = within(rows[1][0] as HTMLElement).getByRole("button", { name: "show description of T-9" });
  expect([b.getAttribute("aria-expanded"), b.title]).toEqual(["false", "show description"]);
  await click(b);
  expect([b.getAttribute("aria-expanded"), b.title]).toEqual(["true", "hide description"]);
  expect(rows[1][1].textContent).toBe("open ninewhy nine"); // for people; the agent's note is not repeated here
  expect(rows[1][0].textContent).not.toContain("why nine");
  await click(b);
  expect(rows[1][1].textContent).toBe("open nine");
});

test("links: an entry without a description opens the agent's note, and says that it is one", async () => {
  const [two] = cellsOf(section(paneOf(LINKED), "links"));
  const b = within(two[0] as HTMLElement).getByRole("button", { name: "show agent note of D-2" });
  expect(b.title).toBe("show agent note");
  await click(b);
  expect(two[1].textContent).toBe("done twoagent note PASS on tip");
});

test("links: an entry with neither text has no arrow, its id stands in line with the others", () => {
  const rows = cellsOf(section(paneOf(LINKED), "links"));
  expect(rows.map((r) => r[0].querySelectorAll("button").length)).toEqual([1, 1, 0, 0]);
  expect(new Set(rows.map((r) => r[0].firstElementChild?.className)).size).toBe(1); // the arrow's place, also when empty
});

test("the card of an id: the description, else the agent's note, marked; with neither no text", async () => {
  vi.stubGlobal("ResizeObserver", class {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  });
  const card = async (o: Partial<FullEntry>, failEntry = 0): Promise<string> => {
    const e = entry("T-9", { title: "nine", ...o });
    stubFetch({ ...newServer([e]), failEntry });
    const v = render(
      <EntryIndex.Provider value={{ entries: new Map([[e.id, listed(e)]]), codes: new Map(), labels: new Map() }}>
        <IdLink id="T-9" />
      </EntryIndex.Provider>,
    );
    fireEvent.pointerEnter(v.getByRole("link"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(400);
    });
    const text = document.querySelector('[data-slot="hover-card-content"]')?.textContent ?? "no card";
    cleanup();
    return text;
  };
  const head = "T-9taskopennineowner x · stage -";
  expect(await card({ desc: "why nine", note: "sha ok" })).toBe(head + "why nine");
  expect(await card({ note: "sha ok" })).toBe(head + "agent note sha ok");
  expect(await card({})).toBe(head);
  expect(await card({ desc: "x".repeat(300) })).toBe(head + "x".repeat(200) + "…");
  expect(await card({ desc: "why nine" }, 1)).toContain("entry read failed"); // in the place of the text
});

test("linked from: the same table, in the same order", () => {
  const c = paneOf([
    entry("T-10", { links: ["T-1"], title: "ten" }), entry("T-1"), entry("T-2", { links: ["T-1"], title: "two" }),
    entry("D-3", { type: "decision", links: ["T-1"], title: "three" }),
  ]);
  expect(cellsOf(section(c, "linked from")).map((r) => r[0].querySelector("a")?.textContent)).toEqual(["D-3", "T-2", "T-10"]);
});

test("refs and files: a row each", () => {
  const file = { old: "", status: "A" as const, add: 1, del: 0, commit: "" };
  const c = paneOf([entry("T-1", { refs: ["a/b.md", "c.md"], files: [{ ...file, path: "x.ts" }, { ...file, path: "y.ts" }] })]);
  expect(cellsOf(section(c, "refs")).map((r) => r.map((x) => x.textContent))).toEqual([["a/b.md"], ["c.md"]]);
  expect(cellsOf(section(c, "Files")).map((r) => r.map((x) => x.textContent))).toEqual([["Ax.ts+1 -0"], ["Ay.ts+1 -0"]]);
});

// T-545, note 8: no value is printed as JSON. The text of the one field that an event wrote.
const field = (f: Record<string, unknown>): HTMLElement =>
  historyOf({ f }).at(-1)?.querySelector("[data-field]") as HTMLElement;

test("value: a list of ids is links side by side, by type, then by number", () => {
  const f = field({ links: ["T-1", "D-1404", "S-1", "D-1"] });
  expect(f.textContent).toBe("links D-1, D-1404 unknown, S-1, T-1");
  expect(linksIn(f)).toEqual(["D-1", "S-1", "T-1"]);
});

test("value: a path is copied by a click, one a line; an address is a link, no other scheme is", async () => {
  const writeText = vi.fn(async () => {});
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const url = "https://example.org/a?b=1";
  const f = field({ refs: ["pm/notes/a b.md", "README.md", url, "javascript:alert(1)", "data:text/html,x"] });
  const paths = within(f).getAllByRole("button");
  expect(paths.map((b) => b.textContent)).toEqual(["pm/notes/a b.md", "README.md", "javascript:alert(1)", "data:text/html,x"]);
  const [a, ...others] = f.querySelectorAll("a");
  expect([a.textContent, a.getAttribute("href"), a.target, a.rel]).toEqual([url, url, "_blank", "noopener noreferrer"]);
  expect(others).toEqual([]);
  expect(paths[1].parentElement?.textContent).not.toContain("a b.md"); // a line of its own
  fireEvent.click(paths[0]);
  await act(async () => {});
  expect(writeText).toHaveBeenCalledWith("pm/notes/a b.md");
  expect(within(f).getAllByText("copied").length).toBe(1);
});

test("value: files, commits, nothing, yes and no, numbers and any other object are words", () => {
  const file = { path: "a/New.ts", old: "", status: "A", add: 10, del: 0, commit: "5b11ed3" };
  const moved = { path: "a/b.ts", old: "a/a.ts", status: "R", add: 1, del: 1, commit: "" };
  const said: [unknown, string][] = [
    [["5b11ed3", "0f9b5e7"], "5b11ed3, 0f9b5e7"], // in their order: the order of the work
    [[file], "Aa/New.ts+10 -05b11ed3"], [[moved], "Ra/a.ts -> a/b.ts+1 -1"],
    [[], "none"], ["", "none"], [null, "none"], [{}, "none"],
    [true, "yes"], [false, "no"], [3, "3"], [0, "0"],
    [{ path: "a.ts", old: "", commit: "5b11ed3" }, "path a.ts, old none, commit 5b11ed3"], // an older kit's file
    [{ by: "D-1", at: { line: 3, sure: true } }, "by D-1, at line 3, sure yes"],
    [["two words", "and three more"], "two wordsand three more"], [[1, 2], "12"],
  ];
  for (const [v, want] of said) {
    const s = field({ x: v }).textContent;
    expect(s, JSON.stringify(v)).toBe("x " + want);
    cleanup();
  }
});

test("value: a long list is cut, its rest is one click away", () => {
  const f = field({ refs: Array.from({ length: 12 }, (_, i) => `notes/${i}.md`) });
  expect(f.textContent).not.toContain("notes/11.md");
  fireEvent.click(within(f).getByRole("button", { name: "show 7 more" }));
  expect(f.textContent).toContain("notes/11.md");
  expect(within(f).getByRole("button", { name: "show fewer" })).toBeTruthy();
});

test("value: HTML in a list, a path or an object stays text", () => {
  const evil = '<img src=x onerror="boom()"><b>bold</b>';
  const f = historyOf({ f: {
    refs: [evil, `https://example.org/${evil}`, "a/" + evil], links: [evil],
    files: [{ path: evil, old: evil, status: "R", add: 1, del: 1, commit: evil }], x: { [evil]: evil },
  } })[0];
  expect(f.querySelector("img, b")).toBeNull();
  expect(f.querySelector("a")).toBeNull(); // blanks in it: no address
  expect(f.textContent?.split(evil).length).toBe(10);
});

test("value: the timeline log draws it the same way", async () => {
  const server = newServer([entry("T-1"), entry("D-1", { type: "decision" })]);
  const f = { links: ["T-1", "D-1"], refs: ["a/b.md"], stage: "" };
  server.ledger.events = [{ ts: "2026-11-27T10:00:00+01:00", who: "lead", ev: "set", id: "T-1", f }];
  stubFetch(server);
  location.hash = "#/timeline";
  const v = render(<App />);
  await act(async () => {});
  expect(v.container.textContent).toContain("links=D-1, T-1refs=a/b.mdstage=none");
  expect(v.getByRole("button", { name: "a/b.md" })).toBeTruthy();
});

test("the refs of an entry: a path is copied by a click, an address is a link", () => {
  const v = within(paneOf([entry("T-1", { refs: ["a/b.md:12", "http://127.0.0.1/x"] })]));
  expect(v.getByRole("button", { name: "a/b.md:12" }).title).toBe("copy path");
  expect(v.getByRole("link", { name: "http://127.0.0.1/x" }).getAttribute("rel")).toBe("noopener noreferrer");
});

const note = (id: string, author: string, text: string, created: string): Note => ({
  id, text, links: [], author, created, updated: created, history: [],
});
const ROWS = [
  note("N-3", "mia", "c", "2026-11-27T12:00:00+01:00"),
  note("N-1", "zed", "a", "2026-11-27T10:00:00+01:00"),
  note("N-2", "abe", "b", "2026-11-27T11:00:00+01:00"),
];
const noop = (): void => {};

test("a notes column header click sorts: ascending, descending, then the incoming order (DB-125)", () => {
  // N-10 is there so that the id column's sort by value differs from a sort by text
  const rows = [...ROWS, note("N-10", "kim", "j", "2026-11-27T09:00:00+01:00")];
  const v = render(<NotesTab rows={rows} total={4} error={null} selected={null} onSelect={noop} onStep={noop} />);
  const ids = (): string[] =>
    [...v.container.querySelectorAll("tr[data-row]")].map((r) => r.getAttribute("data-row") ?? "");
  const th = (name: string): HTMLElement => v.getByRole("columnheader", { name: new RegExp(name) });
  const click = (name: string): void => {
    fireEvent.click(within(th(name)).getByRole("button"));
  };

  expect(ids()).toEqual(["N-3", "N-1", "N-2", "N-10"]);
  expect(th("author").getAttribute("aria-sort")).toBe("none");

  click("author");
  expect(th("author").getAttribute("aria-sort")).toBe("ascending");
  expect(ids()).toEqual(["N-2", "N-10", "N-3", "N-1"]); // abe, kim, mia, zed

  click("author");
  expect(th("author").getAttribute("aria-sort")).toBe("descending");
  expect(ids()).toEqual(["N-1", "N-3", "N-10", "N-2"]); // zed, mia, kim, abe

  click("author");
  expect(th("author").getAttribute("aria-sort")).toBe("none");
  expect(ids()).toEqual(["N-3", "N-1", "N-2", "N-10"]);

  click("id"); // another column: numbers by value, N-2 before N-10 (by text N-10 would come first)
  expect(th("id").getAttribute("aria-sort")).toBe("ascending");
  expect(th("author").getAttribute("aria-sort")).toBe("none");
  expect(ids()).toEqual(["N-1", "N-2", "N-3", "N-10"]);
});

test("a hand-sorted notes table hands App the shown order, so the pane steps by it after a remove (DB-190)", () => {
  const shown = { current: [] as string[] };
  const v = render(<NotesTab rows={ROWS} total={3} error={null} shown={shown} selected={null} onSelect={noop} onStep={noop} />);
  expect(shown.current).toEqual(["N-3", "N-1", "N-2"]);
  fireEvent.click(within(v.getByRole("columnheader", { name: /author/ })).getByRole("button"));
  expect(shown.current).toEqual(["N-2", "N-3", "N-1"]); // abe, mia, zed
  // App removes N-2: the pane moves to the next shown row, N-3 (the default order would give N-1)
  expect(neighbour(shown.current.map((id) => ({ id })), "N-2")).toBe("N-3");
});

// App with the notes ROWS on the fake server; `confirm` says yes to a remove
const appWithNotes = async (hash: string): Promise<ReturnType<typeof render>> => {
  const server = newServer([entry("T-1")]);
  server.notes = { notes: ROWS, inbox: [] };
  stubFetch(server);
  vi.stubGlobal("confirm", () => true);
  location.hash = hash;
  const v = render(<App />);
  await act(async () => {});
  return v;
};
const removeFromPane = async (v: ReturnType<typeof render>): Promise<void> => {
  await act(async () => {
    fireEvent.click(v.getByRole("button", { name: "remove" }));
  });
};

test("App: a removed note's pane moves to the next row of the table as sorted by hand (DB-190, DB-198)", async () => {
  const v = await appWithNotes("#/notes?e=N-2");
  fireEvent.click(within(v.getByRole("columnheader", { name: /author/ })).getByRole("button")); // abe, mia, zed
  await removeFromPane(v);
  // N-3 follows N-2 in the sorted table; the default order (newest first) would give N-1
  expect(location.hash).toContain("e=N-3");
});

test("App: a removed note's pane steps by the default order when the notes table is not mounted (DB-198)", async () => {
  // grouped by item: the table is not up, so nothing filled the shown order
  const v = await appWithNotes("#/notes?group=item&e=N-2");
  await removeFromPane(v);
  expect(location.hash).toContain("e=N-1"); // newest first: N-3, N-2, N-1
});

test("App: after a failed notes reload in item grouping a removed note's pane steps by the default order (DB-210)", async () => {
  // NotesTab shows its load error there and fills no shown order: tableUp must be false
  const server = newServer([entry("T-1")]);
  server.notes = { notes: ROWS, inbox: [] };
  stubFetch(server);
  vi.stubGlobal("confirm", () => true);
  location.hash = "#/notes?group=item&e=N-2";
  const v = render(<App />);
  await act(async () => {});
  server.head = { ledger: "1", notes: "2" };
  server.failNotes = 1;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(POLL_MS);
  });
  expect(server.failNotes).toBe(0); // the reload ran and failed
  await removeFromPane(v);
  expect(location.hash).toContain("e=N-1"); // newest first: N-3, N-2, N-1; not a closed pane
});

test("a stage's pane lists the notes on its entries too, marked with the entry's type and id, as the row count does (D-340, DB-204)", async () => {
  const server = newServer([
    entry("S-8", { type: "stage", title: "08-x" }),
    entry("T-8", { stage: "S-8" }),
    entry("T-9", { stage: "S-7" }),
    entry("DB-4", { type: "debt", stage: "S-8" }),
    entry("D-4", { type: "decision", stage: "S-8" }),
  ]);
  const nt = (id: string, links: string[]): Note => ({ ...note(id, "mia", id, "2026-11-27T10:00:00+01:00"), links });
  server.notes = {
    notes: [nt("N-1", ["T-8"]), nt("N-2", ["S-8"]), nt("N-3", ["T-9"]), nt("N-4", ["DB-4"]), nt("N-5", ["D-4"])],
    inbox: [],
  };
  stubFetch(server);
  location.hash = "#/S-8";
  const v = render(<App />);
  await act(async () => {});
  const sect = v.container.querySelector("[data-notes]") as HTMLElement;
  const lis = [...sect.querySelectorAll("li[data-note]")];
  expect(lis.map((li) => li.getAttribute("data-note"))).toEqual(["N-1", "N-2", "N-4", "N-5"]); // not N-3: a task of S-7
  const text = (id: string): string => lis.find((li) => li.getAttribute("data-note") === id)?.textContent ?? "";
  expect(text("N-1")).toContain("task T-8"); // marked with the id and the type of the entry (DB-210)
  expect(text("N-4")).toContain("debt DB-4");
  expect(text("N-4")).not.toContain("task");
  expect(text("N-5")).toContain("decision D-4");
  expect(text("N-5")).not.toContain("task");
  expect(text("N-2")).not.toMatch(/task|debt|decision/); // a note on the stage itself is not
  expect(lis.length).toBe(noteGroups(server.notes.notes, new Map(server.ledger.entries.map((e) => [e.id, e])), {}).rows.find((r) => r.id === "S-8")?.n);
});

// DB-310: a note begun and not sent stays with its entry, in the pane and in the trace
// layer alike, until it is stored
test("a note begun is still there after other entries, and in the trace layer, until it is stored (DB-310)", async () => {
  const server = newServer([entry("T-71"), entry("T-72")]);
  server.traces["T-71"] = traced("T-71");
  stubFetch(server);
  const page = "#/list?status=all&e=T-71";
  location.hash = page;
  const v = render(<App />);
  await act(async () => {});
  const go = (hash: string): Promise<void> => act(async () => {
    location.hash = hash;
    await vi.advanceTimersByTimeAsync(20);
  });
  const note = (id: string, scope: HTMLElement = v.container): HTMLTextAreaElement =>
    within(scope).getByLabelText(`new note on ${id}`) as HTMLTextAreaElement;
  const away = async (): Promise<void> => {
    await go("#/list?status=all&e=T-72");
    await go(page);
  };
  fireEvent.change(note("T-71"), { target: { value: "half a thought" } });
  await go("#/list?status=all&e=T-72");
  expect(note("T-72").value).toBe("");
  await go(page);
  expect(note("T-71").value).toBe("half a thought");

  // the layer shows the same entry: the same text, and what is typed there is the pane's too
  await go(`${page}&trace=T-71&te=T-71`);
  const layer = v.getByRole("dialog", { name: "Trace of T-71" });
  expect(note("T-71", layer).value).toBe("half a thought");
  fireEvent.change(note("T-71", layer), { target: { value: "half a thought, more" } });
  await go(page); // closed: the pane behind was mounted all along
  expect(note("T-71").value).toBe("half a thought, more");

  const send = (): Promise<void> => act(async () => {
    fireEvent.submit(note("T-71").closest("form") as HTMLFormElement);
    await vi.advanceTimersByTimeAsync(20);
  });
  server.down = true; // storing fails: the text stays
  await send();
  await away();
  expect(note("T-71").value).toBe("half a thought, more");
  server.down = false;
  await send();
  expect(server.notes.notes.map((n) => n.text)).toEqual(["half a thought, more"]);
  expect(note("T-71").value).toBe("");
  await away();
  expect(note("T-71").value).toBe("");

  // the page stays open and another project answers at its address: a text begun here is
  // not shown on the entry with the same number there
  fireEvent.change(note("T-71"), { target: { value: "about this project" } });
  server.ledger = { ...server.ledger, repo: "/another" };
  server.head = { ledger: "2", notes: "2" };
  await act(async () => {
    await vi.advanceTimersByTimeAsync(POLL_MS);
  });
  await away();
  expect(note("T-71").value).toBe("");
});

// DB-313 point 1: the link beside a file lists that file's entries; a typed part of a path
// goes on finding parts
test("\"entries\" beside a file finds exactly this path, the File field finds parts of one (DB-313)", async () => {
  const file = (path: string): FullEntry["files"] => [{ path, old: "", status: "M", add: 1, del: 0, commit: "" }];
  const server = newServer([
    entry("T-1", { files: file("README.md") }),
    entry("T-2", { files: file("docs/README.md") }),
    entry("T-3", { refs: ["README.md:12"] }),
    entry("T-4", { refs: ["docs/README.md"] }),
  ]);
  stubFetch(server);
  location.hash = "#/list?status=all&e=T-1";
  const v = render(<App />);
  await act(async () => {});
  const shown = (): string[] =>
    [...v.container.querySelectorAll("[data-row]")].map((r) => r.getAttribute("data-row") as string).sort();
  const pause = (): Promise<unknown> => act(() => vi.advanceTimersByTimeAsync(300)); // the server is asked then
  await click(v.getByRole("button", { name: "entries" }));
  await pause();
  expect(shown()).toEqual(["T-1", "T-3"]);
  const chip = (): string | null | undefined => v.container.querySelector('[data-filter="file"]')?.textContent;
  expect(chip()).toContain("only this file: README.md");
  await act(async () => {
    fireEvent.click(v.getByRole("button", { name: /^More filters/ }));
  });
  fireEvent.change(v.getByLabelText("File"), { target: { value: "README.m" } });
  await pause();
  expect(shown()).toEqual(["T-1", "T-2", "T-3", "T-4"]);
  expect(location.hash).not.toContain("whole");
  expect(chip()).toMatch(/^file: README\.m /);
});

// jsdom has no layout, so this reads the classes. An `sr-only` text is `absolute`: where no box up to
// its scroll area is positioned, it hangs from the page and makes the page itself scroll.
test("a hidden text stays inside its scroll area on every tab (T-752)", async () => {
  const has = (el: Element, word: RegExp): boolean => [...el.classList].some((c) => word.test(c));
  const server = newServer([entry("T-1"), entry("D-1", { type: "decision" }), entry("S-1", { type: "stage" })]);
  server.traces["T-1"] = traced("T-1");
  stubFetch(server);
  let seen = 0;
  for (const tab of [...TABS, "trace?root=T-1"]) {
    location.hash = `#/${tab}`;
    const v = render(<App />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20);
    });
    for (const text of v.container.querySelectorAll(".sr-only")) {
      const area = text.parentElement?.closest('[class*="overflow-"][class*="auto"]');
      if (!area) continue; // in the header, which does not scroll
      seen += 1;
      let box = text.parentElement as Element;
      while (box !== area && !has(box, /^(relative|absolute|fixed|sticky)$/)) box = box.parentElement as Element;
      expect(has(box, /^(relative|absolute|fixed|sticky)$/), `${tab}: ${text.textContent}`).toBe(true);
    }
    cleanup();
  }
  expect(seen).toBeGreaterThan(3);
});
