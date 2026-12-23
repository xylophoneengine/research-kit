// A stage's chapter: why it was there, what it brought, what changed its course. The overview
// (T-522) draws it under the stage's head line, the details pane of a stage above its other
// blocks (T-562), from the same data.
import { useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { EntryIndex, IdLink, Linked } from "@/components/IdLink";
import { MORE, Rows, type Col } from "@/components/Rows";
import { Badge } from "@/components/ui/badge";
import { linkify, nat, type Ledger } from "@/lib/ledger";
import {
  again, facts, fetchStageStory, marks, NOT_RECORDED, tells, type Block, type Chapter, type Ref,
} from "@/lib/overview";
import { useFetched } from "@/useLedger";

export const FEW = 3;

// the first two columns of a list of entries: the id, a link, and the title, plain
export const idCol = (ids: Set<string>): Col<Ref> => ["id", (e) => <IdLink id={e.id} ledgerIds={ids} />];
export const TITLE: Col<Ref> = ["title", (e) => e.title];

export const Muted = ({ children }: { children: ReactNode }) => (
  <span className="text-muted-foreground">{children}</span>
);
export const Mark = ({ children }: { children: ReactNode }) => (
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

// The strip and each stage are a box: a shaded head, then a block per part. A block's name is a
// lighter head line over the whole width, never a column of its own: that one stood empty and
// took the room of the text. `inline`: a line of text goes on right after the name.
export const BOX = "overflow-hidden rounded-lg border";
export function Line({ name, inline = false, children }: { name: string; inline?: boolean; children: ReactNode }) {
  return (
    <div className={"border-t text-sm break-words" + (inline ? " px-3 py-2" : "")}>
      <dt className={"font-medium " + (inline ? "mr-2 inline" : "border-b bg-muted/50 px-3 py-1.5")}>{name}</dt>
      <dd className={inline ? "inline" : "px-3 py-2"}>{children}</dd>
    </div>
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
          <button type="button" aria-expanded={open} className={MORE} onClick={() => setOpen(!open)}>
            {open ? "show less" : "show more"}
          </button>
        )}
      </div>
    </>
  );
}

export function ChapterLines({ b, ids }: { b: Block; ids: Set<string> }) {
  const c = b.chapter;
  const left = facts(c);
  const dropped = c.dropped.filter((d) => !c.turns.some((t) => t.id === d.id));
  return (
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
  );
}

// The chapter in the details pane of stage `sid`. It loads again when the ledger changes; a
// stage with nothing to tell shows no block.
export function StageChapter({ sid, ledger, ids }: { sid: string; ledger: Ledger; ids: Set<string> }) {
  const read = useCallback(() => fetchStageStory(sid), [sid]);
  const { data, error, reload } = useFetched(read);
  useEffect(() => {
    void reload();
  }, [ledger, reload]);
  const b = data?.stages[0];
  return (
    <>
      {(error || !data) && (
        <p role="status" className="mt-4 text-xs text-muted-foreground">
          {error ? (
            <>
              could not load why and result: {error}{" "}
              <button type="button" className={MORE} onClick={() => void reload()}>
                try again
              </button>
            </>
          ) : (
            "loading why and result..."
          )}
        </p>
      )}
      {b && tells(b.chapter) && (
        // the box has its own line on top: the first block draws none
        <div data-stage-chapter className={"@container mt-4 [&>dl>div:first-child]:border-t-0 " + BOX}>
          <ChapterLines b={b} ids={ids} />
        </div>
      )}
    </>
  );
}
