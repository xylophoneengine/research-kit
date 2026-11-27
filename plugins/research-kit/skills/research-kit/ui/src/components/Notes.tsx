// Viewer notes and the inbox (DF-3, arch1-r2 R11): the Notes section of the detail pane
// and the `notes` tab. Writes go to the four POST routes; the answer is the new data.
// The user's notes (author "user") are edited and removed here; agent notes (rk note add)
// are removed only. Inbox items are suggestions the lead takes into the ledger.
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { IdLink } from "@/components/IdLink";
import { StatusBadge } from "@/components/StatusBadge";
import { TypeBadge } from "@/components/TypeBadge";
import {
  byId,
  dismissReason,
  ITEM_TYPES,
  newestFirst,
  parseLinks,
  postNotes,
  shownStatus,
  USER,
  type Entry,
  type InboxItem,
  type Ledger,
  type Note,
  type NotesData,
  type NotesRoute,
} from "@/lib/ledger";

type OnNotes = (d: NotesData) => void;
type Send = (path: NotesRoute, body: Record<string, unknown>, done?: () => void) => void;

// one write at a time per place; a refused write shows its error there
function useWrite(onNotes: OnNotes): { busy: boolean; error: string; send: Send } {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send: Send = (path, body, done) => {
    setBusy(true);
    setError("");
    postNotes(path, body).then(
      (d) => {
        setBusy(false);
        onNotes(d);
        done?.();
      },
      (err: unknown) => {
        setBusy(false);
        setError(err instanceof Error ? err.message : String(err));
      },
    );
  };
  return { busy, error, send };
}

const day = (ts: string): string => ts.slice(0, 10);
const linkBtn = "text-primary hover:underline disabled:opacity-50";

function Refused({ error }: { error: string }) {
  return error ? <p role="alert" className="text-xs text-destructive">{error}</p> : null;
}

function LoadError({ what, error }: { what: string; error: string }) {
  return (
    <p role="alert" className="text-xs text-destructive">
      could not load {what}: {error}
    </p>
  );
}

// a link of a note: id, the entry's shown status, a superseded entry's successor
function LinkLine({ id, entries, ids }: { id: string; entries: Map<string, Entry>; ids: Set<string> }) {
  const e = entries.get(id);
  const next = e?.extra.superseded_by;
  return (
    <span className="mr-3 inline-flex flex-wrap items-center gap-1 text-xs">
      <IdLink id={id} ledgerIds={ids} />
      {e && <StatusBadge status={shownStatus(e)} />}
      {typeof next === "string" && (
        <span>
          by <IdLink id={next} ledgerIds={ids} />
        </span>
      )}
    </span>
  );
}

