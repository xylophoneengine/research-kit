<!-- research-kit: 2026-12-25a -->
# AGENTS.md - how we work on a research project (research-kit core)

Working method for every project kind. Everything above "Project appendix" is replaced on sync: never edit it in a repo copy; repo lines go into the appendix. Kind rules live in `pm/kinds/<kind>.md`, one per kind in the appendix kinds block; they add to this file, never relax it. Details live in `rk guide <topic>`. Placeholders: `<ID>` = project id, `NN` = stage number, `<kind>`, `<topic>`.

Verbs (their form in the tool in use: the session start block, `rk caps`): ASK = a question with options to the user; SPAWN = start a named teammate from a brief; MESSAGE = to a running teammate; ROSTER = who is running; DONE = a teammate's end signal with its report path; WAIT = how the lead waits on report files.

## 0. Session start

### 0.1 Every session (also after restart or compaction)

1. Read every kind file named in the appendix kinds block. Why: kind rules are not loaded automatically.
2. Read `pm/living/GOALS.md`, then `pm/README.md` "Load-bearing numbers" and "Do not quote / known traps". Why: facts established in later stages override earlier ones.
3. Read the open list (4.2): the session start block (`rk session-start`) prints it; else `rk list`; full view `pm/STATUS.md`. After a compaction also this session's newest `pm/handoffs/compact/handoff-<date>-<token>.md` (the start block names it). This file holds only the rules for the setup in line 2; `Mode:`, `Git policy:` (appendix) or the `pm` setting changed: `rk sync`.

### 0.2 First session in a new repo

Moved to `rk guide setup`.

## 1. Roles

- **User** = project owner. Decides scope, claims, targets, what is quotable, what touches hardware or costs money. All work is the user's work.
- **Teamlead** = main session. Plans, briefs, integrates, reports; discusses goals and issues with the user. Session model weaker than the expert tier line for this tool (no such line: skip this): say so in one line, continue. Anyone writes ledger entries, only through `rk`; the lead logs decisions and events, opens and closes tasks.
- **One-on-one** (default) = the lead works with the user, no team, and may do everything itself; one-off subagents optional. All rules below stay. A rule naming a teammate: the lead does it. No critic unless the user asks, except for a stage's result (`rk guide close`). At a review step with no reviewer named yet, the lead asks via ASK who reviews (the user, a one-off critic, or the lead); a reviewer the user already named stands ("you alone" = the lead), no question. Tests and evidence checks still apply. Why: an uncalled team spends the user's budget and attention.
- **Team** = named teammates spawned per task, only when the user invokes one: asks for a "team" or names roles ("send juniors", "get a critic"). One team per stage or work package. Delegate work that would crowd the lead's context (a long run, a wide search, a many-file build) or needs a second, unanchored view; small work stays with the lead. The lead may run the final checks itself.
- **Teammate and subagent commands**: a teammate runs only a read-only or temp-only line, a test run, one rk command or a temp-folder script (pipes, network: `rk guide helper`), or `rk run [-C <task worktree>] -- <cmd>`; no guard approves it (the permission check may ask); in a ledger repo all else goes to the lead as plain lines in a file (guard teammate-line, `rk caps`). The lead runs one plain command per call and `rk teardown` alone. Why: a teammate's prompt can sit unseen.

## 2. Teams (only when the user invokes one, 1)

Moved to `rk guide team`, the only place for team rules; read it before a team spawns: 2.1 roster, architect (`rk guide architect`), critics; 2.2 lifecycle, review, fix loop, verify; 2.3 brief template (`rk guide brief`; `TASK: T-<n>` names an open task), reports, handed-over commands; 2.4 refused calls.

## 3. Stages

<!-- rk:when light -->
None in light mode (section 9): `rk upgrade` turns them on.
<!-- /rk:when -->
<!-- rk:when full -->
Every step producing deliverables (scan, build, run, draft) is its OWN stage with own session, team (if one runs), archive. Never fold second work step into open stage. Why: a stage is the unit of provenance and freezing.

### 3.1 Naming and sequence

