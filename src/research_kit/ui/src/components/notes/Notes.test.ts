import { expect, test } from "vitest";
import { noteGroups, sortRows } from "@/components/notes/Notes";
import { noteRows } from "@/lib/notes";
import { parseRoute } from "@/lib/route";
import type { Entry, Note } from "@/lib/types";
import { base, d1 } from "@/lib/testEntries";

test("DB-125 m14: the linked filter counts a note on a superseded entry under its successors, as grouping does", () => {
  const old: Entry = { ...d1, id: "D-1", extra: { superseded_by: "D-2" } };
  const now: Entry = { ...d1, id: "D-2", extra: { supersedes: "D-1" } };
  const ix = new Map([old, now].map((e) => [e.id, e]));
  const n = { id: "N-1", text: "x", links: ["D-1"], author: "user", created: "2026-11-13", updated: "2026-11-13", history: [] };
  const rows = (hash: string): string[] => noteRows([n], ix, parseRoute(hash)).map((x) => x.id);
  expect(rows("#/notes?link=D-2")).toEqual(["N-1"]);
  expect(rows("#/notes?link=D-1")).toEqual(["N-1"]);
  expect(noteGroups([n], ix, {}).rows.map((g) => g.id).sort()).toEqual(["D-1", "D-2"]);
});

test("DB-125: sortRows: a column key ascending or descending, numbers by value; null keeps the order", () => {
  const rs = [{ id: "N-2" }, { id: "N-10" }, { id: "N-1" }];
  const id = (r: { id: string }): string => r.id;
  expect(sortRows(rs, id, false).map(id)).toEqual(["N-1", "N-2", "N-10"]);
  expect(sortRows(rs, id, true).map(id)).toEqual(["N-10", "N-2", "N-1"]);
  expect(sortRows(rs, null, true).map(id)).toEqual(["N-2", "N-10", "N-1"]);
  expect(rs.map(id)).toEqual(["N-2", "N-10", "N-1"]); // input untouched
});

test("DB-186: the notes grouping counts a note on an entry of a stage under that stage, as the linked=<stage> filter picks it", () => {
  const stage: Entry = { ...base, id: "S-8", type: "stage", title: "08-x", status: "open", owner: "", stage: "" };
  const task: Entry = { ...base, id: "T-8", type: "task", title: "t", status: "open", owner: "", stage: "S-8" };
  const other: Entry = { ...base, id: "T-9", type: "task", title: "o", status: "open", owner: "", stage: "S-7" };
  const ix = new Map([stage, task, other].map((e) => [e.id, e]));
  const nt = (id: string, links: string[]): Note =>
    ({ id, text: "x", links, author: "user", created: "2026-11-13", updated: "2026-11-13", history: [] });
  const notes = [nt("N-1", ["T-8"]), nt("N-2", ["S-8"]), nt("N-3", ["T-9"])];
  const types = { task: "T", stage: "S" };
  const filtered = noteRows(notes, ix, parseRoute("#/notes?link=S-8")).map((n) => n.id).sort();
  expect(filtered).toEqual(["N-1", "N-2"]);
  const g = noteGroups(notes, ix, types);
  const count = (id: string): number => g.rows.find((r) => r.id === id)?.n ?? 0;
  expect(count("S-8")).toBe(filtered.length); // the filter and the group agree
  expect(count("T-8")).toBe(1); // the task row keeps its own notes
  expect(count("S-7")).toBe(0); // a stage the ledger does not hold gets no row
  // one note on the stage and on its task counts once under the stage
  expect(noteGroups([nt("N-4", ["S-8", "T-8"])], ix, types).rows.find((r) => r.id === "S-8")?.n).toBe(1);
});

test("DB-198: a note on a stage and on one of its tasks counts under what supersedes the stage, as the linked filter picks it", () => {
  const stage: Entry = { ...base, id: "S-8", type: "stage", title: "08-x", status: "superseded", owner: "", stage: "", extra: { superseded_by: "S-9" } };
  const next: Entry = { ...base, id: "S-9", type: "stage", title: "09-x", status: "open", owner: "", stage: "" };
  const task: Entry = { ...base, id: "T-8", type: "task", title: "t", status: "open", owner: "", stage: "S-8" };
  const ix = new Map([stage, next, task].map((e) => [e.id, e]));
  const n1: Note = { id: "N-1", text: "x", links: ["S-8", "T-8"], author: "user", created: "2026-11-13", updated: "2026-11-13", history: [] };
  expect(noteRows([n1], ix, parseRoute("#/notes?link=S-9")).map((n) => n.id)).toEqual(["N-1"]);
  const g = noteGroups([n1], ix, { task: "T", stage: "S" });
  expect(g.rows.find((r) => r.id === "S-9")?.n).toBe(1); // the filter and the group agree
});
