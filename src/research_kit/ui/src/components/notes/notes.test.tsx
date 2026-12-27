// Viewer notes and inbox (DF-3, arch1-r2 R11, DECISIONS 10): first-paint tests, a static
// render as in view.test.tsx. Not checked here: clicks and the POSTs they send (test_ui.py
// covers the routes); the lead looks at those.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "@/App";
import { EntryPane } from "@/components/pane/EntryPane";
import { NoteFilters } from "@/components/Filters";
import { InboxTab, ItemDetail, NoteDetail, NoteGroupsTab, NotesTab } from "@/components/notes/Notes";
import { inIndex, opened, type World } from "@/lib/fakeServer";
import { noteGroups } from "@/components/notes/Notes";
import { byId, parseLinks } from "@/lib/links";
import { neighbour } from "@/lib/list";
import {
  enterHit,
  groupToggle,
  itemRows,
  itemStatus,
  keptSelection,
  newestFirst,
  noteFacets,
  noteRows,
  notesTarget,
} from "@/lib/notes";
import { formatRoute, parseRoute } from "@/lib/route";
import type { FullEntry, InboxItem, Ledger, Note, NotesData } from "@/lib/types";

const base = {
  note: "", links: [], refs: [], extra: {}, owner: "x", stage: "",
  created: "2026-11-13T09:00:00+01:00", updated: "2026-11-13T09:00:00+01:00",
};
const entry = (id: string, status: string, o: Partial<FullEntry> = {}): FullEntry =>
  ({ ...base, id, type: "task", title: `title ${id}`, status, ...o });
const LEDGER: World = {
  repo: "/r",
  entries: [
    entry("T-1", "open"),
    entry("D-1", "superseded", { type: "decision", extra: { superseded_by: "D-2" } }),
    entry("D-2", "done", { type: "decision" }),
    entry("T-2", "done"),
  ],
  events: [{ ts: "2026-11-13T09:00:00+01:00", who: "lead", ev: "add", id: "T-1", f: {} }],
  types: { task: "T", decision: "D" },
};
const note = (id: string, author: string, text: string, links: string[], created: string): Note =>
  ({ id, text, links, author, created, updated: created, history: [] });
const item = (id: string, status: InboxItem["status"], o: Partial<InboxItem> = {}): InboxItem => ({
  id, type: "debt", title: `item ${id}`, text: `text ${id}`, links: [], status, entry: "",
  created: "2026-11-27T10:00:00+01:00", updated: "2026-11-27T10:00:00+01:00", history: [], ...o,
});
const DATA: NotesData = {
  notes: [
    note("N-1", "sr1", "agent first", ["T-1"], "2026-11-27T09:00:00+01:00"),
    note("N-2", "user", "mine", ["T-1", "D-1"], "2026-11-27T10:00:00+01:00"),
    note("N-3", "user", "elsewhere", ["T-2"], "2026-11-27T11:00:00+01:00"),
    note("N-4", "crit1", "unlinked", [], "2026-11-27T12:00:00+01:00"),
  ],
  inbox: [
    item("I-1", "pending"),
    item("I-2", "migrated", { entry: "T-2" }),
    item("I-3", "dismissed", {
      history: [
        { ts: "2026-11-27T10:00:00+01:00", who: "user", ev: "add", f: {} },
        { ts: "2026-11-27T11:00:00+01:00", who: "lead", ev: "dismiss", f: { note: "dup of I-1", desc: "Same as I-1." } },
      ],
    }),
  ],
};

beforeEach(() => {
  vi.stubGlobal("location", { hash: "" });
  vi.stubGlobal("localStorage", undefined);
});
afterEach(() => {
  vi.unstubAllGlobals();
});

const txt = (s: string): string => s.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
const paneOf = (world: World, id: string, notes: NotesData | null, error: string | null): string => {
  const p = opened(world, id);
  const node = <EntryPane {...p} notes={notes} notesError={error} onNotes={() => {}} />;
  return renderToStaticMarkup(inIndex(p.ledger.entries, node));
};
const detail = (notes: NotesData | null, error: string | null = null, id = "T-1"): string =>
  paneOf(LEDGER, id, notes, error);
