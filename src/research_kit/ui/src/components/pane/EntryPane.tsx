import { Commits, FileLine, Item, Val } from "@/components/shared/Value";
import { useCallback, useContext, useEffect, useMemo, useState } from "react";
import { MORE, Rows } from "@/components/shared/Rows";
import { count } from "@/lib/utils";
import type { Ev, FullEntry, Ledger, NotesData } from "@/lib/types";
import {
  diffKey,
  earlierTitles,
  evMeta,
  evText,
  storedLine,
  supersededBy,
  unclaimInfo,
} from "@/components/pane/words";
import { age, fmtTs, nat, NOTE_MARK, shortSid, shownLabel, shownStatus } from "@/lib/entry";
import { DiffView } from "@/components/pane/DiffView";
import { LoadError } from "@/components/shared/LoadError";
import { fetchDiff } from "@/lib/api";
import { useFetched } from "@/useLedger";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SearchIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { StageChapter } from "@/components/shared/Chapter";
import { AgainSign, StatusBadge } from "@/components/shared/StatusBadge";
import { AboutText, EntryIndex, IdLink, InOverlay, Linked } from "@/components/shared/IdLink";
import { EntryNotes } from "@/components/shared/EntryNotes";
import { TypeBadge } from "@/components/shared/TypeBadge";
import { backlinks, chainEnd, supersedeChain } from "@/lib/links";
import { parseRoute } from "@/lib/route";
import { stageCodeOf } from "@/lib/stages";
import { traceHref } from "@/lib/trace";

const FIELDS = 4; // an event with more fields folds them

// a string with words in it, not an id or a list of ids: the ids in it are no links here
const isProse = (v: unknown): boolean => typeof v === "string" && /[^,\s]\s+\S/.test(v);

// what an event wrote, a field a line; an `add` repeats the entry that stands above it: folded
function Fields({ ev, own }: { ev: Ev; own?: string }) {
  const [open, setOpen] = useState(false);
  const fields = Object.entries(ev.f);
  const folds = fields.length > 0 && (ev.ev === "add" || fields.length > FIELDS);
  return (
    <div className="min-w-0">
      {folds && (
        <button type="button" aria-expanded={open} className={MORE} onClick={() => setOpen(!open)}>
          {open ? "hide" : "show"} {count(fields.length, "field")}
        </button>
      )}
      {(open || !folds) &&
        fields.map(([k, v]) => (
          <div key={k} data-field={k}>
            <span className="text-muted-foreground">{k}</span> <Val v={v} own={own} plain={isProse(v)} />
          </div>
        ))}
    </div>
  );
}

// a row per event: when (kit and session in the tooltip, DB-112 F1), who and what, the fields:
// beside it in a wide pane, below it in a narrow one. D-217: an empty session is an unclaim
function History({ events, own }: { events: Ev[]; own?: string }) {
  return (
    <Rows
      rows={events}
      className="text-xs"
      first={["when", (v) => (
        <span
          title={[evMeta(v), v.sid && `session ${v.sid}`].filter(Boolean).join("\n") || undefined}
          className="font-mono text-muted-foreground"
        >
          {fmtTs(v.ts)}
        </span>
      )]}
      main={["who, what and the fields", (v) => (
        <div className="@container">
          <div className="@md:flex @md:gap-4">
            <div className="shrink-0 @md:w-36">
              {v.who} <span className="font-semibold">{evText(v)}</span>
            </div>
            {v.ev !== "claim" && <Fields ev={v} own={own} />}
          </div>
        </div>
      )]}
    />
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mt-4">
      <h3 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">{title}</h3>
      {children}
    </section>
  );
}

// the diff of entry `id`, asked for when the tab opens
function Diff({ id }: { id: string }) {
  const load = useCallback(() => fetchDiff(id), [id]);
  const { data, error, reload } = useFetched(load);
  useEffect(() => void reload(), [reload]);
  if (error) return <LoadError what="diff" error={error} retry={() => void reload()} />;
  return data ? <DiffView diff={data} /> : <p role="status">loading diff...</p>;
}

// DB-121: every entry renders through here, with or without a git trace (`diffable`), and
// the details stay in one plain div, hidden behind the Diff tab, never unmounted: an
// entry's first file or commit on a reload, or a look at its Diff tab, keeps the pane's
// state (a typed note, open notes). Without a trace: no tab list (DB-108 F2).
function DetailTabs({
  id,
  dkey,
  diffable,
  children,
}: {
  id: string;
  dkey: string;
  diffable: boolean;
  children: React.ReactNode;
}) {
  const [picked, setTab] = useState("details");
  const tab = diffable ? picked : "details";

  return (
    <Tabs value={tab} onValueChange={setTab}>
      {diffable && (
        <TabsList>
          <TabsTrigger value="details">Details</TabsTrigger>
          <TabsTrigger value="diff">Diff</TabsTrigger>
        </TabsList>
      )}
      <div data-detail hidden={tab !== "details"}>
        {children}
      </div>
      {/* keyed: a new git trace makes a fresh diff, the details stay */}
      {diffable && <TabsContent value="diff">
        <Diff key={`${id} ${dkey}`} id={id} />
      </TabsContent>}
    </Tabs>
  );
}

