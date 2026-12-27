# Compaction: handoffs before and after a compact, and work packages

Use it when the user says "get ready for compact", "I'm stopping here" or
similar, when context is nearly full during multi-step or multi-agent work, when a
session starts from a context summary, or when the user asks "where did we leave
off?" after a break.
<!-- rk:for claude-code -->
Claude Code: `/s-comp prepare|resume` runs this guide.
<!-- /rk:for -->

Files and commits are the store. The summary is only an index that says where to look, and after a compact it is a hypothesis until checked.

Compaction can arrive unannounced, so the handoff file is kept current during the session. "Prepare" is a short verification pass, not the moment the file gets written.
<!-- rk:for claude-code -->
Claude Code compacts by itself, so nobody has to type `/compact`; never ask the user for it. It has two ways, and the hook's lines after the compact tell them apart:

- In the background, while you go on working: the newest messages, often more than a hundred, stay word for word. Only the start block is printed. Go on with your work; no Resume steps, no rereading of the handoff file.
- With a pause (after a long break, or a typed `/compact`): only a few messages stay. The line "[surviving-compaction] Context was just compacted" is printed: run the Resume steps. It is also printed when the hook cannot tell which way it was.

A teammate or subagent reads its own order (its brief) again after a compact, never the lead's handoff file, and runs no Resume steps.
<!-- /rk:for -->

## The handoff file

