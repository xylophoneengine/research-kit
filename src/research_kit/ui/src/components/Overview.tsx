// The page the viewer opens on (T-522, D-637): what happened since the last visit, then one
// chapter per stage with its why and its result; its last line opens its thread, the way from
// its decisions to the work and the proof. It draws what story.py computed.
import { useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { EntryIndex, IdLink, Linked } from "@/components/IdLink";
import { StatusBadge } from "@/components/StatusBadge";
import { ROW, Rows, TEXT_BUTTON, useCut, type Col } from "@/components/Rows";
import { Badge } from "@/components/ui/badge";
import { byId, fmtTs, linkify, nat, shownStatus, type Entry, type Ledger } from "@/lib/ledger";
import {
  again, byWho, chapters, count, facts, fetchStory, fetchThread, flip, KIND_WORD, kindOn, KINDS, kinds,
  marks, NOT_RECORDED, postVisit, releaseSpan, shownItems, unrecorded, window_,
  type Block, type Chapter, type Choice, type Commit, type Ref, type Row, type Story, type Strip, type Work,
} from "@/lib/overview";
import { useFetched } from "@/useLedger";

export const VISIT_MS = 60_000; // the page says it is open at most this often
export const QUIET_MS = 5000; // an open thread loads again once the ledger rested this long: it asks git
const KEY = "rk-ui-overview-kinds"; // the strip's switches set by hand: {"<kind>": true|false}
const ITEMS = 12; // items of the strip shown before "show more"
const ROWS = 30; // decisions of a thread shown before "show more"
const FEW = 3;
const PUT_OFF = "#/list?type=deferred&owner=user"; // the user's questions for later, as the list shows them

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

function save(c: Choice): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(c));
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

function LoadError({ what, error, retry }: { what: string; error: string; retry: () => void }) {
  return (
    <p role="alert" className="text-sm">
      could not load {what}: {error}{" "}
      <button type="button" className="text-primary hover:underline" onClick={retry}>
        try again
      </button>
    </p>
  );
}

// the first two columns of a list of entries: the id, a link, and the title, plain
const idCol = (ids: Set<string>): Col<Ref> => ["id", (e) => <IdLink id={e.id} ledgerIds={ids} />];
const TITLE: Col<Ref> = ["title", (e) => e.title];

const Muted = ({ children }: { children: ReactNode }) => <span className="text-muted-foreground">{children}</span>;
const Mark = ({ children }: { children: ReactNode }) => (
  <Badge variant="outline" className="h-auto min-h-5 py-0 align-middle whitespace-normal">
    {children}
  </Badge>
);

// "D-627, T-490", by type, then by number; an id the ledger does not hold says so (IdLink)
function Ids({ of, ids }: { of: string[]; ids: Set<string> }) {
  return [...of].sort(nat).map((x, i) => (
    <span key={x}>
      {i > 0 && ", "}
      <IdLink id={x} ledgerIds={ids} />
    </span>
  ));
}

// an entry as its id and its title
function Named({ e, ids }: { e: Partial<Ref>; ids: Set<string> }) {
  return (
    <>
      <IdLink id={e.id ?? ""} ledgerIds={ids} /> <Linked text={e.title ?? ""} ledgerIds={ids} />
    </>
  );
}

// The strip and each stage are a box: a shaded head, then a block per part. A block's name is a
// lighter head line over the whole width, never a column of its own: that one stood empty and
// took the room of the text. `inline`: a line of text goes on right after the name.
const BOX = "overflow-hidden rounded-lg border";
const HEAD = "bg-muted px-3 py-2";
function Line({ name, inline = false, children }: { name: string; inline?: boolean; children: ReactNode }) {
  return (
    <div className={"border-t text-sm break-words" + (inline ? " px-3 py-2" : "")}>
      <dt className={"font-medium " + (inline ? "mr-2 inline" : "border-b bg-muted/50 px-3 py-1.5")}>{name}</dt>
      <dd className={inline ? "inline" : "px-3 py-2"}>{children}</dd>
    </div>
  );
}

// ---- the strip ----------------------------------------------------------------------

