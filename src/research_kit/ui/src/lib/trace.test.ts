// The step from the trace's nodes to the trees that are drawn (T-546), and its address.
import { expect, test, vi } from "vitest";
import { entry, tnode, traced } from "@/lib/fakeServer";
import { formatRoute, parseRoute, type Entry } from "@/lib/ledger";
import { extend, notDrawn, pathTo, reachable, traceHref, trees, type Twig } from "@/lib/trace";

// "T-481(T-478 T-480)": a card and the ones under it
const show = (of: Twig[]): string =>
  of.map((t) => t.n.id + (t.kids.length ? `(${show(t.kids)})` : "") + (t.rest && ` [${t.rest}]`)).join(" ");

test("an entry: what led to it and what came of it are two trees", () => {
  const t = trees(traced("DB-293", {
    nodes: [
      tnode("DB-291", "up", "DB-293", "BECAUSE OF"),
      tnode("T-481", "up", "DB-293", "FOLLOWS"),
      tnode("D-614", "up", "DB-291", "RULED BY", { depth: 2 }),
      tnode("T-478", "up", "T-481", "FOLLOWS", { depth: 2 }),
      tnode("T-480", "up", "T-481", "FOLLOWS", { depth: 2 }),
      tnode("D-622", "down", "DB-293", "DECIDED AFTER"),
    ],
  }));
  expect(show(t.up)).toBe("DB-291(D-614) T-481(T-478 T-480)");
  expect(show(t.down)).toBe("D-622");
});

test("what came of it: built, then, raised, decided, the rest; in each the oldest first; the way to it by time", () => {
  const t = trees(traced("D-1", {
    nodes: [
      tnode("T-9", "up", "D-1", "FOLLOWS"), tnode("DB-8", "up", "D-1", "BECAUSE OF"),
      tnode("F-1", "down", "D-1", "LATER"), tnode("D-2", "down", "D-1", "DECIDED AFTER"),
      tnode("DB-2", "down", "D-1", "RAISED"), tnode("T-2", "down", "D-1", "BUILT BY"),
      tnode("T-3", "down", "D-1", "BUILT BY"), tnode("T-4", "down", "D-1", "THEN"),
      tnode("T-5", "down", "D-1", "CHECKED BY?"),
    ],
  }));
  expect(show(t.up)).toBe("T-9 DB-8");
  expect(show(t.down)).toBe("T-2 T-3 T-5 T-4 DB-2 D-2 F-1");
});

test("what is left out below an entry is said there, what the cap cut once for the whole chart", () => {
  const t = traced("T-1", {
    nodes: [
      tnode("D-1", "up", "T-1", "RULED BY"),
      tnode("T-2", "down", "T-1", "THEN", { more: 3 }), tnode("T-3", "down", "T-2", "THEN", { depth: 2 }),
    ],
    cut: [
      { id: "D-1", why: "hub: 28 links" }, { id: "T-8", why: "node cap" }, { id: "T-9", why: "node cap" },
      { id: "T-8", why: "node cap" },
    ],
  });
  const { up, down } = trees(t);
  expect(show(up)).toBe("D-1 [28 links: select it, then trace]");
  expect(show(down)).toBe("T-2(T-3) [+ 3 more]");
  expect(notDrawn(t)).toEqual(["T-8", "T-9"]);
});

test("a file: the entries that name it and the decisions behind them all lead to it", () => {
  const t = trees({
    root: "src/a.py", kind: "path", head: { named_by: 2, traced: 1 }, cut: [],
    nodes: [
      tnode("T-2", "down", "", "CHANGED BY"), tnode("D-1", "up", "T-2", "RULED BY", { depth: 2 }),
      tnode("T-1", "down", "", "NAMED BY"),
    ],
  });
  expect(show(t.up)).toBe("T-2(D-1) T-1");
  expect(t.down).toEqual([]);
});

test("the address: `root` belongs to the trace, any text in it comes back as it was", () => {
  expect(parseRoute("#/trace?root=DB-293&e=T-481")).toMatchObject({ tab: "trace", root: "DB-293", e: "T-481" });
  expect(formatRoute(parseRoute("#/trace?root=DB-293&e=T-481"))).toBe("#/trace?root=DB-293&e=T-481");
  const odd = 'src/a b&c=d#e?"<b>%2F+ü.py';
  const at = formatRoute({ ...parseRoute("#/trace"), root: odd });
  expect(at).not.toContain(odd);
  expect(parseRoute(at)).toMatchObject({ tab: "trace", root: odd, e: null });
  // another tab has no root: the trace is closed
  expect(formatRoute({ ...parseRoute("#/trace?root=T-1&e=T-2"), tab: "list" })).toBe("#/list?e=T-2");
  expect(parseRoute("#/list?root=T-1").root).toBe("");
});