// one note: who and when, the text; edit (the user's notes only) and remove; its links
// when `links` (the tab) is given
function NoteItem({
  n,
  onNotes,
  links,
  from,
}: {
  n: Note;
  onNotes: OnNotes;
  links?: { entries: Map<string, Entry>; ids: Set<string> };
  from?: { id: string; ids: Set<string> }; // D-210: a note on an entry this one supersedes
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(n.text);
  const w = useWrite(onNotes);
  const remove = (): void => {
    if (window.confirm(`Remove ${n.id}? It is hidden, never deleted.`)) {
      w.send("/api/notes/remove", { id: n.id });
    }
  };
  return (
    <li data-note={n.id} data-author={n.author} className="text-sm">
      <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground">
        <span className="font-mono">{n.id}</span>
        <span className={n.author === USER ? "" : "font-semibold text-foreground"}>{n.author}</span>
        <span>
          {day(n.created)}
          {n.updated !== n.created && " (changed)"}
        </span>
        {from && (
          <span>
            from <IdLink id={from.id} ledgerIds={from.ids} />
          </span>
        )}
        {n.author === USER && !editing && (
          <button
            type="button"
            className={linkBtn}
            disabled={w.busy}
            onClick={() => {
              setText(n.text); // crit2 m4: the note as it is now, not as it was at mount
              setEditing(true);
            }}
          >
            edit
          </button>
        )}
        {!editing && (
          <button type="button" className={linkBtn} disabled={w.busy} onClick={remove}>
            remove
          </button>
        )}
      </div>
      {editing ? (
        <form
          className="mt-1 space-y-1"
          onSubmit={(ev) => {
            ev.preventDefault();
            w.send("/api/notes/edit", { id: n.id, text }, () => setEditing(false)); // links stay
          }}
        >
          <Textarea aria-label={`edit ${n.id}`} value={text} onChange={(ev) => setText(ev.target.value)} />
          <div className="flex gap-2 text-xs">
            <button type="submit" className={linkBtn} disabled={w.busy || !text.trim()}>
              save
            </button>
            <button
              type="button"
              className={linkBtn}
              onClick={() => {
                setEditing(false);
                setText(n.text);
              }}
            >
              cancel
            </button>
          </div>
        </form>
      ) : (
        <p className="break-words whitespace-pre-wrap">{n.text}</p>
      )}
      {links && n.links.length > 0 && (
        <div className="mt-1">
          {n.links.map((x) => (
            <LinkLine key={x} id={x} {...links} />
          ))}
        </div>
      )}
      <Refused error={w.error} />
    </li>
  );
}

// the detail pane's Notes section: the live notes on entry `id`, the user's first, then
// agent notes under their own heading; an add box for a new note on this entry
export function EntryNotes({
  id,
  notes,
  error,
  onNotes,
  before = [],
  ids = new Set(),
}: {
  id: string;
  notes: NotesData | null;
  error: string | null;
  onNotes: OnNotes;
  before?: string[]; // D-210: the ids this entry supersedes, nearest first
  ids?: Set<string>; // the ledger's ids, for the `from` links
}) {
  const [text, setText] = useState("");
  const w = useWrite(onNotes);
  // a note on this entry, else on one it supersedes: `from` names that one
  const fromOf = (n: Note): string | undefined =>
    n.links.includes(id) ? id : before.find((b) => n.links.includes(b));
  const on = (notes?.notes ?? []).filter((n) => fromOf(n) !== undefined);
  const user = on.filter((n) => n.author === USER);
  const agent = on.filter((n) => n.author !== USER);
  const item = (n: Note) => {
    const src = fromOf(n);
    return (
      <NoteItem key={n.id} n={n} onNotes={onNotes} from={src && src !== id ? { id: src, ids } : undefined} />
    );
  };
  return (
    <section data-notes className="mt-4">
      <h3 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">Notes</h3>
      {error && <LoadError what="notes" error={error} />}
      {user.length > 0 && (
        <ul className="space-y-2">{user.map(item)}</ul>
      )}
      {agent.length > 0 && (
        <>
          <h4 className="mt-3 mb-1 text-xs font-semibold text-muted-foreground">agent notes</h4>
          <ul className="space-y-2">{agent.map(item)}</ul>
        </>
      )}
      <form
        data-add-note={id}
        className="mt-2 space-y-1"
        onSubmit={(ev) => {
          ev.preventDefault();
          w.send("/api/notes/add", { text, links: [id] }, () => setText(""));
        }}
      >
        <Textarea
          aria-label={`new note on ${id}`}
          placeholder="a note on this entry (only you can change it)"
          value={text}
          onChange={(ev) => setText(ev.target.value)}
        />
        <Button type="submit" size="sm" variant="outline" disabled={w.busy || !text.trim()}>
          add note
        </Button>
      </form>
      <Refused error={w.error} />
    </section>
  );
}

const ITEM_ORDER: InboxItem["status"][] = ["pending", "migrated", "dismissed"];

function ItemLine({ it, ids, onNotes }: { it: InboxItem; ids: Set<string>; onNotes: OnNotes }) {
  const w = useWrite(onNotes);
  // D-211: the user withdraws their own pending suggestion (dismissed, kept)
  const withdraw = (): void => {
    if (window.confirm(`Withdraw ${it.id}? It is kept as dismissed.`)) {
      w.send("/api/inbox/withdraw", { id: it.id });
    }
  };
  return (
    <li data-item={it.id} data-status={it.status} className="text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs">{it.id}</span>
        <TypeBadge type={it.type} />
        <span className="font-medium">{it.title}</span>
        <span className="text-xs text-muted-foreground">
          {it.status} {day(it.updated)}
        </span>
        {it.status === "migrated" && (
          <span className="text-xs">
            as <IdLink id={it.entry} ledgerIds={ids} />
          </span>
        )}
        {it.status === "pending" && (
          <button type="button" className={"text-xs " + linkBtn} disabled={w.busy} onClick={withdraw}>
            withdraw
          </button>
        )}
      </div>
      <Refused error={w.error} />
      {it.status === "dismissed" && (
        <p className="text-xs text-muted-foreground">reason: {dismissReason(it)}</p>
      )}
      <p className="break-words whitespace-pre-wrap text-xs">{it.text}</p>
      {it.links.length > 0 && (
        <p className="text-xs text-muted-foreground">
          links:{" "}
          {it.links.map((x) => (
            <span key={x} className="mr-1">
              <IdLink id={x} ledgerIds={ids} />
            </span>
          ))}
        </p>
      )}
    </li>
  );
}

function ItemForm({ onNotes }: { onNotes: OnNotes }) {
  const [type, setType] = useState<string>(ITEM_TYPES[0]);
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [links, setLinks] = useState("");
  const w = useWrite(onNotes);
  return (
    <form
      data-add-item
      className="mt-2 grid max-w-xl gap-1"
      onSubmit={(ev) => {
        ev.preventDefault();
        w.send("/api/inbox/add", { type, title, text, links: parseLinks(links) }, () => {
          setTitle("");
          setText("");
          setLinks("");
        });
      }}
    >
      <div className="flex gap-1">
        <select
          aria-label="type"
          className="h-8 rounded-lg border border-input bg-transparent px-2 text-sm"
          value={type}
          onChange={(ev) => setType(ev.target.value)}
        >
          {ITEM_TYPES.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
        <Input aria-label="title" placeholder="title (one line)" value={title} onChange={(ev) => setTitle(ev.target.value)} />
      </div>
      <Textarea aria-label="text" placeholder="what and why" value={text} onChange={(ev) => setText(ev.target.value)} />
      <Input
        aria-label="links"
        placeholder="ledger ids, e.g. T-12 D-3 (optional)"
        value={links}
        onChange={(ev) => setLinks(ev.target.value)}
      />
      <div>
        <Button type="submit" size="sm" variant="outline" disabled={w.busy || !title.trim() || !text.trim()}>
          add to inbox
        </Button>
      </div>
      <Refused error={w.error} />
    </form>
  );
}

// the `notes` tab: the inbox (add form, items by status) and every live note, newest first
export function NotesTab({
  ledger,
  notes,
  error,
  onNotes,
}: {
  ledger: Ledger;
  notes: NotesData | null;
  error: string | null;
  onNotes: OnNotes;
}) {
  const entries = useMemo(() => byId(ledger), [ledger]);
  const ids = useMemo(() => new Set(entries.keys()), [entries]);
  const items = ITEM_ORDER.flatMap((s) => (notes?.inbox ?? []).filter((it) => it.status === s));
  return (
    <div className="space-y-6 p-3">
      <section data-block="inbox">
        <h2 className="text-base font-medium">Inbox</h2>
        <p className="text-xs text-muted-foreground">
          suggestions for the ledger: the lead turns one into an entry, or dismisses it after asking you;
          withdraw your own while it is pending (to change one, withdraw it and add a new one)
        </p>
        <ItemForm onNotes={onNotes} />
        {error ? (
          <LoadError what="the inbox" error={error} />
        ) : (
          <ul className="mt-3 space-y-2">
            {items.map((it) => (
              <ItemLine key={it.id} it={it} ids={ids} onNotes={onNotes} />
            ))}
          </ul>
        )}
      </section>
      <section data-block="notes">
        <h2 className="text-base font-medium">Notes</h2>
        {error ? (
          <LoadError what="notes" error={error} />
        ) : (
          <ul className="mt-2 space-y-3">
            {newestFirst(notes?.notes ?? []).map((n) => (
              <NoteItem key={n.id} n={n} onNotes={onNotes} links={{ entries, ids }} />
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
