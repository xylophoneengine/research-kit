import { expect, test } from "vitest";
import {
  BOARD_COLS,
  BOARD_FOLDED,
  boardCol,
  cardDate,
  colShown,
  dropCol,
  moveCol,
  normOrder,
} from "@/components/board/Board";
import { stageGroups } from "@/components/stages/groups";
import { shownStatus, statusCounts, STATUSES } from "@/lib/entry";
import { sortBy, sortDefault, visible } from "@/lib/list";
import type { Entry, Ledger } from "@/lib/types";
import { ids, L, route, s1, t1, t2 } from "@/lib/testEntries";

test("boardCol: deferred column holds open and running deferred entries only", () => {
  const e = (type: string, status: string): Entry => ({ ...t1, type, status });
  expect(boardCol(e("task", "open"))).toBe("open");
  expect(boardCol(e("task", "running"))).toBe("running");
  expect(boardCol(e("deferred", "open"))).toBe("deferred");
  expect(boardCol(e("deferred", "running"))).toBe("deferred");
  expect(boardCol(e("deferred", "done"))).toBe("done");
  expect(boardCol(e("deferred", "dropped"))).toBe("dropped");
  expect(boardCol(e("task", "shelved"))).toBe("shelved");
  expect(boardCol(e("decision", "superseded"))).toBe("superseded");
  // every column the board lists is reachable: each of the 8 statuses lands in a column (T-96)
  const cols = STATUSES.map((s) => boardCol(e("task", s)));
  expect(STATUSES).toHaveLength(8);
  for (const c of cols) expect(BOARD_COLS).toContain(c);
  expect(new Set(cols).size).toBe(STATUSES.length);
  expect(BOARD_COLS).toHaveLength(9);
});

// T-124 C3: the board's column order. Default as the spec lists it; a stored order is
// completed and cleaned; a move swaps with the next shown column; a drop takes the place
test("board column order: default, normOrder, moveCol, dropCol (T-124, C3)", () => {
  expect(BOARD_COLS).toEqual([
    "running", "open", "staged", "planned", "deferred", "done", "shelved", "superseded", "dropped",
  ]);
  expect(normOrder(undefined)).toEqual(BOARD_COLS);
  expect(normOrder("x")).toEqual(BOARD_COLS);
  // unknown names and repeats dropped, missing columns appended in default order
  expect(normOrder(["done", "nope", "open", "done", 7])).toEqual([
    "done", "open", "running", "staged", "planned", "deferred", "shelved", "superseded", "dropped",
  ]);
  const o = ["a", "b", "c", "d"];
  expect(moveCol(o, "b", -1, o)).toEqual(["b", "a", "c", "d"]);
  expect(moveCol(o, "b", 1, o)).toEqual(["a", "c", "b", "d"]);
  expect(moveCol(o, "a", -1, o)).toEqual(o); // at the edge
  expect(moveCol(o, "d", 1, o)).toEqual(o);
  // "b" and "c" hidden: a click on "a" right swaps with "d", the next one shown
  expect(moveCol(o, "a", 1, ["a", "d"])).toEqual(["d", "b", "c", "a"]);
  expect(dropCol(o, "a", "c")).toEqual(["b", "c", "a", "d"]);
  expect(dropCol(o, "d", "b")).toEqual(["a", "d", "b", "c"]);
  expect(dropCol(o, "b", "b")).toEqual(o);
  expect(o).toEqual(["a", "b", "c", "d"]); // inputs are not changed
});

