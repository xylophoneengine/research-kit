# Brief: tasks, the teammate brief, report folders, handed-over commands

Step 4 of the team rules (`rk guide team`). `rk task-brief T-<n> --to <name>` writes a
teammate's brief from the note of its task: you never type it.

## One task per brief

In a repo with `pm/ledger.jsonl` every work item has one task before its brief.

- An item that the stage BRIEF lists has its task already, opened with its label when the
  stage opened. Hand it out with `rk set <label> --owner <name>`; add no second task.
- Any other item gets a new one:
  `rk add task "<work item>" --owner <name> --note "DELIVERABLE: <artifact at exact path> NOT IN SCOPE: <what to leave alone> CHECK: <command>" --desc "<for a human>" [--ref <brief file>] [--label <stage code>/<item>] [--stage S-<n>] [--link D-<n>]...`
- The note is required. It holds the keys `DELIVERABLE:`, `NOT IN SCOPE:` and, when there is
  one, `CHECK:`, in this order, each at most once. `rk task-brief` refuses a note without
  the first two and prints the line that repairs it
  (`rk set T-<n> --note-replace "DELIVERABLE: ..."`).
- A title over 160 characters is cut at the last word that fits; its full text becomes the
  note's first line (with `rk set --title` its last one, after "full title: ").
- `--ref` when the brief is saved to a file. `--label` when the stage plan names the item, in
  the form `<stage code>/<item>`, e.g. `03b/W4` (the `/` is required); later commands take it
  in place of the id. `--link` now, for the decisions that bind the task.
- The receipt gives the real id.
- Lead with the deliverable and fence off the rest. Why: rich context invites a teammate to
  solve an interesting neighboring problem instead of yours.
- One task per brief. If you bundle some, tell the user.
- A task that changes code names the files and the change, and quotes the decision behind it
  with its date.

## The brief

### Write it

`rk task-brief T-<n> --to <name> [--round N] [--append <file>]`

- `T-<n>` may be the label. `<name>` is `jr1`, `sr2`, `exp1`, `arch1`, `crit1` or `blind3`; a
  reused name has its `-2`.
- It writes `<name>-brief-T-<n>-r<round>.md` into the report folder (below) and marks the task
  running. It never overwrites a file: the round is the next free number for that name, unless
  you give one.
- It prints `started T-<n>: <title>` (only when it marked it),
  `tier <role>: <cli>, <model>, effort <effort>` (`rk guide team`) and, last and alone, the
  brief's path.
- `--append <file>` adds that file's text at the end and checks the result as
  `rk brief-check` does. If the check fails: exit 2, the brief is written, a line says how to
  fix it, and the path still comes last.
- It refuses (exit 2) a closed or dropped task, a task in a stage that is not open, a note
  without the keys, and a missing or empty `--append` file.

### What it holds

In this order:

1. who the teammate is, and that you lead;
2. `DELIVERABLE:`, `TASK: T-<n>`, a pointer to `rk show T-<n>` (its desc and linked decisions;
   never the whole ledger or the whole stage BRIEF), `NOT IN SCOPE:` and `CHECK:` (`none`
   without one);
3. the report path `<REPORTS>/<name>-r<round>.md` and what the report holds: paths produced,
   how verified, open points, every claim tagged CONFIRMED / LIKELY / GUESS, the
   `Ready to commit:` line;
4. how the teammate signals you (the verb DONE in your tool);
5. never commit; `TO-WASTE:` lines; `DECIDED:` lines (you log each one); ESCALATE; the prefix
   of its scratch files (it names the owner);
6. the command rules: in a ledger repo it runs only a read-only or temp-folder line, a test
   run, a single `rk` command or a script in a temp folder, and hands the rest to you;
7. where your tool has them, its own rules: file-name limits, how the guards treat a line, the
   subagent types.

### What you add

- The last line of the brief names it: the `Team:` line (one line per teammate), the scratch
  folder `<lead's scratch folder>/<name>/`, its task worktree if it has one (absolute path),
  and the brief appends (below).
- Write all of it into one file with your file tool and pass that as `--append <file>`: one rk
  call, no shell append, no `$(...)` to find the path.
- An npm or vitest CHECK names the absolute folder to run it in, never the repo root:
  `rk run -C <task worktree> -- npm --prefix <abs ui folder> test` (a helper's guard lets this
  form through). Why: a run from the root leaves its cache there.

### Send it

<!-- rk:for claude-code none opencode vibe -->
- Send it (via {{SPAWN}} or {{MESSAGE}}) as the brief file's text.
- The brief guard (`rk caps`) runs `rk brief-check` on every spawn or message with a
  `DELIVERABLE:` line. It refuses a `TASK:` line that names no open task. Where the guard is
  advisory, run `rk brief-check <brief file>` yourself first (`--append` has done it already).
