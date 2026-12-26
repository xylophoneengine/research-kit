import { expect, test } from "vitest";
import { cardDate } from "@/components/board/Board";
import { earlierTitles } from "@/components/pane/words";
import {
  byType,
  type Group,
  releaseDay,
  revealTarget,
  sortGroups,
  stageGroups,
  stageSpan,
} from "@/components/stages/groups";
import { entryDay, tsDay } from "@/lib/entry";
import { visible } from "@/lib/list";
import type { Entry, Ledger } from "@/lib/types";
import { base, d1, ev, L, localDay, route, s1, t1, t2, vst } from "@/lib/testEntries";

// B3: stages with a number go by it (orderStages, test below); these have none: by id number
test("stageGroups: stages without a number by id number, unstaged last, items by day", () => {
  const s2: Entry = { ...s1, id: "S-2", title: "software parser", status: "done",
    created: "2026-11-02T09:00:00+01:00", updated: "2026-11-09T09:00:00+01:00" };
  const s10: Entry = { ...s1, id: "S-10", created: "2026-11-20T09:00:00+01:00" };
  const late: Entry = { ...t2, id: "T-5", created: "2026-11-15T09:00:00+01:00" };
  const early: Entry = { ...t2, id: "T-3", created: "2026-11-14T09:00:00+01:00" };
  const inS2: Entry = { ...t2, id: "T-6", stage: "S-2", created: "2026-11-04T09:00:00+01:00" };
  const all = [s10, s1, s2, late, early, inS2, d1];
  const g = stageGroups(all, all);
  expect(g.map((x) => x.key)).toEqual(["S-1", "S-2", "S-10", ""]); // 2 before 10
  expect(g[0].items.map((e) => e.id)).toEqual(["T-3", "T-5"]);
  expect(g[0].live).toBe(true);
  expect([g[1].first, g[1].last, g[1].live]).toEqual(["2026-11-02", "2026-11-09", false]);
  expect(g[3].items.map((e) => e.id)).toEqual(["D-1"]);
  expect(g[3].stage).toBeNull();
  expect(stageGroups(all, [s1]).map((x) => x.key)).toEqual(["S-1"]); // no unstaged group
  // a filter that hides the stage entries keeps the stages that hold visible items
  expect(stageGroups(all, [inS2]).map((x) => x.key)).toEqual(["S-2"]);
  // the route sort orders the items inside each group; the stage path keeps its order
  const keys = (gs: ReturnType<typeof stageGroups>): string[] => gs.map((x) => x.key);
  const first = (gs: ReturnType<typeof stageGroups>): string[] => gs[0].items.map((e) => e.id);
  expect(first(sortGroups(g, "default", false))).toEqual(["T-3", "T-5"]);      // as today
  expect(first(sortGroups(g, "id", true))).toEqual(["T-5", "T-3"]);
  expect(first(sortGroups(g, "default", true))).toEqual(["T-5", "T-3"]);       // reverses today's order
  expect(first(sortGroups(g, "created", true))).toEqual(["T-5", "T-3"]);
  expect(keys(sortGroups(g, "id", true))).toEqual(["S-1", "S-2", "S-10", ""]);
});

test("byType: builtin order first, declared types after by name", () => {
  const mk = (id: string, type: string): Entry => ({ ...t1, id, type });
  const g = byType([mk("X-1", "zeta"), mk("D-1", "decision"), mk("T-1", "task"), mk("T-2", "task"), mk("A-1", "alpha")]);
  expect(g.map((x) => x.type)).toEqual(["task", "decision", "alpha", "zeta"]);
  expect(g[0].items).toHaveLength(2);
});

// R1 (guard): the stages tab (the storyline) keeps the stage filter (T-124, C1)
test("stages tab keeps the stage filter (T-96, R1)", () => {
  const a = vst("S-1", "open", "01-software-a"), b = vst("S-2", "open", "02-paper-b");
  const inA: Entry = { ...t2, id: "T-5", stage: "S-1" };
  const inB: Entry = { ...t2, id: "T-6", stage: "S-2" };
  const LT: Ledger = { ...L, entries: [a, b, inA, inB] };
  const rows = visible(LT, route("#/stages?status=all&stage=S-1"));
  expect(stageGroups(LT.entries, rows).map((g) => g.key)).toEqual(["S-1"]);
});

