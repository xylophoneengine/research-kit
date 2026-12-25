import { useCallback, useContext, useEffect, useMemo, useState } from "react";
import { SearchIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { StageChapter } from "@/components/Chapter";
import { DiffView } from "@/components/DiffView";
import { StatusBadge } from "@/components/StatusBadge";
import { AboutText, EntryIndex, IdLink, InOverlay, Linked } from "@/components/IdLink";
import { LoadError } from "@/components/LoadError";
import { EntryNotes } from "@/components/Notes";
import { MORE, Rows, useCut } from "@/components/Rows";
import { TypeBadge } from "@/components/TypeBadge";
import { count } from "@/lib/overview";
import {
  age,
  backlinks,
  byId,
  diffKey,
  diffNow,
  earlierTitles,
  evMeta,
  evText,
  fetchDiff,
  fetchEntry,
  fileStat,
  fmtTs,
  ID_ONLY,
  loadDiff,
  nat,
  NOTE_MARK,
  parseRoute,
  pausedReason,
  shortSid,
  shownLabel,
  shownStatus,
  stageCodeOf,
  storedLine,
  chainEnd,
  supersedeChain,
  supersededBy,
  unclaimInfo,
  type DiffResponse,
  type FileChange,
  type FullEntry,
  type Ev,
  type Ledger,
  type NotesData,
} from "@/lib/ledger";
import { traceHref } from "@/lib/trace";
import { useOfLedger } from "@/useLedger";

// cut at 80 characters, but never inside an id (T-20 would be a different entry)
function cut80(s: string): number {
  let n = 80;
  while (n < 92 && n < s.length && /[A-Za-z0-9-]/.test(s[n - 1]) && /[A-Za-z0-9-]/.test(s[n])) n++;
  return n;
}

type Shown<T> = { v: T; ids: Set<string>; own?: string };

const ADDRESS = /^https?:\/\/\S+$/i; // the only schemes that become a link
const HASH = /^[0-9a-f]{7,40}$/; // a commit
const LINES = 5; // paths and files of a list shown before "show more"
const WORDS = 12; // ids and commits, which stand side by side

// one field value of an event as a person reads it, never as JSON (history, timeline log);
// `plain`: the ids in a text are no links
export function Val({ v, ids, own, plain }: Shown<unknown> & { plain?: boolean }) {
  if (v === "" || v == null || (typeof v === "object" && Object.keys(v).length === 0)) {
    return <span className="text-muted-foreground">none</span>;
  }
  if (typeof v === "string") {
    return ADDRESS.test(v) ? <Item v={v} ids={ids} /> : <Text v={v} ids={ids} own={own} plain={plain} />;
  }
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v !== "object") return String(v);
  if (Array.isArray(v)) return <List v={v} ids={ids} own={own} />;
  if (isFile(v)) return <FileLine f={v} />;
  return Object.entries(v).map(([k, x], i) => (
    <span key={k}>
      {i > 0 && ", "}
      {k} <Val v={x} ids={ids} own={own} />
    </span>
  ));
}

// ids (sorted) and commits side by side, anything else a line each
function List({ v, ids, own }: Shown<unknown[]>) {
  const all = (re: RegExp): boolean => v.every((x) => typeof x === "string" && re.test(x));
  const sorted = all(ID_ONLY);
  const inline = sorted || all(HASH);
  const [shown, more] = useCut(sorted ? ([...v] as string[]).sort(nat) : v, inline ? WORDS : LINES);
  return (
    <>
      {shown.map((x, i) => (
        // a dot before each path: where it breaks, its second line stays apart from the next path
        <span
          key={i}
          className={
            inline || v.length === 1 ? undefined : typeof x === "string" ? "flex gap-1.5 before:content-['•']" : "block"
          }
        >
          {inline && i > 0 && ", "}
          <span className="min-w-0">
            {typeof x === "string" ? <Item v={x} ids={ids} own={own} /> : <Val v={x} ids={ids} own={own} />}
          </span>
        </span>
      ))}
      {more && <span className="block">{more}</span>}
    </>
  );
}

// one text of a list, one reference: an address and an id are links, a click copies a path
function Item({ v, ids, own }: Shown<string>) {
  if (ADDRESS.test(v)) {
    return (
      <a href={v} target="_blank" rel="noopener noreferrer" className="break-all text-primary hover:underline">
        {v}
      </a>
    );
  }
  if (ID_ONLY.test(v)) return <IdLink id={v} ledgerIds={ids} />;
  if (HASH.test(v)) return <span className="font-mono">{v}</span>;
  if (v && (/[\\/]/.test(v) || !/\s/.test(v))) return <CopyPath path={v} />;
  return <Val v={v} ids={ids} own={own} />;
}

