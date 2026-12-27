// a stage's thread: from its decisions to the work and the proof
import { FEW, idCol, Mark, Muted, TITLE } from "@/components/shared/Chapter";
import { ROW, Rows, useCut } from "@/components/shared/Rows";
import {
  byWho,
  type Commit,
  fetchThread,
  kinds,
  NOT_RECORDED,
  type Ref,
  type Row,
  unrecorded,
  type Work,
} from "@/lib/overview";
import { count } from "@/lib/utils";
import { traceHref } from "@/lib/trace";
import { Named } from "@/components/status/Named";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { IdLink, Linked } from "@/components/shared/IdLink";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { nat } from "@/lib/entry";
import { pill } from "@/components/status/Strip";
import { LoadError } from "@/components/shared/LoadError";
import type { Ledger } from "@/lib/types";
import { useFetched } from "@/useLedger";

export const QUIET_MS = 5000; // an open thread loads again once the ledger rested this long: it asks git

const ROWS = 30; // decisions of a thread shown before "show more"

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

function Piece({ w }: { w: Work }) {
  const proof = said(w.proof);
  const more: ReactNode[] = [
    ...(w.via ? [<>through <IdLink id={w.via} /></>] : []),
    ...(w.files ? [count(w.files, "file")] : []),
  ];
  return (
    <li>
      <Named e={w} /> <StatusBadge status={w.status} /> <Muted>{byWho(w.by)}</Muted>
      {(proof || more.length > 0) && (
        <p className="text-xs break-words text-muted-foreground">
          {proof && (
            <>
              how it was checked: <Linked text={proof} />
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

function RowView({ r }: { r: Row }) {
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
            <Named e={d} /> {!decided && r.state && <StatusBadge status={r.state} />}{" "}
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
              because: <Linked text={because} />
            </>
          )}
          {because && (state || r.then) && " · "}
          {(state || r.then) && (
            <>
              what followed: <Linked text={[state, r.then].filter(Boolean).join(", ")} />
            </>
          )}
        </p>
      )}
      {r.work.length > 0 && (
        <ul className="mt-1 ml-1 space-y-1 border-l pl-3">
          {r.work.map((w) => (
            <Piece key={w.id} w={w} />
          ))}
        </ul>
      )}
    </li>
  );
}

// a folded list of entries that need no line of their own, by type, then by number
function Fold({ of, children }: { of: Ref[]; children: ReactNode }) {
  if (of.length === 0) return null;
  return (
    <details>
      <summary className="cursor-pointer text-muted-foreground">{children}</summary>
      <Rows rows={[...of].sort((a, b) => nat(a.id, b.id))} first={idCol} main={TITLE} />
    </details>
  );
}

function RowList({ rows }: { rows: Row[] }) {
  const [shown, more] = useCut(rows, ROWS);
  return (
    <div>
      <ul>
        {shown.map((r) => (
          <RowView key={r.decision.id ?? ""} r={r} />
        ))}
      </ul>
      {more}
    </div>
  );
}

export function ThreadView({ sid, ledger }: { sid: string; ledger: Ledger }) {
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
                  <Named e={o} /> <Muted>{byWho(o.by)}</Muted>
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
          {rows.length > 0 && <RowList rows={rows} />}
          {t.commits.length > 0 && (
            <div>
              <Muted>commits that name no task</Muted>
              <Commits of={t.commits} />
            </div>
          )}
          {!only && (
            <>
              <Fold of={t.silent}>
                {count(t.silent.length, "decision")} without work that names {t.silent.length === 1 ? "it" : "them"}, and
                no word on what followed
              </Fold>
              <Fold of={t.rest}>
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
