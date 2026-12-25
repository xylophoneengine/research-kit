// First-paint tests of the viewer's components (T-96): a static render under vitest's
// node environment, no DOM library (design D1, I8). `location`, `window` and
// `localStorage` are stubbed where a component reads them. Not checked here: clicks,
// effects (the reveal), a hand flip of a board column; the lead looks at those.
import type { ComponentProps } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "@/App";
import { Board } from "@/components/Board";
import { EntryTable } from "@/components/EntryTable";
import { Filters } from "@/components/Filters";
import { Card, Storyline } from "@/components/timeline/Storyline";
import { EntryDetail } from "@/components/EntryDetail";
import { Split } from "@/components/Split";
import { paneBelow, parseRoute, type Entry, type Ev, type FileChange, type Ledger, type Tab } from "@/lib/ledger";

const base = {
  note: "", links: [], refs: [], started: "", extra: {},
  lines: [], created: "2026-11-13T09:00:00+01:00", updated: "2026-11-13T09:00:00+01:00",
};
const stage = (id: string, status: string, title: string, o: Partial<Entry> = {}): Entry =>
  ({ ...base, id, type: "stage", title, status, owner: "lead", stage: "", ...o });
const task = (id: string, stg: string, o: Partial<Entry> = {}): Entry =>
  ({ ...base, id, type: "task", title: `task ${id}`, status: "open", owner: "x", stage: stg, ...o });

beforeEach(() => {
  vi.stubGlobal("location", { hash: "" });
  vi.stubGlobal("localStorage", undefined); // reads fail and fall back, as with blocked storage
});
afterEach(() => {
  vi.unstubAllGlobals();
});

const store = (items: Record<string, string>): void =>
  void vi.stubGlobal("localStorage", {
    getItem: (k: string): string | null => items[k] ?? null,
    setItem: (): void => {},
  });
// text of a markup piece: tags dropped, white space squeezed
const txt = (s: string): string => s.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
const openTag = (s: string): string => s.slice(0, s.indexOf(">") + 1);
const attr = (tag: string, name: string): string | undefined =>
  new RegExp(`${name}="([^"]*)"`).exec(tag)?.[1];

const S1 = stage("S-1", "open", "01-software-a");

// ---- Board ----------------------------------------------------------------------

const board = (o: Partial<ComponentProps<typeof Board>> = {}): string =>
  renderToStaticMarkup(
    <Board
      entries={[]}
      all={o.entries ?? []}
      events={[]}
      sort="default"
      desc={false}
      statusFilter={null}
      forecast={undefined}
      planned={0}
      selected={null}
      onSelect={() => {}}
      {...o}
    />,
  );
const colsOf = (html: string): string[] => [...html.matchAll(/data-col="([^"]+)"/g)].map((m) => m[1]);
const chips = (html: string): Record<string, boolean> =>
  Object.fromEntries(
    [...html.matchAll(/<button[^>]*aria-pressed="(true|false)"[^>]*>([^<]*)<\/button>/g)].map((m) => [
      m[2].trim().replace(/ \d+$/, ""),
      m[1] === "true",
    ]),
  );
const chipText = (html: string, col: string): string | undefined =>
  [...html.matchAll(/<button[^>]*aria-pressed="[a-z]+"[^>]*>([^<]*)<\/button>/g)]
    .map((m) => m[1].trim())
    .find((t) => t.startsWith(`${col} `));
const rowsIn = (html: string, col: string): string[] => {
  const at = html.indexOf(`data-col="${col}"`);
  if (at < 0) return [];
  const next = html.indexOf('data-col="', at + 1);
  return [...html.slice(at, next < 0 ? undefined : next).matchAll(/data-row="([^"]+)"/g)].map((m) => m[1]);
};

const OFF = ["planned", "shelved", "dropped", "superseded"];

// R3 (D-108, D-112): the planned column is on by default only when the ledger shows
// something planned, whatever the filters; the other defaults stay
test("board: planned column off when the ledger has nothing planned, on when it has, also when the filters leave the column empty", () => {
  const es = [task("T-1", ""), task("T-2", "", { status: "done" })];
  const none = board({ entries: es, planned: 0 });
  expect(colsOf(none)).toEqual(expect.arrayContaining(["running", "open", "deferred", "staged", "done"]));
  for (const c of OFF) expect(colsOf(none), c).not.toContain(c);
  expect(chips(none)).toMatchObject({ planned: false, shelved: false, dropped: false, superseded: false, open: true });
  // something is planned in the ledger but the filters leave none on the board: the column stands, empty
  const empty = board({ entries: es, planned: 2 });
  expect(colsOf(empty)).toContain("planned");
  expect(rowsIn(empty, "planned")).toEqual([]);
  expect(chipText(empty, "planned")).toBe("planned 0"); // the chip keeps the filtered count
  expect(chips(empty).planned).toBe(true);
  // and with a planned entry on the board
  const one = task("T-5", "", { shown: "planned" });
  const full = board({ entries: [...es, one], planned: 1 });
  expect(rowsIn(full, "planned")).toEqual(["T-5"]);
  expect(chipText(full, "planned")).toBe("planned 1");
  for (const c of ["shelved", "dropped", "superseded"]) expect(colsOf(full), c).not.toContain(c);
});

