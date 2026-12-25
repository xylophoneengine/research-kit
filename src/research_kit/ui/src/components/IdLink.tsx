import { createContext, useCallback, useContext } from "react";
import { LoadError } from "@/components/LoadError";
import { StatusBadge } from "@/components/StatusBadge";
import { TypeBadge } from "@/components/TypeBadge";
import { typeClasses } from "@/lib/typeColor";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import {
  about, fetchEntry, formatRoute, labelOf, linkify, NEW_SEARCH, parseRoute, shownStatus, type Entry,
} from "@/lib/ledger";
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
  ledgerIds,
  children,
  quiet,
}: {
  id: string;
  ledgerIds: Set<string>;
  children?: React.ReactNode;
  quiet?: boolean; // in a title: the title's own look, only underlined (T-563)
}) {
  const entry = useContext(EntryIndex).entries.get(id);
  const over = useContext(InOverlay);
  if (!ledgerIds.has(id)) {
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
          : "font-mono whitespace-nowrap underline-offset-2 hover:underline " + typeClasses(entry?.type).text
      }
    >
      {children ?? id}
    </a>
  );
  if (!entry) return a;
  return (
    <HoverCard openDelay={350} closeDelay={80}>
      <HoverCardTrigger asChild>{a}</HoverCardTrigger>
      <HoverCardContent className="w-80">
        <Preview e={entry} />
      </HoverCardContent>
    </HoverCard>
  );
}

// text with every existing entry id, label and stage code turned into an IdLink;
// the rest stays text. `own`: stage code of the entry the text belongs to
export function Linked({
  text,
  ledgerIds,
  own,
  quiet,
}: {
  text: string;
  ledgerIds: Set<string>;
  own?: string;
  quiet?: boolean; // the links look like the text around them (IdLink)
}) {
  const { codes, labels } = useContext(EntryIndex);
  return (
    <>
      {linkify(text, ledgerIds, codes, labels, own).map((s, i) =>
        typeof s === "string" ? (
          <span key={i}>{s}</span>
        ) : "label" in s ? (
          <LabelLink key={i} label={s.label} />
        ) : (
          // a stage code, label or work item keeps its own text; link and card are the entry's
          <IdLink key={i} id={s.id} ledgerIds={ledgerIds} quiet={quiet}>
            {s.text}
          </IdLink>
        ),
      )}
    </>
  );
}

// A work-item label (W6b) is a search term: a click searches for it on the
// List tab and keeps the open entry. No entry is guessed, no hover card.
function LabelLink({ label }: { label: string }) {
  // in the trace layer it stays text: the search would change the page below
  if (useContext(InOverlay)) return <span>{label}</span>;
  const href = formatRoute({ ...parseRoute(location.hash), ...NEW_SEARCH, tab: "list", q: label });
  return (
    <a
      href={href}
      title={`search for ${label}`}
      className="text-muted-foreground underline decoration-dashed underline-offset-2 hover:text-foreground"
    >
      {label}
    </a>
  );
}
