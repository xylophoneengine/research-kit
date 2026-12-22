// The overview's data (GET /api/story, GET /api/thread; story.py computes every state) and
// the pure parts of its page: which items of the strip show, and in which words (T-522).
import { fetchJson, fmtTs, shortDate } from "@/lib/ledger";

export type Ref = { id: string; title: string };
// what happened since the last visit: `what` = the word to print ("decided", "replaced by D-9",
// "released 0.3.8"; with ", arrived since" when it is dated before the visit but came to this
// computer after it), `shown` = part of the default view
export type Item = Ref & { ts: string; kind: string; what: string; stage: string; shown: boolean };
export type Strip = {
  since: string; known: boolean; // known false: no earlier visit, `since` is seven days ago
  on: Partial<Ref & { stage: string; ts: string }>; next: string; // what whoever stopped last wrote down
  items: Item[]; items_total: number; // cut to what matters, oldest first; all before the cut
  counts: Record<string, number>; // by kind, before the cut
  needs: (Ref & { stage: string; why: string })[];
  put_off: number; // the user's open deferred entries: not in `needs`
};
export type Chapter = {
  why: string; why_by: string; why_from: string[];
  result: { text: string; ids: string[]; verdict: string }[];
  checked: string; // "yes", "not checked", "not recorded then" or ""
  unchecked: string; // the reason a stage was closed without a checked result
  again: string[]; // sentences whose record changed since the check: `1. <sentence> (<what changed>)`
  turns: (Ref & { how: string })[]; turns_picked: boolean;
  dropped: Ref[]; open: number; to_do: number;
  proof: [number, number]; unrecorded: number; // [checked, finished] tasks; finished before rk asked
  finished: Record<string, number>; // finished entries beside the tasks, by type
  corrections: string[];
};
export type Block = Ref & {
  status: string; open: boolean; from: string; to: string; releases: string[]; chapter: Chapter;
};
export type Story = { strip: Strip; stages: Block[]; unstaged: { entries: number } };

// mark: "" on the base branch or the task's own, "not on <base>", or "not in git now": then
// git knows no date of it either
export type Commit = { short: string; date: string; subject: string; mark: string };
export type Work = Ref & {
  status: string; by: string; commits: Commit[]; files: number; proof: string; via: string;
};
export type Row = {
  decision: Partial<Ref & { type: string; by: string; stage: string }>; // {} = work without a reason
  because: string; then: string; state: string; work: Work[]; gaps: string[];
};
export type Thread = {
  stage: string; origin: (Ref & { by: string })[]; rows: Row[]; silent: Ref[]; commits: Commit[];
  why: string; // the reason no commit was judged, "" when they were
  rest: (Ref & { type: string })[]; // finished entries that stand in no row
};

// ---- the server ---------------------------------------------------------------------

// `visit`: the one the page was loaded with, so that a live update keeps the strip's start
// ("" = no earlier one was known); null: the page was just opened, the server's stored one counts
export const storyPath = (visit: string | null): string =>
  "/api/story" + (visit === null ? "" : `?visit=${encodeURIComponent(visit)}`);
export const fetchStory = (visit: string | null): Promise<Story> => fetchJson<Story>(storyPath(visit));
export const fetchThread = (sid: string): Promise<Thread> =>
  fetchJson<Thread>("/api/thread?stage=" + encodeURIComponent(sid));

