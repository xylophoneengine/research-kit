# Setup: init, first session, add-kind, upgrade, optional skills

`rk init` writes `AGENTS.md` (the kit's rules, replaced on every sync; repo lines go
in its `## Project appendix`) and copies each kind's rules to `pm/kinds/<kind>.md`.
Kinds: `paper`, `software`, `reverse-eng`, `experiment`, `thesis`. Commands below
are `rk <mode> <repo_dir> ...`; when `rk` is not on PATH, the session start block
prints the line to call it with.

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

1. The folder is in no git repo: ask first, alone, "Run `git init` here?" yes
   (recommended) / no, and say what is lost without git: a tracked `pm/`,
   worktrees, and tracing which files a task changed. Yes: run `git init
   <repo_dir>`. No: the kit works without; skip the git policy and local only
   questions, use `--git user --pm tracked`. Then ask the user via {{ASK}}:
   - kinds (several may be picked);
   - mode: `full` (stage folders, close checklist) or `light` (no stage
     folders; ledger, logs and handoffs stay);
   - git policy: `user` (the user commits), `orchestrator` (the lead commits
     and merges) or `integrator` (several sessions share the repo, each commits
     in its own worktree, one named session fast-forwards the integration
     branch; implies local only; also ask, as plain text, that session's name);
   - local only: "Keep pm/ and the rule files out of git?" no (recommended) /
     yes (`--pm local`);
<!-- rk:for claude-code -->
   - global note: "Add the research-kit team-roles note to your global
     `~/.claude/CLAUDE.md`?" yes (recommended) / no. Run `rk global-rules` (dry
     run) first; "up to date" = skip the question;
<!-- /rk:for -->
   - search model: "Also search by meaning? It finds entries that use other words
     than the search. A small model (~25 MB from huggingface.co, once per computer)
     runs on this computer; no text leaves it." yes (recommended, also while there
     are few entries: new ones go in by themselves) / no. The yes covers the
     download. Run `rk semantic status` first: a
     first line starting `meaning-based search needs onnxruntime 1.32` means
     this machine cannot run it: show that line instead of asking. A `runtime:`
     line starting `meaning-based search needs onnxruntime, tokenizers and
     numpy` means the user first runs the `uv tool install` line it names: say so
     in the question.
<!-- rk:for claude-code -->
   Two AskUserQuestion calls (at most four questions each): kinds
   (`multiSelect: true`), mode, git policy, local only; then the global note and
   the search model.
<!-- /rk:for -->
2. Run `init <repo_dir> --kinds <k1,k2> --mode <full|light> --git <user|orchestrator|integrator> --pm <local|tracked>`. `integrator` needs `--pm local`; put the session name into the `Integrator:` line init writes. Exit 1 = already initialised (then `add-kind`, `upgrade` or `sync`) or unknown kind: tell the user, stop. `AGENTS.md` gets only the rules for the chosen policy, mode and pm setting. An existing repo switches policy with `sync <repo_dir> --git <policy> --write`, which changes the rules too; an edit of the appendix line alone does not.
   Search model yes: `rk semantic on --repo <repo_dir>`, show its last lines (an
   install line for the `semantic` extra: the user runs it, word search works meanwhile;
   then the same command again). rk came with pipx: that line would install a second rk, so
   the user runs `pipx install --force` with the part of it in quotes instead. A later
   upgrade keeps the extra.
<!-- rk:for claude-code -->
   Global note yes: `rk global-rules --write`; never without that yes.
<!-- /rk:for -->
3. Tell the user: a new session loads the rules; commits follow the chosen git
   policy. Then go on with the first session below.

## First session in a new repo

Run it after init, in this session or the next.

1. Verify what init made (the `pm/` tree, `pm/living/GOALS.md` with headings
   only, the appendix and its kinds block, the `.gitignore` block; local only:
   `.git/info/exclude`); never build a second tree.
<!-- rk:for claude-code -->
2. Root `CLAUDE.md`: a two-line pointer "read AGENTS.md and pm/README.md; AGENTS.md is the agent file, not CLAUDE.md" (keep init's Compact Instructions block). Add `**/.cache/` and credential files to `.gitignore` before the first fetch. Why: API keys land in caches and transcripts.
<!-- /rk:for -->
<!-- rk:for codex none opencode vibe -->
2. Add `**/.cache/` and credential files to `.gitignore` before the first fetch. Why: API keys land in caches and transcripts.
<!-- /rk:for -->
3. Fill the appendix with the user (open items via {{ASK}}); run each kind
   file's first-session section, if it has one.
4. Agree `pm/living/GOALS.md` (goal, scope, claims or targets) with the user
   before any scan, build or run (the kind's stage table may name a stage for
   it). Why: work is screened against the goals.

## Log what the user decides

From the first answer on, in every session:

- A decision (what still binds or explains something later: a choice between
  options, a scope call, a yes to goals or a spec, a yes to a plan that settles a
  design, a scope or a limit) is logged at once, before the work it governs,
  receipt shown:
  `rk add decision "<title>" --owner user --desc "<what and why>" --then "<what follows>" --because "<the user's words>"`
  (what follows: `rk guide ledger`). Init settings are no decisions (the appendix holds
  them). Why: a decision kept in chat, in GOALS.md or in a closing note is lost to
  the next session.
- Anything else the user says about the work, a permission and a yes to any other plan
  included, is an event: `rk add event "<one line>"`; what is not done on the spot
  becomes a task; a question or a mere reply is no entry.
- No silent defaults: an item the user leaves open is
  `rk add deferred "<title>" --owner user --desc "<what waits on what>"`. Once
  answered: log the decision, then
  `rk close DF-<n> --link D-<m> --note answered --checked "the user answered"`.
- Title = a name to find the entry by: a short noun phrase (`Storage format:
  Parquet`), no reason, no aside in parentheses, no second clause. Desc = plain
  sentences for a reader who was not there: what and why. Note = the agent
  trace (options weighed, files, commands).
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

Run `upgrade <repo_dir>`. It sets `Mode: full`, creates `pm/stages/` and writes the
full mode rules into `AGENTS.md`. If the text above the appendix was edited or is of
another kit version, it leaves that text alone and says to run `sync <repo_dir>`: do
that next (`rk guide sync`), full mode rules may be missing until then.
Output "already full" = nothing to do. `integrator commits` with a tracked `pm/` is
refused (exit 1, nothing written): ask the user which `sync` flag it names to use. Never downgrade a repo with closed stages.

## Optional skills

An agent tool may offer skill packs that the kind files name as optional aids
(software: brainstorming, plan writing, subagent-driven builds; paper: ARS, the
academic-research-skills pack). Without them, run each stage by hand from the
kind file. The tool's own names and install steps:
<!-- rk:for claude-code -->

- software, the stage table of `kinds/software.md`: stage 1 (design)
  `superpowers:brainstorming` or the third-party `grilling` skill; stage 2 (plan)
  `superpowers:writing-plans`; stage 4 (build)
  `superpowers:subagent-driven-development`, or a team (`/team`). Each user
  decision inside them is logged at once (core 3.3).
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