const HASHES = 6; // commits of an entry shown before "show more"

// T-563: an entry's commits, 7 characters each; a click opens its trace
function Commits({ hashes }: { hashes: string[] }) {
  const [shown, more] = useCut(hashes, HASHES);
  return (
    <>
      {shown.map((h) => (
        <span key={h}>
          <a href={traceHref(h)} title={`trace of commit ${h}`} className="font-mono text-primary hover:underline">
            {h.slice(0, 7)}
          </a>{" "}
        </span>
      ))}
      {more}
    </>
  );
}

// a text, cut at 80 characters: "show more" at the cut, "show less" on a line of its own below
function Text({ v: s, ids, own, plain }: Shown<string> & { plain?: boolean }) {
  const [more, setMore] = useState(false);
  const n = cut80(s);
  const text = (t: string): React.ReactNode => (plain ? t : <Linked text={t} ledgerIds={ids} own={own} />);
  if (s.length <= n) return <span className="whitespace-pre-wrap">{text(s)}</span>;
  return (
    <span className="whitespace-pre-wrap">
      {text(more ? s : s.slice(0, n) + "\u2026")}{" "}
      <button
        type="button"
        aria-expanded={more}
        className={MORE + (more ? " block" : "")}
        onClick={() => setMore(!more)}
      >
        {more ? "show less" : "show more"}
      </button>
    </span>
  );
}

const FIELDS = 4; // an event with more fields folds them

// a string with words in it, not an id or a list of ids: the ids in it are no links here
const isProse = (v: unknown): boolean => typeof v === "string" && /[^,\s]\s+\S/.test(v);

// what an event wrote, a field a line; an `add` repeats the entry that stands above it: folded
function Fields({ ev, ids, own }: { ev: Ev; ids: Set<string>; own?: string }) {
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
            <span className="text-muted-foreground">{k}</span> <Val v={v} ids={ids} own={own} plain={isProse(v)} />
          </div>
        ))}
    </div>
  );
}

// a row per event: when (kit and session in the tooltip, DB-112 F1), who and what, the fields:
// beside it in a wide pane, below it in a narrow one. D-217: an empty session is an unclaim
function History({ events, type, ids, own }: { events: Ev[]; type: string; ids: Set<string>; own?: string }) {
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
              {v.who} <span className="font-semibold">{evText(v, type)}</span>
            </div>
            {v.ev !== "claim" && <Fields ev={v} ids={ids} own={own} />}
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

// the status letter of a file, in colour: A green, M amber, D red, R blue
const LETTER: Record<FileChange["status"], string> = {
  A: "text-green-600 dark:text-green-400",
  M: "text-amber-600 dark:text-amber-400",
  D: "text-red-600 dark:text-red-400",
  R: "text-blue-600 dark:text-blue-400",
};

// a file as the kit writes it today; an older kit's has no status: its fields are read out
const isFile = (v: object): v is FileChange => {
  const f = v as Partial<FileChange>;
  return typeof f.path === "string" && Object.hasOwn(LETTER, f.status ?? "") && typeof f.add === "number" && typeof f.del === "number";
};

// a path; a click copies it and says so
function CopyPath({ path, children = path }: { path: string; children?: React.ReactNode }) {
  const [copied, setCopied] = useState(false);
  const copy = (): void => {
    try {
      void navigator.clipboard?.writeText(path).then(() => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }, () => {});
    } catch {
      // no clipboard (insecure context, blocked): nothing to copy to
    }
  };
  return (
    <>
      <button
        type="button"
        title="copy path"
        className="min-w-0 break-all text-left font-mono hover:underline"
        onClick={copy}
      >
        {children}
      </button>
      {copied && <> <span className="text-muted-foreground">copied</span></>}
    </>
  );
}

// one file, like a line of `git diff --stat`: letter, path (a rename: old -> new), +add -del,
// short commit. "entries" asks for the list of every entry that touched the path. The letter
// stands alone at the left: a long path breaks beside it, not below it.
function FileLine({ f, onFile }: { f: FileChange; onFile?: (path: string) => void }) {
  return (
    <span data-file={f.path} className="flex items-baseline gap-x-2 text-xs">
      <span data-status={f.status} className={"w-3 shrink-0 font-mono font-semibold " + LETTER[f.status]}>
        {f.status}
      </span>
      <span className="flex min-w-0 flex-wrap items-baseline gap-x-2">
        <CopyPath path={f.path}>{f.status === "R" && f.old ? `${f.old} -> ${f.path}` : f.path}</CopyPath>
        <span className="font-mono text-muted-foreground">{fileStat(f)}</span>
        {f.commit && <span className="font-mono text-muted-foreground">{f.commit}</span>}
        {onFile && (
          <button
            type="button"
            title="list every entry that touched this file"
            className="text-primary hover:underline"
            onClick={() => onFile(f.path)}
          >
            entries
          </button>
        )}
      </span>
    </span>
  );
}