// R3 (D-108, I3): a column switched by hand stays as switched; the old stored value is
// read once; garbage counts as no choice
test("board: a hand choice is read from storage, the old stored value is migrated", () => {
  const es = [task("T-1", "")];
  store({ "rk-ui-board-cols": '{"open":false,"shelved":true}' });
  const hand = board({ entries: es, planned: 0 });
  expect(colsOf(hand)).toContain("shelved");
  expect(colsOf(hand)).not.toContain("open");
  expect(chips(hand)).toMatchObject({ open: false, shelved: true });
  // the old key (an array of the hidden columns), while the new key is absent: superseded was
  // shown by hand; planned was never touched, so the default holds
  store({ "rk-ui-board-folded": '["shelved","dropped"]' });
  const old = board({ entries: es, planned: 0 });
  expect(colsOf(old)).toContain("superseded");
  for (const c of ["planned", "shelved", "dropped"]) expect(colsOf(old), c).not.toContain(c);
  expect(colsOf(board({ entries: es, planned: 3 }))).toContain("planned");
  // the new key wins over the old one
  store({ "rk-ui-board-cols": '{"open":false}', "rk-ui-board-folded": '["done"]' });
  const both = board({ entries: es, planned: 0 });
  expect(colsOf(both)).not.toContain("open");
  expect(colsOf(both)).toContain("done");
  // not an object of booleans: no choice at all
  store({ "rk-ui-board-cols": "[true]" });
  const junk = board({ entries: es, planned: 0 });
  expect(colsOf(junk)).toContain("open");
  expect(colsOf(junk)).not.toContain("planned");
});

// R8a: the planned and shelved columns keep each stage card first (in no. order) and
// order the entries of a group by the sort: newest update first, reversed by desc;
// another sort arrives applied in `entries` and stays
test("board: planned and shelved columns are grouped and follow the sort inside a group", () => {
  store({ "rk-ui-board-folded": "[]" }); // every column on (planned: the count says so)
  const day = (d: string): string => `2026-11-${d}T09:00:00+01:00`;
  const pl = (id: string, stg: string, d: string): Entry =>
    task(id, stg, { shown: "planned", updated: day(d) });
  const sh = (id: string, stg: string, d: string): Entry =>
    task(id, stg, { shown: "shelved", updated: day(d) });
  const entries = [
    pl("T-9", "S-2", "10"), stage("S-2", "planned", "paper-b"), pl("T-4", "S-3", "11"),
    stage("S-3", "planned", "paper-c"), pl("T-3", "S-2", "12"), pl("T-5", "S-3", "13"),
    sh("T-6", "S-6", "10"), stage("S-6", "shelved", "paper-f"), sh("T-7", "S-6", "12"),
  ];
  const fc = { "S-2": "~03", "S-3": "~02" };
  const show = (o: Partial<ComponentProps<typeof Board>>): string =>
    board({ entries, forecast: fc, planned: 5, ...o });
  const up = show({});
  expect(rowsIn(up, "planned")).toEqual(["S-3", "T-5", "T-4", "S-2", "T-3", "T-9"]);
  expect(rowsIn(up, "shelved")).toEqual(["S-6", "T-7", "T-6"]);
  const down = show({ desc: true });
  expect(rowsIn(down, "planned")).toEqual(["S-3", "T-4", "T-5", "S-2", "T-9", "T-3"]);
  expect(rowsIn(down, "shelved")).toEqual(["S-6", "T-6", "T-7"]);
  // sort=id: visible() delivers the entries in id order; a group keeps that order
  const byId = [...entries].sort((a, b) => a.id.localeCompare(b.id, undefined, { numeric: true }));
  expect(rowsIn(show({ sort: "id", entries: byId }), "planned")).toEqual(["S-3", "T-4", "T-5", "S-2", "T-3", "T-9"]);
});

// T-133 (D-143): each card of a staged entry has the stage chip (the stage id, title as
// tooltip, dashed for a planned stage, none for backlog); cards of a planned or shelved
// stage are dimmed; every card shows "<word> <day>" by its column
test("board: stage chip and dimmed cards, card date (T-133)", () => {
  store({ "rk-ui-board-cols": '{"planned":true,"shelved":true}' });
  const entries = [
    stage("S-1", "open", "01-software-a"), task("T-1", "S-1"), task("T-2", ""),
    stage("S-2", "done", "02-paper-b"), task("T-3", "S-2", { status: "done" }),
    stage("S-3", "planned", "paper-c"), task("T-4", "S-3", { shown: "planned" }),
    stage("S-4", "shelved", "paper-d"), task("T-5", "S-4", { shown: "shelved" }),
  ];
  const events: Ev[] = [
    { line: 1, ts: `2026-02-03T10:00:00+01:00`, who: "lead", ev: "set", id: "T-3", f: { status: "done" } },
  ];
  const html = board({ entries, events, forecast: { "S-3": "~03" }, planned: 2 });
  const card = (id: string): string => html.split("<button").find((b) => b.includes(`data-row="${id}"`)) ?? "";
  const chip = (id: string): string | undefined => attr(card(id), "data-chip");
  const dim = (id: string): boolean => /class="[^"]*opacity-60/.test(card(id));
  expect(["T-1", "T-3", "T-4", "T-5", "T-2"].map(chip)).toEqual(["S-1", "S-2", "S-3", "S-4", undefined]);
  expect(chip("S-3")).toBeUndefined(); // a stage's own card does not name its stage again
  // the chip that links an entry to its stage keeps the short form (D-667)
  expect(/<span data-chip[^>]*>([^<]*)</.exec(card("T-4"))?.[1]).toBe("S-3");
  const tip = (id: string): string | undefined => attr(/<span data-chip[^>]*>/.exec(card(id))?.[0] ?? "", "title");
  expect(["T-1", "T-4"].map(tip)).toEqual(["01-software-a", "paper-c"]); // the stage title
  const dashed = (id: string): boolean => /data-chip[^>]*class="[^"]*border-dashed/.test(card(id));
  expect(["T-4"].map(dashed)).toEqual([true]);
  expect(["T-1", "T-3", "T-5", "S-4"].map(dashed)).toEqual([false, false, false, false]);
  const date = (id: string): string | undefined => attr(card(id), "data-date");
  expect(["T-1", "T-3", "T-4", "T-2"].map(date)).toEqual(["created 2026-11-13", "closed 2026-02-03", "created 2026-11-13", "created 2026-11-13"]);
  expect(date("T-5")).toBe("closed 2026-11-13"); // shown shelved, no event: created
  expect(card("T-1")).toMatch(/data-date="[^"]*" class="[^"]*whitespace-nowrap/); // the date stays whole
  expect(["T-1", "T-2", "T-3", "S-1"].map(dim)).toEqual([false, false, false, false]);
  expect(["T-4", "S-3", "T-5", "S-4"].map(dim)).toEqual([true, true, true, true]);
});

