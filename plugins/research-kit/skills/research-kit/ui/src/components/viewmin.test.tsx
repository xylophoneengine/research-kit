// Viewer minors (T-180): DB-112 claim display, DB-108 F8 diff refetch. First-paint
// tests, a static render as in view.test.tsx.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { DiffView } from "@/components/DiffView";
import { EntryDetail } from "@/components/EntryDetail";
import { Log } from "@/components/timeline/Log";
import { Storyline } from "@/components/timeline/Storyline";
import { diffKey, diffNow, loadDiff, storedLine, type DiffResponse, type Entry, type Ev, type Ledger } from "@/lib/ledger";

const base = {
  note: "", links: [], refs: [], started: "", extra: {}, lines: [], owner: "lead", stage: "",
  created: "2026-11-20T09:00:00+01:00", updated: "2026-11-20T09:00:00+01:00",
};
const SID = "aaaaaaaa-1111-2222-3333-444444444444";
const CL: Entry = { ...base, id: "S-1", type: "stage", title: "01-software-a", status: "open", claim: SID, shown: "running" };
const addEv: Ev = { line: 1, ts: "2026-11-20T09:00:00+01:00", who: "lead", ev: "add", id: "S-1", f: {} };
const claimEv = (session: string, o: Partial<Ev> = {}): Ev =>
  ({ line: 2, ts: "2026-11-20T09:02:00+01:00", who: "lead", ev: "claim", id: "S-1", f: { session }, ...o });
const ledgerOf = (events: Ev[], entries: Entry[] = [CL]): Ledger =>
  ({ repo: "/r", entries, events, types: { stage: "S" } });

beforeEach(() => {
  vi.stubGlobal("location", { hash: "" });
  vi.stubGlobal("localStorage", undefined);
});
afterEach(() => {
  vi.unstubAllGlobals();
});

const txt = (s: string): string => s.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
const lis = (html: string): string[] =>
  html.split("<li").slice(1).map((l) => txt(l.slice(l.indexOf(">") + 1, l.indexOf("</li>"))));

test("DB-112 F1: a claim history line keeps its kit and sid meta", () => {
  const ev = claimEv(SID, { kit: "0.2.9", sid: SID });
  const html = renderToStaticMarkup(<EntryDetail ledger={ledgerOf([addEv, ev])} id="S-1" />);
  const line = lis(html).find((l) => l.includes("claimed by"));
  expect(line).toMatch(/lead claimed by aaaaaaaa kit=0\.2\.9 sid=aaaaaaaa$/);
});

// D-214, D-217: rk stage-unclaim writes a claim with an empty session; the kit sends the old holder as `unclaimed`
const UN: Entry = { ...CL, claim: "", shown: "open", unclaimed: SID, extra: { reason: "pause for data" } };
const unEv: Ev = claimEv("", { line: 3, ts: "2026-11-20T10:05:00+01:00", who: "dev" });

test("D-217: an empty-session claim reads `unclaimed by <sid8 of the old holder>`, never a claim by ''", () => {
  const html = renderToStaticMarkup(<EntryDetail ledger={ledgerOf([addEv, claimEv(SID), unEv], [UN])} id="S-1" />);
  const line = lis(html).find((l) => l.includes("unclaimed"));
  expect(line).toMatch(/dev unclaimed by aaaaaaaa$/);
  expect(html).not.toMatch(/claimed by\s*</);
  const log = renderToStaticMarkup(<Log entries={[UN]} events={[addEv, claimEv(SID), unEv]} ledgerIds={new Set(["S-1"])} />);
  expect(txt(log)).toContain("unclaimed by aaaaaaaa");
  // no claim before it (a hand-made line): plain `unclaimed`
  const bare = renderToStaticMarkup(<EntryDetail ledger={ledgerOf([addEv, unEv], [UN])} id="S-1" />);
  expect(lis(bare).find((l) => l.includes("unclaimed"))).toMatch(/dev unclaimed$/);
});

// a field row's text by its dt, "" when there is none
const row = (html: string, k: string): string =>
  txt(new RegExp(`<dt[^>]*>${k}</dt><dd[^>]*>([\\s\\S]*?)</dd>`).exec(html)?.[1] ?? "");

