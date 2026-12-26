# Waste, don't delete

Never delete files in a repo. Move them to the waste dir with the helper (`pm/waste/` if the repo has a `pm/` folder, else `WASTE/`); the user reviews and empties it.

**Who runs it: only the lead (main session; under `Git policy: integrator commits` each session's lead, for its own team).** Teammates and subagents never run the helper and never delete: their permission prompts do not reach the owner. A teammate lists each file in its report as one line at column 0 (no bullet, indent or backticks): `TO-WASTE: <repo-relative path> -- <reason>`, and adds `TO-WASTE: <n>` to its message to the lead when n > 0. The lead collects the items with `grep -h '^TO-WASTE: ' <this wave's report files>` (never `*.md`: the briefs beside them hold such a line too) and runs the helper once for all of them, with the user's yes: at the tool's own prompt, or asked for first where there is none.

The helper ships with rk; this is its installed path:

```bash
bash {{PATH:waste.sh}} <who> "<reason>" <path> [<path> ...]
```

- The repo root is the git toplevel of each path itself, not of the cwd: call it from any cwd with absolute paths. Without git it is the nearest parent folder that holds `pm/ledger.jsonl` (also with weekly files in `pm/ledger/`: this one file marks the repo; never the home folder). A path with neither is refused (non-zero exit).
- Each path lands at `<waste dir>/<UTC stamp>/<original relative path>`; nothing is overwritten.
- One row per path is appended to `<waste dir>/LEDGER.md`: `| when | who | from | to | reason |`.
- Refuses (non-zero exit): missing paths and paths outside the repo or already in the waste dir; the repo, `pm/` and waste roots and the ledger; `.git`, `.claude`, `.gitignore`, `.env*` and folders holding them; a folder it cannot read in full; symlinks; rk's own package dir (the user's way out: `git clean` / `git restore`); a waste dir git does not ignore (`rk sync --write` fixes it).
- A teammate never runs it: the delete guard (`rk caps`) refuses a teammate's run where the tool enforces it; where the guard is advisory the rule holds the same.
- Restore: `mv <waste dir>/<stamp>/<rel> <rel>` and note it under the ledger table.
- `<who>`: the requesting teammate's name (or `lead`, `user`). `<reason>`: one short line. Neither may contain `|`.

Rules (core AGENTS.md section 7 points here for the detail):
- A legacy `WASTE/` (appendix `Legacy waste:`) stays as is; new waste goes to `pm/waste/`.
- A file a ledger entry refs: after the move, `rk reref <path> <waste path>` or `rk set ID --ref-drop <path>` (else a HARD finding at stage close).
- No `rm`, `rmdir`, `git rm`, `git clean`, `rm -rf`, `rimraf`, `find -delete`, `rsync --delete`, or overwriting a file to "clear" it. Use this helper.
- Files outside any repo (session scratchpad, /tmp): leave them; do not delete.
- To replace a file (e.g. a newer PDF version): waste the old one first, then write the new one.

Repo setup (once per repo):
- `.gitignore`: `rk init` ignores `pm/waste/` for you. Legacy repos without `pm/`: `WASTE/*` and `!WASTE/LEDGER.md` (ledger tracked, contents not).
- If the repo uses asciify, the ledger is ASCII as long as paths/reasons are.
<!-- rk:for claude-code -->
- Permission: the plugin's PreToolUse hook (`rk hook pre-tool`) denies a subagent's or pane teammate's run of `waste.sh` (a line that only reads it, such as `grep`, passes) and the delete forms in any shell line (rm, rmdir, unlink, rimraf, git rm / clean, find -delete, rsync --delete, Python / node / perl removes, also behind npx, uv run and the like). It asks before git worktree remove, git branch -d, git reset --hard, git stash drop, a git checkout, git restore or git switch that would overwrite uncommitted changes, rk teardown --run, and rk migrate (it has no way back); an ask is a deny for a teammate. It misses `git checkout "$f"` (write `git checkout -- "$f"`), a checkout inside `bash -c` or after a `cd` it cannot follow, and overwrites (>, cp, mv). It never approves a command: the owner approves the lead's helper call. Without rk the plugin's launcher refuses every edit and every shell command but a plain read and the rk install line. Do not rephrase a delete to get around the block.
<!-- /rk:for -->
<!-- rk:for codex -->
- Permission: the plugin's pre-tool hook (`rk hook pre-tool`) denies rm, rmdir, unlink, git rm / clean and the other delete forms in a shell line, an apply_patch that deletes a file, and a teammate's run of `waste.sh` (a line whose every command only reads it, such as `grep`, passes). It never approves a command, and it cannot ask: the lead asks the user first (numbered options), then runs the helper. Without rk the plugin's launcher refuses every edit and every shell command but a plain read and the rk install line. Do not rephrase a delete to get around the block.
<!-- /rk:for -->
<!-- rk:for opencode -->
- Permission: the plugin's pre-tool hook (`rk hook pre-tool`) denies rm, rmdir, unlink, git rm / clean and the other delete forms in a shell line, a patch that deletes a file, and a teammate's run of `waste.sh` (a line whose every command only reads it, such as `grep`, passes). It never approves a command. The lead's run of `waste.sh` is an approval prompt: the user's yes is the approval, and the prompt shows the command, not rk's reason. Rejected, or when no prompt is possible (`opencode run`), the user runs the line in their own terminal. Under `--auto` opencode approves every prompt unasked and no hook can tell, so never use `--auto` in a ledger repo. Without rk the plugin's launcher refuses every edit and every shell command but a plain read and the rk install line. Do not rephrase a delete to get around the block.
<!-- /rk:for -->
<!-- rk:for vibe -->
- Permission: the plugin's pre-tool hook (`rk hook pre-tool`) denies rm, rmdir, unlink, git rm / clean and the other delete forms in a shell line, and a teammate's run of `waste.sh` (a line whose every command only reads it, such as `grep`, passes). It never approves a command, and a Vibe hook cannot ask: the lead asks the user first (via {{ASK}}), then runs the helper, and the hook gives that call no decision. Under `--auto-approve` Vibe's own prompt is off, so that question is the user's only say: never skip it. Without rk the plugin's launcher refuses every edit and every shell command but a plain read and the rk install line. Do not rephrase a delete to get around the block.
<!-- /rk:for -->