export type PaneProps = {
  ledger: Ledger;
  onFile?: (path: string) => void;
  // the viewer notes (DF-3); the Notes section shows when `onNotes` is given
  notes?: NotesData | null;
  notesError?: string | null;
  onNotes?: (d: NotesData) => void;
};

// the button that opens the chart around entry `id`
function TraceButton({ id }: { id: string }) {
  const over = useContext(InOverlay);
  const route = parseRoute(location.hash); // the open trace: its own entry needs no button
  const isOrigin = (over ? route.trace : route.root) === id; // of the trace on screen
  // this browser tab, so Back works: the pane stays as it is, with a typed draft (T-546)
  // off for the origin by leaving the href out of a link that can have the focus: the
  // keyboard stays on the button (A11)
  return (
    <Button asChild size="sm" className="aria-disabled:pointer-events-none aria-disabled:opacity-50">
      <a
        href={isOrigin ? undefined : traceHref(id)}
        role="link"
        tabIndex={0}
        aria-disabled={isOrigin}
        title={isOrigin ? undefined : "what this came from and what followed from it, as a chart"}
      >
        <SearchIcon />
        trace
      </a>
    </Button>
  );
}

// the head of the pane: id and badges, what must be checked again, the title
function Head({ e, lines, own }: { e: FullEntry; lines: Ev[]; own?: string }) {
  const { entries: idx } = useContext(EntryIndex);
  // "" when stored and shown status agree
  const stored = storedLine(e, e.stage ? idx.get(e.stage) : undefined);
  const { check_again: again, gone } = idx.get(e.id) ?? e; // the list works it out, not the entry
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 pr-16">
        <span className="font-mono text-lg font-semibold">{e.id}</span>
        <TypeBadge type={e.type} />
        <StatusBadge status={shownStatus(e)}>{shownLabel(e)}</StatusBadge>
        {e.extra.imported === true && <Badge variant="outline">imported</Badge>}
        <TraceButton id={e.id} />
      </div>
      {again && (
        <div className="mt-1.5 text-xs text-muted-foreground">
          {gone ? <AgainSign><Linked text={again} quiet /></AgainSign> : <Linked text={again} />}
        </div>
      )}
      {stored && <p className="mt-1 text-xs text-muted-foreground">{stored}</p>}
      {e.about && (
        <p className="mt-2 text-xs text-muted-foreground">
          about{" "}
          {e.about.map((x, i) => (
            <span key={x}>
              {i > 0 && ", "}
              <IdLink id={x} />
            </span>
          ))}
        </p>
      )}
      <h2 className={(e.about ? "mt-0.5" : "mt-2") + " text-base font-medium"}>
        <Linked text={e.title} own={own} quiet />
      </h2>
      {e.type === "stage" &&
        earlierTitles(lines, e.id).map((t) => (
          <p key={t.until + t.title} className="text-xs text-muted-foreground">
            earlier: {t.title} (until {t.until})
          </p>
        ))}
    </>
  );
}

// the description, or what stands in its place while the entry is not loaded
function Description({ desc, loaded, missing, own }: {
  desc: string | undefined;
  loaded: boolean;
  missing?: React.ReactNode;
  own?: string;
}) {
  if (!loaded) return !missing && <p role="status" className="mt-2 text-sm text-muted-foreground">loading...</p>;
  return desc ? (
    <p data-desc className="mt-2 break-words whitespace-pre-wrap text-sm">
      <Linked text={desc} own={own} />
    </p>
  ) : (
    <p data-desc className="mt-2 text-sm text-muted-foreground">no description</p>
  );
}

const WHY = [["because", "Because"], ["rejected", "Not taken"], ["then", "What follows"]] as const;

// a decision's reason, in the open: the history has the same lines raw
function Why({ extra, own }: { extra: FullEntry["extra"]; own?: string }) {
  return WHY.map(([k, word]) => {
    const v = extra[k];
    return typeof v === "string" && v ? (
      <p key={k} data-why={k} className="mt-2 break-words whitespace-pre-wrap text-sm">
        <span className="text-muted-foreground">{word}: </span>
        <Linked text={v} own={own} />
      </p>
    ) : null;
  });
}

