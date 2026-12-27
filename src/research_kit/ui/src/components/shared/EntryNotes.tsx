// the notes of an entry and the box that writes one
import type { Entry, Note, NotesData } from "@/lib/types";
import { type NotesRoute, postNotes } from "@/lib/api";
import { useEffect, useState, useSyncExternalStore } from "react";
import { fmtTs, shownStatus } from "@/lib/entry";
import { IdLink } from "@/components/shared/IdLink";
import { StatusBadge } from "@/components/shared/StatusBadge";
import { Textarea } from "@/components/ui/textarea";
import { USER } from "@/lib/notes";
import { Button } from "@/components/ui/button";
import { LoadError } from "@/components/shared/LoadError";

export type OnNotes = (d: NotesData) => void;

type Send = (path: NotesRoute, body: Record<string, unknown>, done?: () => void) => void;

// one write at a time per place; a refused write shows its error there
export function useWrite(onNotes: OnNotes): { busy: boolean; error: string; send: Send } {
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

export const day = (ts: string): string => fmtTs(ts).slice(0, 10); // the local day (DB-189)

const linkBtn = "text-primary hover:underline disabled:opacity-50";

export function Refused({ error }: { error: string }) {
  return error ? <p role="alert" className="text-xs text-destructive">{error}</p> : null;
}

// a link of a note: id, the entry's shown status, a superseded entry's successor
export function LinkLine({ id, entries }: { id: string; entries: Map<string, Entry> }) {
  const e = entries.get(id);
  const next = e?.extra.superseded_by;
  return (
    <span className="mr-3 inline-flex flex-wrap items-center gap-1 text-xs">
      <IdLink id={id} />
      {e && <StatusBadge status={shownStatus(e)} />}
      {typeof next === "string" && (
        <span>
          by <IdLink id={next} />
        </span>
      )}
    </span>
  );
}

// the word at a note or item that may mean another entry, as `rk note list` says it
export const doubt = (x: { maybe?: string[][] }): string =>
  x.maybe?.length ? `(${x.maybe.map((ids) => ids.join(" or ")).join(", ")}: an older kit did not say which)` : "";

// what is typed and not stored yet: beside the boxes, so that closing a pane loses none, and two
// boxes of one entry (pane and trace layer) show one text; gone with a reload of the page
const drafts = new Map<string, string>(); // new notes and suggestions (DB-310)

// changed notes (DB-375); `base`: what the note said when its box was opened
// `typed`: something was typed, also if it says what the note said before
type Edit = { text: string; base: string; typed?: boolean };

const edits = new Map<string, Edit>();

// whether its box may go by itself: nothing is typed, or it says what the note says now
const idle = (e: Edit, n: Note): boolean => !e.typed || e.text === n.text;

const boxes = new Set<() => void>();

const watchBoxes = (changed: () => void): (() => void) => {
  boxes.add(changed);
  return () => boxes.delete(changed);
};

export function setDraft(key: string, text: string): void {
  drafts.set(key, text);
  boxes.forEach((changed) => changed());
}

function setEdit(key: string, edit: Edit | null): void {
  if (edit) edits.set(key, edit);
  else edits.delete(key);
  boxes.forEach((changed) => changed());
}

export function useDraft(key: string): string {
  const draft = (): string => drafts.get(key) ?? "";
  return useSyncExternalStore(watchBoxes, draft, draft); // the third: static renders
}

// empties a box that still says what was sent: what was typed on meanwhile stays
export const sent = (key: string, text: string): void => {
  if (drafts.get(key) === text) setDraft(key, "");
};

// Esc in a note's box only leaves it: the entry stays open, the text too (DB-374)
const leaveBox = (ev: React.KeyboardEvent): void => {
  if (ev.key !== "Escape") return;
  ev.preventDefault();
  if (ev.target instanceof HTMLElement) ev.target.blur();
};

// the edit box of note `n`, with what is typed in it (`edits`, under `boxKey`)
function EditForm({ n, boxKey, edit, onNotes }: { n: Note; boxKey: string; edit: Edit; onNotes: OnNotes }) {
  const w = useWrite(onNotes);
  // nothing typed in it yet: it follows the note
  const { text, base } = edit.typed ? edit : { text: n.text, base: n.text };
  // another window stored a new text since: saving would replace a text the user has not seen
  const clash = n.text !== base && n.text !== text.trim();
  const saved = (): void => {
    const now = edits.get(boxKey);
    if (!now) return;
    // what was typed on while it was on its way stays, as a change to what is stored now
    const same = now.text === text || (!edit.typed && !now.typed);
    setEdit(boxKey, same ? null : { text: now.text, base: text.trim(), typed: true });
  };
  return (
    <form
      className="mt-1 space-y-1"
      onKeyDown={(ev) => {
        leaveBox(ev);
        if (ev.key === "Escape" && idle(edit, n)) setEdit(boxKey, null);
      }}
      onSubmit={(ev) => {
        ev.preventDefault();
        // the links stay; the server refuses when the note no longer says `was`
        w.send("/api/notes/edit", { id: n.id, text, was: n.text }, saved);
      }}
    >
      {clash && (
        <div role="status" className="text-xs">
          <p className="font-semibold">changed elsewhere since you began, it now says:</p>
          <p className="break-words whitespace-pre-wrap">{n.text}</p>
        </div>
      )}
      <Textarea
        aria-label={`edit ${n.id}`}
        value={text}
        onChange={(ev) => setEdit(boxKey, { text: ev.target.value, base, typed: true })}
      />
      <div className="flex gap-2 text-xs">
        <button type="submit" className={linkBtn} disabled={w.busy || !text.trim()}>
          {clash ? "replace it with yours" : "save"}
        </button>
        <button type="button" className={linkBtn} disabled={w.busy} onClick={() => setEdit(boxKey, null)}>
          cancel
        </button>
      </div>
      <Refused error={w.error} />
    </form>
  );
}

// one note: who and when, the text; edit (the user's notes only) and remove; `bare` (the
// notes tab's detail pane, whose fields say who and when): the actions and the text only
export function NoteItem({
  n,
  onNotes,
  from,
  bare = false,
  onRemoved,
}: {
  n: Note;
  onNotes: OnNotes;
  // D-210: a note on an entry this one supersedes ("from"); D-340: on an entry of this stage (its type: "task", "debt", ...)
  from?: { id: string; word?: string };
  bare?: boolean;
  onRemoved?: () => void; // after a remove went through (the notes tab's pane moves on)
}) {
  const key = `${n.id} ${n.created}`; // the id alone may be another project's note
  const kept = (): Edit | undefined => edits.get(key);
  const edit = useSyncExternalStore(watchBoxes, kept, kept); // its box is open while there is one
  useEffect(() => {
    // the entry was closed over a box in which nothing was changed: it does not open again
    const left = edits.get(key);
    if (left && idle(left, n)) setEdit(key, null);
  }, [key]);
  const w = useWrite(onNotes);
  const remove = (): void => {
    if (window.confirm(`Remove ${n.id}? It is hidden, never deleted.`)) {
      w.send("/api/notes/remove", { id: n.id }, onRemoved);
    }
  };
  return (
    <li data-note={n.id} data-author={n.author} className="text-sm">
      <div className="flex flex-wrap items-baseline gap-x-2 text-xs text-muted-foreground">
        {!bare && (
          <>
            <span className="font-mono">{n.id}</span>
            <span className={n.author === USER ? "" : "font-semibold text-foreground"}>{n.author}</span>
            <span>
              {day(n.created)}
              {n.updated !== n.created && " (changed)"}
            </span>
          </>
        )}
        {from && (
          <span>
            {from.word ?? "from"} <IdLink id={from.id} />
          </span>
        )}
        {doubt(n) && <span>{doubt(n)}</span>}
        {n.author === USER && !edit && (
          <button
            type="button"
            className={linkBtn}
            disabled={w.busy}
            onClick={() => setEdit(key, { text: n.text, base: n.text })}
          >
            edit
          </button>
        )}
        {!edit && (
          <button type="button" className={linkBtn} disabled={w.busy} onClick={remove}>
            remove
          </button>
        )}
      </div>
      {edit ? (
        <EditForm n={n} boxKey={key} edit={edit} onNotes={onNotes} />
      ) : (
        <p className="break-words whitespace-pre-wrap">{n.text}</p>
      )}
      <Refused error={w.error} />
    </li>
  );
}

// the detail pane's Notes section: the live notes on entry `id`, the user's first, then
// agent notes under their own heading; an add box for a new note on this entry
export function EntryNotes({
  repo,
  id,
  notes,
  error,
  onNotes,
  before = [],
  tasks = [],
}: {
  repo: string;
  id: string;
  notes: NotesData | null;
  error: string | null;
  onNotes: OnNotes;
  before?: string[]; // D-210: the ids this entry supersedes, nearest first
  tasks?: { id: string; type: string }[]; // D-340: the entries whose stage this is, of any type (their notes show here too; `type` is the word that names them, DB-210)
}) {
  const key = `${repo}:${id}`;
  const text = useDraft(key);
  const w = useWrite(onNotes);
  // a note on this entry, else on one it supersedes (`from` names it), else on one of its
  // stage's entries (its type names it: task, debt, decision)
  const fromOf = (n: Note): { id: string; word?: string } | undefined => {
    if (n.links.includes(id)) return { id };
    const b = before.find((x) => n.links.includes(x));
    if (b) return { id: b };
    const t = tasks.find((x) => n.links.includes(x.id));
    return t ? { id: t.id, word: t.type } : undefined;
  };
  const on = (notes?.notes ?? []).filter((n) => fromOf(n) !== undefined);
  const user = on.filter((n) => n.author === USER);
  const agent = on.filter((n) => n.author !== USER);
  const item = (n: Note) => {
    const src = fromOf(n);
    return (
      <NoteItem key={n.id} n={n} onNotes={onNotes} from={src && src.id !== id ? src : undefined} />
    );
  };
  return (
    <section data-notes className="mt-4">
      <h3 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">Notes</h3>
      {error && <LoadError what="notes" error={error} className="text-xs text-destructive" />}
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
        onKeyDown={leaveBox}
        onSubmit={(ev) => {
          ev.preventDefault();
          w.send("/api/notes/add", { text, links: [id] }, () => sent(key, text));
        }}
      >
        <Textarea
          aria-label={`new note on ${id}`}
          placeholder="a note on this entry (only you can change it)"
          value={text}
          onChange={(ev) => setDraft(key, ev.target.value)}
        />
        <Button type="submit" size="sm" variant="outline" disabled={w.busy || !text.trim()}>
          add note
        </Button>
      </form>
      <Refused error={w.error} />
    </section>
  );
}
