# Decisions and search

[Back to the README](../README.md)

Your decisions are only useful if the agent sees them at the right moment.
The hooks put them in front of it, and its rules tell it to search the ledger before
it asks you something, starts a task or makes a plan.

## What counts as a decision

A decision is something that still counts or explains something later. The test:
would someone asking in three months "why is it like this?" need it? "Store the
readings as Parquet" is one; so is every release and every sign-off.

Everything else you say about the work, such as "compact first", is an **event**:
one line, kept in the record but left out of `rk find`. A question or a mere "yes
please" is not logged. What you ask for and the agent does not do at once is to
become a task, so that no order gets lost. The agent names the events it logged in
one line at the end of its answer. If you disagree, say so:
an event can be made a decision and the other way round, and it keeps its number.

## What the agent is shown, and when

| Moment | What the hooks add |
|---|---|
| Session start | the list of your corrections (what you had to say about how agents work here), the open list, where the session stands (stage, running tasks, what waits for you), then the pinned decisions and the claimed stage's |
| After a compaction | the same, plus the decisions this session logged before the compact |
| A prompt of yours | up to three decisions in force, only on a strong match: you name the decision (`D-7`) or a file it carries, or your words fit it closely. Otherwise nothing |
| A question the agent asks you (Claude Code, opencode, Mistral Vibe) | no record. If the agent has not searched the ledger since your last message, its question is held back once: it is told to search and to put the result into the question, "Looked up: D-7" or "Looked up: nothing found" |
| The first edit of a file (Claude Code, opencode) | decisions in force that carry the file as `--ref`; its name in the title is not enough. Also pinned ones linked to an entry that names it |

Mistral Vibe has all rows but the last, Codex the first three: there only the rules
tell the agent to search before a question. A question it writes as plain text,
without its question tool, is never held back.

A decision is shown once per session. Only a pinned one comes back: when the agent
first edits a file it belongs to, at most every 30 minutes. Matching is by words.
`rk brief` and `rk focus` print what a session start would show.

**Pin your standing rules.** Of the decisions in the start block the pinned ones come
first, after the list of your corrections; with none pinned it shows the newest ones,
which is mostly noise. `rk pin --suggest`
lists candidates (read them first), `rk pin D-4 --note "<why>"` pins,
`rk unpin D-4` clears it.

## Find things

```
$ rk find drift model          # first lines of the output
D-7 in-force 1.00 Use a quadratic drift model [S-2]
D-5 superseded 0.88 Use a linear drift model [S-2]
T-3 running 0.80 Fit the temperature drift model per buoy [S-2]
```

- `rk find TEXT` ranks entries by word stems; the number is a rank relative to
  the first hit, not a confidence (`--type`, `--stage`, `--json`, `--explain`).
  Events are left out; a last line says how many match (`--type event` shows them).
- `rk inforce` lists the decisions in force, pinned first; `--file PATH` those
  that name a file or are linked to a task that changed it.
- `rk search TEXT` is a plain substring match, newest first.

## The project story

- `rk story`: what you were on, what happened since your last visit to the viewer, the
  next step, what needs you, and how many questions you put off; then a chapter per
  stage: why it was opened, what it brought, what changed its course. `--stage S-2` adds
  the way from its decisions to the proof, `--full` shows everything, `--format html`
  makes one page to save. The viewer's status page tells the same, with what needs
  you first. `rk set D-12 --milestone 1.0` marks a release in it.
- `rk trace D-5`: what led to an entry and what came of it (here: superseded
  by D-7). `rk trace calib/drift.py`: the tasks that changed a file and the
  decisions behind them. `rk trace a1b2c3d`: the same for a commit.

## Meaning-based search (optional)

Off unless you turn it on. It adds meaning to `rk find` and to the viewer's
search, so a question finds a decision that shares no word with it; the hooks
stay word-based.
Install the `semantic` extra ([install.md](install.md)), then in the project:

- `rk semantic on` downloads a small English model once per machine (about
  25 MB, checked by SHA-256, runs on the CPU), writes `"semantic"` into
  `pm/config.json` and embeds every entry. Nothing else opens a connection: rk
  turns off the usage reports of the runtime (onnxruntime).
  If you commit `pm/config.json`, meaning search is on for every clone, and
  each clone then needs the extra and `rk semantic on`.
- `rk semantic status` shows the setting, the model, the vectors, the packages.
- `rk semantic off` turns it off; the model stays for a quick `on`.

With meaning on, `rk find` always lists the nearest entries, even for an
off-topic query. If anything is missing it gives the word answer, and
`--explain` says why.

## Switches and cleanup

`RK_RECALL=off` (or `"recall": "off"` in `pm/config.json`) stops the records on your
prompts and on file edits, and no question is held back any more; the session start
block stays. `RK_INDEX_DIR` and `RK_MODEL_DIR` keep the index or the model files in
another folder.

The index in `pm/.index/` is rebuilt from the ledger whenever it changes, so
deleting it loses nothing that matters (`rk index status|rebuild|drop`). To
remove meaning-based search: `rk semantic off`, then delete the model folder
(`research-kit/models/` in your user data folder, or `$RK_MODEL_DIR`).
