// The trail behind the two arrows of a detail pane (D-713).
import { expect, test } from "vitest";
import { parseRoute } from "@/lib/ledger";
import { nearest, NO_TRAIL, pass, visit, type Place, type Trail } from "@/useTrail";

const p = (e: string, root = ""): Place => ({ e, root });
const walk = (...of: Place[]): Trail => of.reduce(visit, NO_TRAIL);
const show = (t: Trail): string => t.places.map((x, i) => (i === t.at ? `[${x.e}${x.root && "@" + x.root}]` : x.e + (x.root && "@" + x.root))).join(" ");

test("the places in order; a new one after a step back drops what was ahead", () => {
  const t = walk(p("T-1"), p("T-2"), p("T-3"));
  expect(show(t)).toBe("T-1 T-2 [T-3]");
  expect(show(visit({ ...t, at: 0 }, p("T-9")))).toBe("T-1 [T-9]");
  expect(visit({ ...t, at: 0 }, p("T-1"))).toEqual({ ...t, at: 0 }); // where one is: what is ahead stays
});

test("the same entry again is the same place, another chart is another one", () => {
  expect(show(walk(p("T-1"), p("T-1")))).toBe("[T-1]");
  expect(show(walk(p("T-1", "D-1"), p("T-1", "T-1")))).toBe("T-1@D-1 [T-1@T-1]");
  expect(show(walk(p("T-1", "D-1"), p("T-1")))).toBe("[T-1@D-1]"); // on a tab without chart
  expect(show(walk(p("T-1"), p("T-1", "D-1")))).toBe("[T-1@D-1]"); // the chart is learnt
});

test("the rows passed over share one place; a selected one keeps its own", () => {
  const down = pass(pass(walk(p("T-1"), p("T-2")), p("T-3")), p("T-4"));
  expect(show(down)).toBe("T-1 T-2 [T-4]");
  // the address changed with the step: no new selection
  expect(show(pass(visit(down, p("T-4")), p("T-5")))).toBe("T-1 T-2 [T-5]");
  // a clicked entry stays
  expect(show(pass(visit(down, p("T-9")), p("T-5")))).toBe("T-1 T-2 T-4 T-9 [T-5]");
  // so does the place an arrow led to, and what was ahead goes
  expect(show(pass({ ...down, at: 1, passing: false }, p("T-5")))).toBe("T-1 T-2 [T-5]");
  expect(show(pass(NO_TRAIL, p("T-5")))).toBe("[T-5]");
});

test("the nearest place that can be shown and changes the screen", () => {
  const t = walk(p("T-1"), p("N-1"), p("T-2"), p("T-3"), p("T-2"));
  const to = (x: Place) => (x.e === "N-1" ? null : { e: x.e });
  const at = (where: Trail, by: -1 | 1, e: string) => nearest(where, by, to, parseRoute(`#/list?e=${e}`));
  expect(at(t, -1, "T-2")).toEqual({ at: 3, id: "T-3", go: { e: "T-3" } });
  expect(at({ ...t, at: 2 }, -1, "T-2")).toEqual({ at: 0, id: "T-1", go: { e: "T-1" } }); // N-1 is passed over
  expect(at({ ...t, at: 2 }, -1, "T-1")).toBeNull(); // nothing would change
  expect(at(t, 1, "T-2")).toBeNull();
});