// a ledger in its order: "T-2 T-1" is the entry T-2 that links to T-1
const book = (...of: string[]): Entry[] =>
  of.map((x) => {
    const [id, ...links] = x.split(" ");
    return entry(id, { links, type: id.startsWith("D-") ? "decision" : id.startsWith("DB-") ? "debt" : "task" });
  });

test("the path to an entry: the shortest, every step older or every step newer (D-712)", () => {
  const es = book("T-1", "T-2 T-1", "T-3 T-2 T-5", "T-4 T-3 T-1", "T-5 T-4", "T-6");
  expect(pathTo(es, "T-5", "T-1")).toEqual(["T-4", "T-1"]);
  expect(pathTo(es, "T-1", "T-5")).toEqual(["T-4", "T-5"]);
  expect(pathTo(es, "T-5", "T-2")).toEqual(["T-3", "T-2"]); // here the older one holds the link
  for (const to of ["T-6", "T-5", "T-99"]) expect(pathTo(es, "T-5", to)).toBeNull();
  // the place in the ledger decides, not the number
  expect(pathTo(book("T-9", "T-1 T-9"), "T-1", "T-9")).toEqual(["T-9"]);
});

test("no path: a zigzag, a hub on the way, a link that only records a supersede", () => {
  // T-1 and T-2 are tied by a later entry only
  expect(pathTo(book("T-1", "T-2", "T-3 T-1 T-2"), "T-2", "T-1")).toBeNull();
  const many = Array.from({ length: 11 }, (_, i) => `T-${20 + i} D-1`);
  const es = book("T-1", "D-1 T-1", "T-2 D-1", ...many); // D-1 has 13 links
  expect(pathTo(es, "T-2", "T-1")).toBeNull();
  expect(pathTo(es, "T-2", "D-1")).toEqual(["D-1"]); // to a hub, and from one
  expect(pathTo(es, "D-1", "T-1")).toEqual(["T-1"]);
  expect(pathTo(book("T-1", "D-1 T-1", "T-2 D-1", ...many.slice(1)), "T-2", "T-1")).toEqual(["D-1", "T-1"]); // 12
  const old = book("D-1", "D-2 D-1");
  expect(pathTo(old, "D-2", "D-1")).toEqual(["D-1"]);
  old[1].extra = { supersedes: "D-1" };
  expect(pathTo(old, "D-2", "D-1")).toBeNull();
});

test("reachable: exactly the entries that have a path", () => {
  const many = Array.from({ length: 11 }, (_, i) => `T-${20 + i} D-1`);
  const es = book("T-1", "D-1 T-1", "T-2 D-1", "T-3 T-2", "T-4 T-1", "T-5", ...many); // D-1 is a hub
  expect([...reachable(es, "T-2")].sort()).toEqual(["D-1", "T-2", "T-3"]);
  for (const root of es.map((e) => e.id)) {
    const by = es.map((e) => e.id).filter((id) => id === root || pathTo(es, root, id));
    expect([...reachable(es, root)].sort()).toEqual(by.sort());
  }
});

test("of two paths of one length the one that is partly drawn", () => {
  const es = book("T-1", "T-2 T-1", "T-3 T-1", "T-4 T-2 T-3");
  expect(pathTo(es, "T-4", "T-1", new Set(["T-3"]))).toEqual(["T-3", "T-1"]);
  expect(pathTo(es, "T-4", "T-1", new Set(["T-2"]))).toEqual(["T-2", "T-1"]);
});

test("a chart grows by what is missing of a path, from its last card that is drawn", () => {
  const es = book("D-1", "DB-1 D-1", "T-1 DB-1", "T-2 T-1", "T-3 T-2");
  const t = traced("T-3", {
    nodes: [tnode("T-2", "up", "T-3", "FOLLOWS"), tnode("T-1", "up", "T-2", "FOLLOWS", { depth: 2 })],
  });
  const path = ["T-2", "T-1", "DB-1", "D-1"];
  expect(extend(t, es, [])).toBe(t);
  const more = extend(t, es, [path]);
  expect(show(trees(more).up)).toBe("T-2(T-1(DB-1(D-1)))");
  expect(more.nodes.find((n) => n.id === "DB-1")).toMatchObject(
    { parent: "T-1", side: "up", depth: 3, label: "LINKED", date: "2026-11-13" },
  );
  expect(more.nodes.find((n) => n.id === "D-1")).toMatchObject({ parent: "DB-1", side: "up", depth: 4, label: "RULED BY" });
  expect(extend(more, es, [path])).toBe(more); // each once
  expect(t.nodes).toHaveLength(2); // the kit's own list stays as it came
});

