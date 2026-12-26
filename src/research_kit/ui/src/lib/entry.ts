// what an entry says of itself: status, session, label, texts, times
import type { Entry, Ev, FullEntry } from "@/lib/types";

export const STATUSES = ["open", "running", "staged", "done", "dropped", "superseded", "shelved", "planned"];

// The status shown for an entry (badge, filter, counts, board, sort): the kit's
// `shown`, which differs from `status` for an open entry in a planned or shelved
// stage; `status` when the kit sends none. Nothing is inherited here.
export function shownStatus(e: Entry): string {
  return e.shown ?? e.status;
}

// A session id as short as rk shows it (core/entry.py `sid_token`, D-497): an opencode id
// (`ses_` and 8 or more letters or digits) gives its last 8 characters, its head is
// the same for every session; any other id gives its first 8.
export function shortSid(sid: string): string {
  return /^ses_[0-9A-Za-z]{8,}$/.test(sid) ? sid.slice(-8) : sid.slice(0, 8);
}

export function shownLabel(e: Entry): string {
  const status = shownStatus(e);
  return e.claim ? `${status} ${shortSid(e.claim)}` : status;
}

// [status, entries shown with it] for each status in STATUSES that has entries
export function statusCounts(es: Entry[]): [string, number][] {
  return STATUSES.map((s): [string, number] => [s, es.filter((e) => shownStatus(e) === s).length]).filter(
    ([, n]) => n > 0,
  );
}

// two timestamps by the moment they name, whatever their zones; none counts as oldest
export const byTime = (a: string, b: string): number =>
  (Date.parse(a) || 0) - (Date.parse(b) || 0);

// Does the typed `term` name the id or label `name`, in either case: the whole of it,
// else its start. The dash may be left out ("t55").
export function namesId(name: string, term: string, whole: boolean): boolean {
  const t = term.trim().toLowerCase();
  const n = t.includes("-") ? name.toLowerCase() : name.toLowerCase().replace("-", "");
  return whole ? n === t : n.startsWith(t);
}

export const namesEntry = (e: Entry, term: string, whole: boolean): boolean =>
  namesId(e.id, term, whole) || namesId(labelOf(e), term, whole);

const pad = (n: number): string => String(n).padStart(2, "0");

// local time "YYYY-MM-DD HH:MM"; a date-only or unparsable value stays as is (the detail panes)
export function fmtTs(ts: string): string {
  if (/^\d{4}-\d{2}-\d{2}$/.test(ts)) return ts;
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// the local day "YYYY-MM-DD" of a timestamp (fmtTs, the detail pane's clock; DB-189: not the
// day of whoever wrote it); "" when `ts` is no timestamp or day
export function tsDay(ts: string): string {
  const d = fmtTs(ts).slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(d) ? d : "";
}

// by text, a number in it by its value; ids so stand by type, then by number: D-9, D-10, DB-1, T-2
export const nat = (a: string, b: string): number => a.localeCompare(b, undefined, { numeric: true });

// a claim line in words (DB-112 F4): `claimed by <sid8>`; an empty session is rk
// stage-unclaim (D-217): `unclaimed by <sid8>` of the session that held the stage before it
export function claimText(v: Ev): string {
  const session = typeof v.f.session === "string" ? v.f.session : "";
  if (session) return `claimed by ${shortSid(session)}`;
  return v.held ? `unclaimed by ${shortSid(v.held)}` : "unclaimed";
}

// an entry's label: the string in extra.legacy_id ("" when it has none)
export function labelOf(e: Entry): string {
  const l = e.extra.legacy_id;
  return typeof l === "string" ? l : "";
}

// what to show of an entry beside its title: the description, written for people; without one
// the note, written by an agent for agents, and the mark that says so; undefined: neither
export function about(e: FullEntry): { text: string; mark: string } | undefined {
  if (e.desc) return { text: e.desc, mark: "" };
  return e.note ? { text: e.note, mark: NOTE_MARK } : undefined;
}

export const NOTE_MARK = "agent note";

function parseTs(ts: string): Date {
  const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ts);
  // a date-only value counts from local midnight (Date() would read it as UTC)
  return d ? new Date(+d[1], +d[2] - 1, +d[3]) : new Date(ts);
}

export function age(e: Entry, now: Date): string {
  const ts = e.status === "running" && e.started ? e.started : e.created;
  const then = parseTs(ts);
  if (Number.isNaN(then.getTime())) return "?";
  const secs = Math.max(Math.floor((now.getTime() - then.getTime()) / 1000), 0);
  if (secs < 3600) return `${Math.floor(secs / 60)}m`;
  if (secs < 86400) return `${Math.floor(secs / 3600)}h`;
  return `${Math.floor(secs / 86400)}d`;
}

export const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;

// The day an entry sits on: extra.date of an imported entry, else the day it
// was created (its local day, DB-189); "" when neither is a YYYY-MM-DD day.
export function entryDay(e: Entry): string {
  const d = e.extra.date;
  for (const s of [typeof d === "string" ? d : "", tsDay(e.created)]) {
    if (DAY_RE.test(s)) return s;
  }
  return "";
}
