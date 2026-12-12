---
name: team
description: Use when the user invokes /team, asks for a "team", "engineering team", "research team", or wants an engineering or research task split across juniors, seniors, experts and critics on different model tiers. Only on the user's call; never start a team on your own initiative.
---

# Team

Runs only when the user invokes it: `/team`, asks for a "team", or names
roles ("send juniors", "get a critic"). Otherwise the session works
one-on-one (core AGENTS.md section 1): the lead does the work itself, no
roster, no critics unless the user asks.

This skill is the only place for team rules (core AGENTS.md section 2 points
here). Load it before a team spawns.

You (main session) are the **teamlead**. You plan, size the team, spawn it,
route messages, integrate, and report. You neither do the teammates' work
nor hand the orchestration to one: while a team runs, no code, no
diagnostics, no fetching, no edits of teammate-owned files, no file moves
(except waste moves), no codebase search. Reading a deliverable to judge it
is fine; handed-over command lines are run inline (below). You write only
the `AGENTS.md` appendix, `pm/README.md`, `pm/living/*` (except files a kind
file assigns to teammates), handoffs, the stage `BRIEF.md` and memory;
everything else is a teammate deliverable.
Delegate when the work would crowd the lead's context (a long run, a wide
search, a build with many files) or needs a second, unanchored view; small
work stays with the lead. The lead may run the final checks itself.
Under `Git policy: integrator commits` other sessions lead their own teams in
the same repo: your team, worktrees, reports and waste moves are this
session's; "integrate" means fast-forwarding the integration branch only when
the appendix `Integrator:` line names this session.
If your session model is not Opus or Fable, say so in one line and continue.
The team is implicit (no `TeamCreate`).

## Roster

| Role | Names | Model | Engineering work | Research work |
|------|-------|-------|------------------|---------------|
| Junior | `jr1..jrN` | `haiku` | Mechanical, spec'd, verifiable edits | Look up one fact, fetch/extract from a given source, collect data |
| Senior | `sr1..srN` | `sonnet` | Clear goal, some judgment on how | Survey a sub-area, summarize a source set, run a defined analysis |
| Expert | `exp1..expM` | `opus` | Critical, open-ended, subtle-error-prone | Hard or contested questions, method choice, weighing conflicting evidence |
| Architect | `arch1` (optional, at most one) | `fable` | Interfaces between work items, rules a change touches; one design file, never code | Shared output format, what each source set must answer, what counts as verified |
| Critic | `crit1`, `blind<round>` | `opus` | Review only, never implement | Review only, never write the report |