// R4 (D-109, I4): a planned stage shows its queue place, no dates; the other spans stay
test("stageSpan: a planned stage shows its queue place, no dates (T-96, R4)", () => {
  const grp = (stage: Entry | null, o: Partial<Group> = {}): Group =>
    ({ key: stage?.id ?? "", stage, items: [], first: "", last: "", live: false, ...o });
  const ps = vst("S-2", "planned", "paper-b");
  const q = ["S-3", "S-2", "S-4"];
  expect(stageSpan(grp({ ...ps, status_at: "2026-11-02" }, { first: "2026-11-02", last: "2026-11-09" }), q)).toBe("queue 2 of 3");
  expect(stageSpan(grp({ ...ps, id: "S-3" }), q)).toBe("queue 1 of 3");
  expect(stageSpan(grp({ ...ps, id: "S-4" }), q)).toBe("queue 3 of 3");
  expect(stageSpan(grp({ ...ps, id: "S-8" }, { first: "2026-11-02" }), q)).toBe(""); // not in the queue
  expect(stageSpan(grp(ps, { first: "2026-11-02" }), undefined)).toBe(""); // older kit: no plan
  // the unstaged group has no stage: the days of its entries, as before
  expect(stageSpan(grp(null, { first: "2026-11-02", last: "2026-11-09" }), q)).toBe("2026-11-02 to 2026-11-09");
  // (T-105) the spans of the other stages: see "stageSpan: opened to closed" below
});

// T-105 R18 (DB-76, D-121): the span of a stage is opened to closed: opened = when a planned
// stage was opened, else the created date; closed = when it got its status; open: now. The
// last update is not in it. Both moments come from the server (tests/test_ui.py).
test("stageSpan: opened to closed, not to the last update (T-105, R18)", () => {
  const at = (d: string): string => `2026-11-${d}T09:00:00+01:00`;
  const q = ["S-9"];
  // the group as the timeline builds it: an entry of the stage is newer than any close
  const group = (stage: Entry): Group => {
    const late: Entry = { ...t2, id: "T-9", stage: stage.id, created: at("20"), updated: at("20") };
    const g = stageGroups([stage, late], [stage, late]).find((x) => x.key === stage.id);
    if (!g) throw new Error("no group");
    return g;
  };
  const stg = (status: string, o: Partial<Entry> = {}): Entry =>
    ({ ...vst("S-1", status, "01-software-a"), created: at("02"), updated: at("20"), ...o });
  const span = (stage: Entry): string => stageSpan(group(stage), q);
  // done, shelved, dropped: to that day, not to the later update of the stage or of its entries
  for (const status of ["done", "shelved", "dropped"]) {
    expect(span(stg(status, { status_at: at("09") })), status).toBe("2026-11-02 to 2026-11-09");
  }
  expect(span(stg("open", { status_at: at("12") }))).toBe("2026-11-02 to now");
  // opened from planned: from that day, not from the created date
  expect(span(stg("open", { opened_at: at("10"), status_at: at("10") }))).toBe("2026-11-10 to now");
  expect(span(stg("done", { opened_at: at("10"), status_at: at("18") }))).toBe("2026-11-10 to 2026-11-18");
  // (DB-77 L1/F1) an imported stage: no close known, or one that came later
  const imp = (status: string, status_at?: string): Entry =>
    stg(status, { created: "2026-03-02T09:00:00+01:00", extra: { imported: true, date: "2026-03-02" }, status_at });
  expect(span(imp("done"))).toBe("2026-03-02");
  expect(span(imp("done", at("19")))).toBe("2026-03-02 to 2026-11-19");
  expect(span(imp("open"))).toBe("2026-03-02 to now");
  // no usable start date: no date
  expect(span(stg("open", { created: "" }))).toBe("no date");
});