test("crit3 m7: a stage's pause reason shows only while it is unclaimed (as rk show); another reason stays", () => {
  const setEv = (line: number, reason: string): Ev =>
    ({ line, ts: "2026-11-20T10:05:00+01:00", who: "dev", ev: "set", id: "S-1", f: { note: reason, reason } });
  const paused = [addEv, claimEv(SID), setEv(3, "pause for data"), claimEv("", { line: 4 })];
  const view = (events: Ev[], e: Entry): string =>
    renderToStaticMarkup(<EntryDetail ledger={ledgerOf(events, [e])} id="S-1" />);
  // blind10 6: while unclaimed the reason shows once, in the claim row, not again as `reason`
  const un = view(paused, UN);
  expect(row(un, "claimed")).toMatch(/^unclaimed by aaaaaaaa .*: pause for data$/);
  expect(un).not.toMatch(/<dt[^>]*>reason<\/dt>/);
  expect(txt(un.slice(un.indexOf("<dl"), un.indexOf("</dl>"))).split("pause for data").length).toBe(2);
  // retaken: claimed again, `unclaimed` cleared by the kit; the reason is stale
  const back: Entry = { ...UN, claim: SID, shown: "running", unclaimed: "" };
  expect(view([...paused, claimEv(SID, { line: 5 })], back)).not.toMatch(/<dt[^>]*>reason<\/dt>/);
  // a reason set by anything else (a reopen, then its claim) is no pause reason
  const reopened = [addEv, setEv(2, "more work"), claimEv(SID, { line: 3 })];
  expect(row(view(reopened, { ...back, extra: { reason: "more work" } }), "reason")).toBe("more work");
});

test("D-204 hand check: a superseded entry has a `superseded by` row that opens the successor", () => {
  const old: Entry = { ...base, id: "D-1", type: "decision", title: "old", status: "superseded", extra: { superseded_by: "D-2" } };
  const now: Entry = { ...base, id: "D-2", type: "decision", title: "new", status: "done", extra: { supersedes: "D-1" } };
  const html = renderToStaticMarkup(<EntryDetail ledger={ledgerOf([addEv], [old, now])} id="D-1" />);
  expect(row(html, "superseded by")).toBe("D-2");
  expect(html).toMatch(/<dt[^>]*>superseded by<\/dt><dd[^>]*><a[^>]*href="#\/[^"]*e=D-2"/);
  // up top: before created, after owner
  expect(html.indexOf(">superseded by</dt>")).toBeGreaterThan(html.indexOf(">owner</dt>"));
  expect(html.indexOf(">superseded by</dt>")).toBeLessThan(html.indexOf(">created</dt>"));
  expect(html).not.toContain(">supersedes</dt>");
});

test("D-204 hand check: the successor has a `supersedes` row that opens the old entry", () => {
  const old: Entry = { ...base, id: "D-1", type: "decision", title: "old", status: "superseded", extra: { superseded_by: "D-2" } };
  const now: Entry = { ...base, id: "D-2", type: "decision", title: "new", status: "done", extra: { supersedes: "D-1" } };
  const html = renderToStaticMarkup(<EntryDetail ledger={ledgerOf([addEv], [old, now])} id="D-2" />);
  expect(row(html, "supersedes")).toBe("D-1");
  expect(html).toMatch(/<dt[^>]*>supersedes<\/dt><dd[^>]*><a[^>]*href="#\/[^"]*e=D-1"/);
  expect(html.indexOf(">supersedes</dt>")).toBeLessThan(html.indexOf(">created</dt>"));
  expect(html).not.toContain(">superseded by</dt>");
});

test("D-214: the claim row of an unclaimed stage: `unclaimed by <sid8> <when>: <reason>`", () => {
  const html = renderToStaticMarkup(<EntryDetail ledger={ledgerOf([addEv, claimEv(SID), unEv], [UN])} id="S-1" />);
  const row = /<dt[^>]*>claimed<\/dt><dd[^>]*>([^<]*)</.exec(html)?.[1] ?? "";
  expect(row).toMatch(/^unclaimed by aaaaaaaa 2026-11-\d\d \d\d:05: pause for data$/); // local time
  // a stage never unclaimed (no `unclaimed`, or an older kit) has no claim row
  const plain = renderToStaticMarkup(<EntryDetail ledger={ledgerOf([addEv], [{ ...UN, unclaimed: undefined }])} id="S-1" />);
  expect(plain).not.toMatch(/<dt[^>]*>claimed<\/dt>/);
});