- Folder `pm/stages/NN-<kind>-<topic>/`, session name `<ID>_NN_<kind>_<topic>`. NN = one chronological number shared by all kinds, the next free one at opening (never hand-picked). A planned stage has folder `pm/stages/P-<n>-<kind>-<topic>/` and no NN. Follow-ups (`--follows S-<m>`) take a suffix letter (`03b`); an inserted stage takes the next NN; optional stages take one only when they run. Renumber nothing.
- Several stages may be open at once, also of one kind; one session runs one stage. (Re)opening a stage claims it for the session; `rk stage-claim S-<n>` takes one over, `rk stage-unclaim S-<n> --note "<why>"` pauses one.
- Stage sequence: the stage table in each kind file. Adapt the stage set per project; keep each row's Done when.
- **Done when**: every stage opens with a mechanical exit check in `BRIEF.md` (file exists, check exits 0, counts match, no BLOCKING finding open, minors logged as debt). User sign-off is a close step, never a Done-when item. Why: completion by judgment call cannot be verified.
- Plan a stage with `rk add stage "<kind>-<topic>" --desc "<what it is for>"`; open it with `rk stage-open S-<n> --why "<why>" --why-by user|agent --from D-<m>`; never `rk start` a stage. The stage entry is the only record of its state; only `rk stage-close` closes it.
- Legacy stage paths (appendix `Legacy stages:`) are frozen (read-only); new stages go to `pm/stages/`. Why: closed stages are cited by path.

### 3.2 Stage folder

```
pm/stages/NN-<kind>-<topic>/
  README.md        human-first: what the stage answers, how to rerun (below)
  BRIEF.md         lead's single source of truth (3.3)
  deliverables/    products the NEXT stage consumes
  notes/           intermediates, lookups, critic reviews, fix logs, prior versions; team/ = teammate reports - keep, never cite
  code/            frozen copies of any user-sandbox script this stage uses (+ sha256 in README)
  chat/            session archive (stage close); gitignored, raw transcripts are large
```

- Deliverable vs note is decided when a file is created. A stage is frozen once its entry is `done`; later corrections go into the CURRENT stage with a pointer back. Why: cited paths must keep meaning what they meant.
- Each stage README starts with: scope, provenance table (file | sha256 | role), run log (step | command | log path | start | end | status), results, caveats, open ends, file index (written last); no status line, no hand-kept id lists (`rk list --stage S-<n> --all`).

### 3.3 Briefing a stage

- **Design step** (every kind; before any design or plan work of a stage): (1) the lead asks the user via ASK whether the architect (`arch1`, 2.1) does the planning (only when a team runs, else the lead plans; the team guide's triggers are a recommendation in the design-step question, not the choice: the user's answer wins); (2) the lead itself holds the design talk with the user: one question at a time, discrete options via ASK, recommended option first (section 8); each answer that decides something is a user decision (5.3), logged at once, also inside a brainstorming or grilling skill (its design doc is no ledger); the spec cites those D-ids; (3) the spec is a file in the stage `notes/`; no code and no implementer brief before the user said yes to it; (4) the yes is logged as `rk add decision "<spec approved>" --owner user --desc "<for a human>" --label <stage code>/SPEC --ref <spec file> --then "<what follows>" --because "<their words>"` (5.3; stage code = folder prefix (03, 03b)); a revised spec: `rk supersede`; a stage with no design step gets the label on a decision "no spec needed", which only the user decides. Until then the start block prints `spec: S-<n> <stage> has no user decision labelled <stage code>/SPEC (AGENTS.md 3.3)`; no `rk` command is refused. Why: sessions skipped the design talk.
- `BRIEF.md` (lead) = inputs, Done when, rules, kind skill + mode if the kind file names one, no hand-kept decision list (the ledger has them); updated in place with dated "update" sections. When the stage opens, every work item gets a task `rk add task "<item>" --label <stage code>/<item> --note "<deliverable and scope>" --desc "<for a human>" --ref <the stage BRIEF.md>`, owner `lead` until handed out; the BRIEF lists the task id next to each label. Use a label only if it exists in the ledger. Why: a label that names nothing cannot be resolved later.
### 3.4 Stage close (user says "close stage")

