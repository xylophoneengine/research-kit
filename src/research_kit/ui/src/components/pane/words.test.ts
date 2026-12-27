import { expect, test } from "vitest";
import { earlierTitles, evMeta, storedLine, unclaimInfo } from "@/components/pane/words";
import { fileStat } from "@/components/shared/Value";
import { claimText, shortSid, shownLabel, shownStatus } from "@/lib/entry";
import { formatRoute } from "@/lib/route";
import type { Entry, Ev, FileChange } from "@/lib/types";
import { ev, route, s1, t1, t2, vst } from "@/lib/testEntries";

test("evMeta: kit, sid cut to 8, rules; parts omitted when absent, none for empty rules", () => {
  const ev: Ev = { ts: "2026-11-13", who: "lead", ev: "add", id: "T-1", f: {} };
  expect(evMeta({ ...ev, kit: "0.2.0", sid: "abcdef0123456789", rules: { "AGENTS.md": "2026-11-14a", "pm/k.md": "x" } }))
    .toBe("kit=0.2.0 sid=abcdef01 rules=AGENTS.md:2026-11-14a,pm/k.md:x");
  expect(evMeta({ ...ev, kit: "0.2.0", sid: "abc" })).toBe("kit=0.2.0 sid=abc");
  expect(evMeta(ev)).toBe("");
  expect(evMeta({ ...ev, rules: {} })).toBe("rules=none");
});

// S-6 R10: Ev.ev takes "claim" (a type check: tsc, in `npm run build`); the label of a
// claimed stage is its shown status and the first 8 characters of the session id
test("shownLabel: a claimed stage reads `running <sid8>`, any other entry its shown status (R10)", () => {
  const claim: Ev = { ts: "2026-11-20T09:02:00+01:00", who: "lead", ev: "claim", id: "S-1",
    f: { session: "aaaaaaaa-session-a" } };
  expect(evMeta(claim)).toBe("");
  const claimed: Entry = { ...s1, claim: "aaaaaaaa-session-a", shown: "running" };
  expect(shownLabel(claimed)).toBe("running aaaaaaaa");
  expect(shownLabel(s1)).toBe("open");                              // unclaimed open stage: unchanged
  expect(shownLabel({ ...s1, claim: "", shown: "open" })).toBe("open"); // the kit sends "" for none
  expect(shownLabel(t1)).toBe("running");                            // running, not claimed: no sid
  expect(shownLabel({ ...t2, shown: "planned" })).toBe("planned");
  expect(shownStatus(claimed)).toBe("running");                          // the status stays plain: filters, counts
});

test("earlierTitles: one line per earlier name of an entry, newest first (T-52)", () => {
  const evs = [
    ev(1, "2026-11-10T09:00:00+01:00", "add", "S-2", { title: "paper-b", status: "planned" }),
    ev(2, "2026-11-11T09:00:00+01:00", "set", "S-2", { status: "planned", note: "x" }),
    { ...ev(3, "2026-11-12T09:00:00+01:00", "set", "S-2", { title: "03-paper-b", status: "open" }), opens: true },
    ev(4, "2026-11-14T09:00:00+01:00", "set", "S-2", { title: "03-paper-bee" }),
    ev(5, "2026-11-14T10:00:00+01:00", "set", "S-2", { title: "03-paper-bee" }), // same name: no line
    ev(6, "2026-11-15T09:00:00+01:00", "set", "S-3", { title: "other" }),
  ];
  // (T-96) the title that `stage-open` replaced (paper-b, the line that `opens`) is no earlier name
  expect(earlierTitles(evs, "S-2")).toEqual([
    { title: "03-paper-b", until: "2026-11-14" },
  ]);
  expect(earlierTitles(evs, "S-3")).toEqual([]);
  expect(earlierTitles(evs, "S-9")).toEqual([]);
});

// R7c (T-96): a planned stage renamed before its open keeps that earlier name; the open
// itself (`opens`, as the kit marks it) is no rename
test("earlierTitles: a rename before the open stays, the open does not (T-96)", () => {
  const evs = [
    ev(1, "2026-11-10T09:00:00+01:00", "add", "S-4", { title: "paper-x", status: "planned" }),
    ev(2, "2026-11-11T09:00:00+01:00", "set", "S-4", { title: "paper-y" }),
    { ...ev(3, "2026-11-12T09:00:00+01:00", "set", "S-4", { title: "03-paper-y", status: "open" }), opens: true },
  ];
  expect(earlierTitles(evs, "S-4")).toEqual([{ title: "paper-x", until: "2026-11-11" }]);
});

