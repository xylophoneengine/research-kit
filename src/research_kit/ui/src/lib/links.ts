// ids in texts and titles, and what points where
import { labelOf } from "@/lib/entry";
import { stageCodeOf } from "@/lib/stages";
import type { Entry, Ledger } from "@/lib/types";

export const ID_ONLY = /^[A-Z]{1,3}-[1-9][0-9]*$/;

const ID_TOKEN = /\b[A-Z]{1,3}-[1-9][0-9]*\b/g;

// T-563: a title that starts with another entry's id looks like that entry's. Ids at the start,
// before a colon and a blank among the first 40 characters, move: with the colon right behind
// them they leave for `about` ("DB-268: x" -> "x"); with words between they go behind the words,
// where nothing is lost ("DF-8 dropped: x" -> "dropped (DF-8): x"). Words that begin with a
// bracket, hold no letter or hold an id leave the title whole.
// Only the kit's own prefixes: "UTF-8: x" is no id, and the ids of a type that a project adds
// are left whole.
const PREFIX = "(?:T|D|DF|F|DB|H|S|E)";

const ONE_ID = `${PREFIX}-[0-9]+(?![0-9A-Za-z_-])`;

const LEAD = new RegExp(
  `^${ONE_ID}(?:\\s*\\.\\.\\s*(?:${PREFIX}-)?[0-9]+(?![0-9A-Za-z_-])|(?:\\s*[,/+]\\s*|\\s+and\\s+|\\s+)${ONE_ID})*`,
);

const HOLDS_ID = new RegExp(`\\b${ONE_ID}`);

const MOST_ABOUT = 20;

