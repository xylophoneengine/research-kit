# Setup: init, first session, add-kind, upgrade, optional skills

Canonical generic rules live in the template of the installed `rk`
(`src/research_kit/template/` in the kit's repo): `AGENTS.md` (core) and
`kinds/<kind>.md`. A repo's `AGENTS.md` = template generic part (above
`## Project appendix`) + the repo's own appendix. The kind files are copied to
`pm/kinds/<kind>.md` and announced by the managed `<!-- rk:kinds -->` block in
the appendix. Generic parts are replaced on every sync (`rk guide sync`);
repo-specific rules live in the appendix.

Kinds: `paper`, `software`, `reverse-eng`, `experiment`, `thesis`.

Command (every mode below): `rk <mode> <repo_dir> ...`, where `rk` is the
installed research-kit command; when it is not on PATH, the session start
block prints the line to call it with.

<!-- rk:for claude-code -->
Claude Code: `/rk-init`, `/rk-add-kind` and `/rk-upgrade` run the modes below;
`/rk` shows a menu of them.
<!-- /rk:for -->
<!-- rk:for codex -->
Codex: the user installs the plugin once, in their own terminal (give the lines
in their own message): `codex plugin marketplace add <repo URL or path of
research-kit>`, then `codex plugin add research-kit@research-kit`. The hooks work
only after the user trusts them once in the Codex TUI with `/hooks`. A session
whose start shows no research-kit block has untrusted hooks: ask the user to run
`/hooks` and trust them. You never do this for them.
<!-- /rk:for -->
<!-- rk:for opencode -->
opencode: the user installs the plugin and the skills once, in their own terminal
(give the lines in their own message), from a local clone of research-kit: run
`mkdir -p ~/.config/opencode/plugins`, then
`ln -s <absolute path of the clone>/adapters/plugin/opencode/research-kit.js ~/.config/opencode/plugins/`,
and add to `~/.config/opencode/opencode.json` the top-level entry
`"skills": ["<absolute path of the clone>/adapters/plugin/skills"]`; then `opencode service restart`,
which also loads a changed plugin. You never install it for them.
rk must be found in two environments: the plugin's hooks run in opencode's
background service, with that service's environment; the shell tool runs with the
environment of the terminal that started opencode. The hooks look in `$RK_BIN`, on
PATH, then at `~/.local/bin/rk`. `opencode service set env <NAME> <value>` plus a
restart sets a variable for the service.
`opencode service set env OPENCODE_DISABLE_CLAUDE_CODE 1` and a restart keep
`~/.claude/CLAUDE.md` and `~/.claude/skills` out of opencode; set in the terminal
alone it has no effect. A session whose start shows no research-kit block has not loaded
the plugin: ask the user to check the symlink and restart opencode. rk's prompts (worktree
remove, branch -d, teardown --run, waste.sh) look like opencode's own and show
the command, not rk's reason. Never run `--auto` in a ledger repo: opencode then
approves every prompt unasked, and rk cannot tell such a session.
<!-- /rk:for -->
<!-- rk:for vibe -->
Vibe (3.2.3 or later): the user links the plugin folder once, in their own terminal
(give the lines in their own message), from a local clone of research-kit: run
`mkdir -p ~/.vibe/plugins`, then
`ln -sfn <absolute path of the clone>/adapters/plugin ~/.vibe/plugins/research-kit`
(a relative path makes a link that points nowhere, and Vibe reports no error).
Then they start a new session. In a repo with a ledger your own sign that the plugin
loaded is the session start block in your context, with the line `verbs (vibe): ...`;
the user sees the line `research-kit <version>: session start block loaded`, which
may show only once the first message is sent. No start block there: ask the user to
check the link and start a new session. Before `rk init` there is no ledger and no
start block: look for both in the first session after it. You never link it for them.
Trust the folder when Vibe asks (headless: `--trust`); without it Vibe does not read
`AGENTS.md`.
A session keeps the plugin files it started with: after an update, start a new one.
`rk` must be on PATH or at `~/.local/bin/rk`. Under `--auto-approve` Vibe's own
prompts are off; rk's refusals still hold. A Vibe hook cannot ask the user: a
refusal that needs the user's yes tells them to run the line in their own terminal.
<!-- /rk:for -->

## init (repo has no `AGENTS.md`)