// the user has the overview open; whether it could be stored is nobody's concern here
export const postVisit = (): Promise<unknown> =>
  fetchJson("/api/visit", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(
    () => null,
  );

// ---- the strip ----------------------------------------------------------------------

// in the order they are read, what matters first: the one of `rk story` (story.py, _KINDS)
export const KINDS = ["release", "stage", "decision", "event", "dropped", "done", "other"] as const;
export type Kind = (typeof KINDS)[number];
export const KIND_WORD: Record<Kind, string> = {
  decision: "decisions", done: "finished work", dropped: "dropped work", stage: "stages", release: "releases",
  event: "events", other: "the rest",
};
// The switches set by hand: true = every item of that kind, false = none. A kind without one
// follows `shown`, the kit's default: all but `other`, and events only when pinned.
export type Choice = Partial<Record<Kind, boolean>>;
export const kindOn = (c: Choice, k: Kind): boolean => c[k] ?? (k !== "event" && k !== "other");
export const flip = (c: Choice, k: Kind): Choice => ({ ...c, [k]: !kindOn(c, k) });

const isShown = (c: Choice, x: Item): boolean => c[x.kind as Kind] ?? x.shown;

// kind by kind, the newest first in each. A release is an entry that is there twice, as
// itself and as the release: it shows once
export function shownItems(items: Item[], c: Choice): Item[] {
  const on = items.filter((x) => isShown(c, x)).reverse();
  const released = new Set(on.filter((x) => x.kind === "release").map((x) => x.id));
  return KINDS.flatMap((k) => on.filter((x) => x.kind === k && (k === "release" || !released.has(x.id))));
}

// a switch's number: "37", or "1 of 9" while the list holds or shows fewer than happened
export function kindCount(s: Strip, c: Choice, k: Kind): string {
  const on = s.items.filter((x) => x.kind === k && isShown(c, x)).length;
  const all = s.counts[k] ?? 0;
  return on === all ? `${on}` : `${on} of ${all}`;
}

// "21 Dec, 18:40", with the year when it is not that of `now`; a day alone stays a day
export function when(ts: string, now: Date): string {
  const t = fmtTs(ts);
  if (!/^\d{4}-\d{2}-\d{2}/.test(t)) return t;
  return shortDate(t.slice(0, 10), now) + (t.length > 10 ? `, ${t.slice(11)}` : "");
}

// ---- chapters -----------------------------------------------------------------------

// the stages newest first (the kit sends them oldest first); the planned ones, which have
// no story yet, apart
export function chapters(stages: Block[]): { told: Block[]; planned: Block[] } {
  const planned = stages.filter((b) => b.status === "planned");
  return { told: stages.filter((b) => b.status !== "planned").reverse(), planned };
}

// "since 22 Dec" while open, "12 Dec – 22 Dec" after; "" without a day
export function window_(b: Block, now: Date): string {
  if (!b.from) return "";
  const from = shortDate(b.from, now);
  if (b.open || !b.to) return `since ${from}`;
  return b.to === b.from ? from : `${from} – ${shortDate(b.to, now)}`;
}

// the kit lists a stage's releases newest first
export const releaseSpan = (r: string[]): string =>
  r.length === 0 ? "" : `released ${r.length > 1 ? `${r[r.length - 1]} to ` : ""}${r[0]}`;

export const count = (n: number, word: string): string => `${n} ${word}${n === 1 ? "" : "s"}`;

// "4 tasks, 25 debts and 1 deferred entry", of {type: number}, in this order
const WORK = ["task", "debt", "deferred"];
export function kinds(n: Record<string, number>): string {
  const place = (type: string): number => (WORK.includes(type) ? WORK.indexOf(type) : WORK.length);
  const out = Object.entries(n)
    .filter(([, k]) => k > 0)
    .sort(([a], [b]) => place(a) - place(b))
    .map(([type, k]) =>
      type === "task" || type === "debt" ? count(k, type) : `${k} ${type} ${k === 1 ? "entry" : "entries"}`,
    );
  return [out.slice(0, -1).join(", "), ...out.slice(-1)].filter(Boolean).join(" and ");
}

// what of a chapter is finished and how much of it was checked, in the words of `rk story`
function work(c: Chapter): string {
  const [checked, done] = c.proof;
  const none = done === c.unrecorded; // every task is from before rk asked
  const old = c.unrecorded ? `, ${c.unrecorded} without a record` : "";
  const all = kinds({ task: done, ...c.finished });
  if (Object.keys(c.finished).length > 0) {
    if (!done) return `${all} finished`;
    const proof = none
      ? `no check recorded for the task${done === 1 ? "" : "s"}`
      : `${checked} of ${count(done, "task")} checked${old}`;
    return `${all} finished, ${proof}`;
  }
  if (!done) return "";
  return none ? `${all} finished, no check recorded` : `${checked} of ${count(done, "finished task")} checked${old}`;
}

// what is left and what is finished; nothing for a number that is 0
export function facts(c: Chapter): string[] {
  const out: string[] = [];
  if (c.open) out.push(`${c.open} open`);
  if (c.to_do) out.push(`${count(c.to_do, "decision")} to carry out`);
  return [...out, work(c)].filter(Boolean);
}

export const NOT_RECORDED = "not recorded then"; // the kit's word for what an older rk did not ask

// what a thread's lines leave out because rk did not ask for it then, in one line; "" for nothing
export function unrecorded(rows: Row[]): string {
  const n = (f: (r: Row) => boolean): number => rows.filter(f).length;
  const reasons = n((r) => r.because === NOT_RECORDED);
  const followed = n((r) => r.state === NOT_RECORDED);
  const checks = rows.flatMap((r) => r.work).filter((w) => w.proof === NOT_RECORDED).length;
  const parts = [
    reasons && `the reason of ${count(reasons, "decision")}`,
    followed && `what followed from ${count(followed, "decision")}`,
    checks && `the check of ${count(checks, "finished task")}`,
  ].filter(Boolean);
  return parts.length ? `${NOT_RECORDED}: ${parts.join(", ")}` : "";
}

const WHY_MARK: Record<string, string> = { agent: "written by the agent", afterwards: "written afterwards" };
const RESULT_MARK: Record<string, string> = { yes: "checked", "not checked": "not checked" };
export function marks(c: Chapter): { why: string[]; result: string[] } {
  const one = (m: string | undefined): string[] => (m ? [m] : []);
  return { why: one(WHY_MARK[c.why_by]), result: one(RESULT_MARK[c.checked]) };
}

// what changed behind sentence `i` of the result since it was checked, "" for nothing: the
// kit's line is `<number>. <sentence> (<what changed>)`
export function again(c: Chapter, i: number): string {
  const line = c.again.find((l) => l.startsWith(`${i + 1}. `));
  if (!line) return "";
  const rest = line.slice(`${i + 1}. `.length);
  const text = `${c.result[i]?.text ?? ""} (`;
  return rest.startsWith(text) && rest.endsWith(")") ? rest.slice(text.length, -1) : rest;
}

export const byWho = (by: string): string => (!by ? "" : by === "user" ? "by the user" : `by agent ${by}`);