// T-193: the notes and inbox tabs as App renders them: rows from noteRows / itemRows of a route
const ENTRIES = byId(LEDGER);
const LISTED = [...ENTRIES.values()];
const walk = { selected: null, onSelect: () => {}, onStep: () => {} };
const notesTab = (hash: string, error: string | null = null): string =>
  renderToStaticMarkup(
    <NotesTab rows={noteRows(DATA.notes, ENTRIES, parseRoute(hash))} total={DATA.notes.length} error={error} {...walk} />,
  );
const inboxTab = (hash: string, error: string | null = null): string =>
  renderToStaticMarkup(
    <InboxTab repo="/r" rows={itemRows(DATA.inbox, parseRoute(hash))} total={DATA.inbox.length} error={error} onNotes={() => {}} {...walk} />,
  );
const rowIds = (html: string): string[] => [...html.matchAll(/<tr[^>]*data-row="([^"]+)"/g)].map((m) => m[1]);
const noteDetail = (id: string): string =>
  renderToStaticMarkup(inIndex(
    LISTED,
    <NoteDetail n={DATA.notes.find((n) => n.id === id) as Note} entries={ENTRIES} onNotes={() => {}} />,
  ));
const itemDetail = (id: string, data = DATA): string =>
  renderToStaticMarkup(inIndex(
    LISTED,
    <ItemDetail it={data.inbox.find((x) => x.id === id) as InboxItem} onNotes={() => {}} />,
  ));
// the markup of each <li data-note="..."> in order: [id, markup]
const noteLis = (html: string): [string, string][] =>
  [...html.matchAll(/<li[^>]*data-note="([^"]+)"[^>]*>([\s\S]*?)<\/li>/g)].map((m) => [m[1], m[2]]);
const buttons = (s: string): string[] => [...s.matchAll(/<button[^>]*>([^<]*)<\/button>/g)].map((m) => m[1].trim());

// DB-190: the notes table hands App the ids as it shows them (a hand sort is a click: DOM test, DB-187)
test("DB-190: NotesTab gives its shown row order to `shown`, for the pane's step after a remove", () => {
  const shown = { current: [] as string[] };
  const rows = noteRows(DATA.notes, ENTRIES, parseRoute("#/notes"));
  const html = renderToStaticMarkup(<NotesTab rows={rows} total={DATA.notes.length} error={null} shown={shown} {...walk} />);
  expect(shown.current).toEqual(rowIds(html));
  expect(shown.current.length).toBe(rows.length);
});

test("R11 (1) detail: a Notes section between the fields and the history", () => {
  const html = detail(DATA);
  const at = html.indexOf(">Notes</h3>");
  expect(at).toBeGreaterThan(html.indexOf("</dl>"));
  expect(at).toBeLessThan(html.indexOf(">history</h3>"));
});

test("R11 (1) detail: live notes linked to the entry, the user's first, then agent notes under their own heading with the author", () => {
  const html = detail(DATA);
  expect(noteLis(html).map(([id]) => id)).toEqual(["N-2", "N-1"]); // N-3 links T-2, N-4 nothing
  const agentHead = html.indexOf(">agent notes</h4>");
  expect(agentHead).toBeGreaterThan(html.indexOf('data-note="N-2"'));
  expect(agentHead).toBeLessThan(html.indexOf('data-note="N-1"'));
  const [, agent] = noteLis(html)[1];
  expect(txt(agent)).toContain("sr1");
  expect(txt(agent)).toContain("agent first");
  // no agent heading when there is no agent note
  const only: NotesData = { ...DATA, notes: DATA.notes.filter((n) => n.author === "user") };
  expect(detail(only)).not.toContain(">agent notes</h4>");
});

