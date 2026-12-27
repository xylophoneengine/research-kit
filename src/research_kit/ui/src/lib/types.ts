// the shapes of what the server sends
// one file an entry changed (the kit's `files`, D2): `old` only for status R; add and
// del are -1 for a binary file; `commit` is the short hash for a `--commit` entry
export type FileChange = {
  path: string; old: string; status: "A" | "M" | "D" | "R"; add: number; del: number; commit: string;
};

// what the list (GET /api/entries) says of an entry; what is empty is left out of the second half
export type Entry = {
  // cutTitles: the title as written where `title` differs, and the ids that left it
  written?: string; about?: string[];
  id: string; type: string; title: string; status: string;
  owner: string; stage: string; links: string[];
  created: string; updated: string;
  extra: Record<string, string | boolean>; // only the keys that the page reads outside the opened entry
  shown?: string; // the kit's status to display (an open entry of a planned stage: planned); see shownStatus
  started?: string;
  claim?: string; // full session id, empty when unclaimed
  unclaimed?: string; // an open stage rk stage-unclaim freed: the old holder's session id (0.2.10)
  text?: "desc" | "note"; // which text about it there is to ask for (see `about`)
  status_at?: string; // when it got its status; none for one that an import brought with it
  opened_at?: string; // when a planned stage was opened
  released_at?: string; // the moment of a release that has no date of its own
  check_again?: string; // it rests on a decision that no longer counts, in the words of rk
  gone?: string[]; // those decisions; none for finished work, whose words are only a remark
};

// an opened entry (GET /api/entry)
export type FullEntry = Entry & {
  note: string; refs: string[];
  // from a kit with human descriptions and file tracing (0.2.8); absent in older ledgers
  desc?: string; files?: FileChange[]; branch?: string; commits?: string[];
  paused?: boolean; // `extra.reason` was set by rk stage-unclaim
};

export type Ev = {
  ts: string; who: string; ev: "add" | "set" | "claim" | "renumber";
  id: string; f: Record<string, unknown>;
  kit?: string; sid?: string; rules?: Record<string, string>;
  held?: string; // a claim that was given up: the session that had it, "" for none
  did?: string; // a `set` that changes the status: what it did (trace/overview.py)
  opens?: boolean; // it opened a planned stage: its title is no rename
};

export type Ledger = {
  repo: string; entries: Entry[];
  types: Record<string, string>;
  // from the kit: planned stage ids in queue order and their `~NN` strings;
  // missing from an older kit
  plan?: { queue: string[]; forecast: Record<string, string> };
  trouble?: string[]; // lines and files of the ledger that cannot be read (DB-383)
};

// one line of a note's or item's store, as the kit folds it
export type StoreEv = { ts: string; who: string; ev: string; f: Record<string, unknown> };

// a live note; author "user" = written in the viewer, any other name = an agent (rk note add)
export type Note = {
  id: string; text: string; links: string[]; author: string;
  created: string; updated: string; history: StoreEv[];
  maybe?: string[][]; // two entries had the number it names (T-501): the ids of both, a list for each number
};

export type InboxItem = {
  id: string; type: string; title: string; text: string; links: string[];
  status: "pending" | "migrated" | "dismissed"; entry: string; // entry: the id it became
  created: string; updated: string; history: StoreEv[]; maybe?: string[][];
};

export type NotesData = { notes: Note[]; inbox: InboxItem[] };