// T-551: one badge says type and number, the id is not written beside it
test("board: a card's badge reads type and number, the full id in its tooltip (T-551)", () => {
  const html = board({
    entries: [
      task("T-35", "", { type: "deferred", status: "open", title: "later" }), task("odd", "", { type: "task" }),
      stage("S-11", "open", "11-software-x"),
    ],
  });
  const card = (id: string): string => html.split("<button").find((b) => b.includes(`data-row="${id}"`)) ?? "";
  const seen = (id: string): string => txt("<button" + card(id).replace(/<span class="sr-only">[^<]*<\/span>/, ""));
  expect(seen("T-35")).toContain("deferred 35");
  expect(seen("T-35")).not.toContain("T-35");
  expect(card("T-35")).toContain('title="T-35"');
  expect(card("T-35")).toContain('<span class="sr-only">T-35 </span>');
  expect(seen("odd")).toContain("task odd"); // not letters-number: whole
  expect(seen("S-11").match(/\bstage\b/g)).toEqual(["stage"]);
  expect(seen("S-11")).toContain("stage 11");
});

// T-124 C3: the stored order sets the columns (chips and board); garbage and a partial
// value fall back to the default for what they lack; the arrows stop at the edges and
// the reset button is off while the order is the default
test("board: column order from storage, arrow buttons, reset (T-124, C3)", () => {
  const es = [task("T-1", "")];
  const dflt = ["running", "open", "staged", "deferred", "done"]; // planned and the folded ones are off
  expect(colsOf(board({ entries: es }))).toEqual(dflt);
  store({ "rk-ui-board-order": '["done","open","nope"]' });
  expect(colsOf(board({ entries: es }))).toEqual(["done", "open", "running", "staged", "deferred"]);
  store({ "rk-ui-board-order": "{not json" });
  expect(colsOf(board({ entries: es }))).toEqual(dflt);
  store({ "rk-ui-board-order": '["done","open"]' });
  const html = board({ entries: es });
  const btn = (label: string): string => new RegExp(`<button[^>]*aria-label="${label}"[^>]*>`).exec(html)?.[0] ?? "";
  const off = (tag: string): boolean => / disabled=""/.test(tag); // the attribute, not the disabled: class
  expect(off(btn("move done column left"))).toBe(true); // first shown
  expect(off(btn("move done column right"))).toBe(false);
  expect(off(btn("move deferred column right"))).toBe(true); // last shown
  expect(off(btn("move open column left"))).toBe(false);
  const reset = (h: string): string => /<button[^>]*>reset order<\/button>/.exec(h)?.[0] ?? "";
  expect(off(reset(html))).toBe(false);
  vi.stubGlobal("localStorage", undefined);
  expect(off(reset(board({ entries: es })))).toBe(true); // no stored order
});

// T-124 DB-90: the detail pane is below the board, at the right of the other tabs; the
// stacked split has a horizontal divider and its own stored size
test("split: board -> pane below, other tabs -> pane right (T-124, DB-90)", () => {
  expect(["list", "board", "stages", "timeline"].map((t) => paneBelow(t as Tab))).toEqual([false, true, false, false]);
  const html = (vertical: boolean, right: string | null): string =>
    renderToStaticMarkup(<Split vertical={vertical} left="L" right={right} />);
  const v = html(true, "R");
  expect(v).toContain('data-split="vertical"');
  expect(v).toContain("flex-col");
  expect(v).toContain('aria-orientation="horizontal"');
  expect(v).toMatch(/style="height:55%"/);
  const h = html(false, "R");
  expect(h).toContain('data-split="horizontal"');
  expect(h).not.toContain("flex-col");
  expect(h).toContain('aria-orientation="vertical"');
  expect(h).toMatch(/style="width:55%"/);
  expect(html(true, null)).not.toContain("separator"); // no entry open: no pane, no divider
  store({ "rk-ui-split-v": "40", "rk-ui-split": "70" });
  expect(html(true, "R")).toMatch(/style="height:40%"/);
  expect(html(false, "R")).toMatch(/style="width:70%"/);
});