test("T-542: a note or item that may mean another entry says so (two entries had its number)", () => {
  const word = "(T-1 or T-2: an older kit did not say which)";
  expect(txt(detail(DATA) + itemDetail("I-1"))).not.toContain("did not say which");
  const maybe = [["T-1", "T-2"]];
  const notes = DATA.notes.map((n) => (n.id === "N-1" ? { ...n, links: ["T-1", "T-2"], maybe } : n));
  const lis = new Map(noteLis(detail({ ...DATA, notes })));
  expect(txt(lis.get("N-1") ?? "")).toContain(word);
  expect(txt(lis.get("N-2") ?? "")).not.toContain(word);
  const inbox = DATA.inbox.map((i) => (i.id === "I-1" ? { ...i, maybe } : i));
  expect(txt(itemDetail("I-1", { ...DATA, inbox }))).toContain(word);
});

test("R11 (1) detail: edit and remove on a user note, remove only on an agent note", () => {
  const lis = new Map(noteLis(detail(DATA)));
  expect(buttons(lis.get("N-2") ?? "")).toEqual(["edit", "remove"]);
  expect(buttons(lis.get("N-1") ?? "")).toEqual(["remove"]);
});

test("R11 (1) detail: an add box whose note links to this entry", () => {
  const html = detail(DATA);
  const form = /<form[^>]*data-add-note="([^"]*)"[^>]*>([\s\S]*?)<\/form>/.exec(html);
  expect(form?.[1]).toBe("T-1");
  expect(form?.[2]).toContain('aria-label="new note on T-1"');
  expect(buttons(form?.[2] ?? "")).toContain("add note");
  // also when nothing is noted yet
  expect(detail({ notes: [], inbox: [] })).toContain('data-add-note="T-1"');
});

test("T-193 tabs: `notes` and `inbox` are the last two tabs, #/notes and #/inbox", () => {
  expect(parseRoute("#/notes").tab).toBe("notes");
  expect(parseRoute("#/inbox").tab).toBe("inbox");
  expect(formatRoute(parseRoute("#/notes?e=T-1"))).toBe("#/notes?e=T-1");
  vi.stubGlobal("window", {});
  vi.stubGlobal("location", { hash: "#/notes" });
  const html = renderToStaticMarkup(<App />);
  const tabs = [...html.matchAll(/<button[^>]*role="tab"[^>]*>([^<]*)<\/button>/g)].map((m) => m[1]);
  expect(tabs).toEqual(["status", "list", "board", "stages", "timeline", "notes", "inbox"]);
});

test("T-193 route: the notes and inbox filters have their own keys and round-trip", () => {
  const h = "#/inbox?author=user,sr1&link=S-1,-&istatus=pending,dismissed&itype=debt&e=I-1";
  const r = parseRoute(h);
  expect([r.author, r.link, r.istatus, r.itype]).toEqual([["user", "sr1"], ["S-1", "-"], ["pending", "dismissed"], ["debt"]]);
  expect(formatRoute(r)).toBe(h);
  expect(parseRoute("#/inbox").istatus).toBeNull();
  expect(formatRoute({ ...r, istatus: [] })).toContain("istatus=all");
  expect(parseRoute("#/inbox?istatus=all").istatus).toEqual([]);
  expect([r.status, r.owner]).toEqual([null, []]); // the ledger filters stay apart
});

test("T-193 inbox tab: add form (type, title, text, links) above a row table: id, type, date, status, title", () => {
  const html = inboxTab("#/inbox?istatus=all");
  const form = /<form[^>]*data-add-item[^>]*>([\s\S]*?)<\/form>/.exec(html);
  expect(form?.index).toBeLessThan(html.indexOf("<table"));
  expect([...(form?.[1] ?? "").matchAll(/<option[^>]*>([^<]*)<\/option>/g)].map((m) => m[1])).toEqual([
    "debt", "task", "deferred", "fetch",
  ]);
  for (const f of ["type", "title", "text", "links"]) expect(form?.[1]).toContain(`aria-label="${f}"`);
  expect([...html.matchAll(/<th[^>]*>([\s\S]*?)<\/th>/g)].map((m) => txt(m[1]))).toEqual(["id", "type", "date", "status", "title"]);
  expect(rowIds(html)).toEqual(["I-1", "I-2", "I-3"]); // pending, migrated, dismissed
  expect(txt(html)).toContain("3 of 3 items");
});