type DiffState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; data: DiffResponse };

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
  const [stored, setStored] = useState<{ key: string; state: DiffState }>();
  const diff = diffNow(stored, dkey); // blind8 v2 1: a new git trace resets the diff only

  function fetchNow(): void {
    const key = dkey;
    // a late answer for an older key is dropped
    const put = (state: DiffState) => setStored((s) => (s?.key === key ? { key, state } : s));
    setStored({ key, state: { status: "loading" } });
    void fetchDiff(id).then(
      (data) => put({ status: "ready", data }),
      (error: unknown) => put({
        status: "error", message: error instanceof Error ? error.message : String(error),
      }),
    );
  }

  function load(next: string): void {
    setTab(next);
    if (loadDiff(next, diff?.status)) fetchNow(); // DB-108 F8: an error loads again
  }

  useEffect(() => {
    if (tab === "diff") fetchNow(); // the trace changed while the Diff tab is open
  }, [dkey]); // dkey only: a tab click loads through load()

  return (
    <Tabs value={tab} onValueChange={load}>
      {diffable && (
        <TabsList>
          <TabsTrigger value="details">Details</TabsTrigger>
          <TabsTrigger value="diff">Diff</TabsTrigger>
        </TabsList>
      )}
      <div data-detail hidden={tab !== "details"}>
        {children}
      </div>
      {diffable && <TabsContent value="diff">
        {diff?.status === "loading" && <p role="status">loading diff...</p>}
        {diff?.status === "error" && (
          <p role="alert">
            could not load diff: {diff.message}{" "}
            <button type="button" className="text-primary hover:underline" onClick={() => load("diff")}>
              retry
            </button>
          </p>
        )}
        {diff?.status === "ready" && <DiffView diff={diff.data} />}
      </TabsContent>}
    </Tabs>
  );
}

type PaneProps = {
  ledger: Ledger;
  onFile?: (path: string) => void;
  // the viewer notes (DF-3); the Notes section shows when `onNotes` is given
  notes?: NotesData | null;
  notesError?: string | null;
  onNotes?: (d: NotesData) => void;
};