test("DB-112 F3: no `stored:` line for a claimed stage (the claimed row explains running)", () => {
  expect(storedLine(CL, undefined)).toBe("");
  const html = renderToStaticMarkup(<EntryDetail ledger={ledgerOf([addEv, claimEv(SID)])} id="S-1" />);
  expect(txt(html)).not.toContain("stored:");
  // an unclaimed entry whose shown status differs keeps its line
  expect(storedLine({ ...CL, claim: "", shown: "planned" }, undefined)).toBe("stored: open");
});

test("DB-112 r3: the claimed row's value may break anywhere (a 36-character session id)", () => {
  const html = renderToStaticMarkup(<EntryDetail ledger={ledgerOf([addEv, claimEv(SID)])} id="S-1" />);
  const dd = /<dt[^>]*>claimed<\/dt><dd([^>]*)>/.exec(html)?.[1] ?? "";
  expect(dd).toContain("break-all");
});

test("DB-112 F4: the timeline log names the claim's sid8, the stages tab badge reads `running <sid8>`", () => {
  const ids = new Set(["S-1"]);
  const log = renderToStaticMarkup(<Log entries={[CL]} events={[addEv, claimEv(SID)]} ledgerIds={ids} />);
  expect(txt(log)).toContain("claimed by aaaaaaaa");
  expect(txt(log)).not.toMatch(/\bsession\b/);
  const story = renderToStaticMarkup(
    <Storyline
      all={[CL]} entries={[CL]} events={[addEv, claimEv(SID)]} ledgerIds={ids}
      selected={null} onSelect={() => {}} sort="default" desc={false} queue={[]}
    />,
  );
  expect(txt(story)).toContain("running aaaaaaaa");
});

test("DB-108 F2 leftover: the Diff view's texts (note, no diff recorded, not in this checkout, truncated, no changes)", () => {
  const view = (d: Partial<DiffResponse>): string =>
    txt(renderToStaticMarkup(
      <DiffView diff={{ id: "T-1", source: "commits", files: [], missing: [], note: "", ...d }} />,
    ));
  expect(view({ source: "none" })).toBe("no diff recorded");
  expect(view({ source: "none", note: "branch t/x not found" })).toBe("branch t/x not found no diff recorded");
  expect(view({ missing: ["deadbee"] })).toBe("not in this checkout: deadbee");
  expect(view({})).toBe("no file changes to show");
  const block = { commit: "abc1234", header: "diff --git a/a b/a", patch: "diff --git a/a b/a\n+x", truncated: true };
  expect(view({ files: [block] })).toContain("diff --git a/a b/a (truncated)");
  expect(view({ files: [{ ...block, truncated: false }] })).not.toContain("(truncated)");
});

test("DB-108 F8: a failed diff loads again; a changed git trace makes a fresh diff view", () => {
  expect(loadDiff("details", undefined)).toBe(false);
  expect(loadDiff("diff", undefined)).toBe(true);
  expect(loadDiff("diff", "loading")).toBe(false);
  expect(loadDiff("diff", "ready")).toBe(false);
  expect(loadDiff("diff", "error")).toBe(true);
  const t: Entry = { ...base, id: "T-1", type: "task", title: "t", status: "open", commits: ["abc1234"] };
  expect(diffKey(t)).toBe(diffKey({ ...t }));
  expect(diffKey({ ...t, commits: ["abc1234", "def5678"] })).not.toBe(diffKey(t));
  expect(diffKey({ ...t, branch: "t/T-1" })).not.toBe(diffKey(t));
  const f = { path: "a.txt", old: "", status: "M" as const, add: 1, del: 0, commit: "abc1234" };
  expect(diffKey({ ...t, files: [f] })).not.toBe(diffKey(t));
});

test("blind8 v2 1: a changed git trace drops only the stored diff, not the detail pane", () => {
  const ready = { key: "k1", state: "ready" };
  expect(diffNow(ready, "k1")).toBe("ready");
  expect(diffNow(ready, "k2")).toBeUndefined(); // the Diff tab loads afresh
  expect(diffNow(undefined, "k1")).toBeUndefined();
});
