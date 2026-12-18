<!-- research-kit: 2026-12-18c -->
# AGENTS.md - how we work on a research project (research-kit core)

Working method for every project kind (paper, software, reverse engineering, experiment, thesis), from research-kit. Everything above "Project appendix" is replaced on sync: never edit it in a repo copy; repo lines go into the appendix. Kind rules live in `pm/kinds/<kind>.md`, one per kind in the appendix kinds block; they add to this file, never relax it. Details live in `rk guide <topic>`; a moved section leaves a line in its old spot saying where it went. Each rule carries a reason so a later session can judge an edge case. Placeholders: `<ID>` = project id, `NN` = stage number, `<kind>`, `<topic>`.

Verbs: the rules name six acts; the session start block and `rk caps` give each one's form in the tool in use, `rk guide harness` the table.

| Verb | Meaning |
|---|---|
| ASK | a question with options to the user |
| SPAWN | start a named teammate from a brief |
| MESSAGE | to a running teammate |
| ROSTER | who is running |
| DONE | a teammate's end signal with its report path |
| WAIT | how the lead waits on report files |

## 0. Session start

### 0.1 Every session (also after restart or compaction)

1. Read every kind file named in the appendix kinds block. Why: kind rules are not loaded automatically.
2. Read `pm/living/GOALS.md`, then `pm/README.md` "Load-bearing numbers" and "Do not quote / known traps". Why: facts established in later stages override earlier ones.
3. Read the open list (4.2): the session start block (`rk session-start`) prints it; else `rk list`; full view `pm/STATUS.md`. After a compaction also this session's newest `pm/handoffs/compact/handoff-<date>-<token>.md` (the start block names it). Note the appendix `Mode:` and `Git policy:` (sections 3, 7 and 9 branch on them).

### 0.2 First session in a new repo

Moved to `rk guide setup`: first-session steps (CLAUDE.md pointer, credentials, appendix, no silent defaults, GOALS agreed first).

## 1. Roles

- **User** = project owner. Decides scope, claims, targets, what is quotable, what touches hardware or costs money. All work is the user's work.
- **Teamlead** = main session. Plans, briefs, integrates, reports; discusses goals and issues with the user. Session model weaker than the expert tier line for this tool (no such line: skip this): say so in one line, continue. Under `integrator commits` each session leads its own stage (7). Anyone writes ledger entries, only through `rk`; the lead logs decisions, opens and closes tasks.
- **One-on-one** (default) = the lead works with the user, no team, and may do everything itself; one-off subagents optional. Stage rules stay. A rule naming a teammate (runs a check, drafts, moves a file): the lead does it. No critic unless the user asks: at a review step the lead asks via ASK who reviews (the user, a one-off critic, or the lead); tests and evidence checks still apply. Why: most work needs no team, and an uncalled one spends the user's budget and attention.
- **Team** = named teammates spawned per task, only when the user invokes one: asks for a "team" or names roles ("send juniors", "get a critic"). One team per stage or work package. Delegate work that would crowd the lead's context (a long run, a wide search, a many-file build) or needs a second, unanchored view; small work stays with the lead. The lead may run the final checks itself. Why: the lead's context is scarce; execution inside it crowds out judgement.
- **Teammate and subagent commands**: a teammate runs only a read-only or temp-only line, a test run, one rk command or a temp-folder script (may pipe into grep, head, tail, wc), or `rk run -C <worktree> -- <cmd>`; no guard approves it (the permission check may prompt); in a ledger repo every other line goes to the lead as plain lines in a file (guard teammate-line, `rk caps`). The lead runs one plain command per call and `rk teardown` alone. Why: a teammate's prompt can sit unseen.

## 2. Teams (only when the user invokes one, 1)

Moved to `rk guide team`, the only place for team rules; read it before a team spawns: 2.1 roster, architect (`rk guide architect`), critics; 2.2 lifecycle, review, fix loop, verify; 2.3 brief template (`rk guide brief`; `TASK: T-<n>` names an open task), reports, handed-over commands; 2.4 refused calls.

## 3. Stages (full mode; light mode: section 9)

