---
name: waste
description: Lead (main session) only. Use instead of rm/rmdir/git rm whenever a file or folder inside a repo should be deleted, cleaned up, replaced, or discarded (stale outputs, superseded PDFs, failed runs, scratch files in the repo). Moves it to <repo>/pm/waste/ (<repo>/WASTE/ when the repo has no pm/) with a ledger row; the user empties it by hand.
---

# Waste, don't delete

Never delete files in a repo. Move them to the waste dir with the helper (`pm/waste/` if the repo has a `pm/` folder, else `WASTE/`); the user reviews and empties it.

**Who runs it: only the lead (main session; under `Git policy: integrator commits` each session's lead, for its own team).** Teammates and subagents never run the helper and never delete: their permission prompts do not reach the owner. A teammate lists each file in its report as one line at column 0 (no bullet, indent or backticks): `TO-WASTE: <repo-relative path> -- <reason>`, and adds `TO-WASTE: <n>` to its message to the lead when n > 0. The lead collects the items with `grep -h '^TO-WASTE: ' <reports>/*.md` and runs the helper once for all of them (the user approves that one call).

```bash
${CLAUDE_PLUGIN_ROOT}/skills/waste/waste.sh <who> "<reason>" <path> [<path> ...]
```

- The repo root is the git toplevel of each path itself, not of the cwd: call it from any cwd with absolute paths. A path outside any git repo is refused (non-zero exit).
- Each path lands at `<waste dir>/<UTC stamp>/<original relative path>`; nothing is overwritten.
- One row per path is appended to `<waste dir>/LEDGER.md`: `| when | who | from | to | reason |`.
- Refuses (non-zero exit):
  - paths outside the repo root, paths already in the waste dir, missing paths;
  - the repo root, a nested repo root, `pm/` itself, the waste dirs and the ledger;
  - names (case-insensitive) `.git`, `.claude`, `.claude-plugin`, any `.gitignore`, `.env` and `.env.*` (except `.env.example`, `.env.sample`, `.env.template`), as the path or any parent of it; `.envrc` and `.environment.yml` are allowed;
  - a directory that holds any of those names anywhere inside (so nested repos are refused);
  - a waste dir that git does not ignore (run `rk-init` or `rk-sync --write`, or add `pm/waste/` to `.gitignore`; legacy `WASTE/*` plus `!WASTE/LEDGER.md` also passes);
  - a symlinked `pm`, `pm/waste`, `WASTE` or ledger, and symlinks in the destination;
  - the plugin dir of the `waste.sh` that runs (its own path, two levels above `skills/waste/`, i.e. `${CLAUDE_PLUGIN_ROOT}`), everything inside it, or a directory holding it. The check is strict on purpose and stays: a file or folder there is never moved by this helper. The way out is the user's, not an agent's: `git clean` for an untracked file, `git restore` for a tracked one, run by the user. A copy of the same files in another checkout or worktree (e.g. `<worktree>/adapters/claude-code/` while the helper runs from the main checkout) is NOT protected and gets moved, so never pass such paths by accident;
  - control characters in who, reason or path (a `|` in a path is escaped in the ledger; `|` in who or reason is refused);
  - any call from a subagent or teammate: the PreToolUse guard denies running `waste.sh` when the call comes from a subagent or a pane teammate (the `_teammate` rule of `rk hook pre-tool`; a line whose every command only reads it, such as `grep`, `rg` or `bash -n`, passes). Only the lead's call goes through (with the owner's approval).
  `GIT_*` environment variables are ignored.
- Restore: `mv <waste dir>/<stamp>/<rel> <rel>` and note it under the ledger table.
- `<who>`: the requesting teammate's name (or `lead`, `user`). `<reason>`: one short line. Neither may contain `|`.

Rules (core AGENTS.md section 7 points here for the detail):
- A legacy `WASTE/` (appendix `Legacy waste:`) stays as is; new waste goes to `pm/waste/`.
- A file a ledger entry refs: after the move, `rk reref <path> <waste path>` or `rk set ID --ref-drop <path>` (else a HARD finding at stage close).
- No `rm`, `rmdir`, `git rm`, `git clean`, `rm -rf`, `rimraf`, `find -delete`, `rsync --delete`, or overwriting a file to "clear" it. Use this helper.
- Files outside any repo (session scratchpad, /tmp): leave them; do not delete.
- To replace a file (e.g. a newer PDF version): waste the old one first, then write the new one.

Repo setup (once per repo):
- `.gitignore`: `rk-init` ignores `pm/waste/` for you. Legacy repos without `pm/`: `WASTE/*` and `!WASTE/LEDGER.md` (ledger tracked, contents not).
- If the repo uses asciify, the ledger is ASCII as long as paths/reasons are.
- Permission: the plugin's PreToolUse hook (`hooks/rk-hook.sh pre-tool`, which runs `rk hook pre-tool`): The hook denies rm, rmdir, unlink, srm and rimraf (also through npx / bunx / pnpx, npm / pnpm / yarn / bun exec|dlx|x, yarn / pnpm / bun rimraf and yarn / pnpm / bun run rimraf), git rm / clean / worktree prune, git worktree remove --force, git branch -D, find -delete, rsync --delete* / --del / --remove-source-files / --remove-sent-files, Python rmtree / os.remove / os.unlink / os.rmdir, node (also bun -e, yarn node) code with rm / rmdir / unlink(Sync)( and perl code with unlink / rmdir / rmtree / remove_tree, reads the line of npx -c, npm exec -c|--call, pnpm exec|dlx -c|--shell-mode, bun exec, env -S|--split-string, flock -c|--command and script -c|--command as a shell line and npm / pnpm / yarn exec <cmd> and uv run / uv tool run / uvx <cmd> as <cmd>, asks before git worktree remove, git branch -d, git reset --hard, git stash drop / clear and rk teardown --run, and does not catch git checkout -- <path> / -f, git restore, git switch --discard-changes, git reset --merge, shred -u, git update-ref -d, bash <(...), Python from-imports, node / perl code in a script file, on stdin or under a computed or aliased name, or commands that overwrite (>, cp, mv). An ask is a deny for a teammate. The hook never approves a command (a teammate's line it proves read-only or temp-only gets no decision, the normal permission check; every other teammate line is denied), so the helper is never auto-allowed: the owner approves the lead's call. Do not rephrase a delete to get around the block.
