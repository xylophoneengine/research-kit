// The overview's data (GET /api/story, GET /api/thread; ledger/story/ computes every state) and
// the pure parts of its page: which items of the strip show, and in which words (T-522).
import { cutTitles, fetchJson } from "@/lib/ledger";

// `about`: the ids that led the title as written (cutTitles)
export type Ref = { id: string; title: string; about?: string[] };
// what happened since the last visit: `what` = the word to print ("decided", "replaced by D-9",
// "released 0.3.8"; with ", arrived since" when it is dated before the visit but came to this
// computer after it), `shown` = part of the default view
export type Item = Ref & { ts: string; kind: string; what: string; stage: string; shown: boolean };
// an entry in work or coming next; `ts`: its last change, of a finished one when it was finished
export type Step = Ref & { status: string; stage: string; ts: string };
export type Steps = { items: Step[]; total: number }; // in work: the first ones, coming next: all
export type Strip = {
  since: string; known: boolean; // known false: no earlier visit, `since` is seven days ago
  // what whoever stopped last wrote down, empty once a task or a debt has changed after it
  on: Partial<Ref & { stage: string; ts: string }>; next: string;
  // `work`: what runs, else what was finished last. Both are missing from an older rk that still serves the page
  work?: Steps; coming?: Steps;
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
export const fetchStory = (visit: string | null): Promise<Story> =>
  fetchJson<Story>(storyPath(visit)).then(cutTitles);
// one stage's block, for its details pane; runs no git, and no visit is posted or moved
export const fetchStageStory = (sid: string): Promise<Story> =>
  fetchJson<Story>("/api/story?stage=" + encodeURIComponent(sid)).then(cutTitles);
export const fetchThread = (sid: string): Promise<Thread> =>
  fetchJson<Thread>("/api/thread?stage=" + encodeURIComponent(sid)).then(cutTitles);

// the user has the overview open; whether it could be stored is nobody's concern here
export const postVisit = (): Promise<unknown> =>
  fetchJson("/api/visit", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(
    () => null,
  );

// ---- the strip ----------------------------------------------------------------------

// in the order they are read, what matters first: the one of `rk story` (story/overview.py `KINDS`)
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

// ---- chapters -----------------------------------------------------------------------

// The stages newest first, by the day each was opened; the planned ones, which have no story
// yet, apart. The kit sends them as they were written down: that order stays for the same day,
// except that one still open is the newer, and for a stage without a day.
export function chapters(stages: Block[]): { told: Block[]; planned: Block[] } {
  const planned = stages.filter((b) => b.status === "planned");
  const told = stages.filter((b) => b.status !== "planned"); // oldest first
  const dated = told
    .filter((b) => b.from)
    .sort((a, b) => a.from.localeCompare(b.from) || Number(a.open) - Number(b.open));
  let next = 0;
  return { told: told.map((b) => (b.from ? dated[next++] : b)).reverse(), planned };
}

// "since 2026-12-22" while open, "2026-12-12 to 2026-12-22" after; "" without a day
export function window_(b: Block): string {
  if (!b.from) return "";
  if (b.open || !b.to) return `since ${b.from}`;
  return b.to === b.from ? b.from : `${b.from} to ${b.to}`;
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

// ---- the folded stage and the filter ------------------------------------------------

// whether a chapter has anything to show
export const tells = (c: Chapter): boolean =>
  [c.why, c.checked, c.result.length, c.corrections.length, c.turns.length, c.dropped.length].some(Boolean) ||
  facts(c).length > 0;

// a sentence ends where a new one starts after it: "e.g. the" goes on
const sentences = (text: string): string[] => text.split(/(?<=[.!?])\s+(?=[A-Z0-9"'(])/);

// the line under a folded stage: what it brought, else why it was there, else ""
export function gist(c: Chapter): string {
  const text = c.result[0]?.text || (c.why === NOT_RECORDED ? "" : c.why);
  return sentences(text)[0];
}

export const words = (q: string): string[] => q.toLowerCase().split(/\s+/).filter(Boolean);

// what stands against sentence `i` of the result: a folded line that shows it says so too
export function warnings(c: Chapter, i: number): string[] {
  const verdict = c.result[i]?.verdict;
  return [
    ...(verdict && verdict !== "supported" ? [verdict] : []),
    ...(i >= 0 && c.checked === "not checked" ? [c.checked] : []),
    ...(again(c, i) ? ["check again"] : []),
  ];
}

// a sentence cut before the found word: [before it, the word, after it, the number of the
// result's sentence it is from, else -1]
export type Snip = [string, string, string, number];
const LEAD = 40; // letters kept before the word; the end is cut by the page

// an id and title as written, the ids that led it included
const named = (x: Ref): string => [x.id, ...(x.about ?? []), x.title].join(" ");

// The filter on one stage, `ws` in lower case. undefined: not every word is in it; null:
// its head line (id, title) holds them all; else the first word that only its chapter
// holds, in the sentence where it stands.
export function found(b: Block, ws: string[]): Snip | null | undefined {
  const head = named(b).toLowerCase();
  const inner = ws.filter((w) => !head.includes(w));
  if (inner.length === 0) return null;
  const c = b.chapter;
  const why = c.why === NOT_RECORDED ? "" : c.why;
  // each text with the number of the result's sentence it shows, else -1
  const texts: [string, number][] = [
    [why, -1],
    ...c.result.map((r, i): [string, number] => [r.text, i]),
    ...c.corrections.map((x): [string, number] => [x, -1]),
    ...c.turns.map((t): [string, number] => [named(t) + (t.how ? `: ${t.how}` : ""), -1]),
    ...c.dropped.map((d): [string, number] => [named(d), -1]),
    // the ids that stand beside a text once opened: they lead it, so the line says what for
    [c.why_from.length ? `${c.why_from.join(", ")}: ${why}` : "", -1],
    ...c.result.map((r, i): [string, number] => [r.ids.length ? `${r.ids.join(", ")}: ${r.text}` : "", i]),
  ];
  const low = texts.map(([t]) => t.toLowerCase());
  if (!inner.every((w) => low.some((t) => t.includes(w)))) return undefined;
  const word = inner[0];
  const [text, sentence] = texts[low.findIndex((t) => t.includes(word))];
  const s = sentences(text).find((x) => x.toLowerCase().includes(word)) ?? "";
  const i = s.toLowerCase().indexOf(word);
  // from the start of a word, when one starts near enough
  const space = s.lastIndexOf(" ", i - LEAD) + 1;
  const from = i <= LEAD ? 0 : i - space > 2 * LEAD ? i - LEAD : space;
  return [(from ? "\u2026" : "") + s.slice(from, i), s.slice(i, i + word.length), s.slice(i + word.length), sentence];
}
