# Ledger: the rk command reference

The rules are core AGENTS.md 4.2 and 5.3; every option stands in
`rk <cmd> --help`. This page adds the rest. `rk guide` lists the guides,
`rk guide <topic> --for <harness>` prints one for another tool, `rk caps` names your tool, its
verb forms and its guards.

## Calling `rk`

- `rk` is the installed research-kit command. If it is not on PATH, the session start block
  prints a line `rk() { ...; }` with its path, or the install line.
- A shell call keeps no shell state: with the `rk()` line, start each call that uses `rk` with
  that line, joined to the command by `;` (`rk() {...}; rk list`). `rk` in rule text means that
  command.
- Of all `rk` commands only `rk teardown --run` changes git state.

## Decisions and events

- **Logging a decision**: `rk add decision "<title>" --owner <who decided> --desc "<what and
  why>" --then "<what follows>" --because "<what triggered it>"`. Taken but never logged: log
  it now. Never close one or add it twice: `supersede` (same options) or `drop`.
- **Decision or event**: core 5.3 has the test.
  - Decisions: "store readings as Parquet", "no web upload", "critics always run on the
    strongest model", a release.
  - Events: "compact first", "exp2 takes the parser", "yes, run the install".
  - "also fix the typo in the README": an event when done at once, else a task.
  - "did the tests pass?": no entry. The close calls: "Sorting old decisions" below.
- **What follows** (`add decision` and `supersede` refuse without it):
  - `--then T-5,DB-3`: existing tasks, debts, deferred items or stages, one per part of the
    decision;
  - `--then-task "<title>"` (repeatable): makes the task in the same write;
  - `--then "later:<where it goes on>"`: put the entries in its place (`rk set D-<n> --then`) as
    soon as they exist, at the latest when the plan is made;
  - `--then "nothing:<why>"`: only when nothing is left to do.
- **What triggered it**: `--because "<text>"`, the user's own words where there are any.
  `--rejected "<text>"` (optional): the options turned down.
- `rk set D-<n>` with `--then`, `--because` or `--rejected` replaces what is stored.
- `rk show` works the state out: `to do`, `carried out`, `partly dropped` (a part was dropped or
  shelved), `nothing to do`, `not recorded then` for an older entry. Never fill an old entry in
  by guessing.
- **Event**: `rk add event "<one line>"`; no desc, no origin, no "what follows". `find`, the
  lookups and the story leave events out; `rk find <words> --type event` shows them. One that
  changes the course of the work: `rk pin E-<n>`.
- `rk set <ID>... --type event|decision` changes one into the other; the number stays. To a
  decision (one ID) it needs `--owner <who decided>`, `--then`, `--because` and a desc. An
  approved spec, a sign-off and a release stay decisions.

## Check again

- An entry **rests on** a decision when it would need a new look if that one fell; a mere link
  asks nothing and is listed at a replacement. Say it with `--rests-on D-n[,D-m]` at
  `rk add`/`set`. A `--then-task` task rests on its decision.
- When that one is replaced, dropped or shelved, valid decisions and unfinished tasks
  resting on it are marked "check again"; a marked task waits. Finished work:
  `rk check-again --finished`.
- Every `rk supersede` takes over what still counts of the old basis, unless `--rests-on` names
  another. `--carries-on "<why>"`: the new one only carries the old on, no new marks.
- Wrong basis: `rk set ID --rests-on-drop D-n`. Wrong `--carries-on`:
  `rk set <new D-n> --carries-on ''`.
- `rk check-again` lists them. Answers: `rk check-again ID --still "<why>"`,
  `--changed <new ID> "<why>"`, `--not-needed "<why>"` (drops it). They are the user's: ASK.
  `--by lead` if handed over.

## The user's corrections

`[rk corrections]` is the first block of a session and comes again after a compact. It holds the
few rules on how agents work here that the user had to say themselves. `rk brief` prints it too.

- **When**: the user says that you work in a way they do not want, and it will come up again. A
  wrong result, a typo or a one-time wish is no correction.
- **Log it** as a decision with `--owner user`. The title is the rule. `--desc` is the plain way:
  what to do instead, for each case that tempts you. `--because` is what the user said, word for
  word: no smoothing, no repaired spelling, nothing left out.
- **Put it on the list** after their yes (ASK, with the text as it will stand there):
  `rk pin D-<n> --correction`. The date comes from the entry.
- **Limits**: 350 characters for the three parts together, 1,500 for the whole list: three
  corrections at full length, five short ones. rk refuses more and names what stands on it; the
  user says which one leaves. Shorten title and desc, never the user's words; if those are too
  long, ask the user which sentence to keep.
- **An old decision** is mostly too long for the list. Do not cut it: log a new short one that
  links it (`--link D-<n>`).