// ---- viewer batch (T-96): the names come from `lib` (see the import) ----

// T-126 D4: the file filter ("entries" button): a route param; which entries it leaves is the
// server's answer (tests/test_ui.py, test_api_match)
test("file filter: route round trip (T-126, D4)", () => {
  const f = (path: string, o: Partial<FileChange> = {}): FileChange =>
    ({ path, old: "", status: "M", add: 1, del: 0, commit: "", ...o });
  expect(route("#/list?file=src%2Fa.ts").file).toBe("src/a.ts");
  expect(route("#/list").file).toBe("");
  expect(formatRoute({ ...route("#/list"), file: "src/a b.ts" })).toBe("#/list?file=src%2Fa%20b.ts");
  // the "entries" link asks for one path as a whole
  const only = "#/list?status=all&file=src%2Fa.ts&whole=1";
  expect(formatRoute(route(only))).toBe(only);
  expect(formatRoute({ ...route(only), file: "src/a" })).toBe("#/list?status=all&file=src%2Fa");
  expect(fileStat(f("x"))).toBe("+1 -0");
  expect(fileStat(f("x", { add: -1, del: -1 }))).toBe("binary");
});

// R8b (I4): the stored line only on a difference, the stage named only when it explains it
test("storedLine: only on a difference, the stage named only when it explains it (T-96, R8)", () => {
  const sp = vst("S-2", "planned", "paper-b");
  const inP: Entry = { ...t2, id: "T-8", stage: "S-2", shown: "planned" }; // stored open, shown planned
  expect(storedLine(t2, undefined)).toBe(""); // no `shown`
  expect(storedLine({ ...t2, shown: "open" }, sp)).toBe(""); // same status: nothing
  expect(storedLine(inP, sp)).toBe("stored: open (stage S-2 is planned)");
  expect(storedLine(inP, undefined)).toBe("stored: open"); // no stage to name
  expect(storedLine(inP, vst("S-2", "open", "02-paper-b"))).toBe("stored: open"); // the stage does not explain it
  expect(storedLine({ ...inP, status: "dropped" }, sp)).toBe("stored: dropped (stage S-2 is planned)");
});

test("DB-257: a session id is shown by rk's token rule (D-497): an opencode id by its last 8, any other by its first 8", () => {
  const oc = "ses_2f9c1a7bdffeQ3kLm8Xz"; // opencode: the head `ses_2f9c1a7b` repeats across sessions
  const oc2 = "ses_2f9c1a7bdffeR9pWt4Yv";
  expect(shortSid(oc)).toBe("Q3kLm8Xz");
  expect(shortSid(oc2)).toBe("R9pWt4Yv");
  expect(shortSid("aaaaaaaa-session-a")).toBe("aaaaaaaa"); // a Claude Code uuid
  expect(shortSid("ses_short")).toBe("ses_shor");           // under 8 tail characters: not an opencode id
  expect(shortSid("ses_ab-cdefghijk")).toBe("ses_ab-c");    // not letters or digits only
  expect(shortSid("")).toBe("");
  // every place that cut the id goes through it
  expect(shownLabel({ ...s1, claim: oc, shown: "running" })).toBe("running Q3kLm8Xz");
  const claim = (session: string, o: Partial<Ev> = {}): Ev =>
    ({ ts: "2026-11-20T09:02:00+01:00", who: "lead", ev: "claim", id: "S-1", f: { session }, ...o });
  expect(evMeta(claim("", { sid: oc }))).toBe("sid=Q3kLm8Xz");
  expect(claimText(claim(oc))).toBe("claimed by Q3kLm8Xz");
  expect(claimText(claim("", { held: oc }))).toBe("unclaimed by Q3kLm8Xz");
  expect(claimText(claim("", { held: "" }))).toBe("unclaimed");
  expect(unclaimInfo({ ...s1, claim: "", unclaimed: oc }, [claim("")])?.by).toBe("Q3kLm8Xz");
});
