import { describe, expect, test } from "vitest";
import {
  advanced,
  clickSort,
  DEFAULT_STATUS,
  exactHit,
  exactQuery,
  facets,
  type Found,
  idHint,
  matches,
  NONE,
  pinExact,
  searchPlaceholder,
  sortBy,
  sortDefault,
  statusFilter,
  textQuery,
  visible,
} from "@/lib/list";
import { formatRoute, parseRoute } from "@/lib/route";
import type { Entry, Ledger } from "@/lib/types";
import { base, d1, ids, L, lab, route, s1, t1, t2, w1, w2, x2 } from "@/lib/testEntries";

test("matches", () => {
  expect(matches(d1, "d-07")).toBe(true);      // legacy id
  expect(matches(d1, "PICK")).toBe(true);      // title
  expect(matches(d1, "zzz")).toBe(false);
  expect(matches(d1, "pick", true)).toBe(false); // id mode
});

test("a text or a path that only the server can look up: its ids fit, with the other filters", () => {
  const rows = (h: string, found: Found): string[] => ids(visible(L, route(h), [], found)).sort();
  // the description, the note and the source of an entry (CX1, T-141)
  expect(rows("#/list?q=pick", { text: ["T-2"], exact: null })).toEqual(["D-1", "T-2"]);
  expect(rows("#/list?q=pick&type=task", { text: ["T-2"], exact: null })).toEqual(["T-2"]);
  // File and Commit: the server alone decides, and nothing fits before its answer
  expect(rows("#/list?file=a.py", { text: [], exact: ["T-1", "D-1"] })).toEqual(["D-1", "T-1"]);
  expect(rows("#/list?file=a.py&q=pick", { text: [], exact: ["T-1", "D-1"] })).toEqual(["D-1"]);
  expect(rows("#/list?commit=b1f&status=done", { text: [], exact: ["T-1", "D-1"] })).toEqual(["D-1"]);
  expect(rows("#/list?commit=b1f", { text: [], exact: null })).toEqual([]);
  expect(rows("#/list?commit=%20&file=%20&status=all", { text: [], exact: null })).toHaveLength(4); // blank: not in use
});

test("what is asked of the server: the text, the path as typed or as a whole, the commit", () => {
  const asked = (q: string): Record<string, string> => Object.fromEntries(new URLSearchParams(q));
  expect(asked(textQuery(route("#/list?q=%20a%26b%20c%20")))).toEqual({ text: "a&b c" });
  expect(textQuery(route("#/list?q=T-1&idonly=1"))).toBe("");
  expect(asked(exactQuery(route("#/list?file=a%20b%26c.md&commit=b1f")))).toEqual({ file: "a b&c.md", commit: "b1f" });
  const only = route("#/list?file=src%2Fa.ts&whole=1");
  expect(asked(exactQuery(only))).toEqual({ file: "src/a.ts", whole: "1" });
  expect(asked(exactQuery({ ...only, file: "src/a" }))).toEqual({ file: "src/a" }); // another text: parts again
  expect(exactQuery(route("#/list?file=%20&whole=1&commit=%20"))).toBe("");
});

test("id-only search: id or label prefix, terms split on spaces and commas", () => {
  const t12: Entry = { ...base, id: "T-12", type: "task", title: "twelve", status: "open",
    owner: "x", stage: "", extra: { legacy_id: "03b/W1" } };
  const L12: Ledger = { ...L, entries: [t1, t12, d1] };
  const r = (q: string): string[] => ids(visible(L12, { ...route("#/board"), q, idOnly: true }));
  expect(r("T-1")).toEqual(["T-1", "T-12"]);              // prefix: T-12 too
  expect(r("t-12, D-1 03B/W1")).toEqual(["T-12", "D-1"]);
  expect(r("D-07")).toEqual(["D-1"]);                     // legacy_id of d1
  expect(r("pick")).toEqual([]);                          // no substring match
  expect(r(" , ")).toEqual([]);
  expect(r("")).toEqual(["T-1", "T-12", "D-1"]);          // empty query: all
  expect(ids(visible(L12, { ...route("#/list?q=T-12"), idOnly: true }))).toEqual(["T-12"]);
  expect(matches(t12, "tw", false)).toBe(true);           // toggle off: fuzzy as before
  expect(parseRoute("#/list?idonly=1").idOnly).toBe(true);
  expect(formatRoute(parseRoute("#/list?q=T-1&idonly=1"))).toBe("#/list?q=T-1&idonly=1");
  expect(formatRoute(parseRoute("#/list"))).toBe("#/list");
});