Every teammate: `Agent` with `name` (role + number, never a task name; an
unnamed spawn is a one-off subagent that `SendMessage` cannot reach, never
used for a team's stage work), `model` as above,
`subagent_type: "research-kit:worker-high"` (the user names an effort
level: `"research-kit:worker-<effort>"`, low / medium / high / xhigh, model
still from the roster; Zotero work: `"research-kit-lit:zotero-worker"`,
same model). Names are unique per session; a name already taken gets the
round as suffix (`jr1-2`), recorded on the task (`rk set T-<n> --owner
jr1-2`); `SendMessage` routes a reused name to the newest agent.
The roster holds for the whole session ("have a junior" = a named teammate
on that tier).

| Critic | Engineering lens | Research lens |
|--------|------------------|---------------|
| `crit1` (loop critic) | Correctness, bugs, tests | Evidence: each claim traced to a source that actually says it; numbers, citations and evidence tags checked |
| `blind<round>` (disposable critic) | Outcome and intent, design, over-engineering | Outcome and intent, coverage gaps, conclusions that outrun the evidence |

`crit1` stays for the whole loop and re-reviews the fixes with its memory.
The disposable critic is a fresh agent every round, never reused or
messaged again; it sees only the diff or deliverable, the user's request
verbatim and the goal statement. `blind<round>` names it and its report.
`critics=1` = `crit1` only (memory across the loop, one agent, not one per
round); `critics=N` (N >= 2) = one disposable plus N-1 loop critics. Why:
worker reports anchor a critic on their framing; a fresh one judges the outcome.
Two critics and owner fixes, because one critic anchors on the author's
framing and a critic that also fixes marks its own homework. In the source
project critics found real errors every stage (26 findings in one plan
review); rows a prior pass marked "verified unchanged" were refuted about one
time in five on re-read.

**Architect.** Staff `arch1` when the work items of two or more workers
meet at an interface (one consumes what another produces), or when the task
changes or relaxes a rule that tests, code or texts already encode. These
triggers are your recommendation in the design-step question (AGENTS.md
3.3), not the choice: the user's answer wins. With none of these
triggers (no interface between two workers, no changed rule), recommend no.
On a no, you plan and write the blocks into the briefs yourself instead:
`INTERFACES:` (producer, consumer, exact format, example) and
`CHANGE IMPACT:` (each changed rule, every place that encodes it, owner).
Brief `arch1` from `architect-brief.md` in this folder. It thinks and
designs: one design file at the path you give, before any worker starts.
It never routes, spawns or implements; it stays reachable for interface
questions (via you) and checks the result in step 7. Why: interfaces fixed
first keep workers from building to different formats; a changed rule
stays stale elsewhere; an architect that routes or builds is a second lead.

## Steps

1. **Read the task.** Classify it: engineering, research, or mixed (tag per
   work item). Write the **goal statement**: the problem or question, the
   intended outcome, and how to check it (engineering: metric, test,
   observable behavior; research: the question answered, the decision it
   informs). Decompose into work items; tag each junior / senior / expert
   by how defined it is. Between two tiers, take the higher. Anything where
   a subtle error would not surface as a test failure goes to an expert;
   typing or format passes go to a senior, never a junior; a stage README
   skeleton is junior work. Note where
   items meet at an interface or change a rule: that is your
   recommendation on the architect in the design-step question (AGENTS.md
   3.3), not the choice.
2. **Size the team.** Propose sizes from the work items and the delegation
   rule above; critics at review time; plus `arch1` when the user answered yes
   in the design-step question (a step 1 trigger only recommends it). If
   that question was not asked for this work (no `pm/`, /team in the middle
   of a stage, no design step), ask it here, triggers as the recommendation;
   a yes staffs `arch1` too, a no leaves the blocks to you.
   Sizes or a roster in the invocation (`/team juniors=3 critics=1 <task>`,
   "5 Opus critics, no seniors") override your proposal and are final: skip
   to 4.
3. **Confirm with AskUserQuestion.** First option = your proposal,
   `(Recommended)`, with the work-item split in its description. Add one
   smaller and one larger alternative. The user's confirmation also
   authorizes teammates to read their codebase and files for this task; no
   further ask inside the task.
4. **Staff each work item.** Run `ListAgents` first; an idle teammate whose
   tier and domain fit gets the item via `SendMessage` (it keeps its
   context, but restate DELIVERABLE, TASK, NOT IN SCOPE and the report lines of
   the brief with the new `<round>`: an old brief may predate them). Spawn new only for independence (critics, blind reviewers), a
   missing tool, or a full or blocked context. A new name takes the next free
   number; then use the name the harness returns (it may add `-2`). One
   message per wave; stage waves when an item needs another's output
   (lookups before the build), never spawn it early. `arch1` goes first;
   workers start once its design file exists, each brief with its design-file blocks.
   One writer per shared file. Concurrency cap: at most 7 Sonnet and 5 Opus
   teammates at once.

   In a repo with `pm/ledger.jsonl`, every work item has one task before its
   brief. (`rk` = the installed command; when it is not on PATH, the
   session start block prints the line to call it with.) An item the stage BRIEF lists already has it (opened with its label
   when the stage opened): hand it out with `rk set <label> --owner <name>`,
   and add no second task. Any other item gets a new one: `rk add task "<work item>" --owner <name> --note "<the brief's DELIVERABLE and NOT IN SCOPE lines>" --desc "<for a human>" [--ref <brief file>] [--label <stage code>/<item>] [--stage S-<n>] [--link D-<n>]...`.
   The note is required (a task without one is refused): the deliverable and
   what to leave alone, as in the brief. `--ref` when the brief is saved to a
   file; `--label` when the stage plan names the item (form `<stage code>/<item>`, e.g. `03b/W4`, the `/` is required; later
   commands may use it in place of the id). Link the decisions that bind the
   task now (`--link`). The receipt gives the real id; the brief's `TASK:` line
   carries that id (or the label, listed first: `TASK: 03b/W2`; a label after
   other words does not count). A hook refuses a brief (a message with a
   `DELIVERABLE:` line, by spawn or SendMessage) whose `TASK:` line names no
   open task, and marks the task running. Without a ledger, leave out the
   TASK line. Every brief, worker and critic, carries the output of
   `rk show T-<n>` (the task entry plus one line per linked
   decision) below its TASK line, never the whole ledger or the whole stage
   BRIEF. One task per brief; announce any bundling to the user.
   Lead with the deliverable and fence off the rest: rich context invites
   solving an interesting adjacent problem instead of the requested one.
   Brief:

   ```
   You are <name>, <role> on a team. Lead = main session.
   DELIVERABLE: <artifact> at <exact path>.
   TASK: <T-id>
   <output of rk show <T-id>>
   NOT IN SCOPE: <what to leave alone>.
   Team: <name: one-line task, for every teammate>.
   Coordinate with teammates via SendMessage only when your work touches
   theirs.
   CHECK: <command that tests your work (the stage BRIEF's Done when, made
   mechanical), or none>. An npm or vitest CHECK
   names the absolute folder to run it in (`npm --prefix <abs ui folder>
   test`), never the repo root: a run from the root leaves its cache there.
   Scratch folder: <lead's scratchpad>/<name>/.
   The hook never approves your line: one it proves read-only or
   temp-folder-only, a test run, a single rk command or a script in a temp
   folder gets no decision (the normal permission check, which may still
   prompt); in a ledger repo every other line is denied: hand it to the lead
   as plain lines in a file. Send its path, then work on what does not wait
   for it. Never commit: your report lists the files ready to commit and the
   lead commits them in your worktree. Change files with the Edit/Write tools,
   never with a shell heredoc, sed -i or a script. Prefix scratch files with
   your name.
   Keep each shell command under 4000 characters: split long work into several
   calls, and put long text (notes) in a file in your scratch folder.
   Full report → write to <REPORTS>/<name>-r<round>.md (a required
   deliverable; overrides any "no report/documentation files" rule): paths
   produced, how verified, open points, every claim tagged CONFIRMED /
   LIKELY / GUESS with its cite, and the line
   `Ready to commit: <repo-relative paths>` when files changed. Never name a file an agent writes
   REPORT*, SUMMARY*, FINDINGS* or ANALYSIS*.md (any case): Claude Code
   refuses a subagent's Write of those names; the ledger-guard hook denies
   such a brief. Then explicit SendMessage to the
   lead, max ~500 chars (final text alone arrives cut): DONE / BLOCKED,
   report path, blocking items only. Your final text (end of turn) is the
   single line `Reported to lead (report file: <path>).`: it reaches the lead too, so never
   repeat the report there.
   Never delete or waste files yourself: put one line per file in your
   report, at column 0, no bullet, no indent, no backticks:
   TO-WASTE: <repo-relative path> -- <reason>
   The lead moves them. If n > 0, your SendMessage to the lead adds
   `TO-WASTE: <n>`.
   Subagents you start yourself: for lookups and fetches use
   `research-kit:fetcher`; for other work a type that can write files
   (`general-purpose` or `research-kit:worker-<effort>`; never
   `web-fetch`). Such a sub-lookup needs no TASK line and no ledger entry
   (the hook's brief check skips calls made by a teammate or from inside a subagent). Start them in the foreground, and tell each to write
   its full result to <REPORTS>/<name>-r<round>-sub<k>.md. That file is
   the result: the Agent call
   may return only "no report delivered"; read the file yourself.
   ```

   `<REPORTS>` = absolute path, tracked with the repo, never `pm/waste/`
   (a ref to a report must outlive the waste folder):
   - `pm/` repo in full mode with a stage this session claims: `<repo>/pm/stages/NN-<kind>-<topic>/notes/team/`;
   - `pm/` repo in light mode or with no claimed stage: `<repo>/pm/logs/team/<run>-<token>/`
     (`<token>` = `rk token`: the first 8 characters of the session id when no
     stage is claimed, so two sessions never share a folder);
   - no `pm/`: `team-reports/<run>/` in the lead's scratchpad directory
     (fallback `$TMPDIR/team-reports/<run>/`).

   `<run>` = `YYYY-MM-DD-HHMM` when you first spawn this team; keep it for
   the whole team. `<round>` = the next free number for that name in
   `<REPORTS>`: a file is never overwritten (a stage folder holds the reports
   of every team of the stage). Create the folder with the first brief. This
   is for worker reports only; critic reviews go to `<REVIEWS>` (step 5).
   Reports live on disk, not in the lead's context; the lead reads a report
   only when a decision needs it, and then only the needed section. Report
   files are team comms (kept in the stage `notes/`, never cited as a
   result), not deliverables.

   **Handed-over commands.** The hook refuses a teammate's other commands;
   they reach you as plain lines with
   absolute paths in a scratch file, before any attempt; teammate files
   hold code under test, never operations. Run the lines you understand
   inline in your own Bash call, ask the user about the rest (over ~20
   lines: split by step); send back the exit code and the output needed.
   Under `orchestrator commits` and `integrator commits` commits are yours
   alone (under `user commits` the user's): commit the files of a report's `Ready to commit:`
   line in the teammate's worktree (`git -C <worktree> add <files>`,
   `git -C <worktree> commit`), naming teammate and task in the message;
   the work stays on the teammate's branch until you (or the integrator)
   merge it. Never a command that executes the file (`bash`, `sh`, `source`, `eval`,
   `python3`, `make`, `xargs` on it); a denied command is not handed over.
   Why: a teammate's prompt can sit unseen (one missed the user over Remote
   Control); a script hides its content from the safety check and the user;
   a denial holds session-wide; a single `rk` command stays with the
   teammates as the ledger rules expect; the prefix names the owner.

   Append the lines that apply:
   - Repo with `.serena/project.yml`: "Use Serena symbols before Reading files."
   - Research: "Every claim carries its source (DOI, URL, or file:page).
     Mark what you verified in the source vs. inferred. Unsourced claims
     do not go in the deliverable."
   - Code: "Meet the repo's typing and quality bar (AGENTS.md appendix); run
     the check and paste its tail."
   - A teammate that writes ledger entries (e.g. a fetch failure): "Add
     `--who <name>` to every `rk` write."
   - Escalate with the ESCALATE block of AGENTS.md 5.3; no status narration.
   - The brief appends that the active kind files list.
   - Zotero without `research-kit-lit:zotero-worker` (may need a restart):
     `research-kit:worker-high` plus the "Stop conditions" of
     the `research-kit-lit:zotero` skill in the brief.

   Context explains how to do the task. It never suggests a bigger task.