// ---- Stage claims (S-6 R10) -----------------------------------------------------
// The kit sends a claimed open stage as `claim` (the full session id) with shown "running";
// the viewer shows `running <sid8>` (shownLabel) and, on a board card, data-claim="<sid8>".

const CL = stage("S-1", "open", "01-software-a", { claim: "aaaaaaaa-session-a", shown: "running" });
const OP = stage("S-2", "open", "02-software-b", { claim: "", shown: "open" }); // unclaimed: the kit sends ""
const claimEv: Ev = {
  line: 3, ts: "2026-11-20T09:02:00+01:00", who: "lead", ev: "claim", id: "S-1",
  f: { session: "aaaaaaaa-session-a" },
};
const addEv: Ev = { line: 1, ts: "2026-11-20T09:00:00+01:00", who: "lead", ev: "add", id: "S-1", f: {} };

test("board: a claimed stage is a running card with its sid8, an unclaimed open stage is unchanged (R10)", () => {
  const html = board({ entries: [CL, OP] });
  expect(rowsIn(html, "running")).toEqual(["S-1"]);
  expect(rowsIn(html, "open")).toEqual(["S-2"]);
  const card = (id: string): string => html.split("<button").find((b) => b.includes(`data-row="${id}"`)) ?? "";
  expect(attr(card("S-1"), "data-claim")).toBe("aaaaaaaa");
  expect(card("S-1")).toContain('title="S-1, claimed by session aaaaaaaa"');
  expect(txt(card("S-1"))).not.toContain("aaaaaaaa"); // not on the card's face
  expect(attr(card("S-2"), "data-claim")).toBeUndefined();
  expect(txt(card("S-2"))).not.toContain("aaaaaaaa");
});

test("list: the status cell of a claimed stage reads `running aaaaaaaa`, an unclaimed one `open` (R10)", () => {
  const html = renderToStaticMarkup(
    <EntryTable entries={[CL, OP]} sort="default" desc={false} onSort={() => {}} selected={null}
      onSelect={() => {}} onStep={() => {}} />,
  );
  const row = (id: string): string => txt(html.split("<tr").find((r) => r.includes(`data-row="${id}"`)) ?? "");
  expect(row("S-1")).toContain("running aaaaaaaa");
  expect(row("S-2")).toContain("open");
  expect(row("S-2")).not.toContain("aaaaaaaa");
});

test("detail: a claimed stage shows `running aaaaaaaa`; its claim event is the history line `claimed by aaaaaaaa` (R10)", () => {
  const ledger: Ledger = { repo: "/r", entries: [CL, OP], events: [addEv, claimEv], types: { stage: "S" } };
  const html = renderToStaticMarkup(<EntryDetail ledger={ledger} id="S-1" />);
  expect(txt(html)).toContain("running aaaaaaaa");
  const trs = html.split("<tr").slice(1).map((l) => txt(l.slice(0, l.indexOf("</tr>")))); // a table since T-545
  const line = trs.find((l) => l.includes("claimed by"));
  expect(line).toMatch(/2026.* lead claimed by aaaaaaaa$/); // time, who, the text; no `session=` pair, no full id
  expect(line).not.toContain("session=");
  expect(line).not.toContain("aaaaaaaa-session-a");
  expect(trs.some((l) => /lead added$/.test(l))).toBe(true); // an event without a field has no button
  const plain: Ledger = { ...ledger, events: [addEv] };
  const open = renderToStaticMarkup(<EntryDetail ledger={plain} id="S-2" />);
  expect(txt(open)).not.toContain("aaaaaaaa");
});

// ---- Claim row in the detail pane (06/W2, R17-R21) ---------------------------------
// A claimed open stage (`claim` set) shows a `claimed` pair in the dl, directly after `owner`:
// `<sid8> (session <full id>, since <ts of the last claim event of that session>)`; V6 is the
// R10 detail case above, unchanged. No case pins an hour or a day: the time form is read off the
// `created` row of a stub entry (fmtTs is local time, no TZ is fixed).

// the label/value pairs of the detail pane's first dl, in order
const dlRows = (html: string): [string, string][] =>
  [...html.matchAll(/<dt[^>]*>(.*?)<\/dt><dd[^>]*>(.*?)<\/dd>/g)].map((m) => [txt(m[1]), txt(m[2])]);
const detailRows = (entries: Entry[], events: Ev[], id: string): [string, string][] =>
  dlRows(renderToStaticMarkup(<EntryDetail ledger={{ repo: "/r", entries, events, types: { stage: "S" } }} id={id} />));
// a timestamp in the form of the `created` row
const asCreated = (ts: string): string =>
  detailRows([stage("S-9", "open", "09-x", { created: ts })], [], "S-9").find(([k]) => k === "created")?.[1] ?? "";
const claimAt = (id: string, session: string, ts: string, line: number): Ev =>
  ({ line, ts, who: "lead", ev: "claim", id, f: { session } });

test("V1 detail: a claimed open stage shows `claimed <sid8> (session <id>, since <ts>)` right after owner", () => {
  const ts = "2026-11-27T14:07:00+01:00";
  const s = stage("S-1", "open", "01-software-a", { claim: "aaaaaaaa-1111", shown: "running", created: ts });
  const rows = detailRows([s], [addEv, claimAt("S-1", "aaaaaaaa-1111", ts, 2)], "S-1");
  const i = rows.findIndex(([k]) => k === "owner");
  expect(i).toBeGreaterThanOrEqual(0);
  expect(rows[i + 1]).toEqual(["claimed", `aaaaaaaa (session aaaaaaaa-1111, since ${asCreated(ts)})`]);
  expect(rows[i + 2][0]).toBe("stage");
});

