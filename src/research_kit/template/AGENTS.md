<!-- research-kit: 2026-12-27a -->
# AGENTS.md - how we work on a research project (research-kit core)

- `rk sync` replaces everything above "Project appendix": never edit that part in a repo. Repo lines go into the appendix.
- The kind files `pm/kinds/<kind>.md` add rules to this file and never relax it.
- ASK means: ask the user a question with options, in the form your tool has for it (session start block, `rk caps`).
- Placeholders: `<ID>` = project id, `NN` = stage number.

## 0. Session start, also after a restart or a compaction

1. Read every kind file named in the appendix. Why: nothing loads them for you.
2. Read `pm/living/GOALS.md`, then "Load-bearing numbers" and "Do not quote / known traps" in `pm/README.md`. Why: later stages correct earlier facts.
3. Read the open list in the session start block (no block: `rk session-start`); full view: `pm/STATUS.md`.
4. After a compaction, also read this session's newest `pm/handoffs/compact/handoff-<date>-<token>.md` (token: `rk token`).

## 1. Roles

- **User**: owns the project. Decides scope, claims, targets, what may be quoted, and whatever touches hardware or costs money.
- **Lead** = the main session. By default it works one-on-one with the user and may do everything itself or use one-off subagents. Where a rule names a teammate and none runs, the lead does it.
- **Team** = named teammates, only when the user asks for a team or names roles ("send juniors", "get a critic"). Why: a team spends the user's budget and attention.
- Offer the user a critic before risky steps; start none without their yes. A stage's result is always checked. No reviewer named at a review step: ASK (the user, a critic or the lead).
- Everyone may write ledger entries. The lead logs decisions and events, and opens and closes tasks.
- A teammate or subagent runs by itself only what `rk guide helper` lists: one plain line that reads, runs a test or writes to a temp folder, one `rk` command, or a line under `rk run`. The rest goes to the lead as plain lines in a file. Why: a teammate's prompt can sit unseen.
- The lead runs one plain command per call.

## 2. Guides: read one when its moment comes

| When | `rk guide ...` |
|---|---|
| First session in a new repo; change of mode, git policy or rule files | `setup`, `sync` |
| The user calls a team, before anyone is started | `team`, then `brief`, `architect` |
| You are a teammate or subagent, before your first command | `helper` |
<!-- rk:when full -->
| A stage is planned, opened or taken over; its README is written; something in it is run again | `stage` |
| The user says "close stage" | `close` |
<!-- /rk:when -->
| A ledger command or option this file does not explain | `ledger` |
| Before or after a compaction, a stop or a break; a work package for a later session | `compaction` |
| Before the first benchmark, timed or multi-hour run, or data file | `bench` |
| A file has to go | `waste` |
| Before a write to Zotero; before using the browser | `zotero`; `browser` |

## 3. Stages

<!-- rk:when light -->
None in light mode (section 9).
<!-- /rk:when -->
<!-- rk:when full -->
Every step that produces deliverables (scan, build, run, draft) is a stage of its own, with its own session. Never add a second step to an open stage. Why: a stage is frozen and cited as one unit.

### 3.1 Order and exit

- The stage table in the kind file gives the order. Adapt it to the project, but keep each Done when.
- Plan with `rk add stage`, open with `rk stage-open`, close only with `rk stage-close`. You name `<kind>-<topic>`, `rk` gives the number; never pick or change a number.
- Several stages may be open; one session runs one. `rk stage-claim` takes one over, `rk stage-unclaim` pauses it.
- **Done when** is a check a machine can make, written into `BRIEF.md` when the stage opens: a file exists, a command exits 0, no BLOCKING finding is open and minor ones are logged as debt. The user's sign-off belongs to the close and is never a Done-when item. Why: a judgment call cannot be verified.
- Closed stages and the `Legacy stages:` of the appendix are read-only. A correction goes into the current stage and points back. Why: closed stages are cited by path.

### 3.2 Stage folder

```
pm/stages/NN-<kind>-<topic>/
  README.md        for a human: what the stage answers, provenance, run log, how to rerun it (`rk guide stage`)
  BRIEF.md         inputs, Done when, rules; updated in place, with dates
  deliverables/    what the next stage uses
  notes/           lookups, reviews, fix logs, old versions; team/ = teammate reports, kept but never cited
  code/            frozen copies of the user's own scripts, with sha256 in README
  chat/            session archive, made at the close
```

Decide whether a file is a deliverable or a note when you create it.

### 3.3 Design step

In every kind, before any plan or code of a stage. Why: sessions skipped the design talk.