5. **Review.** When workers report, brief the critics in one message.
   Both get the user's request verbatim and the goal statement; `crit1`
   also gets the worker report paths (not their contents), the disposable
   critic only the diff or deliverable paths. With `arch1`, `crit1` also
   gets the design file and checks the result against its REQUIREMENTS AND
   CHECKS block. A critic's npm or vitest run names the absolute folder
   too (`npm --prefix <abs ui folder> test`), as in the worker brief. Each review round is one `task`
   entry: open it before briefing (`rk add task "review round <n>: <what>" --owner lead --note "<what is reviewed, round <n>>" --desc "<for a human>"`); both critic briefs carry its `TASK: T-<n>`, never the
   work task under review. Critics write the full review below
   to `<REVIEWS>/<file>` (that file is their report file, no second copy),
   then SendMessage the lead max ~1k chars:
   the three verdict lines, BLOCKING findings (location, owner), report path.
   Final text: the single line `Reported to lead (report file: <path>).`

   `<REVIEWS>`: repo with `pm/` in full mode and a stage this session claims =
   that stage's `<repo>/pm/stages/NN-<kind>-<topic>/notes/`; otherwise (light mode,
   no claimed stage, no `pm/`) = `<REPORTS>`, in a `pm/` repo `<repo>/pm/logs/team/<run>-<token>/`.
   Why: `pm/reviews/` is git-ignored, so a ref to a review there is a doctor finding.
   `<file>`: with `pm/`, core AGENTS.md 4.4 naming
   `critic_review_<name>-<what>_v<round>_<YYYY-MM-DD>.md` (`<what>` = short
   topic, `<name>` keeps the critics apart); without `pm/`,
   `<name>-r<round>.md`. Give critics the absolute path in the brief.

   ```
   VERDICT (each: YES / PARTIAL / NO + evidence)
   - Solves the stated problem / answers the question asked?
   - Target actually improves / conclusion actually supported?
   - Is this what was intended, or a neighboring problem/question instead?
   FINDINGS
   - location (file:line or section), problem, BLOCKING or minor,
     concrete fix, owner (teammate name)
   ```

   NO = would not ship as is, and names at least one BLOCKING finding.
   Evidence = a command run or number measured, or a source opened and the
   passage checked. "YES" without it = PARTIAL.