Every step producing deliverables (scan, build, run, draft) is its OWN stage with own session, team (if one runs), archive. Never fold second work step into open stage. Why: a stage is the unit of provenance and freezing.

### 3.1 Naming and sequence

- Folder `pm/stages/NN-<kind>-<topic>/`, session name `<ID>_NN_<kind>_<topic>`. NN = one chronological number shared by all kinds, the next free one at opening (never hand-picked). A planned stage has folder `pm/stages/P-<n>-<kind>-<topic>/` and no NN. Follow-ups (`--follows S-<m>`) take a suffix letter (`03b`); an inserted stage takes the next NN; optional stages take one only when they run. Renumber nothing. Why: the forecast is computed, so no stored number goes wrong.
- Several stages may be open at once, also of one kind; one session runs one stage. (Re)opening a stage claims it for the session; `rk stage-claim S-<n>` takes one over, `rk stage-unclaim S-<n> --note "<why>"` pauses one.
- Stage sequence: the stage table in each kind file. Adapt the stage set per project; keep each row's Done when.
- **Done when**: every stage opens with a mechanical exit check in `BRIEF.md` (file exists, check exits 0, counts match, no BLOCKING finding open, minors logged as debt). User sign-off is a close step, never a Done-when item. Why: completion by judgment call cannot be verified.
- Plan a stage with `rk add stage "<kind>-<topic>" --desc "<what it is for>"`; open it with `rk stage-open S-<n>` or `rk add stage ... --open`; never `rk start` a stage. The stage entry is the only record of its state; only `rk stage-close` closes it.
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

- **Design step** (every kind; before any design or plan work of a stage): (1) the lead asks the user via ASK whether the architect (`arch1`, 2.1) does the planning (only when a team runs, else the lead plans; yes = `arch1` writes the design file before any worker starts, no = the lead writes the INTERFACES and CHANGE IMPACT blocks into the briefs; the team guide's architect triggers are the lead's recommendation in the design-step question, not the choice: the user's answer wins); (2) the lead itself holds the design talk with the user: one question at a time, discrete options via ASK, recommended option first (section 8); each answer that decides something is logged at once, also inside a brainstorming or grilling skill (its design doc is no ledger): `rk add decision "<what>" --owner user --desc "<for a human>"`, receipt shown; the spec cites those D-ids; (3) the spec is a file in the stage `notes/`; no code and no implementer brief before the user said yes to it; (4) the yes is logged as `rk add decision "<spec approved>" --owner user --desc "<for a human>" --label <stage code>/SPEC --ref <spec file>` (stage code = the stage folder's prefix (03, 03b), e.g. `03/SPEC`); a revised spec is approved with `rk supersede <decision in force> "<spec v2 approved>" --owner user --desc "<for a human>"`; a stage with no design step gets that label on a decision "no spec needed": only the user decides it, asked via ASK, logged `--owner user`. While an open stage has no such decision, the session start block prints `spec: S-<n> <stage> has no user decision labelled <stage code>/SPEC (AGENTS.md 3.3)`; no `rk` command is refused. Why: sessions skipped the design talk, let an ad-hoc subagent plan, or kept a brainstorm's decisions only in its design doc.
- `BRIEF.md` (lead) = inputs, Done when, rules, kind skill + mode if the kind file names one, no hand-kept decision list (the ledger has them); updated in place with dated "update" sections. When the stage opens, every work item gets a task `rk add task "<item>" --label <stage code>/<item> --note "<deliverable and scope>" --desc "<for a human>" --ref <the stage BRIEF.md>`, owner `lead` until handed out; the BRIEF lists the task id next to each label. Use a label only if it exists in the ledger. Why: a label that names nothing cannot be resolved later.
### 3.4 Stage close (user says "close stage")

Moved to `rk guide close`: the 9-step checklist with owners, chat archive and sign-off, `rk stage-close`, then `rk teardown`.

## 4. Documentation set

