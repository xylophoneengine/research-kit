// The page the viewer opens on (T-522, D-637): what happened since the last visit, then the
// stages on a time line, each folded to its head and one line (T-562); opened, its chapter
// (Chapter.tsx), whose last line opens its thread, the way from its decisions to the work and
// the proof. It draws what ledger/story/ computed.
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDownIcon, ArrowUpIcon, XIcon } from "lucide-react";
import { BOX, ChapterLines, FEW, idCol, Line, Mark, Muted, TITLE } from "@/components/Chapter";
import { Multi } from "@/components/Filters";
import { IdLink, Linked } from "@/components/IdLink";
import { LoadError } from "@/components/LoadError";
import { StatusBadge } from "@/components/StatusBadge";
import { MORE, ROW, Rows, TEXT_BUTTON, useCut } from "@/components/Rows";
import { Button } from "@/components/ui/button";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { byId, fmtTs, narrowed, nat, parseRoute, shownStatus, STATUSES, type Ledger } from "@/lib/ledger";
import {
  byWho, chapters, count, fetchStory, fetchThread, flip, found, gist, KIND_WORD, kindOn, KINDS, kinds,
  NOT_RECORDED, postVisit, releaseSpan, shownItems, tells, unrecorded, warnings, window_, words,
  type Block, type Choice, type Commit, type Ref, type Row, type Snip, type Steps, type Story, type Strip, type Work,
} from "@/lib/overview";
import { traceHref } from "@/lib/trace";
import { useFetched } from "@/useLedger";

export const VISIT_MS = 60_000; // the page says it is open at most this often
export const QUIET_MS = 5000; // an open thread loads again once the ledger rested this long: it asks git
const KEY = "rk-ui-overview-kinds"; // the strip's switches set by hand: {"<kind>": true|false}
const ITEMS = 12; // items of the strip shown before "show more"
const ROWS = 30; // decisions of a thread shown before "show more"
const VIEW_KEY = "rk-ui-overview-stages"; // {"newest": bool, "open": ["S-n"]}
const MINE = "#/list?owner=user"; // all open entries of the user, of every type (D-704)
const RUNNING = "#/list?status=running&type=task,debt";
const STEPS = 3; // entries that come next shown before "show more"
const NO_STEPS: Steps = { items: [], total: 0 };

// the switches set by hand; anything but an object of booleans counts as none
function load(): Choice {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    const ok =
      typeof v === "object" && v !== null && !Array.isArray(v) && Object.values(v).every((x) => typeof x === "boolean");
    return ok ? (v as Choice) : {};
  } catch {
    return {}; // storage blocked or not JSON
  }
}

function save(key: string, v: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(v));
  } catch {
    // storage blocked: the choice just does not persist
  }
}

// The story while the overview is open. It asks for nothing before it is seen: the visit is
// posted first (that moves the stored "last visit"), then the story is read. From then on it
// follows the ledger and keeps the visit it was loaded with, so the strip does not empty
// itself on a page that stays open.
function useStory(ledger: Ledger): { data: Story | null; error: string | null; reload: () => Promise<boolean> } {
  const visit = useRef<string | null>(null);
  const read = useCallback(async (): Promise<Story> => {
    const s = await fetchStory(visit.current);
    visit.current = s.strip.known ? s.strip.since : "";
    return s;
  }, []);
  const { data, error, reload } = useFetched(read);
  const opened = useRef(false);
  useEffect(() => {
    let gone = false;
    let timer = 0;
    const seen = (): void => {
      window.clearInterval(timer);
      if (document.visibilityState !== "visible") return;
      timer = window.setInterval(() => void postVisit(), VISIT_MS);
      void postVisit().then(() => {
        if (gone || opened.current) return;
        opened.current = true;
        void reload();
      });
    };
    seen();
    document.addEventListener("visibilitychange", seen);
    return () => {
      gone = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", seen);
    };
  }, [reload]);
  useEffect(() => {
    if (opened.current) void reload();
  }, [ledger, reload]);
  return { data, error, reload };
}

// an entry as its id and its title
function Named({ e, ids }: { e: Partial<Ref>; ids: Set<string> }) {
  return (
    <>
      <IdLink id={e.id ?? ""} ledgerIds={ids} /> <Linked text={e.title ?? ""} ledgerIds={ids} />
    </>
  );
}

const HEAD = "bg-muted px-3 py-2"; // the shaded head of a box

// ---- the strip ----------------------------------------------------------------------