// T-133 (D-143): the card's date line by column
test("cardDate: word and day by column (T-133)", () => {
  const e = (o: Partial<Entry>): Entry =>
    ({ ...t2, created: "2026-11-05T09:00:00+01:00", status_at: "2026-11-08T10:00:00+01:00", ...o });
  const none = new Map<string, Entry>();
  const d = (x: Entry): string => cardDate(x, none);
  expect(d(e({ status: "open" }))).toBe("created 2026-11-05");
  expect(d(e({ status: "planned" }))).toBe("created 2026-11-05");
  expect(d(e({ status: "open", type: "deferred" }))).toBe("created 2026-11-05"); // the deferred column
  expect(d(e({ status: "running" }))).toBe("started 2026-11-08");
  expect(d(e({ status: "staged" }))).toBe("staged 2026-11-08");
  expect(d(e({ status: "done" }))).toBe("closed 2026-11-08");
  const bare = (o: Partial<Entry>): Entry => e({ status_at: undefined, ...o }); // the server knows no day
  expect(d(bare({ status: "dropped" }))).toBe("closed 2026-11-05"); // created
  expect(d(bare({ status: "running", started: "2026-11-12T12:00:00+01:00" }))).toBe("started 2026-11-12"); // midday: the same local day in any zone (DB-189)
  expect(d(bare({ status: "done", extra: { imported: true, date: "2026-03-02" } }))).toBe("closed 2026-03-02");
  expect(d(e({ status: "done", created: "" }))).toBe("closed 2026-11-08"); // no day, but a status day
  expect(d(bare({ status: "done", created: "" }))).toBe("closed"); // no day at all
  // a claimed stage shows running and is stored open: the day of the open is no start
  expect(d(e({ type: "stage", status: "open", shown: "running", claim: "aaaaaaaa-1" }))).toBe("started 2026-11-05");
  // an open entry shown as shelved with its stage: the stage's day
  const stg: Entry = { ...s1, id: "S-4", status: "shelved", status_at: "2026-11-15T10:00:00+01:00" };
  expect(cardDate(e({ stage: "S-4", shown: "shelved" }), new Map([[stg.id, stg]]))).toBe("closed 2026-11-15");
});

// R3 (D-108, D-112, I3, I4): default per column, a hand choice wins
test("colShown: planned only when the ledger has something planned, a hand choice wins (T-96, R3)", () => {
  expect(BOARD_FOLDED).toEqual(["shelved", "dropped", "superseded"]);
  for (const c of ["shelved", "dropped", "superseded"]) expect(colShown(c, 5, {}), c).toBe(false);
  expect(colShown("planned", 0, {})).toBe(false);
  expect(colShown("planned", 1, {})).toBe(true);
  expect(colShown("planned", 7, {})).toBe(true);
  for (const c of ["running", "open", "deferred", "staged", "done"]) expect(colShown(c, 0, {}), c).toBe(true);
  // a hand choice wins, both ways, whatever the count says
  expect(colShown("shelved", 0, { shelved: true })).toBe(true);
  expect(colShown("open", 3, { open: false })).toBe(false);
  expect(colShown("planned", 0, { planned: true })).toBe(true);
  expect(colShown("planned", 4, { planned: false })).toBe(false);
  expect(colShown("done", 0, { shelved: true })).toBe(true); // another column's choice is no choice
});

test("status staged: own status, filter entry and board column between running and done, never open (T-59)", () => {
  const mk = (id: string, type: string, status: string): Entry => ({ ...t1, id, type, status, started: "" });
  const kit = ["open", "running", "staged", "done", "dropped", "superseded", "shelved", "planned"];
  // every status the kit can send is a filter entry and lands in a board column the board lists
  for (const s of kit) {
    expect(STATUSES, s).toContain(s);
    expect(BOARD_COLS, s).toContain(boardCol(mk("T-9", "task", s)));
  }
  expect(boardCol(mk("DB-1", "debt", "staged"))).toBe("staged");
  expect(boardCol(mk("DF-1", "deferred", "staged"))).toBe("staged");
  expect(BOARD_COLS.indexOf("staged")).toBeGreaterThan(BOARD_COLS.indexOf("running"));
  expect(BOARD_COLS.indexOf("staged")).toBeLessThan(BOARD_COLS.indexOf("done"));
  // the default list filter is open + running + staged (the kit's open list), after the open ones
  const db = mk("DB-1", "debt", "staged");
  const LS: Ledger = { ...L, entries: [...L.entries, db] };
  expect(ids(visible(LS, route("#/list")))).toEqual(["T-1", "T-2", "S-1", "DB-1"]);
  expect(ids(visible(LS, route("#/list?status=staged")))).toEqual(["DB-1"]);
  expect(ids(visible(LS, route("#/list?status=all")))).toContain("DB-1");
  expect(sortDefault([db, t2], LS.types).map((e) => e.id)).toEqual(["T-2", "DB-1"]); // after open
});

