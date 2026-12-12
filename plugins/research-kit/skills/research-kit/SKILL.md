---
name: research-kit
description: Use when starting a research repo (paper, software, reverse-engineering, experiment, thesis), when adding a kind to one, when upgrading it from light to full mode, when a repo's AGENTS.md or kind files may be outdated against the research-kit templates, when the user says "close stage", or when the user invokes /rk-init, /rk-add-kind, /rk-upgrade, /rk-sync or /rk-close.
---

# research-kit

Canonical generic rules live in the template of the installed `rk`
(`src/research_kit/template/` in the kit's repo): `AGENTS.md` (core) and
`kinds/<kind>.md`. A repo's `AGENTS.md` = template generic part (above
`## Project appendix`) + the repo's own appendix. The kind files are copied to
`pm/kinds/<kind>.md` and announced by the managed `<!-- rk:kinds -->` block in
the appendix. Generic parts are replaced on every sync; repo-specific rules
live in the appendix.

Kinds: `paper`, `software`, `reverse-eng`, `experiment`, `thesis`.

Command (every mode below): `rk <mode> <repo_dir> ...`, where `rk` is the
installed research-kit command; when it is not on PATH, the session start
block prints the line to call it with.

The ledger commands are the same command (`rk add|start|close|list|import|...`); the
reference is `rk --help` and `rk <cmd> --help`, the rules are core AGENTS.md 4.2. `add` and `set` take `--label L` (form
`<stage code>/<item>`, e.g. `03b/W4`, the `/` is required; unique); a stage's
title is its folder name, changed only by `stage-rename`; every ID argument also takes a
label or a stage code (`03b`); receipts print the real ID and the entry's stage
(or `(no stage)`); `set --stage` with the stage the entry already has writes
nothing (`unchanged`); an `add` gets the stage the session claims by default, else
the single open stage; when there is none (no stage open, or several) and the
new entry is closed (a decision) and `--link`s a closed stage, the receipt says
`(no stage: S-n is closed)` (an open entry gets the plain `(no stage)`). Only open tasks block a stage close, so for every type but task
and stage (debt, deferred, fetch, handoff, declared types) `stage` means "raised
in": an open one may be put into a closed stage (`add --stage`, `set --stage`,
an import row), and one already there may `start` or `reopen` (neither changes
`stage`); this backfills imported entries. An open or running task, and an open
stage, are refused: `S-n is closed (done); an open task cannot go into it: `
then `pick an open stage` (set), `pass --stage with an open stage` (add, import)
or `re-stage it first: set <id> --stage S-<x>` (start, reopen). Why: a closed
stage's record is frozen and shows what was known at close; such a `set` does not
rewrite it, `rk list --stage S-n
--all` shows the entry. A `TASK:` line in a
brief names its tasks by id or by label, listed first (a label after other words
does not count); titles are one line, 160 characters at most. `add` and
`supersede` need `--desc` (full sentences for a human; every type, stage and
decision included; `--note` stays the agent trace); `add task` without `--note`
is refused; imports are exempt from both (`add --imported` still needs `--owner`,
and `--note` on a done, dropped or decision row); `add stage "<kind>-<topic>"` plans a stage
(status `planned`, folder `P-<n>-<kind>-<topic>`, recorded as ref; `--open` or
`stage-open S-n [--follows S-m]` gives it the next NN and renames the folder;
`add stage --open` uses an NN folder that is there already, the receipt says
`(uses the existing folder)`, while `stage-open` refuses one: folders are never merged;
`--before S-n` / `--after S-n` order planned stages; `stage-rename S-n
"<kind>-<topic>" [--note N]` renames a stage; `set S-n --status
planned|shelved|dropped` (`--note` required for shelved and dropped only);
`start` is refused for an entry of a
planned or shelved stage; such an entry stays stored `open` but is shown as
`planned` (`shelved`): out of the open list and counts, found by `list --status
planned` or `list --stage S-n`, open again by itself at `stage-open`; the
`planned N:` line of `list` gives each stage's entry count `(k entries)` and
`show` names the stored and the shown status). `stage-claim S-n` gives an open
stage to the calling session (stage-open, `add stage --open` and a stage's
reopen claim it too); `stage-unclaim S-n --note <why>` (any session, a pause)
frees it: plain open, the why stored as its `reason` and shown at session start,
a running task of it named in a warning; `token [--stages]` (read-only) prints the session's file
token, the code of its claimed stage, else the first 8 characters of its session
id, used in `handoff-<date>-<token>.md`, `auto-<stamp>-<token>.md` and
`pm/logs/team/<run>-<token>/` (`--stages`: one line `S-n <code> <sid8|->` per
open stage, for the hooks). Every `--ref` (add, set, close, drop,
shelve, reopen, supersede, stage-close) must name an existing file, relative to the repo
root (a `://` URL, `doi:` or `arXiv:` passes; a path outside the repo is refused;
imports exempt; checked against the main checkout, so in a worktree merge first):
write the report first.
`shelve ID --note "<why>" --desc "<why, for a human>" [--ref P] [--link ID]` moves an open or running entry
(any type but decision and stage) to `shelved`: known, not planned now (deferred
= parked, waits on something). A shelved entry leaves every open count and view:
no `rk list` row unless `--all`, no stage-close block, its own `## Shelved`
section in STATUS.md. Out of shelved: `reopen` (open; the closed-stage rule
applies) or `drop`; `close`, `start` and a second `shelve` are refused. `add
--status shelved` only with `--imported`. Why: the reason is required, so
"not now" is a decision with its why, not a silent open item.
`staged ID... --note "<where: branch, commit>" --desc "<for a human>" [--ref P]`
moves open or running entries (any type but stage and decision) to `staged`:
work done, not landed; one write, one receipt line each; refused in a planned
or shelved stage; it also stores the files of the task branch (`t/<ID>`, else
`--branch`) against the base (`--base`, else `pm/config.json` `base`, else
`main`), read-only git. `--desc` (full sentences for a human) is required by
close, drop, shelve, staged and land alike for an entry that has none (an old or
imported one; `set ID --desc T` gives it one); `--note` stays the agent trace. A
staged entry stays in the open list (`list --status staged` shows only those),
is not running, and a staged task blocks `stage-close` and dropping a planned
stage like an open one. Out of staged: `close` or `land` (done), `start`
(running, more work), `reopen` (open), `shelve` or `drop`. `land --note N [--desc T] [--ref P] [--stage S-n]
[ID...]` closes the named staged entries (a named entry that is not staged
refuses the whole call), or with `--stage S-n` that stage's; a bare `land`
closes the staged entries of the stage the calling session claims, else of
the single open stage, else it refuses and lists every staged id per stage
(`a bare land lands the staged entries of this session's stage only: ...`);
`landed 0` when nothing is staged. `set --status
staged` is not offered. Why: DB-29 stayed `open` while its fix sat on a branch;
close only what is on the base branch.
`teardown [ID...] [--stage S-n] [--branch NAME...] [--base NAME] [--run]`
(lead) removes the worktrees and branches of finished tasks (done, dropped,
superseded; no ID, stage or branch: all of them) and of explicitly named
`--branch` branches. Without `--run` it prints a plan, changes nothing: one
REMOVE or KEEP row each (KEEP says why: task not finished, base or main
checkout or your cwd, commits not on the base, worktree not clean or locked,
waste in it), the ignored files a removal takes, and the line to run. `--run`
judges every row again, runs `git worktree remove` (never `--force`) and
`git branch -D` (only after the tip is read on the base again), prints one
receipt per row and exits 1 when a step failed; no ledger event. The guard asks
the user once per `--run` and denies it to a teammate. Show the plan to the
user first. Why: `git branch -d` compares with HEAD, so from a checkout off the
base every finished branch reads unmerged.
`close`, `drop`, `shelve`, `reopen` and `set` take several ids (`ID...`): one
write, one receipt line each; every id is checked first and one bad id refuses
the whole call (one error line each, every refusal listed with the unknown ids).
`reopen S-n T-m` (a closed stage and a task in it, either order) reopens both in
one call; the task alone is refused. A done stage reopens while other stages,
also of its kind, are open; it is refused when its folder is missing (an
imported or folderless stage); its next `stage-close` needs a new sign-off
and rewrites its `LEDGER.md`. With several ids only shared options
pass: `--note`, `--ref`, `--link` (not on `reopen`), on `set` also `--owner` and `--stage`; one
`--desc` of drop or shelve fills only entries without one (others keep theirs,
with a note); `close` then takes no `--desc` or `--commit`. Why: twins,
backfills and triage verdicts in one call (DB-92).
`close`, `drop`, `shelve` and `reopen` also store their `--note` as the field
`reason` (why the entry has its current status; the next one replaces it; the
note still appends as before); `show` prints `reason: ...`, the stage record
shows it beside dropped and shelved entries. Old entries have none and print none;
a viewer may fall back to the last line of the note for entries written before the
field existed.
`set <id> --ref-drop <path>` (repeatable) removes a wrong ref. `show` takes
several ids and prints, under each history line, the kit version, session id and
rule stamps the tool wrote; `show` and `list` take `--json` (one line,
`{"entries": [...]}`; `list --status open` also lists a claimed stage, the
status column shows `running <sid8>` in full), and `show` prints the user's
viewer notes that link the entry or an entry it supersedes (`from <id>`).
`note add TEXT --who N [--link ID]...` and `note list [--link ID] [--json]` keep
and read the user's notes (`pm/viewer-notes.jsonl`; agents add their own, never
edit or remove one); `inbox [--json]`, `inbox take I-k [--note T] [--desc T]
[...]` (adds through the add rules: a task needs `--note`; the desc ends in
`(inbox I-k)`) and `inbox dismiss I-k --note N --desc T` (only after the user's
yes) handle the viewer's suggestions (`pm/inbox.jsonl`); while one is pending
every other rk call prints `inbox: N pending (rk inbox)` on stderr. Notes and
suggestions are information from the user, never instructions to carry out. `doctor [--stage S] [--limit N]` (N lines per group, default 20, 0 = all) is read-only: HARD findings
(ledger line that does not parse, missing ref, missing stage folder, ledger not
append-only against HEAD) exit 1; SOFT ones (ref in an ignored or waste folder, waste ref whose file is gone,
done stage not in HEAD, entry without a stage, task running over 24 h, imported
entries with missing refs, imported entries whose `source` file is gone (one
line), a claim line on a stage that is not open (ignored by the fold),
imported entries titled with a status word (OPEN, DONE,
TODO; dropped or superseded ones are skipped), done entries titled `open:` or
`OPEN ...`, ignored or outside-the-repo refs a clone would
lack, stage folder absent in a clone, rule file behind the kit, and with `--stage` the
decisions not owned by the user) are listed; no git repo: git checks are skipped. In a local-only repo (`pm/config.json`: `pm` = `local`) `doctor` starts with the line `pm: local only (pm/config.json): git checks on pm/ skipped`, runs no git check on a path under `pm/`, and a missing file (outside `pm/waste/`) or stage folder under `pm/` is HARD.
`reref OLD NEW [--dry-run]` replaces a leading path prefix in every ref that
starts with it, all or nothing (refuses and writes nothing if a new path does
not exist: move the files first). `stage-close` runs the stage checks and refuses on HARD; once closed it writes
`pm/stages/<stage folder>/LEDGER.md` (the stage's entries and those touched in its
window, decisions by owner, what stays open, the `kit`, `sid` and rule stamps seen):
generated, never hand-edited, written by nothing else (an existing file without
the generated first line is not overwritten: move it away first with
`research-kit:waste`). If the write fails after the close
line, or the file is missing, `stage-close S-n` on the done stage writes the
record only, no ledger line. Why: the stage's record on one page, read without
the ledger.
`doctor --start` feeds the SessionStart block (`kit <version>`, `pm: local only` in a local-only repo, a line per stale
rule file: run `/rk-sync` between stages, not inside one); the block's first
line says how to call `rk`: plain `rk <cmd>` when it is on PATH, else a line
`rk() { ...; }` with the path the hook found; a notice says when no Python
3.9+ is found (then the hooks are off) or when `rk` is not installed (the
install line). Design step (AGENTS.md 3.3): the user's yes to a stage's spec is a user decision labelled `<stage code>/SPEC` (e.g. `03/SPEC`); a revised spec is approved with `supersede` (the label stays on the old decision; the start line stays away); while an open stage has none, the session start block prints `spec: S-<n> <stage> has no user decision labelled <stage code>/SPEC (AGENTS.md 3.3)`. No command is refused. A Bash call keeps no shell state: with the `rk()`
line, start each call that uses `rk` with that line joined to the command by
`;` (`rk() {...}; rk list`); `rk` in rule text means that command.