test("column sorts live in the route; header click cycles; pinning stays", () => {
  const mk = (id: string, o: Partial<Entry>): Entry =>
    ({ ...base, id, type: "task", title: id, status: "open", owner: "", stage: "", ...o });
  const a = mk("T-1", { owner: "zed", title: "beta", created: "2026-11-01T10:00:00+01:00" });
  const b = mk("T-2", { owner: "amy", title: "alpha", created: "2026-11-03T10:00:00+01:00" });
  const c = mk("T-3", { owner: "", title: "gamma", status: "running",
    created: "2026-11-02T10:00:00+01:00", started: "2026-11-04T10:00:00+01:00" });
  const bad = mk("T-4", { owner: "bob", title: "delta", created: "not a date" });
  const LC: Ledger = { ...L, entries: [a, b, c, bad] };
  const s = (h: string): string[] => ids(visible(LC, route(`#/list?status=all&${h}`)));
  expect(s("sort=owner")).toEqual(["T-3", "T-2", "T-4", "T-1"]);               // "" first
  expect(s("sort=owner&dir=desc")).toEqual(["T-1", "T-4", "T-2", "T-3"]);
  expect(s("sort=title")).toEqual(["T-2", "T-1", "T-4", "T-3"]);
  expect(s("sort=status")).toEqual(["T-1", "T-2", "T-4", "T-3"]);              // open < running
  expect(s("sort=age")).toEqual(["T-3", "T-2", "T-1", "T-4"]);                 // youngest first; running by start; bad date last
  expect(s("sort=age&dir=desc")).toEqual(["T-1", "T-2", "T-3", "T-4"]);        // oldest first; bad date still last
  expect(s("sort=title&q=t-4")).toEqual(["T-4"]);
  expect(ids(pinExact(sortBy([a, b, c, bad], "title", false), "t-3"))).toEqual(["T-3", "T-2", "T-1", "T-4"]);
  expect(clickSort("default", false, "id")).toEqual({ sort: "id", desc: false });
  expect(clickSort("id", false, "id")).toEqual({ sort: "id", desc: true });
  expect(clickSort("id", true, "id")).toEqual({ sort: "default", desc: false });
  expect(clickSort("id", true, "owner")).toEqual({ sort: "owner", desc: false });
});

test("sortBy: a missing timestamp sorts last for updated, created and age, both directions; ties keep the incoming order", () => {
  const mk = (id: string, upd: string): Entry =>
    ({ ...base, id, type: "task", title: id, status: "done", owner: "", stage: "", updated: upd,
      created: upd });
  const none = mk("T-3", "");
  const none2 = mk("T-4", "");
  const x = mk("T-1", "2026-11-01T10:00:00+01:00");
  const y = mk("T-2", "2026-11-01T10:00:00+01:00");
  const old = mk("T-5", "2026-10-01T10:00:00+01:00");
  for (const k of ["updated", "created"] as const) {
    expect(ids(sortBy([none, none2, x, old], k, false))).toEqual(["T-5", "T-1", "T-3", "T-4"]);
    expect(ids(sortBy([none, none2, x, old], k, true))).toEqual(["T-1", "T-5", "T-3", "T-4"]);
  }
  expect(ids(sortBy([none, none2, x, old], "age", false))).toEqual(["T-1", "T-5", "T-3", "T-4"]);
  expect(ids(sortBy([none, none2, x, old], "age", true))).toEqual(["T-5", "T-1", "T-3", "T-4"]);
  expect(ids(sortBy([x, y, none], "updated", false))).toEqual(["T-1", "T-2", "T-3"]);
  expect(ids(sortBy([y, x], "updated", false))).toEqual(["T-2", "T-1"]); // tie: unchanged
  expect(ids(sortBy([x, y, none], "updated", true))).toEqual(["T-1", "T-2", "T-3"]); // tie kept, none last
  expect(ids(sortBy([y, x], "updated", true))).toEqual(["T-2", "T-1"]);
  expect(ids(sortBy([x, y, none], "default", true))).toEqual(["T-3", "T-2", "T-1"]); // default desc reverses
});