test("T-193 inbox tab: pending by default (all while searching), filters by status and type", () => {
  expect(rowIds(inboxTab("#/inbox"))).toEqual(["I-1"]);
  expect(txt(inboxTab("#/inbox"))).toContain("1 of 3 items");
  expect(itemStatus(parseRoute("#/inbox"))).toEqual(["pending"]);
  expect(itemStatus(parseRoute("#/inbox?q=item"))).toEqual([]);
  expect(rowIds(inboxTab("#/inbox?q=item"))).toEqual(["I-1", "I-2", "I-3"]);
  expect(rowIds(inboxTab("#/inbox?istatus=dismissed"))).toEqual(["I-3"]);
  expect(rowIds(inboxTab("#/inbox?istatus=all&itype=task"))).toEqual([]);
  expect(rowIds(inboxTab("#/inbox?q=i-2&idonly=1"))).toEqual(["I-2"]);
});

test("T-193 inbox detail: the body, the entry an item became, a dismissed item's reason, withdraw only while pending", () => {
  const one = itemDetail("I-1");
  expect(one).toMatch(/data-item="I-1" data-status="pending"/);
  expect(txt(one)).toContain("item I-1");
  expect(txt(one)).toContain("text I-1");
  expect(itemDetail("I-2")).toMatch(/href="#\/[^"]*e=T-2"/); // the entry it became, as a link
  expect(txt(itemDetail("I-3"))).toContain("dup of I-1");
  expect(["I-1", "I-2", "I-3"].map((id) => buttons(itemDetail(id)))).toEqual([["withdraw"], [], []]);
});

test("T-193 notes tab: every live note, unlinked too, newest first: id, author, date, linked, first line", () => {
  const html = notesTab("#/notes");
  expect([...html.matchAll(/<th[^>]*>([\s\S]*?)<\/th>/g)].map((m) => txt(m[1]))).toEqual(["id", "author", "date", "linked", "text"]);
  // DB-125: each column sorts (a header button, as on the list tab); none chosen at first
  expect([...html.matchAll(/<th[^>]*aria-sort="none"[^>]*><button/g)]).toHaveLength(5);
  expect(rowIds(html)).toEqual(["N-4", "N-3", "N-2", "N-1"]);
  expect(newestFirst(DATA.notes).map((n) => n.id)).toEqual(["N-4", "N-3", "N-2", "N-1"]);
  // by the moment, not by the text: 02:10+01:00 is after 02:40+02:00
  const zones = [
    note("N-1", "user", "", [], "2026-10-25T02:40:00+02:00"),
    note("N-2", "user", "", [], "2026-10-25T02:10:00+01:00"),
  ];
  expect(newestFirst(zones).map((n) => n.id)).toEqual(["N-2", "N-1"]);
  const n2 = /<tr[^>]*data-row="N-2"[^>]*>([\s\S]*?)<\/tr>/.exec(html)?.[1] ?? "";
  expect(txt(n2)).toBe("N-2 user 2026-11-27 T-1 D-1 mine");
  expect(txt(html)).toContain("4 of 4 notes");
});

test("T-193 notes tab: filters by author, by a linked entry or its stage, by text", () => {
  const stageOf: Ledger = { ...LEDGER, entries: LEDGER.entries.map((e) => (e.id === "T-2" ? { ...e, stage: "S-1" } : e)) };
  const rows = (hash: string, l: Ledger = LEDGER): string[] =>
    noteRows(DATA.notes, byId(l), parseRoute(hash)).map((n) => n.id);
  expect(rows("#/notes?author=user")).toEqual(["N-3", "N-2"]);
  expect(rows("#/notes?link=T-1")).toEqual(["N-2", "N-1"]);
  expect(rows("#/notes?link=-")).toEqual(["N-4"]); // no link
  expect(rows("#/notes?link=S-1", stageOf)).toEqual(["N-3"]); // a note on an entry of the stage
  expect(rows("#/notes?q=agent")).toEqual(["N-1"]);
  expect(rows("#/notes?q=n-4&idonly=1&exact=1")).toEqual(["N-4"]);
  // DB-125 m14: D-2 supersedes D-1, so a note on D-1 also matches link=D-2 (as grouping counts it)
  expect(noteFacets(DATA.notes, byId(stageOf))).toEqual({
    author: ["crit1", "sr1", "user"], link: ["D-1", "D-2", "S-1", "T-1", "T-2", "-"],
  });
  expect(rows("#/notes?link=D-2")).toEqual(rows("#/notes?link=D-1"));
});