const pill = (on: boolean): string =>
  "rounded-full border px-2.5 py-0.5 text-xs " +
  (on ? "bg-secondary font-medium text-secondary-foreground" : "text-muted-foreground hover:bg-muted");

// what is in work or comes next, the first of it; the server left out some of what is in work: the
// list has them. What comes next is here in full, since no filter of the list names the same entries
function StepRows({ of, ids }: { of: Steps; ids: Set<string> }) {
  const left = of.total - of.items.length;
  return (
    <>
      {of.items.length > 0 && (
        <Rows
          rows={of.items}
          n={STEPS}
          first={idCol(ids)}
          main={TITLE}
          side={[
            ["status", (x) => x.status === "staged" && "waits to land"],
            ["when", (x) => fmtTs(x.ts)],
          ]}
        />
      )}
      {left > 0 && (
        <a href={RUNNING} className={MORE}>
          +{left} more
        </a>
      )}
    </>
  );
}

function StripView({ s, ids, now }: { s: Strip; ids: Set<string>; now: Date }) {
  const { work = NO_STEPS, coming = NO_STEPS } = s;
  const [choice, setChoice] = useState<Choice>(load);
  const put = (c: Choice): void => {
    setChoice(c);
    save(KEY, c);
  };
  const items = shownItems(s.items, choice);
  const all = KINDS.every((k) => choice[k] === true);
  const switches = KINDS.map((k) => (
    <button
      key={k}
      type="button"
      aria-pressed={kindOn(choice, k)}
      className={pill(kindOn(choice, k))}
      onClick={() => put(flip(choice, k))}
    >
      {KIND_WORD[k]} {s.counts[k] ?? 0}
    </button>
  ));
  // a visit while the clock was wrong: the lines it knew decide, its date says nothing
  const visit = new Date(s.since) > now ? "dated ahead of this computer's clock" : fmtTs(s.since);
  return (
    <section data-strip className={BOX}>
      <h2 className={HEAD + " text-base font-medium"}>
        {s.known ? "Since your last visit" : "The last seven days"}{" "}
        <span className="text-sm font-normal text-muted-foreground">
          {s.known ? `(${visit})` : `(since ${fmtTs(s.since).slice(0, 10)}; no earlier visit is known on this computer)`}
        </span>
      </h2>
      <dl>
        <Line name="Needs you">
          {s.needs.length + s.put_off === 0 && <Muted>nothing waits for you</Muted>}
          {s.needs.length > 0 && (
            <Rows
              rows={s.needs}
              n={ITEMS}
              first={idCol(ids)}
              main={TITLE}
              side={[["why", (x) => x.why && <Linked text={x.why} ledgerIds={ids} />]]}
            />
          )}
          {s.put_off > 0 && (
            <a
              href={MINE}
              title="everything open that is yours, in the list"
              className={
                "text-muted-foreground underline-offset-2 hover:text-foreground hover:underline" +
                (s.needs.length > 0 ? " block w-fit" : "")
              }
            >
              {s.needs.length > 0 && "and "}
              {count(s.put_off, "question")} put off for later
            </a>
          )}
        </Line>
        <Line name="You were on">
          {s.on.id && (
            <p className="mb-1.5">
              <Linked text={s.on.title ?? ""} ledgerIds={ids} />{" "}
              <Muted>
                <IdLink id={s.on.id} ledgerIds={ids} />, {fmtTs(s.on.ts ?? "")}
              </Muted>
            </p>
          )}
          {work.items.some((x) => x.status === "done") && (
            <p className="mb-1.5">
              <Muted>no task or debt is in work; last finished:</Muted>
            </p>
          )}
          <StepRows of={work} ids={ids} />
          {!s.on.id && work.items.length === 0 && <Muted>no task or debt is in work, none was finished yet</Muted>}
        </Line>
        <Line name="What happened">
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-labelledby="strip-filter">
            <span id="strip-filter" className="text-xs text-muted-foreground">
              Show in this list:
            </span>
            {switches.slice(0, -1)}
            {/* these stay together when the buttons wrap */}
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              {switches.at(-1)}
              <button
                type="button"
                aria-pressed={all}
                className={TEXT_BUTTON}
                onClick={() => put(Object.fromEntries(KINDS.map((k) => [k, true])))}
              >
                all
              </button>
              {Object.keys(choice).length > 0 && (
                <button
                  type="button"
                  title="releases, stages, decisions, pinned events, dropped and finished work"
                  className={TEXT_BUTTON}
                  onClick={() => put({})}
                >
                  reset
                </button>
              )}
            </span>
          </div>
          <div data-items className="mt-2">
            {items.length > 0 ? (
              <Rows
                rows={items}
                n={ITEMS}
                first={idCol(ids)}
                main={TITLE}
                side={[
                  ["what happened", (x) => <Linked text={x.what || x.kind} ledgerIds={ids} />],
                  ["stage", (x) => x.stage && <IdLink id={x.stage} ledgerIds={ids} />],
                  ["when", (x) => fmtTs(x.ts)],
                ]}
              />
            ) : (
              <Muted>{s.items.length ? "nothing of the kinds switched on above" : "nothing happened"}</Muted>
            )}
            {s.items_total > s.items.length && (
              <p className="text-xs text-muted-foreground">
                {s.items.length} of {s.items_total} changes; the timeline tab has them all
              </p>
            )}
          </div>
        </Line>
        <Line name="Next">
          {s.next && (
            <p className="mb-1.5">
              <Linked text={s.next} ledgerIds={ids} />
            </p>
          )}
          <StepRows of={coming} ids={ids} />
          {!s.next && coming.items.length === 0 && <Muted>nothing waits to land, no task is open but yours</Muted>}
        </Line>
      </dl>
    </section>
  );
}

