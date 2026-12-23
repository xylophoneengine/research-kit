# research-kit

Built with AI assistance (Claude Code).

research-kit is a plugin for Claude Code, Codex, opencode and Mistral Vibe for research
projects: papers, research software, experiments, driver reverse engineering and
theses. It gives the agent a working method, lets you call a team of agents when
a job is big, and keeps one record of every task and decision that you can browse
in your browser.

![The viewer's board for a demo project: one column of cards per status, such as running, open and done](assets/board.png)

License: MIT (see `LICENSE`).

## What it does

- **Rules for your kind of project.** One short rule file per kind (paper,
  software, experiment, reverse-eng, thesis; see [Project kinds](#project-kinds))
  on top of a shared process file, `AGENTS.md`.
- **Agent teams on request.** Ask for a team and a job is split across named agents,
  smaller models for simple work and stronger ones for hard work; critics
  review the result before you see it.
- **One project record.** Tasks, decisions and open questions go into one
  ledger file, written only through the `rk` command. Decisions say what triggered
  them and what follows, commits name their task, and `rk trail` lists the commits
  without a task and the decisions not carried out yet, so you can go from any of
  them to its reason and its result.
- **A viewer.** A local web page opens on an overview of the project, shows the
  ledger as a board, a list, stages and a timeline, and lets you leave notes the
  agents read.
- **Memory and safety.** Hooks bring your earlier decisions back to the agent
  when they matter, carry work across context compaction, and stop agents from
  deleting files. Before it asks you something, the agent is to look in the record
  and say what it found.

## Install

You need `git`, `bash`, Python 3.9 or newer, and `uv` (or `pipx`). There are two
parts: the `rk` command (one copy per machine) and the plugin.

```
uv tool install git+https://github.com/xylophoneengine/research-kit
```

Then, inside Claude Code:

```
/plugin marketplace add xylophoneengine/research-kit
/plugin install research-kit@research-kit
```

The Zotero skill comes with it (0.3.2 merged the old `research-kit-lit` add-on).

Or, for Codex, from a shell:

```
codex plugin marketplace add https://github.com/xylophoneengine/research-kit
codex plugin add research-kit@research-kit
```

(Use the path of a local clone in place of the URL if you prefer.) Open `/hooks`
in the Codex TUI once and trust the research-kit hooks; without that the session
start block is missing and nothing is guarded.

Or, for opencode (2.5.1 or later), from a local clone of this repo, in your own
terminal:

```
mkdir -p ~/.config/opencode/plugins
ln -s <absolute path of the clone>/adapters/plugin/opencode/research-kit.js ~/.config/opencode/plugins/
# in ~/.config/opencode/opencode.json add the top-level entry:
#   "skills": ["<absolute path of the clone>/adapters/plugin/skills"]
opencode service restart
```

`<absolute path of the clone>` is the full path of the folder `git clone` made
(`pwd` inside it prints it).

`rk` must be findable in two places: the plugin's hooks run in opencode's
background service, with that service's environment, and the shell tool runs with
the environment of the terminal that started opencode. The hooks look in
`$RK_BIN`, on `PATH`, then at `~/.local/bin/rk`.

Or, for Mistral Vibe (3.2.3 or later), from a local clone of this repo, in your own
terminal:

```
mkdir -p ~/.vibe/plugins
ln -sfn <absolute path of the clone>/adapters/plugin ~/.vibe/plugins/research-kit
```

`<absolute path of the clone>` is the full path of the folder `git clone` made
(`pwd` inside it prints it); a relative link points nowhere, and Vibe reports no
error. Then start a new Vibe session in a repo set up with `rk init`: it shows
`research-kit <version>: session start block loaded`, perhaps only once you have
sent the first message. If neither that line nor a `[research-kit]` notice about `rk`
shows there, the plugin is not loaded: check the link. In any other repo the plugin
says nothing at the start, unless `rk` is missing or too old. Trust the folder when
Vibe asks (headless: `--trust`); without it Vibe does not read `AGENTS.md`. The hooks
look for `rk` in `$RK_BIN`, on `PATH`, then at `~/.local/bin/rk`. More in [guide/install.md](guide/install.md).

In Claude Code a team needs its agent teams switched on. Add this to
`~/.claude/settings.json` (merge it into an existing `env` block):

```json
{ "env": { "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1" } }
```

Restart your tool and check `rk` with `rk --version`. pipx, Windows, updates and
the optional meaning-based search: [guide/install.md](guide/install.md).

**Updating from 0.3.1 or older:** upgrade `rk` first, then the plugin, then
restart Claude Code. The hooks call `rk`: without it they refuse every edit and
every shell command but a plain read, in every folder. The
old `research-kit-lit` add-on goes away: Claude Code should remove it at the
next session start; if `/plugin` still lists it, run
`claude plugin uninstall research-kit-lit@research-kit`. Steps:
[guide/install.md](guide/install.md#updating).

## Start a project

1. Open your agent in your project folder and say "set up this folder with
   research-kit" (command `rk-init`). Pick the kinds, `full` or `light` mode (both explained below),
   and whether you or the agent makes the git commits. In a folder without git it
   offers `git init` first. Without git the kit works too, but `pm/` has no history,
   there are no worktrees, and nobody can trace which files a task changed.
2. Start a new session so the rules load.
3. Full mode: open a stage, one piece of work: say "open stage: calibration"
   and why you want it; your reason is kept with the stage. Light
   mode has no stages: say what you want done.
4. Work with the agent alone, or ask for a team (command `team <task>`).
5. Full mode: when the work is done, say "close stage" (command `rk-close`).

Not sure what to do next? Ask for the research-kit menu (command `rk`); it fits your
repo's state. How to type a command in your tool: [Commands](#commands).

## How a stage runs

A stage is one piece of work, such as "literature scan" or "calibration code".
It has its own folder, a brief with a **Done when** check, and ends with a
short checked text of what it brought, and your
sign-off. Nothing is built before you approve the plan (the spec).

```mermaid
flowchart TD
  A["You: open a stage"] --> B["Agent writes BRIEF.md<br/>with a Done when check"]
  B --> C["Design talk with you;<br/>you approve the spec"]
  C --> D["Work: the agent alone,<br/>or a team if you ask"]
  D --> E{"Done when check<br/>passes?"}
  E -- no --> D
  E -- yes --> F["close stage: checklist,<br/>your sign-off"]
  F --> G["Stage frozen: record written,<br/>finished branches cleaned up"]
  G --> A
  D -. "long session" .-> H["get ready for compact:<br/>handoff file, then /compact"]
  H -.-> D
```

When a long session fills the agent's context, say "get ready for compact": the
agent writes a handoff file and picks up from it after `/compact`.

**Light or full mode.** Full mode has stage folders and the close checklist.
Light mode keeps the ledger, teams and critics but drops the stage paperwork,
for small repos. Say "upgrade to full mode" (command `rk-upgrade`) to turn light into full. More on stages, teams and
long sessions: [guide/workflow.md](guide/workflow.md).

## How a team works

You call a team only when you want one; otherwise the agent works with you
alone. Say "get a team for <task>" (command `team <task>`), or set the size yourself:
`team juniors=2 critics=1 <task>`.

```mermaid
flowchart TD
  U["You: ask for a team"] --> L["Lead: goal, work items,<br/>team size (you confirm)"]
  L -.-> A["Architect (Fable, optional):<br/>one design file"]
  L --> W["Workers: juniors (Haiku),<br/>seniors (Sonnet), experts (Opus)"]
  A -.-> W
  W --> R["Report files +<br/>short message to the lead"]
  R --> C["Critics (Opus)<br/>review the result"]
  C --> Q{"Problem<br/>found?"}
  Q -- yes --> F["The worker fixes it"]
  F --> C
  F -. "still failing<br/>after two fixes" .-> Y["Lead asks you"]
  Q -- no --> I["Lead integrates,<br/>checks, reports to you"]
```

The lead is your main session: it plans, writes the briefs and reports back.
Workers write their results to files, so long output never fills the lead's
context. Critics only review; the worker who made a mistake fixes it.
A team uses much more of your plan's usage than working alone, since every
teammate is its own session: call one for big or risky jobs.

The models in the diagram are the Claude Code defaults. The `Tier` lines in the
`AGENTS.md` appendix set the CLI, model and effort per role, for example
`Tier senior: claude, sonnet, effort high`; `rk init` writes these, and
`rk task-brief` prints the tier it uses. Codex, opencode and Mistral Vibe have no
defaults: add your own lines (`rk guide setup`), or Codex picks the model and the
other two use the session's. Briefs for teammates come from
`rk task-brief T-n --to NAME`, which writes the brief into the team report folder
(the stage's `notes/team/`, or `pm/logs/team/` outside a stage). Roles and tiers: [guide/workflow.md](guide/workflow.md).

## Plain shell

Outside Claude Code, Codex, opencode and Mistral Vibe the harness is `none`: no hooks run, so
every guard is advisory. `RK_HARNESS=none` tells rk which harness it runs in; inside Claude
Code the plugin's hooks still run and refuse as before. The rules name six verbs
(ASK, SPAWN, MESSAGE, ROSTER, DONE, WAIT); `rk caps` prints how each one is done
in the current harness, and `rk guide <topic>` prints the long texts.

## Where things are kept

Everything lives in the `pm/` folder of your repo and its record is committed
with it, unless you chose local-only `pm/` at the setup. The ledger is the only source
of truth; the rest is read from it.

```mermaid
flowchart LR
  U["You"] -->|"decide, ask"| L["Lead + teammates"]
  L -->|"logs work"| R["rk"]
  R -->|"appends"| LG[("pm/ledger.jsonl")]
  LG -->|"rebuilt on change"| IX[("search index")]
  IX -->|"search; hooks bring back<br/>your key decisions"| L
  LG -->|"read only"| V["Viewer"]
  U -->|"browse, notes,<br/>suggestions"| V
  V --> NI[("your notes and<br/>suggestions")]
  NI -->|"read by the agents"| L
```

The rest of `pm/`: `stages/` (one folder per stage), `handoffs/` (work
packages and compaction handoffs) and `waste/` (files the agents threw away;
you empty it). Agents write the ledger only through `rk`; a hook blocks hand
edits. Every write prints a receipt such as
`logged D-7: Use a quadratic drift model (stage S-2)`. The full folder map is in
[guide/ledger-and-viewer.md](guide/ledger-and-viewer.md).

You can work on one project from two computers, with git or in a cloud folder. When both
logged something before a sync, `rk` puts it together and deletes nothing:
[Two computers](guide/ledger-and-viewer.md#two-computers).

The kit's own layout (for contributors, see [guide/development.md](guide/development.md)):
`adapters/plugin/` is the plugin for Claude Code, Codex, opencode and Mistral Vibe (hooks,
skills, agents; one manifest folder for each of the first two, one
JavaScript file for opencode, a root `plugin.json` and a hooks file for Vibe); it calls `rk`. `src/research_kit/` is the `rk` package: its scripts,
the `AGENTS.md` and kind templates, the guide texts that `rk guide` prints, and
the capability files for each harness. research-kit-lit's Zotero skill and agent
are in the plugin now; its preflight script is in rk's `tools/`.

## The viewer

Say "open the ledger viewer" (command `rk-viewer`), or run `rk ui` from the repo root in your own terminal:
that works with every tool. Your browser opens a page on your own machine that shows
the ledger live.

![The list with the pane of a running task: its description, commit, changed file, your note and the agent's answer](assets/entry-detail.png)

- **Catch up on the overview.** The viewer opens on it: what you were on, what
  happened since your last visit, the next step, what waits for you, and how many
  questions you put off. Below, the stages on a time line, each folded to its title and
  one line, with a bar that stays in place to filter them, turn the order round, open all
  or fold all. An opened stage says why it was opened, what it brought, what changed its
  course; its last line opens the way from each decision to its work, its commits and how
  that was checked. The details pane of a stage shows the same.
- **See what runs and what waits for you** (questions only you can answer,
  shown as deferred). Board, list, stages and timeline tabs; filters, with exact
  fields for a commit, a file, a linked entry and dates under "More filters";
  the search field and Ctrl/Cmd-K propose entries while you type an id or a question,
  and the tab behind shows what they found.
- **Open an entry.** Its description, full history, linked entries and, for
  code work, the git diff of its commits.
- **Follow a decision.** An entry's "trace" link shows why it exists on the left
  and what came of it on the right. Each task there says who built it and who checked it.
- **Leave notes for the agents.** Notes go both ways: you leave a note on an
  entry now, agents see it when they open that entry or list notes, and may add
  their own.
- **Suggest work.** The inbox tab takes a suggestion; the lead turns it into a
  ledger entry.

![The overview's time line of stages: one opened with why it was opened and what it brought, the others folded](assets/stages.png)

![The trace of a decision: the debt and the older decision behind it, and the tasks, checks and later decision that came of it](assets/trace.png)

The viewer never writes the ledger. It listens on 127.0.0.1 only but has no
login: anyone logged in to this machine can reach it while it runs
([guide/safety.md](guide/safety.md)). Say "stop the viewer" to end it, or press
Ctrl-C in the terminal it runs in.

## Commands

Plain words work in every tool ("sync the rule files", "close stage"). To start a
command by its name, for example `rk-sync`:

| Tool | Type |
|---|---|
| Claude Code | `/rk-sync`; if another command has that name, `/research-kit:rk-sync` |
| Codex | `$`, then pick it from the list (or `/skills`) |
| opencode | `@rk-sync` (or `/skills`, then pick it) |
| Mistral Vibe | `/research-kit:rk-sync` |

Words after the name go with it, such as `stop` after `rk-viewer`.

| Command | Does |
|---|---|
| `rk` | Menu: shows what you can do in this repo now. Start here. |
| `rk-init` | Sets up a repo: kinds, mode, who commits. |
| `rk-add-kind <kind>` | Adds another project kind. |
| `rk-upgrade` | Turns light mode into full mode. |
| `rk-sync` | Updates `AGENTS.md` and the kind files after a kit update. |
| `rk-migrate` | Brings a ledger from rk 0.2.x up to date: shows what is missing, then fills in the parts you pick. |
| `rk-close` | Closes a stage (full mode) with the checklist and your sign-off. |
| `rk-doctor` | Checks the ledger and its file references (read-only). |
| `rk-viewer`, `rk-viewer stop` | Starts or stops the viewer. |
| `s-comp prepare`, `s-comp resume` | Handoff before and after `/compact`. |
| `team <task>` | Runs a task with a team. |

In a terminal, `rk` itself has commands for reading the record yourself, and for
the team and the harness:

| Command | Does |
|---|---|
| `rk list` | The open list: what runs, what is open, what waits for you. |
| `rk show T-3` | One entry with its description and history. |
| `rk find drift model` | Ranked search by words (and by meaning, if turned on). |
| `rk inforce` | The decisions still in force ("in force": not replaced by a newer one). |
| `rk story` | What you were on, the next step, and how the project evolved, stage by stage. |
| `rk trace a1b2c3d` | Why a commit, a file or an entry exists, and what came of it. |
| `rk trail` | What the record lacks: commits that name no task, decisions not carried out yet. |
| `rk caps` | Which agent tool rk runs in here, and how each rule and guard works there. |
| `rk guide [<topic>]` | The long texts the rules point at; no topic lists them. |
| `rk handoff snapshot` | Writes the compaction state file by hand. |
| `rk task-brief T-3 --to jr1` | Writes one task's brief for a teammate into the team report folder. |
| `rk run -C wt -- python3 plot.py` | Runs one command, any line a teammate is refused, reads included (`rk run -- sh -c '<line>'`), under an OS sandbox: in a task worktree (`-C` names it, else the current folder's) it can write only there and in the shared temp folders, elsewhere only in the temp folders (on Linux it can still change permissions and times of other files: chmod, touch); it can reach no daemon and no network, no DNS on Linux (pip installs, ssh, podman, tmux fail with "Operation not permitted": those go to the lead, an install on to you); Python's multiprocessing Manager fails too, on Linux with Python 3.14+ also the default process pool; signals stay open (macOS, Linux 6.7+). |

The agents log and close entries with the rest; every command has `--help`.
All of them: [guide/ledger-and-viewer.md](guide/ledger-and-viewer.md) and
[guide/decisions-and-search.md](guide/decisions-and-search.md).

## Project kinds

| Kind | For | Core idea |
|---|---|---|
| `paper` | writing a research paper | literature pipeline, writing stages, citation rules |
| `software` | apps, libraries, tools | spec and failing test first, tests never weakened |
| `reverse-eng` | reimplementing a closed driver or protocol | capture first, a written protocol, replay tests |
| `experiment` | measuring on a rig, instrument or simulator | agents never touch hardware unless you say so |
| `thesis` | assembling a thesis | the paper kind plus evidence carried over from earlier projects |

One repo can mix kinds; stages of different kinds can run side by side.
Papers and Zotero: [guide/papers.md](guide/papers.md).

## Safety

A hook blocks delete commands (`rm`, `git rm`, `git clean` and many more).
Unwanted files are moved to `pm/waste/` with a ledger row instead, and you empty
that folder yourself. Details:
[guide/safety.md](guide/safety.md).

## Guide

- [Install and update](guide/install.md): pipx, Windows, updates, meaning-based search.
- [Stages, teams and long sessions](guide/workflow.md): the stage cycle, the close checklist, team roles, compaction.
- [Ledger and viewer](guide/ledger-and-viewer.md): the `pm/` folder, entry types, all `rk` commands, the viewer.
- [Decisions and search](guide/decisions-and-search.md): what the hooks show the agent, pinning, search, story.
- [Papers and Zotero](guide/papers.md): the paper kind, the research-skills plugin, Zotero setup.
- [Safety](guide/safety.md): what is blocked, the waste folder, the viewer's reach.
- [Development](guide/development.md): repo layout, tests, the release gate.
