// The trace's data (GET /api/trace; story/trace.py `trace`) and the step from its list of nodes to
// the trees that the chart draws (T-546).
import { cutTitles, fetchJson, formatRoute, ID_ONLY, parseRoute, type Entry } from "@/lib/ledger";

// a review of a task; `by` the critic, "" for another owner
export type Check = { id: string; owner: string; status: string; by: string };
export type Brief = {
  id: string; type: string; status: string; owner: string; title: string;
  // a task's only (T-561): who held it, "a, b", the finished reviews of it (newest first, `checks_more`
  // left out), the open and running ones, its --checked text, whether it is a review itself
  built?: string; checks?: Check[]; checks_more?: number; pending?: Check[]; checked?: string;
  review?: boolean; by?: string;
};
export type TraceNode = Brief & {
  depth: number; side: "up" | "down"; // up = it led there, down = it came of it
  label: string; parent: string; date: string; // "BECAUSE OF", ...; parent "" = the file itself
  more: number; // entries under it that are not in the list
  add?: number; del?: number; commit?: string; // what it changed in the file (kind "path")
};
// "hub: 28 links" = not walked through, "node cap" = not in the list (of an entry: on which side)
type Cut = { id: string; why: string; side?: "up" | "down" }[];
export type EntryTrace = {
  root: string; kind: "entry"; nodes: TraceNode[]; cut: Cut;
  head: Brief & { created: string; desc: string; chain: string[]; superseded_by: string; in_force: string };
};
export type PathTrace = {
  root: string; kind: "path"; nodes: TraceNode[]; cut: Cut; head: { named_by: number; traced: number };
};
export type CommitTrace = {
  root: string; kind: "commit"; nodes: TraceNode[]; cut: Cut; entries: EntryTrace[];
  head: { short: string; date: string; subject: string; source: string; why: string };
};
export type TraceData = EntryTrace | PathTrace | CommitTrace;

export const fetchTrace = (root: string): Promise<TraceData> =>
  fetchJson<TraceData>("/api/trace?root=" + encodeURIComponent(root)).then(cutTitles);

// the trace of `id` (an entry or a commit). On the trace tab: its new root, the entry in the
// pane. Anywhere else: the layer over the page (`trace`, `te`); tab, filters and `e` stay.
// Opened from the page the chart stands alone, inside the layer `id` is in the pane too.
export const traceHref = (id: string): string => {
  const r = parseRoute(location.hash);
  const entry = ID_ONLY.test(id); // a commit is none: the pane keeps what it shows
  if (r.tab === "trace" && !r.trace) return formatRoute({ ...r, root: id, e: entry ? id : r.e });
  return formatRoute({ ...r, trace: id, te: r.trace ? (entry ? id : r.te) : null });
};

// `id` selected in the open trace, whose origin stays; `over`: in the layer over the page
export const selectHref = (id: string, over: boolean): string =>
  formatRoute({ ...parseRoute(location.hash), ...(over ? { te: id } : { e: id }) });

// a card, the cards under it (away from the root) and, in words, what is not drawn there
export type Twig = { n: TraceNode; kids: Twig[]; rest: string };

// as `rk trace` prints them
const DOWN_ORDER = ["BUILT BY", "BUILT BY?", "CHECKED BY?", "LINKED", "THEN", "RAISED", "DECIDED AFTER"];
const rank = (n: TraceNode): number => {
  const i = DOWN_ORDER.indexOf(n.label);
  return n.side === "up" ? -1 : i < 0 ? DOWN_ORDER.length : i;
};

// The kit's list is in the order of time (a file's entries: newest first) and every node has
// one parent: a tree on each side of the root. All that names a file led to it.
export function trees(t: EntryTrace | PathTrace): { up: Twig[]; down: Twig[] } {
  const nodes = [...t.nodes].sort((a, b) => rank(a) - rank(b));
  const rest = (n: TraceNode): string => {
    const hub = t.cut.find((c) => c.id === n.id && c.why.startsWith("hub: "));
    return hub ? `${hub.why.slice(5)}: select it, then trace` : n.more > 0 ? `+ ${n.more} more` : "";
  };
  const grow = (of: TraceNode[]): Twig[] =>
    of.map((n) => ({ n, kids: grow(nodes.filter((k) => k.parent === n.id)), rest: rest(n) }));
  const first = nodes.filter((n) => n.depth === 1);
  if (t.kind === "path") return { up: grow(first), down: [] };
  return { up: grow(first.filter((n) => n.side === "up")), down: grow(first.filter((n) => n.side === "down")) };
}