// ---- a stage's thread ---------------------------------------------------------------

function Commits({ of }: { of: Commit[] }) {
  const [shown, more] = useCut(of, FEW);
  return (
    <>
      <ul className="space-y-0.5">
        {shown.map((c) => (
          <li key={c.short} className="text-xs text-muted-foreground">
            {!c.date ? <span className="font-mono">{c.short}</span> : ( // git does not have it: no trace to open
              <a
                href={traceHref(c.short)}
                title="its task, the reason and the result"
                className="font-mono underline-offset-2 hover:text-foreground hover:underline"
              >
                {c.short}
              </a>
            )}{" "}
            {c.date.slice(0, 10)} {c.subject} {c.mark && <Mark>{c.mark}</Mark>}
          </li>
        ))}
      </ul>
      {more}
    </>
  );
}

// "" for what an older rk did not ask: the thread's last line counts those
const said = (text: string): string => (text === NOT_RECORDED ? "" : text);

function Piece({ w, ids }: { w: Work; ids: Set<string> }) {
  const proof = said(w.proof);
  const more: ReactNode[] = [
    ...(w.via ? [<>through <IdLink id={w.via} ledgerIds={ids} /></>] : []),
    ...(w.files ? [count(w.files, "file")] : []),
  ];
  return (
    <li>
      <Named e={w} ids={ids} /> <StatusBadge status={w.status} /> <Muted>{byWho(w.by)}</Muted>
      {(proof || more.length > 0) && (
        <p className="text-xs break-words text-muted-foreground">
          {proof && (
            <>
              how it was checked: <Linked text={proof} ledgerIds={ids} />
            </>
          )}
          {more.map((m, i) => (
            <span key={i}>
              {(i > 0 || proof) && " · "}
              {m}
            </span>
          ))}
        </p>
      )}
      {w.commits.length > 0 && <Commits of={w.commits} />}
    </li>
  );
}

function RowView({ r, ids }: { r: Row; ids: Set<string> }) {
  const d = r.decision;
  const decided = d.type === "decision"; // else a debt or an event: its state is a status
  const because = said(r.because);
  // a state that is a gap stands there once, as the gap's mark
  const state = !decided || r.gaps.includes(r.state) ? "" : said(r.state);
  return (
    <li className={"-mx-3 px-3 py-1.5 " + ROW}>
      <div>
        {d.id ? (
          <>
            <Named e={d} ids={ids} /> {!decided && r.state && <StatusBadge status={r.state} />}{" "}
            <Muted>
              {decided ? "decided" : d.type} {byWho(d.by ?? "")}
            </Muted>
          </>
        ) : (
          <Muted>work without a decision or another reason</Muted>
        )}{" "}
        {r.gaps.map((g) => (
          <Mark key={g}>{g}</Mark> // outlined: a filled one has the colour of a shaded row
        ))}
      </div>
      {(because || state || r.then) && (
        <p className="text-xs break-words text-muted-foreground">
          {because && (
            <>
              because: <Linked text={because} ledgerIds={ids} />
            </>
          )}
          {because && (state || r.then) && " · "}
          {(state || r.then) && (
            <>
              what followed: <Linked text={[state, r.then].filter(Boolean).join(", ")} ledgerIds={ids} />
            </>
          )}
        </p>
      )}
      {r.work.length > 0 && (
        <ul className="mt-1 ml-1 space-y-1 border-l pl-3">
          {r.work.map((w) => (
            <Piece key={w.id} w={w} ids={ids} />
          ))}
        </ul>
      )}
    </li>
  );
}