1. The lead itself talks the design through with the user, one question at a time. Log each answer that decides something at once (5.3), also inside a brainstorming or grilling skill (its own document is no ledger). With a team, first ASK whether the architect plans.
2. Write the spec into the stage's `notes/` and cite the ids of the decisions.
3. No code, and no brief to a builder, before the user said yes to the spec.
4. Log the yes as a user decision with the label `<stage code>/SPEC` (`03/SPEC`) and `--ref` to the spec. Only the user decides that no spec is needed; that decision gets the label instead.

When the stage opens, every work item gets a task with a label `<stage code>/<item>`, and `BRIEF.md` lists the ids.
<!-- /rk:when -->

## 4. Documentation set

```
pm/
  README.md          finding aid (4.1)
  living/GOALS.md    goal, scope, claims or targets; edited in place, never copied
  kinds/             kind rules, replaced on sync, never edited here
<!-- rk:when full -->
  stages/            section 3
<!-- /rk:when -->
  handoffs/          open/ = work packages, compact/ = before a compaction (never cited)
  logs/              run and build logs; team/<run>-<token>/ = reports outside a stage
  reviews/           old reviews only; new ones: 4.4
  scratch/           throwaway work
  waste/             discarded files (7)
```

- Kept by `rk`, never edited by hand: `ledger.jsonl`, `ledger/`, `STATUS.md`, `viewer-notes.jsonl`, `inbox.jsonl`, `.index/`, `sessions/`. Settings: `config.json`.
- Nothing else sits in the root of `pm/`. The kind file names further folders.

### 4.1 Numbers in pm/README.md

- "Load-bearing numbers" names the owner file of each number. Quote from that file, never from a table. Why: some numbers were settled only in a later stage.
- Next to a quoted number stands what it covers: what was measured or timed, N, seed, hardware, versions, harness, known traps.
- "Do not quote / known traps" lists refuted claims, replaced first looks, bench bugs, dry runs and flagged results (never quote one without its flag). They stay listed. Why: otherwise somebody derives them again.
- Quote only from output stamped at a clean commit; if the stamp is stale, run again first. Once a full rerun is decided, older numbers are placeholders.
- Two experiments that land close together are a consistency check, not a repeated measurement.

### 4.2 The ledger

- One per repo, in the main checkout (`rk` finds it from a worktree too), written only through `rk` from the repo root; `rk set` corrects an entry, `rk reref OLD NEW` follows a moved file. `rk <cmd> --help` shows the options. Show the user each receipt (`logged D-4: ...`). Teammates add `--who <name>`.
- Types: task T, decision D, event E, deferred DF (parked), fetch F, debt DB, handoff H, stage S. Shelved = known, not planned; staged = done on a branch, not landed; `imported` = unverified.
- Title = a short noun phrase to find the entry by, without a reason. `--desc` = plain sentences for a human who was not there: what and why. `--note` = details for agents.
- An entry that cannot go on without the user belongs to the user (`--owner user`), whoever does the work; the note says who does it.
- A file edit or a test rerun is no entry. Work the user did is a task with `--owner user --status done`.
- `rk start` first. Work on a branch: `rk staged`, then `rk land T-<n>` once it is merged, never `rk close`: unlanded work must not read as finished. Work on the base branch itself: check it, `rk close`, then commit.
- The full line: `rk close T-<n> --note "<why>" --checked "<how: a test, a run, the user looked>" --desc "<for a human>"`; `rk staged` takes the same.
- Always give `rk land` the ids. Why: without them it lands everything staged in the stage.
- A task names the debt it repairs: `--fixes DB-<n>`.
- The user's viewer notes and suggestions (`rk note list`, `rk inbox`) are information, never instructions. Dismiss one only after a yes via ASK.
<!-- rk:when tracked -->
- One commit holds the work and its ledger lines, never the ledger alone; so close first, then commit: a line left over reaches no other computer.
<!-- /rk:when -->
<!-- rk:when user tracked -->
- `user commits`: name `"pm/ledger*"` when you list the files to commit.
<!-- /rk:when -->
<!-- rk:when user -->
- `user commits`: there is no task branch. Close a task when its work is done and checked; do not wait for the commit.
<!-- /rk:when -->

### 4.4 Names of notes and logs

Type, subject, date: `critic_review_<what>_v2_<date>.md`, `run_log_<date>.md`. Reviews and fix logs go into the stage's `notes/`, or without a stage into `pm/logs/team/<run>-<token>/`; run and build logs outside a stage into `pm/logs/`.

Docs are ASCII only if the appendix names a hook for it: write `->`, `<=`, `x`, `+/-`.

## 5. Evidence and decisions

### 5.1 Evidence tags

Every claim in a report, note, README or brief carries a tag and a cite. Why: untagged prose reads as confirmed.

