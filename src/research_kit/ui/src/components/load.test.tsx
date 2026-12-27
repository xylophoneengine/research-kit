// @vitest-environment jsdom
// The page loads the list first (D-751): what else it asks for and when, what a change of
// the ledger asks for again, and what stands there when an answer is late, fails or never comes.
import { act, cleanup, fireEvent, render, within, type RenderResult } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import App from "@/App";
import { entry, newServer, stubFetch, type FakeServer } from "@/lib/fakeServer";
import type { Ev, FullEntry, Note } from "@/lib/types";
import { POLL_MS } from "@/useLedger";

const TS = "2026-11-27T10:00:00+01:00";
const PAUSE = 300; // longer than the pause after which typed text is asked for

let server: FakeServer;
const serve = (entries: FullEntry[], events: Ev[] = []): void => {
  server = newServer(entries);
  server.ledger.events = events;
  stubFetch(server);
};
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-22T17:00:00+01:00") });
  Element.prototype.scrollIntoView = (): void => {};
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const advance = (ms = 0): Promise<unknown> => act(() => vi.advanceTimersByTimeAsync(ms));
const open = async (hash: string): Promise<RenderResult> => {
  location.hash = hash;
  const v = render(<App />);
  await advance();
  return v;
};
const click = async (el: Element): Promise<void> => {
  fireEvent.click(el);
  await advance();
};
const type = (el: Element, value: string): void => void fireEvent.change(el, { target: { value } });
const row = (id: string): Element => document.querySelector(`tbody [data-row="${id}"]`) as Element;
const rows = (): (string | null)[] =>
  [...document.querySelectorAll("tbody [data-row]")].map((r) => r.getAttribute("data-row"));
const text = (): string => document.body.textContent ?? "";
// what was asked for since the last call, without the probes
const asked = (): string[] => server.log.splice(0).filter((p) => p !== "/api/head");
// the ledger gets `entries` (and `events`), and the page's next probe sees it
const change = async (entries: FullEntry[], events: Ev[] = server.ledger.events): Promise<void> => {
  server.ledger = { ...server.ledger, entries, events };
  server.head = { ...server.head, ledger: server.head.ledger + "+" };
  await advance(POLL_MS);
};
const held = (path: string): (() => void) => {
  let release: () => void = () => {};
  server.hold[path] = new Promise((r) => {
    release = r;
  });
  return release;
};