// a folded list of entries that need no line of their own, by type, then by number
function Fold({ of, ids, children }: { of: Ref[]; ids: Set<string>; children: ReactNode }) {
  if (of.length === 0) return null;
  return (
    <details>
      <summary className="cursor-pointer text-muted-foreground">{children}</summary>
      <Rows rows={[...of].sort((a, b) => nat(a.id, b.id))} first={idCol(ids)} main={TITLE} />
    </details>
  );
}

function RowList({ rows, ids }: { rows: Row[]; ids: Set<string> }) {
  const [shown, more] = useCut(rows, ROWS);
  return (
    <div>
      <ul>
        {shown.map((r) => (
          <RowView key={r.decision.id ?? ""} r={r} ids={ids} />
        ))}
      </ul>
      {more}
    </div>
  );
}

function ThreadView({ sid, ledger, ids }: { sid: string; ledger: Ledger; ids: Set<string> }) {
  const read = useCallback(() => fetchThread(sid), [sid]);
  const { data: t, error, reload } = useFetched(read);
  const [only, setOnly] = useState(false);
  const asked = useRef(false);
  useEffect(() => {
    // at once when it opens, later only when the ledger has rested: a thread asks git
    const timer = window.setTimeout(
      () => {
        asked.current = true;
        void reload();
      },
      asked.current ? QUIET_MS : 0,
    );
    return () => window.clearTimeout(timer);
  }, [ledger, reload]);
  const gaps = t ? t.rows.filter((r) => r.gaps.length > 0) : [];
  const n = gaps.length + (t?.commits.length ?? 0);
  const rows = t && (only ? gaps : t.rows);
  const old = t && unrecorded(t.rows);
  const types: Record<string, number> = {};
  for (const e of t?.rest ?? []) types[e.type] = (types[e.type] ?? 0) + 1;
  return (
    <div data-thread className="space-y-2 border-t p-3 text-sm">
      {error && <LoadError what="this stage" error={error} retry={() => void reload()} />}
      {!t && !error && (
        <p role="status" className="text-muted-foreground">
          loading...
        </p>
      )}
      {t && rows && (
        <>
          {t.origin.length > 0 && (
            <p>
              <Muted>It began with </Muted>
              {t.origin.map((o, i) => (
                <span key={o.id}>
                  {i > 0 && ", "}
                  <Named e={o} ids={ids} /> <Muted>{byWho(o.by)}</Muted>
                </span>
              ))}
            </p>
          )}
          {n > 0 ? (
            <button
              type="button"
              aria-pressed={only}
              title="only what is still to do, was not checked or has no reason"
              className={pill(only)}
              onClick={() => setOnly(!only)}
            >
              gaps only ({n})
            </button>
          ) : (
            !t.why && (t.rows.length > 0 || t.silent.length > 0) && <Muted>no gaps</Muted>
          )}
          {t.why && <p className="text-xs break-words text-muted-foreground">commits were not judged: {t.why}</p>}
          {rows.length > 0 && <RowList rows={rows} ids={ids} />}
          {t.commits.length > 0 && (
            <div>
              <Muted>commits that name no task</Muted>
              <Commits of={t.commits} />
            </div>
          )}
          {!only && (
            <>
              <Fold of={t.silent} ids={ids}>
                {count(t.silent.length, "decision")} without work that names {t.silent.length === 1 ? "it" : "them"}, and
                no word on what followed
              </Fold>
              <Fold of={t.rest} ids={ids}>
                {kinds(types)} finished, in no line above
              </Fold>
            </>
          )}
          {t.rows.length + t.silent.length + t.rest.length + t.commits.length === 0 && (
            <Muted>no decisions and no work recorded here</Muted>
          )}
          {!only && old && <p className="text-xs text-muted-foreground">{old}</p>}
        </>
      )}
    </div>
  );
}

// ---- chapters -----------------------------------------------------------------------

const Arrow = ({ open }: { open: boolean }) => (
  <span aria-hidden="true" className="inline-block w-4 text-muted-foreground">
    {open ? "▾" : "▸"}
  </span>
);

