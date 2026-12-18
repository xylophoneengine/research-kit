# Waste, don't delete

Never delete files in a repo. Move them to the waste dir with the helper (`pm/waste/` if the repo has a `pm/` folder, else `WASTE/`); the user reviews and empties it.

**Who runs it: only the lead (main session; under `Git policy: integrator commits` each session's lead, for its own team).** Teammates and subagents never run the helper and never delete: their permission prompts do not reach the owner. A teammate lists each file in its report as one line at column 0 (no bullet, indent or backticks): `TO-WASTE: <repo-relative path> -- <reason>`, and adds `TO-WASTE: <n>` to its message to the lead when n > 0. The lead collects the items with `grep -h '^TO-WASTE: ' <reports>/*.md` and runs the helper once for all of them (the user approves that one call).

The helper ships with rk; this is its installed path:

```bash
bash {{PATH:waste.sh}} <who> "<reason>" <path> [<path> ...]
```

- The repo root is the git toplevel of each path itself, not of the cwd: call it from any cwd with absolute paths. A path outside any git repo is refused (non-zero exit).
- Each path lands at `<waste dir>/<UTC stamp>/<original relative path>`; nothing is overwritten.
- One row per path is appended to `<waste dir>/LEDGER.md`: `| when | who | from | to | reason |`.
- Refuses (non-zero exit):
  - paths outside the repo root, paths already in the waste dir, missing paths;
  - the repo root, a nested repo root, `pm/` itself, the waste dirs and the ledger;
  - names (case-insensitive) `.git`, `.claude`, `.claude-plugin`, any `.gitignore`, `.env` and `.env.*` (except `.env.example`, `.env.sample`, `.env.template`), as the path or any parent of it; `.envrc` and `.environment.yml` are allowed;
  - a directory that holds any of those names anywhere inside (so nested repos are refused);
  - a waste dir that git does not ignore (run `rk sync --write`, or add `pm/waste/` to `.gitignore`; legacy `WASTE/*` plus `!WASTE/LEDGER.md` also passes);
  - a symlinked `pm`, `pm/waste`, `WASTE` or ledger, and symlinks in the destination;
  - the package dir of the `waste.sh` that runs (`research_kit/`, the folder above its `tools/`: rk's code with the guard rules, the templates, the guides and the helper itself), everything inside it, or a directory holding it. The check is strict on purpose and stays: a file or folder there is never moved by this helper. The way out is the user's, not an agent's: `git clean` for an untracked file, `git restore` for a tracked one, run by the user. A copy of the same files in another checkout or worktree (e.g. `<worktree>/src/research_kit/` while the helper runs from the installed rk) is NOT protected and gets moved, so never pass such paths by accident;
  - control characters in who, reason or path (a `|` in a path is escaped in the ledger; `|` in who or reason is refused).
  `GIT_*` environment variables are ignored.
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
- Permission: the plugin's PreToolUse hook (`hooks/rk-hook.sh pre-tool`, which runs `rk hook pre-tool`) denies running `waste.sh` when the call comes from a subagent or a pane teammate (a line whose every command only reads it, such as `grep`, `rg` or `bash -n`, passes). It denies rm, rmdir, unlink, srm and rimraf (also through npx / bunx / pnpx, npm / pnpm / yarn / bun exec|dlx|x, yarn / pnpm / bun rimraf and yarn / pnpm / bun run rimraf), git rm / clean / worktree prune, git worktree remove --force, git branch -D, find -delete, rsync --delete* / --del / --remove-source-files / --remove-sent-files, Python rmtree / os.remove / os.unlink / os.rmdir, node (also bun -e, yarn node) code with rm / rmdir / unlink(Sync)( and perl code with unlink / rmdir / rmtree / remove_tree, reads the line of npx -c, npm exec -c|--call, pnpm exec|dlx -c|--shell-mode, bun exec, env -S|--split-string, flock -c|--command and script -c|--command as a shell line and npm / pnpm / yarn exec <cmd> and uv run / uv tool run / uvx <cmd> as <cmd>, asks before git worktree remove, git branch -d, git reset --hard, git stash drop / clear, a git checkout, git restore or git switch that would overwrite uncommitted changes (git checkout <path> or -f, git restore with paths, git switch -f or --discard-changes) and rk teardown --run, and does not catch `git checkout "$f"` (write `git checkout -- "$f"`), `git checkout <file>` inside `bash -c` or after a `cd` it cannot follow, git reset --merge, shred -u, git update-ref -d, bash <(...), Python from-imports, node / perl code in a script file, on stdin or under a computed or aliased name, or commands that overwrite (>, cp, mv). An ask is a deny for a teammate. The hook never approves a command (a teammate's line it proves read-only or temp-only gets no decision, the normal permission check; every other teammate line is denied), so the helper is never auto-allowed: the owner approves the lead's call. Without rk the plugin's launcher refuses every edit and every shell command but a plain read and the rk install line. Do not rephrase a delete to get around the block.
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
