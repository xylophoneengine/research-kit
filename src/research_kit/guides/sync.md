# Sync: AGENTS.md and kind files against the templates, and changing a generic rule

A repo's `AGENTS.md` = the template's generic part (above `## Project appendix`) +
the repo's own appendix; `pm/kinds/<kind>.md` are copies of the template's kind
files. Sync replaces the generic parts; repo-specific rules live in the appendix.
The generic part holds only the rules for the repo's git policy, mode and pm
setting; line 2 (`rk:written-for git=... mode=... pm=...`) names the values it was
written for. If they no longer fit (the appendix or `pm/config.json` was edited by
hand), `rk doctor` and the session start say `AGENTS.md does not fit ...`, and sync
writes the rules for the present values.
`rk` = the installed command (not on PATH: the line the session start block
prints).

<!-- rk:for claude-code -->
Claude Code: `/rk-sync` runs this guide.
<!-- /rk:for -->

## sync (repo has `AGENTS.md`)

1. Run `rk sync <repo_dir>` (dry run). It prints the stamps, one combined diff for
   `AGENTS.md` and every `pm/kinds/<kind>.md` listed in the kinds block, and
   a DROPPED list: repo lines the template lacks (rules the template has for
   another setup are never listed). `up to date` = done. A `note:` line about
   `Git policy:` or `Mode:` = the appendix line is missing or rk does not know its
   value, so the rules of every value are written (`all` in line 2): correct the
   line with the user, then rerun. Until `Git policy:` is corrected, `user commits` holds. `sync <repo_dir> --git user|orchestrator|integrator [--write]` switches the git policy, line and rules. `sync <repo_dir> --pm local|tracked [--write]` switches the repo: `local` writes `pm/config.json` and the exclude block, no `.gitignore` or `.gitattributes`; it is refused (exit 1, nothing written) while `pm/` has files in git, which the user untracks first. A repo that already excludes `/pm/`, `/AGENTS.md`, `/CLAUDE.md` and `/**/_dry/` by hand gets a second copy of them in the block; the hand lines can then go.
   A repo with the legacy (pre-research-kit) stamp is migrated: `AGENTS.md` is
   rewritten, `pm/` (folders, skeleton files, among them an empty
   `pm/ledger.jsonl`), `pm/kinds/paper.md` and the
   `.gitignore` block are added, old stage and waste paths are recorded in the
   appendix as `Legacy stages:` / `Legacy waste:`; no existing file is moved.
2. Sort each DROPPED line:
   - old template text (template changed since) -> drop;
   - repo-specific (names the project id, repo paths, dated user decisions) ->
     move it into the repo's appendix by editing the file, keep its wording; for
     a kind file, into the appendix too, never into the copy;
   - generic improvement the repo found -> back-port to the template in a
     clone of the kit's repo (below), then sync again;
   - unclear -> ask the user via {{ASK}}, one option per line.
3. Rerun the dry run until DROPPED holds only text to drop. Show the user the
   diff summary, then run `sync <repo_dir> --write --accept-drop` (add `--git` or `--pm` as step 1 used it). Without
   `--accept-drop`, `--write` exits 2 while drops exist.
<!-- rk:for claude-code -->
4. `sync` also refreshes the marked `## Compact Instructions` block in
   `CLAUDE.md` (diff shown in the dry run, written only with `--write`; text
   outside the markers is never touched, never counts as DROPPED). When it
   migrates a legacy repo, it also rewrites a `paper/README.md` pointer in
   `CLAUDE.md` to `pm/README.md` (named in the dry run; nothing else in the
   file changes).
5. If `~/.claude/CLAUDE.md` already holds the `research-kit:global` block, show
   the `global-rules` dry-run diff; run it with `--write` only with consent.
6. Tell the user: AGENTS.md loads at session start, so running teammates and
   this session keep the old rules; start a new session.
<!-- /rk:for -->
<!-- rk:for codex none opencode vibe -->
4. Tell the user: AGENTS.md loads at session start, so running teammates and
   this session keep the old rules; start a new session.
<!-- /rk:for -->

Sync between stages, not inside one: a rule change mid-stage changes what
produced the stage's deliverables.

## Changing a generic rule

Edit `src/research_kit/template/AGENTS.md` or `src/research_kit/template/kinds/<kind>.md`
in a clone of the kit's repo (never an installed copy: an update
overwrites it). Bump the version stamp on line 1 of the changed template and the
version (installed users stay on the old version until it changes), push, let
users update `rk` (`uv tool upgrade research-kit`) and then the agent tool's
plugin, then sync each repo. Never fix a generic rule only in one repo copy: the
next sync removes it.

A rule of the template `AGENTS.md` for some setups only stands between the lines
`<!-- rk:when <names> -->` and `<!-- /rk:when -->`, each alone on its line, never nested.
Names: `user`, `orchestrator`, `integrator`; `full`, `light`; `tracked`, `local`. Names of
one group mean "or", groups mean "and" (`orchestrator integrator tracked`). Begin a git
policy rule with the policy's name (`user commits`: ...): where the policy is unknown,
the parts of all of them are written. Every written setup must stay within 24 KiB,
without the lines `rk init` adds to the appendix (the release gate checks it).
<!-- rk:for claude-code -->
Claude Code plugin update: `/plugin` -> update, after `rk` (the plugin's hooks need
the newer rk).
<!-- /rk:for -->
<!-- rk:for codex -->
Codex plugin update: after `rk` (the plugin's hooks need the newer rk); `/hooks`
shows whether the hooks are still trusted.
<!-- /rk:for -->
<!-- rk:for opencode -->
opencode plugin update: after `rk` (the plugin's hooks need the newer rk), pull the
kit's repo, which the symlink of the plugin file points into, then `opencode service restart`.
<!-- /rk:for -->
<!-- rk:for vibe -->
Vibe plugin update: after `rk` (the plugin's hooks need the newer rk), pull the
kit's repo, which the link `~/.vibe/plugins/research-kit` points into. A session
keeps the plugin files it started with: the user starts a new session.
<!-- /rk:for -->

## Common mistakes

| Mistake | Fix |
|---|---|
| `--accept-drop` before sorting DROPPED | repo decisions vanish; sort first |
| Editing the generic part or a `pm/kinds/` file in a repo | edit the template, then sync |
| Repo without `## Project appendix` heading | script exits; add the heading above the repo's project section, rerun |