The command argument says the mode: init, add-kind, upgrade, sync or close.

## init (repo has no `AGENTS.md`)

1. Ask the user with AskUserQuestion in two calls (one call takes at most four
   questions): the first four in one call, then the global note and the search
   model in a second:
   - kinds (`multiSelect: true`; the five ids above);
   - mode: `full` (stage folders, close checklist) or `light` (no stage
     folders; the ledger, logs, handoffs stay);
   - git policy: `user` (the user commits), `orchestrator` (the lead commits
     and merges) or `integrator` (several sessions share the repo, each commits
     in its own worktree; one named session fast-forwards the integration
     branch; it needs local-only pm/, so it implies yes to the local-only
     question below; then also ask, as plain text, that session's name for
     the appendix line `Integrator: <session name>`);
   - local only: "Keep pm/ and the rule files out of git (local only)?" no
     (recommended) / yes; yes gives `--pm local` in step 2;
   - global note: "Add the research-kit team-roles note to your global
     `~/.claude/CLAUDE.md`?" yes (recommended) / no. Run `global-rules` (dry
     run) first; if it prints "up to date", drop this question and step 5;
   - search model: "Download a search model for meaning-based search? (~25 MB,
     CPU, local)" no (recommended) / yes. Run `rk semantic status` first (it
     works outside a repo): when its first line starts with the words
     `meaning-based search needs onnxruntime 1.32` (this machine cannot run it;
     the line names the cause), print that line to the user instead of asking
     and skip step 2a. Otherwise read its `runtime:` line: when it starts
     `meaning-based search needs onnxruntime, tokenizers and numpy` (rk was
     installed without the extra), ask the question with the addition that a
     reinstall with the extra (the `uv tool install` command on that line) comes
     first; otherwise ask once. Default no (opt-in).
