import { expect, test } from "vitest";
import { backlinks, byId, linkify, stageCodes, supersedeChain } from "@/lib/links";
import type { Entry } from "@/lib/types";
import { codes, d1, L, lbs, sids, sids2, t1 } from "@/lib/testEntries";

test("backlinks and unknown links (Review Focus 3)", () => {
  expect(backlinks(L).get("T-1")).toEqual(["D-1"]);
  expect(backlinks(L).has("X-9")).toBe(true);   // harmless; never rendered as entry
  expect(byId(L).has("X-9")).toBe(false);
});

test("linkify links only existing ids, keeps text raw (Review Focus 2)", () => {
  expect(linkify("see T-1 and UTF-8, AB-12 <b>", new Set(["T-1"]))).toEqual(
    ["see ", { id: "T-1" }, " and UTF-8, AB-12 <b>"]);
});

test("stageCodes: leading NN / NNx of a stage title; a claimed-twice code is dropped", () => {
  expect(Object.fromEntries(codes)).toEqual({ "03b": "S-7", "07": "S-8" });
  expect(codes.has("05")).toBe(false);          // S-3 and S-4 both claim it
  expect(stageCodes([t1, d1]).size).toBe(0);    // only stage entries count
});

test("linkify with codes: stage code and W label hits", () => {
  // changed on purpose: a pure-digit code ("07") links only after the word "stage"
  expect(linkify("stage 03b and 07, W6b (DS236) see T-1", sids, codes)).toEqual([
    "stage ", { id: "S-7", text: "03b" }, " and 07, W6b (DS236) see ", { id: "T-1" }]);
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

test("linkify: an ambiguous or unknown work item is no link", () => {
  expect(linkify("do W2", sids2, codes, lbs)).toEqual(["do W2"]);   // 03b/W2 and 09/W2
  expect(linkify("do W2", sids2, codes, lbs, "05")).toEqual(["do W2"]);
  expect(linkify("do W9", sids2, codes, lbs, "03b")).toEqual(["do W9"]);
});

test("linkify: a name inside a file name is no link; at a sentence's end it is", () => {
  expect(linkify("see W1.md, W1-notes and x.W1", sids2, codes, lbs)).toEqual(["see W1.md, W1-notes and x.W1"]);
  expect(linkify("see W1.", sids2, codes, lbs)).toEqual(["see ", { id: "T-11", text: "W1" }, "."]);
});

test("linkify: a pure-digit stage code links only after the word stage", () => {
  expect(linkify("Stage 07 and STAGE  03b, 12 entries", sids2, codes, lbs)).toEqual([
    "Stage ", { id: "S-8", text: "07" }, " and STAGE  ", { id: "S-7", text: "03b" }, ", 12 entries"]);
  const c12 = new Map([...codes, ["12", "S-8"]]);
  expect(linkify("12 entries, stage 12", sids2, c12, lbs)).toEqual(
    ["12 entries, stage ", { id: "S-8", text: "12" }]);
});

test("linkify: a letters-only stage code never links, even after the word stage", () => {
  const c = new Map([["software", "S-7"], ["v2", "S-8"], ["03b", "S-7"]]);
  expect(linkify("software stage software, v2 and 03b", sids2, c)).toEqual([
    "software stage software, ", { id: "S-8", text: "v2" }, " and ", { id: "S-7", text: "03b" }]);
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
  for (const id of chain) expect(supersedeChain(idx, id)).toEqual(chain);
  expect(supersedeChain(idx, "D-2")).toEqual(["D-2"]);
  expect(supersedeChain(idx, "X-1")).toEqual(["X-1"]); // unknown id
  // a loop written by hand ends instead of running forever
  const loop = byId({ ...L, entries: [dc("D-1", { superseded_by: "D-3" }), dc("D-3", { superseded_by: "D-1" })] });
  expect(supersedeChain(loop, "D-1").length).toBeLessThanOrEqual(2);
});
