# Brief: tasks, the teammate brief, report folders, handed-over commands

Step 4 of the team rules (`rk guide team`). `rk task-brief T-<n> --to <name>`
writes this brief from the task's note into the report folder and prints its path;
when your rk has it (`rk --help` lists it), use it instead of the template below.

## One task per brief

In a repo with `pm/ledger.jsonl`, every work item has one task before its
brief. (`rk` = the installed command; when it is not on PATH, the
session start block prints the line to call it with.) An item the stage BRIEF lists already has it (opened with its label
when the stage opened): hand it out with `rk set <label> --owner <name>`,
and add no second task. Any other item gets a new one: `rk add task "<work item>" --owner <name> --note "DELIVERABLE: <artifact at exact path> NOT IN SCOPE: <what to leave alone> CHECK: <command>" --desc "<for a human>" [--ref <brief file>] [--label <stage code>/<item>] [--stage S-<n>] [--link D-<n>]...`.
The note is required (a task without one is refused): the keys `DELIVERABLE:`,
`NOT IN SCOPE:` and, when there is one, `CHECK:`, in this order, each at most
once, as in the brief (`rk task-brief` builds the brief from them). `--ref` when the brief is saved to a
file; `--label` when the stage plan names the item (form `<stage code>/<item>`, e.g. `03b/W4`, the `/` is required; later
commands may use it in place of the id). Link the decisions that bind the
task now (`--link`). The receipt gives the real id; the brief's `TASK:` line
carries that id (or the label, listed first: `TASK: 03b/W2`; a label after
other words does not count). The brief guard (`rk caps`) runs `rk brief-check` on a brief
(a message with a `DELIVERABLE:` line, by spawn or message): a `TASK:` line that
names no open task is refused, and the task is marked running; where the guard is
advisory, run `rk brief-check < <brief file>` yourself before sending. Without a
ledger, leave out the TASK line. Every brief, worker and critic, carries the output of
`rk show T-<n>` (the task entry plus one line per linked
decision) below its TASK line, never the whole ledger or the whole stage
BRIEF. One task per brief; announce any bundling to the user.
Lead with the deliverable and fence off the rest: rich context invites
solving an interesting adjacent problem instead of the requested one.

## The brief

```
You are <name>, <role> on a team. Lead = main session.
DELIVERABLE: <artifact> at <exact path>.
TASK: <T-id>
<output of rk show <T-id>>
NOT IN SCOPE: <what to leave alone>.
Team: <name: one-line task, for every teammate>.
Coordinate with teammates only when your work touches theirs (via
{{MESSAGE}}).
CHECK: <command that tests your work (the stage BRIEF's Done when, made
mechanical), or none>. An npm or vitest CHECK
names the absolute folder to run it in (`npm --prefix <abs ui folder>
test`), never the repo root: a run from the root leaves its cache there.
Scratch folder: <lead's scratch folder>/<name>/.
In a ledger repo run only a line that is read-only or temp-folder-only, a
test run, a single rk command or a script in a temp folder; hand every other
line to the lead as plain lines in a file. Send its path, then work on what
does not wait for it. Never commit: your report lists the files ready to
commit and the lead commits them in your worktree. Prefix scratch files with
your name.
<!-- rk:for claude-code -->
The hook enforces this and never approves your line: even a proven one gets
the normal permission check, which may still prompt. Change files with the
Edit/Write tools, never with a shell heredoc, sed -i or a script.
Keep each shell command under 4000 characters: split long work into several
calls, and put long text (notes) in a file in your scratch folder.
<!-- /rk:for -->
Full report -> write to <REPORTS>/<name>-r<round>.md (a required
deliverable; overrides any "no report/documentation files" rule): paths
produced, how verified, open points, every claim tagged CONFIRMED /
LIKELY / GUESS with its cite, and the line
`Ready to commit: <repo-relative paths>` when files changed.
<!-- rk:for claude-code -->
Never name a file an agent writes REPORT*, SUMMARY*, FINDINGS* or
ANALYSIS*.md (any case): Claude Code refuses a subagent's Write of those
names; the ledger-guard hook denies such a brief.
<!-- /rk:for -->
Then signal the lead (via {{DONE}}), at most ~500 chars: DONE / BLOCKED,
report path, blocking items only.
<!-- rk:for claude-code -->
A final text alone arrives cut. Your final text (end of turn) is the
single line `Reported to lead (report file: <path>).`: it reaches the lead
too, so never repeat the report there.
<!-- /rk:for -->
Never delete or waste files yourself: put one line per file in your
report, at column 0, no bullet, no indent, no backticks:
TO-WASTE: <repo-relative path> -- <reason>
The lead moves them. If n > 0, your message to the lead adds
`TO-WASTE: <n>`.
Sub-lookups you start yourself need no TASK line and no ledger entry. Tell
each to write its full result to <REPORTS>/<name>-r<round>-sub<k>.md; that
file is the result: read it yourself.
<!-- rk:for claude-code -->
Subagents you start yourself: for lookups and fetches use
`research-kit:fetcher`; for other work a type that can write files
(`general-purpose` or `research-kit:worker-<effort>`; never
`web-fetch`); the hook's brief check skips calls made by a teammate or from
inside a subagent. Start them in the foreground; the Agent call may return
only "no report delivered".
<!-- /rk:for -->
```