test("V2 detail: no `claimed` row for an open stage with claim \"\" nor for an entry without a claim", () => {
  const open = stage("S-2", "open", "02-software-b", { claim: "", shown: "open" });
  const t = task("T-1", "S-2");
  const ev = [claimAt("S-2", "aaaaaaaa-1111", "2026-11-20T09:02:00+01:00", 2)];
  expect(detailRows([open, t], ev, "S-2").map(([k]) => k)).not.toContain("claimed");
  expect(detailRows([open, t], ev, "T-1").map(([k]) => k)).not.toContain("claimed");
});

test("V3 detail: after a takeover the row names the last claim's session and its time", () => {
  const t1 = "2026-11-20T09:02:00+01:00";
  const t2 = "2026-11-25T11:30:00+01:00"; // days later: the date differs in every time zone
  const s = stage("S-1", "open", "01-software-a", { claim: "bbbbbbbb-2222", shown: "running" });
  const ev = [addEv, claimAt("S-1", "aaaaaaaa-1111", t1, 2), claimAt("S-1", "bbbbbbbb-2222", t2, 3)];
  const row = detailRows([s], ev, "S-1").find(([k]) => k === "claimed")?.[1];
  expect(row).toBe(`bbbbbbbb (session bbbbbbbb-2222, since ${asCreated(t2)})`);
  expect(row).not.toContain(asCreated(t1));
  expect(row).not.toContain("aaaaaaaa");
});

test("V4 detail: a closed stage keeps its claim history line but shows no `claimed` row", () => {
  const s = stage("S-1", "done", "01-software-a", { claim: "" });
  const ev = [addEv, claimAt("S-1", "aaaaaaaa-1111", "2026-11-20T09:02:00+01:00", 2)];
  const html = renderToStaticMarkup(
    <EntryDetail ledger={{ repo: "/r", entries: [s], events: ev, types: { stage: "S" } }} id="S-1" />,
  );
  expect(dlRows(html).map(([k]) => k)).not.toContain("claimed");
  expect(txt(html)).toContain("claimed by aaaaaaaa");
});

test("V5 detail: a claim without a claim event of that session reads `<sid8> (session <id>)`, no since", () => {
  const s = stage("S-1", "open", "01-software-a", { claim: "aaaaaaaa-1111", shown: "running" });
  const other = claimAt("S-1", "cccccccc-3333", "2026-11-20T09:02:00+01:00", 2); // another session's
  for (const ev of [[addEv], [addEv, other]]) {
    const row = detailRows([s], ev, "S-1").find(([k]) => k === "claimed")?.[1];
    expect(row).toBe("aaaaaaaa (session aaaaaaaa-1111)");
  }
});

// ---- Filters --------------------------------------------------------------------

// R6: a facet set to all reads (all); a list reads its count
test("filters: a facet set to all reads (all)", () => {
  const ledger: Ledger = {
    repo: "/r", events: [], types: { task: "T", stage: "S", decision: "D" },
    entries: [S1, task("T-1", "S-1"), task("T-2", "", { owner: "user" })],
  };
  const route = parseRoute("#/board?status=*&owner=*&type=task,stage");
  const html = renderToStaticMarkup(<Filters ledger={ledger} route={route} patch={() => {}} />);
  const buttons = [...html.matchAll(/<button[^>]*aria-haspopup="menu"[^>]*>([\s\S]*?)<\/button>/g)].map((m) => txt(m[1]));
  expect(buttons).toEqual(["status (all)", "type (2)", "stage", "owner (all)"]);
});

// ---- Stages -------------------------------------------------------------------