describe("an entry", () => {
  const ONE = entry("T-1", { desc: "why one", links: ["T-2"] });
  const TWO = entry("T-2", { desc: "why two" });

  test("the first load asks for no entry; a click asks for that one, its title stands at once", async () => {
    serve([ONE, TWO]);
    await open("#/list");
    expect(asked().sort()).toEqual(["/api/entries", "/api/notes"]);
    const release = held("/api/entry?id=T-1");
    await click(row("T-1"));
    const pane = document.querySelector("[data-detail]") as HTMLElement;
    expect(pane.querySelector("h2")?.textContent).toBe("title T-1");
    expect(pane.textContent).toContain("loading...");
    expect(pane.textContent).not.toContain("no description"); // not known yet
    release();
    await advance();
    expect(document.querySelector("[data-detail]")).toBe(pane);
    expect(pane.querySelector("[data-desc]")?.textContent).toBe("why one");
    expect(pane.textContent).not.toContain("loading...");
    expect(asked()).toEqual(["/api/entry?id=T-1"]); // the linked entry only when its row is opened
  });

  test("a change of the ledger asks for the list and what is open; what a person has open and typed stays", async () => {
    serve([ONE, TWO, entry("T-3")]);
    const v = await open("#/list?e=T-1");
    await click(v.getByRole("button", { name: "show description of T-2" }));
    const draft = v.getByLabelText("new note on T-1") as HTMLTextAreaElement;
    type(draft, "half a thought");
    asked();
    await change([{ ...ONE, desc: "why one, anew" }, { ...TWO, desc: "why two, anew" }, entry("T-3")]);
    expect(asked().sort()).toEqual(["/api/entries", "/api/entry?id=T-1", "/api/entry?id=T-2"]);
    expect(document.querySelector("[data-desc]")?.textContent).toBe("why one, anew");
    expect(v.getByRole("button", { name: "hide description of T-2" })).toBeTruthy();
    expect(text()).toContain("why two, anew");
    expect(v.getByLabelText("new note on T-1")).toBe(draft);
    expect(draft.value).toBe("half a thought");
  });

  test("a new link above two open rows: no text stands under the name of another entry", async () => {
    const four = entry("T-4", { desc: "why four" });
    const three = entry("T-3", { desc: "why three" });
    serve([{ ...ONE, links: ["T-3", "T-4"] }, TWO, three, four]);
    const v = await open("#/list?e=T-1");
    for (const id of ["T-3", "T-4"]) await click(v.getByRole("button", { name: `show description of ${id}` }));
    const linked = (): (string | null)[] =>
      [...within(v.getByRole("heading", { name: "links" }).parentElement as HTMLElement).getAllByRole("row")]
        .map((r) => r.textContent).filter((t) => /T-\d/.test(t ?? ""));
    expect(linked()).toEqual([expect.stringContaining("why three"), expect.stringContaining("why four")]);
    const release = held("/api/entry?id=T-3");
    await change([{ ...ONE, links: ["T-2", "T-3", "T-4"] }, TWO, three, four]);
    expect(linked()).toEqual([
      expect.not.stringContaining("why"), expect.not.stringContaining("why"), expect.stringContaining("why four"),
    ]);
    release();
    await advance();
    expect(linked()[1]).toContain("why three");
  });

  test("no answer: the pane says so where the text would stand, and asks again on a click", async () => {
    serve([ONE, TWO]);
    server.failEntry = 1;
    const v = await open("#/list?e=T-1");
    const alert = within(document.querySelector("[data-detail]") as HTMLElement).getByRole("alert");
    expect(alert.textContent).toContain("entry read failed");
    expect(text()).not.toContain("no description");
    await click(v.getByRole("button", { name: "try again" }));
    expect(document.querySelector("[data-desc]")?.textContent).toBe("why one");
    expect(v.queryByRole("alert")).toBeNull();
  });

  test("no answer after a change: the text from before stays, with a word that it may be old", async () => {
    serve([ONE, TWO]);
    const v = await open("#/list?e=T-1");
    server.failEntry = 1;
    await change([{ ...ONE, desc: "anew" }, TWO]);
    expect(document.querySelector("[data-desc]")?.textContent).toBe("why one");
    expect(v.getByRole("alert").textContent).toContain("entry read failed");
  });

  test("an entry that left the ledger while it was open is no longer shown", async () => {
    serve([ONE, TWO]);
    await open("#/list?e=T-1");
    await change([TWO]);
    expect(text()).toContain("no such entry: T-1");
    expect(text()).not.toContain("why one");
  });

  test("a click on a group of notes goes to the notes once the text above them is there", async () => {
    const note: Note = { id: "N-1", text: "x", links: ["T-1"], author: "user", created: TS, updated: TS, history: [] };
    serve([ONE, TWO]);
    server.notes = { notes: [note], inbox: [] };
    const seen: (string | undefined)[] = [];
    Element.prototype.scrollIntoView = function (this: Element): void {
      if (this.matches("[data-notes]")) seen.push(document.querySelector("[data-desc]")?.textContent ?? undefined);
    };
    await open("#/notes?group=item");
    const release = held("/api/entry?id=T-1");
    await click(row("T-1"));
    expect(seen).toEqual([]);
    release();
    await advance();
    expect(seen).toEqual(["why one"]);
  });
});