const pill = (on: boolean): string =>
  "rounded-full border px-2.5 py-0.5 text-xs " +
  (on ? "bg-secondary font-medium text-secondary-foreground" : "text-muted-foreground hover:bg-muted");

function StripView({ s, ids, now }: { s: Strip; ids: Set<string>; now: Date }) {
  const [choice, setChoice] = useState<Choice>(load);
  const put = (c: Choice): void => {
    setChoice(c);
    save(c);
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
        <Line name="You were on" inline>
          {s.on.id ? (
            <>
              <Linked text={s.on.title ?? ""} ledgerIds={ids} />{" "}
              <Muted>
                <IdLink id={s.on.id} ledgerIds={ids} />, {fmtTs(s.on.ts ?? "")}
              </Muted>
            </>
          ) : (
            <Muted>not written down when the work last stopped</Muted>
          )}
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
        <Line name="Next" inline>
          {s.next ? <Linked text={s.next} ledgerIds={ids} /> : <Muted>not written down</Muted>}
        </Line>
        <Line name="Needs you" inline={s.needs.length === 0}>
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
              href={PUT_OFF}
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
                href={`/trace?root=${encodeURIComponent(c.short)}`}
                target="_blank"
                rel="noopener noreferrer"
                title="its task, the reason and the result (opens a new tab)"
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

// a stage: its title folds all below the head; its thread opens from the last line, since it asks
// git. `sid` "": outside a stage there is only the thread, so the title opens that.
function Section({
  sid,
  title,
  head,
  children,
  ledger,
  ids,
}: {
  sid: string;
  title: string;
  head: ReactNode;
  children?: ReactNode;
  ledger: Ledger;
  ids: Set<string>;
}) {
  const [open, setOpen] = useState(!!children);
  const [thread, setThread] = useState(!children);
  return (
    <section data-chapter={sid} className={BOX}>
      <div className={HEAD + " flex flex-wrap items-center gap-x-2 gap-y-1 text-sm"}>
        <h3 className="min-w-0 font-medium">
          <button
            type="button"
            aria-expanded={open}
            className="text-left break-words underline-offset-2 hover:underline"
            onClick={() => setOpen(!open)}
          >
            <Arrow open={open} />
            {title}
          </button>
        </h3>
        {head}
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

// Why a stage was there: two lines of it, the rest and its ids on a click. While it is cut its
// text holds no link: the Tab key would reach one that the eye cannot see.
function Why({ c, ids }: { c: Chapter; ids: Set<string> }) {
  const { codes, labels } = useContext(EntryIndex);
  const [open, setOpen] = useState(false);
  const [long, setLong] = useState(false);
  const p = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    const el = p.current;
    if (!el || open || typeof ResizeObserver === "undefined") return; // jsdom has none
    const o = new ResizeObserver(() => setLong(el.scrollHeight > el.clientHeight));
    o.observe(el);
    return () => o.disconnect();
  }, [open, c.why]);
  const linked = c.why_from.length > 0 || linkify(c.why, ids, codes, labels).some((s) => typeof s !== "string");
  return (
    <>
      <p ref={p} className={open ? "" : "line-clamp-2"}>
        {open ? <Linked text={c.why} ledgerIds={ids} /> : c.why === NOT_RECORDED ? <Muted>{c.why}</Muted> : c.why}
        {open && c.why_from.length > 0 && (
          <>
            {" ("}
            <Ids of={c.why_from} ids={ids} />)
          </>
        )}
      </p>
      <div className="flex flex-wrap items-center gap-x-2">
        {marks(c).why.map((x) => (
          <Mark key={x}>{x}</Mark>
        ))}
        {(open || long || linked) && (
          <button type="button" aria-expanded={open} className={TEXT_BUTTON} onClick={() => setOpen(!open)}>
            {open ? "show less" : "show more"}
          </button>
        )}
      </div>
    </>
  );
}

function ChapterView({
  b,
  e,
  ledger,
  ids,
  now,
}: {
  b: Block;
  e: Entry | undefined; // the stage's entry: its badge is the one of the other tabs
  ledger: Ledger;
  ids: Set<string>;
  now: Date;
}) {
  const c = b.chapter;
  const left = facts(c);
  const dropped = c.dropped.filter((d) => !c.turns.some((t) => t.id === d.id));
  const rel = releaseSpan(b.releases);
  return (
    <Section
      sid={b.id}
      title={b.title}
      ledger={ledger}
      ids={ids}
      head={
        <>
          <IdLink id={b.id} ledgerIds={ids} />
          <StatusBadge status={e ? shownStatus(e) : b.status} />
          <span className="text-xs text-muted-foreground">{[window_(b, now), rel].filter(Boolean).join(" · ")}</span>
        </>
      }
    >
      <dl>
        {c.why && (
          <Line name="Why">
            <Why c={c} ids={ids} />
          </Line>
        )}
        {(c.result.length > 0 || c.checked) && (
          <Line name="Result" inline={c.result.length === 0}>
            {c.result.length > 0 && (
              <Rows
                rows={c.result.map((r, i) => ({ ...r, changed: again(c, i) }))}
                main={["sentence", (r) => (
                  <>
                    {r.text} {r.verdict && r.verdict !== "supported" && <Mark>{r.verdict}</Mark>}{" "}
                    {r.changed && (
                      <>
                        <Mark>check again</Mark>{" "}
                        <Muted>
                          <Linked text={r.changed} ledgerIds={ids} />
                        </Muted>
                      </>
                    )}
                  </>
                )]}
                side={[["ids", (r) => r.ids.length > 0 && <Ids of={r.ids} ids={ids} />]]}
              />
            )}
            {c.checked === NOT_RECORDED && <Muted>{NOT_RECORDED}</Muted>}
            {marks(c).result.map((x) => (
              <Mark key={x}>{x}</Mark>
            ))}{" "}
            {c.unchecked && (
              <Muted>
                <Linked text={c.unchecked} ledgerIds={ids} />
              </Muted>
            )}
          </Line>
        )}
        {c.corrections.length > 0 && (
          <Line name="Corrected">
            <Rows rows={c.corrections} main={["correction", (x) => <Linked text={x} ledgerIds={ids} />]} />
          </Line>
        )}
        {c.turns.length > 0 && (
          <Line name="Turns">
            <Rows
              rows={c.turns}
              first={idCol(ids)}
              main={TITLE}
              side={[["what happened", (t) => t.how && <Linked text={t.how} ledgerIds={ids} />]]}
            />
          </Line>
        )}
        {dropped.length > 0 && (
          <Line name="Dropped">
            <Rows rows={dropped} n={FEW} first={idCol(ids)} main={TITLE} />
          </Line>
        )}
        {left.length > 0 && (
          <Line name={b.open ? "So far" : "Now"} inline>
            {left.join(" · ")}
          </Line>
        )}
      </dl>
    </Section>
  );
}

export function Overview({ ledger, ids }: { ledger: Ledger; ids: Set<string> }) {
  const { data, error, reload } = useStory(ledger);
  const failed = error && <LoadError what="the overview" error={error} retry={() => void reload()} />;
  if (!data) {
    return (
      <div className="p-4 text-sm text-muted-foreground">
        {failed || <p role="status">loading...</p>}
      </div>
    );
  }
  const now = new Date();
  const by = byId(ledger);
  const { told, planned } = chapters(data.stages);
  return (
    <div className="@container max-w-5xl space-y-6 p-4">
      {failed}
      <StripView s={data.strip} ids={ids} now={now} />
      <h2 className="mb-3 text-base font-medium">Stages, newest first</h2>
      {planned.length > 0 && (
        <p data-planned className="text-sm">
          <Muted>Planned next: </Muted>
          {planned.map((b, i) => (
            <span key={b.id}>
              {i > 0 && " · "}
              <Named e={b} ids={ids} />
            </span>
          ))}
        </p>
      )}
      {told.map((b) => (
        <ChapterView key={b.id} b={b} e={by.get(b.id)} ledger={ledger} ids={ids} now={now} />
      ))}
      <Section
        sid=""
        title="outside a stage"
        ledger={ledger}
        ids={ids}
        head={
          <span className="text-xs text-muted-foreground">
            {data.unstaged.entries} {data.unstaged.entries === 1 ? "entry" : "entries"}
          </span>
        }
      />
    </div>
  );
}