// The mark of a stage on the time line, left of its box. It is placed against the line's row,
// not against the box, so the box does not cut it; inside the head's button it is a part of it.
type Kind = "done" | "open" | "planned";
const DOT: Record<Kind, string> = {
  done: "border bg-background text-muted-foreground",
  open: "border bg-muted-foreground text-background", // filled: not closed
  planned: "border-2 border-dashed bg-background text-muted-foreground", // hollow: not yet
};
function Dot({ kind, open }: { kind: Kind; open?: boolean }) {
  return (
    <span
      aria-hidden="true"
      data-mark={kind}
      className={"absolute left-0 grid size-5 place-items-center rounded-full border-muted-foreground text-xs " + DOT[kind]}
    >
      {open === undefined ? "" : open ? "▾" : "▸"}
    </span>
  );
}

// A box with a head line that folds all below it. `onToggle` missing: there is nothing to
// open. The thread opens from the last line, since it asks git. No `children` (outside a
// stage): there is only the thread, so the title opens that.
function Section({
  sid,
  title,
  head,
  open,
  onToggle,
  mark,
  gist,
  warn,
  children,
  ledger,
  ids,
}: {
  sid: string;
  title: string;
  head: ReactNode;
  open: boolean;
  onToggle?: () => void;
  mark?: Kind;
  gist?: ReactNode;
  warn?: string[]; // what stands against the sentence in the line below a folded head
  children?: ReactNode;
  ledger: Ledger;
  ids: Set<string>;
}) {
  const [thread, setThread] = useState(!children);
  // the whole head is a target, the button's click included; a link in it only follows
  const click = (ev: React.MouseEvent): void => {
    const t = ev.target as Element;
    if (ev.currentTarget.contains(t) && !t.closest("a")) onToggle?.(); // not from a hover card
  };
  return (
    <section data-chapter={sid} className={BOX}>
      <div onClick={click} className={onToggle && "cursor-pointer"}>
        <div className={HEAD + " flex flex-wrap items-center gap-x-2 gap-y-1 text-sm"}>
          <h3 className="min-w-0 font-medium">
            {onToggle ? (
              <button type="button" aria-expanded={open} className="text-left break-words underline-offset-2 hover:underline">
                {mark ? <Dot kind={mark} open={open} /> : <Arrow open={open} />}
                {title}
              </button>
            ) : (
              <span className="break-words">
                {mark && <Dot kind={mark} />}
                {title}
              </span>
            )}
          </h3>
          {head}
        </div>
        {!open && gist && (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-t px-3 py-1.5 text-xs">
            <p data-gist className="min-w-0 flex-1 basis-48 truncate text-muted-foreground">
              {gist}
            </p>
            {warn?.map((w) => (
              <Mark key={w}>{w}</Mark>
            ))}
          </div>
        )}
      </div>
      {open && (
        <>
          {children}
          {children && (
            <h4 className="border-t bg-muted/50 text-sm font-medium">
              <button
                type="button"
                aria-expanded={thread}
                className="w-full px-3 py-1.5 text-left underline-offset-2 hover:underline"
                onClick={() => setThread(!thread)}
              >
                <Arrow open={thread} />
                Decisions, their work and how it was checked
              </button>
            </h4>
          )}
          {thread && <ThreadView sid={sid} ledger={ledger} ids={ids} />}
        </>
      )}
    </section>
  );
}

// a planned stage opens only when there is something to tell of it
const openable = (b: Block): boolean => b.status !== "planned" || tells(b.chapter);

function ChapterView({
  b,
  status,
  snip,
  open,
  onToggle,
  ledger,
  ids,
}: {
  b: Block;
  status: string; // as the badge of the other tabs says it
  snip: Snip | null; // where the filter found it, when its head does not show that
  open: boolean;
  onToggle: () => void;
  ledger: Ledger;
  ids: Set<string>;
}) {
  const rel = releaseSpan(b.releases);
  return (
    <Section
      sid={b.id}
      title={b.title}
      ledger={ledger}
      ids={ids}
      mark={b.status === "planned" ? "planned" : b.open ? "open" : "done"}
      warn={warnings(b.chapter, snip ? snip[3] : 0)}
      open={open && openable(b)}
      onToggle={openable(b) ? onToggle : undefined}
      gist={
        snip ? (
          <>
            {snip[0]}
            <mark className="rounded-sm bg-amber-200 text-amber-900 dark:bg-amber-900 dark:text-amber-100">{snip[1]}</mark>
            {snip[2]}
          </>
        ) : (
          gist(b.chapter)
        )
      }
      head={
        <>
          <IdLink id={b.id} ledgerIds={ids} />
          <StatusBadge status={status} />
          <span className="text-xs text-muted-foreground">{[window_(b), rel].filter(Boolean).join(" · ")}</span>
        </>
      }
    >
      <ChapterLines b={b} ids={ids} />
    </Section>
  );
}