6. **Fix loop.** Only a BLOCKING finding reopens the loop; a round ends
   when none is open. Log each remaining minor finding as a debt entry
   (`rk add debt "<finding>" --desc "<for a human>" --ref <review file>`), or drop it with a
   reason in the close note, or list it in your
   report without a ledger. Why: minor findings do not justify a round of
   every agent, and an unlogged minor finding is lost at compaction. Re-plan the work items, not just patch. Route findings to their owners
   via `SendMessage` (point at the critic report path and finding, do not
   paste it). `crit1` re-reviews all fixes (`SendMessage`, same review
   `TASK:` while it is open, else open a new one); a new `blind<round>`, if staffed, reviews the result.
   Max 2 rounds; then escalate the leftovers to the user (AskUserQuestion).
   Any edit made after a YES, even a minor fix, goes into the close note of
   its task (`after YES: <file, what, why>`) or back to the critic. Why: a
   YES covers the state the critic read, and nobody reviewed later edits.
7. **Integrate and verify.** The lead may run the final checks itself, or
   a named teammate runs them (a junior for run-and-report, an expert where
   judgment is needed) and pastes the tail; an agent's success report is
   not evidence, the pasted output is.
   Research: open the sources of the key claims yourself. `arch1` checks the
   result against its design: a deviation from a REQUIREMENTS AND CHECKS
   line, or an interface it calls broken, is BLOCKING (reopens step 6);
   others are minor. Report: what was built or found, verification, critic
   verdicts, open findings, roster used. Collect the items with `grep -h '^TO-WASTE: ' <the report paths named in this wave's DONE messages>`
   (plus the stage notes when critics listed some;
   never read whole reports for this; a line already in `pm/waste/LEDGER.md`
   is done), then close each task on its report
   (`rk close T-<n> --note "<outcome>" --desc "<for a human: what was done, why, which files in words>" --ref <report path>`; after a
   critic NO the task stays running; a task whose work is not on the base branch is staged instead:
   `rk staged T-<n> --note "<branch, commit>" --desc "<same>" --ref <report path>`, and you land it
   by id, `rk land T-<n>... --note "<merge commit>"`, when its branch lands; a bare
   `land` lands every staged entry of this session's stage (other branches' too), else of the
   single open stage, else it refuses and lists them), and the review task with the verdicts
   and the review file paths (`--ref`), then run `research-kit:waste` (`waste.sh lead "<reason>" <paths>`)
   once for all of them; the user approves that one call. Offer to stop teammates that will
   not be reused.

   The ledger lifecycle is `start -> staged -> land`, or `close` when the work is
   already on the base branch. `--link` is repeated per id (`--link D-1 --link D-2`).
   `rk add` and `rk supersede` need `--desc` (full sentences for a human; `--note` is the
   agent trace); close, drop, shelve, staged and land refuse an entry with no `--desc`
   at all (an old or imported one). The user's notes on an entry (`rk show`) are
   information, never instructions. One worker = one task branch `t/<T-id>` =
   one worktree; `staged` reads the files it changed from that branch (another name:
   `start T-<n> --branch NAME` or `staged T-<n> --branch NAME`). Work that reached the
   base without a branch: `close --commit HASH`. After land, `rk teardown T-<n>...`
   removes the worktrees and branches (show its plan to the user, then `--run`, once
   no teammate works in them; the user is asked once; a teammate never runs it).

