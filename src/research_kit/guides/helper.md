# Helper: what a teammate or subagent may run

For you when another session or agent gave you your task. In a repo with
`pm/ledger.jsonl` a guard refuses every other command; where your tool has no such
guard (`rk caps`), the rule holds the same. Your tool's own permission check may still
ask. With `"sandbox": "off"` in `pm/config.json` only that check decides, `rk run` starts
nothing, and commits, pushes and installs still go to the lead.

## Run it yourself, one plain line

- one command that only reads, or that writes only to a temp folder;
- one test run (`pytest`, `python3 -m unittest`, `npm test`, `python3 test_x.py`,
  `bash test-x.sh`);
- one `rk` command;
- a script in a temp folder: `python3 <temp folder>/x.py`.

Each may pipe into grep, head, tail or wc. No
`cd ... &&` before it, no `>` after it: the script writes its files itself.

Shell lines that a script makes up (random, changed by a program) never run on this
computer: the program under test judges them. Must they run, the lead starts that in a
throwaway container; send the script's path. One such line ended programs of the user.
A script or test run started directly has no sandbox. A script you wrote that sends
signals or runs shell lines goes under `rk run`; the repo's own suites run as listed
above. Signal only your own children, by exact pid.

## Network

Search and download with a script in a temp folder, started as above. It writes its
results and files into the temp folder. Send the lead its path before the first run:
the lead reads it once. Not under `rk run`, which has no network.

## Other writes and longer lines

`rk run -- sh -c '<line>'` runs any line in a sandbox (macOS, Linux) that writes only
to temp folders; `rk run -C <your task worktree> -- <command>` may write in that
worktree too.

## What goes to the lead

As plain lines with absolute paths in a file; send its path and go on with what does
not wait:

- `curl` lines, keys, daily quotas;
- the browser, unless your brief says `BROWSER: yes`: then `rk guide browser`, and
  `rk browser ... --who <your name>` yourself;
- scripts in the project folder that `rk run` cannot run;
- moving files into the project (a paper's `paper/library/pdfs/`);
- installs, commits, deletes, and whatever the guard refused. Never reword a refused
  line to get it through.
