// Viewer minors (T-180): DB-112 claim display, DB-108 F8 diff refetch. First-paint
// tests, a static render as in view.test.tsx.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { DiffView } from "@/components/DiffView";
import { EntryPane } from "@/components/EntryDetail";
import { Storyline } from "@/components/timeline/Storyline";
import { opened } from "@/lib/fakeServer";
import { diffKey, diffNow, loadDiff, storedLine, type DiffResponse, type Ev, type FullEntry } from "@/lib/ledger";

const base = {
  note: "", links: [], refs: [], extra: {}, owner: "lead", stage: "",
  created: "2026-11-20T09:00:00+01:00", updated: "2026-11-20T09:00:00+01:00",
};
const SID = "aaaaaaaa-1111-2222-3333-444444444444";
const CL: FullEntry = { ...base, id: "S-1", type: "stage", title: "01-software-a", status: "open", claim: SID, shown: "running" };
const addEv: Ev = { ts: "2026-11-20T09:00:00+01:00", who: "lead", ev: "add", id: "S-1", f: {} };
const claimEv = (session: string, o: Partial<Ev> = {}): Ev =>
  ({ ts: "2026-11-20T09:02:00+01:00", who: "lead", ev: "claim", id: "S-1", f: { session }, ...o });
// the detail pane of a loaded entry
const pane = (events: Ev[], entries: FullEntry[] = [CL], id = "S-1"): string =>
  renderToStaticMarkup(<EntryPane {...opened({ repo: "/r", entries, events, types: { stage: "S" } }, id)} />);

beforeEach(() => {
  vi.stubGlobal("location", { hash: "" });
  vi.stubGlobal("localStorage", undefined);
});
afterEach(() => {
  vi.unstubAllGlobals();
});

const txt = (s: string): string => s.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
// the rows of the history, the only table of the pane (T-545)
const trs = (html: string): string[] =>
  html.split("<tr").slice(1).map((l) => txt(l.slice(l.indexOf(">") + 1, l.indexOf("</tr>"))));

test("DB-112 F1: a claim history line keeps its kit and sid meta, in the tooltip of its time", () => {
  const ev = claimEv(SID, { kit: "0.2.9", sid: SID });
  const html = pane([addEv, ev]);
  const line = trs(html).find((l) => l.includes("claimed by"));
  expect(line).toMatch(/^2026-11-\d\d \d\d:\d\d lead claimed by aaaaaaaa$/);
  expect(html).toMatch(new RegExp(`<span title="kit=0\\.2\\.9 sid=aaaaaaaa\\nsession ${SID}"[^>]*>2026-11-`));
});

// D-214, D-217: rk stage-unclaim writes a claim with an empty session; the kit sends the old holder as `unclaimed`
const UN: FullEntry = { ...CL, claim: "", shown: "open", unclaimed: SID, extra: { reason: "pause for data" } };
const bareEv: Ev = claimEv("", { ts: "2026-11-20T10:05:00+01:00", who: "dev" });
const unEv: Ev = { ...bareEv, held: SID };

test("D-217: an empty-session claim reads `unclaimed by <sid8 of the old holder>`, never a claim by ''", () => {
  const html = pane([addEv, claimEv(SID), unEv], [UN]);
  const line = trs(html).find((l) => l.includes("unclaimed"));
  expect(line).toMatch(/dev unclaimed by aaaaaaaa$/);
  expect(html).not.toMatch(/claimed by\s*</);
  // no claim before it (a hand-made line): plain `unclaimed`
  const bare = pane([addEv, bareEv], [UN]);
  expect(trs(bare).find((l) => l.includes("unclaimed"))).toMatch(/dev unclaimed$/);
});

// a field row's text by its dt, "" when there is none
const row = (html: string, k: string): string =>
  txt(new RegExp(`<dt[^>]*>${k}</dt><dd[^>]*>([\\s\\S]*?)</dd>`).exec(html)?.[1] ?? "");

