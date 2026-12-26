# Migrate: one file per week

**What changes.** The ledger, one file `pm/ledger.jsonl` that only grows, becomes one text file per week, as
`pm/ledger/2026/12-W52-ledger.jsonl`. Every entry gets an id that never changes. `pm/ledger.jsonl` stays,
with one line that says where the ledger is. **Why:** daily commands stay fast as the ledger grows, and git
or a cloud folder handles small files that rarely change.

**Who.** One computer moves the ledger, the others only pull. Ask the user before you start. `rk` = the
installed command. Parts of `rk guide migrate` that the user wants come afterwards.

1. Every computer that uses this project gets the new rk first, and its plugin update:

   ```
   uv tool upgrade research-kit
   ```

2. Every computer syncs: it commits and pushes, or its cloud folder has finished. Then it closes its
   sessions and its viewer. On the computer that moves, only this session stays open; that computer then
   pulls.
3. `pm/` not in git: copy the ledger to **another disk**. Else the only copy of the old ledger lies on the same disk.

   ```
   cp pm/ledger.jsonl <folder on another disk>/
   ```

4. Move, in the project's folder:

   ```
   rk migrate
   ```

   It compares every line and every entry before it switches, and keeps the old file in `pm/backups/`.
   Broken off: run it again. It says what it did; show the user.
5. Bring the rule files up to date: follow `rk guide sync` (sort the DROPPED lines, then
   `rk sync --write --accept-drop`).

6. `pm/` in git: commit, together with each file that step 5 named. Under `user commits` the user does it.
   The guard refuses a commit that would hold only the ledger: then the user runs it.

   ```
   git add -A ":/pm/ledger*" ":/.gitattributes" ":/.gitignore"
   rk commit none --title "The ledger has one file per week"
   ```

7. Push, or let the cloud folder finish. Now the other computers pull. Entries that one of them had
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

**An older rk** stops at the new form and changes nothing. It says that line 1 `was written by kit ...,
newer than this rk`: do step 1 on that computer.
