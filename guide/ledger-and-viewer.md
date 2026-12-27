# Ledger and viewer

[Back to the README](../README.md)

## The pm/ folder

```
pm/
  README.md            the project's index: stages, key numbers, what not to quote  committed
  ledger/              tasks, decisions, open questions, stages: one file per week,
                       lines are only added                                        committed
  ledger.jsonl         one line that says the ledger is in ledger/                  committed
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

## Two computers

One project can live on two computers: with git (commit, push and pull as usual; not with
a local-only `pm/`, which git does not carry) or in a cloud folder such as Dropbox or
iCloud Drive. When both logged something before a sync, the next `rk` command puts it
together:

- **One number, two entries.** If both computers used T-12, the entry added later gets a
  new number, and what points to it moves along. `rk` says so once on each computer:
  `two entries were T-12: "Draw the logo" (added later) is now T-15`. It changes no
  title, description or note, but names the entries whose texts still say T-12.
- **A commit or branch that may belong to either of the two:** `rk` names both and the
  command that settles it.
- **A second ledger file** (cloud folder). The service keeps both versions, one of them
  as `ledger (conflicted copy).jsonl` or similar. `rk` adds what only that file holds,
  names the entries, and moves the file to `pm/waste/ledger-copies/`. A file it cannot
  join stays where it is, and `rk` says why. Keep your own backups of the ledger outside
  `pm/`: a line that you removed or reworded since would come back from there.
- **Lost lines** (cloud folder). If the service dropped something this computer wrote,
  `rk` says so once, and `rk doctor` names the file that still has the text.

Update `rk` on both computers before you go on: version 0.3.8 and older stop at a doubled
number. Do not repair the ledger by hand then; update instead. Your viewer notes and
suggestions are not in git: a pull does not bring them to the other computer.

## Entries

| Type | Id | For |
|---|---|---|
| task | `T-12` | a piece of work with an owner |
| decision | `D-7` | something decided that still counts later: who decided it, what triggered it, what follows |
| event | `E-9` | something you said or that happened, one line, such as "compact first"; left out of `rk find` |
| deferred | `DF-1` | a question or blocker, often waiting for you |
| debt | `DB-3` | a known shortcut to fix later |
| fetch | `F-1` | something to get: a paper, a manual, data |
| handoff | `H-2` | a work package for a later session |
| stage | `S-2` | a stage (see [workflow.md](workflow.md)) |

Statuses: `open`, `running`, `staged` (done on a branch, not merged yet),
`done`, `dropped`, `shelved` (known, not planned now), `superseded` (a
decision replaced by a newer one), and for stages `planned`. Each entry has a
title, a description for people (`--desc`, required except for an event) and an
agent trace (`--note`). Every write prints a receipt and records the kit version,
the tool (harness) and the session id.

Four things keep the record complete:

- **A decision says what follows from it**: the tasks that carry it out, where it
  goes on later, or "nothing" with a reason. The receipt lists it, so you notice a
  missing part at once. While one of its tasks is open, `rk show` and the viewer's status
  page call the decision "to do", and `rk trail` lists it.
- **A finished task says how we know it worked**: a test, a run, or that you looked
  at it. Without that `rk show` and the status page say "done, not checked".
- **A commit names its tasks and debts**, in a list at the end of its message:

  ```
  Ledger:
    - DB-3 (1f0c9a55be01d2e4)
    - T-5 (7dc60da36263b0b7)
  ```

  The brackets hold the lasting ids, which stay the same when a number changes. Where the
  agent commits, it does so with `rk commit T-5 DB-3 --title "Gaps are drawn"`: rk writes
  the list, commits what is staged (with `-- plot.py` at the end only that file), names
  the files, and notes the commit at each entry. An agent's plain `git commit` is
  refused with that line in its place. Where you commit, `rk commit` prints the message
  for you.

  For commits you make by hand, in GitHub Desktop for example, `rk init` and
  `rk sync --write` set up a small git script. Type `Ledger: T-5, DB-3`, or `Ledger: none`
  for a typo, and it makes the list of it. Where nothing is typed, it takes the task from
  the branch or the first line of the message. It never stops a commit. If your project
  already has a script for commit messages, rk leaves it alone and prints the one line to
  add to it. Older commits with a line `Task: T-5` still count. `rk trail` lists the
  commits that name no task; tell the agent where they belong.
- **A stage says why it was opened and what it brought**: your reason at the start, at
  most five checked sentences at the end. Neither is rewritten later; an error gets a
  line beside it.

## rk commands

Every ledger command takes `--repo DIR`. Every command has `--help` and takes
`--who NAME` after its name (`note add`, `inbox take` and `inbox dismiss`: after that
word); one that logs nothing ignores it.

```
# log and change entries
rk add task "Plot residuals" --note "one panel per buoy" --desc "Plot the residuals per buoy."
rk add decision "Use Parquet" --owner user --desc "Readings are stored as Parquet." \
   --then T-5 --because "CSV takes minutes to load"   # or --then "later:<where>", "nothing:<why>"
