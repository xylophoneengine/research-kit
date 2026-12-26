// which entries stand under which stage, and in what order
import type { Entry } from "@/lib/types";
import { DAY_RE, entryDay, tsDay } from "@/lib/entry";
import { num, sortBy } from "@/lib/list";
import { orderStages } from "@/lib/stages";
import type { SortKey } from "@/lib/route";

// the release an entry marks (`rk set ID --milestone NAME`): extra.milestone, "" when none
export function milestoneOf(e: Entry): string {
  const m = e.extra.milestone;
  return typeof m === "string" ? m : "";
}

// The day of a release as trace/data.py `release` gives it: the entry's own `date`, else the
// day it was finished before it was marked; entryDay without either
export function releaseDay(e: Entry): string {
  const d = e.extra.date;
  if (typeof d === "string" && DAY_RE.test(d)) return d;
  return tsDay(e.released_at ?? "") || entryDay(e);
}

const CLOSED = new Set(["done", "dropped", "superseded", "shelved"]);

function push<T>(m: Map<string, T[]>, k: string, v: T): void {
  const l = m.get(k);
  if (l) l.push(v);
  else m.set(k, [v]);
}

export type Group = {
  key: string; // stage id, "" for the unstaged group
  stage: Entry | null;
  items: Entry[]; // by entryDay, then id number
  first: string; // earliest day of the stage and its items, "" when none
  last: string; // latest day; a closed stage counts its own update day too
  live: boolean; // the stage is not closed
};

// One group per stage in plan order (orderStages, lowest number first, as the board;
// B3), then "unstaged" (stage "" and not a stage) when it has entries. `all` supplies
// the stages, `entries` (filtered) the items; a stage is listed when it is in `entries`
// or has an item there. `forecast`: the kit's plan.forecast (a planned stage's number).
export function stageGroups(all: Entry[], entries: Entry[], forecast?: Record<string, string>): Group[] {
  const items = new Map<string, Entry[]>();
  for (const e of entries) {
    if (e.type !== "stage") push(items, e.stage, e);
  }
  const shown = new Set(entries.filter((e) => e.type === "stage").map((e) => e.id));
  const make = (key: string, stage: Entry | null): Group => {
    const its = [...(items.get(key) ?? [])].sort(
      (a, b) =>
        (entryDay(a) || "~").localeCompare(entryDay(b) || "~") || num(a.id) - num(b.id),
    );
    const live = stage !== null && !CLOSED.has(stage.status) && stage.status !== "planned";
    const days = [...its, ...(stage ? [stage] : [])].map(entryDay);
    if (stage && !live && tsDay(stage.updated)) days.push(tsDay(stage.updated));
    const real = days.filter(Boolean).sort();
    return { key, stage, items: its, first: real[0] ?? "", last: real[real.length - 1] ?? "", live };
  };
  const listed = all.filter((e) => e.type === "stage" && (shown.has(e.id) || items.has(e.id)));
  const stages = orderStages(listed, forecast, 1).map((s) => make(s.id, s));
  return items.has("") ? [...stages, make("", null)] : stages;
}

// The span text of a stage block (R18): opened to closed. A planned stage has no dates:
// `queue <k> of <n>` (its 1-based place in the kit's `queue`), "" when the queue lacks it.
// Opened: the day a planned stage was opened (`opened_at`), else its own day (entryDay).
// To: `now` while live; else the day it got its status (`status_at`: done, shelved,
// dropped, ...), else the group's last day. The last update is not in it (the detail pane
// has it). An imported stage that nothing closed since: the start alone (DB-77 L1/F1). The
// unstaged group: the days of its entries.
// "no date" without a start day.
export function stageSpan(g: Group, queue: string[] | undefined): string {
  const st = g.stage;
  if (st?.status === "planned") {
    const k = queue?.indexOf(st.id) ?? -1;
    return queue && k >= 0 ? `queue ${k + 1} of ${queue.length}` : "";
  }
  if (!st) return g.first ? `${g.first} to ${g.last}` : "no date";
  const start = tsDay(st.opened_at ?? "") || entryDay(st);
  if (!start) return "no date";
  if (g.live) return `${start} to now`;
  const closed = tsDay(st.status_at ?? "");
  if (st.extra.imported === true && !closed) return start; // no close known (g.last holds the import day)
  return `${start} to ${closed || g.last || start}`;
}

// What a stage block's reveal reaches: the stage itself, or one card and its place
// (`idx`) among the items of its type.
export type Reveal = { card: false } | { card: true; type: string; idx: number };

// null: the selection is not in this block (`holds` false) or there is none. The stage
// itself when the selection is the stage or a card the filters hide.
export function revealTarget(items: Entry[], selected: string | null, holds: boolean): Reveal | null {
  if (!holds || selected === null) return null;
  const e = items.find((x) => x.id === selected);
  if (!e) return { card: false };
  const idx = items.filter((x) => x.type === e.type).findIndex((x) => x.id === selected);
  return { card: true, type: e.type, idx };
}

// the route sort inside every group (the stage path keeps its order); `default`
// ascending keeps the groups' own chronological order, `default` descending reverses it
export function sortGroups(gs: Group[], key: SortKey, desc: boolean): Group[] {
  return gs.map((g) => ({ ...g, items: sortBy(g.items, key, desc) }));
}

export const TYPE_ORDER = ["task", "decision", "deferred", "debt", "fetch", "handoff"];

// entries split by type: builtin types in TYPE_ORDER, declared ones after by name
export function byType(items: Entry[]): { type: string; items: Entry[] }[] {
  const m = new Map<string, Entry[]>();
  for (const e of items) push(m, e.type, e);
  const rank = (t: string): number => {
    const i = TYPE_ORDER.indexOf(t);
    return i < 0 ? TYPE_ORDER.length : i;
  };
  return [...m]
    .map(([type, its]) => ({ type, items: its }))
    .sort((a, b) => rank(a.type) - rank(b.type) || a.type.localeCompare(b.type));
}