test("a stored theme and card size hold, in the form they always had", async () => {
  serve([entry("T-1")]);
  localStorage.setItem("rk-ui-theme", "dark");
  localStorage.setItem("rk-ui-timeline-zoom", "4");
  const v = await open("#/stages");
  expect((v.getByRole("slider", { name: "card size" }) as HTMLInputElement).value).toBe("4");
  await click(v.getByRole("button", { name: "smaller cards" }));
  await click(v.getByRole("button", { name: "switch to light mode" }));
  expect(localStorage.getItem("rk-ui-timeline-zoom")).toBe("3");
  expect(localStorage.getItem("rk-ui-theme")).toBe("light");
});

test("a card that a filter hid is scrolled to again when it comes back, not on a reload", async () => {
  const all = [
    entry("S-1", { type: "stage" }),
    entry("T-1", { stage: "S-1", owner: "a" }),
    entry("T-2", { stage: "S-1", owner: "b" }),
  ];
  serve(all);
  // every card lies inside its branch: none is clipped
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ top: 0, bottom: 100 } as DOMRect);
  const seen: (string | null)[] = [];
  Element.prototype.scrollIntoView = function (this: Element): void {
    seen.push(this.getAttribute("data-eid"));
  };
  const go = async (hash: string): Promise<void> => {
    seen.length = 0;
    await act(async () => {
      location.hash = hash;
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    await advance(100);
  };
  await open("#/stages?e=T-1");
  await advance(100);
  expect(seen).toContain("T-1");
  seen.length = 0;
  await change([...all]);
  await advance(100);
  expect(seen).not.toContain("T-1");
  await go("#/stages?e=T-1&owner=b");
  expect(seen).not.toContain("T-1");
  await go("#/stages?e=T-1");
  expect(seen).toContain("T-1");
  vi.restoreAllMocks();
});