Moved to `rk guide close`: the checklist with owners, chat archive and sign-off, `rk stage-close`.
<!-- /rk:when -->

## 4. Documentation set

```
pm/
  README.md          finding aid (4.1)
  ledger.jsonl       the store (4.2), committed
  STATUS.md          generated open view, gitignored
  config.json        settings rk reads (pm, base branch, search)
  viewer-notes.jsonl, inbox.jsonl   the user's notes and suggestions (4.2), gitignored
  .index/            search index, gitignored
  living/GOALS.md    goal, scope, claims or targets; edited in place, never copied into stages
  kinds/             active kind files (replaced on sync; never edit locally)
<!-- rk:when full -->
  stages/            section 3
<!-- /rk:when -->
  handoffs/open/     work packages for later sessions, committed; done/ once executed
  handoffs/compact/  compaction handoffs, gitignored
  sessions/          session records (rk stage-sessions), gitignored
  logs/              run and impl logs, committed; team/<run>-<token>/ = reports outside a stage
  reviews/           older critic reviews (light mode), gitignored
  scratch/           throwaway work, gitignored
  waste/             discarded files + LEDGER.md (section 7), gitignored
```

Kind-specific folders are named in the kind file. Nothing else sits in `pm/` root.
<!-- rk:when local -->
Local only here: nothing in `pm/` is committed (7).
<!-- /rk:when -->

### 4.1 pm/README.md = finding aid, not narrative

- "Load-bearing numbers" names, per number, the OWNER FILE (quote from there, never from table or stage row), what each timer/metric covers, refuted claims, and traps. Why: several facts were established only in a stage after the one that first produced them.
- "Do not quote / known traps": refuted claims, superseded first looks, results that carry flags ("never quote the row bare"), bench bugs, dry-run output. Refuted material stays listed so nobody re-derives it.
- Every quoted number lists protocol caveats next to it (what is timed, N, seed, hardware, versions) and names the harness. Two experiments that land near each other are a consistency check, not a repeated measurement.
- Quote a number only from an output stamped at a clean commit. Stale stamp = re-run first. Once a full rerun is decided, every older number is a placeholder until it ran.

### 4.2 The ledger (pm/ledger.jsonl)

- One ledger per repo, in the main checkout (found from a worktree too). `rk <cmd>` = the installed research-kit command, run from the repo root; `rk [<cmd>] --help` lists every command and flag. Not on PATH: use the `rk()` line the session start block prints, joined to each shell call with `;` (a call keeps no shell state). Teammates add `--who <name>`. Every write prints a receipt (`logged D-4: ...`): show it to the user.
- Types: task T, decision D, event E (5.3), deferred DF (parked, waits on something), fetch F, debt DB, handoff H, stage S; kind files may declare more. Shelved = known, not planned now; staged = done on a branch, not landed; `imported` = unverified.
- A file edit or a test rerun is no entry. The user's own work: `rk add task "<what>" --owner user --status done --note ... --desc ...`. Never hand-edit `ledger.jsonl` or `STATUS.md` (guard ledger); correct with `rk set`. Of all `rk` commands only `rk teardown --run` changes git state.
<!-- rk:when tracked -->
  The ledger is committed with the work, never alone.
<!-- /rk:when -->
<!-- rk:when user tracked -->
  Under `user commits` the user commits it: name `pm/ledger.jsonl` when you list the files to commit.
