# Install and update

[Back to the README](../README.md)

Read step 1, your tool's section and [what follows](#in-every-tool).

## What you need

`git`, `bash`, Python 3.9 or newer, and `uv` (or `pipx`).

The `rk` command (one copy per machine) holds the ledger tools, doctor, viewer and
rule templates. The plugin holds the skills (the [commands](../README.md#commands) and
Zotero among them), agents and hooks, and calls `rk`. Install `rk` first and keep both
on the same version.

## 1. The rk command

```
uv tool install git+https://github.com/xylophoneengine/research-kit
pipx install git+https://github.com/xylophoneengine/research-kit     # or with pipx
uv tool install /path/to/research-kit                                # or from a local clone
```

Check it: `rk --version`.

## 2. The plugin in your tool

### Claude Code

**Install:** inside Claude Code, then restart it:

```
/plugin marketplace add xylophoneengine/research-kit
/plugin install research-kit@research-kit
```

The path of a local clone works in place of `xylophoneengine/research-kit`.

**Check that it works:** in a repo set up with `rk init`, ask the agent for the
research-kit block from the session start.

**Good to know:**

- A team needs agent teams switched on. Add this to `~/.claude/settings.json` (merge
  it into an existing `env` block):

  ```json
  { "env": { "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1" } }
  ```

- Check the team: `/team juniors=1 critics=0 <tiny task>` should show a teammate
  named `jr1`.
- The `teammateMode` setting in `/config` decides where teammates run: `in-process`
  keeps them in your session; `tmux`, `iterm` or `auto` open a pane each. Start
  Claude in a folder you have trusted before.
- `precomputeCompactionEnabled` (in `settings.json` or `/config`): when the
  conversation is nearly full, Claude Code writes the summary in the background while
  the work goes on, and keeps many of the newest messages word for word (about 180 in
  our sessions). Each background summary counts toward your usage. With `false` the
  session stops for the summary, about a minute in our sessions, and only a few
  messages stay.
- `idleCompaction` (same places): after a break of about 54 minutes, Claude Code
  compacts a conversation of 200,000 tokens or more, and only a few messages stay; the
  summary uses tokens while you are away. With `false` the conversation stays whole,
  but your first message after a longer break has to process all of it again, which
  uses more tokens.
- Both are on by default where your plan and version offer them. After a compact
  with a pause, or when it cannot tell, rk has the agent check its state; after one in
  the background it does not.

**Update:** `rk` [first](#updating). Then `claude plugin marketplace update research-kit`,
update the plugin in `/plugin`, restart. From 0.3.1 or older: the Zotero add-on
`research-kit-lit` is part of `research-kit` since 0.3.2. Claude Code should remove
the old copy at the next session start; if `/plugin` still lists it, run
`claude plugin uninstall research-kit-lit@research-kit`.

**Remove:** in `/plugin`. If the menu offered a `/rk` shortcut and you said yes,
delete `~/.claude/commands/rk.md`; if you said "Never ask again", delete
`~/.claude/commands/.rk-alias-declined`. If you said yes to the team-roles note at the
setup, delete the `research-kit:global` block in `~/.claude/CLAUDE.md`, markers
included.

### Codex

**Install:** from a shell, then restart Codex:

```
codex plugin marketplace add https://github.com/xylophoneengine/research-kit
codex plugin add research-kit@research-kit
```

The path of a local clone works in place of the URL. Then open `/hooks` in the Codex
TUI once and trust the research-kit hooks; without that the session start block is
missing and nothing is guarded.

**Check that it works:** in a repo set up with `rk init`, ask for the session start
block. No block: check `/hooks`.

**Good to know:**

- A team needs no setting of the kit. Without `Tier` lines for Codex, Codex picks each
  teammate's model; `rk guide setup --for codex` shows the lines.
- The hooks cannot ask you. Where rk would ask, it refuses, and you run the line in
  your own terminal.
- Codex asks you to approve it when the agent starts the viewer or runs the Zotero
  preflight: its sandbox allows neither.

**Update:** `rk` [first](#updating). Then `codex plugin marketplace upgrade research-kit`,
then `codex plugin add research-kit@research-kit` again; restart Codex and check in
`/hooks` that the hooks are still trusted.

**Remove:** `codex plugin remove research-kit@research-kit`.

### Mistral Vibe

**Install:** In Mistral Vibe (3.2.3 or later), in your own terminal, from a local clone:

```
git clone https://github.com/xylophoneengine/research-kit
mkdir -p ~/.vibe/plugins
ln -sfn <absolute path of the clone>/adapters/plugin ~/.vibe/plugins/research-kit
```

`<absolute path of the clone>` is the full path of the folder `git clone` made
(`pwd` inside it prints it). A link with a relative path points nowhere, and Vibe
reports no error. Then start a new session. Trust the folder when Vibe asks
(headless: `--trust`); without it Vibe does not read `AGENTS.md`.

**Check that it works:** in a repo set up with `rk init`, the session shows
`research-kit <version>: session start block loaded`, perhaps only once you have sent
the first message. If neither that line nor a `[research-kit]` notice about `rk` shows
there, the plugin is not loaded: check the link. In any other repo the plugin says
nothing at the start, unless `rk` is missing or too old.

**Good to know:**

- A team needs no more setup and runs on the session's model. A model per role needs
  three agent files in `~/.vibe/agents/` and `Tier` lines: `rk guide setup --for vibe`
  shows them.
- The hooks cannot ask you: a refusal that needs your yes tells you to run the line in
  your own terminal. Under `--auto-approve` Vibe's own prompts are off; rk's refusals
  still hold.
- If Vibe is started from a launcher with a short `PATH`, put `rk` at
  `~/.local/bin/rk`.
- A session keeps the plugin files it started with.

**Update:** `rk` [first](#updating). Then `git pull` in the clone, then start a new
session. The link stays, and new commands come along.

**Remove:** delete the link `~/.vibe/plugins/research-kit`, then start a new session.

### opencode

**Install:** opencode 2.5.1 or later, in your own terminal, from a local clone:

```
git clone https://github.com/xylophoneengine/research-kit
mkdir -p ~/.config/opencode/plugins
ln -s <absolute path of the clone>/adapters/plugin/opencode/research-kit.js ~/.config/opencode/plugins/
# in ~/.config/opencode/opencode.json add the top-level entry:
#   "skills": ["<absolute path of the clone>/adapters/plugin/skills"]
opencode service restart
```

`<absolute path of the clone>` is the full path of the folder `git clone` made
(`pwd` inside it prints it). A link with a relative path points nowhere.

**Check that it works:** in a repo set up with `rk init`, the agent has a research-kit
block from the session start: ask it. No block: check the link and restart.

**Good to know:**

- `rk` must be findable in two places: the plugin's hooks run in opencode's background
  service, with that service's environment, and the shell tool runs with the
  environment of the terminal that started opencode. `opencode service set env <NAME>
  <value>` plus a restart sets a variable for the service.
- A line `Instructions updated: api/research-kit` (or `api/research-kit-notes`) means
  that the kit gave the agent text.
- A team needs no setting of the kit. Without `Tier` lines for opencode a teammate
  runs on the session's model; `rk guide setup --for opencode` shows the lines.
- rk's prompts look like opencode's own and show the command, not rk's reason. Never
  run `--auto` in a ledger repo: opencode then approves every prompt unasked, and rk
  cannot tell.
- Optional: `opencode service set env OPENCODE_DISABLE_CLAUDE_CODE 1` and a restart
  keep `~/.claude/CLAUDE.md` and `~/.claude/skills` out of opencode; set in the
  terminal alone it has no effect.

**Update:** `rk` [first](#updating). Then `git pull` in the clone, then
`opencode service restart` (it also loads a changed plugin). The link and the `skills`
entry stay, and new commands come along.

**Remove:** delete the link `~/.config/opencode/plugins/research-kit.js` and the
`skills` entry in `opencode.json`, then `opencode service restart`.

## In every tool

The hooks find `rk` in `$RK_BIN`, then on `PATH`, then at `~/.local/bin/rk`. Without
`rk`, or with one older than the plugin needs, they refuse in every folder every
edit, every shell command but a plain read and the `rk` install or upgrade line (pipx:
upgrade in your own terminal) and, in a repo with a ledger, team briefs.
While `rk` is missing they ask you at every session start, prompt and refusal to
install it or to turn research-kit off (`claude plugin disable research-kit@research-kit`,
`codex plugin remove research-kit@research-kit`, or deleting the plugin link in
opencode and Vibe).

## What works in which tool

| | Claude Code | Codex | Mistral Vibe | opencode |
|---|---|---|---|---|
| Session start block | yes | yes, with trusted hooks | yes | yes |
| Decisions shown on your message | yes | yes | yes | yes |
| Question held back until the ledger was searched | yes | no, rule only | yes | yes |
| Decisions at the first edit of a file | yes | no | no | yes |
| Delete commands | refused | refused | refused | refused |
| `git reset --hard` and other lines that lose work | asks you | refused | refused | refused |
| `git worktree remove`, `git branch -d` | asks you | refused | refused | asks you |
| Hand edits of the ledger | refused | refused | refused | refused |
| Teams | yes, after a switch | yes | yes | yes |
| Teammates run as | named agents, in your session or in panes | spawned agents | agent workers | subagents |
| Model per role by default | Sonnet, Opus | Codex picks | the session's | the session's |
| Handoff around a compact, the line you type | `/compact Read <path> first.` | `/compact` | `/compact` | `/compact` |
| Viewer | yes | yes; Codex asks before the agent starts it | yes | yes; may go on after the session |
| A command by name ([more](../README.md#commands)) | `/rk-sync` | `$`, pick it from the list | `/research-kit:rk-sync` | `@rk-sync` |

## Updating

Upgrade `rk` first: `uv tool upgrade research-kit` (or `pipx upgrade research-kit`).
Then the plugin, as your tool's section says.

Why this order: the plugin's hooks call `rk hook <event>`, and with an older `rk` they
refuse as [above](#in-every-tool). If the two parts differ, the session start names
both versions. Update every machine: an older `rk` may refuse lines a newer kit wrote
("written by kit X, newer than this rk"); update it, never edit the ledger.

A project from rk 0.3.9 or older has to be [moved](#moving-an-older-project) first.

Then, in each repo, from a clean `git status`:

1. Say "sync the rule files" (command `rk-sync`): it shows a dry run. Lines your
   repo has and the template lacks are listed as DROPPED: move project-specific
   ones into the "Project appendix" at the end of `AGENTS.md`, let the rest go,
   then have the agent write it.
2. `rk doctor` lists what to fix, HARD findings first (`rk set`, `rk close`,
   or `rk reref OLD NEW` after you moved a file by hand).
3. Log one decision that says what the update changed, and commit.

A project begun with rk 0.2.x: after the move say "bring the old ledger up to date"
(command `rk-migrate`) instead. It includes these steps, shows what the ledger lacks for
the status page and the search, and fills in the parts you pick from what the records
hold.

### Moving an older project

Since 0.3.10 the ledger is one text file per week in `pm/ledger/`. A project from rk 0.3.9
or older has to be moved once; until then every command that needs the ledger stops and
says so. **There is no way back**, so you decide when each project moves.

1. Upgrade `rk` and the plugin on every computer that uses the project. Let each one
   commit and push, or let its cloud folder finish, then close its sessions and its
   viewer. What a computer still writes in the old form after the move can take away
   links, files and notes.
2. On one computer, pull. Then tell the agent "follow `rk guide migrate-weeks`". It has all
   steps; the move itself is `rk migrate`. In Claude Code rk asks you before the
   agent runs it; in the other tools you run it yourself, in your own terminal. The old
   file is kept in `pm/backups/`.
3. Commit and push. The other computers only pull.

## Meaning-based search (optional)

Word search always works. To also search by meaning, install the extra
`semantic` (three packages: onnxruntime, tokenizers, numpy):

```
uv tool install --python 3.12 "research-kit[semantic] @ git+https://github.com/xylophoneengine/research-kit"
```

With pipx: `pipx install --force` and the part in quotes.

It needs Python 3.11 or newer, and on a Mac an Apple silicon Mac with macOS 14
or newer. Where it cannot run, the extra installs nothing and
`rk semantic status` says why. Then turn it on per project with `rk semantic on`; see
[decisions-and-search.md](decisions-and-search.md).

## Windows

`rk` and the hooks are built to run on Windows (tested in simulation, not yet on
a Windows machine). The hooks need Git for Windows' Git Bash; without it they do not
start, so the delete and ledger guards are off. For Claude Code an unusual path to it
goes in `CLAUDE_CODE_GIT_BASH_PATH`. A commit message with a line starting with
`rm`, `del` or `Remove-Item` is refused: use `rk commit ... --body <file>`. In a
cloud-synced folder `pm/STATUS.md` can be locked; `rk render` rebuilds it later.

## Removing it

Remove the plugin first, as your tool's section says (without `rk` its hooks refuse
every edit). Then `uv tool uninstall research-kit` (or `pipx uninstall research-kit`),
and delete `pm/`, `AGENTS.md` and the marked research-kit blocks in `CLAUDE.md`,
`.gitignore` and `.gitattributes` if you want them gone. A local-only repo also has a
`research-kit (local only)` block in `.git/info/exclude`. If you turned on
meaning-based search, the model folder stays too (steps in
[decisions-and-search.md](decisions-and-search.md)). Outside the repo the kit also
leaves the folder `~/.cache/research-kit/` (session and viewer state; the session
files sit under `$XDG_CACHE_HOME/research-kit/` instead if you set that).
