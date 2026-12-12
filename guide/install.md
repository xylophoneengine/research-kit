# Install and update

[Back to the README](../README.md)

## The two parts

The `rk` command holds the ledger tools, the doctor, the viewer and the rule
templates. The plugin holds the skills, slash commands, agents and hooks, and
calls `rk`. Install both and keep them on the same version.

```
uv tool install git+https://github.com/xylophoneengine/research-kit
pipx install git+https://github.com/xylophoneengine/research-kit     # or with pipx
uv tool install /path/to/research-kit                                # or from a local clone
```

Then in Claude Code: `/plugin marketplace add xylophoneengine/research-kit` (or
the path of a local clone), `/plugin install research-kit@research-kit`, and
restart. The hooks find `rk` in `$RK_BIN`, on `PATH` or in `~/.local/bin`;
without it they say so, and `/team` cannot hand out work.

## Agent teams

`/team` needs `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1` (see the README). Check
it: `/team juniors=1 critics=0 <tiny task>` should show a teammate named `jr1`.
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

Run `claude plugin marketplace update research-kit`, update the plugins in
`/plugin`, run `uv tool upgrade research-kit` (or `pipx upgrade research-kit`)
and restart. If the two parts differ, the session start names both versions.
Update every machine: an older `rk` refuses a ledger a newer kit wrote to
("written by kit X, newer than this rk"); update it, never edit the ledger.

Then, in each repo, from a clean `git status`:

1. `/rk-sync` shows a dry run. Lines your repo has and the template lacks are
   listed as DROPPED: move project-specific ones into the "Project appendix"
   at the end of `AGENTS.md`, let the rest go, then `/rk-sync --write`.
2. `rk doctor` lists what to fix, HARD findings first (`rk set`, `rk close`,
   or `rk reref OLD NEW` after you moved a file by hand).
3. Log one decision that says what the update changed, and commit.

## Windows

`rk` and the hooks are built to run on Windows (tested in simulation, not yet on
a Windows machine). Install Git for Windows: the hooks need its Git Bash (an
unusual install path goes in `CLAUDE_CODE_GIT_BASH_PATH`). Without it the hooks
do not start, so the delete and ledger guards are off.
The delete guard refuses a commit whose `-m` message has a line starting with
`rm`, `del` or `Remove-Item`; write such a message to a file and use
`git commit -F <file>`. In a cloud-synced folder `pm/STATUS.md` can be locked
for a moment; `rk render` rebuilds it later.
