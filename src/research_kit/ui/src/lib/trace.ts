// The trace's data (GET /api/trace; trace/way.py `trace`) and the step from its list of nodes to
// the trees that the chart draws (T-546).
import { fetchJson } from "@/lib/api";
import { cutTitles, ID_ONLY } from "@/lib/links";
import { formatRoute, parseRoute } from "@/lib/route";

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
  head: Brief & { created: string; desc: string; chain: string[]; superseded_by: string; in_force: string; came?: string; reason?: string };
  // the entries that the chart can grow to, the root too (D-712)
  reach?: string[];
};
export type PathTrace = {
  root: string; kind: "path"; nodes: TraceNode[]; cut: Cut; head: { named_by: number; traced: number };
};
export type CommitTrace = {
  root: string; kind: "commit"; nodes: TraceNode[]; cut: Cut; entries: EntryTrace[];
  head: { short: string; date: string; subject: string; source: string; why: string };
};
export type TraceData = EntryTrace | PathTrace | CommitTrace;

// `ways`: entries outside the chart; the server draws the way to each
export const fetchTrace = (root: string, ways: string[] = []): Promise<TraceData> =>
  fetchJson<TraceData>("/api/trace?root=" + encodeURIComponent(root)
    + (ways.length ? "&with=" + ways.join(",") : "")).then(cutTitles);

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
const DOWN_ORDER = ["BUILT BY", "RESTS ON IT", "BUILT BY?", "CHECKED BY?", "LINKED", "THEN", "RAISED", "DECIDED AFTER"];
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