test("sort: key and direction, kept in the route, list tab only", () => {
  const mk = (id: string, upd: string, cre: string): Entry =>
    ({ ...base, id, type: "task", title: id, status: "done", owner: "", stage: "",
      updated: upd, created: cre });
  const a = mk("T-10", "2026-11-01T10:00:00+01:00", "2026-10-03T10:00:00+01:00");
  const b = mk("T-2", "2026-11-03T10:00:00+01:00", "2026-10-02T10:00:00+01:00");
  const c = mk("D-5", "2026-11-02T10:00:00+01:00", "2026-10-01T10:00:00+01:00");
  const LS: Ledger = { ...L, entries: [a, b, c] };
  const s = (h: string): string[] => ids(visible(LS, route(h)));
  const all = "status=all";
  expect(s(`#/list?${all}`)).toEqual(["T-2", "D-5", "T-10"]);               // default (same type: by number)
  expect(s(`#/list?${all}&dir=desc`)).toEqual(["T-10", "D-5", "T-2"]);
  expect(s(`#/list?${all}&sort=id`)).toEqual(["D-5", "T-2", "T-10"]);       // prefix, then number
  expect(s(`#/list?${all}&sort=id&dir=desc`)).toEqual(["T-10", "T-2", "D-5"]);
  expect(s(`#/list?${all}&sort=updated`)).toEqual(["T-10", "D-5", "T-2"]);
  expect(s(`#/list?${all}&sort=updated&dir=desc`)).toEqual(["T-2", "D-5", "T-10"]);
  expect(s(`#/list?${all}&sort=created`)).toEqual(["D-5", "T-2", "T-10"]);
  expect(s(`#/board?${all}&sort=id`)).toEqual(["D-5", "T-2", "T-10"]);      // the board follows the sort
  expect(s(`#/board?${all}&sort=id&dir=desc`)).toEqual(["T-10", "T-2", "D-5"]);
  expect(s(`#/board?${all}`)).toEqual(["T-2", "D-5", "T-10"]);              // nothing in the hash: as before
  expect(s(`#/stages?${all}&sort=id`)).toEqual(["T-2", "D-5", "T-10"]);     // stages and timeline ignore it
  expect(s(`#/timeline?${all}&sort=id`)).toEqual(["T-2", "D-5", "T-10"]);
  expect(s(`#/list?${all}&sort=id&q=t-2`)).toEqual(["T-2"]);
  expect(ids(pinExact(sortBy([a, b, c], "id", true), "d-5"))).toEqual(["D-5", "T-10", "T-2"]);
  expect(route("#/list?sort=bogus&dir=desc")).toMatchObject({ sort: "default", desc: false });
  expect(formatRoute(route("#/list?sort=updated&dir=desc"))).toBe("#/list?sort=updated&dir=desc");
  expect(formatRoute(route("#/list"))).toBe("#/list");                      // old links unchanged
});

test("visible: default status only without a query (Review Focus 1)", () => {
  expect(ids(visible(L, route("#/list")))).toEqual(["T-1", "T-2", "S-1"]);
  expect(ids(visible(L, route("#/list?q=D-1")))).toEqual(["D-1"]);
  expect(ids(visible(L, route("#/list?q=D-1&status=open")))).toEqual([]);
  expect(ids(visible(L, route("#/board")))).toEqual(["T-1", "T-2", "S-1", "D-1"]);
  expect(ids(visible(L, route("#/list?owner=-")))).toEqual(["T-2"]);   // S-1 owner "lead"
  expect(ids(visible(L, route("#/list?status=all")))).toEqual(["T-1", "T-2", "S-1", "D-1"]);
});

test("exact id match comes first (search ranking)", () => {
  const t3: Entry = { ...base, id: "T-3", type: "task", title: "third", status: "open",
    owner: "x", stage: "" };
  const L3: Ledger = { ...L, entries: [t3, d1] };
  // the note of T-3 names D-1
  expect(ids(visible(L3, route("#/board?q=d-1"), [], { text: ["T-3", "D-1"], exact: null }))).toEqual(["D-1", "T-3"]);
  expect(ids(pinExact([t3, d1], "D-1"))).toEqual(["D-1", "T-3"]);
});

test("facets include NONE for empty values", () => {
  expect(facets(L).owner).toContain(NONE);
  expect(facets(L).stage).toEqual(expect.arrayContaining(["S-1", NONE]));
});

test("search: a label query finds the entry; an exact label ranks first like an exact id", () => {
  const ln: Ledger = { ...L, entries: [t1, w1, w2, x2] };
  expect(ids(visible(ln, route("#/board?q=03b/w"))).sort()).toEqual(["T-11", "T-12"]);
  expect(matches(w1, "3B/w1")).toBe(true);
  const other: Entry = { ...base, id: "T-20", type: "task", title: "mentions 09/W2", status: "open", owner: "", stage: "" };
  const l2: Ledger = { ...L, entries: [other, x2] };
  expect(ids(visible(l2, route("#/board?q=09/w2")))).toEqual(["T-13", "T-20"]);
  expect(ids(pinExact([other, x2], "09/W2"))).toEqual(["T-13", "T-20"]);
});

test("exactHit: id first, else a unique exact label, case-insensitive", () => {
  const dup = [lab("T-30", "same"), lab("T-31", "same")];
  expect(exactHit([w1, w2], "t-11")?.id).toBe("T-11");
  expect(exactHit([w1, w2], " 03B/w2 ")?.id).toBe("T-12");
  expect(exactHit(dup, "same")).toBeUndefined();
  expect(exactHit([w1, w2], "03b")).toBeUndefined();
  expect(exactHit([w1], "")).toBeUndefined();
});

test("id-only search: a prefix of an id lists every id that starts with it (T-34)", () => {
  const mk = (id: string, extra: Entry["extra"] = {}): Entry => ({ ...t1, id, extra });
  const es = [mk("DB-3"), mk("DB-30"), mk("DB-31"), mk("DB-4"), mk("T-1"), mk("T-2", { legacy_id: "03b/W1" })];
  const r = (q: string): string[] => es.filter((e) => matches(e, q, true)).map((e) => e.id);
  expect(r("db-")).toEqual(["DB-3", "DB-30", "DB-31", "DB-4"]);
  expect(r("DB-3")).toEqual(["DB-3", "DB-30", "DB-31"]);
  expect(r("db-30")).toEqual(["DB-30"]);
  expect(r("db-3, t-")).toEqual(["DB-3", "DB-30", "DB-31", "T-1", "T-2"]); // each term is a prefix
  expect(r("03b/w1")).toEqual(["T-2"]);                    // a whole label is also a prefix of itself
  expect(r("03b")).toEqual(["T-2"]);                       // a label prefix is a match (CX2, T-142)
  expect(es.filter((e) => matches(e, "db-3", false)).map((e) => e.id)).toEqual(["DB-3", "DB-30", "DB-31"]); // text mode unchanged
});

