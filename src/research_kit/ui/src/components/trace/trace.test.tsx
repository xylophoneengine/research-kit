// @vitest-environment jsdom
// The trace as a flowchart (T-546) in the whole app on the fake server: the cards, what a
// click does, what is said about a file, a commit and an unknown root, and a typed draft.
import { act, cleanup, fireEvent, render, within, type RenderResult } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import App from "@/App";
import { LOOKS } from "@/components/trace/Trace";
import { entry, newServer, stubFetch, tnode, traced, type FakeServer } from "@/lib/fakeServer";
import type { EntryTrace } from "@/lib/trace";
import { POLL_MS } from "@/useLedger";

const advance = (ms = 0): Promise<void> => act(async () => {
  await vi.advanceTimersByTimeAsync(ms);
});
// what a followed link or the browser's Back does: the address changes, the page hears of it
const go = (hash: string): Promise<void> => act(async () => {
  location.hash = hash;
  window.dispatchEvent(new Event("hashchange"));
  await vi.advanceTimersByTimeAsync(0);
});
const follow = (a: Element): Promise<void> => go(a.getAttribute("href") ?? "");

const IDS = ["DB-291", "T-481", "D-614", "T-478", "T-480", "D-622"];
const DB293 = traced("DB-293", {
  head: { type: "debt", status: "open", title: "older holes of the guard", desc: "Three rare shell forms." },
  nodes: [
    tnode("DB-291", "up", "DB-293", "BECAUSE OF", { type: "debt", date: "2026-12-21" }),
    tnode("T-481", "up", "DB-293", "FOLLOWS"),
    tnode("D-614", "up", "DB-291", "RULED BY", { type: "decision", depth: 2 }),
    tnode("T-478", "up", "T-481", "FOLLOWS", { depth: 2 }),
    tnode("T-480", "up", "T-481", "FOLLOWS", { depth: 2 }),
    tnode("D-622", "down", "DB-293", "DECIDED AFTER", { type: "decision" }),
  ],
});

let server: FakeServer;
let seen: string[]; // the cards that were scrolled into view
beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-22T17:00:00+01:00") });
  seen = [];
  Element.prototype.scrollIntoView = function (this: Element): void {
    seen.push(this.getAttribute("data-card") ?? "");
  };
  localStorage.clear();
  location.hash = "";
  server = newServer([
    entry("DB-293", { type: "debt", title: "older holes of the guard" }),
    ...IDS.map((id) => entry(id, { status: "done", type: id.startsWith("D-") ? "decision" : "task" })),
  ]);
  server.traces["DB-293"] = DB293;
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
const cards = (v: RenderResult): HTMLElement[] => [...v.container.querySelectorAll<HTMLElement>("[data-card]")];
const card = (v: RenderResult, id: string): HTMLElement =>
  v.container.querySelector<HTMLElement>(`[data-card="${id}"]`) ?? expect.fail(`no card ${id}`);
const view = (v: RenderResult): string => v.container.querySelector("[data-trace]")?.textContent ?? "";

