// one stage on the time line
import { HEAD } from "@/components/status/Named";
import { ThreadView } from "@/components/status/Thread";
import { type ReactNode, useState } from "react";
import { BOX, ChapterLines, Mark } from "@/components/shared/Chapter";
import type { Ledger } from "@/lib/types";
import { type Block, gist, releaseSpan, type Snip, tells, warnings, window_ } from "@/lib/overview";
import { IdLink } from "@/components/shared/IdLink";
import { StatusBadge } from "@/components/shared/StatusBadge";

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
export function Section({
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
          {thread && <ThreadView sid={sid} ledger={ledger} />}
        </>
      )}
    </section>
  );
}

// a planned stage opens only when there is something to tell of it
export const openable = (b: Block): boolean => b.status !== "planned" || tells(b.chapter);

export function ChapterView({
  b,
  status,
  snip,
  open,
  onToggle,
  ledger,
}: {
  b: Block;
  status: string; // as the badge of the other tabs says it
  snip: Snip | null; // where the filter found it, when its head does not show that
  open: boolean;
  onToggle: () => void;
  ledger: Ledger;
}) {
  const rel = releaseSpan(b.releases);
  return (
    <Section
      sid={b.id}
      title={b.title}
      ledger={ledger}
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
          <IdLink id={b.id} />
          <StatusBadge status={status} />
          <span className="text-xs text-muted-foreground">{[window_(b), rel].filter(Boolean).join(" · ")}</span>
        </>
      }
    >
      <ChapterLines b={b} />
    </Section>
  );
}