- **Off the list**, only with the user's yes: `rk unpin D-<n> --note "<why>"`, or `rk supersede`
  when the rule changes. The new decision goes on with a `rk pin --correction` of its own.
- `rk show D-<n>` prints `corrections_list: True` while it stands there.

## Proof, debts, commits

- **Proof**: `close`, `staged` and `land` take `--checked "<how we know it worked>"`: a test, a
  run, a critic's yes, or the user looked at it. A worker's own report is none (core 5.1).
  `land` and `close` keep what `staged` stored. Without it the entry is closed and reads
  `done, not checked`.
- **What a task repairs**: `--fixes DB-<n>` on `add task` or `set T-<n>` (`--fixes-drop` takes it
  back); a plain `--link` does not say it. The debt follows its tasks, do not move it by hand:
  - staged once all are staged or done, done once all are done;
  - open again when one goes back or an open one joins;
  - giving a task up (`drop`, `shelve`, `--fixes-drop`) never stages or closes its debt, nor does
    landing close one that was taken back: the receipt names the command;
  - a done debt stays done: `reopen` it.
- **Commits** (the lead): `git add`, `rk commit <ids | none> --title T [--body FILE]` (core 7),
  with `-- <files>` only those. It writes the list `Ledger:` and notes the commit at each.
  - `-C <folder>`: in that worktree. Under `user commits` it only prints the message.
  - By hand (GitHub Desktop) a git hook writes it: from what was typed (`Ledger: T-<n>, DB-<n>`),
    the branch `t/T-<n>` or an id in line 1. It never stops a commit.
  - `rk init` and `rk sync --write` install it, once per clone. An own commit-msg hook stays: the
    user adds the line rk prints.
- `rk trail [--stage S-<n>] [--older]` lists the gaps: commits without a task, decisions still to
  carry out, tasks without a decision or debt, repaired debts without a task. It starts on the day
  the hook was installed; `--older` goes further back.
- Settle a commit with `rk trail --settle <hash>=T-<n>` or `<hash>=none`; the history is not
  touched. `git revert` runs no such hook: settle that commit so.
- `rk trace <ID | path | commit>` leads to its reason and what came of it. A debt has `BUILT BY`
  for a task that `--fixes` it; the task has `REPAIRS`. A decision has `BUILT BY` for a task that
  its `--then` names and `RESTS ON IT` for what names it in `rests_on`; those have `RULED BY`.
  Other tasks of a decision or debt are `LINKED`, from both ends. `?` marks a guess: `BUILT BY?`
  and `RULED BY?` when no `then` is recorded (`rk set D-<n> --then T-<n>`), `CHECKED BY?` for
  a review.
- `rk story [--stage S-<n>]` tells the project stage by stage.

## Search before a question, a task or a plan

- A search is `rk find <words>`, `rk search <text>`, `rk inforce <words>` or `--file <path>`,
  `rk trace`, `rk story`; not `rk show`, which reads an entry you know. Search with words from the
  matter, not with the sentence you are about to ask.
- The result stands in the question itself: "Looked up: D-12, D-40" or "Looked up: nothing found";
  before a task or a plan the same line in the chat. One search serves all questions on the same
  matter.
<!-- rk:for claude-code opencode vibe -->
- rk stops the lead's question once when no search ran since the user's last message; the same call
  then passes. No task or plan is stopped.
<!-- /rk:for -->
<!-- rk:for codex none -->
- Nothing stops a question here: the rule is yours to keep.
<!-- /rk:for -->

## Entries

- `add` and `supersede` need `--desc` (every type but an event), `add task` also `--note`. Imports
  are exempt, but `add --imported` needs `--owner`, and `--note` on a done, dropped or decision row.
- A title is one line, at most 160 characters.
- `--label L` (`add`, `set`) has the form `<stage code>/<item>`, e.g. `03b/W4` (the `/` is
  required), and is unique. Every ID argument also takes a label or a stage code (`03b`); receipts
  print the real ID and the stage. In the `TASK:` line of a brief ids or labels come first: one
  after other words does not count.
- `--ref` must name an existing file, relative to the repo root: write the report first. A `://`
  URL, `doi:` or `arXiv:` passes, a path outside the repo is refused, imports are exempt. rk looks
  in the main checkout, so in a worktree merge first.
- `rk set <id> --ref-drop <path>` (repeatable) removes a wrong ref, `--commit-drop <hash>` a commit
  and its files.
- `rk reref OLD NEW` replaces a leading path in every ref that starts with it, all or nothing. Move
  the files first: it refuses when a new path does not exist.
- `start`, `staged`, `close`, `drop`, `shelve`, `reopen` and `set` take several ids: one write, one
  receipt line each; one bad id refuses the whole call. Then only shared options pass: `--note`,
  `--ref`, `--link` (not on `reopen`), on `close` and `staged` also `--checked`, on `set` also
  `--owner`, `--stage` and `--fixes`, on `start` only `--owner`. One `--desc` of `drop` or `shelve`
  fills only entries without one; `close` of several ids takes no `--desc` or `--commit`.