describe("the chart of an entry", () => {
  test("the cards stand in the order of time, each with its relation, date, id, type and title", async () => {
    const v = await open("#/trace?root=DB-293");
    expect(cards(v).map((c) => c.getAttribute("data-card"))).toEqual(
      ["D-614", "DB-291", "T-478", "T-480", "T-481", "DB-293", "D-622"],
    );
    const c = card(v, "DB-291");
    for (const want of ["because of", "2026-12-21", "DB-291", "debt", "title DB-291"]) expect(c.textContent).toContain(want);
    expect(card(v, "D-622").textContent).toContain("decided after");
    // one badge says type and number, the id stands beside it for a screen reader only (D-667)
    expect(within(card(v, "DB-291") as HTMLElement).getByTitle("DB-291").textContent).toBe("debt 291");
    expect(within(card(v, "DB-291") as HTMLElement).getByText("DB-291").className).toBe("sr-only");
    expect(c.textContent).not.toContain("done"); // simply done: no badge
    expect(card(v, "DB-293").textContent).toContain("open");
    expect(card(v, "DB-293").textContent).toContain("Three rare shell forms.");
    expect(view(v)).toContain("Why it exists");
    expect(view(v)).toContain("What came of it");
    expect(seen).toEqual(["DB-293"]); // the entry in the middle is in view
  });

  test("the middle box says its stage and time, another box its stage only where it differs (T-561)", async () => {
    const stage: Record<string, string> = { "DB-293": "S-10", "T-481": "S-10", "DB-291": "S-9" };
    server.ledger.entries = [
      ...server.ledger.entries.map((e) => ({ ...e, stage: stage[e.id] ?? "" })),
      entry("S-10", { type: "stage", title: "09-software-recall", status: "open" }),
      entry("S-9", { type: "stage", title: "later-software", status: "planned" }),
    ];
    server.traces["DB-293"] = { ...DB293, head: { ...DB293.head, created: "2026-12-18 22:29" } };
    const v = await open("#/trace?root=DB-293");
    const chip = (id: string): Element | null => card(v, id).querySelector("[data-chip]");
    expect([chip("DB-293")?.textContent, chip("DB-293")?.getAttribute("title")]).toEqual(["S-10", "09-software-recall"]);
    expect(card(v, "DB-293").textContent).toContain("2026-12-18 22:29");
    expect(chip("DB-291")?.textContent).toBe("S-9");
    expect(chip("DB-291")?.className).toContain("border-dashed"); // planned, as on the board
    expect(["T-481", "D-622"].map(chip)).toEqual([null, null]); // the same stage, and none
  });

  test("a card is one link; a click shows its entry beside the chart, which stays", async () => {
    const v = await open("#/trace?root=DB-293");
    const c = card(v, "T-481");
    expect(c.tagName).toBe("A");
    expect(c.querySelector("a, button")).toBeNull();
    expect(c.getAttribute("href")).toBe("#/trace?root=DB-293&e=T-481");
    expect(c.getAttribute("aria-current")).toBeNull();
    fireEvent.click(c);
    await follow(c);
    expect(v.container.querySelector("[data-desc]")).toBeTruthy(); // the pane
    expect(card(v, "T-481").getAttribute("aria-current")).toBe("true");
    expect(cards(v)).toHaveLength(7);
    expect(server.calls["/api/trace?root=DB-293"]).toBe(1);
    expect(seen).toEqual(["DB-293"]); // the chart does not jump
  });

  test("a title is text, whole in the tooltip; a cut one is the ledger's", async () => {
    const title = "<img src=x onerror=alert(1)> " + "long ".repeat(40);
    server.ledger.entries = server.ledger.entries.map((e) => (e.id === "T-481" ? { ...e, title } : e));
    const v = await open("#/trace?root=DB-293");
    expect(v.container.querySelector("img")).toBeNull();
    expect(card(v, "T-481").textContent).toContain(title);
    expect(card(v, "T-481").querySelector(`[title]:not([title="T-481"])`)?.getAttribute("title")).toBe(title);
  });

  test("what is left out is said, and selects the entry whose trace has it: the origin stays (D-712)", async () => {
    server.traces["DB-293"] = {
      ...DB293,
      nodes: DB293.nodes.map((n) => (n.id === "T-481" ? { ...n, more: 3 } : n)),
      cut: [{ id: "DB-291", why: "hub: 28 links" }, { id: "T-478", why: "node cap" }],
    };
    const v = await open("#/trace?root=DB-293&e=D-622");
    expect(v.getByRole("link", { name: "+ 3 more" }).getAttribute("href")).toBe("#/trace?root=DB-293&e=T-481");
    expect(v.getByRole("link", { name: "28 links: select it, then trace" }).getAttribute("href")).toBe(
      "#/trace?root=DB-293&e=DB-291",
    );
    expect(view(v)).toContain("1 more entry is not drawn, the chart is full: T-478");
  });

  test("an empty side says what the server says stands there (DB-390)", async () => {
    server.traces["DB-291"] = traced("DB-291", { head: { came: "commits aaaa111", reason: "no review linked" } });
    const v = await open("#/trace?root=DB-291");
    const empty = [...v.container.querySelectorAll("[data-empty]")].map((x) => x.textContent);
    expect(empty).toEqual(["no review linked", "commits aaaa111"]);
  });

  test("a side without entries says so; a full chart does not claim that nothing came of it", async () => {
    server.traces["T-481"] = traced("T-481", {});
    const v = await open("#/trace?root=T-481");
    expect(view(v)).toContain("nothing recorded before it");
    expect(view(v)).toContain("nothing linked after it");
    server.traces["T-480"] = traced("T-480", {
      nodes: [tnode("T-478", "up", "T-480", "FOLLOWS")], cut: [{ id: "D-622", why: "node cap", side: "down" }],
    });
    await go("#/trace?root=T-480");
    expect(view(v)).not.toContain("nothing linked after it");
    expect(view(v)).toContain("not drawn, the chart is full");
  });

  test("an empty side is called empty although the other one is cut (crit44 B2)", async () => {
    server.traces["T-481"] = traced("T-481", {
      nodes: [tnode("DB-293", "down", "T-481", "RAISED")], cut: [{ id: "D-622", why: "node cap", side: "down" }],
    });
    const v = await open("#/trace?root=T-481");
    const empty = (): string[] => [...v.container.querySelectorAll("[data-empty]")].map((x) => x.textContent ?? "");
    expect(empty()).toEqual(["nothing recorded before it"]);
    server.traces["T-480"] = traced("T-480", {
      nodes: [tnode("T-478", "up", "T-480", "FOLLOWS")], cut: [{ id: "D-614", why: "node cap", side: "up" }],
    });
    await go("#/trace?root=T-480");
    expect(empty()).toEqual(["nothing linked after it"]);
    // a server of an older kit names no side
    server.traces["DB-291"] = traced("DB-291", {
      nodes: [tnode("T-478", "up", "DB-291", "FOLLOWS")], cut: [{ id: "D-614", why: "node cap" }],
    });
    await go("#/trace?root=DB-291");
    expect(empty()).toEqual(["not drawn, the chart is full"]);
  });

  test("an entry that replaced others names them, and has something before it (crit44 B1)", async () => {
    server.traces["D-622"] = traced("D-622", { head: { in_force: "D-622", chain: ["D-614", "D-622"] } });
    const v = await open("#/trace?root=D-622");
    const line = (): string | null | undefined => v.container.querySelector("[data-chain]")?.textContent;
    expect(line()).toBe("supersedes D-614");
    expect(view(v)).toContain("nothing else recorded before it");
    server.traces["D-622"] = traced("D-622", { head: { in_force: "D-622", chain: ["D-614", "T-478", "D-622"] } });
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(line()).toBe("supersedes T-478: D-614 → T-478 → D-622");
    // the entry that replaced it is not in the ledger (a line lost in a merge): nothing holds
    server.traces["D-614"] = traced("D-614", { head: { superseded_by: "D-999", in_force: "", chain: ["D-614"] } });
    await go("#/trace?root=D-614");
    expect(line()).toBe("superseded by D-999 unknown");
    expect(view(v)).toContain("nothing else came of it");
  });

  test("a chart that reaches its last step says that it ends there", async () => {
    const ends = "The chart ends two steps from the entry";
    server.traces["T-481"] = traced("T-481", { nodes: [tnode("T-480", "up", "T-481", "FOLLOWS")] });
    const v = await open("#/trace?root=T-481");
    expect(view(v)).not.toContain(ends);
    server.traces["T-480"] = traced("T-480", {
      nodes: [tnode("T-478", "up", "T-480", "FOLLOWS"), tnode("D-614", "up", "T-478", "BECAUSE OF", { depth: 2 })],
    });
    await go("#/trace?root=T-480");
    expect(view(v)).toContain(ends);
  });

  test("a replaced entry names the one that holds, the whole chain are links", async () => {
    server.traces["D-614"] = traced("D-614", {
      head: { superseded_by: "T-478", in_force: "D-622", chain: ["D-614", "T-478", "D-622"] },
    });
    const v = await open("#/trace?root=D-614");
    const line = v.container.querySelector("[data-chain]") as HTMLElement;
    expect(line.textContent).toBe("superseded by D-622, which holds now: D-614 → T-478 → D-622");
    expect(within(line).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(
      ["D-622", "D-614", "T-478", "D-622"].map((id) => `#/trace?root=D-614&e=${id}`),
    );
    // the last of the chain was dropped later: nothing holds
    server.ledger = { ...server.ledger, entries: server.ledger.entries.map((e) => (e.id === "D-622" ? { ...e, status: "dropped" } : e)) };
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(v.container.querySelector("[data-chain]")?.textContent).toContain("D-622, which was dropped");
  });
});

const box = (v: RenderResult, id: string): HTMLElement =>
  card(v, id).closest<HTMLElement>("[data-box]") ?? expect.fail(`no box around ${id}`);
const legend = (v: RenderResult): string[] =>
  [...v.container.querySelectorAll("[data-legend] li")].map((x) => x.textContent ?? "");

describe("relations told apart by looks, builder and check (T-561)", () => {
  const BUILT = traced("T-481", {
    head: { built: "exp9", checks: [], checked: "" },
    nodes: [
      tnode("DB-291", "up", "T-481", "BECAUSE OF", { type: "debt" }),
      tnode("T-478", "down", "T-481", "THEN", {
        built: "exp33", checked: "not shown: a review beats the text", checks_more: 0,
        checks: [
          { id: "T-480", owner: "crit38", status: "done", by: "crit38" },
          { id: "D-614", owner: "lead", status: "done", by: "" },
        ],
        pending: [{ id: "T-4", owner: "crit36", status: "running", by: "crit36" }],
      }),
      tnode("T-480", "down", "T-481", "CHECKED BY?", {
        owner: "crit38", built: "crit38", checks: [], checked: "", review: true, by: "crit38",
      }),
      tnode("D-614", "down", "T-481", "DECIDED AFTER", { type: "decision", owner: "user" }),
      tnode("D-622", "down", "T-481", "RAISED", { status: "open", owner: "exp35", built: "exp35", checks: [], checked: "" }),
      tnode("T-4", "down", "T-481", "BUILT BY", {
        built: "exp35", checks: [], checked: "the user\nlooked at it",
        pending: [{ id: "T-478", owner: "lead", status: "open", by: "" }],
      }),
    ],
  });
  beforeEach(() => {
    server.traces["T-481"] = BUILT;
  });

  test("a task says who built it and who checked it; a review is called so and nothing else", async () => {
    const v = await open("#/trace?root=T-481");
    const two = box(v, "T-478");
    expect(two.textContent).toContain("built by exp33");
    // a critic is named, another keeper of a review is not; one that runs is no check yet
    expect(two.textContent).toContain("checked by crit38? (T-480), in D-614?");
    expect(two.textContent).toContain("review running: crit36? (T-4"); // T-4 is not in this ledger
    // each "?" is explained where it stands, what is recorded is not called a guess
    expect(within(two).getAllByTitle(/guess/).map((x) => x.textContent)).toEqual(
      [expect.stringMatching(/^checked by/), expect.stringMatching(/^review running/)],
    );
    expect(within(box(v, "T-4")).getAllByTitle(/guess/)).toHaveLength(1); // the open review, not its checked text
    expect(two.textContent).not.toContain("not shown");
    expect(within(two).getByRole("link", { name: "T-480" }).getAttribute("href")).toBe("#/trace?root=T-481&e=T-480");
    expect(card(v, "T-478").querySelector("a, button")).toBeNull(); // no link in a link
    const own = box(v, "T-4");
    const said = within(own).getByTitle(/the user/);
    expect(said.textContent).toBe("checked: the user looked at it"); // the open review leaves it
    expect(said.className).toContain("truncate");
    expect(own.textContent).toContain("review open: T-478?");
    expect(box(v, "T-481").textContent).toContain("no check recorded");
    const review = box(v, "T-480").textContent ?? "";
    expect(review).toContain("checked by crit38");
    expect(review).not.toContain("built by");
    expect(review).not.toContain("no check recorded");
    // not finished: nothing about checks; no task: nothing about either
    expect(box(v, "D-622").querySelector("[data-foot]")?.textContent).toBe("owner: exp35");
    expect(box(v, "DB-291").textContent).not.toMatch(/built|check/);
  });

  test("a decision says who decided, an event who it is by; debts say nothing (design A4)", async () => {
    server.traces["D-622"] = traced("D-622", {
      head: { type: "decision", owner: "user" },
      nodes: [
        tnode("D-614", "up", "D-622", "RULED BY", { type: "decision", owner: "lead" }),
        tnode("T-478", "up", "D-622", "EARLIER", { type: "event", owner: "user" }),
        tnode("T-480", "up", "D-622", "EARLIER", { type: "event", owner: "lead" }),
        tnode("T-481", "down", "D-622", "DECIDED AFTER", { type: "decision", owner: "" }),
        tnode("DB-291", "down", "D-622", "RAISED", { type: "debt" }),
        tnode("T-4", "down", "D-622", "RAISED", { type: "deferred" }),
      ],
    });
    const v = await open("#/trace?root=D-622");
    const foot = (id: string): string => box(v, id).querySelector("[data-foot]")?.textContent ?? "";
    expect(["D-622", "D-614", "T-478", "T-480", "T-481", "DB-291", "T-4"].map(foot)).toEqual(
      ["decided by the user", "decided by lead", "by the user", "by lead", "", "", ""],
    );
  });

  test("a review that is the root or left of it was not built and needs no check", async () => {
    const of = { owner: "crit1", built: "crit1", checks: [], checked: "", review: true, by: "crit1" };
    server.traces["T-481"] = traced("T-481", {
      head: of,
      nodes: [
        tnode("T-478", "up", "T-481", "FOLLOWS", of),
        tnode("T-480", "up", "T-481", "FOLLOWS", { ...of, owner: "lead", by: "" }),
        tnode("D-622", "down", "T-481", "CHECKED BY?", { ...of, owner: "lead", by: "" }),
      ],
    });
    const v = await open("#/trace?root=T-481");
    const foot = (id: string): string | null | undefined => box(v, id).querySelector("[data-foot]")?.textContent;
    expect(["T-481", "T-478", "T-480"].map(foot)).toEqual(["reviewed by crit1?", "reviewed by crit1?", "a review?"]);
    for (const id of ["T-481", "T-478", "T-480"]) expect(within(box(v, id)).getByTitle(/guess/)).toBeTruthy();
    for (const id of ["T-481", "T-478", "T-480"]) expect(box(v, id).textContent).not.toMatch(/built|check/);
    // under "checked by?": the lead keeps it, who looked is not said
    expect(box(v, "D-622").querySelector("[data-label]")?.textContent).toBe("checked in D-622?");
  });

  test("more than three reviews: the rest is counted and selects the task", async () => {
    const checks = ["T-478", "T-480", "D-614"].map((id) => ({ id, owner: "crit1", status: "done", by: "crit1" }));
    const of = { built: "exp1", checks, checks_more: 2, checked: "" };
    server.traces["T-481"] = traced("T-481", { head: of, nodes: [tnode("T-4", "up", "T-481", "FOLLOWS", of)] });
    const v = await open("#/trace?root=T-481");
    expect(within(box(v, "T-4")).getByRole("link", { name: "+ 2 more" }).getAttribute("href")).toBe(
      "#/trace?root=T-481&e=T-4",
    );
    // the middle box's trace is this one: a number, no link
    expect(box(v, "T-481").textContent).toContain("+ 2 more");
    expect(within(box(v, "T-481")).queryByRole("link", { name: "+ 2 more" })).toBeNull();
  });

  // "4 12 3 4 3, 2 lines": width and dashes of each stroke
  const strokes = (of: Element | null): string => {
    const all = [...(of?.querySelectorAll("line") ?? [])];
    return `${all[0]?.getAttribute("stroke-width")} ${all[0]?.getAttribute("stroke-dasharray") ?? "solid"} x${all.length}`;
  };

  test("each box: its label, its left edge and the arrow into it have the look of the relation", async () => {
    const v = await open("#/trace?root=T-481");
    const looks: Record<string, [string, string, string]> = {
      "DB-291": ["because of", "text-amber-900", "4 12 3 4 3 x1"],
      "T-4": ["built by", "text-blue-600", "4 solid x1"],
      "T-480": ["checked by crit38?", "text-green-700", "2 3 3 x2"],
      "T-478": ["later", "text-muted-foreground", "2 solid x1"],
      "D-622": ["raised", "text-red-600", "4 7 4 x1"],
      "D-614": ["decided after", "text-violet-900", "4 0.1 7 x1"],
    };
    for (const [id, [word, colour, stroke]] of Object.entries(looks)) {
      const b = box(v, id);
      const rel = BUILT.nodes.find((n) => n.id === id)?.label ?? "";
      expect(b.getAttribute("data-rel")).toBe(rel);
      expect(b.querySelector("[data-label]")?.textContent).toBe(word);
      expect(b.querySelector("[data-label]")?.className).toContain(colour);
      expect(b.querySelector("[data-edge]")?.getAttribute("class")).toContain(colour);
      const wire = b.closest("li")?.querySelector(`:scope > [data-wire][data-rel="${rel}"]`) as HTMLElement;
      expect(wire.className).toContain(colour);
      expect([strokes(b.querySelector("[data-edge]")), strokes(wire)]).toEqual([stroke, stroke]);
      // several boxes: each has its own arrow; the only one of its side shares it with the join
      expect(!!wire.querySelector("[data-head]")).toBe(id !== "DB-291");
    }
    // the middle card has no relation and so no look
    expect(box(v, "T-481").getAttribute("data-rel")).toBeNull();
    expect(box(v, "T-481").querySelector("[data-edge]")).toBeNull();
  });

  test("one look, one meaning: no two entries of the legend share a colour or a line (D-678)", () => {
    const entries = [...new Set(Object.values(LOOKS))];
    expect(entries.map((l) => l.word)).toEqual([...new Set(Object.values(LOOKS).map((l) => l.word))]);
    // but a guess, which has the colour of what it guesses and a line of its own (DB-364)
    const guesses = Object.keys(LOOKS).filter((r) => r.endsWith("?")).map((r) => LOOKS[r]);
    const sure = entries.filter((l) => !guesses.includes(l));
    expect(sure).toHaveLength(entries.length - guesses.length);
    expect(guesses.every((l) => l.width === 2 && l.dash)).toBe(true); // never like a record
    for (const shade of [0, 1]) {
      const colours = sure.map((l) => l.color.split(" ")[shade] ?? l.color); // light, dark
      expect(new Set(colours).size).toBe(sure.length);
    }
    expect(new Set(entries.map((l) => `${l.width} ${l.dash} ${!!l.twin}`)).size).toBe(entries.length);
  });

  test("the order in time is one entry of the legend: earlier on the left, later on the right", async () => {
    server.traces["T-481"] = traced("T-481", {
      nodes: [
        tnode("T-478", "up", "T-481", "FOLLOWS"), tnode("D-614", "up", "T-481", "EARLIER", { type: "event" }),
        tnode("T-480", "down", "T-481", "THEN"), tnode("D-622", "down", "T-481", "LATER", { type: "event" }),
      ],
    });
    const v = await open("#/trace?root=T-481");
    expect(legend(v)).toEqual(["earlier / later"]);
    const word = (id: string): string | null | undefined => box(v, id).querySelector("[data-label]")?.textContent;
    expect(["T-478", "D-614", "T-480", "D-622"].map(word)).toEqual(["earlier", "earlier", "later", "later"]);
  });

  test("a guess, a repair and a plain link say so on the box and in the legend (DB-364)", async () => {
    server.ledger.entries = server.ledger.entries.map((e) => (e.id === "T-480" ? { ...e, status: "running" } : e));
    server.traces["T-481"] = traced("T-481", {
      nodes: [
        tnode("DB-291", "up", "T-481", "REPAIRS", { type: "debt" }),
        tnode("T-478", "down", "T-481", "BUILT BY?"), tnode("T-480", "down", "T-481", "BUILT BY?", { status: "running" }),
        tnode("D-622", "down", "T-481", "LINKED"),
        // behind a task that is drawn right of the root though it is older
        tnode("D-614", "down", "T-478", "FOLLOWS", { depth: 2 }),
        tnode("T-4", "up", "T-481", "RULED BY?", { type: "decision" }),
        tnode("DB-293", "up", "T-481", "BECAUSE OF?", { type: "deferred" }),
      ],
    });
    const v = await open("#/trace?root=T-481");
    const word = (id: string): string | null | undefined => box(v, id).querySelector("[data-label]")?.textContent;
    expect(["DB-291", "T-478", "T-480", "D-622", "D-614", "T-4", "DB-293"].map(word)).toEqual(
      ["repairs", "built by?", "work?", "linked", "earlier", "ruled by?", "because of?"],
    );
    expect(legend(v)).toEqual([
      "built by? (guess) / work?", "because of? (guess)", "ruled by? (guess)", "repairs", "linked", "earlier / later",
    ]);
  });

  test("rests on it is ruled by from the other end: one look, one entry of the legend with the words of the chart", async () => {
    const rests = tnode("T-480", "down", "D-622", "RESTS ON IT");
    server.traces["D-622"] = traced("D-622", { head: { type: "decision" }, nodes: [tnode("T-478", "down", "D-622", "LINKED"), rests] });
    const v = await open("#/trace?root=D-622");
    expect(box(v, "T-480").querySelector("[data-label]")?.textContent).toBe("rests on it");
    expect(legend(v)).toEqual(["rests on it", "linked"]);
    expect(cards(v).map((c) => c.getAttribute("data-card"))).toEqual(["D-622", "T-480", "T-478"]); // before a mere link
    server.traces["T-481"] = traced("T-481", {
      nodes: [tnode("D-614", "up", "T-481", "RULED BY", { type: "decision" }), { ...rests, parent: "T-481" }],
    });
    await go("#/trace?root=T-481");
    expect(legend(v)).toEqual(["ruled by / rests on it"]);
  });

  test("the only box of a side: one line in its look from end to end", async () => {
    const v = await open("#/trace?root=T-481");
    const wires = [...v.container.querySelectorAll('[data-wire][data-rel="BECAUSE OF"]:not([data-legend] *)')];
    expect(wires).toHaveLength(2);
    expect(wires.map((w) => !!w.querySelector("[data-head]"))).toEqual([false, true]);
  });

  test("the legend names the relations of this chart only, and does not scroll with it", async () => {
    const v = await open("#/trace?root=T-481");
    expect(legend(v)).toEqual(["built by", "checked by? (guess)", "raised", "because of", "decided after", "earlier / later"]);
    const l = v.container.querySelector("[data-legend]") as HTMLElement;
    expect(l.closest("[data-scroll]")).toBeNull();
    expect(l.getAttribute("aria-label")).toBeTruthy();
    expect(l.querySelectorAll("li [data-head]")).toHaveLength(6);
    await go("#/trace?root=DB-293");
    expect(legend(v)).toEqual(["because of", "decided after", "ruled by", "earlier / later"]);
  });

  test("over the page the legend is there too", async () => {
    await open("#/list?e=DB-293&trace=DB-293");
    expect(document.querySelectorAll('[role="dialog"] [data-legend] li')).toHaveLength(4);
  });
});

describe("what rests on a decision that no longer counts (T-906)", () => {
  const MARK = "check again: D-614 was replaced by D-622";
  const QUIET = "its basis D-614 was replaced";
  beforeEach(() => {
    server.ledger.entries = [
      entry("D-614", { type: "decision", status: "superseded" }), entry("D-622", { type: "decision", status: "done" }),
      entry("T-478", { status: "running", check_again: MARK, gone: ["D-614"] }),
      entry("T-480", { status: "done", check_again: QUIET }), entry("T-481", { status: "open" }),
    ];
    server.traces["D-614"] = traced("D-614", {
      head: { type: "decision", status: "superseded" },
      nodes: ["T-478", "T-480", "T-481"].map((id) => tnode(id, "down", "D-614", "BUILT BY?")),
    });
  });
  const signs = (v: RenderResult): (string | null | undefined)[] =>
    [...v.container.querySelectorAll("[data-again]")].map((x) => x.closest("[data-box]")?.querySelector("[data-card]")?.getAttribute("data-card"));
  const broken = (v: RenderResult): Element[] => [...v.container.querySelectorAll("[data-scroll] [data-broken]")];

  test("the box has the sign with the words, and its line to that decision is broken; finished work has only words", async () => {
    const v = await open("#/trace?root=D-614");
    expect(signs(v)).toEqual(["T-478"]);
    expect(box(v, "T-478").textContent).toContain(MARK);
    expect(box(v, "T-480").textContent).toContain(QUIET);
    expect(broken(v).map((x) => x.closest("li")?.querySelector("[data-card]")?.getAttribute("data-card"))).toEqual(["T-478"]);
    expect(legend(v)).toHaveLength(2); // the relation, the broken line
  });

  test("the same line is broken in the trace of the marked entry, once from end to end", async () => {
    server.traces["T-478"] = traced("T-478", {
      nodes: [tnode("D-614", "up", "T-478", "RULED BY?", { type: "decision", status: "superseded" })],
    });
    const v = await open("#/trace?root=T-478");
    expect(signs(v)).toEqual(["T-478"]);
    expect(broken(v)).toHaveLength(1);
  });

  test("nothing marked: no sign, no broken line, no word of it in the legend", async () => {
    server.ledger.entries = server.ledger.entries.map(({ check_again: _c, gone: _g, ...e }) => e);
    const v = await open("#/trace?root=D-614");
    expect([signs(v), broken(v)]).toEqual([[], []]);
    expect(legend(v)).toHaveLength(1);
  });
});

describe("a file and a commit", () => {
  test("a file: the file last, before it the entries with their lines, before those the decisions", async () => {
    server.traces["src/a.py"] = {
      root: "src/a.py", kind: "path", head: { named_by: 2, traced: 1 }, cut: [],
      nodes: [
        tnode("T-481", "down", "", "CHANGED BY", { add: 50, del: 2, commit: "abc1234" }),
        tnode("D-614", "up", "T-481", "RULED BY", { depth: 2 }),
        tnode("T-478", "down", "", "NAMED BY", { add: 0, del: 0, commit: "" }),
      ],
    };
    const v = await open("#/trace?root=src%2Fa.py");
    expect(cards(v).map((c) => c.getAttribute("data-card"))).toEqual(["D-614", "T-481", "T-478", "src/a.py"]);
    expect(card(v, "T-481").textContent).toContain("+50 -2 in abc1234");
    expect(card(v, "T-478").textContent).not.toContain("+0");
    expect(card(v, "src/a.py").textContent).toContain("named by 2 entries, changed by 1");
    expect(view(v)).not.toContain("What came of it");
  });

  test("a file that nothing names", async () => {
    server.traces["x<b>.py"] = { root: "x<b>.py", kind: "path", head: { named_by: 0, traced: 0 }, cut: [], nodes: [] };
    const v = await open(`#/trace?root=${encodeURIComponent("x<b>.py")}`);
    expect(view(v)).toContain("no entry names this file");
    expect(view(v)).toContain("x<b>.py");
  });

  const commit = (o: { source?: string; why?: string; entries?: string[] }): void => {
    server.traces.c6366c6 = {
      root: "c6366c6", kind: "commit", nodes: [], cut: [],
      head: { short: "c6366c6", date: "2026-12-22T10:00:00+01:00", subject: "the <b>subject</b>", source: o.source ?? "line", why: o.why ?? "" },
      entries: (o.entries ?? []).map((id) => traced(id, { nodes: [tnode("D-614", "up", id, "RULED BY")] })),
    };
  };
  test("a commit: its line, then one chart for each entry", async () => {
    commit({ entries: ["T-481"] });
    const v = await open("#/trace?root=c6366c6");
    expect(view(v)).toContain("c6366c6 2026-12-22 the <b>subject</b>");
    expect(cards(v).map((c) => c.getAttribute("data-card"))).toEqual(["D-614", "T-481"]);
    expect(card(v, "D-614").getAttribute("href")).toBe("#/trace?root=c6366c6&e=D-614");
    cleanup();
    seen = [];
    commit({ entries: ["T-481", "T-478"], why: "T-481 is one of the two: T-481 or T-478" });
    const two = await open("#/trace?root=c6366c6");
    expect(cards(two).map((c) => c.getAttribute("data-card"))).toEqual(["D-614", "T-481", "D-614", "T-478"]);
    expect(view(two)).toContain("one of the two");
    expect(seen).toEqual(["T-481"]); // the first chart only
  });

  test("a commit without an entry says why", async () => {
    commit({ source: "none" });
    const v = await open("#/trace?root=c6366c6");
    expect(view(v)).toContain("no task needed");
    cleanup();
    commit({ source: "gap", why: "T-99 is not in the ledger" });
    expect(view(await open("#/trace?root=c6366c6"))).toContain("T-99 is not in the ledger");
  });
});

describe("the view", () => {
  test("an unknown root is said in the server's words, as text", async () => {
    const root = "<b>T-99</b>&e=1";
    const v = await open(`#/trace?root=${encodeURIComponent(root)}`);
    expect(v.getByRole("alert").textContent).toContain(`no such entry ${root}`);
    expect(cards(v)).toEqual([]);
  });

  test("its tab is there only while a trace is open; it has no filter line", async () => {
    const v = await open("#/list");
    expect(v.queryByRole("tab", { name: "trace" })).toBeNull();
    expect(v.container.querySelector("[data-trace]")).toBeNull();
    expect(v.queryAllByRole("button", { name: /status/i })).not.toEqual([]);
    await go("#/trace?root=DB-293");
    expect(v.getByRole("tab", { name: "trace" }).getAttribute("aria-selected")).toBe("true");
    expect(v.queryAllByRole("button", { name: /status/i })).toEqual([]);
    await act(async () => {
      fireEvent.mouseDown(v.getByRole("tab", { name: "list" }), { button: 0 });
    });
    expect(location.hash).toBe("#/list");
    expect(v.queryByRole("tab", { name: "trace" })).toBeNull();
  });

  test("words typed in the search box are looked up in the list, as on the overview", async () => {
    const v = await open("#/trace?root=DB-293");
    const box = v.getByPlaceholderText(/search/);
    await act(async () => {
      fireEvent.change(box, { target: { value: "guard" } });
    });
    await act(async () => {
      fireEvent.keyDown(box, { key: "Enter" });
    });
    expect(location.hash).toBe("#/list?q=guard");
  });

  test("a change of the ledger asks again; the chart stays where it was scrolled to", async () => {
    const v = await open("#/trace?root=DB-293");
    const area = v.container.querySelector("[data-scroll]") as HTMLElement;
    area.scrollTop = 120;
    server.traces["DB-293"] = { ...DB293, nodes: DB293.nodes.slice(0, 5) };
    server.head = { ledger: "2", notes: "1" };
    await advance(POLL_MS);
    expect(server.calls["/api/trace?root=DB-293"]).toBe(2);
    expect(cards(v)).toHaveLength(6);
    expect(v.container.querySelector("[data-scroll]")).toBe(area);
    expect(area.scrollTop).toBe(120);
    expect(seen).toEqual(["DB-293"]);
  });

  test("another root never shows the chart of the one before", async () => {
    const v = await open("#/trace?root=DB-293");
    await go("#/trace?root=T-99");
    expect(cards(v)).toEqual([]);
    expect(v.getByRole("alert").textContent).toContain("no such entry T-99");
  });
});

describe("the trace over the page", () => {
  const dialog = (v: RenderResult): HTMLElement | null => v.queryByRole("dialog", { name: "Trace of DB-293" });
  const click = async (a: Element): Promise<void> => {
    await act(async () => {
      fireEvent.click(a);
      await vi.advanceTimersByTimeAsync(20);
    });
  };
  const esc = async (): Promise<void> => {
    await act(async () => {
      fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
      await vi.advanceTimersByTimeAsync(20);
    });
  };
  const from = "#/list?e=DB-293";
  const over = "#/list?e=DB-293&trace=DB-293";
  const openOver = async (): Promise<{ v: RenderResult; draft: HTMLTextAreaElement }> => {
    const v = await open(from);
    const draft = v.getByLabelText("new note on DB-293") as HTMLTextAreaElement;
    fireEvent.change(draft, { target: { value: "half a thought" } });
    const link = v.getByRole("link", { name: "trace" });
    expect(link.getAttribute("href")).toBe(over);
    expect(link.getAttribute("target")).toBeNull();
    await follow(link);
    return { v, draft };
  };

  test.each(["x", "Esc", "Back"])("%s closes it; the page below is as before, the note too", async (how) => {
    const { v, draft } = await openOver();
    const d = dialog(v) as HTMLElement;
    expect(d).toBeTruthy();
    expect(d.querySelectorAll("[data-card]")).toHaveLength(7);
    expect(d.querySelector("[data-desc]")).toBeNull(); // the chart alone
    if (how === "x") await click(within(d).getByRole("button", { name: "Close" }));
    if (how === "Esc") await esc();
    if (how === "Back") {
      await act(async () => {
        history.back();
        await vi.advanceTimersByTimeAsync(20);
      });
    }
    await advance(20);
    expect(dialog(v)).toBeNull();
    expect(location.hash).toBe(from);
    expect(v.getByLabelText("new note on DB-293")).toBe(draft);
    expect(draft.value).toBe("half a thought");
  });

  test("a card and a link stay inside, in place; the page entry stays; one step back closes", async () => {
    const { v } = await openOver();
    const d = dialog(v) as HTMLElement;
    const steps = history.length;
    await click(d.querySelector("[data-card=\"T-481\"]") as Element);
    expect(location.hash).toBe(over + "&te=T-481");
    expect(d.querySelector("[data-desc]")).toBeTruthy();
    await click(within(d).getByRole("link", { name: "trace" }));
    expect(location.hash).toBe("#/list?e=DB-293&trace=T-481&te=T-481");
    expect(history.length).toBe(steps);
    await act(async () => {
      history.back();
      await vi.advanceTimersByTimeAsync(20);
    });
    expect(location.hash).toBe(from);
  });

  test("its own tab: the trace view with the same root and entry", async () => {
    const { v } = await openOver();
    const full = (): string | null => v.getByRole("link", { name: "open in its own tab" }).getAttribute("href");
    expect(full()).toBe("/#/trace?root=DB-293");
    await click(v.getByRole("dialog").querySelector("[data-card=\"D-622\"]") as Element);
    expect(full()).toBe("/#/trace?root=DB-293&e=D-622");
    expect(v.getByRole("link", { name: "open in its own tab" }).getAttribute("target")).toBe("_blank");
  });

  test("in it the trace button is off for the origin of the layer, not of the page", async () => {
    const v = await open(over + "&te=DB-293");
    const button = within(dialog(v) as HTMLElement).getByRole("link", { name: "trace" });
    expect(button.getAttribute("aria-disabled")).toBe("true");
  });

  test("loaded with it (reload), x takes it off the address", async () => {
    const v = await open(over);
    await click(within(dialog(v) as HTMLElement).getByRole("button", { name: "Close" }));
    expect(dialog(v)).toBeNull();
    expect(location.hash).toBe(from);
  });

  test("Esc in a note box leaves the box and keeps the text; the next Esc closes", async () => {
    const { v } = await openOver();
    await click((dialog(v) as HTMLElement).querySelector('[data-card="T-481"]') as Element);
    const box = within(dialog(v) as HTMLElement).getByLabelText("new note on T-481") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "not yet sent" } });
    box.focus();
    await esc();
    expect(dialog(v)).toBeTruthy();
    expect(location.hash).toBe(over + "&te=T-481");
    expect(document.activeElement).toBe(dialog(v)); // not the page below: its keys would act there (crit44 2)
    expect(box.value).toBe("not yet sent");
    await esc();
    expect(dialog(v)).toBeNull();
    expect(location.hash).toBe(from);
  });

  test("Esc in the edit box of a stored note, too; its text is there when the layer opens again", async () => {
    const ts = "2026-12-22T09:00:00+01:00";
    server.notes = {
      notes: [{ id: "N-1", text: "x", links: ["T-481"], author: "user", created: ts, updated: ts, history: [] }], inbox: [],
    };
    const { v } = await openOver();
    const box = (): HTMLTextAreaElement =>
      within(dialog(v) as HTMLElement).getByLabelText("edit N-1") as HTMLTextAreaElement;
    const inLayer = (name: string): HTMLElement => within(dialog(v) as HTMLElement).getByRole("button", { name });
    await click((dialog(v) as HTMLElement).querySelector('[data-card="T-481"]') as Element);
    await click(inLayer("edit"));
    fireEvent.change(box(), { target: { value: "not yet sent" } });
    box().focus();
    await esc();
    expect(document.activeElement).toBe(dialog(v));
    expect(box().value).toBe("not yet sent");
    await esc();
    expect(dialog(v)).toBeNull();
    await go(over + "&te=T-481");
    expect(box().value).toBe("not yet sent");
    await click(inLayer("cancel"));
  });
});