export function ownTitle(title: string): { title: string; about: string[] } {
  const whole = { title, about: [] };
  const lead = LEAD.exec(title)?.[0];
  const colon = title.search(/:\s/);
  if (!lead || colon < 0 || colon >= 40 || !/^[:\s]/.test(title.slice(lead.length))) return whole;
  const words = title.slice(lead.length, colon).trim();
  const after = title.slice(colon + 1).trim();
  if (!/[\p{L}\p{N}]/u.test(after)) return whole;
  if (words) {
    // an id among the words: the bracket would read as its gloss
    if (/^[([{]/.test(words) || !/\p{L}/u.test(words) || HOLDS_ID.test(words)) return whole;
    return { title: `${words} (${lead})${title.slice(colon)}`, about: [] };
  }
  const about: string[] = [];
  let kind = "", last = 0;
  for (const [, range, prefix = kind, number] of lead.matchAll(/(\.\.\s*)?([A-Z]{1,3}-)?([0-9]+)/g)) {
    const to = Number(number);
    const from = range && prefix === kind && to > last ? last + 1 : to;
    for (let n = from; n <= to && about.length < MOST_ABOUT; n++) about.push(prefix + (n === to ? number : n));
    kind = prefix;
    last = to;
  }
  return { title: after, about: [...new Set(about)] };
}

// every object of a payload that has a title gets its own one; where that differs, `written`
// keeps the title as written and `about` holds the ids that left it. The events stay as
// written: they are the history.
export function cutTitles<T>(v: T): T {
  if (Array.isArray(v)) return v.map(cutTitles) as T;
  if (!v || typeof v !== "object") return v;
  const o: Record<string, unknown> = Object.fromEntries(
    Object.entries(v).map(([k, x]) => [k, k === "events" ? x : cutTitles(x)]),
  );
  if (typeof o.title === "string") {
    const own = ownTitle(o.title);
    if (own.title !== o.title) {
      o.written = o.title;
      o.title = own.title;
      if (own.about.length) o.about = own.about;
    }
  }
  return o as T;
}

// B4: the supersede chain through entry `id`, oldest first, ending with the one in force
// (nothing supersedes it): back along `supersedes`, on along `superseded_by` (rk supersede
// writes one id each). Just [id] outside a chain; a hand-made loop stops at the repeat.
export function supersedeChain(idx: Map<string, Entry>, id: string): string[] {
  const out = [id];
  const walk = (k: "supersedes" | "superseded_by", add: (x: string) => void): void => {
    for (let v = idx.get(id)?.extra[k]; typeof v === "string" && v && !out.includes(v); v = idx.get(v)?.extra[k]) add(v);
  };
  walk("supersedes", (x) => out.unshift(x));
  walk("superseded_by", (x) => out.push(x));
  return out;
}

// DB-190: what the chain row says of its last entry: "in force", except that a dropped
// one is not (it says "dropped"); a last id the ledger does not hold stays "in force"
export function chainEnd(idx: Map<string, Entry>, chain: string[]): string {
  return idx.get(chain[chain.length - 1])?.status === "dropped" ? "dropped" : "in force";
}

// several typed ids: split on spaces and commas
export function parseLinks(s: string): string[] {
  return s.split(/[\s,]+/).filter(Boolean);
}

export function byId(l: Ledger): Map<string, Entry> {
  return new Map(l.entries.map((e) => [e.id, e]));
}

export function backlinks(l: Ledger): Map<string, string[]> {
  const m = new Map<string, string[]>();
  for (const e of l.entries) {
    for (const t of new Set(e.links)) {
      const a = m.get(t);
      if (a) a.push(e.id);
      else m.set(t, [e.id]);
    }
  }
  return m;
}

// `text` is set for a stage code, label or work item: the link shows it, the target is the entry
export type Seg = string | { id: string; text?: string };

// key -> entry id, a key claimed twice is dropped: no guessing
function unique(pairs: Iterable<[string, string]>): Map<string, string> {
  const m = new Map<string, string | null>();
  for (const [k, id] of pairs) m.set(k, m.has(k) ? null : id);
  return new Map([...m].filter((kv): kv is [string, string] => kv[1] !== null));
}

// code -> stage id; a code that two stages claim is dropped
export function stageCodes(entries: Entry[]): Map<string, string> {
  return unique(
    entries.flatMap((e): [string, string][] => {
      const c = e.type === "stage" ? stageCodeOf(e.title) : undefined;
      return c ? [[c, e.id]] : [];
    }),
  );
}

// label -> entry id, for labels held by exactly one entry
export function labelIndex(entries: Entry[]): Map<string, string> {
  return unique(entries.flatMap((e): [string, string][] => (labelOf(e) ? [[labelOf(e), e.id]] : [])));
}

const RICH = /(\b[A-Z]{1,3}-[1-9][0-9]*\b)|(\bW[0-9]+[a-z]?\b)/g;

// a candidate word for a label or stage code: labels may hold / . _ -
const WORD = /[A-Za-z0-9_][A-Za-z0-9_./-]*/g;

const MAX_NAME = 64; // labels and codes longer than this are not looked up

const AFTER_STAGE = /\bstage\s+$/i;

// a name must stand alone: not part of a longer number or word, a date
// (2026-11-13), a time (15:39), a version (1.07b), a path or an id (T-07)
function standalone(t: string, i: number, n: number): boolean {
  const side = (c: string | undefined, beyond: string | undefined): boolean =>
    c === undefined ||
    !(/[\w/\\-]/.test(c) || ((c === "." || c === ":") && beyond !== undefined && /[0-9]/.test(beyond)));
  // ".md" or ".W1" right next to it: part of a file name
  const file = /^\.\w/.test(t.slice(i + n, i + n + 2)) || (t[i - 1] === "." && /\w/.test(t[i - 2] ?? ""));
  return !file && side(t[i - 1], t[i - 2]) && side(t[i + n], t[i + n + 1]);
}

// Splits text into plain strings and links. Without `codes` and `labels`: only
// existing entry ids become {id}. Otherwise, in this order of precedence:
// an id -> {id}; a standalone known label (longest first) -> {id, text: label};
// a bare work item (W6b) -> the entry labelled "<own>/W6b" (`own`: stage code of
// the entry whose text this is), else the one label ending in "/W6b", else text; a
// standalone stage code -> {id: stage id, text: code}, a
// pure-digit code only right after the word "stage".
export function linkify(
  text: string,
  ids: { has(id: string): boolean },
  codes?: Map<string, string>,
  labels?: Map<string, string>,
  own?: string,
): Seg[] {
  const hits: { at: number; end: number; seg: Seg }[] = [];
  const add = (at: number, end: number, seg: Seg): void => void hits.push({ at, end, seg });
  if (!codes && !labels) {
    for (const m of text.matchAll(ID_TOKEN)) {
      if (ids.has(m[0])) add(m.index ?? 0, (m.index ?? 0) + m[0].length, { id: m[0] });
    }
  } else {
    const cd = codes ?? new Map<string, string>();
    const lb = labels ?? new Map<string, string>();
    for (const m of text.matchAll(WORD)) {
      const at = m.index ?? 0;
      for (let n = Math.min(m[0].length, MAX_NAME); n > 0; n--) {
        const sub = m[0].slice(0, n);
        const id = lb.get(sub) ?? cd.get(sub);
        if (!id || ids.has(sub) || !standalone(text, at, n)) continue;
        if (!lb.has(sub)) {
          // a code links only if it has a digit; a pure-digit one only after "stage"
          if (!/[0-9]/.test(sub)) continue;
          if (/^[0-9]+$/.test(sub) && !AFTER_STAGE.test(text.slice(0, at))) continue;
        }
        add(at, at + n, { id, text: sub });
        break;
      }
    }
    for (const m of text.matchAll(RICH)) {
      const at = m.index ?? 0;
      const end = at + m[0].length;
      if (hits.some((h) => at < h.end && h.at < end)) continue;
      if (m[1]) {
        if (ids.has(m[1])) add(at, end, { id: m[1] });
        continue;
      }
      const item = m[2];
      if (!standalone(text, at, item.length)) continue;
      let id = own === undefined ? undefined : lb.get(`${own}/${item}`);
      if (!id) {
        const suf = [...lb].filter(([l]) => l.endsWith(`/${item}`));
        if (suf.length === 1) id = suf[0][1];
      }
      if (id) add(at, end, { id, text: item }); // what no entry holds is plain text
    }
  }
  hits.sort((a, b) => a.at - b.at);
  const out: Seg[] = [];
  let last = 0;
  for (const h of hits) {
    if (h.at > last) out.push(text.slice(last, h.at));
    out.push(h.seg);
    last = h.end;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

// an id of an entry that the ledger does not hold (any more); a commit or a file is no entry
export const lost = (id: string, entries: { has(id: string): boolean }): boolean =>
  ID_ONLY.test(id) && !entries.has(id);