// The pane of entry `id`: at once what the list says of it, the rest when it is loaded; again
// after a change of the ledger, what was there stays until then. `onSettled`: the first answer,
// or why there is none, is on screen.
export function EntryDetail({ id, onSettled, ...props }: PaneProps & { id: string; onSettled?: () => void }) {
  const { ledger } = props;
  const load = useCallback(() => fetchEntry(id), [id]);
  const { data, error, reload } = useOfLedger(load, ledger);
  const settled = data !== null || error !== null;
  useEffect(() => {
    if (settled) onSettled?.();
  }, [settled]); // the first answer only
  const row = useMemo(() => ledger.entries.find((e) => e.id === id), [ledger, id]);
  if (!row) return <p className="p-4 text-sm">no such entry: {id}</p>;
  return (
    <EntryPane
      {...props}
      e={data?.entry ?? { ...row, note: "", refs: [] }}
      events={data?.events ?? null}
      missing={error && <LoadError what={id} error={error} retry={() => void reload()} className="mt-2 text-sm" />}
    />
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
  const idx = useMemo(() => byId(ledger), [ledger]);
  const back = useMemo(() => backlinks(ledger), [ledger]);
  const ids = useMemo(() => new Set(idx.keys()), [idx]);
  // which linked rows show their text ("links:D-1", "linked from:D-1"); per detail view
  const [open, setOpen] = useState<Set<string>>(new Set());
  const { codes } = useContext(EntryIndex);
  const over = useContext(InOverlay);
  const route = parseRoute(location.hash); // the open trace: its own entry needs no button
  const lines = events ?? [];

  const toggle = (k: string): void =>
    setOpen((o) => {
      const n = new Set(o);
      if (!n.delete(k)) n.add(k);
      return n;
    });

  // linked entries, by type, then by number: the arrow that opens the text about it and the id,
  // then status and title, the opened text below them
  const linked = (sec: string, of: string[]) => (
    <Section title={sec}>
      <Rows
        rows={[...of].sort(nat)}
        first={["id", (x) => {
          const shown = open.has(`${sec}:${x}`);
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
                    onClick={() => toggle(`${sec}:${x}`)}
                  >
                    {shown ? "\u25BE" : "\u25B8"}
                  </button>
                )}
              </span>
              <IdLink id={x} ledgerIds={ids} />
            </>
          );
        }]}
        main={["status, title and description", (x) => {
          const t = idx.get(x);
          return t && (
            <>
              <StatusBadge status={shownStatus(t)} /> <Linked text={t.title} ledgerIds={ids} own={own} />
              {t.text && open.has(`${sec}:${x}`) && (
                <div className="mt-1 border-l pl-2 text-xs whitespace-pre-wrap">
                  <AboutText e={t}>
                    {(a) => (
                      <>
                        {a.mark && <span className="text-muted-foreground">{a.mark} </span>}
                        <Linked text={a.text} ledgerIds={ids} own={own} />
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
  const stage = e.stage ? idx.get(e.stage) : undefined;
  // stage code of the entry shown (a stage: its own code): resolves a bare work item (W6b)
  const own: string | undefined = stageCodeOf(e.type === "stage" ? e.title : stage?.title ?? "");
  const files = e.files ?? [];
  const gitTrace = !!e.branch || !!e.commits?.length;
  // the claim row (R17-R19): exactly when `claim` is set, the condition of the badge
  // `running <sid8>`; since = the last claim event of that session (events are in log order)
  const claimTs: string | undefined = lines.filter((v) => v.ev === "claim" && v.f.session === e.claim).pop()?.ts;
  // D-214: a stage rk stage-unclaim freed keeps the row: `unclaimed by <sid8> <when>: <reason>`
  const un = unclaimInfo(e, lines);
  const claimRow: [string, React.ReactNode][] = e.claim
    ? [["claimed", `${shortSid(e.claim)} (session ${e.claim}${claimTs ? `, since ${fmtTs(claimTs)}` : ""})`]]
    : un
      ? [["claimed", `unclaimed by ${un.by}${un.ts ? ` ${fmtTs(un.ts)}` : ""}${un.reason ? `: ${un.reason}` : ""}`]]
      : [];
  const chain = supersedeChain(idx, e.id);
  const fields: [string, React.ReactNode][] = [
    ["owner", e.owner || "-"],
    ...claimRow,
    [
      "stage",
      e.stage ? (
        <>
          <IdLink id={e.stage} ledgerIds={ids} /> {stage && <Linked text={stage.title} ledgerIds={ids} own={own} />}
        </>
      ) : (
        "-"
      ),
    ],
    ...(e.commits?.length ? [["commit", <Commits hashes={e.commits} />] as [string, React.ReactNode]] : []),
    ...(e.branch
      ? [["branch", <span className="font-mono break-all">{e.branch}</span>] as [string, React.ReactNode]]
      : []),
    // the supersede chain up top, each id opens its entry (the user at the D-204 hand check)
    ...(["superseded_by", "supersedes"] as const).flatMap((k): [string, React.ReactNode][] => {
      const v = e.extra[k];
      return typeof v === "string" && v
        ? [[k === "superseded_by" ? "superseded by" : "supersedes", <IdLink id={v} ledgerIds={ids} />]]
        : [];
    }),
    // B4: more than one hop: the whole chain to the entry in force, each other id a link
    ...(chain.length > 2
      ? [["chain", (
          <>
            {chain.map((x, i) => (
              <span key={x}>
                {i > 0 && " → "}
                {x === e.id ? <span className="font-semibold">{x}</span> : <IdLink id={x} ledgerIds={ids} />}
              </span>
            ))}{" "}
            ({chainEnd(idx, chain)})
          </>
        )] as [string, React.ReactNode]]
      : []),
    ["created", fmtTs(e.created)],
    ["updated", fmtTs(e.updated)],
    ["age", age(e, new Date())],
  ];
  // a stage's pause reason shows once: in the claim row while unclaimed (`unclaimed by ...:
  // <reason>`, blind10 6), nowhere after a retake (crit3 m7, as rk show)
  const hideReason: boolean = un !== undefined || (!e.unclaimed && pausedReason(e, lines));
  for (const k of ["reason", "source", "legacy_id", "date"]) {
    const v = e.extra[k];
    if (typeof v !== "string" || (k === "reason" && hideReason)) continue;
    // a label "<stage code>/<item>": the code links to its stage when known
    const cut = v.indexOf("/");
    const sid = k === "legacy_id" && cut > 0 ? codes.get(v.slice(0, cut)) : undefined;
    fields.push([
      k === "legacy_id" ? "label" : k,
      sid ? (
        <>
          <IdLink id={sid} ledgerIds={ids}>
            {v.slice(0, cut)}
          </IdLink>
          {v.slice(cut)}
        </>
      ) : (
        v
      ),
    ]);
  }
  const from = back.get(e.id) ?? [];
  const stored = storedLine(e, stage); // "" when stored and shown status agree
  const isOrigin = (over ? route.trace : route.root) === e.id; // of the trace on screen

  const detail = (
    <>
      <div className="flex flex-wrap items-center gap-2 pr-16">
        <span className="font-mono text-lg font-semibold">{e.id}</span>
        <TypeBadge type={e.type} />
        <StatusBadge status={shownStatus(e)}>{shownLabel(e)}</StatusBadge>
        {e.extra.imported === true && <Badge variant="outline">imported</Badge>}
        {/* this browser tab, so Back works: the pane stays as it is, with a typed draft (T-546) */}
        {/* off for the origin by leaving the href out of a link that can have the focus: the
            keyboard stays on the button (A11) */}
        <Button asChild size="sm" className="aria-disabled:pointer-events-none aria-disabled:opacity-50">
          <a
            href={isOrigin ? undefined : traceHref(e.id)}
            role="link"
            tabIndex={0}
            aria-disabled={isOrigin}
            title={isOrigin ? undefined : "what this came from and what followed from it, as a chart"}
          >
            <SearchIcon />
            trace
          </a>
        </Button>
      </div>
      {stored && <p className="mt-1 text-xs text-muted-foreground">{stored}</p>}
      {e.about && (
        <p className="mt-2 text-xs text-muted-foreground">
          about{" "}
          {e.about.map((x, i) => (
            <span key={x}>
              {i > 0 && ", "}
              <IdLink id={x} ledgerIds={ids} />
            </span>
          ))}
        </p>
      )}
      <h2 className={(e.about ? "mt-0.5" : "mt-2") + " text-base font-medium"}>
        <Linked text={e.title} ledgerIds={ids} own={own} quiet />
      </h2>
      {e.type === "stage" &&
        earlierTitles(lines, e.id).map((t) => (
          <p key={t.until + t.title} className="text-xs text-muted-foreground">
            earlier: {t.title} (until {t.until})
          </p>
        ))}
      {missing}
      {!events ? (
        !missing && <p role="status" className="mt-2 text-sm text-muted-foreground">loading...</p>
      ) : e.desc ? (
        <p data-desc className="mt-2 break-words whitespace-pre-wrap text-sm">
          <Linked text={e.desc} ledgerIds={ids} own={own} />
        </p>
      ) : (
        <p data-desc className="mt-2 text-sm text-muted-foreground">no description</p>
      )}
      <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
        {fields.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-muted-foreground">{k}</dt>
            {/* the claimed row holds a 36-character session id: it may break anywhere */}
            <dd className={k === "claimed" ? "break-all" : "break-words"}>{v}</dd>
          </div>
        ))}
      </dl>
      {e.type === "stage" && <StageChapter sid={e.id} ledger={ledger} ids={ids} />}
      {events && (
        <details data-note className="mt-4">
          <summary className="cursor-pointer text-xs font-semibold uppercase text-muted-foreground">
            agent note
          </summary>
          {e.note ? (
            <p className="mt-1 break-words whitespace-pre-wrap text-sm">
              <Linked text={e.note} ledgerIds={ids} own={own} />
            </p>
          ) : (
            <p className="mt-1 text-sm text-muted-foreground">(no note)</p>
          )}
        </details>
      )}
      {(files.length > 0 || gitTrace) && (
        <Section title="Files">
          {files.length > 0 ? (
            <Rows rows={files} main={["file", (f) => <FileLine f={f} onFile={onFile} />]} />
          ) : (
            <p className="text-xs text-muted-foreground">no files recorded</p>
          )}
        </Section>
      )}
      {e.links.length > 0 && linked("links", e.links)}
      {from.length > 0 && linked("linked from", from)}
      {e.refs.length > 0 && (
        <Section title="refs">
          <Rows
            rows={e.refs}
            className="font-mono text-xs"
            main={["reference", (r) => <Item v={r} ids={ids} own={own} />]}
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
          ids={ids}
        />
      )}
      {events && (
        <Section title="history">
          <History events={events} type={e.type} ids={ids} own={own} />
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
