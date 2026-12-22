// The page the viewer opens on (T-522, D-637): what happened since the last visit, then one
// chapter per stage with its why and its result; a click on a stage opens its thread, the way
// from its decisions to the work and the proof. It draws what story.py computed.
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { IdLink, Linked } from "@/components/IdLink";
import { StatusBadge } from "@/components/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { byId, shownStatus, type Entry, type Ledger } from "@/lib/ledger";
import {
  again, byWho, chapters, count, facts, fetchStory, fetchThread, flip, KIND_WORD, kindCount, kindOn, KINDS, kinds,
  marks, NOT_RECORDED, postVisit, releaseSpan, shownItems, unrecorded, when, window_,
  type Block, type Choice, type Commit, type Ref, type Row, type Story, type Strip, type Work,
} from "@/lib/overview";
import { useFetched } from "@/useLedger";

export const VISIT_MS = 60_000; // the page says it is open at most this often
export const QUIET_MS = 5000; // an open thread loads again once the ledger rested this long: it asks git
const KEY = "rk-ui-overview-kinds"; // the strip's switches set by hand: {"<kind>": true|false}
const ITEMS = 12; // items of the strip shown before "show earlier"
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

// a list cut to its first `n` rows and a button for the rest
function Cut<T>({
  rows,
  n,
  children,
}: {
  rows: T[];
  n: number;
  children: (r: T, before: T | undefined) => ReactNode;
}) {
  const [all, setAll] = useState(false);
  const extra = rows.length - n;
  return (
    <ul className="space-y-0.5">
      {(all ? rows : rows.slice(0, n)).map((r, i) => children(r, rows[i - 1]))}
      {extra > 0 && (
        <li>
          <button
            type="button"
            aria-expanded={all}
            className="text-xs text-muted-foreground underline-offset-2 hover:underline"
            onClick={() => setAll(!all)}
          >
            {all ? "show fewer" : `show ${extra} more`}
          </button>
        </li>
      )}
    </ul>
  );
}

const Muted = ({ children }: { children: ReactNode }) => <span className="text-muted-foreground">{children}</span>;
const Mark = ({ children }: { children: ReactNode }) => (
  <Badge variant="outline" className="align-middle whitespace-normal">
    {children}
  </Badge>
);

// a text of the ledger: its ids are links; what an older kit did not ask for is muted
function Said({ text, ids }: { text: string; ids: Set<string> }) {
  return text === NOT_RECORDED ? <Muted>{text}</Muted> : <Linked text={text} ledgerIds={ids} />;
}

// "(T-490, D-627)" behind a sentence; an id the ledger does not hold says so (IdLink)
function Ids({ of, ids }: { of: string[]; ids: Set<string> }) {
  if (of.length === 0) return null;
  return (
    <>
      {" ("}
      {of.map((x, i) => (
        <span key={x}>
          {i > 0 && ", "}
          <IdLink id={x} ledgerIds={ids} />
        </span>
      ))}
      {")"}
    </>
  );
}

// an entry as its id and its title
function Named({ e, ids }: { e: Partial<Ref>; ids: Set<string> }) {
  return (
    <>
      <IdLink id={e.id ?? ""} ledgerIds={ids} /> <Linked text={e.title ?? ""} ledgerIds={ids} />
    </>
  );
}

