// The overview's pure parts (T-522), without a DOM: what the strip shows under a filter,
// the words of a chapter, and the address the viewer opens on.
import { expect, test } from "vitest";
import { block, chapter, item, row, work } from "@/lib/fakeServer";
import { formatRoute, parseRoute } from "@/lib/ledger";
import {
  again, byWho, chapters, facts, flip, found, KINDS, kindOn, marks, releaseSpan, shownItems, storyPath, unrecorded,
  warnings, window_, type Item,
} from "@/lib/overview";

const ids = (xs: { id: string }[]): string[] => xs.map((x) => x.id);

test("the viewer opens on the overview; every other address keeps its meaning", () => {
  for (const h of ["", "#", "#/", "#/overview", "#/overview?e=T-5"]) expect(parseRoute(h).tab, h).toBe("overview");
  // old bookmarks
  expect(parseRoute("#/T-5")).toMatchObject({ tab: "list", e: "T-5" });
  expect(parseRoute("#/?e=T-5")).toMatchObject({ tab: "list", e: "T-5" });
  expect(parseRoute("#/?q=abc")).toMatchObject({ tab: "list", q: "abc" });
  expect(parseRoute("#/nope").tab).toBe("list");
  expect(formatRoute({ ...parseRoute(""), e: "T-5" })).toBe("#/overview?e=T-5"); // a link on the overview stays there
});

const ITEMS: Item[] = [
  item("decision", "D-1"),
  item("done", "T-1"),
  item("dropped", "T-2"),
  item("stage", "S-1"),
  item("event", "E-1", { shown: true }), // a pinned one
  item("event", "E-2", { shown: false }),
  item("other", "T-3", { shown: false }),
  item("decision", "D-9"),
  item("release", "D-9", { what: "released 0.3.8" }),
];

test("strip filter: the default follows `shown`, a switch rules its kind, all shows everything", () => {
  // releases, stages, decisions, events, dropped work, finished work, the rest: as `rk story`
  expect(ids(shownItems(ITEMS, {}))).toEqual(["D-9", "S-1", "D-1", "E-1", "T-2", "T-1"]);
  expect(ids(shownItems(ITEMS, { event: true }))).toContain("E-2");
  expect(ids(shownItems(ITEMS, { event: false }))).not.toContain("E-1");
  expect(ids(shownItems(ITEMS, { other: true }))).toEqual(["D-9", "S-1", "D-1", "E-1", "T-2", "T-1", "T-3"]);
  const all = Object.fromEntries(KINDS.map((k) => [k, true]));
  expect(ids(shownItems(ITEMS, all))).toEqual(["D-9", "S-1", "D-1", "E-2", "E-1", "T-2", "T-1", "T-3"]);
  expect(shownItems([], {})).toEqual([]);
});

test("inside a kind the newest stands first", () => {
  const xs = [item("done", "T-1"), item("decision", "D-1"), item("done", "T-2"), item("decision", "D-2")];
  expect(ids(shownItems(xs, {}))).toEqual(["D-2", "D-1", "T-2", "T-1"]);
});

test("a release stands there once, as the release; without that switch it is the decision again", () => {
  expect(shownItems(ITEMS, {}).filter((x) => x.id === "D-9").map((x) => x.kind)).toEqual(["release"]);
  expect(shownItems(ITEMS, { release: false }).filter((x) => x.id === "D-9").map((x) => x.kind)).toEqual(["decision"]);
});

test("a switch: what it shows and what a click makes of it", () => {
  expect(KINDS.filter((k) => kindOn({}, k))).toEqual(["release", "stage", "decision", "dropped", "done"]);
  expect(flip({}, "decision")).toEqual({ decision: false });
  expect(flip({ decision: false }, "decision")).toEqual({ decision: true });
  expect(flip({}, "event")).toEqual({ event: true });
});

test("the story is asked for with the visit the page holds, the first time without one", () => {
  expect(storyPath(null)).toBe("/api/story");
  expect(storyPath("")).toBe("/api/story?visit="); // no earlier visit was known: stays so
  expect(storyPath("2026-12-21T18:40:00+01:00")).toBe("/api/story?visit=2026-12-21T18%3A40%3A00%2B01%3A00");
});