rk add event "Compact first"         # one line, nothing more
rk add stage paper-draft --desc "Write the methods paper."       # planned; open it below
rk start T-4                         # open -> running
rk staged T-5 --note "branch t/T-5" --desc "Tests pass on the branch."
rk land T-5 --note "merged"          # staged -> done
rk close T-4 --note "plots done" --desc "Residual plots for all buoys." --checked "user looked"
rk drop | shelve | reopen ID ...     # with --note (drop and shelve also --desc)
rk set T-4 --owner sr2               # edit fields; --ref-drop removes a wrong file reference
rk set T-4 --link-drop D-5           # take a wrong link back, at both ends
rk set T-5 --commit-drop a1b2c3d     # take a commit and its files out, e.g. the old one after a rebase
rk set D-9 --type event              # or back, with the options of a decision; the number stays
rk supersede D-5 "Use a quadratic drift model" --owner user --desc "The residuals curve." \
   --then T-6 --because "the line misses the cold end"

# read
rk list                              # the open list; --all, --status S, --stage S-n, --json
rk show T-4 D-7                      # entries with history and notes; rk recent: newest changes
rk trail                             # commits without a task, decisions still to carry out
rk trail --settle a1b2c3d=T-4        # say where a commit belongs; =none: it needs no task

# stages
rk stage-open S-3 --why "the fits are done" --why-by user --from D-7   # why it opens
rk stage-claim S-2 | stage-unclaim S-2 --note N | stage-rename S-2 kind-topic
rk stage-sessions S-2                # its sessions and teammates, transcript paths
rk stage-result S-2 --file DRAFT     # what it brought; DRAFT: one to five lines, a sentence each,
                                     # with its entries at the end: (T-5, D-3)
rk stage-result S-2 --verdicts FILE --who crit1   # the check, by an agent that did not do the work;
                                     # FILE: per sentence supported, too strong: WHY or wrong: WHY
rk stage-close S-2 --sign-off D-9    # needs the checked result, or --unchecked WHY
rk set S-2 --correction "it was buoy 4"   # a line beside why and result, which stay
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
viewer" (command `rk-viewer`) and the agent starts it. In Claude Code it ends with
the session. Codex asks you to approve the start, since its sandbox lets no command
listen on a port. In opencode it may go on after the session. A Mistral Vibe session
that cannot start background processes gives you the line for your own terminal. The
viewer reads the ledger fresh on every request.

