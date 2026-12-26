// what the pane says about an entry's history and files
import type { Entry, Ev, FullEntry } from "@/lib/types";
import { claimText, shortSid, shownStatus, tsDay } from "@/lib/entry";

// D-210: the ids entry `id` supersedes, directly or down a chain, nearest first (the
// kit's `superseded_by` on each old entry); their notes show on `id` too
export function supersededBy(entries: Entry[], id: string): string[] {
  const out: string[] = [];
  for (let i = -1; i < out.length; i++) {
    const cur = i < 0 ? id : out[i];
    for (const e of entries) {
      if (e.extra.superseded_by === cur && e.id !== id && !out.includes(e.id)) out.push(e.id);
    }
  }
  return out;
}

// what the entry's diff is made of: a ledger reload that changes it (a new commit, a
// branch, files) gives a fresh Diff tab (DB-108 F8)
export function diffKey(e: FullEntry): string {
  return JSON.stringify([e.commits ?? [], e.branch ?? "", (e.files ?? []).map((f) => [f.path, f.old, f.commit])]);
}

// the earlier titles of entry `id` from its events (in file order), newest first;
// each with the day it was replaced. A stage-open (planned name -> NN name, `opens`)
// is no rename: not listed.
export function earlierTitles(events: Ev[], id: string): { title: string; until: string }[] {
  const own = events.filter((ev) => ev.id === id);
  const out: { title: string; until: string }[] = [];
  let cur: string | null = null;
  for (const ev of own) {
    const t = ev.f.title;
    if (typeof t !== "string") continue;
    if (cur !== null && t !== cur && !ev.opens) out.push({ title: cur, until: tsDay(ev.ts) || ev.ts.slice(0, 10) });
    cur = t;
  }
  return out.reverse();
}

// the detail pane's `stored:` line: "" unless the stored and the shown status differ;
// the stage is named only when its status is the shown one (it explains the difference)
// a claimed stage gets none: its `claimed` row says why it shows running (DB-112 F3)
export function storedLine(e: Entry, stage: Entry | undefined): string {
  const shown = shownStatus(e);
  if (shown === e.status || e.claim) return "";
  return stage && stage.status === shown
    ? `stored: ${e.status} (stage ${stage.id} is ${shown})`
    : `stored: ${e.status}`;
}

// what an event did to its entry; a change that gives no status is "changed"
export function evText(v: Ev): string {
  if (v.ev === "claim") return claimText(v);
  if (v.ev !== "set") return v.ev === "add" ? "added" : "renumbered";
  return v.did ?? "changed";
}

// the unclaimed stage's claim row (D-214, D-189): the old holder, the unclaim line's ts and the reason;
// undefined unless the kit says the stage is unclaimed (`unclaimed`, cleared by a claim or a status change)
export function unclaimInfo(e: Entry, events: Ev[]): { by: string; ts: string; reason: string } | undefined {
  if (!e.unclaimed || e.claim) return undefined;
  const ts = events.filter((v) => v.id === e.id && v.ev === "claim" && v.f.session === "").pop()?.ts ?? "";
  const reason = typeof e.extra.reason === "string" ? e.extra.reason : "";
  return { by: shortSid(e.unclaimed), ts, reason };
}

// kit, sid and rules of an event as one line ("" when it has none); mirrors reports/views.py `_meta`
export function evMeta(ev: Ev): string {
  const parts: string[] = [];
  if (ev.kit !== undefined) parts.push(`kit=${ev.kit}`);
  if (ev.sid !== undefined) parts.push(`sid=${shortSid(ev.sid)}`);
  if (ev.rules !== undefined) {
    const r = Object.entries(ev.rules).map(([f, s]) => `${f}:${s}`).join(",");
    parts.push(`rules=${r || "none"}`);
  }
  return parts.join(" ");
}