// the claim row (R17-R19): exactly when `claim` is set, the condition of the badge
// `running <sid8>`; since = the last claim event of that session (events are in log order).
// D-214: a stage rk stage-unclaim freed keeps the row: `unclaimed by <sid8> <when>: <reason>`
function claimedRow(e: FullEntry, lines: Ev[]): string | undefined {
  if (e.claim) {
    const ts: string | undefined = lines.filter((v) => v.ev === "claim" && v.f.session === e.claim).pop()?.ts;
    return `${shortSid(e.claim)} (session ${e.claim}${ts ? `, since ${fmtTs(ts)}` : ""})`;
  }
  const un = unclaimInfo(e, lines);
  return un && `unclaimed by ${un.by}${un.ts ? ` ${fmtTs(un.ts)}` : ""}${un.reason ? `: ${un.reason}` : ""}`;
}

// B4: more than one hop: the whole chain to the entry in force, each other id a link
function Chain({ id, chain }: { id: string; chain: string[] }) {
  const { entries: idx } = useContext(EntryIndex);
  return (
    <>
      {chain.map((x, i) => (
        <span key={x}>
          {i > 0 && " → "}
          {x === id ? <span className="font-semibold">{x}</span> : <IdLink id={x} />}
        </span>
      ))}{" "}
      ({chainEnd(idx, chain)})
    </>
  );
}

// a label "<stage code>/<item>": the code links to its stage when known
function Label({ label }: { label: string }) {
  const { codes } = useContext(EntryIndex);
  const cut = label.indexOf("/");
  const sid = cut > 0 ? codes.get(label.slice(0, cut)) : undefined;
  return sid ? (
    <>
      <IdLink id={sid}>
        {label.slice(0, cut)}
      </IdLink>
      {label.slice(cut)}
    </>
  ) : (
    label
  );
}

