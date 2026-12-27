// The step from the trace's nodes to the trees that are drawn (T-546), and its address.
import { expect, test, vi } from "vitest";
import { tnode, traced } from "@/lib/fakeServer";
import { formatRoute, parseRoute } from "@/lib/route";
import { notDrawn, traceHref, trees, type Twig } from "@/lib/trace";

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