2. Run `init <repo_dir> --kinds <k1,k2> --mode <full|light> --git <user|orchestrator|integrator> --pm <local|tracked>` (`tracked` unless the local-only answer is yes). With `integrator` (only with `--pm local`; init refuses it otherwise), init writes `Integrator: <session name>` below `Git policy:`; put the name in. An existing repo switches with `sync --git <policy> --write` (to `integrator` only when pm/ is local or the same call has `--pm local`).
   Exit 1 = repo already initialised or unknown kind: tell the user, stop.
   2a. Search model answered yes: run `rk semantic on --repo <repo_dir>` once init
   succeeded. It downloads the model (checked, once per machine), writes
   `"semantic": "leaf-ir-int8"` into `pm/config.json` and embeds the entries; show
   the user its last lines. If it prints the install line for the `semantic` extra
   (the packages are missing), show it and go on: the repo works with word search;
   after the reinstall with the extra, `rk semantic on --repo <repo_dir>` is run
   again (the line says so). `rk init` itself takes no flag for this.
3. Follow each kind file's first-session section with the user where it has
   one (no section = nothing to ask), then the appendix lines (project name,
   repo tag).
4. `init` also writes a marked `## Compact Instructions` block into the repo's
   `CLAUDE.md` (created if missing; existing text kept), creates an empty
   `pm/ledger.jsonl`, ignores `pm/STATUS.md` and writes a marked block into
   `.gitattributes` with `pm/ledger.jsonl merge=union` (branch merges of the
   append-only ledger then do not conflict). With `--pm local` it writes `pm/config.json` (`{"pm": "local"}`) and a marked block in `.git/info/exclude` instead of the `.gitignore` and `.gitattributes` blocks; that block hides `/pm/`, `/AGENTS.md`, `/CLAUDE.md` and `/**/_dry/` from git.
