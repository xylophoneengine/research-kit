# Close: the stage close checklist (user says "close stage")

<!-- rk:for claude-code -->
Claude Code: `/rk-close` runs this guide.
<!-- /rk:for -->

Full mode only (light has no stage entries: say so and stop). `rk` = the
installed command (not on PATH: the line the session start block prints).

1. Name the stage being closed: the open stages are
   `rk list --type stage`; its folder is `pm/stages/NN-<kind>-<topic>/`.
   The stage this session claims (`running <sid8>` in the list; the session start
   block names it); none or another one: ask which. A legacy stage path from the
   appendix is read-only: do not close it.
2. First check the stage's **Done when** condition mechanically; if it does
   not hold, stop and tell the user what is missing. (Sign-off is not part of
   it: it is step 7 of the checklist.)
3. Run the checklist below (moved here from core AGENTS.md 3.4) exactly in
   its order. A `stage-close` refusal prints what is missing: fix it and
   rerun. Do not work from memory or a copy: this checklist is the single
   source.
4. One todo per step, with the owner the checklist names. Lead steps: the lead
   does them. Teammate steps: brief a named teammate when a team runs;
   one-on-one (the default, core section 1) the lead does them too.
5. Confirm each step's output exists before the next step. The archive and its
   README file index come before the sign-off question, so the user sees the
   finished record; the sign-off and `stage-close` events are not in the
   archive. After closing, the stage folder is frozen; a stage closed too
   early: `rk reopen S-<n> --note "<why>"`, then the checklist again with a
   new sign-off.
6. End by telling the user what is left for them: an optional export of the
   session into the stage's chat folder (it holds the tail the archive lacks),
   committing (local-only repo: nothing under pm/ is committed), and the KEEP rows
   of step 9.

## Stage close checklist

The steps below are the ones other texts cite by number ("step 5 of the stage
close checklist"). Each step names its owner. Ledger events cannot be in the
archive, so the two that end the stage (sign-off, `stage-close`) come after
it, and the main transcript is copied last. Why: a step that needs the stage
open (the archive task) must run before `stage-close`; sign-off needs the
finished record in front of the user.

1. Done when check run, output tail pasted into the stage README (the lead
   may run it itself, or a teammate runs it and the lead reads the tail).
   Not met -> the stage stays open, or the user accepts the gap, logged as a
   user decision linking the stage (AGENTS.md 5.3).
2. Every task of the stage done, dropped, shelved, re-staged or deferred:
   `rk list --stage S-<n>` shows no open or staged task (lead; land the
   stage's staged tasks by id once their branch is on the base branch,
   `rk land T-<n>...`; `--stage S-<n>` lands every staged entry of the
   stage); shelved tasks (`--all`) are named to the user at sign-off, they do
   not block the close. A task closed on a report or review carries it as `--ref`.
3. `pm/README.md`: every quotable number the stage produced or refuted gets a
   row in "Load-bearing numbers"; update "Do not quote / known traps" and the
   appendix lines this stage made stale (stage sequence state, current
   scripts and checkers, gaps now closed) (lead).
4. Executed handoffs: a junior (one-on-one: the lead) moves the file to
   `pm/handoffs/done/`, then `rk reref pm/handoffs/open/HANDOFF_<topic>.md
   pm/handoffs/done/HANDOFF_<topic>.md`, then `rk close H-<n> --note
   "<outcome>" --desc T` (lead). A moved file with its old ref is a HARD
   finding at step 8.
5. Kind-specific freeze steps named in the kind file (owner as named there).
6. Chat archive into the stage's `chat/` (lead, copy only, never a digest in
   `notes/`). Open its task first, while the stage is open:
   `rk add task "chat archive" --owner lead --stage S-<n> --note "<what is copied>" --desc "<for a human>"`;
   close it when done.
   - `rk stage-sessions S-<n>` lists every session of the stage (its claims and
     the writers of its and its entries' events), each with its teammates and
     the transcript each one recorded when it started: path, exists, size. Copy
     every listed transcript; nothing is searched for elsewhere. A "no record" row (a session
     from before the records), a missing file or a teammate with no transcript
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
   again. Only after the user answered: `rk add decision "<sign-off>" --owner user --link S-<n> --note "<the answer>" --desc "<for a human>"`.
8. `rk stage-close S-<n> --sign-off D-<m>` (lead), the last ledger step. It refuses on open
   or staged tasks and on a missing ref or stage folder (`rk doctor --stage`
   also checks the ledger against HEAD) and prints the soft findings; fix
   what it names, rerun. Stage table, open list, task view and the stage's
   `LEDGER.md` are generated from the ledger; nothing to rewrite by hand, and
   a hand-edited `LEDGER.md` is wrong by definition (a correction is a new
   ledger event in the current stage). It shows what was known at close and
   is not rewritten by a later `set`. Why: a hand-kept copy drifts from the ledger.
9. Worktrees and branches (lead): `rk teardown --stage S-<n>` prints the plan
   (add `--base <branch>` when the stage landed on another branch than
   `pm/config.json` `base`); then the same line with `--run` as the plan's
   last line says ("the user is asked once": that prompt is the yes, no {{ASK}}
   before it), only once no live teammate works in a worktree it lists. KEEP rows
   stay; name them to the user. It writes no ledger event, so it runs after
   step 8. Why: a finished task's worktree and branch are not left behind, and
   nothing unmerged or unclean is removed.
<!-- rk:for vibe -->
   Vibe cannot ask: the user runs the plan's `--run` line in their own terminal; a
   teammate never runs it.
<!-- /rk:for -->

Edits made after a critic's YES go into the close note of their task
(`rk guide team`, step 6).
