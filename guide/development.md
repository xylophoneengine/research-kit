# Development

[Back to the README](../README.md)

## Layout

- `src/research_kit/`: the `rk` package: the core modules and their tests
  (`scripts/`, with the hooks' rules behind `rk hook <event>`), the `AGENTS.md`,
  kind and task-brief templates (`template/`), the long texts that `rk guide
  <topic>` prints (`guides/`), the capability files for each harness
  (`adapters/`: `claude-code.json`, `codex.json`, `opencode.json`, `vibe.json`, `none.json`), the tools shipped with rk
  (`tools/`: `waste.sh` and the Zotero preflight), the viewer (`ui/`, built bundle
  in `ui/dist/`), `VERSION`, and the scenario runner (`scenarios/`, not shipped).
- `adapters/plugin/`: the plugin for all four tools. It holds all three manifests
  (`.claude-plugin/plugin.json`, `.codex-plugin/plugin.json` and the root
  `plugin.json`, which Mistral Vibe reads and which also points Codex at its hooks
  file), the hook launcher `hooks/rk-hook.sh`
  (every hook runs it) with `hooks/hooks.json` (Claude Code),
  `hooks/codex-hooks.json` (Codex) and `ai.mistral.vibe/hooks.toml` (Vibe), each
  setting `RK_HARNESS` for its tool (opencode loads `opencode/research-kit.js`), short
  skills that point at `rk guide <topic>` (Zotero and the commands included), agents,
  and the hook tests. It holds no copy of the core; it calls `rk`. The root
  `.claude-plugin/marketplace.json` and `.agents/plugins/marketplace.json` point
  the two marketplaces at this folder.

Try a local change without installing: Claude Code
`claude --plugin-dir adapters/plugin`; Codex `codex plugin marketplace add <path
of the clone>`, then `codex plugin add research-kit@research-kit`. opencode and
Mistral Vibe link to a clone anyway: point the link at yours ([install](install.md)).
The viewer needs only Python to run; npm is needed only to rebuild it from
`src/research_kit/ui/`.

## A dev rk under Codex, opencode and Vibe

Codex and opencode run the hooks away from your shell, so a dev `rk` that is only
first on your shell's PATH is not the one that runs.

- Codex builds PATH for its hooks and for the model's shell calls from your
  login-shell snapshot: a PATH shim is ignored and the installed `rk` runs. Test a
  dev `rk` by installing the clone as your `rk` (`uv tool install --force /path/to/research-kit`,
  see [install](install.md)), then check the version the session start block shows.
- opencode runs the plugin in its background service, which has its own
  environment: put the dev `rk` on that service's PATH or name it in `RK_BIN`, and
  run `opencode service restart` after changing the plugin or that environment.
- Vibe runs the hooks with the environment of the terminal that started it: a dev
  `rk` first on that PATH, or named in `RK_BIN`, is the one the hooks run. The
  model's shell is a login shell, so a profile that puts `~/.local/bin` first gives
  it the installed `rk`, and a plain `rk` ignores `RK_BIN`: check `command -v rk`
  in the model's shell. A session keeps the plugin files it started with: start a
  new one after changing the plugin.

## Tests and the release gate

```
git config core.hooksPath scripts/githooks   # once per clone: pushes run the checks
bash scripts/release_check.sh                # the release gate by hand
bash scripts/test-release-check.sh           # tests for the gate
```

The gate stops at the first failure: plugin and `rk` versions differ or were
not bumped; a changed template without a new stamp; an `AGENTS.md` over 24 KiB as
`rk` writes it for any setup (git policy, mode, pm setting), without the lines `rk init`
adds to the appendix; a plugin file, README or guide page that names a core file by
path; a scan of what a push publishes for personal data (home paths, email
addresses, secrets); any test suite under `adapters/`, `scripts/` or
`src/`, or one outside them; `claude plugin validate`. To release, bump `src/research_kit/VERSION`
and all three manifests together: `adapters/plugin/.claude-plugin/plugin.json`,
`adapters/plugin/.codex-plugin/plugin.json` and `adapters/plugin/plugin.json`.

The docs name commands, never core module files: write `rk caps` or
`rk guide`, not the file behind it. Besides the test suites, the gate runs the
plain-shell proof: a scenario that runs a stage from open to stage-close with a
sign-off under `RK_HARNESS=none` in a temp repo and checks that `rk caps` shows
every guard as advisory; a scan that fails when a Claude Code tool name
appears in the template, the kind files or `rk guide <topic> --for none`; and the
size check above. The template itself may be over 24 KiB: it holds the rules of
every setup, a repo gets only its own.

Test suites run side by side, as many at a time as the machine has CPUs (at
most 6). `RK_GATE_JOBS=1` runs them one after another; a larger whole number
sets the count (not capped). `0` and a number with a leading zero are refused.
A failing suite shows its whole output and stops the others. When every suite
passed, the gate leaves a suite marker in `.git/rk-gate/` named by the tip's
tree, the tools that ran the suites and the gate script; a later run on the
same tree with the same tools (a release squash has `dev`'s tree) skips the
suites in one line. `RK_GATE_FULL=1` runs them anyway.

Between releases, run the gate on `dev` before you push it:
`bash scripts/release_check.sh --landing`. It runs every check except the
release-only version bump rule and writes no pass stamp, but it does write the
suite marker.

A push of `dev` also runs the suites on Windows, on GitHub: see
[testing on Windows](testing-windows.md).

A push to `main` or a tag runs the gate in the pre-push hook. A pass leaves a
pass stamp in `.git/rk-gate/` (shared by all worktrees, never committed). Its
name comes from the range's commits, `origin/main`, the annotated tags on those
commits, the denylist, the gate scripts and the paths and versions of the
system `bash` and `python3`. A later push of the same range reuses it: the hook
prints one line (which stamp, when written) instead of running the gate again.
The gate writes no stamp from a working tree with uncommitted changes or whose
tree is not the tip's, nor when it skipped a check. To have a push reuse a hand
run, make the release tag first, then run the gate over the exact range the
push sends, from a clean checkout of the tip, e.g. after `git fetch` and with
`main` checked out: `bash scripts/release_check.sh origin/main..main`. The
plain `bash scripts/release_check.sh` on `dev` covers another range and
another stamp. `RK_GATE_FULL=1 git push` forces the full run. The hook scans a
push for personal data once, also when the stamp is reused; for a new tag or a
first `main` a full gate run scans again.

To change a generic rule, edit the template, bump its stamp line and the
version, release, then run the `rk-sync` command in each repo.