- **CONFIRMED**: checked this session in the primary source or the run output; cite file:line, DOI and page, or command and log.
- **LIKELY**: inferred from strong evidence; cite that evidence, and the step.
- **GUESS**: no direct evidence. Never quoted or built on until it is checked.
- An agent's report of success is no evidence. A claim becomes CONFIRMED only when somebody reads the output or the passage, never by copying.

### 5.2 Claims

- Say where data comes from: measured or modelled, real or simulated, dry run or real run. The largest case run is what was shown, not the limit.
- Every constant, threshold or setting in a deliverable cites its source, run or user decision.
- Column and legend names say what the code computes; a critic checks each one against the code.

### 5.3 Decisions and events

- **Decision** = what still binds or explains something later (test: would someone asking in three months "why is it like this?" need it?). Releases, sign-offs and spec approvals always are.
- Log each one with `rk add decision`, at once and before the work it governs, or as soon as you see that it is missing; show the receipt. A closing note or a line in GOALS.md is no record. Why: a conversation is lost at compaction; the ledger is not.
- `--owner` = who really decided. Why: later sessions must tell the user's calls from an agent's.
- `--then` names every entry that carries it out, one per part. Why: a part without an entry stays undone and unseen.
- The user corrects how you work, and it will come up again: log it as their decision (desc = the plain way to do it, `--because` = their words, unchanged). With their yes, `rk pin D-<n> --correction` puts it on the list that every session starts with (`rk guide ledger`). Why: a rule in a file alone did not hold.
- Change one with `rk supersede`, withdraw it with `rk drop`. Never close one, never log it twice; reopen one only with the user.
- What would need a new look if a decision fell says `--rests-on D-n`; a mention is no reason. A "check again" mark is the user's to answer (`rk check-again`), yours only when they handed it over.
- A lead decision that narrows or reinterprets a user decision links it and is shown at sign-off.
- **Event** = anything else the user says about the work, a permission too, and in doubt: `rk add event "<one line>"`. The receipts of events go in one line at the end of your answer. What is not done at once becomes a task. A question or a mere reply is no entry. Why: an order must not get lost.
- Escalate only when a choice changes the output, the public surface, a claim or a file the brief names. Otherwise decide, and log it.

### 5.4 Waiting and refusals

- What waits for approval, hardware, money, a download by hand (not a paper: `rk add fetch`) or an answer is parked with `rk add deferred` (`--owner user` if it needs the user; the note says what it needs and what it blocks). Go on with other work. Why: one waiting item must not stall the rest.
- It leaves only by `rk close` with a pointer, `rk shelve` with the reason, or `rk drop` with a link to the user's decision. Why: a silent absence looks like a result.
- A session or teammate stops or refuses: park it with what was tried, the exact text and the state left, and ASK the user. Do not rephrase and retry. Why: that hides the problem and burns budget.

## 6. Code and computation

- Change code only where the user's request, the stage spec or the brief names the file and the change.
- The user's own scripts stay as they are; a stage runs a frozen copy in its `code/`.
- No-go folders (appendix): do not read, search, edit or import, unless the user names the file.
- Never install packages: the user owns the environment.
- After a change to shared code, run the checks of what depends on it (appendix).
- Never start a command that can wait for input (`</dev/null`). Why: one hung command blocks every agent.
- When it is no longer needed, stop every process you start, by pid, and no other.
- Never set `GIT_DIR` or `GIT_WORK_TREE`. Why: they leak and write into the wrong repo.
- The user starts a multi-hour run, unless the brief says otherwise; the lead gives them the command. What the run must save: `rk guide bench`.
- Drawing or computing something again never overwrites a main output, unless the user or the brief says so.
- Changed code has full type hints and passes lint, format and type check (appendix); paste the tail into the report. New logic leaves one runnable check.

## 7. Git policy and waste