describe("Esc in a note's box leaves the box, the entry stays open (DB-374)", () => {
  const esc = (el: Element): void => void fireEvent.keyDown(el, { key: "Escape" });
  const opened = async (): Promise<RenderResult> => {
    serve([entry("T-1")]);
    const note: Note = { id: "N-1", text: "x", links: ["T-1"], author: "user", created: TS, updated: TS, history: [] };
    server.notes = { notes: [note], inbox: [] };
    return open("#/list?e=T-1");
  };

  const editBox = (): HTMLTextAreaElement | null => document.querySelector('[aria-label="edit N-1"]');
  const press = (v: RenderResult, name: string): Promise<void> => click(v.getByRole("button", { name }));

  const shown = (): string | undefined => document.querySelector("li[data-note]")?.textContent ?? undefined;
  const warning = (): string | undefined =>
    document.querySelector("li[data-note] [role=status]")?.textContent ?? undefined;
  // another window stores a text; the page sees it at its next look
  const elsewhere = (text: string): void => {
    server.notes = { notes: [{ ...server.notes.notes[0], text }], inbox: [] };
    server.head = { ...server.head, notes: server.head.notes + "+" };
  };

  test("a stored note: its changed text stays, also when the entry is closed and opened again (DB-375)", async () => {
    const v = await opened();
    await press(v, "edit");
    const box = editBox() as HTMLTextAreaElement;
    box.focus();
    type(box, "half a thought");
    esc(box);
    expect(document.activeElement).toBe(document.body);
    expect(location.hash).toBe("#/list?e=T-1");
    esc(document.body);
    await advance();
    expect([location.hash, editBox()]).toEqual(["#/list", null]);
    await click(row("T-1"));
    expect(editBox()?.value).toBe("half a thought");
    await press(v, "cancel"); // this drops it
    expect(editBox()).toBeNull();
    await press(v, "edit");
    expect(editBox()?.value).toBe("x");
    await press(v, "cancel");
  });

  test("a note stored anew elsewhere meanwhile: both texts stand there, the button says it replaces", async () => {
    const v = await opened();
    await press(v, "edit");
    type(editBox() as Element, "mine");
    expect(v.getByRole("button", { name: "save" })).toBeTruthy();
    elsewhere("theirs");
    await advance(POLL_MS);
    expect(editBox()?.value).toBe("mine");
    expect(warning()).toContain("theirs");
    expect(v.queryByRole("button", { name: "save" })).toBeNull();
    type(editBox() as Element, "mine too"); // typing on does not take the word away
    expect(warning()).toContain("theirs");
    await press(v, "replace it with yours");
    expect(editBox()).toBeNull();
    expect(shown()).toContain("mine too");
  });

  test("typing back to the old text under another one does not turn the box into the other", async () => {
    const v = await opened();
    await press(v, "edit");
    type(editBox() as Element, "xx");
    elsewhere("theirs");
    await advance(POLL_MS);
    type(editBox() as Element, "x");
    expect(editBox()?.value).toBe("x");
    esc(editBox() as Element); // nor does it go by itself
    expect(editBox()?.value).toBe("x");
    expect(warning()).toContain("theirs");
    await press(v, "cancel");
  });

  test("saved before the page has seen the other text: refused, nothing is lost, then both stand there", async () => {
    const v = await opened();
    await press(v, "edit");
    type(editBox() as Element, "mine");
    elsewhere("theirs");
    await press(v, "save");
    expect(server.notes.notes[0].text).toBe("theirs");
    expect(within(document.querySelector("li[data-note]") as HTMLElement).getByRole("alert").textContent).toContain("elsewhere");
    expect(editBox()?.value).toBe("mine");
    await advance(POLL_MS);
    expect(warning()).toContain("theirs");
    await press(v, "replace it with yours");
    expect(server.notes.notes[0].text).toBe("mine");
  });

  test("what is typed on while a save is on its way stays, also in the entry opened again", async () => {
    for (const again of [false, true]) {
      const v = await opened();
      await press(v, "edit");
      type(editBox() as Element, "one");
      const release = held("/api/notes/edit");
      await press(v, "save");
      if (again) {
        await press(v, "close detail");
        await click(row("T-1"));
      }
      expect(editBox()?.value).toBe("one"); // not stored yet, so not dropped yet
      type(editBox() as Element, "one two");
      release();
      await advance();
      expect(server.notes.notes[0].text).toBe("one");
      expect(editBox()?.value).toBe("one two");
      expect(warning()).toBeUndefined(); // the page's own save is no change from elsewhere
      await press(v, "save");
      expect([editBox(), server.notes.notes[0].text]).toEqual([null, "one two"]);
      cleanup();
    }
  });

  test("a box in which nothing was changed follows the note, and closes on Esc and with the entry", async () => {
    const v = await opened();
    await press(v, "edit");
    elsewhere("theirs");
    await advance(POLL_MS);
    expect([editBox()?.value, warning()]).toEqual(["theirs", undefined]);
    esc(editBox() as Element);
    expect([editBox(), location.hash]).toEqual([null, "#/list?e=T-1"]);
    await press(v, "edit");
    await press(v, "close detail");
    await click(row("T-1"));
    expect(editBox()).toBeNull();
    expect(v.getByRole("button", { name: "remove" })).toBeTruthy();
    await press(v, "edit");
    elsewhere("theirs too");
    await advance(POLL_MS);
    await press(v, "save");
    expect([editBox(), shown()?.includes("theirs too")]).toEqual([null, true]);
  });

  test("a viewer of an older rk, which does not know the field `was`: the text stays, the page says what to do", async () => {
    const v = await opened();
    const now = fetch;
    const error = "want a JSON object with exactly id (str), text (str)";
    vi.stubGlobal("fetch", async (path: string, init?: RequestInit): Promise<Response> =>
      path === "/api/notes/edit" ? new Response(JSON.stringify({ error }), { status: 400 }) : now(path, init));
    await press(v, "edit");
    type(editBox() as Element, "mine");
    await press(v, "save");
    expect(v.getByRole("alert").textContent).toContain("start rk ui again");
    expect(editBox()?.value).toBe("mine");
    await press(v, "cancel");
  });

  test("a new note: its text stays in the box", async () => {
    const v = await opened();
    const box = v.getByLabelText("new note on T-1") as HTMLTextAreaElement;
    box.focus();
    type(box, "half a thought");
    esc(box);
    expect(document.activeElement).toBe(document.body);
    expect(box.value).toBe("half a thought");
    expect(location.hash).toBe("#/list?e=T-1");
    type(box, ""); // the drafts outlive the page of a test
    // a half-typed suggestion too: it is there again after a look at another tab
    const go = async (hash: string): Promise<void> => {
      await act(async () => {
        location.hash = hash;
        window.dispatchEvent(new Event("hashchange"));
      });
      await advance();
    };
    await go("#/inbox");
    type(v.getByLabelText("title"), "half a title");
    await go("#/list");
    await go("#/inbox");
    expect((v.getByLabelText("title") as HTMLInputElement).value).toBe("half a title");
    type(v.getByLabelText("title"), "");
  });
});

test("a server of an older rk, which knows no list: the page says what to do, not the server's error page", async () => {
  serve([]);
  const now = fetch;
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit): Promise<Response> =>
    path === "/api/entries" ? new Response("<!DOCTYPE HTML><p>Not Found", { status: 404 }) : now(path, init));
  const v = await open("#/list");
  expect(v.getByRole("alert").textContent).toContain("start rk ui again");
  expect(text()).not.toContain("DOCTYPE");
});

test("a line that cannot be read is named in the bar, each one sent, and goes once repaired (DB-383)", async () => {
  serve([entry("T-1")]);
  server.ledger.trouble = Array.from({ length: 10 }, (_, i) => `pm/ledger/w.jsonl:${i + 2}: not a line`);
  const v = await open("#/list");
  const bar = v.getByRole("alert");
  expect([...bar.children].map((c) => c.textContent)).toEqual([
    ...server.ledger.trouble, "rk doctor lists them all",
  ]);
  server.ledger = { ...server.ledger, trouble: [] };
  await change([entry("T-1")]);
  expect(v.queryByRole("alert")).toBeNull();
});

test("the header: the sort button, which not every tab has, stands behind the tabs (T-803)", async () => {
  serve([entry("T-1")]);
  const v = await open("#/list");
  const sort = v.getByRole("button", { name: /^sort:/ });
  expect(v.getByRole("tablist").compareDocumentPosition(sort)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
});

describe("the search in what the list does not hold", () => {
  const file = (path: string): FullEntry["files"] => [{ path, old: "", status: "M", add: 1, del: 0, commit: "" }];
  const ES = [
    entry("T-1", { desc: "a lantern", files: file("a.py") }), entry("T-2", { note: "a ladder", files: file("b.py") }),
    entry("T-3"),
  ];
  const field = (): Element => document.querySelector("header input") as Element;

  test("a word in a description or a note finds its entry", async () => {
    serve(ES);
    await open("#/list");
    type(field(), "lantern");
    await advance(PAUSE);
    expect(rows()).toEqual(["T-1"]);
    type(field(), "ladder");
    await advance(PAUSE);
    expect(rows()).toEqual(["T-2"]);
  });

  test("beside the hits by title it says that it still looks in the texts, and only until then", async () => {
    serve([...ES, entry("T-4", { title: "lantern" })]);
    const v = await open("#/list");
    expect(v.queryByRole("status")).toBeNull();
    const release = held("/api/match?text=lantern");
    type(field(), "lantern");
    await advance(PAUSE);
    expect(rows()).toEqual(["T-4"]);
    expect(v.getByRole("status").textContent).toContain("searching");
    release();
    await advance();
    expect(rows().sort()).toEqual(["T-1", "T-4"]);
    expect(v.queryByRole("status")).toBeNull();
  });

  test("a late answer to an older text does not replace the newer one's", async () => {
    serve(ES);
    await open("#/list");
    const release = held("/api/match?text=lantern");
    type(field(), "lantern");
    await advance(PAUSE);
    type(field(), "ladder");
    await advance(PAUSE);
    release();
    await advance(PAUSE);
    expect(server.calls["/api/match?text=lantern"]).toBe(1); // the held one was asked
    expect(rows()).toEqual(["T-2"]);
  });

  test("a search that fails is said, and is no `no entry fits`", async () => {
    serve(ES);
    server.failMatch = 1;
    const v = await open("#/list?file=a.py");
    await advance(PAUSE);
    expect(v.getByRole("alert").textContent).toContain("match failed");
    expect(rows()).toEqual([]);
  });

  test("an answer is asked for anew when the ledger changes", async () => {
    serve(ES);
    await open("#/list?file=a.py");
    await advance(PAUSE);
    expect(rows()).toEqual(["T-1"]);
    await change([...ES.slice(0, 2), entry("T-3", { files: file("a.py") })]);
    expect(rows().sort()).toEqual(["T-1", "T-3"]);
  });
});

describe("the log", () => {
  const SID = "aaaaaaaa-1111";
  const line = (n: number, o: Partial<Ev> = {}): Ev => ({
    ts: new Date(Date.parse(TS) + n * 60_000).toISOString(), who: "lead", ev: "set", id: "T-1", f: { n: `line${n};` }, ...o,
  });
  const lines = (): string[] => text().match(/line\d+;/g) ?? [];
  const MANY = Array.from({ length: 450 }, (_, i) => line(i));

  test("the newest 200 lines, 200 more on a click, from the other end on a click", async () => {
    serve([entry("T-1")], MANY);
    const v = await open("#/timeline");
    expect([lines().length, lines()[0]]).toEqual([200, "line449;"]);
    await click(v.getByRole("button", { name: "show 200 more" }));
    expect([lines().length, lines()[399]]).toEqual([400, "line50;"]);
    await change([entry("T-1")], [...MANY, line(450)]); // the piece on screen stays as long
    expect([lines().length, lines()[0]]).toEqual([400, "line450;"]);
    await click(v.getByRole("button", { name: "show 200 more" }));
    expect(lines().length).toBe(451);
    expect(v.queryByRole("button", { name: "show 200 more" })).toBeNull();
    await click(v.getByRole("button", { name: "order: newest first" }));
    expect(lines()[0]).toBe("line0;");
  });

  test("a filter: the lines of the entries that fit; none fits: nothing is asked for", async () => {
    serve(
      [entry("T-1"), entry("T-2", { owner: "sr1" })],
      [line(1), line(2, { id: "T-2" })],
    );
    await open("#/timeline?owner=sr1");
    expect(lines()).toEqual(["line2;"]);
    cleanup();
    asked();
    await open("#/timeline?owner=nobody");
    expect(lines()).toEqual([]);
    expect(asked().filter((p) => p.startsWith("/api/log"))).toEqual([]);
  });

  test("no answer: it says so and asks again on a click", async () => {
    serve([entry("T-1")], [line(1)]);
    server.failLog = 1;
    const v = await open("#/timeline");
    expect(v.getByRole("alert").textContent).toContain("log read failed");
    await click(v.getByRole("button", { name: "try again" }));
    expect(lines()).toEqual(["line1;"]);
  });

  test("what a line did: added, claimed and unclaimed by whom, and what was set (DB-112 F4, D-217, B2)", async () => {
    serve([entry("S-1", { type: "stage" })], [
      line(1, { id: "S-1", ev: "add", f: {} }), line(2, { id: "S-1", ev: "claim", f: { session: SID } }),
      line(3, { id: "S-1", ev: "claim", f: { session: "" }, held: SID }), line(4, { id: "S-1", f: { owner: "sr1" } }),
    ]);
    await open("#/timeline");
    for (const what of ["added", " claimed by aaaaaaaa", "unclaimed by aaaaaaaa", "owner=sr1"]) expect(text()).toContain(what);
    expect(text()).not.toContain("session");
  });
});