// CX2 (T-142, DF-5): id mode, exact off: a term is a prefix of the id OR of the label
test("id-only search: a label prefix lists the labels that start with it, exact on keeps whole labels (CX2)", () => {
  const mk = (id: string, label: string): Entry => ({ ...t1, id, extra: { legacy_id: label } });
  const es = [mk("T-1", "02/T1"), mk("T-2", "02/R1"), mk("T-3", "02/T10"), mk("T-4", "03b/W1"), mk("DB-5", "")];
  const r = (q: string, exact = false): string[] => es.filter((e) => matches(e, q, true, exact)).map((e) => e.id);
  expect(r("02/")).toEqual(["T-1", "T-2", "T-3"]);         // every 02/... label
  expect(r("03b")).toEqual(["T-4"]);
  expect(r("02/T")).toEqual(["T-1", "T-3"]);
  expect(r("02/T1")).toEqual(["T-1", "T-3"]);              // 02/T1 and 02/T10
  expect(r("02/t")).toEqual(["T-1", "T-3"]);               // label prefix is case-insensitive
  expect(r("02/, 03B")).toEqual(["T-1", "T-2", "T-3", "T-4"]); // each term is a label prefix
  expect(r("zz/")).toEqual([]);
  expect(r("db-")).toEqual(["DB-5"]);                      // an entry without a label: id prefix as before
  // exact on: whole id or whole label only
  expect(r("02/", true)).toEqual([]);
  expect(r("02/T1", true)).toEqual(["T-1"]);               // not 02/T10
  expect(r("02/t1", true)).toEqual(["T-1"]);               // whole label, case-insensitive
  // Enter and ranking stay whole-only
  expect(exactHit(es, "02/")).toBeUndefined();
  expect(exactHit(es, "02/T1")?.id).toBe("T-1");
  // a typed id, with the dash or without, one or several
  expect(exactHit(es, "db5")?.id).toBe("DB-5");
  expect(r("t4")).toEqual(["T-4"]);
  expect(r("t4, DB-5", true)).toEqual(["T-4", "DB-5"]);
  expect(ids(pinExact([...es], "t3"))[0]).toBe("T-3");
  const rev = [...es].reverse();
  expect(ids(pinExact(rev, "02/T1"))).toEqual(["T-1", "DB-5", "T-4", "T-3", "T-2"]);
  expect(ids(pinExact(rev, "02/"))).toEqual(["DB-5", "T-4", "T-3", "T-2", "T-1"]); // a prefix pins nothing
});

test("id-only search with exact on: the whole id or label, as before the prefix change (T-34)", () => {
  const t12: Entry = { ...base, id: "T-12", type: "task", title: "twelve", status: "open",
    owner: "x", stage: "", extra: { legacy_id: "03b/W1" } };
  const L12: Ledger = { ...L, entries: [t1, t12, d1] };
  const r = (q: string): string[] =>
    ids(visible(L12, { ...route("#/board"), q, idOnly: true, exact: true }));
  expect(r("T-1")).toEqual(["T-1"]);                      // not T-12
  expect(r("t-12, D-1 03B/W1")).toEqual(["T-12", "D-1"]);
  expect(r("D-07")).toEqual(["D-1"]);                     // legacy_id of d1
  expect(r("03b")).toEqual([]);
  expect(matches(t12, "T-1", true, false)).toBe(true);    // exact off: prefix
  expect(matches(t12, "tw", false, true)).toBe(true);     // not in id mode: exact is ignored
  expect(parseRoute("#/list?idonly=1").exact).toBe(false);
  expect(parseRoute("#/list?q=T-1&idonly=1&exact=1")).toMatchObject({ idOnly: true, exact: true });
  expect(formatRoute(parseRoute("#/list?q=T-1&idonly=1&exact=1"))).toBe("#/list?q=T-1&idonly=1&exact=1");
  expect(formatRoute(parseRoute("#/list?q=T-1&idonly=1"))).toBe("#/list?q=T-1&idonly=1");
});

// an address kept from a page that had `all`
test("a kept address with `*` in a filter opens as no choice; a picked subset stays", () => {
  expect(formatRoute(route("#/board?owner=*&status=*"))).toBe("#/board?status=all"); // no `*` is written back
  const four = ["T-1", "T-2", "S-1", "D-1"];
  expect(ids(visible(L, route("#/board?owner=*&status=*&type=*")))).toEqual(four);
  expect(ids(visible(L, route("#/list?status=*")))).toEqual(four); // not the open list
  expect(ids(visible(L, route("#/list?status=all&owner=*,x")))).toEqual(four);
  // an owner that appears after a reload is in
  const zed: Entry = { ...t2, id: "T-7", owner: "zed" };
  expect(ids(visible({ ...L, entries: [...L.entries, zed] }, route("#/board?owner=*")))).toEqual(["T-1", "T-2", "T-7", "S-1", "D-1"]);
  // the stage facet: no choice lets stage entries through; a pick hides them
  expect(ids(visible(L, route("#/list?status=all&stage=*")))).toEqual(four);
  expect(ids(visible(L, route("#/list?status=all&stage=S-1")))).toEqual(["T-2"]);
  // a hand-picked subset stays as picked
  expect(ids(visible(L, route("#/list?status=all&owner=x,user")))).toEqual(["T-1", "D-1"]);
});