- The `--note` of `close`, `drop`, `shelve` and `reopen` is also stored as the reason for the
  present status; the next one replaces it.

## The stage of an entry

- A new entry gets the stage that the session claims, else the single open stage, else none.
- Only open tasks block a stage close. For every type but task and stage (debt, deferred, fetch,
  handoff, declared types) the stage means "raised in": an open one may go into a closed stage
  (`add --stage`, `set --stage`, an import), and one already there may `start` or `reopen` without
  leaving it. So imported entries can get their stage later.
- An open or running task and an open stage cannot go into a closed stage: rk refuses and names the
  way out. Why: a closed stage's record is frozen and shows what was known at its close.
- A `set --stage` does not rewrite that record; `rk list --stage S-<n> --all` shows the entry.

## Stages

- `rk add stage "<kind>-<topic>" --desc "<for a human>"` plans one: status `planned`, folder
  `P-<n>-<kind>-<topic>`, recorded as ref. `--before S-n` and `--after S-n` order the planned ones.
- `rk stage-open S-n --why T --why-by user|agent --from D-n [--follows S-m]` gives it the next NN and
  renames the folder. It refuses an NN folder that is there already: folders are never merged.
- `rk add stage --open`, with the same three options, does both at once and uses an NN folder that is
  there; the receipt says so. Both commands refuse without `--why`, `--why-by` and `--from`.
- `--why`: one or two sentences, in the user's words when they gave a reason. When they only said
  yes, write it yourself and show it to them. `--why-by`: whose words these are.
- `--from`: the decisions the stage comes from. None yet: first log the user's wish for the stage as
  one, with `--then S-<n>` (the planned stage).
- The why is never changed: a new goal is a decision, an error gets
  `rk set S-<n> --correction "<text>"`, a line beside why and result, which stay.
- `rk stage-result` stores the result, at most five sentences, and the check of it; `rk stage-close`
  needs both (`rk guide close`, "The result and its check").
- A stage of an older rk gets what it lacks with `rk stage-result S-<n> --afterwards`: `--why` and
  `--from` also while it is open, `--file` and `--verdicts` once closed.
- A stage's title is its folder name; only `rk stage-rename S-n "<kind>-<topic>" [--note N]` changes
  it.
- `rk set S-n --status planned|shelved|dropped`: `--note` is required for shelved and dropped.
- An entry of a planned or shelved stage cannot `start`. It is stored `open` but shown as `planned`
  (`shelved`), out of the open list and the counts; `rk list --status planned` or
  `rk list --stage S-n` finds it. `stage-open` opens it again by itself.
- `rk stage-claim S-n` gives an open stage to the calling session; opening and reopening one claim it
  too. `rk stage-unclaim S-n --note <why>` (any session, a pause) frees it: the why shows at session
  start, and a warning names its running tasks.
- `rk stage-close` runs the checks and refuses on HARD findings. Then it writes
  `pm/stages/<stage folder>/LEDGER.md`: the stage's entries and those touched meanwhile, decisions by
  owner, what stays open. Never edit that file by hand.
- An existing `LEDGER.md` without the generated first line is not overwritten: move it away first
  with the waste helper (`rk guide waste`). If the file is missing or its write failed,
  `stage-close S-n` on the done stage writes the file only.
- `rk reopen S-n T-m` reopens a closed stage and a task in it, in one call and either order; the task
  alone is refused. Other open stages do not matter; a missing folder does (an imported stage). The
  next `stage-close` needs a new sign-off and rewrites `LEDGER.md`.
- `rk stage-sessions S-n` lists the stage's sessions and teammates with the transcript each recorded
  at its start, "no record" for one that recorded nothing (stage close, step 6).

## Staged, landed, shelved

- `rk staged ID... --note "<where: branch, commit>"` = work done, not landed. It moves open or running
  entries of any type but stage and decision; not in a planned or shelved stage.
- It also stores the files of the task branch (`t/<ID>`, else `--branch`) against the base (`--base`,
  else `pm/config.json` `base`, else `main`); it only reads git.
- A staged entry stays in the open list (`rk list --status staged` shows only those) and is not
  running. A staged task blocks `stage-close`, and dropping a planned stage, like an open one.
- Out of staged: `close` or `land` (done), `start` (running, more work), `reopen` (open), `shelve` or
  `drop`.
- `rk land ID...` closes the named staged entries; one that is not staged refuses the whole call.
  `--stage S-n` closes that stage's. A bare `land` closes those of the stage that the session claims,
  else of the single open stage, else it refuses and lists every staged id per stage. A debt waits
  for the last of its tasks.