test("crit3 m7: a stage's pause reason shows only while it is unclaimed (as rk show); another reason stays", () => {
  const setEv = (reason: string): Ev =>
    ({ ts: "2026-11-20T10:05:00+01:00", who: "dev", ev: "set", id: "S-1", f: { note: reason, reason } });
  const paused = [addEv, claimEv(SID), setEv("pause for data"), claimEv("", { held: SID })];
  const view = (events: Ev[], e: FullEntry): string => pane(events, [e]);
  // blind10 6: while unclaimed the reason shows once, in the claim row, not again as `reason`
  const un = view(paused, UN);
  expect(row(un, "claimed")).toMatch(/^unclaimed by aaaaaaaa .*: pause for data$/);
  expect(un).not.toMatch(/<dt[^>]*>reason<\/dt>/);
  expect(txt(un.slice(un.indexOf("<dl"), un.indexOf("</dl>"))).split("pause for data").length).toBe(2);
  // retaken: claimed again, `unclaimed` cleared by the kit; the reason is stale
  const back: FullEntry = { ...UN, claim: SID, shown: "running", unclaimed: "" };
  expect(view([...paused, claimEv(SID)], back)).not.toMatch(/<dt[^>]*>reason<\/dt>/);
  // a reason set by anything else (a reopen, then its claim) is no pause reason
  const reopened = [addEv, setEv("more work"), claimEv(SID)];
  expect(row(view(reopened, { ...back, extra: { reason: "more work" } }), "reason")).toBe("more work");
});

test("D-204 hand check: a superseded entry has a `superseded by` row that opens the successor", () => {
  const old: FullEntry = { ...base, id: "D-1", type: "decision", title: "old", status: "superseded", extra: { superseded_by: "D-2" } };
  const now: FullEntry = { ...base, id: "D-2", type: "decision", title: "new", status: "done", extra: { supersedes: "D-1" } };
  const html = pane([], [old, now], "D-1");
  expect(row(html, "superseded by")).toBe("D-2");
  expect(html).toMatch(/<dt[^>]*>superseded by<\/dt><dd[^>]*><a[^>]*href="#\/[^"]*e=D-2"/);
  // up top: before created, after owner
  expect(html.indexOf(">superseded by</dt>")).toBeGreaterThan(html.indexOf(">owner</dt>"));
  expect(html.indexOf(">superseded by</dt>")).toBeLessThan(html.indexOf(">created</dt>"));
  expect(html).not.toContain(">supersedes</dt>");
});

test("D-204 hand check: the successor has a `supersedes` row that opens the old entry", () => {
  const old: FullEntry = { ...base, id: "D-1", type: "decision", title: "old", status: "superseded", extra: { superseded_by: "D-2" } };
  const now: FullEntry = { ...base, id: "D-2", type: "decision", title: "new", status: "done", extra: { supersedes: "D-1" } };
  const html = pane([], [old, now], "D-2");
  expect(row(html, "supersedes")).toBe("D-1");
  expect(html).toMatch(/<dt[^>]*>supersedes<\/dt><dd[^>]*><a[^>]*href="#\/[^"]*e=D-1"/);
  expect(html.indexOf(">supersedes</dt>")).toBeLessThan(html.indexOf(">created</dt>"));
  expect(html).not.toContain(">superseded by</dt>");
});

test("D-214: the claim row of an unclaimed stage: `unclaimed by <sid8> <when>: <reason>`", () => {
  const html = pane([addEv, claimEv(SID), unEv], [UN]);
  const row =/<dt[^>]*>claimed<\/dt><dd[^>]*>([^<]*)</.exec(html)?.[1] ?? "";
  const mm = String(new Date("2026-11-20T10:05:00+01:00").getMinutes()).padStart(2, "0"); // :05, :35 in +05:30
  expect(row).toMatch(new RegExp(`^unclaimed by aaaaaaaa 2026-11-\\d\\d \\d\\d:${mm}: pause for data$`)); // local time
  // a stage never unclaimed (no `unclaimed`, or an older kit) has no claim row
  const plain = pane([addEv], [{ ...UN, unclaimed: undefined }]);
  expect(plain).not.toMatch(/<dt[^>]*>claimed<\/dt>/);
});

