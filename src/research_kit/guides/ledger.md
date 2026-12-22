# Ledger: the rk command reference

`rk` = the installed research-kit command; when it is not on PATH, the session start
block prints the line to call it with. The reference is `rk --help` and
`rk <cmd> --help`, the rules are core AGENTS.md 4.2; this page adds what the rules
assume. `guide [<topic>] [--for <harness>]` prints a guide topic for the tool in use
(no topic: the list); `caps` names that tool, its verb forms and which guards it
enforces.

## Decisions, events, proof, commits

- **Decision or event**: core 5.3 has the test. Examples: "store readings as
  Parquet", "no web upload", "critics always run on the strongest model", a release =
  decisions; "compact first", "exp2 takes the parser", "yes, run the install" =
  events; "also fix the typo in the README" = an event when done at once, else a task;
  "did the tests pass?" = no entry. The close calls: "Sorting old decisions" below.
- **What follows from a decision** (`add decision` and `supersede` refuse without it):
  `--then T-5,DB-3` (existing tasks, debt, deferred items or stages, one per part of
  the decision), `--then-task "<title>"` (repeatable; makes the task in the same
  write), `--then "later:<where it goes on>"` or `--then "nothing:<why>"`. A decision
  with two parts and one task leaves the other part undone and unseen: name both.
  "nothing" is the easy answer; use it only when nothing is left to do.
- **What triggered it**: `--because "<text>"`, the user's own words where there are
  any. `--rejected "<text>"` (optional): the options turned down.
- `set D-<n> --then ...` (also `--because`, `--rejected`) replaces what is stored; so
  a `later` is settled as soon as the entries exist, at the latest when the plan is
  made.
- `show` works the state out: `to do`, `carried out`, `partly dropped` (a part was
  dropped or shelved), `nothing to do`; `not recorded then` for an older entry. Never
  fill an old entry in by guessing.
- **Event**: `add event "<one line>"`; no desc, no origin, no "what follows". `find`,
  the lookups and the story leave events out; `find` says how many match
  (`rk find <words> --type event` shows them). One that changes the course of the
  work: `rk pin E-<n>`.
- `set <ID>... --type event|decision` changes one into the other, the number stays;
  to a decision (one ID) it needs `--owner <who decided>`, `--then`, `--because` and a
  desc; an approved spec, a sign-off and a release stay decisions.
- **Proof**: `close`, `staged` and `land` take `--checked "<how we know it worked>"`: a
  test, a run, a critic's yes, or the user looked at it; a worker's own report is none
  (core 5.1). `land` and `close` keep what `staged` stored. Without it the entry is
  closed and reads `done, not checked`.
- **Commits**: a line `Task: T-<n>` in the message ties a commit to its task;
  `Task: none` = no task needed (a release, a typo). `rk init` and `rk sync --write` install a git hook, once per
  clone, that adds the line from the branch `t/T-<n>` or an id in the first line of
  the message (an id further down does not count). It never changes what was typed and
  never stops a commit. `git revert` runs no such hook: settle that commit
  (next point). Another commit-msg hook stays: rk prints the line to add to
  it, the user adds it. `rk doctor` names a clone without the hook.
- `rk trail [--stage S-<n>] [--older]` lists the gaps: commits without a task,
  decisions still to carry out, tasks without a decision or debt. It starts on the
  day the hook was installed; `--older` goes further back. Settle a commit with
  `rk trail --settle <hash>=T-<n>` or `<hash>=none`; the history is not touched.
- `rk trace <ID | path | commit>` leads from an entry, a file or a commit to its reason
  and to what came of it; `rk story [--stage S-<n>]` tells the project stage by stage.

## Search before a question, a task or a plan

- A search is `rk find <words>`, `rk search <text>`, `rk inforce <words>` or `--file
  <path>`, `rk trace`, `rk story`; not `rk show`, which reads an entry you know. Search
  with words from the matter, not with the sentence you are about to ask.
- The result stands in the question itself: "Looked up: D-12, D-40" or "Looked up:
  nothing found"; before a task or a plan the same line in the chat. One search serves
  all questions on the same matter.
<!-- rk:for claude-code opencode vibe -->
- rk stops the lead's question once when no search ran since the user's last message;
  the same call then passes. No task or plan is stopped.
