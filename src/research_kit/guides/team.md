# Team: roster, steps, review, talking to the user

Only when the user calls a team: they ask for a "team" or name roles ("send juniors", "get
a critic"). Otherwise you work one-on-one (core AGENTS.md 1).
<!-- rk:for claude-code -->
In Claude Code also `/team`, with sizes if wanted (`/team juniors=3 critics=1 <task>`).
<!-- /rk:for -->

Read this before a team is spawned. The rest of the team rules: `rk guide brief` (tasks,
briefs, report folders, handed-over commands) and `rk guide architect`.

## What the lead does

- You, the main session, are the **lead**: you plan, size the team, spawn it, pass messages
  on, integrate and report. Never hand that to a teammate.
- While a team runs, do none of the teammates' work: no code, no diagnostics, no fetching,
  no codebase search, no file moves (except waste moves and the stage close).
- While its owner works, nobody else edits a file, not even one line. After the owner's DONE
  you may make a one-line fix; anything bigger goes back to the owner by message.
- You may read a deliverable to judge it, and you run handed-over command lines
  (`rk guide brief`).
- You write only the `AGENTS.md` appendix, `pm/README.md`, `pm/living/*` (except files a
  kind file gives to teammates), handoffs, the stage `BRIEF.md` and memory. Everything else
  is a teammate's deliverable.
- `Git policy: integrator commits`: other sessions lead their own teams in the same repo.
  Your team, worktrees, reports and waste moves are this session's. You move the
  integration branch, by fast-forward, only when the appendix line `Integrator:` names this
  session.
- Your session model is weaker than the expert tier line
  (no such line: skip this): say so in one line and go on.
<!-- rk:for claude-code -->
- The team exists by itself: no `TeamCreate`.
<!-- /rk:for -->

## Roster

| Role | Names | Engineering work | Research work |
|------|-------|------------------|---------------|
| Junior | `jr1..jrN` | Mechanical, spec'd, verifiable edits | Look up one fact, fetch or extract from a given source, collect data |
| Senior | `sr1..srN` | Clear goal, some judgment on how | Survey a sub-area, summarize a source set, run a defined analysis |
| Expert | `exp1..expM` | Critical, open-ended, subtle errors likely | Hard or contested questions, method choice, weighing conflicting evidence |
| Architect | `arch1` (optional, at most one) | Interfaces between work items, rules a change touches; one design file, never code | Shared output format, what each source set must answer, what counts as verified |
| Critic | `crit1`, `blind<round>` | Review only, never implement | Review only, never write the report |

The roster holds for the whole session: "have a junior do it" means a named teammate of that
tier.

### Model and effort

They stand in the role's appendix line `Tier <role>: <cli>, <model>, effort <effort>`;
without one, rk's default for the role holds. `rk task-brief` prints the tier: spawn with
that model and effort.
<!-- rk:for claude-code -->
An effort level the user names wins over the tier's: `worker-<effort>`. Zotero work takes
`research-kit:zotero-worker` as subagent_type, with the same model.
<!-- /rk:for -->
<!-- rk:for codex -->
On Codex only a `codex` line counts, and rk has no default. For a role without a line
`rk task-brief` prints `no codex tier line for <role>: Codex picks the model`, and the spawn
carries no model and no effort (`rk guide setup` shows how to add the lines). An effort
level the user names wins over the tier's `reasoning_effort` in the spawn.
<!-- /rk:for -->
<!-- rk:for opencode -->
On opencode only an `opencode` line counts, and rk has no default. For a role without a line
`rk task-brief` prints `no opencode tier line for <role>: the subagent runs on the session's model`,
and the spawn carries no model. The effort is printed, never passed.
<!-- /rk:for -->
<!-- rk:for vibe -->
On Vibe only a `vibe` line counts; its second field is the name of an agent file (the
spawn's `config_name`). rk has no default: for a role without a line `rk task-brief` prints
`no vibe tier line for <role>: the worker runs on the session's model`, and the spawn
carries one line of `instructions` and no `config_name`. The effort is printed, never
passed: the agent file holds it. A critic of an expert's work runs on another model family:
in the default roster, spawn it with `rk-senior`.
<!-- /rk:for -->

### Names

<!-- rk:for claude-code none vibe -->
- Spawn every teammate (via {{SPAWN}}) under its roster name, never a task name. An unnamed
  spawn is a one-off subagent that no message reaches: never use it for a team's stage work.
- A name is unique in the session. If it is taken, add the round (`jr1-2`), also on the task
  (`rk set T-<n> --owner jr1-2`).
<!-- /rk:for -->
<!-- rk:for claude-code -->
- `SendMessage` to a name used twice reaches the newest agent.
<!-- /rk:for -->
<!-- rk:for codex -->
- Spawn every teammate (via {{SPAWN}}). Its task name is `t_<n>_<name>`: the task's number
  and the roster name, e.g. `t_357_jr1`, in lowercase letters, digits and underscores only.
  In a ledger repo the guard refuses a name that is not of the form `t_<n>[_<name>]`.
- The owner in the ledger is the roster name alone (`rk set T-<n> --owner jr1`).
- If a roster name is taken, add the round: `jr1-2` as owner, `t_357_jr1_2` as task name.
<!-- /rk:for -->
<!-- rk:for opencode -->
- Spawn every teammate (via {{SPAWN}})
  with the description `T-<n> <name>`. Keep its `sessionID` from the reply: a follow-up
  needs it.
- The owner in the ledger is the roster name alone. If it is taken, add the round
  (`jr1-2`).
<!-- /rk:for -->

### Critics

| Critic | Engineering lens | Research lens |
|--------|------------------|---------------|
| `crit1` (loop critic) | Correctness, bugs, tests; every table column and legend name checked against the code | Evidence: each claim traced to a source that actually says it; numbers, citations and evidence tags checked |
| `blind<round>` (disposable critic) | Outcome and intent, design, over-engineering | Outcome and intent, coverage gaps, conclusions that outrun the evidence |

- `crit1` stays for the whole loop and checks the fixes too, with its memory.
- `blind<round>` is a fresh agent in every round, never used or messaged again. It sees only
  the diff or deliverable, the user's request word for word and the goal statement. Its
  report has the same name.
- `critics=1` is `crit1` alone, one agent for all rounds. `critics=N` (N >= 2) is one
  `blind<round>` and N-1 loop critics.
- Before a push or a release a new `blind<round>` looks at everything together, not at one
  part. None staffed: offer it.
- Owners fix, critics never.

Every critic answers these questions about the whole first, then looks for bugs:
- Is the goal reached?
- Does it cure the cause, or one case of it?
- Could something be removed instead?
- Is there something like it already, in the tests too?
- Does each part stand where it belongs?
- Is the whole better or worse than before?

Why: a worker's report pulls a critic into its view, a fresh one judges the outcome, and a
critic that also fixes marks its own homework.

### Architect

- Recommend `arch1` when the work items of two or more workers meet at an interface (one
  uses what another makes), or when the task changes or relaxes a rule that tests, code or
  texts state. In every other case recommend none.
- This is only your recommendation in the design-step question (AGENTS.md 3.3); the user's
  answer decides.
- Without an architect you plan yourself and write two blocks into the briefs:
  `INTERFACES:` (producer, consumer, exact format, example) and `CHANGE IMPACT:` (each
  changed rule, every place that states it, owner).
- Its brief: `rk guide architect`. It writes one design file at the path you give, before
  any worker starts. It never routes, spawns or implements.
- It stays reachable: workers' questions about interfaces reach it through you, and it
  checks the result in step 7.

Why: interfaces fixed first keep workers from building to different formats, a changed rule
stays stale elsewhere, and an architect that routes or builds is a second lead.

## Steps

### 1. Read the task

- Say whether it is engineering, research or mixed (then mark each work item).
- Write the **goal statement**: the problem or question, the intended outcome, and how to
  check it. Engineering: a metric, a test, behavior one can see. Research: the question
  answered and the decision it serves.
- Split the task into work items. Give each a tier by how defined it is and by who sees an
  error in it:
  - a test, a run or somebody who looks sees it at once (a page, a prototype, a layout):
    junior or senior;
  - neither a test nor a look shows it (stored data, guards, timing, a number nobody
    checks): expert.
- In doubt, find out which of the two it is. If you cannot tell, it is hidden.
- "The higher tier is safer" is no reason, and neither is the tier of the last round: judge
  each later item anew.
- Typing and format passes go to a senior, never a junior. A stage README skeleton is junior
  work.
- Note where items meet at an interface or change a rule (Architect, above).

### 2. Size the team

- One team per stage or work package. Delegate what would crowd your context (a long run, a
  wide search, a build of many files) or needs a second, unanchored view. Small work stays
  with you.
- Add `arch1` when the user said yes in the design-step question. If nobody asked it for
  this work (no `pm/`, a team called in the middle of a stage, no design step), ask it here,
  with your recommendation.
- Sizes or a roster in the user's request (`juniors=3 critics=1`, "5 expert critics, no
  seniors") are final: go on with step 4.
- Otherwise propose sizes from the work items, with critics at review time.

### 3. Confirm with the user

- Ask (via {{ASK}}). First option: your proposal, `(Recommended)`, with the split of the
  work items in its description. Then one smaller and one larger team.
- Their yes also lets teammates read their code and files for this task. Do not ask for that
  again.

### 4. Staff each work item

Who gets it:

- First see who runs (via {{ROSTER}}). An idle teammate of the right tier and field gets the
  item by message (via {{MESSAGE}}) and keeps its context.
<!-- rk:for claude-code none opencode vibe -->
  Repeat DELIVERABLE, TASK, NOT IN SCOPE and the report lines with the new `<round>`: its old
  brief may lack them.
<!-- /rk:for -->
<!-- rk:for codex -->
  The message is the path of its new brief: the old one may lack DELIVERABLE, TASK, NOT IN
  SCOPE and the report lines with the new `<round>`.
<!-- /rk:for -->
- Spawn a new one only for independence (critics, blind reviewers), for a missing tool, or
  when the old one's context is full or blocked. It takes the next free number; then use the
  name that comes back (it may carry a `-2`).
- Send each wave in one message. An item that needs another's output belongs in a later wave
  (lookups before the build); never spawn it early.
- `arch1` goes first. Workers start once its design file exists, each brief with the blocks
  that concern it.
- One writer per shared file. At most 7 seniors and 5 experts at once.
<!-- rk:for claude-code -->
- In the same session, a teammate that has finished or was stopped goes on with its context
  when you message it.
<!-- /rk:for -->
<!-- rk:for codex -->
- On Codex a teammate's name carries its task, and the guard checks that task on every
  message to it: message a teammate only while its task is open.
  A new item, or work after that task is closed, needs a new spawn named for the new task
  (`t_<n>_<name>`).
<!-- /rk:for -->
<!-- rk:for opencode -->
- On opencode a follow-up is the same call with the worker's `sessionID`.
  Its prompt carries the `TASK:` and `DELIVERABLE:` lines. rk checks the task: an open one
  starts, a staged or running one is not moved;
  a closed task is denied: new work needs a new task, sent the same way.
<!-- /rk:for -->
<!-- rk:for vibe -->
- On Vibe a follow-up is `agents.send_message` to `/root/<name>`: a new turn of the same
  worker, with its context. Its message carries the `TASK:` and `DELIVERABLE:` lines. rk
  checks the task: an open one starts, a staged or running one is not moved; a closed task
  is denied: new work needs a new task, sent the same way.
<!-- /rk:for -->

Its task and brief:

- Every work item has one task before its brief. If it repairs a logged debt, log the task
  with `--fixes DB-<n>`.
- With task branches, the note of a plan task has one line per step: Tests / Impl / Review /
  Merged (`rk set T-<n> --note ...` appends). Implementers update their own task.
- Write each brief with `rk task-brief T-<n> --to <name> --append <file>`. It takes the
  task's note, marks the task running and prints the tier, then the brief's path.
- `<file>` holds the `Team:` line, the scratch folder and the brief appends
  (`rk guide brief`).
<!-- rk:for claude-code -->
- Write that file with the Write tool, never with a shell heredoc. Send the brief's text.
<!-- /rk:for -->
<!-- rk:for none opencode vibe -->
- Write that file with the edit tool, never with a heredoc. Send the brief's text.
<!-- /rk:for -->
<!-- rk:for codex -->
- Write that file with apply_patch, never with a heredoc. Give the worker the brief's path in
  one line (spawn or follow-up), never the text.
<!-- /rk:for -->

### 5. Review

- When the workers have reported, brief the critics in one message.
- All get the user's request word for word and the goal statement. `crit1` also gets the
  paths of the worker reports (not their text), `blind<round>` only the paths of the diff or
  deliverable.
- With `arch1`, `crit1` also gets the design file and checks the result against its block
  REQUIREMENTS AND CHECKS.
- Each round has one task, opened before the briefs:
  `rk add task "review round <n>: <what>" --owner lead --note "DELIVERABLE: critic review of <what>, round <n>, at <REVIEWS>/<file> NOT IN SCOPE: fixing the work under review" --desc "<for a human>"`.
  Both briefs (`rk task-brief T-<n> --to crit1`, `--to blind<round>`) carry this task, never
  the one under review.
- Critics write the full review to `<REVIEWS>/<file>`: that is their report, no second copy.
  Then they signal you (via {{DONE}}) in at most about 1,000 characters: the three verdict
  lines, the BLOCKING findings (location, owner), the path.
<!-- rk:for claude-code -->
  Their final text is the single line `Reported to lead (report file: <path>).`
<!-- /rk:for -->
<!-- rk:for codex -->
  On Codex verdicts and findings stay in the review file; the final message is the single
  line `DONE <review path>`.
<!-- /rk:for -->
<!-- rk:for opencode -->
  On opencode verdicts and findings stay in the review file; the final answer is the line
  `DONE <review path>`, which reaches you as a background result.
<!-- /rk:for -->
<!-- rk:for vibe -->
  On Vibe verdicts and findings stay in the review file; the final answer is the single line
  `DONE <review path>`, which reaches you by itself.
<!-- /rk:for -->

The form of a review:

```
THE WHOLE (one line per question under Critics)
VERDICT (each: YES / PARTIAL / NO + evidence)
- Solves the stated problem / answers the question asked?
- Target actually improves / conclusion actually supported?
- Is this what was intended, or a neighboring problem/question instead?
FINDINGS
- location (file:line or section), problem, BLOCKING or minor,
  concrete fix, owner (teammate name)
```

- NO = would not ship as is. It names at least one BLOCKING finding.
- Evidence = a command run, a number measured, or a source opened and the passage checked.
  YES without it counts as PARTIAL.

Where a review goes (give the critic the absolute path):

- `<REVIEWS>`, full mode with a stage this session claims:
  `<repo>/pm/stages/NN-<kind>-<topic>/notes/`.
- `<REVIEWS>`, every other case: `<REPORTS>` (`rk guide brief`), in a `pm/` repo
  `<repo>/pm/logs/team/<run>-<token>/`. Never `pm/reviews/`: git ignores it, so `rk doctor`
  reports a ref to it.
- `<file>` with `pm/`: `critic_review_<name>-<what>_v<round>_<YYYY-MM-DD>.md` (`<what>` = a
  short topic, `<name>` keeps the critics apart). Without `pm/`: `<name>-r<round>.md`.

### 6. Fix loop

- Only a BLOCKING finding reopens the loop. A round ends when none is open.
- Log every other finding as a debt
  (`rk add debt "<finding>" --desc "<for a human>" --ref <review file>`) or drop it with a
  reason in the close note. Without a ledger, list it in your report. Why: a minor finding
  is not worth a round of every agent, but unlogged it is lost at compaction.
- Think the work items through again, do not just patch.
- Send each finding to its owner (via {{MESSAGE}}): the review's path and the finding, never
  the pasted text.
- `crit1` checks all fixes: a message with the same review `TASK:` while it is open, else
  open a new review task for it. A new `blind<round>`, if staffed, reviews the result.
<!-- rk:for codex -->
- On Codex `crit1` is reachable only while its review task is open (step 4). After that a
  re-review needs a new `crit1` spawn, named for a new review task.
<!-- /rk:for -->
- At most 2 rounds. Then take what is left to the user (via {{ASK}}).
- An edit after a YES, however small, goes into the close note of its task
  (`after YES: <file, what, why>`) or back to the critic. Why: a YES covers the state the
  critic read.

### 7. Integrate and verify

- You run the final checks, or a named teammate does (a junior to run and report, an expert
  where judgment is needed) and pastes the tail. An agent's report of success is no
  evidence, the pasted output is.
- Research: open the sources of the key claims yourself.
- `arch1` checks the result against its design. A deviation from a line of REQUIREMENTS AND
  CHECKS, or an interface it calls broken, is BLOCKING (back to step 6); others are minor.
- Report to the user: what was built or found, how it was verified, the critics' verdicts,
  open findings, the roster used.

Then, in this order:

1. Collect the lines the teammates left for you:
   `grep -HE '^(TO-WASTE|DECIDED): ' <the report paths named in this wave's DONE messages>`,
   plus the stage notes when critics listed some. Never read whole reports for this.
2. Log each `DECIDED:` line as a decision, with its teammate (the report's file name) as
   `--owner`.
3. Commit the files of each report with `rk commit` (`rk guide brief`, "Commits"), then close or stage
   its task. After a critic's NO it stays running.
   - Its work is on the base branch, or it has no branch: close it,
     `rk close T-<n> --note "<outcome>" --desc "<for a human: what was done, why, which files in words>" --checked "<the check that ran, the critic's yes>" --ref <report path>`.
   - Its branch is not on the base branch yet: stage it, never close it,
     `rk staged T-<n> --note "<branch, commit>" --desc "<same>" --checked "<same>" --ref <report path>`.
     When the branch lands, land it by id: `rk land T-<n>... --note "<merge commit>"`. The
     debts it names with `--fixes` go with it.
4. Close the review task with the verdicts and the paths of the reviews (`--ref`).
5. Run the waste helper (`rk guide waste`; `waste.sh lead "<reason>" <paths>`) once for all
   `TO-WASTE:` lines, with the user's yes to that one call. A line already in
   `pm/waste/LEDGER.md` is done.
6. Offer to stop the teammates that you will not use again.

Branches and worktrees:

- `user commits`: workers share the working tree. There is no task branch and no teardown.
  Close a task when its work is done and checked.
- The other two policies: one worker = one task branch `t/<T-id>` = one worktree (core 7).
  `rk staged` reads the changed files from that branch (another name: `--branch NAME`). Work
  that reached the base without a branch: `rk close ... --commit HASH`.
- After landing, `rk teardown T-<n>...` prints a plan; with `--run` it removes the worktrees
  and branches. Run it once no teammate works in them. A teammate never runs it.
<!-- rk:for claude-code -->
  The user is asked once, by the tool: no {{ASK}} before it.
<!-- /rk:for -->
<!-- rk:for codex -->
  Codex cannot ask: the user runs the plan's `--run` line in their own terminal.
<!-- /rk:for -->
<!-- rk:for vibe -->
  Vibe cannot ask: the user runs the plan's `--run` line in their own terminal.
<!-- /rk:for -->
<!-- rk:for opencode -->
  The user answers one approval prompt, which shows the command. Never `--auto` in a ledger
  repo: opencode then answers rk's prompts unasked, and rk cannot tell.
<!-- /rk:for -->
<!-- rk:for none -->
  No guard asks here: get the user's yes first.
<!-- /rk:for -->

## Refused calls

A blocked call goes to the user: what, and why it is needed. No workaround (core 8).
<!-- rk:for claude-code none opencode vibe -->
Scripts: `rk run` in the form the teammate's brief names (`rk guide brief`).
<!-- /rk:for -->
<!-- rk:for claude-code -->
A refusal that says "a hook changed this call's input" (or "no verdict"): a hook rewrote the
call after the permission check. The teammate did nothing wrong, and a retry fails again: it
stops and reports. Tell the user at once which hook it is, what it rewrote to what and which
settings file holds it, and ask how to go on. Why: the cause sits outside the kit, only the
user can fix it, and every teammate that retries burns budget.
<!-- /rk:for -->
<!-- rk:for codex -->
A hook refusal on Codex names its reason and cannot ask the user.

- A refused teammate line comes to you as a plain line in a file; you run it.
- A refused delete becomes a `TO-WASTE:` line in the report.
- Any other refusal: the teammate stops and reports it. You take it to the user, who runs the
  line in their own terminal or says how to go on.
<!-- /rk:for -->
<!-- rk:for opencode -->
A hook refusal on opencode is the tool's error with rk's reason.

- A worker's refused line comes to you as a plain line in a file. It first does what does not
  wait, then ends with `BLOCKED <file path>`. You run the lines and
  follow up by `sessionID` with the output.
- A refused delete becomes a `TO-WASTE:` line in the report.
- Any other refusal: the worker ends with `BLOCKED` and the reason; you take it to the user.
- What rk itself asks reaches the user as opencode's approval prompt, which shows the
  command. If they reject it, or no prompt is possible (`opencode run`), the user runs the
  line in their own terminal.
- Denied outright: `rk migrate`; `git reset --hard`; `git stash drop` or `clear`; `git checkout <path>`,
  `git checkout -f`, `git restore` and `git switch -f` when they would
  overwrite uncommitted changes; a delete line rk cannot read;
  a line mixing a denied and a prompt ask; `automation_create` in a ledger repo; any ask from
  a Code Mode call; every ask of a worker (it gets no prompt).
<!-- /rk:for -->
<!-- rk:for vibe -->
A hook refusal on Vibe is the tool's error with rk's reason. Vibe hooks cannot ask, so every
ask of rk is a refusal there. It ends with `Vibe hooks cannot ask: the user runs this line in
their own terminal.`

- What rk would ask about elsewhere it refuses here: `git worktree remove`, `git branch -d`,
  `git reset --hard`, `git stash drop` or `clear`, `rk teardown --run`, `rk migrate`, and
  `git checkout <path>`, `git checkout -f`, `git restore` and `git switch -f` when they would
  overwrite uncommitted changes. Take such a line to the user, who runs it.
- A delete line rk cannot read is refused too, and so is every ask of a worker.
- A worker's refused line comes to you as a plain line in a file. It first does what does not
  wait, then ends with `BLOCKED <file path>`. You run the lines and follow up with the
  output.
- A refused delete becomes a `TO-WASTE:` line in the report.
- Any other refusal: the worker ends with `BLOCKED` and the reason; you take it to the user.
<!-- /rk:for -->

## Talking to the user

- Keep every message to about 10 lines unless they ask for more.
- While teammates run, open with **Done** / **Running** (names) / **Needs you**. Under
  **Needs you** only point at what you asked.
- When a teammate finishes, give it its next item or ask the user at once.
<!-- rk:for claude-code codex none -->
- Never wait for a teammate's message alone: it can go idle with its report written and no
  message sent, and then nothing wakes you. After each spawn or message start one wait (via
  {{WAIT}}) that ends when the expected report files exist, or after about 25 minutes.
- An idle notice without DONE or BLOCKED: look for the report file and see who runs (via
  {{ROSTER}}) at once. Time over and no report: ask the teammate for its state and tell the
  user in one line.
<!-- /rk:for -->
<!-- rk:for opencode -->
- Never poll: each worker's `DONE` or `BLOCKED` arrives as a background result, so go on or
  end the turn. A worker ended with neither: read its report file, then follow up by
  `sessionID`.
<!-- /rk:for -->
<!-- rk:for vibe -->
- Never poll. After each spawn or message, wait (via {{WAIT}}): each worker's `DONE` or
  `BLOCKED` reaches you as its final answer. A worker ended with neither: read its report
  file, see who runs (via {{ROSTER}}), then follow up. No answer in about 25 minutes: ask the
  worker for its state and tell the user in one line.
<!-- /rk:for -->
- Before you say that you are waiting, see who runs (via {{ROSTER}}). Nobody runs: say so and
  act. After a resume, assume that the teammates are gone.
- A changed decision goes to every teammate that holds the old one.
<!-- rk:for claude-code -->
  A working one reads it only when its turn ends: stop it, then send.
<!-- /rk:for -->
- After several reports at once: one summary without questions, then each open question on its
  own (via {{ASK}}) with a default. Core 8 holds here too.
- No clear options: offer your recommended answer and one alternative ("Other" covers the
  rest).
- A question that does not block yet, in a ledger repo: `rk add deferred "<question>" --owner user --desc "<for a human>"`
  (it shows under "Needs you" in STATUS). Ask when it starts to block or at the next natural
  stop, related ones in one call (via {{ASK}}; up to four, recommended option first).
- Never offer to relay between the user and a teammate: brief an interactive teammate to ask
  the user itself.