1. Ask the user these questions via {{ASK}}:
   - kinds (several may be picked; the five ids above);
   - mode: `full` (stage folders, close checklist) or `light` (no stage
     folders; the ledger, logs, handoffs stay);
   - git policy: `user` (the user commits), `orchestrator` (the lead commits
     and merges) or `integrator` (several sessions share the repo, each commits
     in its own worktree; one named session fast-forwards the integration
     branch; it needs local-only pm/, so it implies yes to the local-only
     question below; then also ask, as plain text, that session's name for
     the appendix line `Integrator: <session name>`);
   - local only: "Keep pm/ and the rule files out of git (local only)?" no
     (recommended) / yes; yes gives `--pm local` in step 2;
<!-- rk:for claude-code -->
   - global note: "Add the research-kit team-roles note to your global
     `~/.claude/CLAUDE.md`?" yes (recommended) / no. Run `global-rules` (dry
     run) first; if it prints "up to date", drop this question and step 5;
<!-- /rk:for -->
   - search model: "Download a search model for meaning-based search? (~25 MB,
     CPU, local)" no (recommended) / yes. Run `rk semantic status` first (it
     works outside a repo): when its first line starts with the words
     `meaning-based search needs onnxruntime 1.32` (this machine cannot run it;
     the line names the cause), print that line to the user instead of asking
     and skip step 2a. Otherwise read its `runtime:` line: when it starts
     `meaning-based search needs onnxruntime, tokenizers and numpy` (rk was
     installed without the extra), ask the question with the addition that a
     reinstall with the extra (the `uv tool install` command on that line) comes
     first; otherwise ask once. Default no (opt-in).
<!-- rk:for claude-code -->
   In Claude Code these go in two AskUserQuestion calls (one call takes at most
   four questions): kinds (`multiSelect: true`), mode, git policy and local only
   in the first, then the global note and the search model.
<!-- /rk:for -->
2. Run `init <repo_dir> --kinds <k1,k2> --mode <full|light> --git <user|orchestrator|integrator> --pm <local|tracked>` (`tracked` unless the local-only answer is yes). With `integrator` (only with `--pm local`; init refuses it otherwise), init writes `Integrator: <session name>` below `Git policy:`; put the name in. An existing repo switches with `sync --git <policy> --write` (to `integrator` only when pm/ is local or the same call has `--pm local`).
   Exit 1 = repo already initialised or unknown kind: tell the user, stop.
   2a. Search model answered yes: run `rk semantic on --repo <repo_dir>` once init
   succeeded. It downloads the model (checked, once per machine), writes
   `"semantic": "leaf-ir-int8"` into `pm/config.json` and embeds the entries; show
   the user its last lines. If it prints the install line for the `semantic` extra
   (the packages are missing), show it and go on: the repo works with word search;
   after the reinstall with the extra, `rk semantic on --repo <repo_dir>` is run
   again (the line says so). `rk init` itself takes no flag for this.
   `--pm local` writes `pm/config.json`; `rk doctor` then starts with
   `pm: local only (pm/config.json): git checks on pm/ skipped`.
3. Follow each kind file's first-session section with the user where it has
   one (no section = nothing to ask), then the appendix lines (project name,
   repo tag).
<!-- rk:for claude-code -->
4. `init` also writes a marked `## Compact Instructions` block into the repo's
   `CLAUDE.md` (created if missing; existing text kept), creates an empty
   `pm/ledger.jsonl`, ignores `pm/STATUS.md` and writes a marked block into
   `.gitattributes` with `pm/ledger.jsonl merge=union` (branch merges of the
   append-only ledger then do not conflict). With `--pm local` it writes `pm/config.json` (`{"pm": "local"}`) and a marked block in `.git/info/exclude` instead of the `.gitignore` and `.gitattributes` blocks; that block hides `/pm/`, `/AGENTS.md`, `/CLAUDE.md` and `/**/_dry/` from git.
<!-- /rk:for -->
<!-- rk:for codex none opencode vibe -->
4. `init` also creates an empty `pm/ledger.jsonl` and the skeleton
   `pm/living/GOALS.md`, ignores `pm/STATUS.md` and writes a marked block into
   `.gitattributes` with `pm/ledger.jsonl merge=union` (branch merges of the
   append-only ledger then do not conflict). With `--pm local` it writes `pm/config.json` (`{"pm": "local"}`) and a marked block in `.git/info/exclude` instead of the `.gitignore` and `.gitattributes` blocks; that block hides `/pm/`, the rule files and `/**/_dry/` from git.