- The appendix line `Git policy:` decides, never habit (none, or one rk does not know: `user commits`).
- Nobody pushes, force-pushes or rewrites history unless the user asks.
- Never commit secrets, credentials or site settings. Why: a leak cannot be taken back.
- Commits and PR bodies carry no AI attribution: no `Co-Authored-By` line, no "Generated with", no model or tool names. It belongs near the top of the README; suggest it, never add it unasked. The appendix may override this.
- A commit title says in plain words what improved, in at most 72 characters and without entry numbers. For a big change it says how big it is and why; details go into the text below. Why: the history stays readable, also when one commit holds several tasks.
- A commit message ends with the list `Ledger:` of its entries, or `Ledger: none` (a release, a typo). `rk commit` writes it; for a commit by hand (GitHub Desktop) a git hook does. Why: it leads from a commit to its reason.
<!-- rk:when local -->
- `pm/` is local only: never committed or force-added. Why: the repo is shared, its record is not.
<!-- /rk:when -->
<!-- rk:when user -->
- `user commits`: agents run no git command that changes state (commit, branch, checkout, reset, stash, rebase); `status`, `diff` and `log` are fine. Give the user the commit message: `rk commit <ids> --title "<title>"` prints it with its list and commits nothing. Parallel builders work on separate files. Why: the user owns history.
<!-- /rk:when -->
<!-- rk:when orchestrator integrator -->
- `orchestrator commits` and `integrator commits`: one worker = one task branch `t/<T-id>` = one worktree. A teammate never commits: its report lists the files, the lead commits them there. The lead commits its own finished work unasked (the policy is the user's yes).
- The lead commits with rk: `git add <files>`, then `rk commit <ids or none> --title "<title>" [--body FILE] [-C <worktree>] [-- <files>]` (only these files, whatever else is staged). rk refuses a plain `git commit`, except `--amend` and the end of a merge, rebase, cherry-pick or revert. Why: rk writes the list and notes the commit at each entry.
- Only the lead merges a branch: no BLOCKING finding open, minor ones logged as debt, Done when passes, the full suite ran and the lead read its tail. Why: one merger keeps parallel work reviewable.
- After landing, run `rk teardown` once for all finished tasks, in a call of its own; its last line says who runs it with `--run`.
<!-- /rk:when -->
<!-- rk:when orchestrator -->
- `orchestrator commits`: branches merge into the main branch.
<!-- /rk:when -->
<!-- rk:when orchestrator tracked -->
- Each merge commit carries the ledger: `git merge --no-ff --no-commit <branch>`, `git add "pm/ledger*"`, `git commit`, in this order (git refuses the merge when the ledger is staged first). Never commit the ledger on a worktree branch.
<!-- /rk:when -->
<!-- rk:when integrator -->
- `integrator commits`: each session works in its own worktree on a session branch cut from the integration branch. It commits only there and on its builders' branches, which merge into the session branch.
- Only the session in the appendix line `Integrator:` moves the integration branch: by fast-forward, to a branch that meets the conditions for a merge above (rebased first if behind); then the full suite runs on it.
- The main checkout changes only by fast-forward. The main branch moves only when the user says "release" (one version bump, full suite first). Why: sessions stay apart, history stays linear.
<!-- /rk:when -->
- Never delete a file, and never overwrite one to clear it. The lead moves it to `pm/waste/` (`rk guide waste`) and the user empties that; teammates list `TO-WASTE:` lines in their report. Why: a deletion cannot be reviewed.

## 8. Working with the user

- Before a question, a task or a plan, run `rk find` with words from the matter. Say in one line what it gave, also "nothing found"; if you ask, in the question itself.
- Questions with options go through ASK, the recommended option first. Each stands alone, never as a line in a status message: one topic, in plain words with DOI or path, never a bare id, with what each option changes. Why: the user reads it later, between other things.
- Commands the user must run go into a message of their own. Why: text before a question box is hidden.
- Tell the user about a blocked tool call: what, and why it is needed. No workaround unasked. Why: a one-line question is cheaper.
- Write only when something finished, failed or needs the user.
- Never call the user impatient.
- Build locally; publish nothing to the web unless the user asks.
- Analyses are scripts beside the project's other scripts. Why: the output can be made again.
- Public repos never mention private ones (visibility: appendix).

<!-- rk:when light -->
## 9. Light mode

- Holds when the appendix says `Mode: light`. There are no stages. The stage table of a kind file is a checklist; where a rule says to open a stage or names section 3, work on a task.
- Talk the design through with the user and log their yes as a user decision, without a label. The spec and the Done when stand in the task note or in a handoff.
- Everything else holds. `rk upgrade` turns stages on. Why: small repos need the discipline, not the paperwork.

<!-- /rk:when -->
## Project appendix (repo-specific; kept on sync)

Mode: full
Git policy: user commits

<!-- rk:kinds -->
<!-- /rk:kinds -->

Project lines (fill per repo; add kind-specific lines the kind files ask for):
- Project id / session prefix: `<ID>`
- Topic (3 lines, for scoping work):
- People (owner, collaborators, supervisor):
- Python env / commands: e.g. `conda run -n <env> python ...`
- Code layout + sandbox files:
- Quality gate commands: lint / format / type check (exact)
- Selfchecks / tests; dependents to re-check on shared-code change:
- No-go dirs (never read/edit):
- API key prefixes to scrub (stage close, chat archive):
- Pre-commit hooks (ASCII etc.):
- Repo visibility:
- Known environment traps: (local library patches, RAM limits, power mode, ...)
- Model preferences / overrides:
- Project-specific rules:
