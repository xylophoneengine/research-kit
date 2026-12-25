import { describe, expect, test, vi } from "vitest";
import { typeClasses } from "./typeColor";
import * as lib from "./ledger"; // the names of the viewer batch (T-96), reached as `lib.<name>`
import {
  NONE,
  age,
  backlinks,
  cardDate,
  cardStage,
  dropCol,
  moveCol,
  normOrder,
  shownStatus,
  statusCounts,
  underStages,
  BOARD_COLS,
  boardCol,
  byId,
  byType,
  entryDay,
  stageGroups,
  eventDay,
  evMeta,
  exactHit,
  facets,
  formatRoute,
  labelIndex,
  labelOf,
  linkify,
  matches,
  pinExact,
  clickSort,
  parseRoute,
  projectName,
  sortBy,
  earlierTitles,
  orderStages,
  stageNumber,
  touches,
  sortDefault,
  sortGroups,
  STATUSES,
  stageCodeOf,
  stageCodes,
  visible,
  type Entry,
  type Ev,
  type Ledger,
} from "./ledger";

const base = {
  note: "", links: [], refs: [], started: "", extra: {}, lines: [],
  created: "2026-11-13T09:00:00+01:00", updated: "2026-11-13T09:00:00+01:00",
};
const t1: Entry = { ...base, id: "T-1", type: "task", title: "first", status: "running",
  owner: "x", stage: "", started: "2026-11-13T12:05:00+01:00" };
const t2: Entry = { ...base, id: "T-2", type: "task", title: "second", status: "open",
  owner: "", stage: "S-1" };
const d1: Entry = { ...base, id: "D-1", type: "decision", title: "pick one",
  status: "done", owner: "user", stage: "", links: ["T-1", "X-9"],
  note: "see T-1 and UTF-8, AB-12 <b>",
  extra: { source: "old.md", legacy_id: "D-07", date: "2026-10-01" } };
const s1: Entry = { ...base, id: "S-1", type: "stage", title: "stage one",
  status: "open", owner: "lead", stage: "" };
const addOfD1: Ev = { line: 3, ts: "2026-11-13T10:00:00+01:00", who: "lead",
  ev: "add", id: "D-1", f: {} };
const setOfT1: Ev = { line: 4, ts: "2026-11-13T12:05:00+01:00", who: "lead",
  ev: "set", id: "T-1", f: { status: "running" } };
const L: Ledger = {
  repo: "/r", entries: [t1, t2, d1, s1], events: [addOfD1, setOfT1],
  types: { task: "T", stage: "S", decision: "D" },
};
const route = parseRoute;
const ids = (es: Entry[]): string[] => es.map((e) => e.id);