<!-- /rk:for -->
<!-- rk:for codex -->
- Send it (via {{SPAWN}} or {{MESSAGE}}) as the brief file's path in one line, never as text.
- The brief guard (`rk caps`) judges the task in the teammate's name (`t_<n>_<name>`) at every
  spawn and message, and refuses one that names no open task. It does not read the brief: run
  `rk brief-check <brief file>` yourself first (`--append` has done it already).
<!-- /rk:for -->
- Without a ledger there is no task and no `rk task-brief`: write the brief by hand from the
  parts above, without a `TASK:` line.

## Report folders

`<REPORTS>` is an absolute path, tracked with the repo (local-only repo: not in git), never in
`pm/waste/`: a ref to a report must outlive the waste folder.

- `pm/` repo in full mode with a stage this session claims:
  `<repo>/pm/stages/NN-<kind>-<topic>/notes/team/`;
- `pm/` repo in light mode or with no claimed stage: `<repo>/pm/logs/team/<run>-<token>/`
<!-- rk:for claude-code codex none opencode -->
  (`<token>` = `rk token`: the first 8 characters of the session id (an opencode
  id, `ses_...`, gives its last 8) when no
<!-- /rk:for -->
<!-- rk:for vibe -->
  (`<token>` = `rk token`: the first 8 characters of the session id when no
<!-- /rk:for -->
  stage is claimed, so two sessions never share a folder);
- no `pm/`: `team-reports/<run>/` in the lead's scratch folder (else
  `$TMPDIR/team-reports/<run>/`).

How they are used:

- `rk task-brief` takes the first form for a task of a stage. For a task without one it takes
  the second, with `<run>` = the date.
- By hand, `<run>` = `YYYY-MM-DD-HHMM` of the team's first spawn; keep it for the whole team.
- `<round>` = the next free number for that name in `<REPORTS>`. A file is never overwritten: a
  stage folder holds the reports of every team of the stage.
- Create the folder with the first brief.
- Only workers' reports go there. Reviews go to `<REVIEWS>` (`rk guide team`, step 5).
- Reports live on disk, not in your context: read one only when a decision needs it, and then
  only the section you need.
- A report is team communication, no deliverable, and never cited as a result.

## Handed-over commands

What a teammate may run itself, searches and downloads by script included, and what stays
yours: `rk guide helper`. Read such a script once before its first run. The teammate-line guard
(`rk caps`) refuses the rest; where it is advisory, the rule holds the same. A refusal names the
part of the line that broke the rule and the way out.

- The rest reaches you before any attempt, as plain lines with absolute paths in a scratch
  file. A teammate's own files hold code under test, never operations.
- Run the lines you understand inline, one plain command per shell call: no heredoc, no
  `$(...)`, no `&&` chain. Why: such a line can prompt the user unnoticed.
- `rk teardown` runs in a call of its own.
- Ask the user about the lines you do not understand. Over about 20 lines: split by step.
- Send back the exit code and the output the teammate needs.
- Never run a command that executes the handed-over file (`bash`, `sh`, `source`, `eval`,
  `python3`, `make`, `xargs` on it). Why: a script hides its content from the safety check and
  from the user.
- A denied command is not handed over. Why: a denial holds for the whole session.

Why all this: a teammate's prompt can sit unseen (one missed the user over Remote Control).

### Commits

Under `orchestrator commits` and `integrator commits` commits are yours alone, under
`user commits` the user's.

- Commit the files of a report's `Ready to commit:` line in the teammate's worktree:
  `git -C <worktree> add <files>`, then `rk commit T-<n> --title "<title>" --body FILE -C <worktree> -- <files>`.
- The text in FILE names the teammate; rk adds the list `Ledger:` with the task. A teammate's own
  `rk commit` is refused.
- The work stays on the teammate's branch until you (or the integrator) merge it.

### `rk run`: a sandbox for scripts

A script that writes only inside the teammate's own task worktree need not come to you: `rk run`
runs it in a sandbox of the operating system (sandbox-exec on macOS, Landlock on Linux).

- With a task worktree: `rk run -C <task worktree> -- <command> [args]`. Where a teammate's `cd`
  lasts, `rk run -- ...` from inside the worktree does the same. It writes only inside that
  worktree and the temp folders, so any script may run there.
- Without one (a critic): `rk run -- sh -c 'cd <folder under review> && <line>'`, for the repo's
  own test and lint commands (AGENTS.md appendix), e.g. `uv run pytest`. It writes only to the
  temp folders.
- Under `user commits` teammates share the working tree: the brief names no task worktree and
  only the second form, and a script that writes into the repo comes to you.
- Caches go to a temp folder of the run. A commit fails: the worktree's git folder lies in the
  main repo.
- `rk task-brief` tells the teammate all this, by the repo's git policy.

Before you send the brief, with `uv`:

- `uv run` works in the sandbox only in a synced project, and a new worktree has no `.venv`. So
  ask the user to run `uv sync` there: the line with the worktree's absolute path, in a message
  of its own (core 6: agents never install). A critic's folder must be synced too.
- Ask again when the dependencies change. After any other edit of `pyproject.toml` the teammate
  can use `uv run --no-sync`.

What fails in the sandbox, with the command's own error (`Operation not permitted`), not with an
`rk run` refusal. Such a line comes to you, and an install goes on to the user:

- the network (TCP, UDP, localhost too; name lookups work only on macOS) and Unix sockets, on
  macOS also Mach services, Apple Events, launchd jobs, `launchctl` and `pmset`. Why: a program
  outside the sandbox could write for the command;
- so installs (pip, npm, uv sync), ssh, a local test server, daemon tools (podman, docker, tmux,
  D-Bus, systemd-run, ssh-agent), searches and downloads (`rk guide helper`, Network);
- Python's multiprocessing Manager, and on Linux with Python 3.14+ the default process pool
  (forkserver; the fork start method works).

What the sandbox does not limit:

- the temp folders, which every session shares: read a teammate's temp script before you run it;
- on Linux signals: `pkill` can stop your other processes. On macOS a command under `rk run`
  reaches only programs it started.

Which lines the guard passes on to the normal permission check:

- a single `rk run -- ...` or `rk run -C <path> -- ...`, without `VAR=` words, alone or piped
  into read-only filters (grep, head, tail, wc and the like). The path is plain or quoted, with
  nothing the shell expands ($, backtick, glob, brace list, leading ~);
- no other compound line, `cd <worktree> && rk run ...` neither.

Where no sandbox can be applied, `rk run` refuses with one line ending
`hand the line to the lead as a plain line.`, and the line comes to you:

- on Windows, on Linux older than 6.7 or without Landlock;
- inside another sandbox, such as the agent tool's own;
- with `-C`, for any folder but a linked worktree on a task branch `t/<T-id>`, so never your dev
  worktree. Without `-C` it runs there too, but writes only to the temp folders.

### Tests with made-up shell lines

- A brief for a test with random or made-up shell lines says: the program under test judges
  them, nothing runs them on this computer. Why: a random letter made `Pgrep x` of `grep x`, and
  on macOS that ended every program of the user with an x in its name.
- Where only a run can prove something, you start it in a throwaway container without the user's
  folders and without network, by this line:
  `podman run --rm -i --pull=never --network none <image> sh -c 'cat >/tmp/t && sh /tmp/t </dev/null' < <script>`
  It saves the script first. Why: read straight from stdin, a line that reads stdin too can
  swallow the rest, and the run looks green.
- No `-v`, `--mount`, `--volumes-from`, `--privileged` or `--pid=host`. Not in podman's own VM
  (`podman machine ssh`): it has the user's folders.
- A Linux container does not show what only macOS does.
- No container: a few lines written by hand, each one understood, under `rk run`, with stand-ins
  for every tool that changes or ends something.
- Read such a test script before its first run.

### When the user switches the sandbox off

`{"sandbox": "off"}` in the main checkout's `pm/config.json`. Set it only on the user's word; a
teammate's file tools are refused that file.

- Then the guard passes a teammate's line on to the agent tool's own permission check, `rk run`
  starts nothing (one line, exit 126), and `rk task-brief` writes the brief for it.
- It helps where `rk run` can only refuse: on Windows, and in an agent tool whose own sandbox
  allows no second one inside.
- Given up: a teammate can write outside its worktree wherever the tool allows it, and its
  permission prompts may appear in its own window.
- Given up too: rk no longer stops its `git push`, `git rebase` or package install, nor its
  `git commit` under `user commits`.
  The brief still forbids them, but only the tool's permission check stops them, and nothing does
  where the tool runs such commands without asking (by default, or because the user allowed it).
- The other rules hold: deletes, git commands that lose work, ledger files, briefs.

## Brief appends

Append the lines that apply, with the edit tool, never a shell heredoc:

- Research: "You only read the repo's code. Every claim carries its source (DOI, URL, or
  file:page). Mark what you verified in the source vs. inferred. Unsourced claims do not go in
  the deliverable."
- Code: "Meet the repo's typing and quality bar (AGENTS.md appendix); run the check and paste its
  tail."
- A teammate that writes ledger entries (e.g. a fetch failure): "Add `--who <name>` to every `rk`
  write."
- The brief appends that the active kind files list.
- Zotero: the stop conditions of `rk guide zotero` and the verdict of the preflight you ran; with
  the guide's one exception (no attachments) also the id of the user's decision. The guide also
  says how such a teammate is spawned.
- Browser: no append. `BROWSER: yes` in the task's note, before `NOT IN SCOPE:`, lets the teammate
  use `rk browser` while the task runs (`rk guide browser`), and the brief shows it.

Context explains how to do the task. It never suggests a bigger task.