// ---- the stages: a time line, and the bar above it ------------------------------------

// the order and the opened stages, kept on this computer; a broken value counts as none
type View = { newest: boolean; open: string[] };
function loadView(): View {
  try {
    const v = JSON.parse(localStorage.getItem(VIEW_KEY) ?? "null") as Partial<View> | null;
    if (typeof v?.newest === "boolean" && Array.isArray(v.open) && v.open.every((x) => typeof x === "string")) {
      return { newest: v.newest, open: v.open };
    }
  } catch {
    // storage blocked or not JSON
  }
  return { newest: true, open: [] };
}

// the line's colour is that of the trace's lines
const END = "pl-7 text-xs text-muted-foreground";

// the newer end of the line: an arrow head, pointing where the newer stages are
function Newest({ up }: { up: boolean }) {
  return (
    <div data-end="newest" className={END + " relative flex h-5 " + (up ? "items-end" : "items-start")}>
      <span
        aria-hidden="true"
        className={
          "absolute left-[5px] size-0 border-x-[5px] border-x-transparent " +
          (up ? "bottom-0 border-b-[9px] border-b-muted-foreground" : "top-0 border-t-[9px] border-t-muted-foreground")
        }
      />
      newest
    </div>
  );
}

function Stages({ data, ledger, ids }: { data: Story; ledger: Ledger; ids: Set<string> }) {
  const [view, setView] = useState<View>(loadView);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<string[]>([]);
  const [out, setOut] = useState(false); // "outside a stage" is open
  const root = useRef<HTMLElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const put = (v: Partial<View>): void => {
    const next: View = { ...view, ...v };
    setView(next);
    save(VIEW_KEY, next);
  };
  // Opening or folding leaves the clicked head line where it is: a page that got shorter
  // than the scroll position would be pulled down. So it keeps the height in view, until the
  // filter or "open all" / "fold all" lay it out anew.
  const hold = (on: boolean): void => {
    const el = root.current;
    const page = el?.closest<HTMLElement>("[data-overview]");
    const scroller = page?.parentElement;
    if (page && scroller) page.style.minHeight = on ? `${scroller.scrollTop + scroller.clientHeight}px` : "";
  };
  const narrow = (text: string, st: string[]): void => {
    hold(false);
    setQ(text);
    setStatus(st);
  };

  const by = byId(ledger);
  const statusOf = (b: Block): string => {
    const e = by.get(b.id);
    return e ? shownStatus(e) : b.status;
  };
  const ws = words(q);
  const only = narrowed(status);
  const filtering = ws.length > 0 || only.length > 0;
  const { told, planned } = chapters(data.stages); // told: newest first
  type Hit = { b: Block; snip: Snip | null };
  const fit = (list: Block[]): Hit[] =>
    list.flatMap((b) => {
      if (only.length > 0 && !only.includes(statusOf(b))) return [];
      const snip = found(b, ws);
      return snip === undefined ? [] : [{ b, snip }];
    });
  const done = fit(view.newest ? told : [...told].reverse());
  const next = fit(view.newest ? [...planned].reverse() : planned); // planned: the next one first
  const shown = [...next, ...done];
  const opened = new Set(view.open);

  const item = ({ b, snip }: Hit) => (
    <div key={b.id} className="relative py-1.5 pl-7">
      <ChapterView
        b={b}
        status={statusOf(b)}
        snip={snip}
        open={opened.has(b.id)}
        onToggle={() => {
          hold(true);
          put({ open: opened.has(b.id) ? view.open.filter((x) => x !== b.id) : [...view.open, b.id] });
        }}
        ledger={ledger}
        ids={ids}
      />
    </div>
  );
  // the parts from the oldest end to the newest
  const parts: ReactNode[] = [
    done.length > 0 && (
      <div key="oldest" data-end="oldest" className={END}>
        oldest
      </div>
    ),
    done.length > 0 && (
      <div key="told" className="relative">
        <span aria-hidden="true" className="absolute inset-y-0 left-[9px] w-0.5 bg-muted-foreground" />
        {done.map(item)}
      </div>
    ),
    done.length > 0 && <Newest key="newest" up={view.newest} />,
    next.length > 0 && (
      <div key="planned" className="relative">
        <span aria-hidden="true" className="absolute inset-y-0 left-[9px] border-l-2 border-dashed border-muted-foreground" />
        {next.map(item)}
      </div>
    ),
  ];
  if (view.newest) parts.reverse();
  const clear = (variant: "ghost" | "outline") => (
    <Button variant={variant} size="sm" onClick={() => narrow("", [])}>
      clear
    </Button>
  );

  return (
    // a box like the strip's; clipped, not hidden: that would keep the bar from staying in view
    <section ref={root} data-stages className="@container overflow-clip rounded-lg border">
      <h2 className={HEAD + " text-base font-medium"}>Stages</h2>
      {/* it stays at the top of the page while the stages scroll by; over the marks */}
      <div data-bar className="sticky top-0 z-20 flex flex-wrap items-center gap-2 border-y bg-background px-3 py-2">
        <InputGroup className="w-56">
          <InputGroupInput
            ref={field}
            type="search"
            aria-label="filter stages"
            placeholder="filter stages"
            // the x beside it is the one of every browser
            className="[&::-webkit-search-cancel-button]:appearance-none"
            value={q}
            onChange={(ev) => narrow(ev.target.value, status)}
            onKeyDown={(ev) => {
              if (ev.key !== "Escape" || !q) return;
              ev.preventDefault(); // the detail pane stays
              narrow("", status);
            }}
          />
          {q && (
            <InputGroupAddon align="inline-end">
              <InputGroupButton
                size="icon-xs"
                aria-label="empty the filter"
                onClick={() => {
                  narrow("", status);
                  field.current?.focus();
                }}
              >
                <XIcon />
              </InputGroupButton>
            </InputGroupAddon>
          )}
        </InputGroup>
        <Multi
          label="status"
          options={STATUSES.map((v) => ({ value: v, text: v }))}
          selected={status}
          onChange={(st) => narrow(q, st)}
        />
        <Button variant="outline" size="sm" title="reverse the order" onClick={() => put({ newest: !view.newest })}>
          {view.newest ? <ArrowUpIcon /> : <ArrowDownIcon />}
          {view.newest ? "newest first" : "oldest first"}
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            hold(false);
            put({ open: [...new Set([...view.open, ...shown.filter(({ b }) => openable(b)).map(({ b }) => b.id)])] });
          }}
        >
          open all
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            hold(false);
            const gone = new Set(shown.map(({ b }) => b.id));
            put({ open: filtering ? view.open.filter((x) => !gone.has(x)) : [] });
          }}
        >
          fold all
        </Button>
        {filtering && (
          <>
            <span className="text-xs text-muted-foreground">
              {shown.length} of {count(data.stages.length, "stage")}
            </span>
            {clear("ghost")}
          </>
        )}
      </div>
      <div data-timeline className="px-3 pt-2 pb-3">
        {parts}
      </div>
      {filtering && shown.length === 0 && (
        <div className="flex items-center justify-center gap-2 p-4 text-sm text-muted-foreground">
          no stage fits
          {clear("outline")}
        </div>
      )}
      {!filtering && (
        <div className="mt-3 pr-3 pb-3 pl-10">
          <Section
            sid=""
            title="outside a stage"
            ledger={ledger}
            ids={ids}
            open={out}
            onToggle={() => {
              hold(true);
              setOut(!out);
            }}
            head={
              <span className="text-xs text-muted-foreground">
                {data.unstaged.entries} {data.unstaged.entries === 1 ? "entry" : "entries"}
              </span>
            }
          />
        </div>
      )}
    </section>
  );
}

