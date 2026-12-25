# Close: the stage close checklist (user says "close stage")

<!-- rk:for claude-code -->
Claude Code: `/rk-close` runs this guide.
<!-- /rk:for -->

Light mode opens no stages: no open stage in `rk list --type stage` = say so and stop;
one still open there (from an older rk) is closed with this checklist. `rk` = the
installed command (not on PATH: the line the session start block prints).

1. Name the stage being closed: the open stages are
   `rk list --type stage`; its folder is `pm/stages/NN-<kind>-<topic>/`.
   The stage this session claims (`running <sid8>` in the list; the session start
   block names it); none or another one: ask which. A legacy stage path from the
   appendix is read-only: do not close it.
2. First check the stage's **Done when** condition mechanically; if it does
   not hold, stop and tell the user what is missing.
3. Run the checklist below exactly in its order, from this text, not from
   memory. A `stage-close` refusal prints what is missing: fix it and rerun.
4. One todo per step; a teammate step goes to a named teammate when a team
   runs, else the lead does it.
5. Confirm each step's output exists before the next step. After closing, the
   stage folder is frozen; a stage closed too
   early: `rk reopen S-<n> --note "<why>"`, then the checklist again with a
   new sign-off.
6. End by telling the user what is left for them: an optional export of the
   session into the stage's chat folder (it holds the tail the archive lacks),
   committing under `user commits` (local-only repo: nothing under pm/ is
   committed), and the KEEP rows of step 9.

## Stage close checklist

Each step names its owner; other texts cite the steps by number.

1. Done when check run, output tail pasted into the stage README (the lead
   may run it itself, or a teammate runs it and the lead reads the tail).
   Not met -> the stage stays open, or the user accepts the gap, logged as a
   user decision linking the stage (AGENTS.md 5.3).
2. Every task of the stage done, dropped, shelved, re-staged or deferred:
   `rk list --stage S-<n>` shows no open or staged task (lead; land the
   stage's staged tasks by id once their branch is on the base branch,
   `rk land T-<n>...`; `--stage S-<n>` lands every staged entry of the
   stage); shelved tasks (`--all`) are named to the user at sign-off, they do
   not block the close. A task closed on a report or review carries it as `--ref`,
   and `--checked "<how we know it worked>"`. `rk trail --stage S-<n>`: settle
   the commits you know (it lists those of all stages); a decision still to carry
   out is done, gets a debt entry or a task of a later stage
   (`rk set D-<n> --then <IDs>` replaces the list, so name the done parts again;
   `--then-task` would put the task into this stage), or is named to the user at sign-off.
3. `pm/README.md`: every quotable number the stage produced or refuted gets a
   row in "Load-bearing numbers"; update "Do not quote / known traps" and the
   appendix lines this stage made stale (stage sequence state, current
   scripts and checkers, gaps now closed) (lead).
4. Executed handoffs (lead): move the file to
   `pm/handoffs/done/`, then `rk reref pm/handoffs/open/HANDOFF_<topic>.md
   pm/handoffs/done/HANDOFF_<topic>.md`, then `rk close H-<n> --note
   "<outcome>" --desc T`. A moved file with its old ref is a HARD
   finding at step 8.