// R11 (I4): the texts of id mode
test("idHint / searchPlaceholder: the texts of id mode (T-96, R11)", () => {
  expect(idHint(false)).toBe("ids and labels match by prefix"); // the id-mode hint text
  expect(idHint(true)).toBe("ids and labels match whole");
  expect(searchPlaceholder(false, false)).toBe("search id, title, desc, note...");
  expect(searchPlaceholder(true, false)).toBe("id or label prefixes");
  expect(searchPlaceholder(true, true)).toBe("whole ids and labels");
  expect(searchPlaceholder(false, true)).toBe("search id, title, desc, note..."); // exact belongs to id mode
});

test("stage filter `-`: entries without a stage, stage entries are never in it (T-60)", () => {
  const st: Entry = { ...s1, id: "S-2", status: "planned" };
  const un: Entry = { ...t2, id: "T-7", stage: "" };
  // the List with stage "-" shows exactly the entries without a stage, no stage entry
  const LB: Ledger = { ...L, entries: [t1, t2, d1, s1, st, un] };
  const unstaged = LB.entries.filter((e) => e.stage === "" && e.type !== "stage");
  expect(ids(unstaged)).toEqual(["T-1", "D-1", "T-7"]);
  expect(ids(visible(LB, route("#/list?stage=-&status=all")))).toEqual(ids(sortDefault(unstaged, LB.types)));
  expect(ids(visible(LB, route("#/list?stage=-&status=all")))).not.toContain("S-1");
  expect(ids(visible(LB, route("#/list?status=all")))).toContain("S-1"); // no stage filter: stages stay
});