// When the page gets another width (the detail pane opens or closes, its divider or the window is
// dragged) it may change between one column and two, and its text wraps anew. What one was
// looking at stays at its height: the clicked line, else the topmost line of the stages in view.
// Where it stood has to be known before the change, so it is noted at each scroll, size change
// and click. The observer runs before the page is painted: nothing jumps. A page that is not
// scrolled stays at its top, unless a line was clicked. After a change of the columns the entry
// that is open in the pane is in view, if the page has a line of it.
type Place = { el: Element; top: number };
const topOf = (el: Element): number => el.getBoundingClientRect().top;
const barEnd = (page: Element): number => page.querySelector("[data-bar]")?.getBoundingClientRect().bottom ?? 0;
// the entry that a link opens in the pane; other links only carry the open one along
const opens = (a: Element): string | null => {
  const to = parseRoute(a.getAttribute("href") ?? "");
  return to.tab === "overview" && !to.trace ? to.e : null;
};
function showOpen(page: Element, scroller: Element): void {
  const id = parseRoute(location.hash).e;
  if (!id) return;
  const lines = [...page.querySelectorAll("a[href^='#']")].filter(
    (a) => opens(a) === id && (a.checkVisibility?.() ?? true), // not in a closed fold; jsdom has none
  );
  const { top, bottom } = scroller.getBoundingClientRect();
  const inView = (a: Element): boolean =>
    topOf(a) >= (a.closest("[data-stages]") ? barEnd(page) : top) && a.getBoundingClientRect().bottom <= bottom;
  if (lines.some(inView)) return;
  const off = (a: Element): number => Math.abs(topOf(a) - (top + bottom) / 2);
  lines.sort((a, b) => off(a) - off(b))[0]?.scrollIntoView({ block: "center" });
}
function keepPlace(page: HTMLDivElement): () => void {
  const scroller = page.parentElement;
  const grid = page.querySelector("[data-columns]");
  if (!scroller || !grid || typeof ResizeObserver === "undefined") return () => {}; // jsdom has none
  let width = 0;
  let columns = 0;
  let clicked: Place | undefined;
  let seen: Place | undefined;
  const note = (): void => {
    clicked = undefined;
    const bar = barEnd(page);
    const el =
      scroller.scrollTop > 0
        ? [...page.querySelectorAll("[data-stages] :is(h3,h4,dt,tr,li,p)")].find((x) => x.getBoundingClientRect().bottom > bar)
        : undefined;
    seen = el && { el, top: topOf(el) };
  };
  const click = (ev: Event): void => {
    const el = (ev.target as Element).closest("a[href^='#']");
    if (el && opens(el)) clicked = { el, top: topOf(el) };
  };
  const sized = new ResizeObserver(() => {
    // in two columns the strip does not move with the page: no line of it can be held there
    const now = getComputedStyle(grid).gridTemplateColumns.split(" ").length;
    const held = now > 1 && !clicked?.el.closest("[data-stages]") ? seen : (clicked ?? seen);
    if (width > 0 && page.clientWidth !== width && held?.el.isConnected) scroller.scrollTop += topOf(held.el) - held.top;
    if (width > 0 && now !== columns) showOpen(page, scroller);
    width = page.clientWidth;
    columns = now;
    note();
  });
  sized.observe(page);
  scroller.addEventListener("scroll", note, { passive: true });
  page.addEventListener("click", click, true);
  return () => {
    sized.disconnect();
    scroller.removeEventListener("scroll", note);
    page.removeEventListener("click", click, true);
  };
}