5. Kind-specific freeze steps named in the kind file (owner as named there).
6. Chat archive into the stage's `chat/` (lead, copy only, never a digest in
   `notes/`). Open its task first, while the stage is open:
   `rk add task "chat archive" --owner lead --stage S-<n> --note "<what is copied>" --desc "<for a human>"`;
   close it when done.
   - `rk stage-sessions S-<n>` lists every session of the stage (its claims and
     the writers of its and its entries' ledger lines), each with its teammates and
     the transcript each one recorded when it started: path, exists, size. Copy
     every listed transcript. A "no record" row (nothing recorded), a missing file or a
     teammate with no transcript
     goes into `INDEX.md` as absent, never left silent (so does "no teammates");
   - secret scan of every copied file (API keys, tokens; grep the key
     prefixes listed in the appendix). Scrub in the copy only, record it in `INDEX.md`;
   - size check: each transcript < 100 MB (push limit of common git hosts;
     `rk stage-sessions` flags a larger one OVER 100 MB);
   - the closing session's own main transcript last of the transcript copies
     (snapshot at copy time; steps 7 and 8 are not in it);
   - rendered `session.md` and `INDEX.md` (what was copied, what was absent,
     snapshot time); then the stage README file index (it names `chat/` and
     every file).
<!-- rk:for claude-code -->
   Chats without a record are searched for and listed too: "no record" then means
   nothing found of that session itself; teammates found stand below it.
   The lead copies: a teammate's copy of the transcripts is refused by the
   permission classifier. Beside each listed teammate file `agent-<id>.jsonl` the
   lead copies its `agent-<id>.meta.json` (the same path, `.meta.json` for
   `.jsonl`; it names the teammate). A teammate with no SubagentStop yet (still
   running, or stopped without one) has no transcript recorded. The user may run
   `/export` into the same folder.
<!-- /rk:for -->
<!-- rk:for codex -->
   Codex: the lead copies; a teammate never copies them. A worker's own worker
   is filed under that worker, not under a lead: it is listed, on a row of its
   own, only when it wrote to the ledger itself.
<!-- /rk:for -->
<!-- rk:for opencode -->
   opencode keeps its sessions in its own database: for each of its rows the lead
   runs the export command it prints (`opencode session export <sessionID>`) into
   the folder; a teammate never exports them. A session that cannot be exported
   goes into `INDEX.md` as absent.
<!-- /rk:for -->
<!-- rk:for vibe -->
   Vibe keeps each transcript as a folder: the lead copies the listed folders
   whole; a teammate never copies them. A child that never made a shell, write,
   edit, process or agents call is not listed (rk saw no call of it). A worker's
   own worker is filed under that worker, not under a lead: it is listed, on a
   row of its own, only when it wrote to the ledger itself.
<!-- /rk:for -->
7. Result, then user sign-off (lead). First write the stage's result and have it
   checked ("The result and its check" below). Then ask via {{ASK}}; the question
   shows the result itself (`rk show S-<n> --field result`), since the user reads it
   before they sign, and the
   output of `rk doctor --stage S-<n>` (hard findings fixed first, soft ones
   listed, the stage's decisions not owned by the user, each with its owner
   and the decisions it links). Changes asked: redo the steps they touch (another
   wording of the result = a new draft and a new check), ask
   again. Only after the user answered (`--link` names the stage; `--stage` does not count): `rk add decision "<sign-off>" --owner user --link S-<n> --note "<the answer>" --desc "<for a human>" --then "<what follows>" --because "<the user's words>"`
   (what follows: the tasks for what stays open, else `nothing:<why>`; `rk guide ledger`).
8. `rk stage-close S-<n> --sign-off D-<m>` (lead), the last ledger step. It refuses without a
   checked result, when an entry named in the result was replaced, dropped, shelved or
   reopened after the check (check it again), on open
   or staged tasks and on a missing ref or stage folder (`rk doctor --stage`
   also checks the ledger against HEAD) and prints the soft findings; fix
   what it names, rerun. It also lists events that read like a rule or that a later
   entry names: one that still binds becomes a decision once the user agrees
   (`rk set E-<n> --type decision --owner <who decided>`, with a desc, `--then` and
   `--because`, `rk guide ledger`). The stage's `LEDGER.md` and the other views are
   generated from the ledger at close: never edit them; a correction is a new
   entry in the current stage (of the result: a line beside it, below). Why: a
   hand-kept copy drifts from the ledger.
9. Worktrees and branches (lead; no git repo or `user commits`: skip it): `rk teardown --stage S-<n>`
   prints the plan (add `--base <branch>` when the stage landed on another branch
   than `pm/config.json` `base`); then the same line with `--run`, by whom and with
   whose yes as the plan's last line says, only once no live teammate works in a
   worktree it lists. KEEP rows
   stay; name them to the user. It writes no ledger line, so it runs after
   step 8. Why: a finished task's worktree and branch are not left behind, and
   nothing unmerged or unclean is removed.

Edits made after a critic's YES go into the close note of their task
(`rk guide team`, step 6).

## The result and its check (step 7)

The result says what the stage brought, for a reader who was not there. Whoever did
the work tends to claim too much, so another agent checks each sentence against the
ledger. This check runs at every close, also one-on-one, and needs no question to the
user (core 1).

1. **Draft** (lead): a file in `pm/scratch/` with one to five lines, one sentence per
   line: what holds now, and what failed or was left out. No counts and no list of open
   items, rk works those out. Each sentence ends with the entries that prove it:
   `Buoy 3 has a linear drift model (T-1, D-4).`
2. `rk stage-result S-<n> --file <draft>` stores it and prints what the ledger says of
   each entry. Where that is less than the sentence claims (dropped, to do, not
   checked), correct the file and store it again before anyone checks it.
   `--turns <ID>,<ID>` names the entries (at most 7) at which the stage changed its
   course; a new call replaces the list.
3. **Check** by the user or by a fresh agent with the critic's tier line (via {{SPAWN}}).
   The checker neither wrote the draft nor did any of the work: rk refuses only the name
   of the draft's author, the rest is yours to keep. Give it the brief below, not one of
   `rk task-brief`, and add nothing, above all not why you think a sentence holds.
<!-- rk:for codex -->
   On Codex put the brief into a file and send its path. A spawn needs an open task: `rk add task "check the result of S-<n>" --owner crit1 --stage S-<n> --note "DELIVERABLE: pm/scratch/S-<n>-verdicts.txt NOT IN SCOPE: changing the result" --desc "<for a human>"`,
   then the task name `t_<k>_crit1` with that task's number; close the task before step 8, its note names the file, not the verdicts.
<!-- /rk:for -->
<!-- rk:for none -->
   Here you cannot start one: write the brief into a file for a second session that
   the user starts, or ask the user to judge the sentences.
<!-- /rk:for -->
4. `rk stage-result S-<n> --verdicts pm/scratch/S-<n>-verdicts.txt --who <checker>` stores
   the verdicts (`--who user` when the user judged), the file as the checker left it (a
   line rk refuses goes back to the checker). All `supported`: go on with the sign-off.
   Otherwise claim less, name the missing entry or leave the sentence out, store the new
   draft, and let a fresh agent check it, with the next file name
   (`S-<n>-verdicts-2.txt`) in the brief and in this command: a new draft drops all
   verdicts. A failure that the checker reports beside the file goes into the next draft.
   When every sentence is `supported`, name it in the sign-off question: the user decides
   whether the result must say it (then a new draft and a new check).
5. Two rounds at most. What still does not pass goes to the user with its verdict: they
   judge it, or the stage closes unchecked (below).

The brief, `<...>` filled in:

```
You check the result of stage S-<n> in <repo>. You did not write it and did not do the
work. `rk show S-<n> --field result` prints it: one sentence per line, at its end the
entries it rests on. Do not run `rk show S-<n>` without `--field result`, and open no
other verdicts file: they show what others said.
Write <repo>/pm/scratch/S-<n>-verdicts.txt: one line per sentence, in the same order,
nothing else in it, each line one of:
  supported
  too strong: <which entry, and what it really says>
  wrong: <which entry, and what it really says>
`supported` rests only on the entries the sentence names: `rk show <ID>` (title, status,
desc, note, reason, checked, state, refs; the history shows late changes); a file that a
ref names may be read. Then look through `rk list --stage S-<n> --all --limit 0`. It cuts
titles and gives no reasons, so `rk show` what bears on a sentence and every dropped or
shelved entry: one that says otherwise makes the sentence `wrong`, also when not named.
- supported: the named entries say all of it.
- too strong: they say less (built, not used; agreed, not done; one case, not always; an
  agent's claim given as a fact), or a part has no entry. True, but only in another
  entry: `too strong: stands in T-<m>`.
- wrong: an entry says otherwise, also a later one that replaced it.
A failure of the stage that no sentence mentions: name it and its entry in a line of its
own at the end of your report to the lead, not in the verdicts file.
A lenient judge is worthless here: before you write `supported`, look for the reason why
the sentence does NOT hold.
Change nothing in the ledger (only `rk show`, `rk find`, `rk list`, `rk trace`). Do not
open notes, reports or chats of the stage that no named entry refers to.
```

**When the checker erred**: never overrule a verdict yourself. Only when you can name the
entry that shows the error, and once per draft, a second fresh agent gets the same brief
with the next file name (`S-<n>-verdicts-2.txt`) and does not hear of the first one. Its
verdicts replace the first ones, no new draft needed; the history of the stage keeps
both, and the sign-off question gives both.

**Closing unchecked**: `rk stage-close S-<n> --sign-off D-<m> --unchecked "<why>"`, only
when the user agreed (a stage given up early, no second agent to be had). The stage then
shows as "not checked". Without any draft there is no result to show either:
`rk show S-<n> --field result` prints an empty line, so say in the sign-off question that
the stage closes without a result. What is missing can follow later, with `--afterwards`:
without a draft both, the commands of 2 and 4; with a draft from before the close only a
new check, that of 4. Its sentences stay; an error gets a `--correction`.

**After the close** nobody rewrites a result. An error gets a line beside it:
`rk set S-<n> --correction "<text>"`.