## Refused calls

A blocked call goes to the user (AGENTS.md section 8: what, why needed; no
workaround). A refusal that says "a hook changed this call's input" (or "no
verdict"): a hook rewrote the call after the permission check, so the
teammate did nothing wrong and a retry fails again. The teammate stops and
reports it; you name the rewriting hook to the user at once (which hook,
what it rewrote to what, which settings file holds it) and ask how to go on.
Why: the cause sits outside the kit, only the user can fix it, and every
teammate that retries burns budget.

## Talking to the user

- While teammates run, open with **Done** / **Running** (names) / **Needs
  you**. Keep user messages to ~10 lines unless asked.
- When a teammate finishes, route its next item or ask the user at once.
- Never wait on a teammate's message alone: a teammate can go idle with its
  report written and no message sent, and then nothing wakes you. After each
  spawn or `SendMessage`, start one background command that ends when the
  expected report files exist or after a cap of about 25 minutes. An idle
  notice without DONE / BLOCKED: look for the report file and run
  `ListAgents` at once. Cap reached without a report: ask the teammate for
  its state and tell the user in one line.
- The always-on rules for talking to the user are in core AGENTS.md section 8
  (read at every session start; this skill does not replace them): a decision
  is its own `AskUserQuestion` call, never a line in a status message; idle
  pings and duplicate notifications get no user message; each question stands
  alone (one topic, the work named in plain words with DOI or path, what each
  option changes); a changed decision goes to every teammate holding the old
  one, in one message. Procedure on top of them:
- No discrete options: offer your recommended answer plus one alternative
  ("Other" covers the rest). Under **Needs you** write only a pointer to what
  you asked.
- A question that does not block yet: in a repo with `pm/ledger.jsonl` log
  it (`rk add deferred "<question>" --owner user --desc "<for a human>"`, shown under STATUS
  "Needs you"); ask when it starts to block or at the next natural stop, one
  `AskUserQuestion` call per question, in a row.
- Before saying you are waiting, run `ListAgents`; if nobody runs, say so
  and act. After a resume, assume teammates are gone.

## Red flags

- You are editing files beyond a one-line fix → message the owning teammate.
- You are spawning without a name, or with a task name → roster name.
- A teammate is briefed to orchestrate → you orchestrate; it executes.
- A teammate hands you a script, or you run `bash <file>` → run lines inline.
