# research-kit

Built with AI assistance (Claude Code).

research-kit is a set of Claude Code plugins for research projects: papers,
research software, experiments, driver reverse engineering and theses. It gives
the agent a working method, lets you call a team of agents when a job is big,
and keeps one record of every task and decision that you can browse in your
browser.

![The viewer's board for a demo project: running, open, staged, planned, deferred and done entries](assets/board.png)

License: MIT (see `LICENSE`).

## What it does

- **Rules for your kind of project.** One short rule file per kind (paper,
  software, experiment, ...) on top of a shared process file, `AGENTS.md`.
- **Agent teams on request.** `/team <task>` splits a job across workers on
  three model tiers; critics review the result before you see it.
- **One project record.** Tasks, decisions and open questions go into one
  ledger file, written only through the `rk` command.
- **A viewer.** A local web page shows the ledger as a board, a list, stages
  and a timeline, and lets you leave notes the agents read.
- **Memory and safety.** Hooks bring your earlier decisions back to the agent
  when they matter, carry work across context compaction, and stop agents from
  deleting files.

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
/plugin install research-kit-lit@research-kit     # optional, for Zotero users
```

`/team` needs Claude Code's agent teams. Add this to `~/.claude/settings.json`
(merge it into an existing `env` block):

```json
{ "env": { "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1" } }
```

Restart Claude Code and check with `rk --version`. pipx, Windows, updates and
the optional meaning-based search: [guide/install.md](guide/install.md).

## Start a project

1. Open Claude Code in your project folder (it must be a git repo) and type
   `/rk-init`. Pick the kinds, `full` or `light` mode, and who commits.
2. Start a new session so the rules load.
3. Open a piece of work: say "open stage: calibration".
4. Work with the agent alone, or type `/team <task>` for a team.
5. When the work is done, say "close stage" (or `/rk-close`).

Not sure what to do next? Type `/rk`: it shows the options for the state your
repo is in.

## How a stage runs

A stage is one piece of work, such as "literature scan" or "calibration code".
It has its own folder, a brief with a **Done when** check, and ends with your
sign-off. Nothing is built before you approve the spec. When you say "open
stage: calibration", the agent runs:

```
rk add stage software-calibration --open --desc "Correct the sensor drift."
```

```mermaid
flowchart TD
  A["You: open a stage"] --> B["Agent writes BRIEF.md<br/>with a Done when check"]
  B --> C["Design talk with you;<br/>you approve the spec"]
  C --> D["Work: the agent alone,<br/>or /team if you ask"]
  D --> E{"Done when<br/>passes?"}
  E -- no --> D
  E -- yes --> F["/rk-close: checklist,<br/>your sign-off"]
  F --> G["Stage frozen: record written,<br/>finished branches cleaned up"]
  G --> A
  D -. "long session" .-> H["get ready for compact:<br/>handoff file, then /compact"]
  H -.-> D
```

Every decision you make along the way is logged in the ledger, so a later
session (or a later you) can look up why something is the way it is.

**Light or full mode.** Full mode has stage folders and the close checklist.
Light mode keeps the ledger, teams and critics but drops the stage paperwork,
for small repos. `/rk-upgrade` turns light into full.

More on stages, teams and long sessions: [guide/workflow.md](guide/workflow.md).

## How a team works

You call a team only when you want one; otherwise the agent works with you
alone. Type `/team <task>`, or set the size yourself:
`/team juniors=2 critics=1 <task>`.

```mermaid
flowchart TD
  U["You: /team task"] --> L["Lead: goal, work items,<br/>team size (you confirm)"]
  L -.-> A["Architect (optional):<br/>one design file"]
  L --> W["Workers: juniors (Haiku),<br/>seniors (Sonnet), experts (Opus)"]
  A -.-> W
  W --> R["Report files +<br/>short message to the lead"]
  R --> C["Critics (Opus): a standing critic<br/>+ a fresh one each round"]
  C --> Q{"Blocking<br/>finding?"}
  Q -- "yes, rounds 1-2" --> F["Owners fix"]
  F --> C
  Q -- "still after 2 rounds" --> Y["Lead asks you"]
  Q -- no --> I["Lead integrates,<br/>checks, reports to you"]
```

The lead is your main session: it plans, writes the briefs and reports back.
Workers write their results to files, so long output never fills the lead's
context. Critics only review; the worker who made a mistake fixes it.

## Where things are kept

Everything lives in the `pm/` folder of your repo. The ledger is the only source
of truth; the rest is read from it.

```mermaid
flowchart LR
  U["You"] -->|"decide, ask"| L["Lead + teammates"]
  L -->|"rk add / close / set"| R["rk"]
  R -->|"appends"| LG[("pm/ledger.jsonl")]
  LG -->|"rebuilt on change"| IX[("search index<br/>pm/.index/")]
  LG --> ST["pm/STATUS.md<br/>(open list)"]
  IX -->|"hooks: pinned decisions,<br/>matching records"| L
  IX -->|"rk find, rk inforce"| L
  LG -->|"read only"| V["Viewer (rk ui)"]
  U -->|"browse, notes,<br/>suggestions"| V
  V --> NI[("your notes and suggestions<br/>pm/viewer-notes.jsonl, pm/inbox.jsonl")]
  NI -->|"rk note list, rk inbox take"| L
```

```
pm/
  ledger.jsonl     every task, decision, open question and stage (append-only)
  STATUS.md        the open list, rebuilt after every write
  stages/          one folder per stage: BRIEF.md, deliverables/, notes/, code/
  handoffs/        work packages and compaction handoffs
  waste/           files the agents threw away; you empty it
```

Agents write the ledger only through `rk`; a hook blocks hand edits. Every
write prints a receipt such as `logged D-7: Use a quadratic drift model`. The
full folder map is in [guide/ledger-and-viewer.md](guide/ledger-and-viewer.md).

## The viewer

Type `/rk-viewer` (or run `rk ui`). Your browser opens a page on your own
machine that shows the ledger live.

![A running task in the detail pane: its description, your note, an agent's note and its history](assets/entry-detail.png)

- **See what runs and what waits for you.** Board, list, stages and timeline
  tabs; filter by status, type, stage or owner; Ctrl/Cmd-K finds any entry.
- **Open an entry.** Its description, full history, linked entries and, for
  code work, the git diff of its commits.
- **Talk to the agents without a session.** Leave a note on an entry; agents
  read your notes and answer with their own.
- **Suggest work.** The inbox tab takes a suggested task, debt, open question
  or fetch; the lead turns it into a ledger entry.
- **Read the project story.** The story link shows stages, decisions and
  releases as one page.

![The stages tab: a closed, an open and a planned stage, and a decision that replaced an older one](assets/stages.png)

The viewer never writes the ledger. It listens on 127.0.0.1 only.
`/rk-viewer stop` ends it.

## Commands

Slash commands (if a short name clashes, the full name
`/research-kit:<name>` always works):

| Command | Does |
|---|---|
| `/rk` | Menu: shows what you can do in this repo now. Start here. |
| `/rk-init` | Sets up a repo: kinds, mode, who commits. |
| `/rk-add-kind <kind>` | Adds another project kind. |
| `/rk-upgrade` | Turns light mode into full mode. |
| `/rk-sync` | Updates `AGENTS.md` and the kind files after a kit update. |
| `/rk-close` | Closes a stage with the checklist and your sign-off. |
| `/rk-doctor` | Checks the ledger and its file references (read-only). |
| `/rk-viewer`, `/rk-viewer stop` | Starts or stops the viewer. |
| `/s-comp prepare`, `/s-comp resume` | Handoff before and after `/compact`. |
| `/team <task>` | Runs a task with a team. |

`rk` commands you will see the agents run, or run yourself:

| Command | Does |
|---|---|
| `rk list` | The open list: what runs, what is open, what waits for you. |
| `rk show T-3` | One entry with its description and history. |
| `rk find drift model` | Ranked search by words (and by meaning, if turned on). |
| `rk inforce` | The decisions that are in force now. |
| `rk add task "Plot residuals" --note "one panel per buoy" --desc "Plot the residuals per buoy."` | Logs a task. |
| `rk add decision "Use Parquet" --owner user --desc "Readings are stored as Parquet."` | Logs a decision. |
| `rk close T-3 --note "fit done" --desc "The drift fit runs for all buoys."` | Marks a task done. |
| `rk pin D-4` | Makes a decision a standing rule, shown at every session start. |
| `rk story` | How the project evolved, stage by stage. |
| `rk doctor` | Checks the ledger, folders and git. |
| `rk ui` | Starts the viewer. |

Every command has `--help`. The full list: [guide/ledger-and-viewer.md](guide/ledger-and-viewer.md)
and [guide/decisions-and-search.md](guide/decisions-and-search.md).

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