<!-- rk:for claude-code codex none opencode -->
One file per session, named `handoff-<YYYY-MM-DD>-<token>.md`. The token names the session, so sessions that share a repo never overwrite or read each other's file: the code of the stage the session claims (`03b`), else the first 8 characters of its session id (an opencode id, `ses_...`, gives its last 8); with a ledger `rk token` prints it (it changes after a `stage-claim`: write the next file under the new token). With a `pm/` folder the file goes in `pm/handoffs/compact/`, the only folder rk searches there; without `pm/`, in the folder the project names for session notes (ask once if it names none), at most four levels below the project root. rk picks the newest file with this session's token or sid8, else the newest without a token (an older kit's); a session with an id never takes a token-less one, and one in a linked worktree uses the main checkout's folder. The file is gitignored and never cited. Why: it is a memory aid, not a record. Every slot is REQUIRED; write "none" when empty.
<!-- /rk:for -->
<!-- rk:for vibe -->
One file per session, named `handoff-<YYYY-MM-DD>-<token>.md`. The token names the session, so sessions that share a repo never overwrite or read each other's file: the code of the stage the session claims (`03b`), else the first 8 characters of its session id; with a ledger `rk token` prints it (it changes after a `stage-claim`: write the next file under the new token). With a `pm/` folder the file goes in `pm/handoffs/compact/`, the only folder rk searches there; without `pm/`, in the folder the project names for session notes (ask once if it names none), at most four levels below the project root. rk picks the newest file with this session's token or sid8, else the newest without a token (an older kit's); a session with an id never takes a token-less one, and one in a linked worktree uses the main checkout's folder. The file is gitignored and never cited. Why: it is a memory aid, not a record. Every slot is REQUIRED; write "none" when empty.
<!-- /rk:for -->

```markdown
# Handoff <date>
## User rules (verbatim, safety rules first) and the ids of decisions logged this session
## Done                       (each line: what + commit hash or log file path)
## In flight                  (per agent: name, worktree/branch, brief file path,
                               last commit hash, uncommitted file count, last known state)
## Open questions for the user
## Instructions given to the user  (path of the file that holds them)
## Next step                  (one action, with its precondition)
```

In a repo with `pm/ledger.jsonl`, `rk handoff snapshot` writes `pm/handoffs/compact/auto-<UTC stamp>-<token>.md` (`rk list`, `rk recent -n 30`, `git status --short`), and the session start block after a compact names this session's newest one; a new session that claims no stage gets, at start, the newest handoff of each open stage with its take-over command (`rk stage-claim S-n`). The state file is machine-made, never edit it, and it does not replace the hand-kept file; a session with an id names only its own state file, never a token-less one, and in a linked worktree the handoff and state files are the main checkout's `pm/handoffs/compact/`, also when the worktree has a `pm/` of its own. Why: a compact nobody announced still leaves the ledger state on disk.
<!-- rk:for claude-code -->
Claude Code: the plugin's compact hooks (`hooks/rk-hook.sh`, running `rk hook`) write the state file before every compact and print the post-compact lines; nobody runs the snapshot by hand.
<!-- /rk:for -->
<!-- rk:for codex -->
Codex: the plugin's compact hooks (`rk hook`) write the state file before a compact and, when the session continues after it, print the pointer to this session's newest handoff. Codex takes no text from them for its own summary, so the pointer is all a compact carries. When the start block does not show after a compact, run `rk session-start --mode post` yourself.
<!-- /rk:for -->
<!-- rk:for opencode -->
opencode: the plugin's compact hooks (`rk hook`) write the state file before every compact and, once the compact is done, give you the pointer to this session's newest handoff; it stands until the next turn is over. When the start block or the pointer does not show after a compact, run `rk session-start --mode post` yourself.
<!-- /rk:for -->
<!-- rk:for vibe -->
Vibe: no hook runs at a compact. The plugin notices it at the user's next message: it writes the state file then, and puts the pointer to this session's newest handoff at the head of that turn. It cannot tell whether a compact was automatic. When your context starts with a summary before that (a compact in the middle of a turn), run `rk session-start --mode post` at once. When the start block or the pointer does not show after a compact, run it yourself too.
<!-- /rk:for -->
<!-- rk:for none -->
No hook runs here: run `rk handoff snapshot` yourself before a compact or a stop, and `rk session-start --mode post` when a session resumes.
<!-- /rk:for -->

## As you go

| When | Do |
|---|---|
| Spawning an agent | Save its brief to a file first; append every later clarification to that file |
| User decides something | In a repo with `pm/ledger.jsonl`, log it at once (`rk add decision "<title>" --owner user --desc "<for a human>" --then "<what follows>" --because "<the user's words>"`, core 5.3; `rk` = the installed command, or the line the session start block prints for it) and show the receipt. Without a ledger, quote it into the handoff file |
| User says something else about the work, a permission included | `rk add event "<one line>"` (not for a question or a mere reply); what you do not do on the spot becomes a task |
| User sets a rule | Quote it into the handoff file |
| A run proves something (tests, build) | Redirect output to a log file; put the path under Done |
| You give the user steps to follow | Write them to a file; chat only points at it |
| A question for the user comes up | Add it to Open questions |

## Prepare (user announces a compact, or context is nearly full)

1. Ask each running agent for its state and its uncommitted files (via {{MESSAGE}}). It never commits: you commit them where the git policy lets agents commit and the agent has stopped writing.
2. If an agent does not answer in time, record its worktree, `git status --short` file count and the word "uncommitted" under In flight. Never commit, stash or reset in a worktree an agent may still be using.
3. Re-read the handoff file against the template and fill every slot that is stale.
4. Tell the user the handoff file path and anything that could not be saved.
5. With a ledger: list the decisions and the work reported done this session that have no receipt, log them now (`rk add decision ... --desc "<for a human>" --then "<what follows>" --because "<what triggered it>"`, `rk close ... --desc "<for a human>" --checked "<how we know it worked>"`) and show each receipt. Ask the user only where the wording is unclear. Last of all, the main session (never a teammate) notes where it stopped: `rk add event "<what we were on>" --next "<next step>"`, also when you stop without a compact. `rk story` and the viewer show these two lines until a task or debt changes. Why: the handoff file stays on this computer; of the two only the ledger can reach the user's other one.
6. End with what the user does next, since only they can start a compact or a new session: the handoff file path to read first.
<!-- rk:for claude-code -->
   In Claude Code say that no `/compact` is needed. Only a user who wants to compact now all the same gets the line `/compact Read <handoff file path> first.`
<!-- /rk:for -->
<!-- rk:for codex -->
   In Codex that is `/compact`. The kit cannot steer Codex's summary, so name the handoff file path in your message to the user; after the compact the start block names the newest handoff again.
<!-- /rk:for -->
<!-- rk:for opencode -->
   In opencode that is `/compact` alone: with words after it opencode sends the line as an ordinary message and compacts nothing. The kit cannot steer opencode's summary, so name the handoff file path in your message to the user; after the compact the start block and the pointer name the newest handoff again.
<!-- /rk:for -->
<!-- rk:for vibe -->
   In Vibe the user types `/compact`, or asks for it and you call Vibe's `compact_context` tool; never on your own initiative. When the user wants the summary to point at the handoff, put its path into `extra_instructions`. Name the path in your message to the user too; after the compact the pointer names the newest handoff again.
<!-- /rk:for -->

Until the user compacts, an agent's message is normal work. A compact has happened only when your context starts with a summary or the post-compact lines are there. Until then, run no Resume steps for a compact and never say "after the compact" (a break or a new session is another case). Handle the message, bring the handoff file up to date, then give the user the compact line again.

## Resume (session starts from a summary, or after a break)

<!-- rk:for claude-code -->
Not after a compact in the background (no line "[surviving-compaction] Context was just compacted"): there go on with your work.
<!-- /rk:for -->
Do these before answering "where did we leave off" and before any next step:

1. With a ledger: start from the open list (the session start block, `rk session-start`, prints it; else `rk list`), compare the summary's "Decisions and done work" section with `rk recent`, and log what is missing with receipts. Then read the handoff file; none here (another computer wrote it): `rk story` begins with what you were on and the next step. Without a ledger: read the handoff file.
<!-- rk:for codex -->
   On Codex the summary has no such section: compare `rk recent` with the handoff file instead.
<!-- /rk:for -->
<!-- rk:for opencode -->
   On opencode the summary has no such section: compare `rk recent` with the handoff file instead.
<!-- /rk:for -->
<!-- rk:for vibe -->
   The summary may have no such section: compare `rk recent` with the handoff file instead.
<!-- /rk:for -->
2. Check each claim against the repo: `git log`, `git status` per worktree, tags, the files the handoff names.
3. For each agent under In flight, look at who is running (via {{ROSTER}}):
   - running: ask it for its state (via {{MESSAGE}});
   - not running: start a new agent from the brief file plus the last commit (via {{SPAWN}}), telling it what is uncommitted in the worktree.
4. Tell the user what matched and what differed, then carry on from Next step.

A detail missing from the handoff file is recovered from the session transcript file, not from memory.

## Work packages (`pm/handoffs/open/`)

A work package `HANDOFF_<topic>.md` in `pm/handoffs/open/` is a self-contained package for a later or side session: goal, inputs (exact paths), spec of the deliverable, Done when, what is out of scope, what feeds it. It is committed (local-only repo: not in git). One `handoff` entry per open package: `rk add handoff "<topic>" --desc "<for a human>" --ref pm/handoffs/open/HANDOFF_<topic>.md`, closed when executed (move the file to `pm/handoffs/done/`, `rk reref`, then `rk close`; at a stage close this is step 4 of the checklist, `rk guide close`). Declined by the user: `rk drop H-<n> --note "<user decision>" --desc "<what was declined, for a human>"` (the file stays parked, never deleted).

## Common mistakes

- Writing the handoff only at prepare time: an unannounced compact loses it.
- "Tests green" with no log path: the claim cannot be checked later.
- Treating a "still running" line in the summary as true: the agent may be gone and its work uncommitted.
- Restarting an agent that is still running: two agents edit one worktree.
- Spreading state over memory, ledger and notes with no single file naming them all.