<!-- /rk:for -->
<!-- rk:for codex none -->
- Nothing stops a question here: the rule is yours to keep.
<!-- /rk:for -->

## Why a stage opened and what it brought

- `stage-open` and `add stage --open` refuse without three things. `--why "<text>"`: one
  or two sentences, in the user's words when they gave a reason; when they only said
  yes, write one yourself and show it to them. `--why-by user|agent`: whose words these
  are. `--from D-<n>`: the decisions the stage comes from; none yet = first log the
  user's wish for the stage as one, with `--then S-<n>` (the planned stage). The why is
  never changed: a new goal is a decision, an error gets a `--correction`.
- `stage-result` stores the result, at most five sentences, and the check of it;
  `stage-close` needs both: `rk guide close`, "The result and its check".
- `set S-<n> --correction "<text>"` puts a line beside why and result, which stay.
- A stage that an older rk opened or closed gets what it lacks after its close:
  `stage-result S-<n> --afterwards` with `--why`, `--from`, `--file` or `--verdicts`.

## Two computers

After a pull or cloud sync rk repairs the ledger; never do it by hand. Of two entries
with one number the later gets a new number: tell the user and use it. A second ledger
file in pm/ is joined and moved to `pm/waste/ledger-copies/`; if rk says it was not, tell
the user why and change nothing. Where rk cannot tell which entry a commit or branch
means, it prints the command for it; unsure: ask the user.

## Sorting old decisions

Decisions from before events existed are sorted only on the user's word. Read every
one and judge its content, never its owner or a search for words. The test is that of
core 5.3; these close calls hold for new entries too, but a bare yes gets no new entry.

Stays a decision:

- what the product does or does not do, how it is built, a choice with its reason,
  something turned down;
- what a version contains or leaves out; a release, a sign-off, a yes to a spec, a yes
  to a plan that settles a design, a scope or a limit;
- a rule that holds beyond the day, also when it sounds like daily work ("never push",
  "at most two suites at a time");
- what stays installed or switched on for good on the user's machine;
- the only record of why something exists, and an entry that a later one gives as its
  reason;
- an entry with a half of each kind.

Becomes an event:

- the course of the work: start, stop, compact, a cleanup, who does which task, what
  comes first (unless it gives the reason why a feature exists);
- a yes to one step, a team or any other plan;
- a permission or an install for one run, one release or one evening, also when later
  entries name it;
- which debts one round takes (one dropped for good stays), the set-up of one round
  (the method for all rounds stays);
- "first test, then choose", once a later decision holds the result.

How: list each id as `stays`, `event` or `unclear: <why>` and write nothing yet. Show
the user every unclear one and a random sample of 20 of the others; more than two wrong
= sort again with better rules. Then `rk set <ID>... --type event`; the numbers stay,
and a decision that is still `to do` is refused, since an order must not get lost.

## The commands