// T-559: the exact fields of "More filters"
describe("exact fields (T-559)", () => {
  const made = (id: string, o: Partial<Entry> = {}): Entry => ({ ...t2, id, title: id, stage: "", ...o });
  const a = made("T-1", { status: "done", created: "2026-12-01T12:00:00+01:00" });
  const b = made("T-2", { created: "2026-12-10T23:30:00+01:00" });
  const c = made("T-3", { links: ["T-1"], created: "2026-12-22T00:30:00+01:00" });
  const d = made("T-4", { extra: { imported: true, date: "2026-11-05" }, created: "2026-12-10T12:00:00+01:00" });
  const LF: Ledger = { ...L, entries: [a, b, c, d] };
  // `exact`: what the server found for File and Commit (its rules: tests/test_ui.py, test_api_match)
  const got = (q: string, exact: string[] | null = null): string[] =>
    ids(visible(LF, route(`#/list?${q}`), [], { text: [], exact })).sort();

  test("linked to: both directions, any case, not the entry itself", () => {
    expect(got("linked=t-1")).toEqual(["T-3"]);
    expect(got("linked=T-3")).toEqual(["T-1"]);
    expect(got("linked=T")).toEqual([]); // a whole id
    expect(got("linked=%20t1")).toEqual(["T-3"]); // without the dash, as the search field takes it
    const self: Ledger = { ...L, entries: [made("T-7", { links: ["T-7"] })] };
    expect(visible(self, route("#/list?linked=T-7"))).toEqual([]);
  });

  test("created: local day, both ends included, one end alone, an imported date", () => {
    expect(got("from=2026-12-10&to=2026-12-10")).toEqual(["T-2"]);
    expect(got("from=2026-12-11")).toEqual(["T-3"]);
    expect(got("from=2026-12-22")).toEqual(["T-3"]);
    expect(got("from=2026-12-23")).toEqual([]);
    expect(got("to=2026-12-01")).toEqual(["T-1", "T-4"]);
    expect(got("to=2026-11-04")).toEqual([]);
  });

  test("two fields: an entry must fit both", () => {
    expect(got("file=vectors&linked=T-1", ["T-2", "T-3"])).toEqual(["T-3"]);
    expect(got("file=vectors&from=2026-12-11", ["T-2"])).toEqual([]);
  });

  test("a field in use shows done entries; a chosen status wins", () => {
    expect(got("")).toEqual(["T-2", "T-3", "T-4"]);
    expect(got("commit=b1f", ["T-1"])).toEqual(["T-1"]);
    expect(got("commit=b1f&status=open", ["T-1"])).toEqual([]);
    for (const q of ["commit=a", "file=a", "linked=T-1", "from=2026-12-01", "to=2026-12-01"]) {
      expect(statusFilter(route(`#/list?${q}`))).toBeNull();
    }
    expect(statusFilter(route("#/list"))).toEqual(DEFAULT_STATUS);
  });

  test("a type that is never open (decision, event) shows all of its entries; a chosen status still counts", () => {
    for (const q of ["type=event", "type=decision", "type=task,event"]) {
      expect(statusFilter(route(`#/list?${q}`))).toBeNull();
    }
    expect(statusFilter(route("#/list?type=task"))).toEqual(DEFAULT_STATUS);
    expect(statusFilter(route("#/list?type=event&status=open"))).toEqual(["open"]);
  });

  test("the address there and back with odd characters; a bad date counts as none", () => {
    const r = { ...route("#/list"), commit: "a&b=c", file: "a b/#?.ts", linked: "T-1,%", from: "2026-12-01", to: "2026-12-22" };
    expect(route(formatRoute(r))).toEqual(r);
    for (const bad of ["yesterday", "2026-13-01", "2026-02-30", "2026-1-1"]) {
      expect(route(`#/list?from=${bad}&to=${bad}`)).toMatchObject({ from: "", to: "" });
    }
  });

  test("the advanced search row: what form the typed text has", () => {
    expect(advanced("b1fa970")).toEqual({ field: "commit", text: "b1fa970" });
    expect(advanced(` ${"A1".repeat(20)} `)).toEqual({ field: "commit", text: "A1".repeat(20) });
    expect(advanced("vectors.py")).toEqual({ field: "file", text: "vectors.py" });
    expect(advanced("src/lib")).toEqual({ field: "file", text: "src/lib" });
    for (const t of ["what changed in README.md", "how does rk add/set work"]) {
      expect(advanced(t)).toEqual({ field: "", text: t }); // a question, no path
    }
    for (const t of ["abcdefa", "b1fa97", "a1".repeat(21), "lantern", "0.3.9", "a.markdown"]) {
      expect(advanced(t)).toEqual({ field: "", text: t });
    }
  });
});

describe("what the search found (T-563)", () => {
  const l: Ledger = {
    repo: "/r", types: { task: "T" },
    entries: [
      { ...t1, id: "T-1", title: "lantern a", status: "open" },
      { ...t1, id: "T-2", title: "other", status: "open" },
      { ...t1, id: "T-3", title: "lantern b", status: "done" },
      { ...t1, id: "T-4", title: "nothing", status: "open" },
    ],
  };
  const of = (hash: string, order: string[]): string[] => ids(visible(l, route(hash), order));

  test("an entry fits by its text or because the search found it; the other filters stay", () => {
    expect(of("#/list?q=lantern", ["T-2"])).toEqual(["T-2", "T-1", "T-3"]);
    expect(of("#/list?q=lantern&status=open", ["T-2", "T-3"])).toEqual(["T-2", "T-1"]);
    expect(of("#/list", ["T-2"])).toEqual(["T-1", "T-2", "T-4"]); // no text: the open list
  });

  test("the list takes the search's order unless a sort is chosen; other tabs keep theirs", () => {
    const order = ["T-3", "T-2"];
    expect(of("#/list?q=lantern", order)).toEqual(["T-3", "T-2", "T-1"]);
    expect(of("#/list?q=lantern&sort=id", order)).toEqual(["T-1", "T-2", "T-3"]);
    expect(of("#/list?q=lantern&dir=desc", order)).toEqual(["T-3", "T-2", "T-1"]);
    expect(of("#/board?q=lantern", ["T-2"])).toEqual(["T-1", "T-2", "T-3"]);
  });
});