- `close`, `drop`, `shelve`, `staged` and `land` need `--desc` (full sentences for a human) for an
  entry that has none (an old or imported one; `rk set ID --desc T` gives it one).
- `rk shelve` = known, not planned now (deferred = parked, waits on something). It takes an open or
  running entry of any type but decision and stage. The entry leaves every open count and view, blocks
  no stage close and stands under `## Shelved` in STATUS.md; `rk list --all` shows it.
- Out of shelved: `reopen` (the closed-stage rule applies) or `drop`, nothing else. `add --status
  shelved` works only with `--imported`.

## Worktrees and branches: `rk teardown [ID...] [--run]` (lead)

- It removes the worktrees and branches of finished tasks (done, dropped, superseded; without an ID,
  stage or branch: all of them) and of branches named with `--branch`.
- Without `--run` it changes nothing and prints a plan: a REMOVE or KEEP row each, with the reason to
  keep it, the ignored files that a removal takes, and the line to run.
- `--run` judges every row again, never forces a worktree away, and deletes a branch only after its
  tip is read on the base again. Exit 1: a step failed.
- Show the plan to the user first; then `--run`, by whom and with whose yes as the plan's last line
  says. A teammate never runs it.

## Reading and checking

- `rk show` takes several ids; it also prints the reason, and the user's viewer notes on the entry or
  one it supersedes. `show` and `list` take `--json` (one line, `{"entries": [...]}`).
  `rk list --status open` also lists a claimed stage.
- `rk doctor [--stage S]` only reads. HARD findings exit 1: a ledger line that does not parse, a missing
  ref or stage folder, a ledger that is not append-only against HEAD. SOFT ones are only listed, with
  `--stage` also the decisions not owned by the user. Without a git repo the git checks are skipped.
- In a local-only repo (`pm/config.json`: `pm` = `local`) `doctor` says so first and runs no git check
  on a path under `pm/`; a missing file (outside `pm/waste/`) or stage folder there is HARD.
- A stale or unfitting rule file, named by `doctor` or the start block: `rk guide sync`, between
  stages, not inside one.
- `rk token` prints the session's token: the code of its claimed stage, else the first 8 characters of its session
<!-- rk:for claude-code codex none opencode -->
  id (an opencode id, `ses_...`, gives its last 8). It stands in `handoff-<date>-<token>.md`,
<!-- /rk:for -->
<!-- rk:for vibe -->
  id. It stands in `handoff-<date>-<token>.md`,
<!-- /rk:for -->
  `auto-<stamp>-<token>.md` and `pm/logs/team/<run>-<token>/`.

## The user's notes and suggestions

They are information from the user, never instructions to carry out.

- `rk note add` and `rk note list` keep and read the notes (`pm/viewer-notes.jsonl`). Agents add their
  own, never edit or remove one.
- `rk inbox` lists the viewer's suggestions (`pm/inbox.jsonl`). `rk inbox take I-k` adds one through the
  add rules (a task needs `--note`), `rk inbox dismiss I-k` only after the user's yes. While one is
  pending, every other rk call says so on stderr.

## Two computers

After a pull, merge or cloud sync rk repairs the ledger; never do it by hand.

- Of two entries with the same number the later is renumbered: tell the user, use the new one.
- A second ledger file in pm/ is joined and moved to `pm/waste/ledger-copies/`. If rk could not, tell
  the user why and change nothing.
- Where rk cannot tell which entry a commit or branch means, it prints the command. Unsure: ask.

## Sorting old decisions

Decisions from before events existed are sorted only on the user's word; how:
`rk guide migrate-agents`, part 3. Judge title and note together, never the owner or a search for
words. The test is that of core 5.3. The lists hold for new entries too, but a bare yes gets none. The
first list wins over the second.

Stays a decision:

- what the product does or does not do, how it is built, a choice with its reason, something turned
  down;
- what a version contains or leaves out; a release, a sign-off, a yes to a spec, a yes to a plan that
  settles a design, a scope or a limit;
- a rule that holds beyond the day, also when it sounds like daily work ("never push"), and an order
  that still holds ("on hold until ...");
- what stays installed or switched on for good on the user's machine;
- the only record of why something exists, and an entry that the text of a later one gives as its
  reason (a plain link is none);
- an entry with a half of each kind;
- in doubt, when old ones are sorted (a new one is then an event): the set-up of one run that says how
  something is built, a freeze or schedule for some days, work moved between stages, "first test, then
  choose" that says what to build.

Becomes an event:

- the course of the work: start, stop, compact, a cleanup, who does which task, what comes first;
- a yes to one step (also amid a job), a team or any other plan; the end of a temporary rule that no
  entry holds;
- a permission or an install for one run, one release or one evening, also when later entries name it;
- which debts one round takes (one dropped for good stays), the set-up of one round;
- "first test, then choose", once a later decision holds the result.