// the list of facts: owner, stage, commits, branch, the dates and the like
function Facts({ e, lines, own }: { e: FullEntry; lines: Ev[]; own?: string }) {
  const { entries: idx } = useContext(EntryIndex);
  const stage = e.stage ? idx.get(e.stage) : undefined;
  const facts: [string, React.ReactNode][] = [["owner", e.owner || "-"]];
  const claimed = claimedRow(e, lines);
  if (claimed) facts.push(["claimed", claimed]);
  facts.push([
    "stage",
    e.stage ? (
      <>
        <IdLink id={e.stage} /> {stage && <Linked text={stage.title} own={own} />}
      </>
    ) : (
      "-"
    ),
  ]);
  if (e.commits?.length) facts.push(["commit", <Commits hashes={e.commits} />]);
  if (e.branch) facts.push(["branch", <span className="font-mono break-all">{e.branch}</span>]);
  // the supersede chain up top, each id opens its entry (the user at the D-204 hand check)
  for (const k of ["superseded_by", "supersedes"] as const) {
    const v = e.extra[k];
    if (typeof v === "string" && v)
      facts.push([k === "superseded_by" ? "superseded by" : "supersedes", <IdLink id={v} />]);
  }
  const chain = supersedeChain(idx, e.id);
  if (chain.length > 2) facts.push(["chain", <Chain id={e.id} chain={chain} />]);
  facts.push(["created", fmtTs(e.created)], ["updated", fmtTs(e.updated)], ["age", age(e, new Date())]);
  // a stage's pause reason shows once: in the claim row while unclaimed (`unclaimed by ...:
  // <reason>`, blind10 6), nowhere after a retake (crit3 m7, as rk show)
  const hideReason: boolean = unclaimInfo(e, lines) !== undefined || !!e.paused;
  for (const k of ["reason", "source", "legacy_id", "date"]) {
    const v = e.extra[k];
    if (typeof v !== "string" || (k === "reason" && hideReason)) continue;
    facts.push(k === "legacy_id" ? ["label", <Label label={v} />] : [k, v]);
  }
  return (
    <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
      {facts.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          {/* the claimed row holds a 36-character session id: it may break anywhere */}
          <dd className={k === "claimed" ? "break-all" : "break-words"}>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function AgentNote({ note, own }: { note: string | undefined; own?: string }) {
  return (
    <details data-note className="mt-4">
      <summary className="cursor-pointer text-xs font-semibold uppercase text-muted-foreground">
        agent note
      </summary>
      {note ? (
        <p className="mt-1 break-words whitespace-pre-wrap text-sm">
          <Linked text={note} own={own} />
        </p>
      ) : (
        <p className="mt-1 text-sm text-muted-foreground">(no note)</p>
      )}
    </details>
  );
}

function Files({ files, onFile }: { files: NonNullable<FullEntry["files"]>; onFile?: (path: string) => void }) {
  return (
    <Section title="Files">
      {files.length > 0 ? (
        <Rows rows={files} main={["file", (f) => <FileLine f={f} onFile={onFile} />]} />
      ) : (
        <p className="text-xs text-muted-foreground">no files recorded</p>
      )}
    </Section>
  );
}

// linked entries, by type, then by number: the arrow that opens the text about it and the id,
// then status and title, the opened text below them
function LinkedEntries({ title, of, own }: { title: string; of: string[]; own?: string }) {
  const { entries: idx } = useContext(EntryIndex);
  const [open, setOpen] = useState<Set<string>>(new Set()); // the rows that show their text
  const toggle = (id: string): void =>
    setOpen((o) => {
      const n = new Set(o);
      if (!n.delete(id)) n.add(id);
      return n;
    });
  return (
    <Section title={title}>
      <Rows
        rows={[...of].sort(nat)}
        first={["id", (x) => {
          const shown = open.has(x);
          const text = idx.get(x)?.text;
          const does = `${shown ? "hide" : "show"} ${text === "note" ? NOTE_MARK : "description"}`;
          return (
            <>
              <span className="mr-1 inline-block w-3">
                {text && (
                  <button
                    type="button"
                    aria-expanded={shown}
                    aria-label={`${does} of ${x}`}
                    title={does}
                    className="text-xs text-muted-foreground hover:text-foreground"
                    onClick={() => toggle(x)}
                  >
                    {shown ? "\u25BE" : "\u25B8"}
                  </button>
                )}
              </span>
              <IdLink id={x} />
            </>
          );
        }]}
        main={["status, title and description", (x) => {
          const t = idx.get(x);
          return t && (
            <>
              <StatusBadge status={shownStatus(t)} /> <Linked text={t.title} own={own} />
              {t.text && open.has(x) && (
                <div className="mt-1 border-l pl-2 text-xs whitespace-pre-wrap">
                  <AboutText e={t}>
                    {(a) => (
                      <>
                        {a.mark && <span className="text-muted-foreground">{a.mark} </span>}
                        <Linked text={a.text} own={own} />
                      </>
                    )}
                  </AboutText>
                </div>
              )}
            </>
          );
        }]}
      />
    </Section>
  );
}

// `events` null: `e` is only what the list says; `missing`: why the rest, or its newest state, is not there
export function EntryPane({
  ledger,
  e,
  events,
  missing,
  onFile,
  notes = null,
  notesError = null,
  onNotes,
}: PaneProps & { e: FullEntry; events: Ev[] | null; missing?: React.ReactNode }) {
  const back = useMemo(() => backlinks(ledger), [ledger]);
  const { entries: idx } = useContext(EntryIndex);
  const lines = events ?? [];
  const stage = e.stage ? idx.get(e.stage) : undefined;
  // stage code of the entry shown (a stage: its own code): resolves a bare work item (W6b)
  const own: string | undefined = stageCodeOf(e.type === "stage" ? e.title : stage?.title ?? "");
  const files = e.files ?? [];
  const gitTrace = !!e.branch || !!e.commits?.length;
  const from = back.get(e.id) ?? [];

  const detail = (
    <>
      <Head e={e} lines={lines} own={own} />
      {missing}
      <Description desc={e.desc} loaded={!!events} missing={missing} own={own} />
      <Why extra={e.extra} own={own} />
      <Facts e={e} lines={lines} own={own} />
      {e.type === "stage" && <StageChapter sid={e.id} ledger={ledger} />}
      {events && <AgentNote note={e.note} own={own} />}
      {(files.length > 0 || gitTrace) && <Files files={files} onFile={onFile} />}
      {e.links.length > 0 && <LinkedEntries title="links" of={e.links} own={own} />}
      {from.length > 0 && <LinkedEntries title="linked from" of={from} own={own} />}
      {e.refs.length > 0 && (
        <Section title="refs">
          <Rows
            rows={e.refs}
            className="font-mono text-xs"
            main={["reference", (r) => <Item v={r} own={own} />]}
          />
        </Section>
      )}
      {onNotes && (
        <EntryNotes
          repo={ledger.repo}
          id={e.id}
          notes={notes}
          error={notesError}
          onNotes={onNotes}
          before={supersededBy(ledger.entries, e.id)}
          tasks={ledger.entries.filter((x) => x.stage === e.id).map((x) => ({ id: x.id, type: x.type }))}
        />
      )}
      {events && (
        <Section title="history">
          <History events={events} own={own} />
        </Section>
      )}
    </>
  );
  return (
    <div className="p-4">
      <DetailTabs key={`${ledger.repo}:${e.id}`} id={e.id} dkey={diffKey(e)} diffable={files.length > 0 || gitTrace}>
        {detail}
      </DetailTabs>
    </div>
  );
}
