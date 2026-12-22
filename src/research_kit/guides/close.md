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
   (`rk set D-<n> --then <ID>`; `--then-task` would put the task into this stage), or
   is named to the user at sign-off.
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
     (snapshot at copy time; sign-off and `stage-close` are not in it);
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
7. User sign-off (lead): ask via {{ASK}}; the question shows the
   output of `rk doctor --stage S-<n>` (hard findings fixed first, soft ones
   listed, the stage's decisions not owned by the user, each with its owner
   and the decisions it links). Changes asked: redo the steps they touch, ask
   again. Only after the user answered: `rk add decision "<sign-off>" --owner user --link S-<n> --note "<the answer>" --desc "<for a human>" --then "<what follows>" --because "<the user's words>"`
   (what follows: the tasks for what stays open, else `nothing:<why>`; core 5.3).
8. `rk stage-close S-<n> --sign-off D-<m>` (lead), the last ledger step. It refuses on open
   or staged tasks and on a missing ref or stage folder (`rk doctor --stage`
   also checks the ledger against HEAD) and prints the soft findings; fix
   what it names, rerun. It also lists events that read like a rule or that a later
   entry names: one that still binds becomes a decision once the user agrees
   (`rk set E-<n> --type decision --owner <who decided>`, with a desc, `--then` and
   `--because`, core 5.3). The stage's `LEDGER.md` and the other views are
   generated from the ledger at close: never edit them; a correction is a new
   entry in the current stage. Why: a hand-kept copy drifts from the ledger.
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