describe("a label says built or checked only of what is finished (A8)", () => {
  const reviewed = { review: true, by: "crit1", owner: "crit1", built: "crit1", checks: [], checked: "" };
  const built = { owner: "exp1", built: "exp1", checks: [], checked: "" };
  const chart = (status: string): EntryTrace =>
    traced("T-481", {
      nodes: [
        tnode("T-478", "down", "T-481", "BUILT BY", { ...built, status }),
        tnode("T-480", "down", "T-481", "CHECKED BY?", { ...reviewed, status }),
      ],
    });
  const serve = (status: string): void => {
    server.ledger.entries = server.ledger.entries.map((e) => (/^T-4(78|80)$/.test(e.id) ? { ...e, status } : e));
    server.traces["T-481"] = chart(status);
  };
  const word = (v: RenderResult, id: string): string | null | undefined =>
    box(v, id).querySelector("[data-label]")?.textContent;

  test.each(["done", "staged"])("%s: built by, checked by", async (status) => {
    serve(status);
    const v = await open("#/trace?root=T-481");
    expect(["T-478", "T-480"].map((id) => word(v, id))).toEqual(["built by", "checked by crit1?"]);
    expect(legend(v)).toEqual(["built by", "checked by? (guess)"]);
    expect(box(v, "T-480").querySelector("[data-foot]")).toBeNull();
  });

  test.each(["open", "running", "shelved", "dropped"])("%s: work, review", async (status) => {
    serve(status);
    const v = await open("#/trace?root=T-481");
    expect(["T-478", "T-480"].map((id) => word(v, id))).toEqual(["work", "review?"]);
    expect(legend(v)).toEqual(["work", "review?"]);
    // the line and colour stay
    expect(box(v, "T-478").querySelector("[data-label]")?.className).toContain("text-blue-600");
    expect(box(v, "T-480").querySelector("[data-label]")?.className).toContain("text-green-700");
  });

  test("a legend with both says both; an unfinished review in the middle has no reviewer yet", async () => {
    server.traces["T-481"] = traced("T-481", {
      head: { ...reviewed, status: "running" },
      nodes: [
        tnode("T-478", "down", "T-481", "BUILT BY", built),
        tnode("T-480", "down", "T-481", "BUILT BY", { ...built, status: "open" }),
        tnode("D-614", "down", "T-481", "CHECKED BY?", reviewed),
        tnode("D-622", "down", "T-481", "CHECKED BY?", { ...reviewed, status: "running" }),
      ],
    });
    const v = await open("#/trace?root=T-481");
    expect(legend(v)).toEqual(["built by / work", "checked by? (guess) / review?"]);
    expect(box(v, "T-481").querySelector("[data-foot]")?.textContent).toBe("owner: crit1");
  });
});