// the entries that the kit's cap of nodes left out, each once
export function notDrawn(t: TraceData): string[] {
  const all = t.kind === "commit" ? t.entries.flatMap((x) => x.cut) : t.cut;
  return [...new Set(all.filter((c) => c.why === "node cap").map((c) => c.id))];
}

// ---- paths to entries outside the chart (D-712), by the rules of story/trace.py ----
const HUB = 12; // an entry with more links is not walked through
const CHECKER = /^(crit|blind)\d*$/; // a critic's name
const UP_LABELS: Record<string, string> = {
  deferred: "BECAUSE OF", debt: "BECAUSE OF", decision: "RULED BY", task: "FOLLOWS",
};
const DOWN_LABELS: Record<string, string> = {
  task: "BUILT BY", debt: "RAISED", deferred: "RAISED", decision: "DECIDED AFTER",
};
const ORDER_LABELS = ["FOLLOWS", "EARLIER", "THEN", "LATER"]; // the order in time: never a guess

// the ids in `fixes` or `then` ("T-1, T-2"); none in "later: ..." and "nothing: ..."
const idsIn = (v: string | boolean | undefined): string[] => {
  const ids = String(v ?? "").split(", ");
  return ids.every((id) => ID_ONLY.test(id)) ? ids : [];
};

// story/trace.py `_carries_out`: the ledger records that `task` repairs this debt or is what
// this decision names, itself or by a debt that it repairs
const carriesOut = (task: Entry, e: Entry): boolean => {
  const debts = idsIn(task.extra.fixes);
  return debts.includes(e.id) || (task.type === "task" && idsIn(e.extra.then).some((id) => id === task.id || debts.includes(id)));
};

// a review is known by the title as written, or by its owner
const isReview = (e: Entry): boolean =>
  e.type === "task" && ((e.written ?? e.title).toLowerCase().startsWith("review") || CHECKER.test(e.owner));

// story/trace.py `_certainty`: how sure a link is that the ledger does not record as work
function certainty(first: Entry, later: Entry): "" | "?" | "LINKED" {
  if (later.type !== "task") return "";
  if (isReview(later)) return "?";
  return first.type === "debt" || first.extra.then ? "LINKED" : "?";
}

// story/trace.py `_label`
function labelFor(older: boolean, parent: Entry, e: Entry): string {
  if (carriesOut(parent, e)) return e.type === "debt" ? "REPAIRS" : (UP_LABELS[e.type] ?? "EARLIER");
  if (carriesOut(e, parent)) return "BUILT BY";
  const sure = older ? certainty(e, parent) : certainty(parent, e);
  if (sure === "LINKED") return sure;
  const word = older ? (UP_LABELS[e.type] ?? "EARLIER")
    : isReview(e) ? "CHECKED BY"
    : e.type === "task" && parent.type === "task" ? "THEN"
    : (DOWN_LABELS[e.type] ?? "LATER");
  return ORDER_LABELS.includes(word) ? word : word + sure;
}

// story/trace.py `_side`: where a neighbour of the root stands
function sideOf(older: boolean, root: Entry, e: Entry): "up" | "down" {
  if (carriesOut(e, root)) return "down";
  return older || carriesOut(root, e) ? "up" : "down";
}