// R4: a planned stage has the hollow dot (a solid border on the background fill, not
// the dashed dot of the unstaged group), the planned badge, its queue place and no dates
test("stages: a planned stage has the hollow dot, the badge and its queue place", () => {
  // (T-105, R18) S-4 was updated long after its close: its span ends at the close event
  const late = { created: "2026-11-02T09:00:00+01:00", updated: "2026-11-20T09:00:00+01:00" };
  const events: Ev[] = [
    { line: 1, ts: late.created, who: "lead", ev: "add", id: "S-4", f: { title: "02-paper-d", status: "open" } },
    { line: 2, ts: "2026-11-09T09:00:00+01:00", who: "lead", ev: "set", id: "S-4", f: { status: "done" } },
  ];
  const all = [
    stage("S-1", "open", "01-software-a"), task("T-1", "S-1"),
    stage("S-2", "planned", "paper-b"), stage("S-3", "planned", "paper-c"),
    stage("S-4", "done", "02-paper-d", late), stage("S-5", "planned", "paper-e"),
    task("T-9", ""),
  ];
  const props = {
    all, entries: all, events, ledgerIds: new Set(all.map((e) => e.id)),
    onSelect: () => {}, sort: "default" as const, desc: false, queue: ["S-3", "S-2"],
    forecast: { "S-3": "~03", "S-2": "~04" }, // S-5 lacks one: no number, last of the stages
  };
  const render = (selected: string | null): string =>
    renderToStaticMarkup(<Storyline {...props} selected={selected} />);
  const blocks = (html: string): string[] => html.split(/(?=<[^<>]*data-dot=")/).slice(1);
  const dotOf = (b: string): string | undefined => attr(openTag(b), "data-dot");
  const html = render(null);
  const bs = blocks(html);
  // B3: plan order (01, 02, ~03, ~04, no number), not id order
  expect(bs.map(dotOf)).toEqual(["live", "closed", "planned", "planned", "planned", "unstaged"]);
  const hollow = openTag(bs[3]);
  expect(hollow).toContain("bg-background");
  expect(hollow).toMatch(/\bborder\b/);
  expect(hollow).not.toContain("dashed");
  expect(openTag(bs[5])).toContain("dashed"); // the unstaged dot stays dashed
  expect(txt(bs[3])).toContain("planned"); // the badge
  expect(txt(bs[3])).toContain("queue 2 of 2"); // S-2
  expect(txt(bs[2])).toContain("queue 1 of 2"); // S-3
  for (const i of [2, 3, 4]) {
    expect(txt(bs[i]), String(i)).not.toMatch(/\d{4}-\d\d-\d\d|no date|now/); // no date span
  }
  expect(txt(bs[4])).not.toContain("queue"); // S-5 is not in plan.queue: no span text
  expect(txt(bs[0])).toContain("2026-11-13 to now");
  expect(txt(bs[1])).toContain("2026-11-02 to 2026-11-09");
  // the selected block keeps the selection dot
  expect(blocks(render("S-2")).map(dotOf)).toEqual(["live", "closed", "planned", "selected", "planned", "unstaged"]);
});

// T-331 (DB-219): an entry with `extra.milestone` is a release (`rk set ID --milestone
// NAME`): its stage block says `release NAME` with the entry's day, and its card carries
// the name and stands out; a stage marked itself says it too. Blocks without a marker
// and cards without one are as before.
test("stages: a milestone entry is marked as a release in its block and on its card", () => {
  const rel = (id: string, name: string): Entry =>
    ({ ...base, id, type: "decision", title: "release go", status: "done", owner: "user",
       stage: "S-1", extra: { milestone: name, date: "2026-12-12" } });
  const all = [
    stage("S-1", "open", "01-software-a"), rel("D-1", "0.3.0"), task("T-1", "S-1"),
    stage("S-2", "done", "02-software-b", { extra: { milestone: "0.2.9" } }), task("T-2", "S-2"),
    stage("S-3", "open", "03-software-c"), task("T-3", "S-3"),
  ];
  const ids = new Set(all.map((e) => e.id));
  const html = renderToStaticMarkup(
    <Storyline all={all} entries={all} events={[]} ledgerIds={ids} selected={null}
      onSelect={() => {}} sort="default" desc={false} queue={undefined} />,
  );
  const bs = html.split(/(?=<[^<>]*data-dot=")/).slice(1);
  expect(txt(bs[0])).toContain("release 0.3.0 · 2026-12-12");
  expect(txt(bs[1])).toContain("release 0.2.9");
  expect(txt(bs[2])).not.toContain("release");
  const card = (e: Entry): string =>
    renderToStaticMarkup(<Card e={e} on={false} ledgerIds={ids} onSelect={() => {}} />);
  const marked = card(all[1]);
  expect(attr(openTag(marked), "data-release")).toBe("0.3.0");
  expect(txt(marked)).toContain("release 0.3.0");
  expect(txt(marked)).toContain("done"); // T-332 (DB-221 F4): the chip sits next to the label
  expect(openTag(marked)).toContain("amber");
  const plain = card(all[2]);
  expect(openTag(plain)).not.toContain("data-release");
  expect(openTag(plain)).not.toContain("amber");
  expect(txt(plain)).not.toContain("release");
});

// T-332 (DB-221 F3): the chip day is that of story/data.py: the entry's own `date`, else the day of
// its last status event up to the mark (not the day it was added, not the day of the
// mark). A task added day 1, done day 2, marked day 3 -> day 2; a `date` wins; a status
// set after the mark does not move it.
test("stages: the release chip day is the last status event up to the mark", () => {
  const ev = (line: number, day: string, f: Record<string, unknown>, id = "T-7"): Ev =>
    ({ line, ts: `2026-01-0${day}T12:00:00Z`, who: "lead", ev: line === 1 ? "add" : "set", id, f });
  const marked = (id: string, extra: Record<string, string>): Entry =>
    task(id, "S-1", { status: "done", created: "2026-01-01T12:00:00Z", extra });
  const all = [
    stage("S-1", "open", "01-software-a"),
    marked("T-7", { milestone: "1.0" }),
    stage("S-2", "open", "02-software-b"),
    { ...marked("T-8", { milestone: "2.0", date: "2026-01-09" }), stage: "S-2" },
  ];
  const events: Ev[] = [
    ev(1, "1", { title: "x", status: "open" }),
    ev(2, "2", { status: "done" }),
    ev(3, "3", { milestone: "1.0" }),
    ev(4, "4", { status: "done" }, "T-7"), // after the mark: not the release day
    { ...ev(5, "2", { status: "done" }, "T-8") },
    { ...ev(6, "3", { milestone: "2.0" }, "T-8") },
  ];
  const html = renderToStaticMarkup(
    <Storyline all={all} entries={all} events={events} ledgerIds={new Set(all.map((e) => e.id))}
      selected={null} onSelect={() => {}} sort="default" desc={false} queue={undefined} />,
  );
  const bs = html.split(/(?=<[^<>]*data-dot=")/).slice(1);
  expect(txt(bs[0])).toContain("release 1.0 · 2026-01-02");
  expect(txt(bs[1])).toContain("release 2.0 · 2026-01-09");
});

// T-105 R18 (guard): the last-updated date is not in the stages span, it is in the
// stage detail
test("detail: a stage shows its updated line", () => {
  const s = stage("S-4", "done", "02-paper-d", { updated: "2026-11-20" });
  const ledger: Ledger = { repo: "/r", entries: [s], events: [], types: { stage: "S" } };
  const html = renderToStaticMarkup(<EntryDetail ledger={ledger} id="S-4" />);
  expect(html).toMatch(/<dt[^>]*>updated<\/dt><dd[^>]*>2026-11-20<\/dd>/);
});

// T-126 D4: desc on top, the agent note folded below it, then the Files list
test("detail: desc, folded agent note, files like a diff stat (T-126, D4)", () => {
  const fc = (path: string, status: "A" | "M" | "D" | "R", add: number, del: number, o: Partial<FileChange> = {}): FileChange =>
    ({ path, old: "", status, add, del, commit: "", ...o });
  const t = task("T-7", "", {
    desc: "Board cards show their stage.\nSecond line, see T-8.",
    note: "agent trace here",
    files: [
      fc("a/New.tsx", "A", 10, 0), fc("a/Board.tsx", "M", 42, 7, { commit: "5b11ed3" }),
      fc("a/Old.tsx", "D", 0, 9), fc("a/Moved.tsx", "R", 1, 1, { old: "a/Was.tsx" }),
      fc("a/logo.png", "M", -1, -1),
    ],
    branch: "t/T-7", commits: ["5b11ed3"],
  });
  const ledger: Ledger = { repo: "/r", entries: [t, task("T-8", "")], events: [], types: { task: "T" } };
  const render = (id: string, onFile?: (p: string) => void): string =>
    renderToStaticMarkup(<EntryDetail ledger={ledger} id={id} onFile={onFile} />);
  const html = render("T-7", () => {});
  // order: description, agent note (a closed <details>), Files
  const at = ["data-desc", "<details", "agent note", "Files"].map((s) => html.indexOf(s));
  expect(at.every((i) => i > 0)).toBe(true);
  expect([...at].sort((a, b) => a - b)).toEqual(at);
  expect(html).not.toMatch(/<details[^>]*\sopen/);
  // plain text, line breaks kept (pre-wrap), an id in it is a link
  expect(html).toMatch(/<p data-desc="true" class="[^"]*whitespace-pre-wrap[^"]*"><span>Board cards show their stage\.\nSecond line, see <\/span><a /);
  // each file: coloured status letter, path (old -> new for R), counts, short commit
  const li = (p: string, h: string = html): string => {
    const x = h.split("<tr").find((y) => y.includes(`data-file="${p}"`));
    return x === undefined ? "" : "<tr" + x.split("</tr>")[0] + "</tr>";
  };
  const letter = (p: string): string => li(p).match(/data-status="(.)" class="([^"]*)"/)?.slice(1).join("|") ?? "";
  expect(letter("a/New.tsx")).toMatch(/^A\|.*text-green-600/);
  expect(letter("a/Board.tsx")).toMatch(/^M\|.*text-amber-600/);
  expect(letter("a/Old.tsx")).toMatch(/^D\|.*text-red-600/);
  expect(letter("a/Moved.tsx")).toMatch(/^R\|.*text-blue-600/);
  expect(txt(li("a/Board.tsx"))).toBe("M a/Board.tsx +42 -7 5b11ed3 entries");
  expect(txt(li("a/Moved.tsx"))).toContain("a/Was.tsx -&gt; a/Moved.tsx"); // markup text, > escaped
  expect(txt(li("a/logo.png"))).toContain("binary");
  expect(txt("<dl" + html.split("<dl")[1].split("</dl>")[0])).toContain("commit 5b11ed3 branch t/T-7"); // head data (T-563)
  // without the callback there is no entries button
  expect(txt(li("a/New.tsx", render("T-7")))).not.toContain("entries");
  // no desc, no files (an old ledger): the placeholder, no Files section
  const old = render("T-8");
  expect(old).toMatch(/data-desc[^>]*>no description</);
  expect(old).not.toContain("Files");
});

// CX1 (T-141): the Files section shows for commits or a branch alone
test("detail: commits without files show the commits and 'no files recorded' (CX1)", () => {
  const ledger: Ledger = {
    repo: "/r", types: { task: "T" }, events: [],
    entries: [task("T-9", "", { commits: ["abc1234"] }), task("T-10", ""), task("T-11", "", { branch: "cx/x" })],
  };
  const render = (id: string): string => renderToStaticMarkup(<EntryDetail ledger={ledger} id={id} />);
  const html = render("T-9");
  expect(html).toContain("Files");
  expect(html).toContain("abc1234");
  expect(html).toContain("no files recorded");
  // a branch alone (DB-107 F4): the Files section with the branch and no files
  const branch = render("T-11");
  expect(branch).toContain("Files");
  expect(branch).toContain("cx/x");
  expect(branch).toContain("no files recorded");
  // none of files, commits, branch: no Files section
  const bare = render("T-10");
  expect(bare).not.toContain("Files");
  expect(bare).not.toContain("no files recorded");
});

// CX3 (T-143, D-159): the detail has the tabs Details and Diff; Diff only for an
// entry with files, commits or a branch (first paint: the diff fetch is not run)
test("detail: Diff tab only for an entry with files, commits or a branch (CX3)", () => {
  const f: FileChange = { path: "a.txt", old: "", status: "M", add: 1, del: 0, commit: "" };
  const ledger: Ledger = {
    repo: "/r", types: { task: "T" }, events: [],
    entries: [
      task("T-11", "", { commits: ["abc1234"] }), task("T-12", "", { files: [f] }),
      task("T-13", "", { branch: "t/T-13" }), task("T-14", ""),
    ],
  };
  // the text of each tab trigger (a button with role="tab")
  const tabs = (id: string): string[] =>
    [...renderToStaticMarkup(<EntryDetail ledger={ledger} id={id} />)
      .matchAll(/<button[^>]*\brole="tab"[^>]*>([\s\S]*?)<\/button>/g)].map((m) => txt(m[1]));
  expect(tabs("T-11")).toEqual(["Details", "Diff"]);
  expect(tabs("T-12")).toContain("Diff");
  expect(tabs("T-13")).toContain("Diff");
  expect(tabs("T-14")).not.toContain("Diff");
  expect(tabs("T-14")).toEqual([]); // no tab list at all, not a lone Details tab (DB-108 F2)
});

// ---- Header ---------------------------------------------------------------------

// T-559: the "id" and "exact" buttons moved into the panel "More filters" (advanced.test);
// the header field's placeholder still says which mode is on
test("header: no mode buttons, the placeholder says the mode", () => {
  vi.stubGlobal("window", {});
  const app = (hash: string): string => {
    vi.stubGlobal("location", { hash });
    return renderToStaticMarkup(<App />);
  };
  const prefix = app("#/list?q=T-1&idonly=1");
  const whole = app("#/list?q=T-1&idonly=1&exact=1");
  expect(prefix).not.toContain(">exact</button>");
  expect(prefix).not.toContain(">id</button>");
  // the search box placeholder follows id mode (DB-107 F1)
  expect(app("#/list")).toContain('placeholder="search id, title, desc, note..."');
  expect(prefix).toContain('placeholder="id or label prefixes"');
  expect(whole).toContain('placeholder="whole ids and labels"');
});

test("a work-item label is a new search: the exact fields are emptied (T-563)", () => {
  const fields = "commit=abc&file=a.py&linked=T-1&from=2026-12-01&to=2026-12-22";
  vi.stubGlobal("location", { hash: `#/board?owner=x&q=old&${fields}&e=T-1` });
  const ledger: Ledger = { repo: "/r", types: { task: "T" }, events: [], entries: [task("T-1", "", { note: "see W6b" })] };
  const html = renderToStaticMarkup(<EntryDetail ledger={ledger} id="T-1" />);
  expect(/<a href="([^"]*)" title="search for W6b"/.exec(html)?.[1]).toBe("#/list?owner=x&amp;q=W6b&amp;e=T-1");
});

// T-563: the commit and the branch stand with the head data, a title's leading ids above it
test("detail: commit and branch in the head data, more than six folded (T-563)", () => {
  const hashes = [1, 2, 3, 4, 5, 6, 7].map((n) => `${n}bcdef0123456`);
  const ledger: Ledger = {
    repo: "/r", types: { task: "T" }, events: [],
    entries: [
      task("T-1", "", { branch: "t/T-1" }),
      task("T-2", "", { commits: [hashes[0]] }),
      task("T-3", "", { commits: hashes }),
    ],
  };
  const render = (id: string): string => renderToStaticMarkup(<EntryDetail ledger={ledger} id={id} />);
  const head = (id: string): string => render(id).split("<dl")[1].split("</dl>")[0];
  expect(head("T-1")).not.toContain(">commit<");
  expect(txt("<dl" + head("T-1"))).toContain("stage - branch t/T-1 created");
  expect(txt("<dl" + head("T-2"))).toContain("stage - commit 1bcdef0 created");
  expect(head("T-2")).toContain('href="#/overview?trace=1bcdef0123456"');
  expect(head("T-3")).toContain("6bcdef0");
  expect(head("T-3")).not.toContain("7bcdef0");
  expect(txt("<dl" + head("T-3"))).toContain("show 1 more");
  expect(render("T-1").split("Files")[1]).not.toContain("t/T-1"); // the line under Files is gone
});

test("detail: the ids that led the title stand above it; an id inside it looks like the title (T-563)", () => {
  const ledger: Ledger = {
    repo: "/r", types: { task: "T" }, events: [],
    entries: [task("T-1", "", { title: "build T-2 too", about: ["T-2", "T-3"], note: "see T-2" }), task("T-2", "")],
  };
  const html = renderToStaticMarkup(<EntryDetail ledger={ledger} id="T-1" />);
  expect(txt(html.split("<h2")[0])).toContain("about T-2 , T-3 unknown");
  const title = html.split("<h2")[1].split("</h2>")[0];
  expect(title).toMatch(/<a [^>]*class="[^"]*\bunderline\b/);
  expect(title).not.toContain("font-mono");
  expect(html.split("<details")[1]).toContain("font-mono whitespace-nowrap"); // other texts keep it
  expect(renderToStaticMarkup(<EntryDetail ledger={ledger} id="T-2" />)).not.toContain(">about ");
});