test("a way with a link taken back, or an entry that is gone, is not drawn (crit63 2)", () => {
  const es = book("T-1", "T-2 T-1", "T-3 T-2");
  const t = traced("T-3");
  const way = [["T-2", "T-1"]];
  expect(extend(t, es, way).nodes).toHaveLength(2);
  expect(extend(t, book("T-1", "T-2", "T-3 T-2"), way)).toBe(t); // the link
  expect(extend(t, es.slice(1), way)).toBe(t); // the entry: T-1
});

test("the labels of what came of it are the kit's (story/trace.py `_label`)", () => {
  const es = book(
    "D-1", "T-1 D-1", "T-2 T-1", "T-3 T-1", "T-4 T-1", "DB-1 T-1", "D-2 T-1", "F-1 T-1", "T-5 D-1",
    "T-6 T-1", "T-7 T-1", "T-8 T-1", "F-2 T-1",
  );
  es[3].title = "Review of T-1";
  es[4].owner = "crit12";
  es[7].type = "event";
  es[8] = { ...es[8], title: "the guard", written: "Review T-1: the guard" }; // the title as it was written counts
  es[9].owner = "blind2";
  es[10].owner = "critic"; // a critic's name is the whole owner
  es[11].owner = "subcrit1";
  es[12].type = "deferred";
  const kids = ["T-2", "T-3", "T-4", "DB-1", "D-2", "F-1", "T-6", "T-7", "T-8", "F-2"].map((id) => ["T-1", id]);
  const t = extend(traced("D-1"), es, [["T-1"], ["T-5"], ...kids]);
  expect(Object.fromEntries(t.nodes.map((n) => [n.id, n.label]))).toEqual({
    "T-1": "BUILT BY?", "T-2": "THEN", "T-3": "CHECKED BY?", "T-4": "CHECKED BY?", "DB-1": "RAISED",
    "D-2": "DECIDED AFTER", "F-1": "LATER", "T-5": "CHECKED BY?", "T-6": "CHECKED BY?", "T-7": "THEN",
    "T-8": "THEN", "F-2": "RAISED",
  });
  expect(t.nodes.every((n) => n.side === "down")).toBe(true);
});

test("who built it is what the ledger records, whatever its age; the side goes with it (DB-364)", () => {
  const drawn = (es: Entry[], root: string, ...ids: string[]): string[] =>
    extend(traced(root), es, ids.map((id) => [id])).nodes.map((n) => `${n.id} ${n.side} ${n.label}`);
  const es = book("T-1", "D-1 T-1", "T-2 D-1", "T-3 D-1");
  es[1].extra = { then: "T-1, T-2" };
  expect(drawn(es, "D-1", "T-1", "T-2", "T-3")).toEqual(["T-1 down BUILT BY", "T-2 down BUILT BY", "T-3 down LINKED"]);
  expect(drawn(es, "T-1", "D-1")).toEqual(["D-1 up RULED BY"]);
  es[1].extra = { then: "later: with T-9, T-2" }; // recorded, but it names nobody
  expect(drawn(es, "D-1", "T-1", "T-2")).toEqual(["T-1 up FOLLOWS", "T-2 down LINKED"]);
  es[1].extra = {};
  expect(drawn(es, "D-1", "T-2")).toEqual(["T-2 down BUILT BY?"]);
  expect(drawn(es, "T-2", "D-1")).toEqual(["D-1 up RULED BY?"]); // the same from the other end (DB-369)
  const debt = book("T-1", "DB-1", "T-2 DB-1");
  debt[0].extra = { fixes: "DB-1" }; // the older task found the debt and repairs it; no link says so
  expect(drawn(debt, "DB-1", "T-1", "T-2")).toEqual(["T-1 down BUILT BY", "T-2 down LINKED"]);
  expect(drawn(debt, "T-1", "DB-1")).toEqual(["DB-1 up REPAIRS"]);
  expect(drawn(debt, "T-2", "DB-1")).toEqual(["DB-1 up LINKED"]);
  const named = book("DB-1", "D-1 DB-1", "T-1 D-1", "T-2 D-1"); // the decision names the debt
  named[1].extra = { then: "DB-1" };
  named[2].extra = { fixes: "DB-1" };
  expect(drawn(named, "D-1", "DB-1", "T-1", "T-2")).toEqual(["DB-1 up BECAUSE OF", "T-1 down BUILT BY", "T-2 down LINKED"]);
});

