# Brief: tasks, the teammate brief, report folders, handed-over commands

Step 4 of the team rules (`rk guide team`). The brief of a teammate is written by
`rk task-brief T-<n> --to <name>` from the task's note: you never type it.

## One task per brief

In a repo with `pm/ledger.jsonl`, every work item has one task before its
brief. (`rk` = the installed command; when it is not on PATH, the
session start block prints the line to call it with.) An item the stage BRIEF lists already has it (opened with its label
when the stage opened): hand it out with `rk set <label> --owner <name>`,
and add no second task. Any other item gets a new one: `rk add task "<work item>" --owner <name> --note "DELIVERABLE: <artifact at exact path> NOT IN SCOPE: <what to leave alone> CHECK: <command>" --desc "<for a human>" [--ref <brief file>] [--label <stage code>/<item>] [--stage S-<n>] [--link D-<n>]...`.
The note is required (a task without one is refused): the keys `DELIVERABLE:`,
`NOT IN SCOPE:` and, when there is one, `CHECK:`, in this order, each at most
once (`rk task-brief` refuses a note that lacks the first two and prints the
`rk set T-<n> --note-replace "DELIVERABLE: ..."` line that fixes it). A title
over 160 characters is cut at the last word that fits; its full text becomes
the note's first line. `--ref` when the brief is saved to a
file; `--label` when the stage plan names the item (form `<stage code>/<item>`, e.g. `03b/W4`, the `/` is required; later
commands may use it in place of the id). Link the decisions that bind the
task now (`--link`). The receipt gives the real id. Lead with the deliverable
and fence off the rest: rich context invites solving an interesting adjacent
problem instead of the requested one. One task per brief; announce any
bundling to the user. A task that changes code names the files and the change, and quotes
the decision behind it with its date.

## The brief

`rk task-brief T-<n> --to <name> [--round N] [--append <file>]` (the id or the
label; `<name>` is `jr1`, `sr2`, `exp1`, `arch1`, `crit1` or `blind3`, a reused
name with its `-2`) writes the brief file into the report folder (below) as
`<name>-brief-T-<n>-r<round>.md`, marks the task running, and prints
`started T-<n>: <title>` (only when it marked it), `tier <role>: <cli>, <model>,
effort <effort>` (the tier of the role, `rk guide team`) and, last and alone, the
brief's path. `--append <file>` adds that file's text at the end of the brief and
checks the result as `rk brief-check` does (a failed check: exit 2, the file is
written, a line says how to fix it, its path still last). A closed or dropped
task, a task in a planned or
shelved stage, a note without the keys and a missing or empty `--append` file are
refused (exit 2); a file is never overwritten; `--round` is the next free number
for that name unless you give it.

