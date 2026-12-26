import { describe, expect, test } from "vitest";
import { age, entryDay, labelOf } from "@/lib/entry";
import { cutTitles, ownTitle } from "@/lib/links";
import { matches } from "@/lib/list";
import type { Entry } from "@/lib/types";
import { d1, lbs, t1, t2, w1 } from "@/lib/testEntries";

test("age", () => {
  expect(age(t1, new Date("2026-11-13T14:05:00+01:00"))).toBe("2h");  // from started 12:05
});

test("labelOf and labelIndex: unique labels only", () => {
  expect(labelOf(w1)).toBe("03b/W1");
  expect(labelOf(t1)).toBe("");
  expect(Object.fromEntries(lbs)).toEqual({ "03b/W1": "T-11", "03b/W2": "T-12", "09/W2": "T-13" });
  expect(lbs.has("dup")).toBe(false);
});

// ---- stage and board layout ----
test("entryDay: extra.date of an imported entry, else created, else empty", () => {
  expect(entryDay(d1)).toBe("2026-10-01");
  expect(entryDay(t2)).toBe("2026-11-13");
  expect(entryDay({ ...d1, extra: { date: "Oct 2026" } })).toBe("2026-11-13"); // bad date: created
  expect(entryDay({ ...t1, created: "garbage" })).toBe("");
});

// T-563: ids at the start of a title leave it (the same shapes as test_ledger.py)
describe("own titles", () => {
  const cut: [string, string, string[]][] = [
    ["DB-268: build X", "build X", ["DB-268"]],
    ["DB-268/D-556: X", "X", ["DB-268", "D-556"]],
    ["DB-268, D-556: X", "X", ["DB-268", "D-556"]],
    ["DB-218 + DB-219: join 0.3.1", "join 0.3.1", ["DB-218", "DB-219"]],
    ["DB-1 and DB-2: X", "X", ["DB-1", "DB-2"]],
    ["DB-1 DB-2: X", "X", ["DB-1", "DB-2"]],
    ["DB-273..276: X", "X", ["DB-273", "DB-274", "DB-275", "DB-276"]],
    ["DB-273..DB-275: X", "X", ["DB-273", "DB-274", "DB-275"]],
  ];
  // words between the ids and the colon: nothing goes, the ids move behind them
  const moved: [string, string][] = [
    ["DB-179 marker: no change", "marker (DB-179): no change"],
    ["DF-8 dropped: no optional fast JSON parser", "dropped (DF-8): no optional fast JSON parser"],
    ["S-10 stays open past 0.3.2: renamed", "stays open past 0.3.2 (S-10): renamed"],
    ["DB-224, DB-225 join 0.3.1: x", "join 0.3.1 (DB-224, DB-225): x"],
    ["S-10 signed off: close the stage", "signed off (S-10): close the stage"],
    ["T-501 a: b: c", "a (T-501): b: c"],
    ["DB-1 UTF-8 check: x", "UTF-8 check (DB-1): x"], // "F-8" inside a word is no id
  ];
  const whole = [
    "DB-222 folds into T-333: one shared teammate check", // an id among the words
    "DB-224 joins 0.3.1 in T-335: exp21 fixes the race",
    "DB-23 (4): imported", // the words begin with a bracket
    "DB-23 [new]: imported",
    "DB-1 0.3.1: x", // or hold no letter
    "D-304 re-test of the whole thing after the new build: passes", // the colon after 40
    "DB-1:",
    "DB-1: ",
    "DB-179 marker: ",
    "DB-1:no blank",
    "D-254 asks only for a check",
    "DB-218 + DB-219 join 0.3.1",
    "fix DB-2: the loader",
    "DB-268's rule: keep",
    "UTF-8-safe names: yes",
    "UTF-8: x", // no prefix of the kit
    "SHA-256: x",
    "X-3: a type the project added",
    "build X",
  ];

  test("ids with a colon behind them go into `about`; with words between, behind the words", () => {
    for (const [title, to, about] of cut) expect(ownTitle(title)).toEqual({ title: to, about });
    for (const [title, to] of moved) expect(ownTitle(title)).toEqual({ title: to, about: [] });
    for (const title of whole) expect(ownTitle(title)).toEqual({ title, about: [] });
    expect(ownTitle("DB-1..99: X").about).toHaveLength(20);
    for (const p of ["T", "D", "DF", "F", "DB", "H", "S", "E"]) {
      expect(ownTitle(`${p}-3: x`)).toEqual({ title: "x", about: [`${p}-3`] });
    }
  });

  test("a payload's titles are cut wherever they stand, its events are left alone", () => {
    const events = [{ id: "T-1", f: { title: "DB-1: x" } }];
    const got = cutTitles({
      events,
      stages: [{ id: "S-1", title: "S-1: a", turns: [{ id: "D-1", title: "D-2 kept: b" }] }],
      on: { title: "plain" },
    });
    expect(got).toStrictEqual({
      events,
      stages: [{
        id: "S-1", title: "a", written: "S-1: a", about: ["S-1"],
        turns: [{ id: "D-1", title: "kept (D-2): b", written: "D-2 kept: b" }],
      }],
      on: { title: "plain" },
    });
  });

  test("text search also looks in the title as written", () => {
    const e: Entry = { ...t1, id: "T-9", title: "build X", written: "DB-268: build X", about: ["DB-268"] };
    expect(matches(e, "DB-268: build")).toBe(true);
  });

  test("text search still finds the entry by an id that left its title", () => {
    const e: Entry = { ...t1, id: "T-9", title: "build X", about: ["DB-268"] };
    expect(matches(e, "db-268")).toBe(true);
    expect(matches(e, "DB-999")).toBe(false);
  });
});