## Report folders

`<REPORTS>` = absolute path, tracked with the repo, never `pm/waste/`
(a ref to a report must outlive the waste folder):
- `pm/` repo in full mode with a stage this session claims: `<repo>/pm/stages/NN-<kind>-<topic>/notes/team/`;
- `pm/` repo in light mode or with no claimed stage: `<repo>/pm/logs/team/<run>-<token>/`
  (`<token>` = `rk token`: the first 8 characters of the session id when no
  stage is claimed, so two sessions never share a folder);
- no `pm/`: `team-reports/<run>/` in the lead's scratch folder
  (fallback `$TMPDIR/team-reports/<run>/`).

`<run>` = `YYYY-MM-DD-HHMM` when you first spawn this team; keep it for
the whole team. `<round>` = the next free number for that name in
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
inline in your own shell call, ask the user about the rest (over ~20
lines: split by step); send back the exit code and the output needed.
Under `orchestrator commits` and `integrator commits` commits are yours
alone (under `user commits` the user's): commit the files of a report's `Ready to commit:`
line in the teammate's worktree (`git -C <worktree> add <files>`,
`git -C <worktree> commit`), naming teammate and task in the message;
the work stays on the teammate's branch until you (or the integrator)
merge it. Never a command that executes the file (`bash`, `sh`, `source`, `eval`,
`python3`, `make`, `xargs` on it); a denied command is not handed over.
Why: a teammate's prompt can sit unseen (one missed the user over Remote
Control); a script hides its content from the safety check and the user;
a denial holds session-wide; a single `rk` command stays with the
teammates as the ledger rules expect; the prefix names the owner.

## Brief appends

Append the lines that apply:
- Repo with `.serena/project.yml`: "Use Serena symbols before Reading files."
- Research: "Every claim carries its source (DOI, URL, or file:page).
  Mark what you verified in the source vs. inferred. Unsourced claims
  do not go in the deliverable."
- Code: "Meet the repo's typing and quality bar (AGENTS.md appendix); run
  the check and paste its tail."
- A teammate that writes ledger entries (e.g. a fetch failure): "Add
  `--who <name>` to every `rk` write."
- Escalate with the ESCALATE block of AGENTS.md 5.3; no status narration.
- The brief appends that the active kind files list.
- Zotero: the stop conditions of `rk guide zotero` (it also names how such a
  teammate is spawned).

Context explains how to do the task. It never suggests a bigger task.