// The whole width carries something: one column, the strip first, or from 88rem on (then each
// column has the 42rem that a list needs to stand as a table) the stages left and the strip
// right. There the strip stays in view beside the stages and scrolls by itself: 5rem are the
// app's header and the space above and below it. The outer box keeps the height that `hold`
// gives it, and in two columns the grid fills it, else the strip would lose its hold; an error
// stands above the grid, or it would get a part of that height.
export function Overview({ ledger, ids }: { ledger: Ledger; ids: Set<string> }) {
  const { data, error, reload } = useStory(ledger);
  const failed = error && <LoadError what="the status page" error={error} retry={() => void reload()} />;
  if (!data) {
    return (
      <div className="p-4 text-sm text-muted-foreground">
        {failed || <p role="status">loading...</p>}
      </div>
    );
  }
  return (
    <div ref={keepPlace} data-overview className="@container flex flex-col gap-6 p-4">
      {failed}
      <div
        data-columns
        className="grid grow grid-cols-1 content-start gap-6 @min-[88rem]:grid-cols-2 @min-[88rem]:content-stretch"
      >
        <div className="@container @min-[88rem]:sticky @min-[88rem]:top-4 @min-[88rem]:order-last @min-[88rem]:max-h-[calc(100vh-5rem)] @min-[88rem]:self-start @min-[88rem]:overflow-y-auto">
          <StripView s={data.strip} ids={ids} now={new Date()} />
        </div>
        <Stages data={data} ledger={ledger} ids={ids} />
      </div>
    </div>
  );
}