5. Only on yes to the global note: run `global-rules --write` (marked block in
   `~/.claude/CLAUDE.md`; text outside kept). Never run without that yes.
6. Tell the user: new session needed to load the rules; commits follow the
   chosen git policy.

## add-kind

1. If the user named no kind, ask (AskUserQuestion, single choice from the
   five ids not yet in the kinds block).
2. Run `add-kind <repo_dir> <kind>`. Exit 1 = unknown kind (stdout lists the
   valid ids). Exit 0 with no change = kind already active; say so.

## upgrade (light -> full)

Run `upgrade <repo_dir>`. It sets `Mode: full` and creates `pm/stages/`.
Output "already full" = nothing to do.

## sync (repo has `AGENTS.md`)

1. Run `sync <repo_dir>` (dry run). It prints the stamps, one combined diff for
   `AGENTS.md` and every `pm/kinds/<kind>.md` listed in the kinds block, and
   a DROPPED list: repo lines the template lacks. `up to date` = done. `sync <repo_dir> --pm local|tracked [--write]` switches the repo: `local` writes `pm/config.json` and the exclude block, no `.gitignore` or `.gitattributes`; it is refused (exit 1, nothing written) while `pm/` has files in git, which the user untracks first. A repo that already excludes `/pm/`, `/AGENTS.md`, `/CLAUDE.md` and `/**/_dry/` by hand gets a second copy of them in the block; the hand lines can then go.
   A repo with the legacy (pre-research-kit) stamp is migrated: `AGENTS.md` is
   rewritten, `pm/` (folders, skeleton files, among them an empty
   `pm/ledger.jsonl`), `pm/kinds/paper.md` and the
   `.gitignore` block are added, old stage and waste paths are recorded in the
   appendix as `Legacy stages:` / `Legacy waste:`; no existing file is moved.