const grouped = (hash: string, notes: Note[] = DATA.notes): string =>
  renderToStaticMarkup(
    <NoteGroupsTab
      notes={noteRows(notes, ENTRIES, parseRoute(hash))}
      entries={ENTRIES}
      types={LEDGER.types}
      onNone={() => {}}
      {...walk}
    />,
  );

test("T-193 group by item: rows are the linked entries in the list tab's order with their note count, then `no item`", () => {
  expect(parseRoute("#/notes?group=item").group).toBe(true);
  expect(formatRoute(parseRoute("#/notes?group=item&e=T-1"))).toBe("#/notes?group=item&e=T-1");
  expect(parseRoute("#/notes").group).toBe(false);
  const html = grouped("#/notes?group=item");
  expect([...html.matchAll(/<th[^>]*>([\s\S]*?)<\/th>/g)].map((m) => txt(m[1]))).toEqual(["id", "type", "status", "title", "notes"]);
  // running/open first, then by type, then id; D-2 holds N-2 `from D-1` (blind10 7)
  expect(rowIds(html)).toEqual(["T-1", "T-2", "D-1", "D-2", "-"]);
  const tr = (id: string): string => txt(new RegExp(`<tr[^>]*data-row="${id}"[^>]*>([\\s\\S]*?)</tr>`).exec(html)?.[1] ?? "");
  expect(tr("T-1")).toBe("T-1 task open title T-1 2"); // N-1 and N-2
  expect(tr("D-1")).toBe("D-1 decision superseded title D-1 1"); // N-2 counts under each of its links
  expect(tr("-")).toBe("- no item 1"); // N-4
  expect(txt(html)).toContain("4 items with 4 notes");
});

test("blind10 7: a group row's count is what the entry's Notes section shows, `from <old id>` notes included", () => {
  const html = grouped("#/notes?group=item");
  const count = (id: string): string =>
    txt(new RegExp(`<tr[^>]*data-row="${id}"[^>]*>([\\s\\S]*?)</tr>`).exec(html)?.[1] ?? "").split(" ").pop() ?? "";
  for (const id of ["T-1", "T-2", "D-1", "D-2"]) {
    expect(count(id)).toBe(String(noteLis(detail(DATA, null, id)).length)); // pane = count
  }
  expect(count("D-2")).toBe("1");
  // a note on both ends of a chain counts once under the successor
  const both: Note[] = [note("N-7", "user", "both", ["D-1", "D-2"], "2026-11-28T09:00:00+01:00")];
  expect(noteGroups(both, ENTRIES, LEDGER.types).rows.map((r) => [r.id, r.n])).toEqual([["D-1", 1], ["D-2", 1]]);
});

test("crit3 m8: a tab switch keeps a ledger id, a note id only on notes, an item id only on inbox", () => {
  expect(keptSelection("list", "T-1", DATA, ENTRIES)).toBe("T-1");
  expect(keptSelection("inbox", "T-1", DATA, ENTRIES)).toBe("T-1");
  expect(keptSelection("list", "N-2", DATA, ENTRIES)).toBeNull();
  expect(keptSelection("inbox", "N-2", DATA, ENTRIES)).toBeNull();
  expect(keptSelection("notes", "N-2", DATA, ENTRIES)).toBe("N-2");
  expect(keptSelection("notes", "I-1", DATA, ENTRIES)).toBeNull();
  expect(keptSelection("inbox", "I-1", DATA, ENTRIES)).toBe("I-1");
  expect(keptSelection("board", null, DATA, ENTRIES)).toBeNull();
});