<!-- /rk:for -->
<!-- rk:for claude-code -->
5. Only on yes to the global note: run `global-rules --write` (marked block in
   `~/.claude/CLAUDE.md`; text outside kept). Never run without that yes.
<!-- /rk:for -->
6. Tell the user: new session needed to load the rules; commits follow the
   chosen git policy.

## First session in a new repo

Moved here from core AGENTS.md 0.2; run it after init, in this session or the
first one after it.

1. `rk init` created the `pm/` tree, the appendix fields, the kinds block and the `.gitignore` block (local only: the exclude block instead). Verify they exist; never hand-build a second tree.
<!-- rk:for claude-code -->
2. Root `CLAUDE.md` = a two-line pointer: "read AGENTS.md and pm/README.md; AGENTS.md is the agent file, not CLAUDE.md" (init keeps its Compact Instructions block). Add `**/.cache/` and credential files to `.gitignore` before the first fetch or import. Why: API keys land in caches and transcripts.
<!-- /rk:for -->
<!-- rk:for codex none opencode vibe -->
2. Add `**/.cache/` and credential files to `.gitignore` before the first fetch or import. Why: API keys land in caches and transcripts.
<!-- /rk:for -->
3. `rk init` wrote the skeleton `pm/living/GOALS.md` (headings only; `rk sync` adds it when missing and never overwrites it). Verify it exists.
4. Fill the rest of the appendix with the user via {{ASK}}; open questions (title) stay plain text. No silent defaults: an unanswered item -> `rk add deferred "<item>" --owner user --desc "<for a human>"` (title: one line, 160 characters at most). Why: a guessed default becomes an unrecorded decision.
5. Run the first-session steps of each active kind file (init step 3).
6. `pm/living/GOALS.md` (goal, scope, claims or targets; open questions are deferred entries, `--owner user`) is agreed with the user before any scan, build or run starts; the kind's stage table says which stage writes it (paper: after an optional seed). Why: work is screened against the goals.
<!-- rk:for codex -->

## Tier lines for Codex

`rk init` writes no Codex tier line, so a Codex worker runs on Codex's default
model and `rk task-brief` prints one note line: `no codex tier line for <role>:
Codex picks the model`. To pin a model and effort per role, the lead adds one
line per role to the appendix, beside any lines for other tools:

    Tier senior: codex, <model>, effort high

`list_agent_models` lists the models to choose from; ask the user which model
each role gets (via {{ASK}}), never pick one for them. `rk sync` keeps every
tier line.
<!-- /rk:for -->
<!-- rk:for opencode -->

## Tier lines for opencode

`rk init` writes no opencode tier line, so a worker runs on the session's model and
`rk task-brief` prints one note line:
`no opencode tier line for <role>: the subagent runs on the session's model`.
To pin a model per role, the lead adds one
line per role to the appendix, beside any lines for other tools:

    Tier senior: opencode, <provider>/<model>, effort high

`opencode models` lists the models (`<provider>/<model>`) to choose from; ask the user which model each
role gets (via {{ASK}}), never pick one for them. The model is the `subagent`
call's `model`; the effort is printed, not passed (opencode has no effort variant
for it). `rk sync` keeps every tier line.
<!-- /rk:for -->
<!-- rk:for vibe -->

## Tier lines and agent files for Vibe

`rk init` writes no Vibe tier line, so a worker runs on the session's model and
`rk task-brief` prints one note line:
`no vibe tier line for <role>: the worker runs on the session's model`.
A Vibe tier line names an agent file (the second field, without `.toml`; the
spawn passes it as `config_name`):

    Tier <role>: vibe, <agent name>, effort <effort>

The effort is printed, not passed: the thinking level stands in the agent file.
`rk sync` keeps every tier line. The default roster is an example of 2026-12-15:
Vibe's model list changes, and an unknown model id makes the spawn fail. A new
model is one changed line. A new file counts from the next session on. Show the
roster to the user and ask the user once (via {{ASK}}); rk writes nothing into
`~/.vibe`: the user adds the three files, and you write them only when the user
asks you to. Each one holds one model and its thinking level:

`~/.vibe/agents/rk-expert.toml`:

    agent_type = "subagent"
    description = "research-kit expert, architect and critic"
    active_model = "zai-glm-5-3"
    instructions = "You are a worker on a research-kit team. Follow the brief you are given."

    [[models]]
    alias = "zai-glm-5-3"
    thinking = "max"

`~/.vibe/agents/rk-senior.toml`:

    agent_type = "subagent"
    description = "research-kit senior"
    active_model = "deepseek-v4-1-flash-1017"
    instructions = "You are a worker on a research-kit team. Follow the brief you are given."

    [[models]]
    alias = "deepseek-v4-1-flash-1017"
    thinking = "max"

`~/.vibe/agents/rk-junior.toml`:

    agent_type = "subagent"
    description = "research-kit junior"
    active_model = "deepseek-v4-1-flash-1017"
    instructions = "You are a worker on a research-kit team. Follow the brief you are given."

    [[models]]
    alias = "deepseek-v4-1-flash-1017"
    thinking = "high"

Then the five tier lines for the appendix (`xhigh` stands for `max`: a tier line
has no higher level, and the effort is only printed):

    Tier architect: vibe, rk-expert, effort xhigh
    Tier expert: vibe, rk-expert, effort xhigh
    Tier critic: vibe, rk-expert, effort xhigh
    Tier senior: vibe, rk-senior, effort xhigh
    Tier junior: vibe, rk-junior, effort high
<!-- /rk:for -->
<!-- rk:for none -->

## Parallel plain-shell sessions

A plain shell has no session id, so a session without one claims no stage (rk
says `not claimed: no session id`). When several sessions share one repo, each
sets its own before its first rk call: `export RK_SESSION_ID=<a name unique to
that session>`.
<!-- /rk:for -->

## add-kind

1. If the user named no kind, ask via {{ASK}} (single choice from the five ids
   not yet in the kinds block).
2. Run `add-kind <repo_dir> <kind>`. Exit 1 = unknown kind (stdout lists the
   valid ids). Exit 0 with no change = kind already active; say so.

## upgrade (light -> full)

Run `upgrade <repo_dir>`. It sets `Mode: full` and creates `pm/stages/`.
Output "already full" = nothing to do. Never downgrade a repo with closed stages.

## Optional skills

An agent tool may offer skill packs that the kind files name as optional aids
(software: brainstorming, plan writing, subagent-driven builds; paper: ARS, the
academic-research-skills pack). Without them, run each stage by hand from the
kind file. The tool's own names and install steps:
<!-- rk:for claude-code -->

- software, the stage table of `kinds/software.md`: stage 1 (design)
  `superpowers:brainstorming` or the third-party `grilling` skill; stage 2 (plan)
  `superpowers:writing-plans`; stage 4 (build)
  `superpowers:subagent-driven-development`, or a team (`/team`). The `superpowers`
  plugin and `grilling` are optional (research-kit guide/papers.md, "Other
  optional tools"). Each user decision inside them is logged at once (core 3.3).
- paper, ARS (`kinds/paper.md` P0): present when skills named
  `academic-research-skills:*` are in the skill list, or `/plugin` shows it
  installed. Install is user-run: `/plugin` -> Marketplaces -> add/install
  `academic-research-skills` (give the command in its own message). Update
  announced: `/plugin update academic-research-skills`, never mid-stage. Most
  light `/ars-*` slash commands pin a small model (frontmatter `model: ...`), so
  they cannot run on the session model; check the command file before relying on
  one, and use pinned ones only for jobs a smaller model does well (abstract,
  format convert).
<!-- /rk:for -->
<!-- rk:for none -->
none here: this tool has no skill packs; run each stage by hand.
<!-- /rk:for -->
<!-- rk:for codex -->
none here: the skill packs the kind files name are not installed for Codex; run
each stage by hand from the kind file.
<!-- /rk:for -->
<!-- rk:for opencode -->
none here: the skill packs the kind files name are not installed for opencode; run
each stage by hand from the kind file.
<!-- /rk:for -->
<!-- rk:for vibe -->
none here: the skill packs the kind files name are not installed for Vibe; run
each stage by hand from the kind file.
<!-- /rk:for -->

## Common mistakes

| Mistake | Fix |
|---|---|
| Running `init` in an initialised repo | exit 1; use `add-kind`, `upgrade` or `sync` |
| Hand-building a second `pm/` tree | `rk init` made it; verify, never rebuild |