// story/trace.py `_Graph`: the links both ways, without those that only record a supersede, and the
// place of each entry in the ledger (the server sends them in the order of `first_line`)
function graph(entries: Entry[]): { place: (id: string) => number; links: (id: string) => Set<string> } {
  const at = new Map(entries.map((e, i) => [e.id, i]));
  const nbr = new Map(entries.map((e) => [e.id, new Set<string>()]));
  for (const e of entries) {
    for (const to of [...e.links, ...idsIn(e.extra.fixes)]) {
      if (to === e.id || to === e.extra.supersedes || !nbr.has(to)) continue;
      nbr.get(e.id)?.add(to);
      nbr.get(to)?.add(e.id);
    }
  }
  return { place: (id) => at.get(id) ?? -1, links: (id) => nbr.get(id) ?? new Set() };
}

// The shortest way from `root` to `to` on which every step is older, or every step newer: its
// entries without the root, null if there is none. Of several the one partly `drawn` already
export function pathTo(entries: Entry[], root: string, to: string, drawn: Set<string> = new Set()): string[] | null {
  const { place, links } = graph(entries);
  if (root === to || place(root) < 0 || place(to) < 0) return null;
  const up = place(to) < place(root);
  const before = new Map<string, string>(); // an entry -> the step that led to it
  let front = [root];
  while (front.length > 0 && !before.has(to)) {
    const next: string[] = [];
    for (const p of front) {
      if (p !== root && links(p).size > HUB) continue;
      for (const n of links(p)) {
        const onward = up ? place(n) < place(p) && place(n) >= place(to) : place(n) > place(p) && place(n) <= place(to);
        if (!onward || before.has(n)) continue;
        before.set(n, p);
        next.push(n);
      }
    }
    front = next.sort((a, b) => Number(drawn.has(b)) - Number(drawn.has(a)) || place(a) - place(b));
  }
  if (!before.has(to)) return null;
  const path: string[] = [];
  for (let id = to; id !== root; id = before.get(id) ?? root) path.unshift(id);
  return path;
}

// every entry that pathTo finds a way to from `root`
export function reachable(entries: Entry[], root: string): Set<string> {
  const { place, links } = graph(entries);
  const out = new Set<string>();
  for (const way of [-1, 1]) {
    const seen = new Set([root]); // grows while it is walked
    for (const p of seen) {
      if (p !== root && links(p).size > HUB) continue;
      for (const n of links(p)) if ((place(n) - place(p)) * way > 0) seen.add(n);
    }
    for (const id of seen) out.add(id);
  }
  return out;
}

// `t` with the `paths` (from pathTo) drawn: each goes on from its last card that is there
export function extend(t: EntryTrace, entries: Entry[], paths: string[][]): EntryTrace {
  if (paths.length === 0) return t;
  const { place, links } = graph(entries);
  const nodes = new Map(t.nodes.map((n) => [n.id, n]));
  const added = new Set<string>();
  for (const path of paths) {
    // a way with a link taken back (or an entry gone) is not drawn; a hub that only closes it
    // leaves it
    if (!path.every((id, i) => links(path[i - 1] ?? t.root).has(id))) continue;
    const last = path.reduce((l, id, i) => (nodes.has(id) ? i : l), -1);
    for (let i = last + 1; i < path.length; i++) {
      const id = path[i];
      const parent = path[i - 1] ?? t.root;
      const e = entries[place(id)];
      const p = entries[place(parent)];
      const older = place(id) < place(t.root);
      const side = nodes.get(parent)?.side ?? sideOf(older, p, e); // no card: the parent is the root
      // every card that counted it among its "+ n more"
      for (const n of nodes.values()) {
        if (n.more > 0 && n.side === side && links(n.id).has(id) && place(id) < place(n.id) === older) {
          nodes.set(n.id, { ...n, more: n.more - 1 });
        }
      }
      added.add(id);
      nodes.set(id, {
        id, type: e.type, status: e.status, owner: e.owner, title: e.title, side, parent, more: 0,
        depth: (nodes.get(parent)?.depth ?? 0) + 1, label: labelFor(older, p, e), date: e.created.slice(0, 10),
      });
    }
  }
  if (added.size === 0) return t;
  return {
    ...t,
    nodes: [...nodes.values()].sort((a, b) => place(a.id) - place(b.id)),
    cut: t.cut.filter((c) => !added.has(c.id)),
  };
}