test("crit3 m9: Enter on the notes and inbox tabs opens an exact note or item id, else an exact ledger id", () => {
  expect(enterHit("notes", "n-2", DATA, LEDGER.entries)).toBe("N-2");
  expect(enterHit("inbox", "I-3", DATA, LEDGER.entries)).toBe("I-3");
  expect(enterHit("notes", "T-1", DATA, LEDGER.entries)).toBe("T-1");
  expect(enterHit("inbox", " d-2 ", DATA, LEDGER.entries)).toBe("D-2");
  expect(enterHit("list", "T-1", DATA, LEDGER.entries)).toBe("T-1");
  expect(enterHit("list", "N-2", DATA, LEDGER.entries)).toBeUndefined(); // a note id is no entry
  expect(enterHit("notes", "T", DATA, LEDGER.entries)).toBeUndefined();
});

test("crit3 m10: a removed note's pane moves to the next row, else the one before, else closes", () => {
  const rows = [{ id: "N-4" }, { id: "N-3" }, { id: "N-2" }];
  expect(neighbour(rows, "N-3")).toBe("N-2");
  expect(neighbour(rows, "N-2")).toBe("N-3");
  expect(neighbour([{ id: "N-1" }], "N-1")).toBeNull();
  expect(neighbour(rows, "N-9")).toBeNull();
});

test("blind10 4: turning grouping on again drops the `(no link)` filter that `no item` set", () => {
  const after = parseRoute("#/notes?link=-,T-1"); // after `no item`, plus a hand-picked link
  expect(groupToggle(after)).toEqual({ group: true, link: ["T-1"] });
  expect(groupToggle(parseRoute("#/notes?group=item&link=-"))).toEqual({ group: false });
  const on = { ...after, ...groupToggle(after) };
  expect(rowIds(grouped(formatRoute(on)))).toEqual(["T-1", "D-1", "D-2"]); // N-1, N-2: no `no item` row
});

test("blind10 5: only the entry a group row asked for opens at its Notes section, not a link followed in the pane", () => {
  expect(notesTarget("T-1", "T-1")).toBe(true); // the group row's entry arrived
  expect(notesTarget("T-1", "S-1")).toBe(false); // a link in the pane went elsewhere
  expect(notesTarget(null, "T-1")).toBe(false); // no group row asked
});

test("T-193 group by item: the author and text filters apply to the notes before grouping; a link not in the ledger is no item", () => {
  expect(rowIds(grouped("#/notes?group=item&author=user"))).toEqual(["T-1", "T-2", "D-1", "D-2"]); // N-2, N-3: no `no item`
  expect(rowIds(grouped("#/notes?group=item&q=agent"))).toEqual(["T-1"]);
  const stray: Note[] = [note("N-9", "user", "gone", ["X-9"], "2026-11-28T09:00:00+01:00")];
  expect(rowIds(grouped("#/notes?group=item", stray))).toEqual(["-"]);
  expect(noteRows(stray, ENTRIES, parseRoute("#/notes?link=-")).map((n) => n.id)).toEqual(["N-9"]); // `no item` opens these
});

test("T-193 group by item: off shows the note rows as before; the toggle sits in the filter bar", () => {
  expect(rowIds(notesTab("#/notes"))).toEqual(["N-4", "N-3", "N-2", "N-1"]);
  const bar = (hash: string): string =>
    renderToStaticMarkup(<NoteFilters notes={DATA} entries={ENTRIES} route={parseRoute(hash)} patch={() => {}} />);
  expect(bar("#/notes")).toMatch(/<button[^>]*aria-pressed="false"[^>]*>group by item<\/button>/);
  expect(bar("#/notes?group=item")).toMatch(/<button[^>]*aria-pressed="true"[^>]*>group by item<\/button>/);
});

test("T-193 notes detail: author and dates as fields, links as id plus shown status (a superseded one with its successor), the full text", () => {
  const html = noteDetail("N-2");
  expect(html).toContain('data-note-detail="N-2"');
  const t = txt(html);
  expect(t).toMatch(/T-1 open/);
  expect(t).toMatch(/D-1 superseded by D-2/);
  expect(t).toContain("mine");
  expect(html).toMatch(/href="#\/[^"]*e=T-1"/); // a link opens the entry
});