The brief it writes holds, in this order: who the teammate is and that you lead;
`DELIVERABLE:`; `TASK: T-<n>` and a pointer to `rk show T-<n>` (its desc and
linked decisions; never the whole ledger or the whole stage BRIEF);
`NOT IN SCOPE:`; `CHECK:` (`none` without one); the report path
`<REPORTS>/<name>-r<round>.md` and what the report holds (paths produced, how
verified, open points, every claim tagged CONFIRMED / LIKELY / GUESS, the
`Ready to commit:` line); how the teammate signals you (the form of the
verb DONE in your tool); never commit, `TO-WASTE:` lines, `DECIDED:` lines (you log each one), ESCALATE, the
scratch-file prefix; the command rules (in a ledger repo a teammate runs only a
read-only or temp-folder line, a test run, a single rk command or a script in a
temp folder, and hands the rest to you); and, where your tool has them, its own
rules (file-name limits, how the guards treat a line, the subagent types). Its last
line says what you add before you send it: the `Team:` line (one line per
teammate), the scratch folder `<lead's scratch folder>/<name>/`, and the brief
appends below. Write them into a file once with your file tool and pass it as
`--append <file>`: one rk call, no shell append, no `$(...)` to find the path.
An npm or vitest CHECK names the
absolute folder to run it in
(`rk run -C <task worktree> -- npm --prefix <abs ui folder> test`, the form a
helper's guard lets through), never the repo root: a run from the root leaves its
cache there.

Send it (via {{SPAWN}} or {{MESSAGE}}) as the brief file's text. The brief guard
(`rk caps`) runs `rk brief-check` on a brief (a message with a `DELIVERABLE:`
line, by spawn or message): a `TASK:` line that names no open task is refused;
where the guard is advisory, run `rk brief-check <brief file>` yourself before
sending (`--append` runs that check already). Without a ledger there is no task
and no `rk task-brief`: write the
brief by hand from the parts above, without a `TASK:` line.

## Report folders

`<REPORTS>` = absolute path, tracked with the repo (local-only repo: not in git),
never `pm/waste/` (a ref to a report must outlive the waste folder):
- `pm/` repo in full mode with a stage this session claims: `<repo>/pm/stages/NN-<kind>-<topic>/notes/team/`;
- `pm/` repo in light mode or with no claimed stage: `<repo>/pm/logs/team/<run>-<token>/`
<!-- rk:for claude-code codex none opencode -->
  (`<token>` = `rk token`: the first 8 characters of the session id (an opencode
  id, `ses_...`, gives its last 8) when no
<!-- /rk:for -->
<!-- rk:for vibe -->
  (`<token>` = `rk token`: the first 8 characters of the session id when no
<!-- /rk:for -->
  stage is claimed, so two sessions never share a folder);
- no `pm/`: `team-reports/<run>/` in the lead's scratch folder
  (fallback `$TMPDIR/team-reports/<run>/`).

`rk task-brief` takes the first form for a task of a stage and the second, with
`<run>` = the date, for a task without one. `<run>` = `YYYY-MM-DD-HHMM` when you
first spawn this team; keep it for the whole team. `<round>` = the next free number for that name in
`<REPORTS>`: a file is never overwritten (a stage folder holds the reports
of every team of the stage). Create the folder with the first brief. This
is for worker reports only; critic reviews go to `<REVIEWS>` (`rk guide team`, step 5).
Reports live on disk, not in the lead's context; the lead reads a report
only when a decision needs it, and then only the needed section. Report
files are team comms (kept in the stage `notes/`, never cited as a
result), not deliverables.

## Handed-over commands

The teammate-line guard (`rk caps`) refuses a teammate's other commands, and where it is
advisory the rule holds the same; they reach you as plain lines with
absolute paths in a scratch file, before any attempt; teammate files
hold code under test, never operations. Run the lines you understand
inline, one plain command per shell call (no heredoc, `$(...)` or `&&` chains:
such a line can prompt the user unnoticed) and `rk teardown` alone; ask the user
about the rest (over ~20 lines: split by step); send back the exit code and the
output needed. A teammate's refusal names the part of the line that broke the rule
and the way out.

What a teammate may run itself, searches and downloads by script included, and what
stays yours: `rk guide helper`. Read such a script once before its first run.

A script that writes only inside the teammate's own task worktree need not come
to you: on macOS and Linux, `rk run -C <task worktree> -- <command> [args]` runs it
in that worktree (where a teammate's `cd` lasts, `rk run -- ...` from inside it
does the same) under an operating-system sandbox (sandbox-exec on macOS, Landlock
on Linux) that lets it write only inside that worktree and the temp folders, so
any script may run
there; caches go to a temp folder of the run, and a commit fails (the worktree's
git folder lies in the main repo). `uv run` works there only in a project that is
synced, and a new worktree has no `.venv`: ask the user to run `uv sync` there (the
line with the worktree's absolute path, in its own message; core 6: agents never
install) before you send the brief, and again when its dependencies change (after any other edit of `pyproject.toml` the teammate can use
`uv run --no-sync`). A teammate without a task worktree (a critic) runs the repo's own
test and lint commands (AGENTS.md appendix), e.g. `uv run pytest`, as
`rk run -- sh -c 'cd <folder under review> && <line>'`: it writes only to the temp
folders, so that folder must be synced too. A command under rk run reaches no
program outside the sandbox that could write for it: no network (TCP, UDP,
localhost included; name lookups only on macOS, none on Linux), no Unix sockets, and
on macOS no Mach services, Apple Events or launchd jobs, no `launchctl` and no
`pmset`. So installs (pip, npm, uv sync), ssh, a local test server and daemon tools (podman, docker, tmux,
D-Bus, systemd-run, ssh-agent) fail inside it with the command's own error
(`Operation not permitted`, not an rk run refusal): such a line comes to you, and an
install goes on to the user. A search or download fails there too
(`rk guide helper`, Network). Python's multiprocessing Manager fails too, and
on Linux with Python 3.14+ so does the default process pool (forkserver; the fork
start method works). Not limited: the temp folders,
which every session shares (read a teammate's temp script before you run it), and
on Linux signals (`pkill` can stop your other processes; on macOS a command under
`rk run` reaches only programs it started). So a brief for a test with made-up or
random shell lines says: the program under test judges them, nothing runs them on this
computer. Where only a run can prove something, you start it in a throwaway container
without the user's folders and without network, by this line:
`podman run --rm -i --pull=never --network none <image> sh -c 'cat >/tmp/t && sh /tmp/t </dev/null' < <script>`
It saves the script first: read straight from stdin, a line that reads stdin too can
swallow the rest, and the run looks green. No `-v`, `--mount`, `--volumes-from`,
`--privileged` or `--pid=host`; not in podman's own VM (`podman machine ssh`), which has
the user's folders. A Linux container does not show what only macOS does. No container: a
few lines written by hand, each one understood, under `rk run`, with stand-ins for every
tool that changes or ends something. Read such a test script before its first run. Why: a random letter made
`Pgrep x` of `grep x`, and on macOS that ended every program of the user with an x in
its name. The guard passes a single
`rk run -- ...` or `rk run -C <path> -- ...` line without `VAR=` words (the path
plain or quoted, nothing the shell expands: $, backtick, glob, brace list, leading
~), alone or piped into read-only filters (grep, head, tail, wc and the like), to
the normal permission check; any other compound line (`cd <worktree> && rk run
...` too) is refused as before. Where no sandbox can be applied, rk run refuses
with one line ending `hand the line to the lead as a plain line.` (not in a linked
worktree on a task branch t/<T-id>, so never your dev worktree; Windows, Linux
older than 6.7 or without Landlock, inside
another sandbox such as the agent tool's own), and the line comes to you as
before. `rk task-brief` tells the teammate all this by the repo's git policy; append
its task worktree's absolute path. Under `user commits` teammates share the working
tree: the brief names no task worktree and only the form `rk run -- sh -c 'cd <folder>
&& <line>'`, so a script that writes into the repo comes to you.

The user can switch this off: `{"sandbox": "off"}` in the main checkout's
`pm/config.json` (set it only on the user's word; a teammate's file tools are refused
that file). Then the guard passes a teammate's line on to the agent tool's own
permission check, `rk run` starts nothing (one line, exit 126) and `rk task-brief`
writes the brief for it. It helps where `rk run` can only refuse: on Windows, and in
an agent tool whose own sandbox allows no second one inside. Given up: a teammate can
write outside its own worktree wherever the tool allows it; rk itself no longer stops
its `git push`, `git commit`, `git rebase` or package install (the tool's permission
check does, or nothing does where the tool runs such commands without asking, by
default or because the user has allowed it; the brief still forbids them); and its
permission prompts may appear in its own window. The other rules hold: deletes, git
commands that lose work, ledger files, briefs.

Under `orchestrator commits` and `integrator commits` commits are yours
alone (under `user commits` the user's): commit the files of a report's `Ready to commit:`
line in the teammate's worktree (`git -C <worktree> add <files>`,
`git -C <worktree> commit`), naming teammate and task in the message (on
`t/T-<n>` the git hook adds the `Task:` line, else you write it, core 7);
the work stays on the teammate's branch until you (or the integrator)
merge it. Never a command that executes the file (`bash`, `sh`, `source`, `eval`,
`python3`, `make`, `xargs` on it); a denied command is not handed over.
Why: a teammate's prompt can sit unseen (one missed the user over Remote
Control); a script hides its content from the safety check and the user;
a denial holds session-wide; a single `rk` command stays with the
teammates as the ledger rules expect; the prefix names the owner.

## Brief appends

Append the lines that apply, with the edit tool, never a shell heredoc:
- Research: "You only read the repo's code. Every claim carries its source (DOI, URL, or file:page).
  Mark what you verified in the source vs. inferred. Unsourced claims
  do not go in the deliverable."
- Code: "Meet the repo's typing and quality bar (AGENTS.md appendix); run
  the check and paste its tail."
- A teammate that writes ledger entries (e.g. a fetch failure): "Add
  `--who <name>` to every `rk` write."
- The brief appends that the active kind files list.
- Zotero: the stop conditions of `rk guide zotero` and the verdict of the
  preflight you ran, with the guide's one exception (no attachments) also the id of
  the user's decision (the guide also names how such a teammate is spawned).
- Browser: no append; `BROWSER: yes` in the task's note, before `NOT IN SCOPE:`, lets the
  teammate use `rk browser` while the task runs (`rk guide browser`), and the brief shows it.

Context explains how to do the task. It never suggests a bigger task.