// R10 (I4): what a reveal reaches. (T-105: the stateless `revealKey` and its assertions
// are gone; when a reveal is due is Storyline's, see load.test.tsx)
test("revealTarget: the stage or the card with its place in its type (T-96, R10)", () => {
  const items = [t1, d1, t2];
  // the target: null when this block does not hold the selection; the stage itself when
  // the selection is the stage or is filtered out; else the card and its place in its type
  expect(revealTarget(items, "T-2", true)).toEqual({ card: true, type: "task", idx: 1 });
  expect(revealTarget(items, "T-1", true)).toEqual({ card: true, type: "task", idx: 0 });
  expect(revealTarget(items, "D-1", true)).toEqual({ card: true, type: "decision", idx: 0 });
  expect(revealTarget(items, "S-1", true)).toEqual({ card: false }); // the stage itself
  expect(revealTarget(items, "T-9", true)).toEqual({ card: false }); // filtered out
  expect(revealTarget(items, "T-2", false)).toBeNull();
  expect(revealTarget(items, null, true)).toBeNull();
});

test("B3: the stage path in plan order (orderStages), not by id; unstaged last", () => {
  const sg = (id: string, title: string, status: string): Entry =>
    ({ ...base, id, type: "stage", title, status, owner: "", stage: "" });
  // S-7 was planned early (low id) but comes after S-8 in the plan
  const all = [sg("S-7", "paper-later", "planned"), sg("S-8", "08-software-b", "done"),
    sg("S-5", "07-software-a", "done"), { ...t2, stage: "" }];
  expect(stageGroups(all, all, { "S-7": "~09" }).map((g) => g.key)).toEqual(["S-5", "S-8", "S-7", ""]);
  // no forecast for a planned stage (older kit): it has no number, so it goes after the numbered ones
  expect(stageGroups(all, all).map((g) => g.key)).toEqual(["S-5", "S-8", "S-7", ""]);
});

test("DB-189: day slices are the local day, not the writer's: tsDay, entryDay, earlierTitles until, stageGroups, cardDate", () => {
  // 23:30 at -10:00 is the next day in most zones east of it; every slice must agree with the local clock
  const late = "2026-11-13T23:30:00-10:00";
  expect(tsDay(late)).toBe(localDay(late));
  expect(tsDay("2026-11-13")).toBe("2026-11-13");
  expect(tsDay("not a time")).toBe("");
  expect(entryDay({ ...base, id: "T-5", type: "task", title: "t", status: "open", owner: "", stage: "", created: late })).toBe(localDay(late));
  const evs = [
    ev(1, "2026-11-10T09:00:00+01:00", "set", "S-2", { title: "a" }), ev(2, late, "set", "S-2", { title: "b" }),
  ];
  expect(earlierTitles(evs, "S-2")).toEqual([{ title: "a", until: localDay(late) }]);
  // a closed stage's last day is its update day, in local time
  const st: Entry = { ...base, id: "S-2", type: "stage", title: "02-x", status: "done", owner: "", stage: "", updated: late };
  expect(stageGroups([st], [st])[0].last).toBe([localDay(base.created), localDay(late)].sort().pop());
  // the board card's day: the day it got its status, local; a release's day too
  const t: Entry = {
    ...base, id: "T-6", type: "task", title: "t", status: "done", owner: "", stage: "", status_at: late, released_at: late,
  };
  const day = localDay(late);
  expect(cardDate(t, new Map())).toBe(`closed ${day}`);
  expect(releaseDay(t)).toBe(day);
  expect(releaseDay({ ...t, extra: { date: "2026-10-01" } })).toBe("2026-10-01"); // a date of its own
  expect(releaseDay({ ...t, released_at: undefined })).toBe(entryDay(t));
});

test("DB-198: stageSpan's open and close days are the local day, not the writer's (DB-189)", () => {
  // 23:30 at -10:00 is the next day east of it; the span reads the local clock like the detail pane
  const late = "2026-11-13T23:30:00-10:00";
  const st: Entry = { ...base, id: "S-1", type: "stage", title: "01-x", status: "done", owner: "", stage: "", created: late, updated: late, opened_at: late, status_at: late };
  const day = localDay(late);
  expect(stageSpan(stageGroups([st], [st])[0], undefined)).toBe(`${day} to ${day}`);
});