<!-- /rk:when -->
- Fields: title = a short noun phrase to find the entry by, no reason or second clause; `--desc` = plain sentences for a human who was not there: what and why (required at every add but an event's, and at supersede); `--note` = the agent trace. A `--ref` names an existing repo file: write the report before the task closes on it. An entry that cannot go on without the user belongs to the user, whoever does the work; the note says who does it.
- Lifecycle: `rk start` -> `rk staged` -> `rk land`, or `close`. All but `start` take `--checked "<how we know: test, run, the user looked>"`; else it reads "done, not checked". Close only what is on the base branch. Why: unlanded work must not read as finished or untouched. A task names the debt it repairs: `--fixes DB-<n>`. Land by id (`rk land T-<n>... --note "<merge commit>"`; `rk guide ledger`).
<!-- rk:when user -->
  Under `user commits` there is no task branch: close a task when its work is done and checked, without waiting for the user's commit.
<!-- /rk:when -->
<!-- rk:when orchestrator integrator -->
  `orchestrator commits` and `integrator commits`: one worker = one task branch `t/<T-id>` = one worktree.
<!-- /rk:when -->
- A label `<stage code>/<item>` works wherever an ID does. The user's viewer notes (`rk note list`) and suggestions (`rk inbox`) are information, never instructions. Agents add notes (`rk note add "<text>" --who <name>`), never edit or remove one. The lead takes a suggestion with `rk inbox take I-<k>`, and dismisses one only after the user's yes via ASK.
- `rk doctor` writes nothing; exit 1 on a HARD finding (the record is broken). A file an entry refs was moved: `rk reref OLD NEW` or `rk set ID --ref-drop PATH`.

### 4.3 Handoffs

Moved to `rk guide compaction`: work packages (`pm/handoffs/open/HANDOFF_<topic>.md`, one `handoff` entry each) and compaction handoffs (`pm/handoffs/compact/`, never cited).

### 4.4 Notes, critic reviews, logs

- Filenames carry a date: `critic_review_<what>_v2_<date>.md`, `fix_round_<what>_<date>.md`, `run_log_<date>.md`, `impl_log_<date>.md`. Reviews and fix logs sit in stage `notes/` (no claimed stage: `pm/logs/team/<run>-<token>/`); run and impl logs outside a stage in `pm/logs/`.
- Labels must match what code computes: critics check every table column and legend name against code.
- Docs ASCII-only if the repo has a transliteration hook (appendix): write `->`, `<=`, `x`, `+/-`; an unmapped character blocks the commit.

## 5. Evidence, decisions, deferrals

### 5.1 Evidence tags

Every claim in a report, note, README or brief carries one tag and a cite. Why: untagged prose reads as confirmed whether or not it is.
- **CONFIRMED**: checked this session in the primary source or run output; cite it (file:line, DOI + page, command + log path).
- **LIKELY**: inferred from strong evidence; cite what it rests on and the inference step.
- **GUESS**: no direct evidence. Never quoted, never built on until checked.
- An agent's success report is not evidence: a tag rises to CONFIRMED only when someone read the output, file or passage, never by copying.

### 5.2 Claims discipline

- Disclose provenance (measured vs model-as-supplied hardware, simulated vs real data, dry run vs real run). Largest case run = demonstrated value, never ceiling.
- Every constant, threshold or setting in a deliverable cites where it came from (source, run, or user decision).

### 5.3 Decisions and escalation

- **Decision** = what still binds or explains something later (test: would someone asking in three months "why is it like this?" need it?); releases, sign-offs and spec approvals always are. One entry each: `rk add decision "<title>" --owner <who decided> --desc "<what and why>" --then "<what follows>" --because "<what triggered it; the user's words if any>"`, logged at once, receipt shown, in force when logged (before the work it governs); a closing note or a line in GOALS.md does not record it. `--then` = the entries that carry it out, one per part (`T-5,DB-3`; `--then-task "<title>"` makes one), `later:<where it goes on>` or `nothing:<why>`. Once a spec's tasks exist, name them in each decision that says `later` for it (`rk set D-<n> --then ...`). Change one with `rk supersede` (the same options), withdraw it with `rk drop`; never closed, never re-added, never reopened without the user; decisions already taken are logged too. Stage sign-off = a user decision with `--link S-<n>` (`--stage` does not count), logged only after the user gave it. A lead decision that narrows or reinterprets a user decision links it and is shown at sign-off. Why: later sessions must tell user calls from agent calls, and a conversation is lost at compaction; the ledger is not.
- **Event** = anything else the user says about the work ("compact first", who does this task), the default: `rk add event "<one line>"`, nothing more; receipts go in one line at the end of your answer. What is not done on the spot becomes a task, never an event; a question or mere reply is no entry, a permission is an event. Sorted wrongly: `rk set <ID> --type event|decision`. Why: an order must not get lost.
- Scope test: escalate only if a choice changes output, public surface, claims, or files named in the brief; otherwise decide, log one entry.
- Escalation (teammate -> lead, lead -> user) is one ESCALATE block, nothing around it:
  ```
  ESCALATE <BLOCKED | NEEDS-SOURCE | AMBIGUOUS | SPEND>: <one line>
  Tried: <what was tried, tagged + cited>
  Needs: <the decision or input wanted, with a recommended default>
  State: <files touched, what is safe to keep, what is half-done>
  ```

### 5.4 Deferred items and the stop rule

- Anything that needs approval, hardware, money, a hand fetch or an unanswered question is parked: `rk add deferred "<item>" --note "needs: ...; blocks: ..." --desc "<for a human>"` (needs the user: `--owner user`). Other work continues. Why: one waiting item must not stall a team. Items leave only via `rk close` (with pointer), `rk shelve` (with its reason) or `rk drop` (given up, `--link D-<m>` to the user's decision), never silently. Why: absence looks like a result.
- Stop rule: a session or teammate stops or refuses mid-task -> lead logs it as a deferred entry (what, exact refusal text, state left) and asks the user. No rephrase/retry loop. Why: rephrasing around a refusal hides the problem and burns budget.

## 6. Code and computation

- Repo code read-only for research teammates, and for the lead while a team runs. Code edited only when the brief (one-on-one: the user's request or the stage spec) names file and change; the brief quotes that decision with its date. User's own scripts = sandbox: a stage using one runs its own frozen copy in `code/` (sha256 in README), never the original.
- No-go dirs (appendix) never read, grepped, edited, imported unless user names file. Agents never install packages: the user owns the environment. A change to shared code re-runs the checks of its dependents (appendix).
- Never run a command that can wait for input (`</dev/null`, no interactive tools); stop every process you start, by pid, once no longer needed, and no other; never set `GIT_DIR` or `GIT_WORK_TREE`. Why: one hung command blocks every agent, and a leaked variable writes into the wrong repo.
- Before a multi-hour run, persist curves, meta, argv, git stamp and sha256 of inputs/outputs; the lead reports its command, the user launches it, unless the brief says so. Re-render paths never overwrite main outputs without explicit gate.
- A stage rerun carries a run sheet in its README: ordered commands from the repo root with explicit output dirs, expected outputs, pass criteria. Frozen older stages keep old commands, valid at pinned commits.
- Benchmarks, timed runs, data files: `rk guide bench`, read before the first one.
- Quality gate for changed code: lint + format check + type check, fully type-hinted, tail pasted into report (exact commands in appendix). New logic leaves one runnable check (`selfcheck` / assert).

## 7. Git policy and waste

The appendix `Git policy:` line decides (none, or one rk does not know: `user commits`), never habit. Nobody pushes, force-pushes or rewrites history unless the user asks. Never commit secrets, credentials or site settings. Why: they leak and cannot be taken back. Commits and PR bodies carry no AI attribution: no Co-Authored-By trailers, no "Generated with" lines, no model or harness names; provenance goes in the README near the top (suggest, never edit unasked); the appendix may override.
- A commit names its task: `Task: T-<n>` at the end of the message (one line per task), or `Task: none` (a release, a typo). A git hook adds the line from a branch `t/T-<n>` or an id in the first line; else you write it. Why: it leads from a commit to its reason.
<!-- rk:when local -->
- `pm/` is local only (`pm/config.json`): never committed or force-added. Why: the repo is shared, its record is not.
<!-- /rk:when -->
<!-- rk:when user -->
- `user commits`: agents run no git command that changes state (commit, push, branch, checkout, reset, stash, rebase); read-only `status` / `diff` / `log` are fine. Give the user the commit message with its `Task:` line. Implementers work in the working tree on disjoint file sets. Why: the user owns history, and parallel tasks never edit the same file.
<!-- /rk:when -->
<!-- rk:when orchestrator integrator -->
- `orchestrator commits` and `integrator commits`: a teammate never commits: its report lists the files ready to commit, the lead commits them there. The lead commits its own finished work unasked (the policy is the user's yes).
- Merge gate: only the lead merges a branch, once no BLOCKING finding is open, minors are logged, Done when passes and the full suite ran too, by the lead or by a named teammate with the lead reading the tail. Why: one merger keeps parallel work reviewable.
<!-- /rk:when -->
<!-- rk:when orchestrator -->
- `orchestrator commits`: branches merge into the main branch.
<!-- /rk:when -->
<!-- rk:when orchestrator tracked -->
- Each merge commit carries the ledger, never a ledger-only commit: `git merge --no-ff --no-commit <branch>`, `git add pm/ledger.jsonl`, `git commit` (staged before the merge, git refuses it; a fast-forward has no merge commit); never commit `pm/ledger.jsonl` on a worktree branch.
<!-- /rk:when -->
<!-- rk:when integrator -->
- `integrator commits`: each session leads its own stage or work package in its own worktree, on a session branch cut from the integration branch (e.g. `dev`), and commits only there and on its implementers' branches, which merge into the session branch. The main checkout changes only by fast-forward. Only the session named in the appendix line `Integrator:` moves the integration branch, by fast-forward to a branch that passed the merge gate (rebased first if behind; never a merge commit); after each, the full suite runs on it. The main branch moves only when the user says "release" (one version bump, full suite first). Why: sessions stay apart, one integrator keeps history linear.
<!-- /rk:when -->
<!-- rk:when orchestrator integrator -->
- One `task` entry per plan task, its note one line per step: Tests / Impl / Review / Merged (`rk set T-<n> --note ...`; notes append; implementers update their own task). After land, one `rk teardown` for all finished tasks, then `--run` as the plan's last line says.
<!-- /rk:when -->
- Never delete files: move them to `pm/waste/` with the waste helper (no `rm`, `git rm`, overwrite-to-clear); the user empties it. Why: deletions cannot be reviewed. Only the lead runs it; teammates list `TO-WASTE:` lines in their reports. Its path, line format, legacy `WASTE/`, refs to a moved file: `rk guide waste`.

## 8. Rules of thumb

- Before you ask the user or start a task or plan: `rk find` with words from the matter, then one line with the result, also "nothing found", in the question if you ask.
- Questions to user with discrete options go through ASK, recommended option first. A decision is its own call, never a line in a status message. Commands user must run go in their own message (text before a question box is hidden). Each question stands alone: one topic, the work named in plain words with DOI or path (never a bare label or id), what each option changes. Why: the user reads it later, between other things.
- A blocked tool call is reported to the user (what, why needed): the user approves, runs it themselves, or redirects. Nobody builds a workaround unasked. Why: a one-line question is cheaper.
- Idle pings, confirmations and duplicate notifications get no user message: write only when something finished, failed or needs the user.
- Never label user impatient.
- Build locally; publish nothing to the web unless the user asks. Analyses = scripts next to the project's other scripts, so output can be regenerated.
- Repo visibility: record per repo (public / private-until-publication) in appendix. Public repos never mention private ones.

## 9. Light vs full mode

The appendix `Mode:` line decides.
<!-- rk:when full -->
- `full` = everything above. Never downgrade a repo with closed stages.
<!-- /rk:when -->
<!-- rk:when light -->
- `light`: no stage folders, no stage tables, no close checklist (a kind file's stage table is a checklist only; where it says to open a stage or names core 3.x, work on a task: talk the design through with the user and log their yes as a user decision, no label; the spec goes in the task note or a handoff). Kept: roles, one-on-one by default, teams and critics when the user invokes one (1), Done when per work package (in its handoff or task note), evidence tags, the ledger (no stage entries), `pm/logs/`, handoffs, waste, git policy. Critic reviews go to `pm/logs/team/<run>-<token>/`. Why: small repos need the discipline, not the paperwork.
- Upgrade with `rk upgrade` (`rk guide setup`; adds `pm/stages/`, switches `Mode:` to full); first full stage takes the next free NN.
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