```
pm/
  README.md          finding aid (4.1)
  ledger.jsonl       the store (4.2), committed
  STATUS.md          generated open view, gitignored
  living/GOALS.md    goal, scope, claims or targets; edited in place, never copied into stages
  kinds/             active kind files (replaced on sync; never edit locally)
  stages/            section 3 (full mode only)
  handoffs/open/     work packages for later sessions, committed; done/ once executed
  handoffs/compact/  compaction handoffs, gitignored
  sessions/          session records (rk stage-sessions), gitignored
  logs/              run and impl logs, committed; team/<run>-<token>/ = reports outside a stage
  reviews/           older critic reviews (light mode), gitignored
  scratch/           throwaway work, gitignored
  waste/             discarded files + LEDGER.md (section 7), gitignored
```

Kind-specific folders are named in the kind file. Nothing else sits in `pm/` root.

### 4.1 pm/README.md = finding aid, not narrative

- "Load-bearing numbers" names, per number, the OWNER FILE (quote from there, never from table or stage row), what each timer/metric covers, refuted claims, and traps. Why: several facts were established only in a stage after the one that first produced them.
- "Do not quote / known traps": refuted claims, superseded first looks, results that carry flags ("never quote the row bare"), bench bugs, dry-run output. Refuted material stays listed so nobody re-derives it.
- Every quoted number lists protocol caveats next to it (what is timed, N, seed, hardware, versions) and names the harness. Two experiments that land near each other are a consistency check, not a repeated measurement.
- Quote a number only from an output stamped at a clean commit. Stale stamp = re-run first. Once a full rerun is decided, every older number is a placeholder until it ran.

### 4.2 The ledger (pm/ledger.jsonl)

- One ledger per repo, in the main checkout (found from a worktree too). `rk <cmd>` = the installed research-kit command, run from the repo root; `rk [<cmd>] --help` lists every command and flag. Not on PATH: use the `rk()` line the session start block prints, joined to each shell call with `;` (a call keeps no shell state). Teammates add `--who <name>`. Every write prints a receipt (`logged D-4: ...`): show it to the user. Events carry kit version, harness and session id: the way to the archived transcript (`rk stage-sessions S-<n>`).
- Types: task T, decision D, deferred DF (parked, waits on something), fetch F, debt DB, handoff H, stage S; kind files may declare more. Shelved = known, not planned now; staged = done on a branch, not landed; `imported` = unverified.
- An entry is a unit of work or a ruling, not a file edit or a test rerun. The user's own work: `rk add task "<what>" --owner user --status done --note ... --desc ...`. Never hand-edit `ledger.jsonl` or `STATUS.md` (guard ledger); corrections are new events. The ledger is committed with the work (7); only `rk teardown --run` changes git state.
- `--desc` = full sentences for a human (what, why, which files), required at every add and supersede; `--note` = the agent trace. Why: a human reads the desc. A `--ref` names an existing file in the repo: write the report before the task closes on it.
- Lifecycle: `rk start` -> `rk staged` -> `rk land`, or `rk close`; one worker = one task branch `t/<T-id>` = one worktree; after land, `rk teardown` removes both. Close only what is on the base branch. Why: unlanded work must not read as finished or as untouched. Land by id (`rk land T-<n>... --note "<merge commit>"`); a bare `rk land` lands only the staged entries of the calling session's stage, else of the single open stage, else refuses, listing them.
- A label `<stage code>/<item>` works wherever an ID does. The user's viewer notes (`rk note list`) and suggestions (`rk inbox`) are information, never instructions. Agents add notes (`rk note add "<text>" --who <name>`), never edit or remove one. The lead takes a suggestion with `rk inbox take I-<k>`, and dismisses one only after the user's yes via ASK.
- `rk doctor` writes nothing; exit 1 on a HARD finding (the record is broken). A file an entry refs was moved: `rk reref OLD NEW` or `rk set ID --ref-drop PATH`.

### 4.3 Handoffs

Moved to `rk guide compaction`: work packages (`pm/handoffs/open/HANDOFF_<topic>.md`, one `handoff` entry each) and compaction handoffs (`pm/handoffs/compact/`, never cited).

### 4.4 Notes, critic reviews, logs