test("route round trip", () => {
  const h = "#/board?status=done&type=task,debt&stage=S-1,-&owner=user&q=a%20b&e=D-1";
  expect(formatRoute(parseRoute(h))).toBe(h);
  expect(parseRoute("")).toMatchObject({ tab: "overview", status: null, e: null, q: "" });
  expect(parseRoute("#/DF-14")).toMatchObject({ tab: "list", e: "DF-14" });
  expect(parseRoute("#/nope?status=all")).toMatchObject({ tab: "list", status: [] });
});
test("matches", () => {
  expect(matches(d1, "d-07")).toBe(true);      // legacy id
  expect(matches(d1, "OLD.MD")).toBe(true);    // source
  expect(matches(d1, "utf-8")).toBe(true);     // note
  expect(matches(d1, "zzz")).toBe(false);
  // text mode also searches the description (CX1, T-141); id mode does not
  const withDesc: Entry = { ...d1, desc: "Rotate the Quokka keys" };
  expect(matches(withDesc, "quokka")).toBe(true);
  expect(matches(withDesc, "quokka", true)).toBe(false);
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
test("projectName: last path segment, any separator", () => {
  expect(projectName("/srv/work/research-kit-ui")).toBe("research-kit-ui");
  expect(projectName("/a/b/proj/")).toBe("proj");
  expect(projectName("C:\\work\\proj\\")).toBe("proj");
  expect(projectName("/")).toBe("/");
  expect(projectName("")).toBe("");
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
  expect(route("#/list?sort=bogus")).toMatchObject({ sort: "default", desc: false });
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
    owner: "x", stage: "", note: "relates to D-1" };
  const L3: Ledger = { ...L, entries: [t3, d1] };
  expect(ids(visible(L3, route("#/board?q=d-1")))).toEqual(["D-1", "T-3"]);
  expect(ids(pinExact([t3, d1], "D-1"))).toEqual(["D-1", "T-3"]);
});
test("backlinks and unknown links (Review Focus 3)", () => {
  expect(backlinks(L).get("T-1")).toEqual(["D-1"]);
  expect(backlinks(L).has("X-9")).toBe(true);   // harmless; never rendered as entry
  expect(byId(L).has("X-9")).toBe(false);
});
test("facets include NONE for empty values", () => {
  expect(facets(L).owner).toContain(NONE);
  expect(facets(L).stage).toEqual(expect.arrayContaining(["S-1", NONE]));
});
test("linkify links only existing ids, keeps text raw (Review Focus 2)", () => {
  expect(linkify("see T-1 and UTF-8, AB-12 <b>", new Set(["T-1"]))).toEqual(
    ["see ", { id: "T-1" }, " and UTF-8, AB-12 <b>"]);
});
test("age and eventDay", () => {
  expect(age(t1, new Date("2026-11-13T14:05:00+01:00"))).toBe("2h");  // from started 12:05
  expect(eventDay(addOfD1, d1)).toBe("2026-10-01");
  expect(eventDay(setOfT1, t1)).toBe("2026-11-13");
});

const st = (id: string, title: string): Entry => ({ ...base, id, type: "stage", title, status: "open", owner: "", stage: "" });
const stages = [st("S-7", "03b-software-parser"), st("S-8", "07-paper-plan"), st("S-3", "05-a"), st("S-4", "05-b"), s1];
const codes = stageCodes(stages);
const sids = new Set(["S-7", "S-8", "T-1"]);

test("stageCodes: leading NN / NNx of a stage title; a claimed-twice code is dropped", () => {
  expect(Object.fromEntries(codes)).toEqual({ "03b": "S-7", "07": "S-8" });
  expect(codes.has("05")).toBe(false);          // S-3 and S-4 both claim it
  expect(stageCodes([t1, d1]).size).toBe(0);    // only stage entries count
});
test("linkify with codes: stage code and W label hits", () => {
  // changed on purpose: a pure-digit code ("07") links only after the word "stage"
  expect(linkify("stage 03b and 07, W6b (DS236) see T-1", sids, codes)).toEqual([
    "stage ", { id: "S-7", text: "03b" }, " and 07, ",
    { label: "W6b" }, " (DS236) see ", { id: "T-1" }]);
  expect(linkify("03b: done. 03b.", sids, codes)).toEqual(
    [{ id: "S-7", text: "03b" }, ": done. ", { id: "S-7", text: "03b" }, "."]);
});
test("linkify with codes: no hit inside a date, time, version, id, longer token", () => {
  const t = "on 2026-11-13 at 15:39, v1.03b, T-07, 03bx, 1007, 3.07, W6bx, AW6, 07-08, a/07";
  expect(linkify(t, sids, codes)).toEqual([t]);
});
test("linkify with codes: an ambiguous code stays plain", () => {
  expect(linkify("phase 05 done", sids, codes)).toEqual(["phase 05 done"]);
});
test("linkify without codes keeps the old meaning: ids only, no labels or codes", () => {
  expect(linkify("W6b 03b T-1", sids)).toEqual(["W6b 03b ", { id: "T-1" }]);
});

test("typeClasses: seven distinct builtin colours, one fallback for declared types", () => {
  const builtin = ["task", "decision", "deferred", "fetch", "debt", "handoff", "stage"];
  expect(new Set(builtin.map((t) => typeClasses(t).text)).size).toBe(7);
  expect(typeClasses("experiment")).toBe(typeClasses("whatever"));
  expect(builtin.map((t) => typeClasses(t)).includes(typeClasses("experiment"))).toBe(false);
});

test("evMeta: kit, sid cut to 8, rules; parts omitted when absent, none for empty rules", () => {
  const ev: Ev = { line: 1, ts: "2026-11-13", who: "lead", ev: "add", id: "T-1", f: {} };
  expect(evMeta({ ...ev, kit: "0.2.0", sid: "abcdef0123456789", rules: { "AGENTS.md": "2026-11-14a", "pm/k.md": "x" } }))
    .toBe("kit=0.2.0 sid=abcdef01 rules=AGENTS.md:2026-11-14a,pm/k.md:x");
  expect(evMeta({ ...ev, kit: "0.2.0", sid: "abc" })).toBe("kit=0.2.0 sid=abc");
  expect(evMeta(ev)).toBe("");
  expect(evMeta({ ...ev, rules: {} })).toBe("rules=none");
});

// S-6 R10: Ev.ev takes "claim" (a type check: tsc, in `npm run build`); the label of a
// claimed stage is its shown status and the first 8 characters of the session id
test("shownLabel: a claimed stage reads `running <sid8>`, any other entry its shown status (R10)", () => {
  const claim: Ev = { line: 5, ts: "2026-11-20T09:02:00+01:00", who: "lead", ev: "claim", id: "S-1",
    f: { session: "aaaaaaaa-session-a" } };
  expect(evMeta(claim)).toBe("");
  const claimed: Entry = { ...s1, claim: "aaaaaaaa-session-a", shown: "running" };
  expect(lib.shownLabel(claimed)).toBe("running aaaaaaaa");
  expect(lib.shownLabel(s1)).toBe("open");                              // unclaimed open stage: unchanged
  expect(lib.shownLabel({ ...s1, claim: "", shown: "open" })).toBe("open"); // the kit sends "" for none
  expect(lib.shownLabel(t1)).toBe("running");                            // running, not claimed: no sid
  expect(lib.shownLabel({ ...t2, shown: "planned" })).toBe("planned");
  expect(shownStatus(claimed)).toBe("running");                          // the status stays plain: filters, counts
});

// labels: kit 0.2.0 names an entry by extra.legacy_id; "<stage code>/<work item>"
const lab = (id: string, legacy: string, stage = ""): Entry =>
  ({ ...base, id, type: "task", title: `t ${id}`, status: "open", owner: "", stage, extra: { legacy_id: legacy } });
const w1 = lab("T-11", "03b/W1", "S-7");
const w2 = lab("T-12", "03b/W2", "S-7");
const x2 = lab("T-13", "09/W2");
const lbs = labelIndex([w1, w2, x2, lab("T-14", "dup"), lab("T-15", "dup"), t1]);
const sids2 = new Set(["S-7", "S-8", "T-1", "T-11", "T-12", "T-13"]);

test("stageCodeOf / stageCodes follow the kit rule: title up to the first dash", () => {
  expect(stageCodeOf("paper-plan")).toBe("paper");
  expect(stageCodeOf("03b-software-parser")).toBe("03b");
  expect(stageCodeOf("stage one")).toBeUndefined();
  expect(stageCodeOf("-x")).toBeUndefined();
  expect(Object.fromEntries(stageCodes([st("S-1", "alpha-run"), st("S-2", "no dash")]))).toEqual({ alpha: "S-1" });
});
test("labelOf and labelIndex: unique labels only", () => {
  expect(labelOf(w1)).toBe("03b/W1");
  expect(labelOf(t1)).toBe("");
  expect(Object.fromEntries(lbs)).toEqual({ "03b/W1": "T-11", "03b/W2": "T-12", "09/W2": "T-13" });
  expect(lbs.has("dup")).toBe(false);
});
test("linkify: an exact label links to its entry, longest label first, text stays the label", () => {
  expect(linkify("done 03b/W1, then 09/W2.", sids2, codes, lbs)).toEqual([
    "done ", { id: "T-11", text: "03b/W1" }, ", then ", { id: "T-13", text: "09/W2" }, "."]);
  const longer = new Map([...lbs, ["03b/W1.x", "T-12"]]);
  expect(linkify("03b/W1.x", sids2, codes, longer)).toEqual([{ id: "T-12", text: "03b/W1.x" }]);
  const t = "a/03b/k1 03b/k1x v03b/k1 2026-03b/k1";  // path, longer word, version, date
  expect(linkify(t, sids2, codes, new Map([["03b/k1", "T-11"]]))).toEqual([t]);
});
test("linkify: an id wins over a label of the same text", () => {
  expect(linkify("see T-1", sids2, codes, new Map([["T-1", "T-12"]]))).toEqual(["see ", { id: "T-1" }]);
});
test("linkify: a bare work item resolves by the entry's own stage code", () => {
  expect(linkify("do W2 now", sids2, codes, lbs, "03b")).toEqual(
    ["do ", { id: "T-12", text: "W2" }, " now"]);
  expect(linkify("do W2 now", sids2, codes, lbs, "09")).toEqual(
    ["do ", { id: "T-13", text: "W2" }, " now"]);
});
test("linkify: a bare work item resolves by the one label ending in /item", () => {
  expect(linkify("do W1", sids2, codes, lbs)).toEqual(["do ", { id: "T-11", text: "W1" }]);
  expect(linkify("do W1", sids2, codes, lbs, "09")).toEqual(["do ", { id: "T-11", text: "W1" }]);
});
test("linkify: an ambiguous or unknown work item stays a search link", () => {
  expect(linkify("do W2", sids2, codes, lbs)).toEqual(["do ", { label: "W2" }]);   // 03b/W2 and 09/W2
  expect(linkify("do W2", sids2, codes, lbs, "05")).toEqual(["do ", { label: "W2" }]);
  expect(linkify("do W9", sids2, codes, lbs, "03b")).toEqual(["do ", { label: "W9" }]);
});
test("linkify: a pure-digit stage code links only after the word stage", () => {
  expect(linkify("Stage 07 and STAGE  03b, 12 entries", sids2, codes, lbs)).toEqual([
    "Stage ", { id: "S-8", text: "07" }, " and STAGE  ", { id: "S-7", text: "03b" }, ", 12 entries"]);
  const c12 = new Map([...codes, ["12", "S-8"]]);
  expect(linkify("12 entries, stage 12", sids2, c12, lbs)).toEqual(
    ["12 entries, stage ", { id: "S-8", text: "12" }]);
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
test("linkify: a letters-only stage code never links, even after the word stage", () => {
  const c = new Map([["software", "S-7"], ["v2", "S-8"], ["03b", "S-7"]]);
  expect(linkify("software stage software, v2 and 03b", sids2, c)).toEqual([
    "software stage software, ", { id: "S-8", text: "v2" }, " and ", { id: "S-7", text: "03b" }]);
});
test("exactHit: id first, else a unique exact label, case-insensitive", () => {
  const dup = [lab("T-30", "same"), lab("T-31", "same")];
  expect(exactHit([w1, w2], "t-11")?.id).toBe("T-11");
  expect(exactHit([w1, w2], " 03B/w2 ")?.id).toBe("T-12");
  expect(exactHit(dup, "same")).toBeUndefined();
  expect(exactHit([w1, w2], "03b")).toBeUndefined();
  expect(exactHit([w1], "")).toBeUndefined();
});

// ---- stage and board layout ----
test("entryDay: extra.date of an imported entry, else created, else empty", () => {
  expect(entryDay(d1)).toBe("2026-10-01");
  expect(entryDay(t2)).toBe("2026-11-13");
  expect(entryDay({ ...d1, extra: { date: "Oct 2026" } })).toBe("2026-11-13"); // bad date: created
  expect(entryDay({ ...t1, created: "garbage" })).toBe("");
});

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

test("byType: builtin order first, declared types after by name", () => {
  const mk = (id: string, type: string): Entry => ({ ...t1, id, type });
  const g = byType([mk("X-1", "zeta"), mk("D-1", "decision"), mk("T-1", "task"), mk("T-2", "task"), mk("A-1", "alpha")]);
  expect(g.map((x) => x.type)).toEqual(["task", "decision", "alpha", "zeta"]);
  expect(g[0].items).toHaveLength(2);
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

test("exact does not outlive id mode: id off drops exact=1 from the route (T-34)", () => {
  const on = parseRoute("#/list?q=T-1&idonly=1&exact=1");
  expect(formatRoute({ ...on, idOnly: false })).toBe("#/list?q=T-1");
  expect(formatRoute(parseRoute("#/list?q=T-1&exact=1"))).toBe("#/list?q=T-1");
  expect(parseRoute(formatRoute({ ...on, idOnly: false })).exact).toBe(false);
});

test("stageNumber / orderStages: opened and planned stages in one order by number (T-56)", () => {
  const st = (id: string, status: string, title: string): Entry => ({ ...s1, id, status, title });
  const s = [
    st("S-1", "done", "01-software-a"), st("S-2", "open", "02-paper-b"),
    st("S-3", "planned", "paper-c"), st("S-4", "planned", "paper-d"),
    st("S-5", "planned", "paper-e"), st("S-6", "shelved", "paper-f"),
    st("S-7", "dropped", "old-name"), st("S-8", "planned", "paper-g"),
    st("S-9", "done", "02b-paper-h"),
  ];
  // the kit's forecast: S-5 is a follow-up of 01, S-8 is planned but missing from it
  const fc = { "S-3": "~03", "S-4": "~04", "S-5": "~01b" };
  expect(s.map((e) => stageNumber(e, fc))).toEqual(["01", "02", "~03", "~04", "~01b", "", "", "", "02b"]);
  const ids = (es: Entry[]): string[] => es.map((e) => e.id);
  // number first, then letter (none before b); no number last, by id number
  expect(ids(orderStages(s, fc, 1))).toEqual(["S-1", "S-5", "S-2", "S-9", "S-3", "S-4", "S-6", "S-7", "S-8"]);
  // descending: the numbers reversed, numberless still last, in the same direction
  expect(ids(orderStages(s, fc, -1))).toEqual(["S-4", "S-3", "S-9", "S-2", "S-5", "S-1", "S-8", "S-7", "S-6"]);
  // an older kit sends no plan: planned stages have no number, they go last
  expect(ids(orderStages(s, undefined, 1))).toEqual(["S-1", "S-2", "S-9", "S-3", "S-4", "S-5", "S-6", "S-7", "S-8"]);
  expect(s.map((e) => e.id)).toEqual(["S-1", "S-2", "S-3", "S-4", "S-5", "S-6", "S-7", "S-8", "S-9"]); // input untouched
});

test("earlierTitles: one line per earlier name of an entry, newest first (T-52)", () => {
  const ev = (line: number, ts: string, e: "add" | "set", id: string, f: Record<string, unknown>): Ev =>
    ({ line, ts, who: "lead", ev: e, id, f });
  const evs = [
    ev(1, "2026-11-10T09:00:00+01:00", "add", "S-2", { title: "paper-b", status: "planned" }),
    ev(2, "2026-11-11T09:00:00+01:00", "set", "S-2", { status: "planned", note: "x" }),
    ev(3, "2026-11-12T09:00:00+01:00", "set", "S-2", { title: "03-paper-b", status: "open" }),
    ev(4, "2026-11-14T09:00:00+01:00", "set", "S-2", { title: "03-paper-bee" }),
    ev(5, "2026-11-14T10:00:00+01:00", "set", "S-2", { title: "03-paper-bee" }), // same name: no line
    ev(6, "2026-11-15T09:00:00+01:00", "set", "S-3", { title: "other" }),
  ];
  // (T-96) the title that `stage-open` replaced (paper-b, event 3 also sets status open) is no earlier name
  expect(earlierTitles(evs, "S-2")).toEqual([
    { title: "03-paper-b", until: "2026-11-14" },
  ]);
  expect(earlierTitles(evs, "S-3")).toEqual([]);
  expect(earlierTitles(evs, "S-9")).toEqual([]);
});

// R7c (T-96): a planned stage renamed before its open keeps that earlier name; the open
// itself (title and status open in one event) is no rename
test("earlierTitles: a rename before the open stays, the open does not (T-96)", () => {
  const ev = (line: number, ts: string, e: "add" | "set", id: string, f: Record<string, unknown>): Ev =>
    ({ line, ts, who: "lead", ev: e, id, f });
  const evs = [
    ev(1, "2026-11-10T09:00:00+01:00", "add", "S-4", { title: "paper-x", status: "planned" }),
    ev(2, "2026-11-11T09:00:00+01:00", "set", "S-4", { title: "paper-y" }),
    ev(3, "2026-11-12T09:00:00+01:00", "set", "S-4", { title: "03-paper-y", status: "open" }),
  ];
  expect(earlierTitles(evs, "S-4")).toEqual([{ title: "paper-x", until: "2026-11-11" }]);
});

// F2 (T-103): only what `stage-open` writes is no rename: a title that moves to the
// NN stage form (03-paper-b) with status open. No signature change: the rule is read
// from the titles. A task, an imported stage or an NN stage renamed and reopened in one
// event (`rk set --title X --status open`) keeps its earlier title.
test("earlierTitles: a rename with status open is no stage-open unless the title becomes a stage title (T-103, F2)", () => {
  const ev = (line: number, ts: string, e: "add" | "set", id: string, f: Record<string, unknown>): Ev =>
    ({ line, ts, who: "lead", ev: e, id, f });
  const evs = [
    ev(1, "2026-11-10T09:00:00+01:00", "add", "T-1", { title: "fix parser", status: "done" }),
    ev(2, "2026-11-12T09:00:00+01:00", "set", "T-1", { title: "fix parser v2", status: "open" }),
    ev(3, "2026-11-10T09:00:00+01:00", "add", "S-5", { title: "phase one", status: "done" }),
    ev(4, "2026-11-12T09:00:00+01:00", "set", "S-5", { title: "phase two", status: "open" }),
    ev(5, "2026-11-10T09:00:00+01:00", "add", "S-6", { title: "03-paper-b", status: "done" }),
    ev(6, "2026-11-13T09:00:00+01:00", "set", "S-6", { title: "03-paper-bee", status: "open" }),
    ev(7, "2026-11-10T09:00:00+01:00", "add", "S-7", { title: "paper-q", status: "planned" }),
    ev(8, "2026-11-12T09:00:00+01:00", "set", "S-7", { title: "04-paper-q", status: "open" }),
  ];
  expect(earlierTitles(evs, "T-1")).toEqual([{ title: "fix parser", until: "2026-11-12" }]);
  expect(earlierTitles(evs, "S-5")).toEqual([{ title: "phase one", until: "2026-11-12" }]);
  expect(earlierTitles(evs, "S-6")).toEqual([{ title: "03-paper-b", until: "2026-11-13" }]);
  expect(earlierTitles(evs, "S-7")).toEqual([]); // the stage-open shape stays hidden
});

// ---- viewer batch (T-96): the names come from `lib` (see the import) ----

const vst = (id: string, status: string, title: string): Entry => ({ ...s1, id, status, title });

// R1 (guard): the stages tab (the storyline) keeps the stage filter (T-124, C1)
test("stages tab keeps the stage filter (T-96, R1)", () => {
  const a = vst("S-1", "open", "01-software-a"), b = vst("S-2", "open", "02-paper-b");
  const inA: Entry = { ...t2, id: "T-5", stage: "S-1" };
  const inB: Entry = { ...t2, id: "T-6", stage: "S-2" };
  const LT: Ledger = { ...L, entries: [a, b, inA, inB] };
  const rows = visible(LT, route("#/stages?status=all&stage=S-1"));
  expect(stageGroups(LT.entries, rows).map((g) => g.key)).toEqual(["S-1"]);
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

// T-126 D4: the file filter ("entries" button): a route param, applied by visible()
test("file filter: route round trip, touches (files, old path, refs), visible (T-126, D4)", () => {
  const f = (path: string, o: Partial<lib.FileChange> = {}): lib.FileChange =>
    ({ path, old: "", status: "M", add: 1, del: 0, commit: "", ...o });
  const a: Entry = { ...t1, id: "T-1", files: [f("src/a.ts")] };
  const b: Entry = { ...t2, id: "T-2", files: [f("src/b.ts", { status: "R", old: "src/a.ts" })] };
  const c: Entry = { ...d1, id: "D-1", refs: ["src/a.ts:12"] };
  const d: Entry = { ...s1, id: "S-9", refs: ["src/a.tsx"] }; // another file with the same prefix
  const LF: Ledger = { ...L, entries: [a, b, c, d, t1] };
  expect(route("#/list?file=src%2Fa.ts").file).toBe("src/a.ts");
  expect(route("#/list").file).toBe("");
  expect(formatRoute({ ...route("#/list"), file: "src/a b.ts" })).toBe("#/list?file=src%2Fa%20b.ts");
  expect(touches(a, "src/a.ts")).toBe(true);
  expect(touches(b, "src/a.ts")).toBe(true); // the old path of a rename
  expect(touches(c, "src/a.ts")).toBe(true); // a ref with :line
  expect(touches(d, "src/a.ts")).toBe(true); // T-559: the path contains the text
  expect(touches(d, "src/a.ts:")).toBe(false);
  expect(touches(a, " src/a.ts ")).toBe(true); // pasted with blanks
  expect(touches({ ...t1 }, "src/a.ts")).toBe(false); // an old ledger: no files field
  expect(touches(t1, "")).toBe(true);
  // DB-313 point 2: a line number at the end and `./` at the start are left out
  expect(touches(a, "src/a.ts:12")).toBe(true);
  expect(touches(a, " ./src ")).toBe(true);
  const e: Entry = { ...t1, files: [f("data/run:2/out.csv"), f("notes:v2")], refs: ["C:/x/y.py"] };
  expect([touches(e, "C:/x"), touches(e, "run:2/out"), touches(e, "notes:v2"), touches(e, ":2/out")])
    .toEqual([true, true, true, true]);
  // the "entries" link asks for one path as a whole
  expect([a, b, c, d].map((x) => touches(x, "src/a.ts", true))).toEqual([true, true, true, false]);
  expect(touches(a, "a.ts", true)).toBe(false);
  const only = "#/list?status=all&file=src%2Fa.ts&whole=1";
  expect(formatRoute(route(only))).toBe(only);
  expect(ids(visible(LF, route(only))).sort()).toEqual(["D-1", "T-1", "T-2"]);
  expect(formatRoute({ ...route(only), file: "src/a" })).toBe("#/list?status=all&file=src%2Fa");
  expect(ids(visible(LF, route("#/list?status=all&file=src%2Fa.ts"))).sort()).toEqual(["D-1", "S-9", "T-1", "T-2"]);
  expect(lib.fileStat(f("x"))).toBe("+1 -0");
  expect(lib.fileStat(f("x", { add: -1, del: -1 }))).toBe("binary");
});

// T-133 (D-143): the chip is the stage id with the stage title as tooltip; a planned
// stage's chip is dashed (planned); a planned or shelved stage dims its cards
test("cardStage: chip, tooltip, planned, dimming (T-133)", () => {
  const stg = (id: string, status: string, title: string): Entry => ({ ...s1, id, status, title });
  const all = [
    stg("S-1", "open", "01-software-a"), stg("S-2", "done", "02-paper-b"),
    stg("S-3", "planned", "paper-c"), stg("S-4", "shelved", "paper-d"),
  ];
  const by = new Map(all.map((e) => [e.id, e]));
  const of = (stage: string): ReturnType<typeof cardStage> => cardStage({ ...t2, stage }, by);
  const tag = (i: number, planned: boolean, dim: boolean): ReturnType<typeof cardStage> =>
    ({ chip: all[i].id, stageTitle: all[i].title, planned, dim });
  expect(of("S-1")).toEqual(tag(0, false, false));
  expect(of("S-2")).toEqual(tag(1, false, false));
  expect(of("S-3")).toEqual(tag(2, true, true));
  expect(of("S-4")).toEqual(tag(3, false, true)); // shelved: dimmed, not dashed
  expect(of("")).toEqual({ chip: "", stageTitle: "", planned: false, dim: false }); // backlog
  expect(of("S-9")).toEqual({ chip: "", stageTitle: "", planned: false, dim: false }); // a stage the ledger lacks
  expect(cardStage(all[2], by)).toEqual(tag(2, true, true)); // a stage card is its own
});

// T-133 (D-143): the card's date line by column
test("cardDate: word and day by column (T-133)", () => {
  const ev = (line: number, ts: string, e: "add" | "set", id: string, f: Record<string, unknown>): Ev =>
    ({ line, ts, who: "lead", ev: e, id, f });
  const e = (o: Partial<Entry>): Entry => ({ ...t2, created: "2026-11-05T09:00:00+01:00", ...o });
  const none = new Map<string, Entry>();
  const events = [
    ev(1, "2026-11-06T10:00:00+01:00", "set", "T-2", { status: "running" }),
    ev(2, "2026-11-07T10:00:00+01:00", "set", "T-2", { status: "staged" }),
    ev(3, "2026-11-08T10:00:00+01:00", "set", "T-2", { status: "running" }), // the last one counts
    ev(4, "2026-11-09T10:00:00+01:00", "set", "T-2", { status: "done" }),
    ev(5, "2025-12-24T10:00:00+01:00", "add", "T-6", { status: "done" }),
    ev(6, "2026-11-20T10:00:00+01:00", "add", "T-7", { status: "done" }), // an imported add: no close
  ];
  const d = (x: Entry): string => cardDate(x, events, none);
  expect(d(e({ status: "open" }))).toBe("created 2026-11-05");
  expect(d(e({ status: "planned" }))).toBe("created 2026-11-05");
  expect(d(e({ status: "open", type: "deferred" }))).toBe("created 2026-11-05"); // the deferred column
  expect(d(e({ status: "running" }))).toBe("started 2026-11-08");
  expect(d(e({ status: "staged" }))).toBe("staged 2026-11-07");
  expect(d(e({ status: "done" }))).toBe("closed 2026-11-09");
  expect(d(e({ id: "T-6", status: "done" }))).toBe("closed 2025-12-24"); // an `add` closes a direct entry
  expect(d(e({ id: "T-8", status: "dropped" }))).toBe("closed 2026-11-05"); // no event: created
  expect(d(e({ id: "T-9", status: "running", started: "2026-11-12T12:00:00+01:00" }))).toBe("started 2026-11-12"); // midday: the same local day in any zone (DB-189)
  expect(d(e({ id: "T-7", status: "done", extra: { imported: true, date: "2026-03-02" } }))).toBe("closed 2026-03-02");
  expect(d(e({ id: "T-7", status: "done", created: "" }))).toBe("closed 2026-11-20"); // no day, but an event
  expect(d(e({ id: "T-8", status: "done", created: "" }))).toBe("closed"); // no day at all
  // an open entry shown as shelved with its stage: the stage's shelve event
  const stg: Entry = { ...s1, id: "S-4", status: "shelved" };
  const st = new Map([[stg.id, stg]]);
  const more = [...events, ev(7, "2026-11-15T10:00:00+01:00", "set", "S-4", { status: "shelved" })];
  expect(cardDate(e({ stage: "S-4", shown: "shelved" }), more, st)).toBe("closed 2026-11-15");
});

// R3 (D-108, D-112, I3, I4): default per column, a hand choice wins, the old stored value
test("colShown / choiceFromFolded: planned only when the ledger has something planned, a hand choice wins, the old stored value (T-96, R3)", () => {
  expect(lib.BOARD_FOLDED).toEqual(["shelved", "dropped", "superseded"]);
  for (const c of ["shelved", "dropped", "superseded"]) expect(lib.colShown(c, 5, {}), c).toBe(false);
  expect(lib.colShown("planned", 0, {})).toBe(false);
  expect(lib.colShown("planned", 1, {})).toBe(true);
  expect(lib.colShown("planned", 7, {})).toBe(true);
  for (const c of ["running", "open", "deferred", "staged", "done"]) expect(lib.colShown(c, 0, {}), c).toBe(true);
  // a hand choice wins, both ways, whatever the count says
  expect(lib.colShown("shelved", 0, { shelved: true })).toBe(true);
  expect(lib.colShown("open", 3, { open: false })).toBe(false);
  expect(lib.colShown("planned", 0, { planned: true })).toBe(true);
  expect(lib.colShown("planned", 4, { planned: false })).toBe(false);
  expect(lib.colShown("done", 0, { shelved: true })).toBe(true); // another column's choice is no choice
  // the old value: an array of the columns hidden (I3)
  expect(lib.choiceFromFolded(["shelved", "dropped", "superseded"])).toEqual({}); // the old default
  expect(lib.choiceFromFolded(["shelved", "dropped"])).toEqual({ superseded: true });
  expect(lib.choiceFromFolded([])).toEqual({ shelved: true, dropped: true, superseded: true }); // planned: no choice
  expect(lib.choiceFromFolded(["planned", "shelved", "dropped", "superseded"])).toEqual({ planned: false });
  expect(lib.choiceFromFolded(["open", "done", "shelved", "dropped", "superseded"])).toEqual({
    open: false, done: false,
  });
});

// R4 (D-109, I4): a planned stage shows its queue place, no dates; the other spans stay
test("stageSpan: a planned stage shows its queue place, no dates (T-96, R4)", () => {
  const grp = (stage: Entry | null, o: Partial<lib.Group> = {}): lib.Group =>
    ({ key: stage?.id ?? "", stage, items: [], first: "", last: "", live: false, ...o });
  const ps = vst("S-2", "planned", "paper-b");
  const q = ["S-3", "S-2", "S-4"];
  // (T-105) the third argument is the ledger's events (R18); a planned stage ignores them
  expect(lib.stageSpan(grp(ps, { first: "2026-11-02", last: "2026-11-09" }), q, [])).toBe("queue 2 of 3");
  expect(lib.stageSpan(grp({ ...ps, id: "S-3" }), q, [])).toBe("queue 1 of 3");
  expect(lib.stageSpan(grp({ ...ps, id: "S-4" }), q, [])).toBe("queue 3 of 3");
  expect(lib.stageSpan(grp({ ...ps, id: "S-8" }, { first: "2026-11-02" }), q, [])).toBe(""); // not in the queue
  expect(lib.stageSpan(grp(ps, { first: "2026-11-02" }), undefined, [])).toBe(""); // older kit: no plan
  // the unstaged group has no stage and no events: the days of its entries, as before
  expect(lib.stageSpan(grp(null, { first: "2026-11-02", last: "2026-11-09" }), q, [])).toBe("2026-11-02 to 2026-11-09");
  // (T-105) the spans of the other stages: see "stageSpan: opened to closed" below
});

// T-105 R18 (DB-76, D-121): the span of a stage is opened to closed, read from the stage's
// own events: opened = the stage-open event (status open with the title moving into stage
// form, as earlierTitles knows it), else the created date; done: the last event that set
// done; open: now; shelved or dropped: the event that set that status. The last update is
// not in it. Assumed signature: `stageSpan(g, queue, events)`, `events` = the ledger's
// events (all of them; the function picks those of `g.stage`).
test("stageSpan: opened to closed, from the stage's own events (T-105, R18)", () => {
  const ev = (line: number, ts: string, e: "add" | "set", id: string, f: Record<string, unknown>): Ev =>
    ({ line, ts, who: "lead", ev: e, id, f });
  const at = (d: string): string => `2026-11-${d}T09:00:00+01:00`;
  const q = ["S-9"];
  // the group as the timeline builds it: an entry of the stage is newer than any close
  const group = (stage: Entry): lib.Group => {
    const late: Entry = { ...t2, id: "T-9", stage: stage.id, created: at("20"), updated: at("20") };
    const g = stageGroups([stage, late], [stage, late]).find((x) => x.key === stage.id);
    if (!g) throw new Error("no group");
    return g;
  };
  const stg = (id: string, status: string, title: string, created = at("02")): Entry =>
    ({ ...vst(id, status, title), created, updated: at("20") });
  const span = (stage: Entry, evs: Ev[]): string => lib.stageSpan(group(stage), q, evs);
  const born = ev(1, at("02"), "add", "S-1", { title: "01-software-a", status: "open" });
  // done: to the close, not to the later update of the stage or of its entries
  expect(span(stg("S-1", "done", "01-software-a"), [born, ev(2, at("09"), "set", "S-1", { status: "done" })])).toBe(
    "2026-11-02 to 2026-11-09",
  );
  // reopened and closed again: the last close; reopened and not closed: now
  const reopen = [
    born, ev(2, at("09"), "set", "S-1", { status: "done" }), ev(3, at("12"), "set", "S-1", { status: "open" }),
  ];
  expect(span(stg("S-1", "done", "01-software-a"), [...reopen, ev(4, at("15"), "set", "S-1", { status: "done" })])).toBe(
    "2026-11-02 to 2026-11-15",
  );
  expect(span(stg("S-1", "open", "01-software-a"), reopen)).toBe("2026-11-02 to now");
  // opened from planned: from the stage-open event, not from the created date
  const planned = ev(5, at("05"), "add", "S-2", { title: "paper-q", status: "planned" });
  const opened = ev(6, at("10"), "set", "S-2", { title: "04-paper-q", status: "open" });
  expect(span(stg("S-2", "open", "04-paper-q", at("05")), [planned, opened])).toBe("2026-11-10 to now");
  expect(
    span(stg("S-2", "done", "04-paper-q", at("05")), [planned, opened, ev(7, at("18"), "set", "S-2", { status: "done" })]),
  ).toBe("2026-11-10 to 2026-11-18");
  // another stage's events, and a reopen with no title move, are no stage-open
  const other = ev(8, at("30"), "set", "S-3", { title: "05-paper-z", status: "open" });
  expect(span(stg("S-2", "open", "04-paper-q", at("05")), [planned, opened, other])).toBe("2026-11-10 to now");
  // shelved and dropped: to the date of that status
  const born4 = ev(9, at("02"), "add", "S-4", { title: "02-paper-b", status: "open" });
  expect(span(stg("S-4", "shelved", "02-paper-b"), [born4, ev(10, at("08"), "set", "S-4", { status: "shelved" })])).toBe(
    "2026-11-02 to 2026-11-08",
  );
  expect(span(stg("S-4", "dropped", "02-paper-b"), [born4, ev(11, at("09"), "set", "S-4", { status: "dropped" })])).toBe(
    "2026-11-02 to 2026-11-09",
  );
  // (DB-77 L1/F1) an imported stage: its add (import day Nov 17, date Mar 02) is no close;
  // a later status event is
  const imp = (status: string): Entry => ({
    ...stg("S-6", status, "2026-retro", "2026-03-02T09:00:00+01:00"), extra: { imported: true, date: "2026-03-02" },
  });
  const impAdd = ev(13, at("17"), "add", "S-6", { title: "2026-retro", status: "done", date: "2026-03-02" });
  expect(span(imp("done"), [impAdd])).toBe("2026-03-02");
  expect(span(imp("done"), [impAdd, ev(14, at("19"), "set", "S-6", { status: "done" })])).toBe("2026-03-02 to 2026-11-19");
  expect(span(imp("open"), [{ ...impAdd, f: { ...impAdd.f, status: "open" } }])).toBe("2026-03-02 to now");
  // a planned stage keeps its queue place, with or without events
  expect(span(stg("S-9", "planned", "paper-y"), [ev(12, at("05"), "add", "S-9", { title: "paper-y", status: "planned" })])).toBe(
    "queue 1 of 1",
  );
  // no usable start date: no date
  expect(span(stg("S-5", "open", "01-x-y", ""), [])).toBe("no date");
});

// R10 (I4): what a reveal reaches. (T-105: the stateless `revealKey` and its assertions
// are gone, `nextReveal` below is the one rule for when a reveal is due)
test("revealTarget: the stage or the card with its place in its type (T-96, R10)", () => {
  const items = [t1, d1, t2];
  // the target: null when this block does not hold the selection; the stage itself when
  // the selection is the stage or is filtered out; else the card and its place in its type
  expect(lib.revealTarget(items, "T-2", true)).toEqual({ card: true, type: "task", idx: 1 });
  expect(lib.revealTarget(items, "T-1", true)).toEqual({ card: true, type: "task", idx: 0 });
  expect(lib.revealTarget(items, "D-1", true)).toEqual({ card: true, type: "decision", idx: 0 });
  expect(lib.revealTarget(items, "S-1", true)).toEqual({ card: false }); // the stage itself
  expect(lib.revealTarget(items, "T-9", true)).toEqual({ card: false }); // filtered out
  expect(lib.revealTarget(items, "T-2", false)).toBeNull();
  expect(lib.revealTarget(items, null, true)).toBeNull();
});

// When a reveal is due. Contract (lead's ruling, T-103): `nextReveal(prev, items,
// selected, sort, desc)` gives `{ key, held }`; `prev` is what the block got from its
// last call (undefined at the first); the caller keeps it in a ref and puts `key` in the
// effect deps. The key text is opaque: only equal or not equal is tested.
// T-105 (DB-74): one test for each rule, R10 and R5 (with the F1 side).
const items3 = [t1, d1, t2];
const gone3 = [t1, d1]; // T-2 filtered out, the block stays

// R10: selection, sort key and direction make a new key; a reload and typing do not
test("nextReveal: selection, sort and direction trigger, reloads and typing do not (T-96, R10)", () => {
  const nr = lib.nextReveal;
  const items = items3;
  const s0 = nr(undefined, items, "T-2", "default", false); // first call: a key, held as found
  expect(typeof s0.key).toBe("string");
  expect(s0.held).toBe(true);
  expect(nr(undefined, gone3, "T-2", "default", false).held).toBe(false);
  expect(nr(undefined, items, null, "default", false).held).toBe(false);
  // a reload (new array, same entries, changed texts or order), typing, an entry more or less
  expect(nr(s0, [...items], "T-2", "default", false)).toEqual(s0);
  expect(nr(s0, [t2, { ...d1, title: "x" }, t1], "T-2", "default", false)).toEqual(s0);
  expect(nr(s0, [...items, { ...t2, id: "T-9" }], "T-2", "default", false)).toEqual(s0);
  expect(nr(s0, [d1, t2], "T-2", "default", false)).toEqual(s0);
  // a new selection, sort key or direction: a new key
  expect(nr(s0, items, "D-1", "default", false).key).not.toBe(s0.key);
  expect(nr(s0, items, "T-2", "id", false).key).not.toBe(s0.key);
  expect(nr(s0, items, "T-2", "default", true).key).not.toBe(s0.key);
  expect(nr(s0, items, null, "default", false).key).not.toBe(s0.key);
  // also with the card out of the block: held as found
  const s1 = nr(s0, gone3, "T-2", "default", false);
  const other = nr(s1, gone3, "T-9", "default", false); // a card that is not in the block
  expect(other.key).not.toBe(s1.key);
  expect(other.held).toBe(false);
  expect(nr(s1, gone3, "T-2", "id", false).key).not.toBe(s1.key);
  expect(nr(s1, gone3, "T-2", "default", true)).toMatchObject({ held: false });
  expect(nr(s1, gone3, "T-2", "default", true).key).not.toBe(s1.key);
});

// R5 (F1): the card comes back into its block (false -> true): a new key; it leaves
// (typing, a filter, a reload): the same key, held false
test("nextReveal: the card leaving the block is no reveal, coming back is (T-103, R5, F1)", () => {
  const nr = lib.nextReveal;
  const s0 = nr(undefined, items3, "T-2", "default", false);
  const s1 = nr(s0, gone3, "T-2", "default", false); // true -> false
  expect(s1).toEqual({ key: s0.key, held: false });
  expect(nr(s1, [d1], "T-2", "default", false)).toEqual({ key: s0.key, held: false }); // still out
  expect(nr(s1, [], "T-2", "default", false)).toEqual({ key: s0.key, held: false });
  const s2 = nr(s1, items3, "T-2", "default", false); // false -> true: the filter is cleared
  expect(s2.held).toBe(true);
  expect(s2.key).not.toBe(s1.key);
  expect(nr(s2, [...items3], "T-2", "default", false)).toEqual(s2); // a reload now: none
  // out and back a second time: a new key again
  const s3 = nr(nr(s2, gone3, "T-2", "default", false), items3, "T-2", "default", false);
  expect(s3.held).toBe(true);
  expect(s3.key).not.toBe(s2.key);
});

// R6 (D4, I2): `*` means all, also for values that come later
test("ALL: a facet set to all filters nothing, also a value added later; a picked subset stays (T-96, R6)", () => {
  expect(lib.ALL).toBe("*");
  expect(lib.narrowed(["*"])).toEqual([]);
  expect(lib.narrowed(["x", "*"])).toEqual([]);
  expect(lib.narrowed(["x", "user"])).toEqual(["x", "user"]);
  expect(lib.narrowed([])).toEqual([]);
  expect(formatRoute(route("#/board?owner=*&status=*"))).toBe("#/board?status=*&owner=*"); // fixed order: status first
  const four = ["T-1", "T-2", "S-1", "D-1"];
  expect(ids(visible(L, route("#/board?owner=*&status=*&type=*")))).toEqual(four);
  expect(ids(visible(L, route("#/list?status=*")))).toEqual(four); // not the open list
  expect(ids(visible(L, route("#/list?status=all&owner=*,x")))).toEqual(four);
  // an owner that appears after a reload is in
  const zed: Entry = { ...t2, id: "T-7", owner: "zed" };
  expect(ids(visible({ ...L, entries: [...L.entries, zed] }, route("#/board?owner=*")))).toEqual(["T-1", "T-2", "T-7", "S-1", "D-1"]);
  // the stage facet: all lets stage entries through (the old snapshot list hid them); a pick hides them
  expect(ids(visible(L, route("#/list?status=all&stage=*")))).toEqual(four);
  expect(ids(visible(L, route("#/list?status=all&stage=S-1")))).toEqual(["T-2"]);
  // a hand-picked subset stays as picked
  expect(ids(visible(L, route("#/list?status=all&owner=x,user")))).toEqual(["T-1", "D-1"]);
});

// R8b (I4): the stored line only on a difference, the stage named only when it explains it
test("storedLine: only on a difference, the stage named only when it explains it (T-96, R8)", () => {
  const sp = vst("S-2", "planned", "paper-b");
  const inP: Entry = { ...t2, id: "T-8", stage: "S-2", shown: "planned" }; // stored open, shown planned
  expect(lib.storedLine(t2, undefined)).toBe(""); // no `shown`
  expect(lib.storedLine({ ...t2, shown: "open" }, sp)).toBe(""); // same status: nothing
  expect(lib.storedLine(inP, sp)).toBe("stored: open (stage S-2 is planned)");
  expect(lib.storedLine(inP, undefined)).toBe("stored: open"); // no stage to name
  expect(lib.storedLine(inP, vst("S-2", "open", "02-paper-b"))).toBe("stored: open"); // the stage does not explain it
  expect(lib.storedLine({ ...inP, status: "dropped" }, sp)).toBe("stored: dropped (stage S-2 is planned)");
});

// R11 (I4): the texts of id mode
test("idHint / searchPlaceholder: the texts of id mode (T-96, R11)", () => {
  expect(lib.idHint(false)).toBe("ids and labels match by prefix"); // the id-mode hint text
  expect(lib.idHint(true)).toBe("ids and labels match whole");
  expect(lib.searchPlaceholder(false, false)).toBe("search id, title, desc, note...");
  expect(lib.searchPlaceholder(true, false)).toBe("id or label prefixes");
  expect(lib.searchPlaceholder(true, true)).toBe("whole ids and labels");
  expect(lib.searchPlaceholder(false, true)).toBe("search id, title, desc, note..."); // exact belongs to id mode
});

// R15d (I4): a number only for a title in the kit's stage form
test("stageNumber: a title that is no stage title shows no number (T-96, R15)", () => {
  const e = (title: string, status = "open"): Entry => vst("S-1", status, title);
  expect(stageNumber(e("2026-retro"), undefined)).toBe("");
  expect(stageNumber(e("03-paper"), undefined)).toBe(""); // no topic part
  expect(stageNumber(e("old-name", "dropped"), undefined)).toBe("");
  expect(stageNumber(e("01-software-a"), undefined)).toBe("01"); // the form stays
  expect(stageNumber(e("03b-paper-x", "done"), undefined)).toBe("03b");
  expect(stageNumber(e("paper-c", "planned"), { "S-1": "~03" })).toBe("~03"); // planned: the forecast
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

test("underStages: stage cards in no. order, each followed by its entries in the incoming order (T-64, T-96)", () => {
  const st = (id: string, status: string, title: string): Entry => ({ ...s1, id, status, title });
  const e = (id: string, stage: string): Entry => ({ ...t2, id, stage, shown: "planned" });
  const a = st("S-2", "planned", "paper-b"), b = st("S-3", "planned", "paper-c");
  const fc = { "S-2": "~03", "S-3": "~02" };
  const col = [e("T-9", "S-2"), a, e("T-4", "S-3"), b, e("T-3", "S-2"), e("T-7", "S-9")];
  // (T-96) inside a group the incoming order stays (T-9 before T-3), not by id; T-7: no stage card here, last
  expect(ids(underStages(col, fc))).toEqual(["S-3", "T-4", "S-2", "T-9", "T-3", "T-7"]);
  expect(ids(underStages([e("T-1", "S-2")], undefined))).toEqual(["T-1"]);
  expect(ids(underStages([], fc))).toEqual([]);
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

// T-105 R4 (DB-73): `stageNumber` follows the core's rule (core/model.py `_is_called`): an
// imported stage (the payload marks it `extra.imported: true`) or one whose title has
// the stage form shows its code, the title up to the first "-"; any other stage has none
test("stageNumber: an imported stage shows its code, a title of no stage form does not (T-105, R4)", () => {
  const imp = (title: string): Entry => ({ ...vst("S-1", "done", title), extra: { imported: true } });
  expect(stageNumber(imp("2026-retro"), undefined)).toBe("2026");
  expect(stageNumber(imp("phase-one"), undefined)).toBe("phase");
  expect(stageNumber(imp("03b-paper-scan"), undefined)).toBe("03b");
  expect(stageNumber(vst("S-1", "done", "2026-retro"), undefined)).toBe(""); // kit-made, no stage form
  expect(stageNumber(vst("S-1", "open", "03b-paper-scan"), undefined)).toBe("03b");
  // the code of an imported stage that has a number sorts as one
  const s = [imp("2026-retro"), { ...vst("S-3", "done", "01-software-a") }, vst("S-4", "dropped", "old-name")]
    .map((e, i) => ({ ...e, id: `S-${i + 2}` }));
  expect(orderStages(s, undefined, 1).map((e) => e.id)).toEqual(["S-3", "S-2", "S-4"]);
});

// T-105 R6 (DB-75): the earlier-titles rule uses the status before the event. A payload
// event carries only what it sets, so that status is read from the earlier events of
// the same entry (the last `status` they set). A planned stage that is opened is the
// stage-open; a done stage that is renamed to a stage title and reopened keeps its name
test("earlierTitles: the status before the event decides what stage-open is (T-105, R6)", () => {
  const ev = (line: number, ts: string, e: "add" | "set", id: string, f: Record<string, unknown>): Ev =>
    ({ line, ts, who: "lead", ev: e, id, f });
  const evs = [
    ev(1, "2026-11-10T09:00:00+01:00", "add", "S-1", { title: "paper-q", status: "planned" }),
    ev(2, "2026-11-12T09:00:00+01:00", "set", "S-1", { title: "04-paper-q", status: "open" }),
    ev(3, "2026-11-10T09:00:00+01:00", "add", "S-2", { title: "paper-r", status: "done" }),
    ev(4, "2026-11-12T09:00:00+01:00", "set", "S-2", { title: "05-paper-r", status: "open" }),
    ev(5, "2026-11-10T09:00:00+01:00", "add", "S-3", { title: "paper-s", status: "planned" }),
    ev(6, "2026-11-11T09:00:00+01:00", "set", "S-3", { status: "shelved" }),
    ev(7, "2026-11-11T10:00:00+01:00", "set", "S-3", { status: "planned", note: "x" }),
    ev(8, "2026-11-12T09:00:00+01:00", "set", "S-3", { title: "06-paper-s", status: "open" }),
    ev(9, "2026-11-10T09:00:00+01:00", "add", "S-4", { title: "paper-t", status: "planned" }),
    ev(10, "2026-11-11T09:00:00+01:00", "set", "S-4", { title: "paper-u" }), // rename: no status
    ev(11, "2026-11-12T09:00:00+01:00", "set", "S-4", { title: "07-paper-u", status: "open" }),
  ];
  expect(earlierTitles(evs, "S-1")).toEqual([]); // planned -> opened
  expect(earlierTitles(evs, "S-2")).toEqual([{ title: "paper-r", until: "2026-11-12" }]); // done -> reopened
  expect(earlierTitles(evs, "S-3")).toEqual([]); // planned again after a shelve, then opened
  expect(earlierTitles(evs, "S-4")).toEqual([{ title: "paper-t", until: "2026-11-11" }]);
});

// CX3 (T-143, D-159): the Diff tab colours patch lines by class; the file header
// lines (`diff --git`, `index`, `---`, `+++`) are meta, not add or del
test("diffLineClass: add, del, hunk, meta, context (CX3)", () => {
  const cls = (line: string): string => lib.diffLineClass(line);
  expect(cls("+added line")).toBe("add");
  expect(cls("+")).toBe("add");
  expect(cls("-removed line")).toBe("del");
  expect(cls("-")).toBe("del");
  expect(cls("@@ -1,2 +1,3 @@ def f():")).toBe("hunk");
  expect(cls("diff --git a/x.py b/x.py")).toBe("meta");
  expect(cls("index 1234567..89abcde 100644")).toBe("meta");
  expect(cls("--- a/x.py")).toBe("meta");
  expect(cls("+++ b/x.py")).toBe("meta");
  expect(cls("--- /dev/null")).toBe("meta");
  expect(cls("+++ /dev/null")).toBe("meta");
  expect(cls(" unchanged line")).toBe("context");
  expect(cls("")).toBe("context");
});

// ---- viewer round T-288 ------------------------------------------------------------

test("B8: the tab list is one list; every tab parses back to itself", () => {
  expect(lib.TABS).toEqual(["overview", "list", "board", "stages", "timeline", "notes", "inbox"]);
  for (const t of lib.TABS) expect(parseRoute(`#/${t}`).tab).toBe(t);
  expect(parseRoute("#/nope").tab).toBe("list");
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

test("B4: supersedeChain: the whole chain, oldest first, ending with the entry in force", () => {
  const dc = (id: string, extra: Record<string, string>): Entry =>
    ({ ...d1, id, status: extra.superseded_by ? "superseded" : "done", extra });
  const idx = byId({ ...L, entries: [
    dc("D-10", { superseded_by: "D-80" }),
    dc("D-80", { supersedes: "D-10", superseded_by: "D-141" }),
    dc("D-141", { supersedes: "D-80" }),
    dc("D-2", {}),
  ] });
  const chain = ["D-10", "D-80", "D-141"];
  for (const id of chain) expect(lib.supersedeChain(idx, id)).toEqual(chain);
  expect(lib.supersedeChain(idx, "D-2")).toEqual(["D-2"]);
  expect(lib.supersedeChain(idx, "X-1")).toEqual(["X-1"]); // unknown id
  // a loop written by hand ends instead of running forever
  const loop = byId({ ...L, entries: [dc("D-1", { superseded_by: "D-3" }), dc("D-3", { superseded_by: "D-1" })] });
  expect(lib.supersedeChain(loop, "D-1").length).toBeLessThanOrEqual(2);
});

// the local calendar day of a timestamp, computed here without fmtTs
const localDay = (ts: string): string => {
  const d = new Date(ts);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

test("B6: eventDay is the browser's local day (the detail pane's clock); an imported add keeps its date", () => {
  // 23:30 at -10:00 is the next day in most zones east of it
  const late: Ev = { ...setOfT1, ts: "2026-11-13T23:30:00-10:00" };
  expect(eventDay(late, t1)).toBe(localDay(late.ts));
  expect(eventDay(addOfD1, d1)).toBe("2026-10-01");
});

test("B6/B11: logRows: newest first by default, oldest first on request; day and time in local time", () => {
  const evs: Ev[] = [
    { ...setOfT1, line: 1, ts: "2026-11-13T09:00:00+01:00" },
    { ...setOfT1, line: 2, ts: "2026-11-14T09:00:00+01:00" },
    { ...setOfT1, line: 3, ts: "2026-11-13T10:00:00+01:00" },
    { ...setOfT1, line: 4, id: "X-9" }, // not among the entries: left out
  ];
  const lines = (oldest: boolean): number[] => lib.logRows([t1], evs, oldest).map((r) => r.v.line);
  expect(lines(false)).toEqual([2, 3, 1]);
  expect(lines(true)).toEqual([1, 3, 2]);
  const r = lib.logRows([t1], evs, false)[0];
  expect(r.day).toBe(localDay(evs[1].ts));
  expect(r.time).toBe(lib.fmtTs(evs[1].ts).slice(11));
  // an add placed by extra.date has no time of day
  expect(lib.logRows([d1], [addOfD1], false)[0].time).toBe("");
});

test("DB-125 m14: the linked filter counts a note on a superseded entry under its successors, as grouping does", () => {
  const old: Entry = { ...d1, id: "D-1", extra: { superseded_by: "D-2" } };
  const now: Entry = { ...d1, id: "D-2", extra: { supersedes: "D-1" } };
  const ix = new Map([old, now].map((e) => [e.id, e]));
  const n = { id: "N-1", text: "x", links: ["D-1"], author: "user", created: "2026-11-13", updated: "2026-11-13", history: [] };
  const rows = (hash: string): string[] => lib.noteRows([n], ix, parseRoute(hash)).map((x) => x.id);
  expect(rows("#/notes?link=D-2")).toEqual(["N-1"]);
  expect(rows("#/notes?link=D-1")).toEqual(["N-1"]);
  expect(lib.noteGroups([n], ix, {}).rows.map((g) => g.id).sort()).toEqual(["D-1", "D-2"]);
});

test("DB-125: sortRows: a column key ascending or descending, numbers by value; null keeps the order", () => {
  const rs = [{ id: "N-2" }, { id: "N-10" }, { id: "N-1" }];
  const id = (r: { id: string }): string => r.id;
  expect(lib.sortRows(rs, id, false).map(id)).toEqual(["N-1", "N-2", "N-10"]);
  expect(lib.sortRows(rs, id, true).map(id)).toEqual(["N-10", "N-2", "N-1"]);
  expect(lib.sortRows(rs, null, true).map(id)).toEqual(["N-2", "N-10", "N-1"]);
  expect(rs.map(id)).toEqual(["N-2", "N-10", "N-1"]); // input untouched
});

test("B1: nextLoad: load what changed; the first probe loads all; a failed probe loads once, recovery loads all", () => {
  const h = (ledger: string, notes: string): lib.Head => ({ ledger, notes });
  let s: lib.LiveState = lib.LIVE_START;
  const step = (got: lib.Head | null): string[] => {
    const r = lib.nextLoad(s, got);
    s = r.state;
    return r.load;
  };
  expect(step(h("a", "x"))).toEqual(["ledger", "notes"]); // first probe
  expect(step(h("a", "x"))).toEqual([]); // nothing changed: no reload
  expect(step(h("b", "x"))).toEqual(["ledger"]);
  expect(step(h("b", "y"))).toEqual(["notes"]);
  expect(step(null)).toEqual(["ledger", "notes"]); // server gone: one load shows the error
  expect(step(null)).toEqual([]); // and no more while it stays down
  expect(step(h("b", "y"))).toEqual(["ledger", "notes"]); // back: clear the error
  expect(step(h("b", "y"))).toEqual([]);
  // the very first probe fails: load anyway (the page must show something)
  s = lib.LIVE_START;
  expect(step(null)).toEqual(["ledger", "notes"]);
});

test("DB-188 F3, DB-192 L2: a failed reload is tried again every RETRY_PROBES probes, sooner when the stamp changes", () => {
  const h: lib.Head = { ledger: "a", notes: "x" };
  let s: lib.LiveState = lib.nextLoad(lib.LIVE_START, h).state; // both loaded
  const step = (got: lib.Head): string[] => {
    const r = lib.nextLoad(s, got);
    s = r.state;
    return r.load;
  };
  s = lib.loadFailed(s, "ledger"); // the ledger fetch failed (a 500, a broken line)
  // unchanged files: the ledger is not refetched on every probe, only on every 3rd
  expect([step(h), step(h), step(h)]).toEqual([[], [], ["ledger"]]);
  s = lib.loadFailed(s, "ledger"); // it failed again: the same wait
  expect([step(h), step(h), step(h)]).toEqual([[], [], ["ledger"]]);
  expect(step(h)).toEqual([]); // that one went through: quiet again
  expect(step(h)).toEqual([]);
  // a changed stamp does not wait
  s = lib.loadFailed(s, "ledger");
  expect(step({ ledger: "b", notes: "x" })).toEqual(["ledger"]);
  expect(step({ ledger: "b", notes: "x" })).toEqual([]); // and the wait is over
  // the other part is not held back by the failed one
  s = lib.loadFailed(s, "ledger");
  expect(step({ ledger: "b", notes: "y" })).toEqual(["notes"]);
  // before any answer there is nothing to forget: the next probe loads both anyway
  expect(lib.loadFailed(lib.LIVE_START, "notes")).toEqual(lib.LIVE_START);
});

test("DB-191: a head function that throws at once is a failed probe, the poll is not stuck busy", async () => {
  const head = vi.fn((): Promise<lib.Head> => {
    throw new TypeError("AbortSignal.timeout is not a function");
  });
  const got: (lib.Head | null)[] = [];
  const probe = lib.makeProbe(head, (x) => got.push(x), () => true);
  await probe(true);
  expect(got).toEqual([null]);
  await probe(true);
  expect(head).toHaveBeenCalledTimes(2); // busy was cleared
  expect(got).toEqual([null, null]);
});

test("DB-188 F4: a probe that never answers times out; the poll is free again and probes on", async () => {
  // a server that never answers: the fetch settles only through its abort signal
  vi.stubGlobal("fetch", (_u: string, init: RequestInit) =>
    new Promise((_ok, fail) => init.signal?.addEventListener("abort", () => fail(new Error("timed out")))));
  try {
    const head = vi.fn(() => lib.fetchHead(20));
    const got: (lib.Head | null)[] = [];
    const probe = lib.makeProbe(head, (x) => got.push(x), () => true);
    const first = probe(true);
    await probe(); // one probe at a time: skipped while the first is open
    expect(head).toHaveBeenCalledTimes(1);
    await first;
    expect(got).toEqual([null]); // the timeout counts as a failed probe
    void probe();
    expect(head).toHaveBeenCalledTimes(2); // not stuck busy
    // a hidden page is not probed, except the first probe (the first load)
    const hidden = vi.fn(() => Promise.resolve({ ledger: "a", notes: "x" }));
    const p2 = lib.makeProbe(hidden, () => {}, () => false);
    await p2();
    expect(hidden).not.toHaveBeenCalled();
    await p2(true);
    expect(hidden).toHaveBeenCalledTimes(1);
  } finally {
    vi.unstubAllGlobals();
  }
});

test("DB-189: day slices are the local day, not the writer's: tsDay, entryDay, earlierTitles until, stageGroups, cardDate", () => {
  // 23:30 at -10:00 is the next day in most zones east of it; every slice must agree with the local clock
  const late = "2026-11-13T23:30:00-10:00";
  expect(lib.tsDay(late)).toBe(localDay(late));
  expect(lib.tsDay("2026-11-13")).toBe("2026-11-13");
  expect(lib.tsDay("not a time")).toBe("");
  expect(entryDay({ ...base, id: "T-5", type: "task", title: "t", status: "open", owner: "", stage: "", created: late })).toBe(localDay(late));
  const ev = (line: number, ts: string, f: Record<string, unknown>): Ev => ({ line, ts, who: "lead", ev: "set", id: "S-2", f });
  const evs = [ev(1, "2026-11-10T09:00:00+01:00", { title: "a" }), ev(2, late, { title: "b" })];
  expect(earlierTitles(evs, "S-2")).toEqual([{ title: "a", until: localDay(late) }]);
  // a closed stage's last day is its update day, in local time
  const st: Entry = { ...base, id: "S-2", type: "stage", title: "02-x", status: "done", owner: "", stage: "", updated: late };
  expect(stageGroups([st], [st])[0].last).toBe([localDay(base.created), localDay(late)].sort().pop());
  // the board card's day: the day of the last status event, local
  const t: Entry = { ...base, id: "T-6", type: "task", title: "t", status: "done", owner: "", stage: "" };
  const done: Ev = { line: 3, ts: late, who: "lead", ev: "set", id: "T-6", f: { status: "done" } };
  const day = localDay(late);
  expect(cardDate(t, [done], new Map())).toBe(`closed ${day}`);
});

test("DB-186: the notes grouping counts a note on an entry of a stage under that stage, as the linked=<stage> filter picks it", () => {
  const stage: Entry = { ...base, id: "S-8", type: "stage", title: "08-x", status: "open", owner: "", stage: "" };
  const task: Entry = { ...base, id: "T-8", type: "task", title: "t", status: "open", owner: "", stage: "S-8" };
  const other: Entry = { ...base, id: "T-9", type: "task", title: "o", status: "open", owner: "", stage: "S-7" };
  const ix = new Map([stage, task, other].map((e) => [e.id, e]));
  const nt = (id: string, links: string[]): lib.Note =>
    ({ id, text: "x", links, author: "user", created: "2026-11-13", updated: "2026-11-13", history: [] });
  const notes = [nt("N-1", ["T-8"]), nt("N-2", ["S-8"]), nt("N-3", ["T-9"])];
  const types = { task: "T", stage: "S" };
  const filtered = lib.noteRows(notes, ix, parseRoute("#/notes?link=S-8")).map((n) => n.id).sort();
  expect(filtered).toEqual(["N-1", "N-2"]);
  const g = lib.noteGroups(notes, ix, types);
  const count = (id: string): number => g.rows.find((r) => r.id === id)?.n ?? 0;
  expect(count("S-8")).toBe(filtered.length); // the filter and the group agree
  expect(count("T-8")).toBe(1); // the task row keeps its own notes
  expect(count("S-7")).toBe(0); // a stage the ledger does not hold gets no row
  // one note on the stage and on its task counts once under the stage
  expect(lib.noteGroups([nt("N-4", ["S-8", "T-8"])], ix, types).rows.find((r) => r.id === "S-8")?.n).toBe(1);
});

test("DB-198: a note on a stage and on one of its tasks counts under what supersedes the stage, as the linked filter picks it", () => {
  const stage: Entry = { ...base, id: "S-8", type: "stage", title: "08-x", status: "superseded", owner: "", stage: "", extra: { superseded_by: "S-9" } };
  const next: Entry = { ...base, id: "S-9", type: "stage", title: "09-x", status: "open", owner: "", stage: "" };
  const task: Entry = { ...base, id: "T-8", type: "task", title: "t", status: "open", owner: "", stage: "S-8" };
  const ix = new Map([stage, next, task].map((e) => [e.id, e]));
  const n1: lib.Note = { id: "N-1", text: "x", links: ["S-8", "T-8"], author: "user", created: "2026-11-13", updated: "2026-11-13", history: [] };
  expect(lib.noteRows([n1], ix, parseRoute("#/notes?link=S-9")).map((n) => n.id)).toEqual(["N-1"]);
  const g = lib.noteGroups([n1], ix, { task: "T", stage: "S" });
  expect(g.rows.find((r) => r.id === "S-9")?.n).toBe(1); // the filter and the group agree
});

test("DB-198: stageSpan's open and close days are the local day, not the writer's (DB-189)", () => {
  // 23:30 at -10:00 is the next day east of it; the span reads the local clock like the detail pane
  const late = "2026-11-13T23:30:00-10:00";
  const st: Entry = { ...base, id: "S-1", type: "stage", title: "01-x", status: "done", owner: "", stage: "", created: late, updated: late };
  const ev = (line: number, f: Record<string, unknown>, kind: Ev["ev"]): Ev => ({ line, ts: late, who: "lead", ev: kind, id: "S-1", f });
  const evs = [ev(1, { title: "01-x", status: "open" }, "add"), ev(2, { status: "done" }, "set")];
  const day = localDay(late);
  expect(lib.stageSpan(stageGroups([st], [st])[0], undefined, evs)).toBe(`${day} to ${day}`);
});

test("DB-257: a session id is shown by rk's token rule (D-497): an opencode id by its last 8, any other by its first 8", () => {
  const oc = "ses_2f9c1a7bdffeQ3kLm8Xz"; // opencode: the head `ses_2f9c1a7b` repeats across sessions
  const oc2 = "ses_2f9c1a7bdffeR9pWt4Yv";
  expect(lib.shortSid(oc)).toBe("Q3kLm8Xz");
  expect(lib.shortSid(oc2)).toBe("R9pWt4Yv");
  expect(lib.shortSid("aaaaaaaa-session-a")).toBe("aaaaaaaa"); // a Claude Code uuid
  expect(lib.shortSid("ses_short")).toBe("ses_shor");           // under 8 tail characters: not an opencode id
  expect(lib.shortSid("ses_ab-cdefghijk")).toBe("ses_ab-c");    // not letters or digits only
  expect(lib.shortSid("")).toBe("");
  // every place that cut the id goes through it
  expect(lib.shownLabel({ ...s1, claim: oc, shown: "running" })).toBe("running Q3kLm8Xz");
  expect(evMeta({ line: 1, ts: "2026-11-20T09:02:00+01:00", who: "lead", ev: "claim", id: "S-1", f: {}, sid: oc })).toBe("sid=Q3kLm8Xz");
  const claim = (line: number, session: string): Ev =>
    ({ line, ts: "2026-11-20T09:02:00+01:00", who: "lead", ev: "claim", id: "S-1", f: { session } });
  expect(lib.claimText([], claim(1, oc))).toBe("claimed by Q3kLm8Xz");
  expect(lib.claimText([claim(1, oc)], claim(2, ""))).toBe("unclaimed by Q3kLm8Xz");
  expect(lib.unclaimInfo({ ...s1, claim: "", unclaimed: oc }, [claim(2, "")])?.by).toBe("Q3kLm8Xz");
});

// after a pull the events stand in the order of their times, each with its line number in the file
test("T-522: who held a stage goes by the order of the events, not by their line numbers", () => {
  const claim = (line: number, session: string): Ev =>
    ({ line, ts: "2026-11-20T09:02:00+01:00", who: "lead", ev: "claim", id: "S-1", f: { session } });
  const evs = [claim(9, "aaaaaaaa-1"), claim(2, ""), claim(1, "bbbbbbbb-1")];
  expect(lib.claimText(evs, evs[1])).toBe("unclaimed by aaaaaaaa");
});

test("T-522: a release's day goes by the order of the events, not by their line numbers", () => {
  const ev = (line: number, day: string, f: Record<string, unknown>): Ev =>
    ({ line, ts: `2026-11-${day}T12:00:00+01:00`, who: "lead", ev: "set", id: "T-1", f });
  const e: Entry = { ...t1, extra: { milestone: "1.0" } };
  const evs = [ev(9, "10", { status: "done" }), ev(3, "12", { milestone: "1.0" }), ev(1, "14", { status: "open" })];
  expect(lib.releaseDay(e, evs)).toBe("2026-11-10"); // when it was finished, neither the mark nor what came later
});

// T-559: the exact fields of "More filters"
describe("exact fields (T-559)", () => {
  const f = (path: string, commit = "", old = ""): lib.FileChange =>
    ({ path, old, status: "M", add: 1, del: 0, commit });
  const made = (id: string, o: Partial<Entry> = {}): Entry => ({ ...t2, id, title: id, stage: "", ...o });
  const a = made("T-1", { status: "done", commits: ["b1fa970"], created: "2026-12-01T12:00:00+01:00" });
  const b = made("T-2", { files: [f("src/Vectors.py", "ABC1234")], created: "2026-12-10T23:30:00+01:00" });
  const c = made("T-3", { links: ["T-1"], refs: ["docs/a b&c.md:3"], created: "2026-12-22T00:30:00+01:00" });
  const d = made("T-4", { extra: { imported: true, date: "2026-11-05" }, created: "2026-12-10T12:00:00+01:00" });
  const LF: Ledger = { ...L, entries: [a, b, c, d] };
  const got = (q: string): string[] => ids(visible(LF, route(`#/list?${q}`))).sort();

  test("commit: from the start of the hash, any case, either way round", () => {
    expect(got("commit=b1f")).toEqual(["T-1"]);
    expect(got("commit=B1FA970")).toEqual(["T-1"]);
    expect(got(`commit=b1fa970${"0".repeat(33)}`)).toEqual(["T-1"]);
    expect(got("commit=abc1")).toEqual(["T-2"]); // the commit of a file
    expect(got(`commit=abc1234${"f".repeat(33)}`)).toEqual(["T-2"]);
    expect(got("commit=1fa970")).toEqual([]); // not from the start; a file without a commit matches nothing
  });

  test("file: the path or a ref contains the text, any case", () => {
    expect(got("file=vectors.py")).toEqual(["T-2"]);
    expect(got("file=A%20B%26C")).toEqual(["T-3"]);
    expect(got("file=nothing.py")).toEqual([]);
    expect(lib.touches(made("T-9", { files: [f("new.ts", "", "src/Old.ts")] }), "old")).toBe(true);
  });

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
    expect(got("file=vectors&commit=abc")).toEqual(["T-2"]);
    expect(got("file=vectors&commit=b1f")).toEqual([]);
  });

  test("a field in use shows done entries; a chosen status wins", () => {
    expect(got("")).toEqual(["T-2", "T-3", "T-4"]);
    expect(got("commit=b1f")).toEqual(["T-1"]);
    expect(got("commit=b1f&status=open")).toEqual([]);
    for (const q of ["commit=a", "file=a", "linked=T-1", "from=2026-12-01", "to=2026-12-01"]) {
      expect(lib.statusFilter(route(`#/list?${q}`))).toBeNull();
    }
    expect(lib.statusFilter(route("#/list"))).toEqual(lib.DEFAULT_STATUS);
  });

  test("a type that is never open (decision, event) shows all of its entries; a chosen status still counts", () => {
    for (const q of ["type=event", "type=decision", "type=task,event"]) {
      expect(lib.statusFilter(route(`#/list?${q}`))).toBeNull();
    }
    expect(lib.statusFilter(route("#/list?type=task"))).toEqual(lib.DEFAULT_STATUS);
    expect(lib.statusFilter(route("#/list?type=event&status=open"))).toEqual(["open"]);
  });

  test("the address there and back with odd characters; a bad date counts as none", () => {
    const r = { ...route("#/list"), commit: "a&b=c", file: "a b/#?.ts", linked: "T-1,%", from: "2026-12-01", to: "2026-12-22" };
    expect(route(formatRoute(r))).toEqual(r);
    for (const bad of ["yesterday", "2026-13-01", "2026-02-30", "2026-1-1"]) {
      expect(route(`#/list?from=${bad}&to=${bad}`)).toMatchObject({ from: "", to: "" });
    }
  });

  test("the advanced search row: what form the typed text has", () => {
    expect(lib.advanced("b1fa970")).toEqual({ field: "commit", text: "b1fa970" });
    expect(lib.advanced(` ${"A1".repeat(20)} `)).toEqual({ field: "commit", text: "A1".repeat(20) });
    expect(lib.advanced("vectors.py")).toEqual({ field: "file", text: "vectors.py" });
    expect(lib.advanced("src/lib")).toEqual({ field: "file", text: "src/lib" });
    for (const t of ["what changed in README.md", "how does rk add/set work"]) {
      expect(lib.advanced(t)).toEqual({ field: "", text: t }); // a question, no path
    }
    for (const t of ["abcdefa", "b1fa97", "a1".repeat(21), "lantern", "0.3.9", "a.markdown"]) {
      expect(lib.advanced(t)).toEqual({ field: "", text: t });
    }
  });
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
    for (const [title, to, about] of cut) expect(lib.ownTitle(title)).toEqual({ title: to, about });
    for (const [title, to] of moved) expect(lib.ownTitle(title)).toEqual({ title: to, about: [] });
    for (const title of whole) expect(lib.ownTitle(title)).toEqual({ title, about: [] });
    expect(lib.ownTitle("DB-1..99: X").about).toHaveLength(20);
    for (const p of ["T", "D", "DF", "F", "DB", "H", "S", "E"]) {
      expect(lib.ownTitle(`${p}-3: x`)).toEqual({ title: "x", about: [`${p}-3`] });
    }
  });

  test("a payload's titles are cut wherever they stand, its events are left alone", () => {
    const events = [{ id: "T-1", f: { title: "DB-1: x" } }];
    const got = lib.cutTitles({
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

describe("what the search found (T-563)", () => {
  const l: Ledger = {
    repo: "/r", events: [], types: { task: "T" },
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