test("the days of a stage as a reader writes them", () => {
  expect(window_(block("S-1", { open: true, from: "2026-12-22", to: "" }))).toBe("since 2026-12-22");
  expect(window_(block("S-1", { open: false, from: "2026-12-12", to: "2026-12-22" }))).toBe("2026-12-12 to 2026-12-22");
  expect(window_(block("S-1", { open: false, from: "2026-12-12", to: "2026-12-12" }))).toBe("2026-12-12");
  expect(window_(block("S-1", { open: false, from: "", to: "" }))).toBe("");
});

test("chapters: newest first, planned stages apart", () => {
  const got = chapters([
    block("S-1", { status: "done" }), block("S-2", { status: "planned" }), block("S-3", { status: "open", open: true }),
  ]);
  expect(ids(got.told)).toEqual(["S-3", "S-1"]);
  expect(ids(got.planned)).toEqual(["S-2"]);
  expect(chapters([])).toEqual({ told: [], planned: [] });
});

test("chapters: the order is the day a stage was opened, not the order of writing down", () => {
  const at = (id: string, from: string, o: Parameters<typeof block>[1] = {}) => block(id, { from, ...o });
  // S-1 was written first and opened after S-2
  expect(ids(chapters([at("S-1", "2026-12-10", { status: "open", open: true }), at("S-2", "2026-12-02")]).told)).toEqual(
    ["S-1", "S-2"],
  );
  // the same day: the kit's order stays, but the one still open is the newest; without a day: its place
  expect(ids(chapters([
    at("S-1", "2026-12-05", { status: "open", open: true }), at("S-2", "2026-12-05"), at("S-3", ""),
    at("S-4", "2026-12-05"), at("S-5", "2026-12-01"),
  ]).told)).toEqual(["S-1", "S-4", "S-3", "S-2", "S-5"]);
});

test("the stage filter finds the ids beside a result and behind the reason, and what happened to a turn", () => {
  const b = block("S-10", {
    chapter: chapter({
      why: "It broke.", why_from: ["D-631"],
      result: [{ text: "Four tools work.", ids: ["T-490", "D-2"], verdict: "" }],
      turns: [{ id: "D-3", title: "a turn", how: "replaced by D-9" }],
    }),
  });
  expect(found(b, ["t-490"])).toEqual(["", "T-490", ", D-2: Four tools work.", 0]); // beside its sentence
  expect(found(b, ["d-631"])).toEqual(["", "D-631", ": It broke.", -1]);
  expect(found(b, ["replaced", "d-9"])?.[1]).toBe("replaced");
  expect(found(b, ["tools"])?.[3]).toBe(0); // the result it was cut from
  expect(found(b, ["broke"])?.[3]).toBe(-1);
});

test("the numbers of a chapter; what was not asked for then is not called unchecked", () => {
  expect(facts(chapter({ open: 14, to_do: 3, proof: [2, 2], unrecorded: 0 }))).toEqual([
    "14 open", "3 decisions to carry out", "2 of 2 finished tasks checked",
  ]);
  expect(facts(chapter({ open: 0, to_do: 1, proof: [0, 1], unrecorded: 0 }))).toEqual([
    "1 decision to carry out", "0 of 1 finished task checked",
  ]);
  expect(facts(chapter({ open: 0, to_do: 0, proof: [3, 151], unrecorded: 146 }))).toEqual([
    "3 of 151 finished tasks checked, 146 without a record",
  ]);
  expect(facts(chapter({ open: 0, to_do: 0, proof: [0, 151], unrecorded: 151 }))).toEqual([
    "151 tasks finished, no check recorded",
  ]);
  expect(facts(chapter({ open: 0, to_do: 0, proof: [0, 1], unrecorded: 1 }))).toEqual([
    "1 task finished, no check recorded",
  ]);
  expect(facts(chapter({ open: 0, to_do: 0, proof: [0, 0], unrecorded: 0 }))).toEqual([]);
});

test("finished debts and other entries stand beside the tasks, in the words of `rk story`", () => {
  const said = (finished: Record<string, number>, proof: [number, number], unrecorded = 0): string[] =>
    facts(chapter({ finished, proof, unrecorded }));
  expect(said({ claim: 1, deferred: 10, debt: 90 }, [0, 0])).toEqual([
    "90 debts, 10 deferred entries and 1 claim entry finished", // one order, whatever came first in the ledger
  ]);
  expect(said({ debt: 90, deferred: 10 }, [0, 139], 139)).toEqual([
    "139 tasks, 90 debts and 10 deferred entries finished, no check recorded for the tasks",
  ]);
  expect(said({ debt: 25 }, [12, 40], 9)).toEqual(["40 tasks and 25 debts finished, 12 of 40 tasks checked, 9 without a record"]);
  expect(said({ debt: 1 }, [0, 1], 1)).toEqual(["1 task and 1 debt finished, no check recorded for the task"]);
  expect(said({ debt: 1, deferred: 1, claim: 2 }, [0, 0])).toEqual(["1 debt, 1 deferred entry and 2 claim entries finished"]);
  expect(said({ debt: 3 }, [1, 1])).toEqual(["1 task and 3 debts finished, 1 of 1 task checked"]);
});

