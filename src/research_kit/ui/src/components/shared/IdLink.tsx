import { createContext, useCallback, useContext, useRef, useState } from "react";
import { LoadError } from "@/components/shared/LoadError";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { TypeBadge } from "@/components/shared/TypeBadge";
import { typeClasses } from "@/lib/typeColor";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { fetchEntry } from "@/lib/api";
import { about, labelOf, shownStatus } from "@/lib/entry";
import { linkify } from "@/lib/links";
import { formatRoute, parseRoute } from "@/lib/route";
import type { Entry } from "@/lib/types";
import { useOfLedger } from "@/useLedger";

// provided once by App: id -> entry (hover preview, link colour) and stage
// code -> stage id (see stageCodes), label -> entry id (see labelIndex)
export type Index = {
  entries: Map<string, Entry>;
  codes: Map<string, string>;
  labels: Map<string, string>;
};
export const EntryIndex = createContext<Index>({
  entries: new Map(),
  codes: new Map(),
  labels: new Map(),
});

// true inside the trace layer: a link there shows its entry in the layer's pane (`te`)
export const InOverlay = createContext(false);

type AboutProps = { e: Entry; children: (a: { text: string; mark: string }) => React.ReactNode };

// The text about an entry of the list, asked for while it is on screen and again when the
// ledger changes; `children` draws it. For an entry that has one (`e.text`). Keyed: a table row
// can come to stand for another entry, and then starts anew, without the text or the error of
// the one before.
export function AboutText(props: AboutProps) {
  return <TextOf key={props.e.id} {...props} />;
}

function TextOf({ e, children }: AboutProps) {
  const load = useCallback(() => fetchEntry(e.id), [e.id]);
  const { data, error, reload } = useOfLedger(load, useContext(EntryIndex));
  const a = data && about(data.entry);
  return (
    <>
      {error && <LoadError what={e.id} error={error} retry={() => void reload()} className="" />}
      {a ? children(a) : !error && <span role="status">loading...</span>}
    </>
  );
}

function Preview({ e }: { e: Entry }) {
  return (
    <div className="space-y-1 text-xs">
      <div className="flex flex-wrap items-center gap-1">
        <span className="font-mono font-semibold">{e.id}</span>
        {labelOf(e) && <span className="font-mono text-muted-foreground">{labelOf(e)}</span>}
        <TypeBadge type={e.type} />
        <StatusBadge status={shownStatus(e)} />
      </div>
      <div className="font-medium break-words">{e.title}</div>
      <div className="text-muted-foreground">
        owner {e.owner || "-"} · stage {e.stage || "-"}
      </div>
      {e.text && (
        <div className="break-words whitespace-pre-wrap text-muted-foreground">
          <AboutText e={e}>
            {(a) => (
              <>
                {a.mark && <span className="font-medium">{a.mark} </span>}
                {a.text.length > 200 ? a.text.slice(0, 200) + "…" : a.text}
              </>
            )}
          </AboutText>
        </div>
      )}
    </div>
  );
}

// Keeps the current tab and filters, sets `e`. An id that is not in the
// ledger is plain text plus a muted "unknown". A known id shows a preview
// card after a short hover (plain text inside, no links).
export function IdLink({
  id,
  children,
  quiet,
}: {
  id: string;
  children?: React.ReactNode;
  quiet?: boolean; // in a title: the title's own look, only underlined (T-563)
}) {
  const entry = useContext(EntryIndex).entries.get(id);
  const over = useContext(InOverlay);
  if (!entry) {
    return (
      <span>
        <span className="whitespace-nowrap">{children ?? id}</span> <span className="text-xs text-muted-foreground">unknown</span>
      </span>
    );
  }
  const href = formatRoute({ ...parseRoute(location.hash), ...(over ? { te: id } : { e: id }) });
  const a = (
    <a
      href={href}
      className={
        quiet
          ? "whitespace-nowrap underline underline-offset-2"
          : "font-mono whitespace-nowrap underline-offset-2 hover:underline " + typeClasses(entry.type).text
      }
    >
      {children ?? id}
    </a>
  );
  return <Hover card={<Preview e={entry} />}>{a}</Hover>;
}

// the preview card goes away on a click, and stays away until the pointer or the focus left
function Hover({ children, card }: { children: React.ReactNode; card: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const clicked = useRef(false);
  const left = (): void => void (clicked.current = false);
  return (
    <HoverCard openDelay={350} closeDelay={80} open={open} onOpenChange={(v) => setOpen(v && !clicked.current)}>
      <HoverCardTrigger
        asChild
        onClick={() => {
          clicked.current = true;
          setOpen(false);
        }}
        onPointerLeave={left}
        onBlur={left}
      >
        {children}
      </HoverCardTrigger>
      <HoverCardContent className="w-80">{card}</HoverCardContent>
    </HoverCard>
  );
}

// text with every existing entry id, label and stage code turned into an IdLink;
// the rest stays text. `own`: stage code of the entry the text belongs to
export function Linked({
  text,
  own,
  quiet,
}: {
  text: string;
  own?: string;
  quiet?: boolean; // the links look like the text around them (IdLink)
}) {
  const { entries, codes, labels } = useContext(EntryIndex);
  return (
    <>
      {linkify(text, entries, codes, labels, own).map((s, i) =>
        typeof s === "string" ? (
          <span key={i}>{s}</span>
        ) : (
          // a stage code, label or work item keeps its own text; link and card are the entry's
          <IdLink key={i} id={s.id} quiet={quiet}>
            {s.text}
          </IdLink>
        ),
      )}
    </>
  );
}