test("DB-112 F3: no `stored:` line for a claimed stage (the claimed row explains running)", () => {
  expect(storedLine(CL, undefined)).toBe("");
  const html = pane([addEv, claimEv(SID)]);
  expect(txt(html)).not.toContain("stored:");
  // an unclaimed entry whose shown status differs keeps its line
  expect(storedLine({ ...CL, claim: "", shown: "planned" }, undefined)).toBe("stored: open");
});

test("DB-112 r3: the claimed row's value may break anywhere (a 36-character session id)", () => {
  const html = pane([addEv, claimEv(SID)]);
  const dd = /<dt[^>]*>claimed<\/dt><dd([^>]*)>/.exec(html)?.[1] ?? "";
  expect(dd).toContain("break-all");
});

// the log's half of this is in load.test.tsx
test("DB-112 F4: the stages tab badge reads `running <sid8>`", () => {
  const story = renderToStaticMarkup(
    <Storyline
      all={[CL]} entries={[CL]} ledgerIds={new Set(["S-1"])}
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

test("the Diff view: each file's bar says path, line counts and commit once, and stays in view", () => {
  const patch = (path: string, body: string, extra = ""): string =>
    `diff --git a/${path} b/${path}\n${extra}index 1..2 100644\n--- a/${path}\n+++ b/${path}\n${body}`;
  const file = (commit: string, path: string, body: string, extra = ""): DiffResponse["files"][number] => ({
    commit, header: `diff --git a/${path} b/${path}`, patch: patch(path, body, extra), truncated: false,
  });
  const html = renderToStaticMarkup(
    <DiffView diff={{
      id: "T-1", source: "commits", missing: [], note: "",
      files: [
        // the changed text itself looks like a head line: it counts, and names no path
        file("abc1234", "src/a b.py", "@@ -1,2 +1,3 @@\n x\n--- a/old\n+++ b/new\n+two\n"),
        file("def5678", "src/new.py", "@@ -0,0 +1 @@\n+one\n", "new file mode 100644\n"),
        { ...file("def5678", "big.py", "@@ -1 +1 @@\n+one\n"), truncated: true },
      ],
    }} />,
  );
  const files = html.split("<details").slice(1);
  const bars = files.map((f) => txt(/<summary[^>]*>.*?<\/summary>/s.exec(f)?.[0] ?? ""));
  expect(bars).toEqual([
    "src/a b.py +2 -1 abc1234", "src/new.py +1 -0 def5678", "big.py (truncated) def5678", // a cut one: no counts
  ]);
  for (const f of files) expect(f).toMatch(/<summary[^>]*class="[^"]*sticky top-0[^"]*bg-muted/);
  expect(html).not.toMatch(/index 1\.\.2|<span[^>]*>diff --git/); // the bar has said it
  expect(files[1]).toContain("new file mode 100644");
  expect(txt(files[0])).toContain("--- a/old +++ b/new +two");
});

test("the Diff view: a removed file has its old path, one without a path line git's head line", () => {
  const gone = "diff --git a/x.py b/x.py\ndeleted file mode 100644\nindex 1..0\n--- a/x.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-one\n";
  const moved = "diff --git a/x.py b/y.py\nsimilarity index 100%\nrename from x.py\nrename to y.py\n";
  const bar = (patch: string): string => {
    const f = { commit: "", header: patch.split("\n")[0], patch, truncated: false };
    const html = renderToStaticMarkup(<DiffView diff={{ id: "T-1", source: "branch", files: [f], missing: [], note: "" }} />);
    return txt(/<summary[^>]*>.*?<\/summary>/s.exec(html)?.[0] ?? "");
  };
  expect(bar(gone)).toBe("x.py +0 -1");
  expect(bar(moved)).toBe("diff --git a/x.py b/y.py");
  // the server has undone git's quoting: a quote at the end belongs to the name
  expect(bar(gone.replaceAll("x.py", 'x.py"'))).toBe("x.py&quot; +0 -1");
});

test("DB-108 F8: a failed diff loads again; a changed git trace makes a fresh diff view", () => {
  expect(loadDiff("details", undefined)).toBe(false);
  expect(loadDiff("diff", undefined)).toBe(true);
  expect(loadDiff("diff", "loading")).toBe(false);
  expect(loadDiff("diff", "ready")).toBe(false);
  expect(loadDiff("diff", "error")).toBe(true);
  const t: FullEntry = { ...base, id: "T-1", type: "task", title: "t", status: "open", commits: ["abc1234"] };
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

// ---- viewer round T-288 ------------------------------------------------------------

test("B4 + DB-125 m11: a mid-chain entry shows both supersede rows and the whole chain to the entry in force", () => {
  const d = (id: string, extra: Record<string, string>): FullEntry =>
    ({ ...base, id, type: "decision", title: id, status: extra.superseded_by ? "superseded" : "done", extra });
  const es = [d("D-1", { superseded_by: "D-2" }), d("D-2", { supersedes: "D-1", superseded_by: "D-3" }), d("D-3", { supersedes: "D-2" })];
  const html = pane([], es, "D-2");
  expect(row(html, "superseded by")).toBe("D-3");
  expect(row(html, "supersedes")).toBe("D-1");
  expect(html.indexOf(">superseded by</dt>")).toBeLessThan(html.indexOf(">supersedes</dt>"));
  expect(row(html, "chain")).toBe("D-1 → D-2 → D-3 (in force)");
  expect(html.indexOf(">chain</dt>")).toBeLessThan(html.indexOf(">created</dt>"));
  // a single hop: the two rows say it all, no chain row
  const two = pane([], es.slice(1).map((e) => e.id === "D-2" ? { ...e, extra: { superseded_by: "D-3" } } : e), "D-3");
  expect(two).not.toContain(">chain</dt>");
});

test("DB-190: a chain whose last entry was dropped does not say `in force`", () => {
  const d = (id: string, extra: Record<string, string>, status = "superseded"): FullEntry =>
    ({ ...base, id, type: "decision", title: id, status, extra });
  const es = [d("D-1", { superseded_by: "D-2" }), d("D-2", { supersedes: "D-1", superseded_by: "D-3" }), d("D-3", { supersedes: "D-2" }, "dropped")];
  const html = pane([], es, "D-2");
  expect(row(html, "chain")).toBe("D-1 → D-2 → D-3 (dropped)");
});

test("DB-121: an entry gets the same pane tree with or without a git trace (a new trace keeps a Notes draft)", () => {
  const f = { path: "a.txt", old: "", status: "M" as const, add: 1, del: 0, commit: "" };
  const plain: FullEntry = { ...base, id: "T-1", type: "task", title: "t", status: "open" };
  const view = (e: FullEntry): string =>
    renderToStaticMarkup(
      <EntryPane {...opened({ repo: "/r", types: { task: "T" }, events: [], entries: [e] }, "T-1")} onNotes={() => {}} />,
    );
  // the tags from the pane root down to the description, the tab list taken out
  const path = (html: string): string[] =>
    [...html.slice(0, html.indexOf("data-desc"))
      .replace(/<div[^>]*role="tablist"[\s\S]*?<\/div>/, "")
      .matchAll(/<(\/?)([a-z0-9]+)/g)].map((m) => m[1] + m[2]);
  const before = view(plain);
  const after = view({ ...plain, files: [f] });
  expect(before).not.toContain('role="tab"');
  expect(after).toContain('role="tab"');
  expect(path(after)).toEqual(path(before));
});