`add` and `set` take `--label L` (form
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
`supersede` need `--desc` (full sentences for a human; every type, stage and decision
too; only an event has none; `--note` stays the agent trace); `add task` without `--note`
is refused; imports are exempt from both (`add --imported` still needs `--owner`,
and `--note` on a done, dropped or decision row); `add stage "<kind>-<topic>"` plans a stage
(status `planned`, folder `P-<n>-<kind>-<topic>`, recorded as ref;
`stage-open S-n --why T --why-by user|agent --from D-n [--follows S-m]`, or `--open`
with the same three, gives it the next NN and renames the folder;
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
a running task of it named in a warning; `stage-sessions S-n` (read-only) lists
the stage's sessions and teammates with the transcript each recorded at its start,
"no record" for a session that recorded nothing (stage close step 6); `token [--stages]` (read-only) prints the session's file
token, the code of its claimed stage, else the first 8 characters of its session
<!-- rk:for claude-code codex none opencode -->
id (an opencode id, `ses_...`, gives its last 8), used in `handoff-<date>-<token>.md`, `auto-<stamp>-<token>.md` and
<!-- /rk:for -->
<!-- rk:for vibe -->
id, used in `handoff-<date>-<token>.md`, `auto-<stamp>-<token>.md` and
<!-- /rk:for -->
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
--status shelved` only with `--imported`.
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
staged` is not offered.
Close only what is on the base branch (`user commits`: what is done and checked).
`teardown [ID...] [--stage S-n] [--branch NAME...] [--base NAME] [--run]`
(lead) removes the worktrees and branches of finished tasks (done, dropped,
superseded; no ID, stage or branch: all of them) and of explicitly named
`--branch` branches. Without `--run` it prints a plan, changes nothing: one
REMOVE or KEEP row each (KEEP says why: task not finished, base or main
checkout or your cwd, commits not on the base, worktree not clean or locked,
waste in it), the ignored files a removal takes, and the line to run. `--run`
judges every row again, runs `git worktree remove` (never `--force`) and
`git branch -D` (only after the tip is read on the base again), prints one
receipt per row and exits 1 when a step failed; no ledger line. Show the plan to
the user first; then `--run`, by whom and with whose yes as the plan's last line
says; a teammate never runs it.
`start`, `close`, `drop`, `shelve`, `reopen` and `set` take several ids (`ID...`): one
write, one receipt line each; every id is checked first and one bad id refuses
the whole call (one error line each, every refusal listed with the unknown ids).
`reopen S-n T-m` (a closed stage and a task in it, either order) reopens both in
one call; the task alone is refused. A done stage reopens while other stages,
also of its kind, are open; it is refused when its folder is missing (an
imported or folderless stage); its next `stage-close` needs a new sign-off
and rewrites its `LEDGER.md`. With several ids only shared options
pass: `--note`, `--ref`, `--link` (not on `reopen`), on `set` also `--owner` and `--stage`, on `start` only `--owner`; one
`--desc` of drop or shelve fills only entries without one (others keep theirs,
with a note); `close` then takes no `--desc` or `--commit`.
`close`, `drop`, `shelve` and `reopen` also store their `--note` as the field
`reason` (why the entry has its current status; the next one replaces it; the
note still appends as before); `show` prints `reason: ...`, the stage record
shows it beside dropped and shelved entries.
`set <id> --ref-drop <path>` (repeatable) removes a wrong ref. `show` takes
several ids and prints, under each history line, the kit version, session id and
rule stamps the tool wrote (a line also stores its `harness`); `show` and `list` take `--json` (one line,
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
lack, stage folder absent in a clone, rule file behind the kit, `AGENTS.md`
written for another git policy, mode or pm setting than the repo has now (`AGENTS.md
does not fit mode=full (written for light)`; `rk guide sync`), and with `--stage` the
decisions not owned by the user) are listed; no git repo: git checks are skipped. In a local-only repo (`pm/config.json`: `pm` = `local`) `doctor` starts with the line `pm: local only (pm/config.json): git checks on pm/ skipped`, runs no git check on a path under `pm/`, and a missing file (outside `pm/waste/`) or stage folder under `pm/` is HARD.
`reref OLD NEW [--dry-run]` replaces a leading path prefix in every ref that
starts with it, all or nothing (refuses and writes nothing if a new path does
not exist: move the files first). `stage-close` runs the stage checks and refuses on HARD; once closed it writes
`pm/stages/<stage folder>/LEDGER.md` (the stage's entries and those touched in its
window, decisions by owner, what stays open, the `kit`, `sid` and rule stamps seen):
generated, never hand-edited, written by nothing else (an existing file without
the generated first line is not overwritten: move it away first with
the waste helper, `rk guide waste`). If the write fails after the close
line, or the file is missing, `stage-close S-n` on the done stage writes the
record only, no ledger line.
`doctor --start` feeds the session start block (`rk session-start`: `kit <version>`,
`pm: local only` in a local-only repo, a line per stale or unfitting rule file: sync between
stages, `rk guide sync`, not inside one); where a hook prints the block, a line of
it says how to call `rk`: plain `rk <cmd>` when it is on PATH, else a line
`rk() { ...; }` with the path the hook found, or the install line when `rk` is
not installed. Design step (AGENTS.md 3.3): the user's yes to a stage's spec is a user decision labelled `<stage code>/SPEC` (e.g. `03/SPEC`); a revised spec is approved with `supersede` (the label stays on the old decision; the start line stays away); while an open stage has none, the session start block prints `spec: S-<n> <stage> has no user decision labelled <stage code>/SPEC (AGENTS.md 3.3)`. No command is refused. A shell call keeps no shell state: with the `rk()`
line, start each call that uses `rk` with that line joined to the command by
`;` (`rk() {...}; rk list`); `rk` in rule text means that command.
