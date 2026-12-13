# Import: legacy history into the ledger

`rk import FILE.jsonl [FILE.jsonl ...] [--dry-run] [--repo DIR] [--who NAME]`
turns the old system's tasks, decisions and stages into ledger entries marked
`imported` (unverified). All or nothing: every row of every file is checked
first; one bad row and nothing is written (errors print as `FILE:LINE: message`).
Several files are one batch, read in the order given.

Each file is JSON Lines: one object per line, blank lines skipped, every value
a string except `link` and `ref` (lists of strings).

- Required: `type`, `title` (one line, at most 160 characters), `source` (where
  the row came from, e.g. `pm/living/TASKS.md:44`), `owner` (every row; no
  default), and `note` on a done or dropped row and on a decision row (a
  decision without a status is done): why it ended. The same two rules hold for
  `rk add --imported`; a row without them refuses the whole batch, each row named.
- Optional: `status` (default open; a decision: done), `stage` (a stage id or
  the exact title of one stage), `note` (else), `legacy_id`, `date`
  (YYYY-MM-DD, the original date), `link` (entry ids), `ref` (paths), `key`.
  An import row needs no `desc`.
- `key` names a row (letters, digits, `_ . -` only, unique in the batch, not
  stored). Another row links to it with `"link": ["@KEY"]`, even if that row
  comes later in the batch (an unknown `@KEY` or a duplicate key is an error;
  plain entry ids in `link` still work). `stage` takes a stage id or a stage
  title, never `@KEY`; the stage row must come before the row that names it in
  the batch (earlier in the same file, or in a file given earlier), a stage row
  further down fails with `no stage`.

Run with `--dry-run` first: it checks everything and prints one line per
would-be entry (`<ID> <status> <title>`), then the per-type counts and id
ranges, writing nothing. Then run without it. A re-run
refuses rows already in the ledger (same `source` and `legacy_id`, or same
`source` and `title` when there is no `legacy_id`), so the whole batch is
refused (exit 1, one `already imported as ID` line per row): put only the new
rows in their own file rather than importing twice (a duplicate earlier in the
same batch is refused too). Look an imported row up afterwards
with `rk search --source S` or `--legacy-id L` (exact match on the stored
value). Later notes on an entry append (`set|close|drop|shelve|reopen --note`);
`set --note-replace TEXT` replaces.
After an import, entries from repo-wide lists (debt, deferred, fetch) get their
origin stage with `rk set ID --stage S-n` when it can be traced (the source
line, the git blame date, the stage dates); `stage` of such an entry means
"raised in" and may point at a closed stage while the entry is open. Why: only
open tasks block a stage close, and a debt keeps the stage it was raised in.
`rk import --help` has the full key list and example rows.