test("shown status: the kit's `shown` is displayed, `status` when it is missing (T-64)", () => {
  const sp: Entry = { ...s1, id: "S-2", status: "planned" };
  const sh: Entry = { ...s1, id: "S-3", status: "shelved" };
  const inP: Entry = { ...t2, id: "T-8", stage: "S-2", shown: "planned" };   // open, in a planned stage
  const inS: Entry = { ...t2, id: "T-9", stage: "S-3", shown: "shelved" };   // open, in a shelved stage
  const df: Entry = { ...t2, id: "DF-1", type: "deferred", stage: "S-2", shown: "planned" };
  const old: Entry = { ...t2, id: "T-10", stage: "S-2" };                    // older kit: no `shown`
  const LP: Ledger = { ...L, entries: [t1, t2, sp, sh, inP, inS, df, old] };
  expect(shownStatus(inP)).toBe("planned");
  expect(shownStatus(old)).toBe("open");
  // default list (open + running + staged): shown planned / shelved are out, stored open without `shown` stays
  expect(ids(visible(LP, route("#/list")))).toEqual(["T-1", "T-2", "T-10"]);
  expect(ids(visible(LP, route("#/list?status=planned")))).toEqual(["T-8", "S-2", "DF-1"]); // default order: type, then id
  expect(ids(visible(LP, route("#/list?status=shelved")))).toEqual(["T-9", "S-3"]);
  expect(ids(visible(LP, route("#/list?status=open")))).toEqual(["T-2", "T-10"]);
  // board column and counts follow the shown status; the deferred column only holds open/running shown
  expect(boardCol(inP)).toBe("planned");
  expect(boardCol(inS)).toBe("shelved");
  expect(boardCol(df)).toBe("planned");
  expect(boardCol(old)).toBe("open");
  expect(statusCounts([t2, inP, inS, old, sp])).toEqual([["open", 2], ["shelved", 1], ["planned", 2]]);
  // sort: shown planned ranks with the rest, after open; the status column sorts by shown
  expect(sortDefault([inP, t2], LP.types).map((e) => e.id)).toEqual(["T-2", "T-8"]);
  expect(sortBy([inP, t2, t1], "status", false).map((e) => e.id)).toEqual(["T-2", "T-8", "T-1"]);
});

test("status planned: own status, never open (T-45)", () => {
  const p: Entry = { ...s1, id: "P-1", status: "planned", extra: { queue: "3/2", follows: "S-1" } };
  const LP: Ledger = { ...L, entries: [...L.entries, p] };
  expect(STATUSES).toContain("planned");
  expect(BOARD_COLS).toContain("planned");
  expect(boardCol(p)).toBe("planned");
  expect(ids(visible(LP, route("#/list")))).toEqual(["T-1", "T-2", "S-1"]); // default open+running filter
  expect(ids(visible(LP, route("#/list?status=planned")))).toEqual(["P-1"]);
  expect(ids(visible(LP, route("#/list?status=all")))).toContain("P-1");
  expect(sortDefault([p, t2], LP.types).map((e) => e.id)).toEqual(["T-2", "P-1"]); // after open
  expect(stageGroups(LP.entries, LP.entries).find((g) => g.key === "P-1")?.live).toBe(false);
});