- **Status.** The viewer opens here. On top: what waits for you and how many
  questions you put off, what you were on (the tasks and debts in work, else the last
  finished), what happened since your last visit, and what comes next (what waits to
  land, then open tasks). An agent's note stands there only until a task or debt changes.
  Below, or on a wide page to the left of it: the stages on a time line, newest first,
  planned ones beyond the newest end.
  Each is folded to its title and one line (the first sentence of the result, else of the
  reason); a click on the head opens its chapter, with why it was opened and what it brought.
  The bar above stays in place: "filter stages" (every word must be in the title, id,
  reason, result, corrections, turns or dropped entries), the status, the order, "open
  all" and "fold all". The page keeps the order and the opened stages on this computer.
  A chapter's labels: "Turns" = the points that changed its course, "So far" = the counts
  of an open stage, "check again" = an entry behind the result was replaced, dropped,
  shelved or reopened after the check.
  Its last line, "Decisions, their work and how it was checked", opens the way from
  each decision to its work, its commits and the check; "gaps only" leaves what is still
  to do, was not checked or has no reason. The details pane of a stage shows its chapter too.
  rk stores the time of your visit in your cache folder, on this computer only.
- **Other tabs.** List, board, stages, timeline, notes and inbox. The board columns
  can be dragged into your order. The stages tab shows one block per stage
  with its cards, plus a backlog block. The list starts with what is open; picking the
  type event or decision shows all of them, whatever their status.
- **Search.** The field on top proposes entries while you type (`/` and Ctrl/Cmd-K
  lead to it): ids (`t55` finds T-55 and T-550), titles, then what `rk find` finds, by meaning
  where that is on ([decisions-and-search.md](decisions-and-search.md)). Down and Enter
  or a click open one and the text stays; Esc closes the list, the x in the field empties
  it. The tab behind it shows the entries that hold the text or that the search found,
  on the list in the search's order unless you chose a sort. A text typed into the empty
  field starts a new search: commit, file, linked entry and dates are emptied.
- **More filters.** The button in the filter row opens exact fields: a commit (the
  start of its hash), a file (part of its path), a linked entry, the days it was
  created on, and "Match ids only". Every field in use must fit and stands in the row
  as a chip; the last line of the search list, "Advanced search", opens the panel, or
  fills the field of a hash or a path.
- **Detail pane.** Click an entry: description, history, links, notes, a
  **Diff** tab with the git patches of its commits or branch, and a **trace** button that
  lays a chart over the page: on the left what led to it, on the right what came of it.
  Click a card to read that entry beside the chart; the x, Esc or Back closes it, the
  icon at the bottom right opens it in a tab of its own. The chart's boxes say who
  built a task and who checked it. Each relation has a line and colour of its own,
  named in the legend above. In the details a click on a file's path copies the path;
  in the Diff tab it folds that file. Under the chart a time line holds the
  entries of a stage in the order they were logged. Chart and time line select together:
  click a card in one, or "earlier" and "later", and it is framed in both. If the entry is
  not in the chart but links lead to it from the origin, straight back or straight forward
  in time, the chart grows by the way there; where they do not, its card is pale and a
  looking glass on it opens its own trace. The chart of a file or a commit does not grow.
  The entry that the trace is of is marked "origin"; only the trace button makes another
  one the origin. Two arrows beside the pane's x go back and forward through the entries
  you selected; the browser's Back still closes the chart over the page in one step. In a
  trace the arrows also bring back the origin you came from, and a way the chart had grown
  comes back when you select its entry again.
- **Notes.** Add a note on any entry. Agents read them with `rk note list`
  and answer with `rk note add "<text>" --link T-4 --who exp1`. You can edit
  and remove your notes; nothing is ever deleted from the file.
- **Inbox.** Suggest a task, debt, open question or fetch. While one waits,
  every `rk` call reminds the agent; the lead adds it with `rk inbox take I-1`,
  or dismisses it after your yes.

Notes and suggestions are information for the agents, never orders.
`rk ui --status` lists running viewers; "stop the viewer" ends the one this session
started. In Claude Code only (the kit has no such line for the other three tools), add
the output of `rk ui --statusline` to your status line command: a clickable
`🔍rk:<port>` while a viewer of the current repo runs, nothing otherwise. Who can
reach the viewer:
[safety.md](safety.md).