test("T-193 notes detail: edit and remove on a user note, remove only on an agent note", () => {
  expect(buttons(noteDetail("N-2"))).toEqual(["edit", "remove"]);
  expect(buttons(noteDetail("N-1"))).toEqual(["remove"]);
});

test("R11: a failed /api/notes shows its error in the Notes section and on the notes and inbox tabs", () => {
  const html = detail(null, "pm/viewer-notes.jsonl:3: not a JSON line");
  const at = html.indexOf(">Notes</h3>");
  const alert = /<p role="alert"[^>]*>([^<]*)/.exec(html.slice(at));
  expect(alert?.[1]).toContain("pm/viewer-notes.jsonl:3: not a JSON line");
  expect(html).toContain(">history</h3>"); // the rest of the detail as today
  expect(txt(html)).toContain("title T-1");
  for (const t of [notesTab("#/notes", "boom"), inboxTab("#/inbox", "boom")]) {
    expect(t.match(/role="alert"/g)?.length).toBe(1);
    expect(txt(t)).toContain("boom");
    expect(t).not.toContain("<table");
  }
  expect(inboxTab("#/inbox", "boom")).toContain("data-add-item"); // the form stays (its draft too)
  // no notes data and no error (not loaded yet): no alert anywhere
  expect(detail(null)).not.toContain('role="alert"');
});

test("D-210 detail: the successor lists the notes of the entries it supersedes, marked `from <id>`", () => {
  const html = detail(DATA, null, "D-2"); // D-1 is superseded by D-2; N-2 links T-1 and D-1
  const lis = noteLis(html);
  expect(lis.map(([id]) => id)).toEqual(["N-2"]);
  expect(txt(lis[0][1])).toContain("from D-1");
  // a chain: D-3 supersedes D-2, which superseded D-1
  const chain: World = {
    ...LEDGER,
    entries: [
      ...LEDGER.entries.filter((e) => e.id !== "D-2"),
      entry("D-2", "superseded", { type: "decision", extra: { superseded_by: "D-3" } }),
      entry("D-3", "done", { type: "decision" }),
    ],
  };
  const three = paneOf(chain, "D-3", DATA, null);
  expect(noteLis(three).map(([id]) => id)).toEqual(["N-2"]);
  expect(txt(noteLis(three)[0][1])).toContain("from D-1");
  // on the entry itself: no `from`
  expect(txt(noteLis(detail(DATA, null, "T-1"))[0][1])).not.toContain("from");
});

test("parseLinks: ids split on spaces and commas, empty parts dropped", () => {
  expect(parseLinks(" T-1, D-2  S-3,,")).toEqual(["T-1", "D-2", "S-3"]);
  expect(parseLinks("")).toEqual([]);
});

test("DB-198: the days in the Notes section, the notes table and the inbox table are the local day, not the writer's (DB-189)", () => {
  // 23:30 at -10:00 is the next day east of it
  const late = "2026-11-13T23:30:00-10:00";
  const d = new Date(late);
  const local = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const nt = note("N-9", "user", "late one", ["T-1"], late);
  const it = item("I-9", "pending", { created: late, updated: late });
  const cell = (html: string, id: string): string =>
    txt(new RegExp(`<tr[^>]*data-row="${id}"[^>]*>([\\s\\S]*?)</tr>`).exec(html)?.[1] ?? "");
  // the pane's Notes section
  expect(txt(noteLis(detail({ notes: [nt], inbox: [] }, null, "T-1"))[0][1])).toContain(local);
  // the notes tab's date cell
  expect(cell(renderToStaticMarkup(<NotesTab rows={[nt]} total={1} error={null} {...walk} />), "N-9")).toContain(local);
  // the inbox tab's date cell
  expect(
    cell(renderToStaticMarkup(<InboxTab repo="/r" rows={[it]} total={1} error={null} onNotes={() => {}} {...walk} />), "I-9"),
  ).toContain(local);
});