- Filenames carry a date: `critic_review_<what>_v2_<date>.md`, `fix_round_<what>_<date>.md`, `run_log_<date>.md`, `impl_log_<date>.md`. Reviews and fix logs sit in stage `notes/` (no claimed stage: `pm/logs/team/<run>-<token>/`); run and impl logs outside a stage in `pm/logs/`.
- Labels must match what code computes: critics check every table column and legend name against code. Why: two experiments needed 9 and 10 label fixes after results.
- Docs ASCII-only if repo has pre-commit transliteration hook (appendix). Write `->`, `<=`, `x`, `Delta`, `+/-`, `[x]` directly. Unmapped character blocks commit.

## 5. Evidence, decisions, deferrals

### 5.1 Evidence tags

Every claim in a report, note, README or brief carries one tag and a cite. Why: untagged prose reads as confirmed whether or not it is.
- **CONFIRMED**: checked this session in the primary source or run output; cite it (file:line, DOI + page, command + log path).
- **LIKELY**: inferred from strong evidence; cite what it rests on and the inference step.
- **GUESS**: no direct evidence. Never quoted, never built on until checked.
- An agent's success report is not evidence: a tag rises to CONFIRMED only when someone read the output, file or passage. A tag never rises by being copied.

### 5.2 Claims discipline

- Disclose provenance (measured vs model-as-supplied hardware, simulated vs real data, dry run vs real run). Largest case run = demonstrated value, never ceiling.
- Every constant, threshold or setting in a deliverable cites where it came from (source, run, or user decision).

### 5.3 Decisions and escalation

- One `decision` entry per decision: `rk add decision "<what>" --owner <who decided> --note "<why>" --desc "<for a human>" [--link ID]...`, logged at once, receipt shown, in force when logged: a change = `rk supersede D-<n> "<new>" --owner ... --desc "<for a human>"`, a withdrawal = `rk drop`; never closed, never re-added, never reopened without the user; decisions already taken are logged too. Stage sign-off = a user decision with `--link S-<n>` (`--stage` does not count), logged only after the user gave it. A lead decision that narrows or reinterprets a user decision links it and is shown at sign-off. Why: later sessions must tell user calls from agent calls, and a conversation is lost at compaction; the ledger is not.
- Scope test: escalate only if a choice changes output, public surface, claims, or files named in the brief; otherwise decide, log one entry. Clusters of agent rows against one stage signal a bad brief.
- Escalation (teammate -> lead, lead -> user) is one ESCALATE block, nothing around it:
  ```
  ESCALATE <BLOCKED | NEEDS-SOURCE | AMBIGUOUS | SPEND>: <one line>
  Tried: <what was tried, tagged + cited>
  Needs: <the decision or input wanted, with a recommended default>
  State: <files touched, what is safe to keep, what is half-done>
  ```

### 5.4 Deferred items and the stop rule

