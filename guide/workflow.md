# Stages, teams and long sessions

[Back to the README](../README.md)

## Stages

A stage is one piece of work in full mode. Its folder is
`pm/stages/NN-<kind>-<topic>/` (for example `02-software-calibration`), with
`BRIEF.md`, `README.md`, `deliverables/`, `notes/`, `code/` and `chat/`.

- Open one now: `rk add stage software-calibration --open --desc "Correct the sensor drift."`
- Plan one for later: the same without `--open`; it waits as `planned` until
  `rk stage-open S-3`.
- Several stages can be open at once, each in its own session. A session
  claims the stage it works on; `rk stage-unclaim S-2 --note "<why>"` pauses
  one, `rk stage-claim S-2` takes it over in another session.

**Design step.** Before any design or plan work the agent holds a design talk
with you, one question at a time, and logs each answer as a decision. The plan
goes into a spec file in the stage's `notes/`. Your yes to it is logged as a
decision labelled `<stage code>/SPEC` (for example `02/SPEC`). Until it exists,
each session start prints
`spec: S-2 02-software-calibration has no user decision labelled 02/SPEC (AGENTS.md 3.3)`.
Nothing is refused; the line is a reminder.

**Closing a stage.** Say "close stage" or type `/rk-close`. The agent works
through a checklist:

1. Runs the **Done when** check and pastes its output into the stage README.
2. Makes sure every task of the stage is done, dropped, shelved or moved.
3. Records the numbers the stage produced in `pm/README.md`.
4. Closes executed handoffs and runs the kind's freeze steps.
5. Copies the session transcripts into the stage's `chat/` folder.
6. Asks for your sign-off, showing the `rk doctor --stage S-2` output.
7. Runs `rk stage-close S-2 --sign-off D-9`: the stage is frozen and its
   `LEDGER.md` written.
8. Shows the `rk teardown --stage S-2` plan for finished worktrees and
   branches, and runs it with `--run` after you agree.

A stage closed too early comes back with `rk reopen S-2 --note "<why>"`.

## Light and full mode

You choose at `/rk-init`. Light mode has no stage folders, stage tables or
close checklist; it keeps teams, critics, the ledger, logs and handoffs. Each
work package still gets a Done when line. `/rk-upgrade` switches to full; there
is no way back.

## Teams

A team runs only when you ask: `/team <task>`, "get a team", or a role name
("send juniors"). The lead proposes the work items and the team size; you
confirm.

| Role | Names | Model | Gets |
|---|---|---|---|
| Junior | `jr1`, `jr2`, ... | Haiku | fully defined, checkable work |
| Senior | `sr1`, ... | Sonnet | a clear goal, some judgment |
| Expert | `exp1`, ... | Opus | open-ended or subtle work |
| Architect | `arch1` (optional) | Fable | one design file before the workers start; never code |
| Critic | `crit1`, `blind1`, ... | Opus | review only |

- Each teammate writes a full report to a file (the stage's `notes/team/`, or
  `pm/logs/team/` outside a stage) and sends the lead a short message.
- `crit1` checks correctness and evidence and stays for the whole loop; a fresh
  `blind` critic each round checks outcome and intent. Owners fix; after two
  rounds with a blocking finding the lead asks you.
- In a ledger repo teammates may only run read-only commands, tests, single
  `rk` commands and scripts in a temp folder themselves. Anything else they hand to the lead as plain lines in a file;
  the lead runs them, so every permission prompt reaches you.
- Teammates never delete. They list files to discard as `TO-WASTE:` lines in
  their report; the lead moves them to `pm/waste/`.
- One team task per session works best; `/clear` after it.

## Long sessions and compaction

When the context fills, Claude Code compacts the conversation into a summary,
and summaries lose details. research-kit keeps the facts in a handoff file.

1. Say "get ready for compact" (or `/s-comp prepare`). The lead asks running
   agents to commit, fills the handoff file in `pm/handoffs/compact/`, and
   gives you the line to type.
2. Type `/compact Read <path> first.`
3. After the compact the session reads the handoff, checks `git log`, `git
   status` and the live agents, and tells you what matched and what is next.

The handoff holds your decisions word for word, what is done (with commits),
what is in flight per agent, open questions, and the next step. Even a compact
nobody announced leaves a state file there (`rk list`, recent events,
`git status`). Compacting on purpose at a stage boundary is cheaper than an
automatic compact in the middle of a task.
