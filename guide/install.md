# Install and update

[Back to the README](../README.md)

## The two parts

The `rk` command holds the ledger tools, the doctor, the viewer and the rule
templates. The plugin holds the skills (the [commands](../README.md#commands) among
them), agents and hooks, and calls `rk`. Install both and keep them on the same version.

```
uv tool install git+https://github.com/xylophoneengine/research-kit
pipx install git+https://github.com/xylophoneengine/research-kit     # or with pipx
uv tool install /path/to/research-kit                                # or from a local clone
```

Then in Claude Code: `/plugin marketplace add xylophoneengine/research-kit` (or
the path of a local clone), `/plugin install research-kit@research-kit`, and
restart. The hooks find `rk` in `$RK_BIN`, then on `PATH`, then at
`~/.local/bin/rk`. Without it they refuse every edit and every shell command but a
plain read and the `rk` install line, in every folder, and team briefs in a repo with a ledger. They ask you at every session start, prompt and refusal to install `rk` or turn research-kit off (`claude plugin disable research-kit@research-kit`, `codex plugin remove research-kit@research-kit`, or deleting the plugin link in opencode and Vibe).

In Codex, from a shell: `codex plugin marketplace add
https://github.com/xylophoneengine/research-kit` (or the path of a local clone),
then `codex plugin add research-kit@research-kit`. Open `/hooks` in the Codex TUI
once and trust the research-kit hooks; without that the session start block is
missing and nothing is guarded.

In opencode (2.5.1 or later), in your own terminal, from a local clone:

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
The restart also loads a changed plugin.
`rk` must be findable in two places: the plugin's hooks run in opencode's
background service, with that service's environment, and the shell tool runs with
the environment of the terminal that started opencode. The hooks look in
`$RK_BIN`, on `PATH`, then at `~/.local/bin/rk`; `opencode service set env <NAME>
<value>` plus a restart sets a variable for the service.

Optional: `opencode service set env OPENCODE_DISABLE_CLAUDE_CODE 1` and a restart
keep `~/.claude/CLAUDE.md` and `~/.claude/skills` out of opencode; set in the
terminal alone it has no effect.

In Mistral Vibe (3.2.3 or later), in your own terminal, from a local clone:

```
git clone https://github.com/xylophoneengine/research-kit
mkdir -p ~/.vibe/plugins
ln -sfn <absolute path of the clone>/adapters/plugin ~/.vibe/plugins/research-kit
```

`<absolute path of the clone>` is the full path of the folder `git clone` made
(`pwd` inside it prints it). A link with a relative path points nowhere, and Vibe
reports no error. Then start a new Vibe session in a repo set up with `rk init`: it
shows `research-kit <version>: session start block loaded`, perhaps only once you
have sent the first message. If neither that line nor a `[research-kit]` notice
about `rk` shows there, the plugin is not loaded: check the link. In any other repo
the plugin says nothing at the start, unless `rk` is missing or too old. Trust the
folder when Vibe asks (headless: `--trust`); without it Vibe does not read `AGENTS.md`.
A session keeps the plugin files it started with, so after an update start a new one. The hooks look for `rk` in `$RK_BIN`, on `PATH`,
then at `~/.local/bin/rk`; put it there if Vibe is started from a launcher with a
short `PATH`. Under `--auto-approve` Vibe's own prompts are off; rk's refusals
still hold. Vibe hooks cannot ask the user: a refusal that needs the user's yes
tells them to run the line in their own terminal. A team on Vibe needs three agent
files in `~/.vibe/agents/`: `rk guide setup` shows them.

## Agent teams

In Claude Code a team needs `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` (see the
README). Check it: `/team juniors=1 critics=0 <tiny task>` should show a teammate named `jr1`.
The `teammateMode` setting in `/config` decides where teammates run:
`in-process` keeps them in your session; `tmux`, `iterm` or `auto` open a pane
each. Start Claude in a folder you have trusted before.

## Meaning-based search (optional)

Word search always works. To also search by meaning, install the extra
`semantic` (three packages: onnxruntime, tokenizers, numpy):

```
uv tool install --python 3.12 "research-kit[semantic] @ git+https://github.com/xylophoneengine/research-kit"
```

It needs Python 3.11 or newer, and on a Mac an Apple silicon Mac with macOS 14
or newer. Where it cannot run, the extra installs nothing and
`rk semantic status` says why. Then turn it on per project with `rk semantic on`; see
[decisions-and-search.md](decisions-and-search.md).

## Updating

Upgrade `rk` first, then the plugin:

1. `uv tool upgrade research-kit` (or `pipx upgrade research-kit`).
2. The plugin, in your tool:
   - Claude Code: `claude plugin marketplace update research-kit`, update the
     plugin in `/plugin`, restart.
   - Codex: `codex plugin marketplace upgrade research-kit`, then `codex plugin add
     research-kit@research-kit` again; restart Codex and check in `/hooks`
     that the hooks are still trusted.
   - opencode: `git pull` in the clone, then `opencode service restart`.
   - Mistral Vibe: `git pull` in the clone, then start a new session.

   New commands come along: the link and the `skills` entry stay as they are.

Why this order: the plugin's hooks call `rk hook <event>`. Without rk, or with an
rk older than the plugin needs, they refuse every edit, every shell command but a
plain read and the `rk` install or upgrade line (pipx: upgrade in your own terminal)
and, in a repo with a ledger, team briefs. If the two parts differ, the session start names both versions. Update every machine: an older
`rk` may refuse lines a newer kit wrote ("written by kit X, newer than this
rk"); update it, never edit the ledger.

From 0.3.1 or older: the Zotero add-on `research-kit-lit` is part of `research-kit`
since 0.3.2. Claude Code should remove the old copy at the next session start;
if `/plugin` still lists it, run `claude plugin uninstall research-kit-lit@research-kit`.

Then, in each repo, from a clean `git status`:

1. Say "sync the rule files" (command `rk-sync`): it shows a dry run. Lines your
   repo has and the template lacks are listed as DROPPED: move project-specific
   ones into the "Project appendix" at the end of `AGENTS.md`, let the rest go,
   then have the agent write it.
2. `rk doctor` lists what to fix, HARD findings first (`rk set`, `rk close`,
   or `rk reref OLD NEW` after you moved a file by hand).
3. Log one decision that says what the update changed, and commit.

A project begun with rk 0.2.x: say "bring the old ledger up to date" (command
`rk-migrate`) instead. It includes these steps, shows what the ledger lacks for the
overview and the search, and fills in the parts you pick from what the records hold.

## Windows

`rk` and the hooks are built to run on Windows (tested in simulation, not yet on
a Windows machine). The hooks need Git for Windows' Git Bash (an unusual path
goes in `CLAUDE_CODE_GIT_BASH_PATH`); without it they do not start, so the
delete and ledger guards are off. A commit message with a line starting with
`rm`, `del` or `Remove-Item` is refused: use `git commit -F <file>`. In a
cloud-synced folder `pm/STATUS.md` can be locked; `rk render` rebuilds it later.

## Removing it

Remove the plugin first (without `rk` its hooks refuse every edit):

- Claude Code: in `/plugin`.
- Codex: `codex plugin remove research-kit@research-kit`.
- opencode: delete the link `~/.config/opencode/plugins/research-kit.js` and the
  `skills` entry in `opencode.json`, then `opencode service restart`.
- Mistral Vibe: delete the link `~/.vibe/plugins/research-kit`, then start a new
  session.

Then `uv tool uninstall research-kit` (or `pipx uninstall research-kit`), and delete
`pm/`, `AGENTS.md` and the marked research-kit
blocks in `CLAUDE.md`, `.gitignore` and `.gitattributes` if you want them gone.
A local-only repo also has a `research-kit (local only)` block in
`.git/info/exclude`. If the menu in Claude Code offered a `/rk` shortcut and you said yes, delete
`~/.claude/commands/rk.md`; if you said "Never ask again", delete
`~/.claude/commands/.rk-alias-declined`. If you turned on meaning-based search,
the model folder stays too (steps in [decisions-and-search.md](decisions-and-search.md)).

Outside the repo the kit also leaves the `research-kit:global` block in
`~/.claude/CLAUDE.md` (if you said yes to the team-roles note at the setup;
delete the block, markers included) and the folder
`~/.cache/research-kit/` (session and viewer state; the session files sit under
`$XDG_CACHE_HOME/research-kit/` instead if you set that).
