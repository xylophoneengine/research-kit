# Migrate: one file per week

**What changes.** The ledger, one file `pm/ledger.jsonl` that only grows, becomes one text file per week, as
`pm/ledger/2026/12-W52-ledger.jsonl`. Every entry gets an id that never changes. `pm/ledger.jsonl` stays,
with one line that says where the ledger is. **Why:** daily commands stay fast as the ledger grows, and git
or a cloud folder handles small files that rarely change.

**Who.** The user decides when a project moves: **rk has no way back**. Ask before you start, for each
project anew. One computer moves the ledger, the others only pull. `rk` = the installed command. Parts of
`rk guide migrate` that the user wants come afterwards.

1. **All computers in step.** Ask the user which computers use this project. Each of them:
   - gets the new rk (0.3.10 or later) and its plugin update:

     ```
     uv tool upgrade research-kit
     ```

   - syncs: it commits and pushes, or its cloud folder has finished;
   - closes its sessions and its viewer, and writes nothing until step 6.

   Why: what a computer still writes in the old form after the move can take away links, files and notes
   that the moved one wrote since then.
2. On the computer that moves, only this session stays open. It pulls: now it has the state of all.
3. If `pm/` is in git, `git tag before-weekly-files` marks the state from before. Going back to it loses
   every entry made since. If `pm/` is not in git, copy the ledger to **another disk**. Else the only copy of
   the old ledger lies on the same disk.

   ```
   cp pm/ledger.jsonl <folder on another disk>/
   ```

4. Move, in the project's folder:

   ```
   rk migrate
   ```

   rk's guard asks the user first. Where it refuses instead, the user runs the line in their own
   terminal. A helper never runs it. The move compares every line and every entry before it switches,
   and keeps the old file in `pm/backups/`. Broken off: run it again. It says what it did; show the user.

   **If the move is made on a branch of its own**, nobody logs on the main branch until the merge, because
   the merge can leave such entries out. If one was logged all the same, commit it before the merge, never
   take one side of `pm/ledger.jsonl`, and run `rk list` after the merge. If an entry is still missing, write
   the old file with `git show <commit>:pm/ledger.jsonl > <temp file>`. `<commit>` is the last one on the main
   branch before the merge. Then `rk migrate --from <temp file>` takes in what is missing.
5. Bring the rule files up to date: follow `rk guide sync` (sort the DROPPED lines, then
   `rk sync --write --accept-drop`). Then, with `pm/` in git, commit, together with each file that the sync
   named. Under `user commits` the user does it. The guard refuses a commit that would hold only the ledger:
   then the user runs it.

   ```
   git add -A ":/pm/ledger*" ":/.gitattributes" ":/.gitignore"
   rk commit none --title "The ledger has one file per week"
   ```

6. Push, or let the cloud folder finish. Now the other computers pull. Entries that one of them had
   committed and not pushed are taken over by its next rk command, which says so. Where search by meaning is
   on, each of them runs:

   ```
   rk index --embed
   ```

   - git refuses the pull because of local changes in `pm/ledger.jsonl`: `git pull --autostash`.
   - The pull stops with a conflict in `pm/ledger.jsonl`: run `rk list` once, which takes over the lines,
     then finish the merge with `git add "pm/ledger*"` and `git commit`.
   - The pull stops with a conflict in a file in `pm/ledger/`: every line of both sides counts. The user
     deletes only the lines with git's marks in an editor (`rk doctor` names them), then finishes the merge
     in the same way.

**When rk stops** and names `pm/ledger.jsonl` or `pm/ledger/`, nothing is lost: do what its message says.

**After the move rk says again that the ledger is of an older rk?** Most likely an old commit or branch is
checked out. Do not move it: go back to your branch.

**An older rk** stops at the new form and changes nothing. It says that line 1 `was written by kit ...,
newer than this rk`: do step 1 on that computer.