// the ledger and the pairs of test_trace_says_the_same_certainty_from_both_ends (tests/test_story.py)
test("a link reads as recorded, as guessed or as a mere link from both of its entries, like the kit's (DB-369)", () => {
  const es = book(
    "D-1", "D-2", "DB-1", "DF-1", "T-1 D-1 D-2 DB-1 DF-1", "T-2 D-2", "T-3 D-1 D-2 DB-1 T-1", "D-3 D-1 T-1",
    "E-1 D-1", "DF-2 D-1 DB-1", "T-4 E-1",
  );
  const by = (id: string): Entry => es.find((e) => e.id === id) ?? expect.fail(id);
  by("D-2").extra = { then: "T-2" };
  by("T-2").extra = { fixes: "DB-1" };
  by("T-3").title = "Review: both";
  by("DF-1").type = by("DF-2").type = "deferred";
  by("E-1").type = "event";
  const label = (root: string, id: string): string => extend(traced(root), es, [[id]]).nodes[0].label;
  const pairs = [
    ["D-2", "T-2", "BUILT BY", "RULED BY"],
    ["DB-1", "T-2", "BUILT BY", "REPAIRS"],
    ["D-1", "T-1", "BUILT BY?", "RULED BY?"],
    ["DF-1", "T-1", "BUILT BY?", "BECAUSE OF?"],
    ["D-2", "T-1", "LINKED", "LINKED"],
    ["DB-1", "T-1", "LINKED", "LINKED"],
    ["D-1", "T-3", "CHECKED BY?", "RULED BY?"],
    ["D-2", "T-3", "CHECKED BY?", "RULED BY?"],
    ["DB-1", "T-3", "CHECKED BY?", "BECAUSE OF?"],
    ["T-1", "T-3", "CHECKED BY?", "FOLLOWS"],
    ["T-1", "D-3", "DECIDED AFTER", "FOLLOWS"],
    ["D-1", "D-3", "DECIDED AFTER", "RULED BY"],
    ["D-1", "E-1", "LATER", "RULED BY"],
    ["D-1", "DF-2", "RAISED", "RULED BY"],
    ["DB-1", "DF-2", "RAISED", "BECAUSE OF"],
    ["E-1", "T-4", "BUILT BY?", "EARLIER"],
  ];
  expect(pairs.map(([old, late]) => [old, late, label(old, late), label(late, old)])).toEqual(pairs);
});

test("a deferred that led to the origin is its BECAUSE OF, for a task a guess", () => {
  const es = book("F-1", "T-1 F-1");
  es[0].type = "deferred";
  expect(extend(traced("T-1"), es, [["F-1"]]).nodes[0].label).toBe("BECAUSE OF?");
  es[1].type = "decision";
  expect(extend(traced("T-1"), es, [["F-1"]]).nodes[0].label).toBe("BECAUSE OF");
});

test("only a card nearer the origin, on the same side, counted an added entry as left out", () => {
  const es = book("T-1", "T-2 T-1", "T-3 T-2", "T-4 T-3", "T-5 T-4 T-2"); // T-2 is added, to the left of T-4
  const t = traced("T-4", {
    nodes: [
      tnode("T-3", "up", "T-4", "FOLLOWS", { more: 1 }),
      tnode("T-1", "up", "T-3", "FOLLOWS", { depth: 2, more: 1 }), // older than T-2: not on the way out
      tnode("T-5", "down", "T-4", "THEN", { more: 1 }), // the other side
    ],
  });
  const more = extend(t, es, [["T-3", "T-2"]]);
  expect(Object.fromEntries(more.nodes.map((n) => [n.id, n.more]))).toEqual({ "T-1": 1, "T-2": 0, "T-3": 0, "T-5": 1 });
});

test("an added entry no longer counts as left out, and stands in the order of time", () => {
  const es = book("T-1", "T-2 T-1", "T-3 T-1", "T-4 T-2 T-3", "T-5 T-2", "T-6 T-1");
  const t = traced("T-1", {
    nodes: [
      tnode("T-2", "down", "T-1", "THEN", { more: 2 }), tnode("T-3", "down", "T-1", "THEN", { more: 1 }),
      tnode("T-5", "down", "T-2", "THEN", { depth: 2 }),
    ],
    cut: [{ id: "T-6", why: "node cap", side: "down" }, { id: "T-4", why: "node cap", side: "down" }],
  });
  const more = extend(t, es, [["T-2", "T-4"]]);
  expect(show(trees(more).down)).toBe("T-2(T-4 T-5) [+ 1 more] T-3");
  expect(notDrawn(more)).toEqual(["T-6"]);
});

test("a commit's trace keeps the entry in the pane: a hash is no entry (T-563)", () => {
  const at = (hash: string, to: string): string => {
    vi.stubGlobal("location", { hash });
    return traceHref(to);
  };
  expect(at("#/list?e=T-1", "abc1234")).toBe("#/list?e=T-1&trace=abc1234");
  expect(at("#/list?e=T-1&trace=D-1&te=T-2", "abc1234")).toBe("#/list?e=T-1&trace=abc1234&te=T-2");
  expect(at("#/trace?root=D-1&e=T-2", "abc1234")).toBe("#/trace?root=abc1234&e=T-2");
  expect(at("#/list?e=T-1&trace=D-1&te=T-2", "T-3")).toBe("#/list?e=T-1&trace=T-3&te=T-3");
  vi.unstubAllGlobals();
});