describe("one selection for chart and time line, one origin (D-712)", () => {
  const REACH = ["D-1", "DB-293", "T-3", "T-4", "T-6"];
  // in the ledger's order; DB-293 is the origin, the kit draws T-4 and T-6 only
  const row = (id: string, links: string[] = []): ReturnType<typeof entry> =>
    entry(id, { links, status: "done", type: id.startsWith("D-") ? "decision" : id.startsWith("DB-") ? "debt" : "task" });
  const kitCards = [tnode("T-4", "up", "DB-293", "FOLLOWS", { more: 1 }), tnode("T-6", "down", "DB-293", "BUILT BY")];
  // the server's answer with the way to D-1
  const grown = (built = "builder of T-3") => traced("DB-293", {
    head: { type: "debt" }, reach: REACH, nodes: [
      tnode("D-1", "up", "T-3", "RULED BY?", { depth: 3 }),
      tnode("T-3", "up", "T-4", "FOLLOWS", { depth: 2, built, checks: [], checked: "" }),
      tnode("T-4", "up", "DB-293", "FOLLOWS"), kitCards[1],
    ],
  });
  beforeEach(() => {
    server.ledger.entries = [
      row("D-1"), row("T-3", ["D-1"]), row("T-4", ["T-3"]), row("DB-293", ["T-4"]), row("T-6", ["DB-293"]), row("T-9"),
    ];
    server.traces["DB-293"] = traced("DB-293", {
      head: { type: "debt" }, reach: REACH, nodes: kitCards,
      cut: [{ id: "D-1", why: "node cap", side: "up" }],
    });
    server.traces["DB-293+D-1"] = grown();
  });
  const inStrip = (v: RenderResult, id: string): HTMLElement =>
    v.container.querySelector<HTMLElement>(`[data-strip] [data-at="${id}"]`) ?? expect.fail(`no ${id} in the time line`);
  const drawn = (v: RenderResult): (string | null)[] => cards(v).map((c) => c.getAttribute("data-card"));
  const current = (v: RenderResult): (string | null)[] =>
    [...v.container.querySelectorAll("[aria-current]")].map((c) => c.getAttribute("data-card") ?? c.getAttribute("data-at"));

  test("a click in the time line selects the card in the chart and shows it there, and back", async () => {
    const v = await open("#/trace?root=DB-293");
    expect(current(v)).toEqual([]);
    await follow(inStrip(v, "T-6"));
    expect(location.hash).toBe("#/trace?root=DB-293&e=T-6");
    expect(current(v)).toEqual(["T-6", "T-6"]);
    expect(seen).toEqual(["DB-293", "T-6"]);
    fireEvent.click(card(v, "T-4"));
    await follow(card(v, "T-4"));
    expect(current(v)).toEqual(["T-4", "T-4"]);
    expect(seen).toEqual(["DB-293", "T-6"]); // clicked in the chart: it does not jump
    await follow(inStrip(v, "T-6"));
    expect(seen).toEqual(["DB-293", "T-6", "T-6"]);
    expect(server.calls["/api/trace?root=DB-293"]).toBe(1);
  });

  test("an entry outside the chart: the chart grows by the path to it, which stays", async () => {
    const v = await open("#/trace?root=DB-293");
    expect(view(v)).toContain("+ 1 more");
    expect(view(v)).toContain("1 more entry is not drawn, the chart is full: D-1");
    await follow(inStrip(v, "D-1"));
    expect(drawn(v)).toEqual(["D-1", "T-3", "T-4", "DB-293", "T-6"]);
    expect(current(v)).toEqual(["D-1", "D-1"]);
    expect(seen).toEqual(["DB-293", "D-1"]);
    expect(view(v)).not.toMatch(/\+ 1 more|not drawn/);
    expect(box(v, "D-1").getAttribute("data-rel")).toBe("RULED BY?");
    expect(v.container.querySelector("[role=alert]")).toBeNull();
    await follow(inStrip(v, "T-6"));
    expect(drawn(v)).toHaveLength(5);
    // a reload of the ledger: still there, nothing moves
    server.traces["DB-293+D-1"] = grown("exp7");
    server.head = { ledger: "2", notes: "1" };
    const before = [...seen];
    await advance(POLL_MS);
    expect(drawn(v)).toHaveLength(5);
    expect(box(v, "T-3").textContent).toContain("built by exp7");
    expect(seen).toEqual(before);
    // another origin starts anew
    await go("#/trace?root=T-6");
    await go("#/trace?root=DB-293");
    expect(drawn(v)).toEqual(["T-4", "DB-293", "T-6"]);
  });

  test("the chart before stays while the grown one is on its way", async () => {
    const real = fetch;
    let release = (): void => {};
    const held = new Promise<void>((done) => { release = done; });
    vi.stubGlobal("fetch", async (path: string, init?: RequestInit): Promise<Response> => {
      if (path.includes("&with=")) await held;
      return real(path, init);
    });
    const v = await open("#/trace?root=DB-293");
    const first = card(v, "T-4");
    await follow(inStrip(v, "D-1"));
    expect(drawn(v)).toEqual(["T-4", "DB-293", "T-6"]);
    release();
    await advance();
    expect(drawn(v)).toEqual(["D-1", "T-3", "T-4", "DB-293", "T-6"]);
    expect(card(v, "T-4")).toBe(first); // the same element: nothing was built anew
  });

  test("in the layer another origin does not take over the ways of the one before", async () => {
    server.ledger.entries = [...server.ledger.entries, row("T-7", ["T-4"])]; // the way to D-1 fits T-7 too
    server.traces["T-7"] = traced("T-7", { nodes: [tnode("T-4", "up", "T-7", "FOLLOWS")] });
    const v = await open("#/list?trace=DB-293&te=D-1");
    expect(server.calls["/api/trace?root=DB-293&with=D-1"]).toBe(1);
    const inLayer = (): (string | null)[] =>
      [...v.getByRole("dialog").querySelectorAll("[data-card]")].map((c) => c.getAttribute("data-card"));
    expect(inLayer()).toContain("D-1");
    await go("#/list?trace=T-7");
    expect(inLayer()).toEqual(["T-4", "T-7"]);
  });

  test("an entry without a path: the time line and the pane show it, the chart stays", async () => {
    const v = await open("#/trace?root=DB-293");
    await follow(inStrip(v, "T-9"));
    expect(drawn(v)).toEqual(["T-4", "DB-293", "T-6"]);
    expect(current(v)).toEqual(["T-9"]);
    expect(v.container.querySelector("[data-desc]")).toBeTruthy();
  });

  test("a file's chart never grows; the time line shows the selected entry", async () => {
    server.traces["src/a.py"] = {
      root: "src/a.py", kind: "path", head: { named_by: 1, traced: 1 }, cut: [], nodes: [tnode("T-4", "down", "", "CHANGED BY")],
    };
    const v = await open("#/trace?root=src%2Fa.py&e=T-3");
    expect(drawn(v)).toEqual(["T-4", "src/a.py"]);
    expect(current(v)).toEqual(["T-3"]);
    expect(card(v, "src/a.py").querySelector("[data-origin]")).toBeTruthy();
    // no way through the links starts at a file: what the chart holds is not pale all the same
    expect(inStrip(v, "T-4").className).not.toContain("border-dashed");
    expect(inStrip(v, "T-3").className).toContain("border-dashed");
  });

  test("the origin says so in chart and time line, also while it is the selected one", async () => {
    const v = await open("#/trace?root=DB-293&e=T-4");
    const marks = (): (string | null | undefined)[] =>
      [...v.container.querySelectorAll("[data-origin]")].map((m) => m.closest("a")?.textContent?.match(/DB-293|T-\d/)?.[0]);
    expect(marks()).toEqual(["DB-293", "DB-293"]);
    expect(v.container.querySelector("[data-origin]")?.textContent).toBe("origin of this trace");
    expect(box(v, "T-4").className).toContain("border-primary");
    expect(box(v, "DB-293").className).not.toContain("border-primary");
    await follow(card(v, "DB-293"));
    expect(marks()).toEqual(["DB-293", "DB-293"]);
    expect(current(v)).toEqual(["DB-293", "DB-293"]);
    expect(box(v, "DB-293").className).toContain("border-primary");
  });

  test("the trace button: a link with a looking glass, off for the origin itself", async () => {
    const v = await open("#/trace?root=DB-293&e=T-4");
    const link = v.getByRole("link", { name: "trace" });
    expect(link.getAttribute("href")).toBe("#/trace?root=T-4&e=T-4");
    expect(link.getAttribute("data-variant")).toBe("default");
    expect(link.querySelector("svg.lucide-search")).toBeTruthy();
    await follow(card(v, "DB-293"));
    const off = v.getByRole("link", { name: "trace" });
    expect(off.getAttribute("aria-disabled")).toBe("true");
    expect(off.getAttribute("href")).toBeNull();
    // without it a browser drops the focus of a link that lost its address; jsdom does not
    expect(off.getAttribute("tabindex")).toBe("0");
  });

  test("the keyboard stays on the trace button after it was used (crit63 3)", async () => {
    const v = await open("#/trace?root=DB-293&e=T-4");
    const button = v.getByRole("link", { name: "trace" });
    button.focus();
    await follow(button);
    expect(document.activeElement).toBe(button);
    expect(button.getAttribute("aria-disabled")).toBe("true");
  });
});