function Line({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="contents">
      <dt className="text-muted-foreground">{name}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  );
}
const LINES = "grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm";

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
  const day = (ts: string): string => when(ts, now).split(",")[0];
  // a visit while the clock was wrong: the lines it knew decide, its date says nothing
  const visit = new Date(s.since) > now ? "dated ahead of this computer's clock" : when(s.since, now);
  return (
    <section data-strip>
      <h2 className="mb-2 text-base font-medium">
        {s.known ? "Since your last visit" : "The last seven days"}{" "}
        <span className="text-sm font-normal text-muted-foreground">
          {s.known ? `(${visit})` : `(since ${day(s.since)}; no earlier visit is known on this computer)`}
        </span>
      </h2>
      <dl className={LINES}>
        <Line name="You were on">
          {s.on.id ? (
            <>
              <Linked text={s.on.title ?? ""} ledgerIds={ids} />{" "}
              <Muted>
                <IdLink id={s.on.id} ledgerIds={ids} />, {when(s.on.ts ?? "", now)}
              </Muted>
            </>
          ) : (
            <Muted>not written down when the work last stopped</Muted>
          )}
        </Line>
        <Line name="Then">
          <div data-items>
            {items.length === 0 && (
              <Muted>{s.items.length ? "nothing of the kinds switched on below" : "nothing happened"}</Muted>
            )}
            <Cut rows={items} n={ITEMS}>
              {(x, before) => (
                <li key={`${x.id} ${x.kind}`} data-item={x.id} className="flex gap-2">
                  <span className="w-12 shrink-0 whitespace-nowrap text-muted-foreground">
                    {before && day(before.ts) === day(x.ts) ? "" : day(x.ts)}
                  </span>
                  <span className="w-10 shrink-0 text-muted-foreground">{when(x.ts, now).split(", ")[1]}</span>
                  <span className="min-w-0 break-words">
                    <Muted>
                      <Linked text={x.what || x.kind} ledgerIds={ids} />
                    </Muted>{" "}
                    <Named e={x} ids={ids} />
                    {x.stage && (
                      <Muted>
                        {" · "}
                        <IdLink id={x.stage} ledgerIds={ids} />
                      </Muted>
                    )}
                  </span>
                </li>
              )}
            </Cut>
            {s.items_total > s.items.length && (
              <p className="text-xs text-muted-foreground">
                {s.items.length} of {s.items_total} changes; the timeline tab has them all
              </p>
            )}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5" role="group" aria-label="what the list shows">
            <button
              type="button"
              aria-pressed={Object.keys(choice).length === 0}
              title="releases, stages, decisions, pinned events, dropped and finished work"
              className={pill(Object.keys(choice).length === 0)}
              onClick={() => put({})}
            >
              default
            </button>
            <button
              type="button"
              aria-pressed={all}
              className={pill(all)}
              onClick={() => put(Object.fromEntries(KINDS.map((k) => [k, true])))}
            >
              all
            </button>
            {KINDS.map((k) => (
              <button
                key={k}
                type="button"
                aria-pressed={kindOn(choice, k)}
                className={pill(kindOn(choice, k))}
                onClick={() => put(flip(choice, k))}
              >
                {KIND_WORD[k]} {kindCount(s, choice, k)}
              </button>
            ))}
          </div>
        </Line>
        <Line name="Next">
          {s.next ? <Linked text={s.next} ledgerIds={ids} /> : <Muted>not written down</Muted>}
        </Line>
        <Line name="Needs you">
          {s.needs.length + s.put_off === 0 && <Muted>nothing waits for you</Muted>}
          {s.needs.length > 0 && (
            <Cut rows={s.needs} n={ITEMS}>
              {(x) => (
                <li key={x.id}>
                  <Named e={x} ids={ids} /> <Muted>({x.why})</Muted>
                </li>
              )}
            </Cut>
          )}
          {s.put_off > 0 && (
            <a href={PUT_OFF} className="text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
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
  return (
    <Cut rows={of} n={FEW}>
      {(c) => (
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
      )}
    </Cut>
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
    <li className="border-t py-1.5 first:border-t-0">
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
          <Badge key={g} variant="secondary">
            {g}
          </Badge>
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

// a folded list of entries that need no line of their own
function Fold({ of, ids, children }: { of: Ref[]; ids: Set<string>; children: ReactNode }) {
  if (of.length === 0) return null;
  return (
    <details>
      <summary className="cursor-pointer text-muted-foreground">{children}</summary>
      <ul className="mt-1 space-y-0.5">
        {of.map((e) => (
          <li key={e.id}>
            <Named e={e} ids={ids} />
          </li>
        ))}
      </ul>
    </details>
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
    <div data-thread className="mt-2 ml-1 space-y-2 border-l pl-3 text-sm">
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
          {rows.length > 0 && (
            <Cut rows={rows} n={ROWS}>
              {(r) => <RowView key={r.decision.id ?? ""} r={r} ids={ids} />}
            </Cut>
          )}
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

// a stage's head line, its lines and, once opened, its thread; `sid` "": outside a stage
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
  const [open, setOpen] = useState(false);
  return (
    <section data-chapter={sid} className="border-t pt-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        <h3 className="min-w-0 font-medium">
          <button
            type="button"
            aria-expanded={open}
            title={`${open ? "hide" : "show"} the decisions, their work and how it was checked`}
            className="text-left break-words underline-offset-2 hover:underline"
            onClick={() => setOpen(!open)}
          >
            <span aria-hidden="true" className="inline-block w-4 text-muted-foreground">
              {open ? "▾" : "▸"}
            </span>
            {title}
          </button>
        </h3>
        {head}
      </div>
      <div className="pl-4">
        {children}
        {open && <ThreadView sid={sid} ledger={ledger} ids={ids} />}
      </div>
    </section>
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
  const m = marks(c);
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
      <dl className={"mt-1 " + LINES}>
        {c.why && (
          <Line name="Why">
            <Said text={c.why} ids={ids} />
            <Ids of={c.why_from} ids={ids} /> {m.why.map((x) => <Mark key={x}>{x}</Mark>)}
          </Line>
        )}
        {(c.result.length > 0 || c.checked) && (
          <Line name="Result">
            {c.result.length > 0 && (
              <ul className="space-y-0.5">
                {c.result.map((r, i) => {
                  const changed = again(c, i);
                  return (
                    <li key={i}>
                      <Linked text={r.text} ledgerIds={ids} />
                      <Ids of={r.ids} ids={ids} />{" "}
                      {r.verdict && r.verdict !== "supported" && <Mark>{r.verdict}</Mark>}{" "}
                      {changed && (
                        <>
                          <Mark>check again</Mark>{" "}
                          <Muted>
                            <Linked text={changed} ledgerIds={ids} />
                          </Muted>
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
            {c.checked === NOT_RECORDED && <Muted>{NOT_RECORDED}</Muted>}
            {m.result.map((x) => (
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
            <ul className="space-y-0.5">
              {c.corrections.map((x, i) => (
                <li key={i}>
                  <Linked text={x} ledgerIds={ids} />
                </li>
              ))}
            </ul>
          </Line>
        )}
        {c.turns.length > 0 && (
          <Line name="Turns">
            <ul className="space-y-0.5">
              {c.turns.map((t) => (
                <li key={t.id}>
                  <Named e={t} ids={ids} />{" "}
                  {t.how && (
                    <Muted>
                      (<Linked text={t.how} ledgerIds={ids} />)
                    </Muted>
                  )}
                </li>
              ))}
            </ul>
          </Line>
        )}
        {dropped.length > 0 && (
          <Line name="Dropped">
            <Cut rows={dropped} n={FEW}>
              {(d) => (
                <li key={d.id}>
                  <Named e={d} ids={ids} />
                </li>
              )}
            </Cut>
          </Line>
        )}
        {left.length > 0 && <Line name={b.open ? "So far" : "Now"}>{left.join(" · ")}</Line>}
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
    <div className="max-w-5xl space-y-4 p-4">
      {failed}
      <StripView s={data.strip} ids={ids} now={now} />
      <h2 className="sr-only">Stages, newest first</h2>
      {planned.length > 0 && (
        <p data-planned className="border-t pt-3 text-sm">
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