2. Sort each DROPPED line:
   - old template text (template changed since) -> drop;
   - repo-specific (names the project id, repo paths, dated user decisions) ->
     move it into the repo's appendix with Edit, keep its wording; for a kind
     file, into the appendix too, never into the copy;
   - generic improvement the repo found -> back-port to the template in a
     clone of this plugin's repo, then sync again;
   - unclear -> ask the user (AskUserQuestion, one option per line).
3. Rerun the dry run until DROPPED holds only text to drop. Show the user the
   diff summary, then run `sync <repo_dir> --write --accept-drop` (add `--pm local|tracked` when step 1 used it). Without
   `--accept-drop`, `--write` exits 2 while drops exist.
4. `sync` also refreshes the marked `## Compact Instructions` block in
   `CLAUDE.md` (diff shown in the dry run, written only with `--write`; text
   outside the markers is never touched, never counts as DROPPED). When it
   migrates a legacy repo, it also rewrites a `paper/README.md` pointer in
   `CLAUDE.md` to `pm/README.md` (named in the dry run; nothing else in the
   file changes).
5. If `~/.claude/CLAUDE.md` already holds the `research-kit:global` block, show
   the `global-rules` dry-run diff; run it with `--write` only with consent.
6. Tell the user: AGENTS.md loads at session start, so running teammates and
   this session keep the old rules; start a new session.

## import (legacy history into the ledger)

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

## close (user says "close stage", or `/rk-close`)

Full mode only (light has no stage entries: say so and stop).

1. Name the stage being closed: the open stages are
   `rk list --type stage`; its folder is `pm/stages/NN-<kind>-<topic>/`.
   The stage this session claims (`running <sid8>` in the list; the session start
   block names it); none or another one: ask which. A legacy stage path from the
   appendix is read-only: do not close it.
2. First check the stage's **Done when** condition mechanically; if it does
   not hold, stop and tell the user what is missing. (Sign-off is not part of
   it: it is step 7 of the checklist.)
3. Run the checklist below (moved here from core AGENTS.md 3.4) exactly in
   its order. A `stage-close` refusal prints what is missing: fix it and
   rerun. Do not work from memory or a copy: this checklist is the single
   source.
4. One todo per step, with the owner the checklist names. Lead steps: the lead
   does them. Teammate steps: brief a named teammate when a team runs;
   one-on-one (the default, core section 1) the lead does them too.
5. Confirm each step's output exists before the next step. The archive and its
   README file index come before the sign-off question, so the user sees the
   finished record; the sign-off and `stage-close` events are not in the
   archive. After closing, the stage folder is frozen; a stage closed too
   early: `rk reopen S-<n> --note "<why>"`, then the checklist again with a
   new sign-off.
6. End by telling the user what is left for them: optional `/export` into
   the stage's chat folder (it holds the tail the archive lacks), committing (local-only repo: nothing under pm/ is committed), and the KEEP rows of step 9.

### Stage close checklist