describe("the zoom of the chart (T-815)", () => {
  const TAB = "#/trace?root=DB-293";
  const OVER = "#/list?e=DB-293&trace=DB-293";
  const zoomed = (): HTMLElement => document.querySelector<HTMLElement>("[data-zoom]") ?? expect.fail("no chart");
  const shown = (): number => Number(zoomed().dataset.zoom);
  const area = (): HTMLElement => document.querySelector<HTMLElement>("[data-scroll]") ?? expect.fail("no chart");
  const press = (key: string, more: object = {}, at: Element = document.body): boolean => fireEvent.keyDown(at, { key, ...more });
  const button = (v: RenderResult, name: RegExp | string): HTMLButtonElement => v.getByRole("button", { name }) as HTMLButtonElement;
  let resized: () => void; // the chart's window has another size
  beforeEach(() => {
    resized = () => {};
    vi.stubGlobal("ResizeObserver", class {
      tell: () => void;
      constructor(tell: () => void) { this.tell = tell; }
      observe(el: Element): void {
        if (el.matches("[data-scroll]")) resized = this.tell;
      }
      unobserve(): void {}
      disconnect(): void {}
    });
  });

  test("the buttons go by steps and stop at 30 and 200 %; the number leads back to 100 and is read out", async () => {
    const v = await open(TAB);
    expect(shown()).toBe(100);
    const walk = (name: string): number[] => {
      const out: number[] = [];
      button(v, name).focus();
      for (let n = 0; n < 20 && button(v, name).getAttribute("aria-disabled") !== "true"; n++) {
        fireEvent.click(button(v, name));
        out.push(shown());
      }
      fireEvent.click(button(v, name)); // at the end: nothing changes, and it keeps the focus
      expect(shown()).toBe(out[out.length - 1]);
      expect(button(v, name).disabled).toBe(false);
      expect(document.activeElement).toBe(button(v, name));
      return out;
    };
    expect(walk("zoom in")).toEqual([110, 125, 150, 175, 200]);
    expect(walk("zoom out")).toEqual([175, 150, 125, 110, 100, 90, 80, 67, 50, 40, 30]);
    expect(zoomed().style.zoom).toBe("0.3");
    expect(v.container.querySelector("[aria-live]")?.textContent).toContain("30 %");
    fireEvent.click(button(v, /back to 100 %/));
    expect(shown()).toBe(100);
  });

  test.each([TAB, OVER])("the keys + - 0, on the tab and in the layer: %s", async (hash) => {
    await open(hash);
    press("+");
    press("+");
    expect(shown()).toBe(125);
    press("-");
    expect(shown()).toBe(110);
    for (const mod of [{ ctrlKey: true }, { metaKey: true }]) {
      expect(press("+", mod)).toBe(true); // the browser's own
      expect(press("0", mod)).toBe(true);
    }
    expect(shown()).toBe(110);
    press("0");
    expect(shown()).toBe(100);
  });

  test("in a text field the keys write", async () => {
    const v = await open(`${TAB}&e=T-481`);
    const box = v.getByLabelText("new note on T-481");
    box.focus();
    for (const key of ["+", "-", "0"]) expect(press(key, {}, box)).toBe(true);
    expect(shown()).toBe(100);
  });

  test("the wheel alone zooms more gently than a pinch: one swipe does not run from end to end", async () => {
    await open(TAB);
    expect(fireEvent.wheel(area(), { deltaY: -25 })).toBe(false);
    expect(shown()).toBe(105);
    press("0");
    // a swipe: large steps that fade out by themselves
    for (let d = 80; d > 1; d *= 0.9) fireEvent.wheel(area(), { deltaY: d, deltaX: 1 });
    expect(shown()).toBeGreaterThan(30);
    expect(shown()).toBeLessThan(80);
    // not over the line of time
    const now = shown();
    expect(fireEvent.wheel(document.querySelector("[data-strip]") as Element, { deltaY: 50 })).toBe(true);
    expect(shown()).toBe(now);
  });

  test("the wheel zooms with Ctrl or Cmd and keeps the page from it; sideways it scrolls", async () => {
    await open(TAB);
    const wheel = (init: WheelEventInit): boolean => fireEvent.wheel(area(), init);
    // with Shift, or a swipe that goes more sideways than up: the browser scrolls
    expect(wheel({ deltaY: -10, shiftKey: true })).toBe(true);
    expect(wheel({ deltaX: 30, deltaY: -10 })).toBe(true);
    expect(shown()).toBe(100);
    expect(wheel({ deltaY: -10, ctrlKey: true })).toBe(false);
    expect(shown()).toBe(111);
    expect(wheel({ deltaY: 10, metaKey: true })).toBe(false);
    expect(shown()).toBe(100);
    for (let n = 0; n < 30; n++) wheel({ deltaY: 500, ctrlKey: true });
    expect(shown()).toBe(30);
    for (let n = 0; n < 30; n++) wheel({ deltaY: -500, ctrlKey: true });
    expect(shown()).toBe(200);
  });

  test("it is kept for the next trace and after a reload; what is no zoom counts as 100", async () => {
    await open(TAB);
    press("-");
    await go("#/trace?root=T-481");
    server.traces["T-481"] = traced("T-481");
    await go(TAB);
    expect(shown()).toBe(90);
    for (const [kept, want] of [[null, 90], ["500", 100], ["x", 100], ["", 100]] as const) {
      cleanup();
      if (kept !== null) localStorage.setItem("rk-ui-trace-zoom", kept);
      await open(TAB);
      expect(shown()).toBe(want);
    }
  });

  test("a file and a commit have it too, without any relation to name", async () => {
    server.traces["x.py"] = { root: "x.py", kind: "path", head: { named_by: 0, traced: 0 }, cut: [], nodes: [] };
    server.traces.c6366c6 = {
      root: "c6366c6", kind: "commit", nodes: [], cut: [], entries: [traced("T-481")],
      head: { short: "c6366c6", date: "2026-12-22T10:00:00+01:00", subject: "s", source: "line", why: "" },
    };
    const v = await open("#/trace?root=x.py");
    fireEvent.click(button(v, "zoom in"));
    await go("#/trace?root=c6366c6");
    expect(shown()).toBe(110);
    expect(button(v, "fit")).toBeTruthy();
  });

  test.each(["button", "key"])("back to the origin by its %s: to the middle, with the focus, the zoom stays", async (how) => {
    const calls: [string, ScrollIntoViewOptions][] = [];
    Element.prototype.scrollIntoView = function (this: Element, how?: boolean | ScrollIntoViewOptions): void {
      calls.push([this.getAttribute("data-card") ?? "", how as ScrollIntoViewOptions]);
    };
    const back = (v: RenderResult): void => {
      calls.length = 0;
      if (how === "key") press("o");
      else fireEvent.click(button(v, "to the origin of this trace"));
    };
    const v = await open(TAB);
    press("-");
    await follow(card(v, "D-622")); // another box is selected and in the middle
    back(v);
    expect(calls).toEqual([["DB-293", { block: "center", inline: "center", behavior: "smooth" }]]);
    expect(document.activeElement).toBe(card(v, "DB-293"));
    expect(shown()).toBe(90);
    vi.stubGlobal("matchMedia", () => ({ matches: true })); // less motion
    back(v);
    expect(calls[0][1].behavior).toBe("auto");
    // a file, and a commit's first entry
    server.traces["x.py"] = { root: "x.py", kind: "path", head: { named_by: 0, traced: 0 }, cut: [], nodes: [] };
    server.traces.c6366c6 = {
      root: "c6366c6", kind: "commit", nodes: [], cut: [], entries: [traced("T-481"), traced("T-478")],
      head: { short: "c6366c6", date: "2026-12-22T10:00:00+01:00", subject: "s", source: "line", why: "" },
    };
    for (const [root, id] of [["x.py", "x.py"], ["c6366c6", "T-481"]]) {
      await go(`#/trace?root=${root}`);
      back(v);
      expect(calls.map((c) => c[0])).toEqual([id]);
      expect(document.activeElement).toBe(card(v, id));
    }
  });

  test("in a text field o is a letter", async () => {
    const v = await open(`${TAB}&e=T-481`);
    const box = v.getByLabelText("new note on T-481");
    box.focus();
    seen = [];
    expect(press("o", {}, box)).toBe(true);
    expect(seen).toEqual([]);
    expect(document.activeElement).toBe(box);
  });

  test("a dialog over the tab keeps its keys", async () => {
    await open(TAB);
    const over = document.body.appendChild(document.createElement("div"));
    over.setAttribute("role", "dialog");
    expect(press("+")).toBe(true);
    expect(shown()).toBe(100);
    over.remove();
    press("+");
    expect(shown()).toBe(110);
  });

  test("fit: at most 100 %, not kept for the next trace, nothing on a commit without entries", async () => {
    server.traces["T-481"] = traced("T-481");
    server.traces.c6366c6 = {
      root: "c6366c6", kind: "commit", nodes: [], cut: [], entries: [],
      head: { short: "c6366c6", date: "2026-12-22T10:00:00+01:00", subject: "s", source: "none", why: "" },
    };
    const v = await open(TAB);
    press("-");
    layOut(false, 100, 400); // twice as large would fit
    fireEvent.click(button(v, "fit"));
    expect(shown()).toBe(100);
    vi.restoreAllMocks();
    await go("#/trace?root=T-481");
    expect(shown()).toBe(90);
    await go("#/trace?root=c6366c6");
    layOut(false);
    fireEvent.click(button(v, "fit"));
    expect(shown()).toBe(90);
    vi.restoreAllMocks();
  });

  // a window of 800 x 400 px at (0, 0), a row of headings of 32 px and a chart of `wide` x `high`
  // with one card of 200 x 100 in its middle; `own`: a browser that tells sizes before the zoom.
  // The room around does not grow in step with the chart: at the sides half the window less half
  // a card, above and below what the page asks for
  const layOut = (own: boolean, high = 700, wide = 1600): (() => DOMRect) => {
    const beside = wide / 2 - 100; // the chart on one side of the card
    const z = (): number => shown() / 100;
    const room = (): number => {
      const [, by] = /^max\(0px, var\(--high, 0px\) \* ([\d.]+) - 1rem\)$/.exec(zoomed().style.getPropertyValue("--room")) ?? expect.fail("no room");
      return Math.max(0, parseFloat(area().style.getPropertyValue("--high")) * Number(by) - 16) * z();
    };
    const top = (): number => 32 * z() + room() - area().scrollTop; // of the chart
    let down = 0;
    Object.defineProperty(area(), "scrollTop", { // jsdom would scroll without an end
      configurable: true,
      get: () => down,
      set: (to: number) => { down = Math.max(0, Math.min(to, (32 + high) * z() + 2 * room() - 400)); },
    });
    const rect = (x: number, y: number, w: number, h: number): DOMRect => {
      const k = own ? z() : 1;
      return new DOMRect(x / k, y / k, w / k, h / k);
    };
    const cardAt = (): [number, number, number, number] => [
      400 - 100 * z() + beside * z() - area().scrollLeft, top() + (high / 2 - 50) * z(), 200 * z(), 100 * z(),
    ];
    for (const [key, size] of [["clientWidth", 800], ["clientHeight", 400]] as const) {
      Object.defineProperty(area(), key, { configurable: true, value: size });
    }
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element): DOMRect {
      if (this === area()) return new DOMRect(0, 0, 800, 400);
      if (this === zoomed()) return rect(-area().scrollLeft, -area().scrollTop, 800, (32 + high) * z() + 2 * room());
      if (this.matches('[data-card="DB-293"]')) return rect(...cardAt());
      const left = cardAt()[0] - beside * z();
      if (this.matches("section")) return rect(left, -area().scrollTop, wide * z(), (32 + high) * z() + 2 * room());
      if (this.matches("section > :first-child")) return rect(left, 0, wide * z(), 32 * z());
      return this.matches("[data-cards] > *") ? rect(left, top(), wide * z(), high * z()) : new DOMRect();
    });
    resized();
    return () => new DOMRect(...cardAt());
  };

  test.each([false, true])("the point under the pointer stays; sizes told before the zoom: %s", async (own) => {
    await open(TAB);
    const at = layOut(own);
    area().scrollLeft = 650;
    area().scrollTop = 200;
    const spot = (): number[] => [(500 - at().left) / at().width, (150 - at().top) / at().height];
    const before = spot();
    for (const deltaY of [-10, -10, 5]) {
      fireEvent.wheel(area(), { deltaY, ctrlKey: true, clientX: 500, clientY: 150 });
      spot().forEach((x, i) => expect(x).toBeCloseTo(before[i], 1));
    }
    expect(shown()).toBe(116);
    vi.restoreAllMocks();
  });

  test.each([false, true])("fit: the whole chart, in the middle; sizes told before the zoom: %s", async (own) => {
    const v = await open(TAB);
    const at = layOut(own);
    for (const start of ["zoom in", "zoom out"]) {
      fireEvent.click(button(v, start));
      area().scrollLeft = 0;
      fireEvent.click(button(v, "fit"));
      expect(shown()).toBe(50); // 1600 px into 800; the height alone would give 57
      expect(at().left + at().width / 2).toBeCloseTo(400, 0);
      expect(at().top + at().height / 2).toBeCloseTo(208, 0); // between the headings, 16 px, and 400
    }
    vi.restoreAllMocks();
  });

  test("what is in the middle stays there when the window changes its height", async () => {
    await open(TAB);
    const at = layOut(false);
    const off = (): number => at().top + at().height / 2 - (area().clientHeight + 32) / 2;
    area().scrollTop += off();
    for (const high of [500, 300, 400]) {
      Object.defineProperty(area(), "clientHeight", { configurable: true, value: high });
      resized();
      expect(off()).toBeCloseTo(0, 0);
    }
    vi.restoreAllMocks();
  });

  test.each([50, 100, 200])("a chart lower than the window moves up and down, and comes back to the middle; zoom %s", async (z) => {
    localStorage.setItem("rk-ui-trace-zoom", String(z));
    const v = await open(TAB);
    const at = layOut(false, 100);
    // as a browser centres: below the scroll padding
    Element.prototype.scrollIntoView = () => {
      area().scrollLeft += at().left + at().width / 2 - 400;
      area().scrollTop += at().top + at().height / 2 - (400 + parseFloat(area().style.scrollPaddingTop) * 16) / 2;
    };
    const middle = (): number[] => [at().left + at().width / 2, at().top + at().height / 2];
    const below = 200 + 16 * (z / 100); // the middle of what is below the headings
    const centred = (): void => middle().forEach((x, i) => expect(x).toBeCloseTo([400, below][i], 0));
    press("o");
    centred();
    for (const by of [-20, 20]) {
      const from = middle();
      const mouse = { pointerId: 1, pointerType: "mouse", button: 0, buttons: 1, clientX: 100 };
      fireEvent.pointerDown(area(), { ...mouse, clientY: 200 });
      fireEvent.pointerMove(area(), { ...mouse, clientX: 130, clientY: 200 + by });
      fireEvent.pointerUp(area(), { ...mouse, buttons: 0 });
      expect(middle()).toEqual([from[0] + 30, from[1] + by]);
      press("o");
      centred();
    }
    await advance(1); // a click right after a drag does not count
    area().scrollTop = 0;
    fireEvent.click(button(v, "fit"));
    expect(shown()).toBe(50);
    expect(middle()[0]).toBeCloseTo(400, 0);
    expect(middle()[1]).toBeCloseTo(208, 0);
    vi.restoreAllMocks();
  });

  test("a commit's charts: room above the first and below the last, not between them", async () => {
    server.traces.c6366c6 = {
      root: "c6366c6", kind: "commit", nodes: [], cut: [], entries: [traced("T-481"), traced("T-478"), traced("T-480")],
      head: { short: "c6366c6", date: "2026-12-22T10:00:00+01:00", subject: "s", source: "line", why: "" },
    };
    await open("#/trace?root=c6366c6");
    const has = (side: string): boolean[] =>
      [...zoomed().children].map((x) => x.querySelector(`[class*="[--${side}:"]`) !== null);
    expect(has("above")).toEqual([true, false, false]);
    expect(has("below")).toEqual([false, false, true]);
  });
});

