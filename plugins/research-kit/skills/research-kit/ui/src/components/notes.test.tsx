// Viewer notes and inbox (DF-3, arch1-r2 R11, DECISIONS 10): first-paint tests, a static
// render as in view.test.tsx. Not checked here: clicks and the POSTs they send (test_ui.py
// covers the routes); the lead looks at those.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "@/App";
import { EntryDetail } from "@/components/EntryDetail";
import { NotesTab } from "@/components/Notes";
import {
  formatRoute,
  newestFirst,
  parseLinks,
  parseRoute,
  type Entry,
  type InboxItem,
  type Ledger,
  type Note,
  type NotesData,
} from "@/lib/ledger";

const base = {
  note: "", links: [], refs: [], started: "", extra: {}, lines: [], owner: "x", stage: "",
  created: "2026-11-13T09:00:00+01:00", updated: "2026-11-13T09:00:00+01:00",
};
const entry = (id: string, status: string, o: Partial<Entry> = {}): Entry =>
  ({ ...base, id, type: "task", title: `title ${id}`, status, ...o });
const LEDGER: Ledger = {
  repo: "/r",
  entries: [
    entry("T-1", "open"),
    entry("D-1", "superseded", { type: "decision", extra: { superseded_by: "D-2" } }),
    entry("D-2", "done", { type: "decision" }),
    entry("T-2", "done"),
  ],
  events: [{ line: 1, ts: "2026-11-13T09:00:00+01:00", who: "lead", ev: "add", id: "T-1", f: {} }],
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
const detail = (notes: NotesData | null, error: string | null = null, id = "T-1"): string =>
  renderToStaticMarkup(
    <EntryDetail ledger={LEDGER} id={id} notes={notes} notesError={error} onNotes={() => {}} />,
  );
const tab = (notes: NotesData | null, error: string | null = null): string =>
  renderToStaticMarkup(<NotesTab ledger={LEDGER} notes={notes} error={error} onNotes={() => {}} />);
// the markup of each <li data-note="..."> in order: [id, markup]
const noteLis = (html: string): [string, string][] =>
  [...html.matchAll(/<li[^>]*data-note="([^"]+)"[^>]*>([\s\S]*?)<\/li>/g)].map((m) => [m[1], m[2]]);
const buttons = (s: string): string[] => [...s.matchAll(/<button[^>]*>([^<]*)<\/button>/g)].map((m) => m[1].trim());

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

test("R11 (2) tab: `notes` is the fifth tab, #/notes", () => {
  expect(parseRoute("#/notes").tab).toBe("notes");
  expect(formatRoute(parseRoute("#/notes?e=T-1"))).toBe("#/notes?e=T-1");
  vi.stubGlobal("window", {});
  vi.stubGlobal("location", { hash: "#/notes" });
  const html = renderToStaticMarkup(<App />);
  const tabs = [...html.matchAll(/<button[^>]*role="tab"[^>]*>([^<]*)<\/button>/g)].map((m) => m[1]);
  expect(tabs).toEqual(["list", "board", "stages", "timeline", "notes"]);
});

test("R11 (2) tab: the Inbox block: add form (type, title, text, links), pending, migrated with its entry, dismissed with its reason", () => {
  const html = tab(DATA);
  const inbox = html.slice(html.indexOf('data-block="inbox"'), html.indexOf('data-block="notes"'));
  expect(inbox).toContain(">Inbox</h2>");
  const form = /<form[^>]*data-add-item[^>]*>([\s\S]*?)<\/form>/.exec(inbox)?.[1] ?? "";
  expect([...form.matchAll(/<option[^>]*>([^<]*)<\/option>/g)].map((m) => m[1])).toEqual([
    "debt", "task", "deferred", "fetch",
  ]);
  for (const f of ["type", "title", "text", "links"]) expect(form).toContain(`aria-label="${f}"`);
  const items = [...inbox.matchAll(/<li[^>]*data-item="([^"]+)"[^>]*data-status="([^"]+)"[^>]*>([\s\S]*?)<\/li>/g)];
  expect(items.map((m) => [m[1], m[2]])).toEqual([["I-1", "pending"], ["I-2", "migrated"], ["I-3", "dismissed"]]);
  expect(txt(items[0][3])).toContain("item I-1");
  expect(items[1][3]).toMatch(/href="#\/[^"]*e=T-2"/); // the entry it became, as a link
  expect(txt(items[2][3])).toContain("dup of I-1");
});

test("R11 (2) tab: the Notes block: every live note, unlinked too, newest first; a link as id plus shown status, a superseded entry with its successor", () => {
  const html = tab(DATA);
  const block = html.slice(html.indexOf('data-block="notes"'));
  expect(block).toContain(">Notes</h2>");
  expect(noteLis(block).map(([id]) => id)).toEqual(["N-4", "N-3", "N-2", "N-1"]);
  const n2 = txt(new Map(noteLis(block)).get("N-2") ?? "");
  expect(n2).toMatch(/T-1 open/);
  expect(n2).toMatch(/D-1 superseded by D-2/);
  expect(newestFirst(DATA.notes).map((n) => n.id)).toEqual(["N-4", "N-3", "N-2", "N-1"]);
});

test("R11: a failed /api/notes shows its error in the Notes section and the notes tab only", () => {
  const html = detail(null, "pm/viewer-notes.jsonl:3: not a JSON line");
  const at = html.indexOf(">Notes</h3>");
  const alert = /<p role="alert"[^>]*>([^<]*)/.exec(html.slice(at));
  expect(alert?.[1]).toContain("pm/viewer-notes.jsonl:3: not a JSON line");
  expect(html).toContain(">history</h3>"); // the rest of the detail as today
  expect(txt(html)).toContain("title T-1");
  const t = tab(null, "boom");
  expect(t.match(/role="alert"/g)?.length).toBe(2); // the Inbox block and the Notes block
  expect(txt(t)).toContain("boom");
  // no notes data and no error (not loaded yet): no alert anywhere
  expect(detail(null)).not.toContain('role="alert"');
});

test("D-210 detail: the successor lists the notes of the entries it supersedes, marked `from <id>`", () => {
  const html = detail(DATA, null, "D-2"); // D-1 is superseded by D-2; N-2 links T-1 and D-1
  const lis = noteLis(html);
  expect(lis.map(([id]) => id)).toEqual(["N-2"]);
  expect(txt(lis[0][1])).toContain("from D-1");
  // a chain: D-3 supersedes D-2, which superseded D-1
  const chain: Ledger = {
    ...LEDGER,
    entries: [
      ...LEDGER.entries.filter((e) => e.id !== "D-2"),
      entry("D-2", "superseded", { type: "decision", extra: { superseded_by: "D-3" } }),
      entry("D-3", "done", { type: "decision" }),
    ],
  };
  const three = renderToStaticMarkup(
    <EntryDetail ledger={chain} id="D-3" notes={DATA} notesError={null} onNotes={() => {}} />,
  );
  expect(noteLis(three).map(([id]) => id)).toEqual(["N-2"]);
  expect(txt(noteLis(three)[0][1])).toContain("from D-1");
  // on the entry itself: no `from`
  expect(txt(noteLis(detail(DATA, null, "T-1"))[0][1])).not.toContain("from");
});

test("D-211 tab: a pending item has a withdraw button, a migrated or dismissed one none", () => {
  const html = tab(DATA);
  const items = [...html.matchAll(/<li[^>]*data-item="([^"]+)"[^>]*>([\s\S]*?)<\/li>/g)];
  expect(items.map((m) => [m[1], buttons(m[2])])).toEqual([
    ["I-1", ["withdraw"]], ["I-2", []], ["I-3", []],
  ]);
});

test("parseLinks: ids split on spaces and commas, empty parts dropped", () => {
  expect(parseLinks(" T-1, D-2  S-3,,")).toEqual(["T-1", "D-2", "S-3"]);
  expect(parseLinks("")).toEqual([]);
});
