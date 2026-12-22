# Ledger and viewer

[Back to the README](../README.md)

## The pm/ folder

```
pm/
  README.md            the project's index: stages, key numbers, what not to quote  committed
  ledger.jsonl         tasks, decisions, open questions, stages (append-only)       committed
  STATUS.md            the open list, rebuilt after every write                    ignored
  config.json          settings rk reads, there once one is set                    committed
  viewer-notes.jsonl   your notes from the viewer (append-only)                    ignored
  inbox.jsonl          your suggestions from the viewer                            ignored
  sessions/            records.jsonl: each session's tool, id, transcript path
                       (written by the hooks)                       ignored (own .gitignore)
  .index/              search index, rebuilt from the ledger        ignored (own .gitignore)
  living/              GOALS.md and other files edited in place                    committed
  kinds/               the active kind rule files (replaced on sync)               committed
  stages/NN-kind-topic/  BRIEF.md README.md LEDGER.md deliverables/ notes/ code/   committed
                       chat/ (session transcripts)                                 ignored
  handoffs/open/ done/ work packages for later sessions                            committed
  handoffs/compact/    compaction handoffs and state files                         ignored
  logs/                run logs; team/ = reports outside a stage                   committed
  reviews/ scratch/ waste/  old reviews; throwaway work; discarded files           ignored
```

The setup (`rk init`) adds the other "ignored" paths to `.gitignore` and tells git to merge
the ledger line by line, so branch merges do not conflict. **Local-only `pm/`**
(a yes at the setup) keeps all of `pm/`, the ledger included, plus `AGENTS.md`
and `CLAUDE.md` out of git through `.git/info/exclude`. That file hides only
files not yet in git, so an existing repo switches only once `pm/` is untracked.
The policy where each session commits in its own worktree (`integrator
commits`) needs it.

## Entries

| Type | Id | For |
|---|---|---|
| task | `T-12` | a piece of work with an owner |
| decision | `D-7` | something decided, with who decided it |
| deferred | `DF-1` | a question or blocker, often waiting for you |
| debt | `DB-3` | a known shortcut to fix later |
| fetch | `F-1` | something to get: a paper, a manual, data |
| handoff | `H-2` | a work package for a later session |
| stage | `S-2` | a stage (see [workflow.md](workflow.md)) |

Statuses: `open`, `running`, `staged` (done on a branch, not merged yet),
`done`, `dropped`, `shelved` (known, not planned now), `superseded` (a
decision replaced by a newer one), and for stages `planned`. Each entry has a
title, a description for people (`--desc`, required) and an agent trace
(`--note`). Every write prints a receipt and records the kit version, the tool
(harness) and the session id.

## rk commands

Every ledger command takes `--repo DIR`. Every command has `--help` and takes
`--who NAME` after its name (`note add`, `inbox take` and `inbox dismiss`: after that
word); one that logs nothing ignores it.

```
# log and change entries
rk add task "Plot residuals" --note "one panel per buoy" --desc "Plot the residuals per buoy."
rk add decision "Use Parquet" --owner user --desc "Readings are stored as Parquet."
rk add stage paper-draft --desc "Write the methods paper."       # planned; --open opens it now
rk start T-4                         # open -> running
rk staged T-5 --note "branch t/T-5" --desc "Tests pass on the branch."
rk land T-5 --note "merged"          # staged -> done
rk close T-4 --note "plots done" --desc "Residual plots for all buoys."
rk drop | shelve | reopen ID ...     # with --note (drop and shelve also --desc)
rk set T-4 --owner sr2               # edit fields; --ref-drop removes a wrong file reference
rk supersede D-5 "Use a quadratic drift model" --owner user --desc "The residuals curve."

# read
rk list                              # the open list; --all, --status S, --stage S-n, --json
rk show T-4 D-7                      # entries with history and notes; rk recent: newest events

# stages
rk stage-open S-3 | stage-claim S-2 | stage-unclaim S-2 --note N | stage-rename S-2 kind-topic
rk stage-sessions S-2                # its sessions and teammates, transcript paths
rk stage-close S-2 --sign-off D-9    # the last step of the close checklist
rk teardown --stage S-2 [--run]      # remove finished worktrees and branches, plan first

# maintenance
rk doctor [--stage S-2]              # read-only check; exit 1 on a HARD finding
rk reref OLD NEW                     # fix references after you moved a file by hand
rk render                            # rebuild pm/STATUS.md
rk import FILE.jsonl --dry-run       # bring in history from an older system
```

A `--ref` must name a file in the repo (URLs, `doi:` and `arXiv:` pass).
Search, pins and the project story are in
[decisions-and-search.md](decisions-and-search.md).

## The viewer

`rk ui`, run from the repo root in your own terminal, starts it in every tool's
project and opens your browser on
`http://127.0.0.1:8765/` (the next free port up to 8774 if that one is taken;
`--port N`, `--no-open`, `--repo DIR`); Ctrl-C ends it. Or say "open the ledger
viewer" (command `rk-viewer`) and the agent starts it: Codex asks you to approve that,
since its sandbox lets no command listen on a port, and in opencode it may go on after
the session. It reads the ledger fresh on every request.

- **Tabs.** List, board, stages, timeline, notes and inbox. The board columns
  can be dragged into your order. The stages tab shows one block per stage
  with its cards, plus a backlog block.
- **Detail pane.** Click an entry: description, history, links, notes, and a
  **Diff** tab with the git patches of its commits or branch.
- **Notes.** Add a note on any entry. Agents read them with `rk note list`
  and answer with `rk note add "<text>" --link T-4 --who exp1`. You can edit
  and remove your notes; nothing is ever deleted from the file.
- **Inbox.** Suggest a task, debt, open question or fetch. While one waits,
  every `rk` call reminds the agent; the lead adds it with `rk inbox take I-1`,
  or dismisses it after your yes.
- **Story.** The story link opens `rk story` as a page (`/story`).

Notes and suggestions are information for the agents, never orders.
`rk ui --status` lists running viewers; "stop the viewer" ends the one this session
started. For your Claude Code status line, add the output of `rk ui --statusline` to
your status line command: a clickable `🔍rk:<port>` while a viewer of the
current repo runs, nothing otherwise. Who can reach the viewer:
[safety.md](safety.md).