test("the marks of a why and a result are words", () => {
  expect(marks(chapter({ why_by: "agent" })).why).toEqual(["written by the agent"]);
  expect(marks(chapter({ why_by: "afterwards" })).why).toEqual(["written afterwards"]);
  expect(marks(chapter({ why_by: "user" })).why).toEqual([]);
  expect(marks(chapter({ checked: "yes" })).result).toEqual(["checked"]);
  expect(marks(chapter({ checked: "not checked" })).result).toEqual(["not checked"]);
  expect(marks(chapter({ checked: "not recorded then" })).result).toEqual([]); // the text itself says it
  expect(marks(chapter({ checked: "" })).result).toEqual([]);
});

test("a result that was not checked says so on the folded line too (B7)", () => {
  const said = { text: "Nobody looked.", ids: [], verdict: "" };
  expect(warnings(chapter({ checked: "not checked", result: [said] }), 0)).toEqual(["not checked"]);
  expect(warnings(chapter({ checked: "yes", result: [said] }), 0)).toEqual([]);
  // the line shows another sentence than the result, for example the reason
  expect(warnings(chapter({ checked: "not checked", result: [said] }), -1)).toEqual([]);
});

test("check again: the changed record stands at its sentence; an unknown line is shown whole", () => {
  const c = chapter({
    result: [
      { text: "It uses A.", ids: ["D-2"], verdict: "supported" },
      { text: "It is fast.", ids: ["T-1"], verdict: "supported" },
    ],
    again: ["1. It uses A. (D-2 superseded by D-3)"],
  });
  expect(again(c, 0)).toBe("D-2 superseded by D-3");
  expect(again(c, 1)).toBe("");
  expect(again({ ...c, again: ["2. other words"] }, 1)).toBe("other words");
  expect(again({ ...c, again: [] }, 0)).toBe("");
  // ten sentences: "1." is not "10."
  expect(again({ ...c, again: ["10. It uses A. (x)"] }, 0)).toBe("");
});

test("a thread says once, with numbers, what was not recorded then", () => {
  const old = "not recorded then";
  expect(unrecorded([
    row("D-1", { because: old, state: old, work: [work("T-1", { proof: old }), work("T-2", { proof: "120 passed" })] }),
    row("D-2", { because: old, state: "carried out", work: [work("T-3", { proof: "done, not checked" })] }),
  ])).toBe("not recorded then: the reason of 2 decisions, what followed from 1 decision, the check of 1 finished task");
  expect(unrecorded([row("", { decision: {}, state: "", work: [work("T-1", { proof: old })] })])).toBe(
    "not recorded then: the check of 1 finished task",
  );
  expect(unrecorded([row("D-1", { because: "a reason" })])).toBe("");
  expect(unrecorded([])).toBe("");
});

test("the stage filter finds an id that left a title (T-563)", () => {
  const b = block("S-1", {
    title: "close it", about: ["S-10"],
    chapter: chapter({
      turns: [{ id: "D-1", title: "build X", about: ["DB-268"], how: "" }],
      dropped: [{ id: "T-2", title: "the old way", about: ["DB-7"] }],
    }),
  });
  expect(found(b, ["s-10"])).toBeNull(); // in its head line
  expect(found(b, ["db-268"])?.[1]).toBe("DB-268");
  expect(found(b, ["db-7"])?.[1]).toBe("DB-7");
  expect(found(b, ["db-999"])).toBeUndefined();
});

test("who did it: the user or an agent", () => {
  expect(byWho("user")).toBe("by the user");
  expect(byWho("exp14")).toBe("by agent exp14");
  expect(byWho("")).toBe("");
});

test("releases of a stage in one word", () => {
  expect(releaseSpan([])).toBe("");
  expect(releaseSpan(["0.3.8"])).toBe("released 0.3.8");
  expect(releaseSpan(["0.3.8", "0.3.3", "0.3.2"])).toBe("released 0.3.2 to 0.3.8"); // the kit lists the newest first
});