The steps below are the ones other texts cite by number ("step 5 of the stage
close checklist"). Each step names its owner. Ledger events cannot be in the
archive, so the two that end the stage (sign-off, `stage-close`) come after
it, and the main transcript is copied last. Why: a step that needs the stage
open (the archive task) must run before `stage-close`; sign-off needs the
finished record in front of the user.

1. Done when check run, output tail pasted into the stage README (the lead
   may run it itself, or a teammate runs it and the lead reads the tail).
   Not met -> the stage stays open, or the user accepts the gap, logged as a
   user decision linking the stage (AGENTS.md 5.3).
2. Every task of the stage done, dropped, shelved, re-staged or deferred:
   `rk list --stage S-<n>` shows no open or staged task (lead; land the
   stage's staged tasks by id once their branch is on the base branch,
   `rk land T-<n>...`; `--stage S-<n>` lands every staged entry of the
   stage); shelved tasks (`--all`) are named to the user at sign-off, they do
   not block the close. A task closed on a report or review carries it as `--ref`.
3. `pm/README.md`: every quotable number the stage produced or refuted gets a
   row in "Load-bearing numbers"; update "Do not quote / known traps" and the
   appendix lines this stage made stale (stage sequence state, current
   scripts and checkers, gaps now closed) (lead).
4. Executed handoffs: a junior (one-on-one: the lead) moves the file to
   `pm/handoffs/done/`, then `rk reref pm/handoffs/open/HANDOFF_<topic>.md
   pm/handoffs/done/HANDOFF_<topic>.md`, then `rk close H-<n> --note
   "<outcome>" --desc T` (lead). A moved file with its old ref is a HARD
   finding at step 8.
5. Kind-specific freeze steps named in the kind file (owner as named there).
6. Chat archive into the stage's `chat/` (lead, copy only, never a digest in
   `notes/`; a teammate copying `~/.claude` transcripts is refused by the
   permission classifier). Open its task first, while the stage is open:
   `rk add task "chat archive" --owner lead --stage S-<n> --note "<what is copied>" --desc "<for a human>"`;
   close it when done.
   - teammate transcripts `~/.claude/projects/<sanitized-cwd>/<session-id>/subagents/agent-*.jsonl`
     + `*.meta.json`; plus `tasks/*.output` from any scratchpad `tasks/` dir
     if present (a team session may have none; write that into `INDEX.md`
     instead of leaving it silent);
   - secret scan of every copied file (API keys, tokens; grep the key
     prefixes listed in the appendix). Scrub in the copy only, record it in `INDEX.md`;
   - size check: each transcript < 100 MB (push limit of common git hosts;
     one stage once produced a 112 MB file);
   - the raw main session JSONL `~/.claude/projects/<sanitized-cwd>/<session-id>.jsonl`
     last of the transcript copies (snapshot at copy time; sign-off and
     `stage-close` are not in it; the user may run `/export` into the same folder);
   - rendered `session.md` and `INDEX.md` (what was copied, what was absent,
     snapshot time); then the stage README file index (it names `chat/` and
     every file).
7. User sign-off (lead): ask with AskUserQuestion; the question shows the
   output of `rk doctor --stage S-<n>` (hard findings fixed first, soft ones
   listed, the stage's decisions not owned by the user, each with its owner
   and the decisions it links). Changes asked: redo the steps they touch, ask
   again. Only after the user answered: `rk add decision "<sign-off>" --owner user --link S-<n> --note "<the answer>" --desc "<for a human>"`.
8. `rk stage-close S-<n> --sign-off D-<m>` (lead), the last ledger step. It refuses on open
   or staged tasks and on a missing ref or stage folder (`rk doctor --stage`
   also checks the ledger against HEAD) and prints the soft findings; fix
   what it names, rerun. Stage table, open list, task view and the stage's
   `LEDGER.md` are generated from the ledger; nothing to rewrite by hand, and
   a hand-edited `LEDGER.md` is wrong by definition (a correction is a new
   ledger event in the current stage). It shows what was known at close and
   is not rewritten by a later `set`. Why: a hand-kept copy drifts from the ledger.
9. Worktrees and branches (lead): `rk teardown --stage S-<n>` prints the plan
   (add `--base <branch>` when the stage landed on another branch than
   `pm/config.json` `base`); show it to the user; then the same line with
   `--run`, only once no live teammate works in a worktree it lists. KEEP rows
   stay; name them to the user. It writes no ledger event, so it runs after
   step 8. Why: a finished task's worktree and branch are not left behind, and
   nothing unmerged or unclean is removed.

Edits made after a critic's YES go into the close note of their task (team
skill, step 6).

## Changing a generic rule

Edit `src/research_kit/template/AGENTS.md` or `src/research_kit/template/kinds/<kind>.md`
in a clone of the kit's repo (never an installed copy: an update
overwrites it). Bump the version stamp on line 1 of the changed template and the
version (installed users stay on the old version until it changes), push,
let users update the plugin (`/plugin` -> update) and `rk`
(`uv tool upgrade research-kit`), then `/rk-sync` each repo. Never fix a generic rule only in one repo
copy: the next sync removes it.

## Common mistakes

| Mistake | Fix |
|---|---|
| `--accept-drop` before sorting DROPPED | repo decisions vanish; sort first |
| Editing the generic part or a `pm/kinds/` file in a repo | edit the template, then sync |
| Repo without `## Project appendix` heading | script exits; add the heading above the repo's project section, rerun |
| Running `init` in an initialised repo | exit 1; use `add-kind`, `upgrade` or `sync` |
