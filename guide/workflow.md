# Stages, teams and long sessions

[Back to the README](../README.md)

## Stages

A stage is one piece of work in full mode. Its folder is
`pm/stages/NN-<kind>-<topic>/` (for example `02-software-calibration`), with
`BRIEF.md`, `README.md`, `deliverables/`, `notes/`, `code/` and `chat/`.

- Plan one: `rk add stage software-calibration --desc "Correct the sensor drift."` It
  waits as `planned`.
- Open it: `rk stage-open S-3 --why "the buoys drift apart in summer" --why-by user --from D-7`.
  The why is your reason in your own words (`--why-by agent` when the
  agent had to write it), `--from` the decision it comes from; rk refuses to open a
  stage without them. In half a year they tell you what the stage was for.
- Several stages can be open at once, each in its own session. A session
  claims the stage it works on; `rk stage-unclaim S-2 --note "<why>"` pauses
  one, `rk stage-claim S-2` takes it over in another session.

**Design step.** Before any design or plan work the agent holds a design talk
with you, one question at a time, and logs each answer as a decision. The plan
goes into a spec file in the stage's `notes/`, and nothing is built until you
say yes to it. Until you do, each session start reminds you that the stage
"has no user decision labelled 02/SPEC" (your yes, logged under that label).

**Closing a stage.** Say "close stage" (command `rk-close`;
[how to type a command in your tool](../README.md#commands)). The agent works
through a checklist:

1. Runs the **Done when** check and pastes its output into the stage README.
2. Makes sure every task of the stage is done, dropped, shelved or moved.
3. Records the numbers the stage produced in `pm/README.md`.
4. Closes executed handoffs and runs the kind's freeze steps.
5. Copies the session transcripts into the stage's `chat/` folder: every
   session of the stage and its teammates, as `rk stage-sessions S-2` lists them
   (each session records where its transcript is when it starts).
6. Writes the result of the stage, at most five sentences, each with the entries that
   prove it (`rk stage-result S-2`). A second agent that did not do the work checks every
   sentence against those entries and looks for others of the stage that say otherwise;
   what claims too much goes back.
7. Asks for your sign-off, showing you the result and the `rk doctor --stage S-2`
   output. Read the result: the check is done by an agent too, and can be too mild.
8. Runs `rk stage-close S-2 --sign-off D-9`: the stage is frozen and its
   `LEDGER.md` written (`rk reopen S-2 --note "<why>"` undoes an early close). Without a
   checked result rk refuses; `--unchecked "<why>"` closes anyway, and the stage then
   shows as "not checked". It also lists events that read like a rule or that a later
   entry names: one that still binds becomes a decision once you agree.
9. Where the agent makes the commits: shows the `rk teardown --stage S-2` plan for
   finished worktrees and branches, and runs it with `--run` after you agree
   (Codex, Mistral Vibe: you run that line).

## Light and full mode

You choose at the setup. Light mode has no stage folders, stage tables or
close checklist; it keeps teams, critics, the ledger, logs and handoffs. Each
work package still gets a Done when line. `rk-upgrade` switches to full; there
is no way back.

## Teams

A team runs only when you ask: "get a team", the `team` command, or a role name
("send juniors"). The lead proposes the work items and the team size; you
confirm. It picks junior or senior where a test, a run or a look shows a mistake
at once, and expert where nothing would show it. What a team needs differs per
tool: see your tool in [install.md](install.md#2-the-plugin-in-your-tool).

| Role | Names | Default model | Default effort | Gets |
|---|---|---|---|---|
| Junior | `jr1`, `jr2`, ... | Sonnet | medium | fully defined, checkable work |
| Senior | `sr1`, ... | Opus | medium | a clear goal, some judgment |
| Expert | `exp1`, ... | Opus | high | open-ended or subtle work |
| Architect | `arch1` (optional) | Opus | xhigh | one design file before the workers start; never code |
| Critic | `crit1`, `blind1`, ... | Opus | xhigh | review only |

- The models and efforts above are the Claude Code defaults. The `Tier`
  lines in the `AGENTS.md` appendix override them, one line per role, for example
  `Tier senior: claude, opus, effort medium` (CLI, model, effort). `rk init`
  writes the five lines and `rk sync` keeps the repo's own. A missing or
  malformed line falls back to the default.
- Codex, opencode and Mistral Vibe count only `Tier` lines of their own and have no
  defaults: without a line Codex picks the model, and in the other two the worker
  runs on the session's model. `rk guide setup --for <tool>` (`codex`, `opencode`
  or `vibe`) shows the lines to add.
- The lead writes each teammate's brief with `rk task-brief T-n --to NAME`
  (with `--round N`). It writes the brief into the report folder (the stage's
  `notes/team/`, or `pm/logs/team/` outside a stage), passes `rk brief-check`
  and marks the task running. It takes
  open, running or staged tasks only.
- Each teammate writes a full report to a file (the stage's `notes/team/`, or
  `pm/logs/team/` outside a stage) and sends the lead a short message.
- `crit1` checks correctness and evidence and stays for the whole review; a
  fresh `blind` critic each round checks whether the result does what was
  asked. The worker fixes; a problem still there after two fixes goes to you.
- Teammates run only safe commands themselves and never delete; the rest goes
  to the lead, so every permission prompt reaches you ([safety.md](safety.md)).
- One team task per session works best; start a new session after it.

## Long sessions and compaction

When the context fills, your tool compacts the conversation into a summary,
and summaries lose details. research-kit keeps the facts in a handoff file.

In Claude Code you usually need not do anything: it compacts in the background,
keeps the newest messages word for word, and the agent goes on
([settings](install.md#claude-code)). The steps below are for the other tools, and for a
Claude Code session that you stop on purpose.

1. Say "get ready for compact" (command `s-comp prepare`). The lead asks running
   agents for their state and uncommitted files, fills the handoff file in
   `pm/handoffs/compact/`, and gives you the line to type.
2. Type that line: in Claude Code `/compact Read <path> first.`, in Codex,
   opencode and Mistral Vibe `/compact` alone (in opencode, words after it turn
   the line into an ordinary message and nothing is compacted).
3. After the compact the session reads the handoff, checks `git log`, `git
   status` and the live agents, and tells you what matched and what is next.

The handoff holds your decisions word for word, what is done (with commits),
what is in flight per agent, open questions, and the next step. Even a compact
nobody announced leaves a state file there (`rk list`, recent changes,
`git status`). `rk handoff snapshot` writes that same state file by hand. Outside a git repo
its git section keeps its heading and says there is no repository. After a compact that
stopped a Claude Code session, the agent checks its state as in step 3.
Outside Claude Code, compacting on purpose at a stage boundary is cheaper than an
automatic compact in the middle of a task.