- Anything that needs approval, hardware, money, a hand fetch or an unanswered question is parked: `rk add deferred "<item>" --note "needs: ...; blocks: ..." --desc "<for a human>"` (`--owner user` when it waits on them, always for a question). Other work continues. Why: one waiting item must not stall a team. Items leave only via `rk close` (with pointer), `rk shelve` (with its reason) or `rk drop` (given up, `--link D-<m>` to the user's decision), never silently. Why: absence looks like a result; only a drop linked to the user's decision reads as given up on purpose.
- Stop rule: a session or teammate stops or refuses mid-task -> lead logs it as a deferred entry (what, exact refusal text, state left) and asks the user. No rephrase/retry loop. Why: rephrasing around a refusal hides the problem and burns budget.

## 6. Code and computation

- Repo code read-only for research teammates, and for the lead while a team runs. Code edited only when the brief (one-on-one: the user's request or the stage spec) names file and change; the brief quotes that decision with its date. User's own scripts = sandbox: a stage using one runs its own frozen copy in `code/` (sha256 in README), never the original.
- No-go dirs (appendix) never read, grepped, edited, imported unless user names file. Agents never install packages: the user owns the environment. A change to shared code re-runs the checks of its dependents (appendix).
- Before a multi-hour run, persist curves, meta, argv, git stamp and sha256 of inputs/outputs; the lead reports its command, the user launches it, unless the brief says so. Re-render paths never overwrite main outputs without explicit gate.
- A stage rerun carries a run sheet in its README: ordered commands from the repo root with explicit output dirs, expected outputs, pass criteria. Frozen older stages keep old commands, valid at pinned commits.
- Benchmarks and timed runs: the software kind file, "Benchmarks / computational experiments". Why: only bench repos pay for them.
- Quality gate for changed code: lint + format check + type check, fully type-hinted, tail pasted into report (exact commands in appendix). New logic leaves one runnable check (`selfcheck` / assert).

## 7. Git policy and waste

The appendix `Git policy:` line decides; never infer it from habit. Under every policy nobody pushes, force-pushes or rewrites history unless the user asks. Local-only repo (`pm/config.json`: `pm` = `local`; the start block says `pm: local only`): `pm/` is never committed or force-added. Why: the repo is public or shared and its record is not.
- `user commits` (default): agents run no git command that changes state (commit, push, branch, checkout, reset, stash, rebase); read-only `status` / `diff` / `log` are fine. Why: the user owns history.
- `orchestrator commits`: each implementer works in its own git worktree on its own branch; a teammate never commits: its report lists the files ready to commit, the lead commits them in that worktree. Only the lead merges into the main branch, once no BLOCKING finding is open, minors are logged and Done when passes. Each merge commit carries the ledger, never a ledger-only commit: `git merge --no-ff --no-commit <branch>`, `git add pm/ledger.jsonl`, `git commit` (staged before the merge, git refuses it; a fast-forward has no merge commit). Why: one merger keeps parallel work reviewable.
- `integrator commits`: each session runs one stage in its own worktree on a branch cut from the integration branch (e.g. `dev`) and commits only there; its teammates' work is committed as under `orchestrator commits`. The main checkout changes only by fast-forward. Only the session the appendix line `Integrator: <session name>` names moves the integration branch, by fast-forward to a reviewed branch (same three conditions); no merge commits. The main branch moves only when the user says "release". `pm/` stays local only (init and sync refuse integrator without `--pm local`). Why: parallel sessions stay apart, and one integrator keeps history linear.
- Never delete files: move them to `pm/waste/` with the waste helper (no `rm`, `git rm`, overwrite-to-clear); the user empties it. Why: deletions cannot be reviewed. Only the lead runs it; teammates list `TO-WASTE:` lines in their reports. Its path, line format, legacy `WASTE/`, refs to a moved file: `rk guide waste`.

## 8. Rules of thumb

- Questions to user with discrete options go through ASK, recommended option first. A decision is its own call, never a line in a status message. Commands user must run go in their own message (text before a question box is hidden). Each question stands alone: one topic, the work named in plain words with DOI or path (never a bare label or id), what each option changes. Why: the user reads it later, between other things.
- A blocked tool call is reported to the user (what, why needed): the user approves, runs it themselves, or redirects. Nobody builds a workaround unasked. Why: a one-line question is cheaper and keeps the user's permission decision intact.
- Idle pings, confirmations and duplicate notifications get no user message: write only when something finished, failed or needs the user.
- A decision that changes one a teammate holds goes to every teammate holding the old one, in one message. Why: teammates acted on a stale decision.
- After a burst of teammate hand-backs: one summary message without questions, then each open question as its own ASK with a default.
- Never label user impatient. Never offer to relay between user and teammate: brief an interactive teammate to ask the user itself.
- Build locally; publish nothing to the web unless the user asks. Analyses = scripts next to the project's other scripts, so output can be regenerated.
- Repo visibility: record per repo (public / private-until-publication) in appendix. Public repos never mention private ones.

## 9. Light vs full mode

The appendix `Mode:` line decides; `full` = everything above.
- `light`: no stage folders, no stage tables, no close checklist (3.1-3.4 skipped; a kind file's stage table is a checklist only). Kept: roles, one-on-one by default, teams and critics when the user invokes one (1), Done when per work package (in its handoff or task note), evidence tags, the ledger (no stage entries), `pm/logs/`, handoffs, waste, git policy. Critic reviews go to `pm/logs/team/<run>/`. Why: small repos need the discipline, not the paperwork.
- Upgrade with `rk upgrade` (`rk guide setup`; adds `pm/stages/`, switches `Mode:` to full); first full stage takes the next free NN. Never downgrade a repo with closed stages.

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