describe("the chart moves with the mouse (T-823)", () => {
  const TAB = "#/trace?root=DB-293";
  const area = (): HTMLElement => document.querySelector<HTMLElement>("[data-scroll]") ?? expect.fail("no chart");
  const mouse = (what: "Down" | "Move" | "Up", at: Element, x: number, y: number, more: object = {}): boolean =>
    fireEvent[`pointer${what}`](at, {
      pointerId: 1, pointerType: "mouse", button: 0, buttons: what === "Up" ? 0 : 1, clientX: x, clientY: y, ...more,
    });
  const place = (): number[] => [area().scrollLeft, area().scrollTop];
  const start = async (hash = TAB): Promise<RenderResult> => {
    const v = await open(hash);
    // jsdom lays nothing out: without a size all of the chart would be scroll bar
    for (const key of ["clientWidth", "clientHeight"]) Object.defineProperty(area(), key, { configurable: true, value: 500 });
    area().scrollLeft = 300;
    area().scrollTop = 200;
    return v;
  };
  // whether a click on `el` reaches it: a browser sends one after the button is let go
  const clicked = (el: Element): boolean => {
    let got = false;
    const hear = (): void => void (got = true);
    el.addEventListener("click", hear);
    const free = fireEvent.click(el);
    el.removeEventListener("click", hear);
    if (!got) expect(free).toBe(false); // nor does the browser follow the link
    return got;
  };

  test.each(["the ground", "a card"])("a drag that starts on %s moves by the way of the pointer; no click follows", async (on) => {
    const v = await start();
    const from = on === "a card" ? card(v, "T-481") : area();
    mouse("Down", from, 100, 100);
    expect(place()).toEqual([300, 200]);
    mouse("Move", from, 70, 110);
    expect(place()).toEqual([330, 190]);
    expect(area().dataset.moving).toBe("");
    mouse("Move", document.body, -40, 160); // outside of the chart
    expect(place()).toEqual([440, 140]);
    mouse("Up", document.body, -40, 160);
    expect(area().dataset.moving).toBeUndefined();
    expect(clicked(from)).toBe(false);
    await advance(1);
    mouse("Move", from, 0, 0, { buttons: 0 });
    expect(place()).toEqual([440, 140]);
    expect(clicked(card(v, "T-481"))).toBe(true); // the next one counts
  });

  test("a small shake is a click", async () => {
    const v = await start();
    const c = card(v, "T-481");
    mouse("Down", c, 100, 100);
    mouse("Move", c, 102, 101);
    mouse("Up", c, 102, 101);
    expect(place()).toEqual([300, 200]);
    expect(clicked(c)).toBe(true);
  });

  test("touch, another button, Ctrl and a scroll bar do not drag; a link is not dragged by the browser", async () => {
    const v = await start();
    for (const [x, more] of [
      [100, { pointerType: "touch" }], [100, { button: 2, buttons: 2 }], [100, { ctrlKey: true }], [505, {}],
    ] as const) {
      mouse("Down", area(), x, 100, more);
      mouse("Move", area(), x - 50, 100, more);
      expect(place()).toEqual([300, 200]);
      mouse("Up", area(), x - 50, 100, more);
    }
    expect(fireEvent.dragStart(card(v, "T-481"))).toBe(false);
  });

  test("Esc, a cancelled pointer and a button let go unseen end it; Esc leaves the layer open", async () => {
    const v = await start("#/list?e=DB-293&trace=DB-293");
    const c = area().querySelector('[data-card="T-481"]') as Element;
    const drag = (): void => {
      area().scrollLeft = 300;
      mouse("Down", c, 100, 100);
      mouse("Move", c, 50, 100);
      expect(area().dataset.moving).toBe("");
    };
    const still = (): void => {
      expect(area().dataset.moving).toBeUndefined();
      mouse("Move", c, 0, 100);
      expect(area().scrollLeft).toBe(350);
    };
    drag();
    expect(fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" })).toBe(false);
    still();
    mouse("Up", c, 0, 100);
    expect(clicked(c)).toBe(false); // the button was still down
    await advance(20);
    expect(v.getByRole("dialog")).toBeTruthy();
    drag();
    fireEvent.pointerCancel(c, { pointerId: 1, pointerType: "mouse" });
    still();
    drag();
    mouse("Move", c, 40, 100, { buttons: 0 });
    still();
    expect(clicked(c)).toBe(true);
  });

  test("when the trace is left its listeners are gone", async () => {
    await start();
    const old = area();
    mouse("Down", old, 100, 100);
    mouse("Move", old, 50, 100);
    await go("#/list");
    expect(document.querySelector("[data-scroll]")).toBeNull();
    const place = old.scrollLeft;
    mouse("Move", document.body, 0, 100);
    mouse("Down", old, 100, 100);
    mouse("Move", document.body, 0, 100);
    expect(old.scrollLeft).toBe(place);
    expect(fireEvent.wheel(old, { deltaY: 50 })).toBe(true);
    expect(fireEvent.click(document.body)).toBe(true);
    expect(fireEvent.keyDown(document.body, { key: "+" })).toBe(true);
  });
});

test("the pattern behind the two sides: on at first, off by its button, also after a reload (T-828)", async () => {
  let v = await open("#/trace?root=DB-293");
  const button = (): HTMLElement => v.getByRole("button", { name: "pattern behind the two sides" });
  const state = (): [boolean, string | null] => [
    v.container.querySelector("[data-scroll]")?.hasAttribute("data-ground") ?? expect.fail("no chart"),
    button().getAttribute("aria-pressed"),
  ];
  const sides = (): (string | undefined)[] => // of the headings: they stay in both states
    ["Why it exists", "What came of it"].map((x) => v.getByText(x).closest<HTMLElement>("section")?.dataset.side);
  expect(state()).toEqual([true, "true"]);
  fireEvent.click(button());
  expect(state()).toEqual([false, "false"]);
  expect(localStorage.getItem("rk-ui-trace-ground")).toBe("off"); // a plain word, as ever
  expect(sides()).toEqual(["before", "after"]);
  cleanup();
  v = await open("#/trace?root=DB-293");
  expect(state()).toEqual([false, "false"]);
  fireEvent.click(button());
  expect(state()).toEqual([true, "true"]);
  expect(sides()).toEqual(["before", "after"]);
});

test("a trace that could not be loaded is asked again on a click", async () => {
  const kept = server.traces["DB-293"];
  delete server.traces["DB-293"];
  const v = await open("#/trace?root=DB-293");
  expect(v.getByRole("alert").textContent).toContain("could not load the trace");
  server.traces["DB-293"] = kept;
  fireEvent.click(v.getByRole("button", { name: "try again" }));
  await advance();
  expect(v.queryByRole("alert")).toBeNull();
  expect(v.container.querySelector("[data-scroll]")).toBeTruthy();
});

describe("the joining lines and the height of the chart", () => {
  test("the shared piece of line is well visible and has no head (A9)", async () => {
    server.traces["T-481"] = traced("T-481", {
      nodes: [
        tnode("DB-291", "up", "T-481", "BECAUSE OF", { type: "debt" }),
        tnode("D-614", "up", "T-481", "RULED BY", { type: "decision" }),
        tnode("T-478", "down", "T-481", "THEN"),
        tnode("D-622", "down", "T-481", "RAISED", { type: "debt" }),
      ],
    });
    const v = await open("#/trace?root=T-481");
    const wires = [...v.container.querySelectorAll<HTMLElement>("[data-scroll] [data-wire]")];
    const shared = wires.filter((w) => !w.dataset.rel);
    expect(shared).toHaveLength(2); // one on each side of the middle box
    for (const w of shared) {
      expect(w.querySelector("[data-head], svg")).toBeNull();
      expect(w.firstElementChild?.className).toContain("h-0.5");
      expect(w.firstElementChild?.className).toContain("bg-muted-foreground");
    }
    // every coloured piece that reaches a box keeps its head
    expect(wires.filter((w) => w.dataset.rel).every((w) => w.querySelector("[data-head]"))).toBe(true);
  });

  test("the chart keeps a smallest height, else the page scrolls (A12)", async () => {
    const v = await open("#/trace?root=DB-293");
    expect(v.container.querySelector("[data-scroll]")?.parentElement?.className).toContain("min-h-48");
  });
});
