# Safety

[Back to the README](../README.md)

## Deleting is off

A hook reads every shell command before it runs and refuses the ones that
delete: `rm`, `rmdir`, `unlink`, `rimraf`, `git rm`, `git clean`,
`git branch -D`, `find -delete`, `rsync --delete`, delete calls in inline
Python, Node or Perl code, and the same commands wrapped in `npx`, `uv run`,
`env -S` and similar. It asks you first before `git worktree remove`,
`git branch -d`, `git reset --hard`, `git stash drop` and `rk teardown --run`, and
before `rk migrate`, which moves an older ledger and has no way back.
It also asks before `git checkout <path>`, `git checkout -f`, `git restore` and
`git switch -f` when `git status` shows uncommitted changes they would
overwrite; switching or creating a branch passes. Where a hook cannot ask (on
Codex and Mistral Vibe, and for every teammate) the line is refused instead;
opencode refuses those that lose work, and `rk migrate`. It never approves anything on its own.

It never asks you about a call of more than one line or 500 characters: nobody can
judge that at a glance. It refuses the call, and the lead has to send the parts one
by one. A long call that it would not ask about runs as before.

The guard errs on the side of refusing, but it is not complete. It does not
catch, for example, `git checkout "$f"`, which could be a branch, or
`git checkout <file>` inside `bash -c` or after a `cd` it cannot follow, such as
`cd "$dir"`. Write `git checkout -- "$f"` or `git checkout -- <file>`, which it
reads everywhere. It also misses an untracked file that a checkout overwrites, a
delete inside a script file, and a command that overwrites a file (`>`, `cp`,
`mv`).

## The waste folder

Instead of deleting, files move to `pm/waste/<stamp>/` with a ledger row:

- Teammates never delete. They list each file in their report as
  `TO-WASTE: <path> -- <reason>`.
- The lead collects those lines and moves the files with the waste helper.
  You approve each call in your main session: in opencode at rk's prompt, in Claude
  Code at its own permission prompt; in Codex, Mistral Vibe and wherever no prompt
  comes, the lead asks you first.
- The helper refuses the repo root, `pm/` itself, the ledger, `.git`, `.claude`,
  `.env` files, any `.gitignore`, a folder it cannot read in full, paths outside
  the repo, and a waste folder git does not ignore.
- You empty `pm/waste/` yourself.

## The ledger and team commands

A hook refuses hand edits of `pm/ledger.jsonl`, `pm/ledger/` and `pm/STATUS.md`, a git
commit by an agent that would hold only the ledger (it goes with the next work commit),
an agent's plain `git commit` where the agents commit (`rk commit` takes its place),
and a team brief whose `TASK:` is not an open task. In a ledger repo a teammate may run
only reading commands, tests, single `rk` commands and scripts in a temp folder;
anything else is refused and goes to the lead as plain lines. The lead runs it,
so every permission prompt shows up in your session.

A teammate may search and download by itself with a script in a temp folder,
started as one plain line (`python3 <temp folder>/search.py`, may pipe into
`grep`, `head`, `tail`, `wc`): the script writes its results and files into the
temp folder itself (no `>` on the line, no `cd ... &&` before it). Your tool's own
permission check may still ask. The lead reads such a script once before its first
run, and keeps keys, daily quotas, `curl` lines, scripts in the
project folder and moving files into the project.

The browser stays with the lead too, unless the lead writes `BROWSER: yes` into the
note of a teammate's task. Then the teammate may use `rk browser`, which works in the
browser of the Orca app, with your logins: `rk browser --help` lists what it can do. A
teammate reaches only tabs it opened itself and only `http` and `https` addresses.
`rk browser save` writes only into temp folders; a click on a download link, or opening the
address of a file, does not go through it: that file lands in your Downloads folder. After a
click rk tells the agent to report it, after `open` it does not see it. Cookies, passwords,
scripts and uploads are out of reach. There is no command for your clipboard either, but a
click on a page's own "Copy" button replaces what is in it. On github.com, github.dev and
vscode.dev agents can read but not click, type or save from a link, the lead included. For
more such sites, such as a web tool that you connected to your GitHub account, name them in
`pm/config.json` of your main checkout:

```json
{"browser_read_only": ["gitlab.com"]}
```

These rules bind `rk browser`. A page inside another page (a frame) counts as the outer
one, and an agent still sees whatever your logins show.

A teammate may also run any
refused line, reads included, as `rk run -- sh -c '<line>'`: on macOS and Linux an
operating-system sandbox (sandbox-exec, Landlock with a seccomp filter) then lets it
write only to the temp folders (rk says so in one line; on Linux it can still change
the permissions and times of files elsewhere: chmod, touch). A line holding single
quotes goes into a script in a temp folder, run as `rk run -- sh <script>`. In its
own task worktree it runs any script as `rk run -C <task worktree> -- <command>` (or
`rk run -- <command>` from inside it), which may write in that worktree too. Either
way the command reaches no program outside that could write for it: no network
(TCP and UDP, localhost included; on macOS name lookups still work, on Linux none),
no Unix sockets, and on macOS no Mach services
but a short list, no Apple Events or launchd jobs, and `launchctl` and `pmset` do not
start. Installs (pip, npm, uv sync), downloads, ssh and tools that talk to a daemon (podman, docker, tmux, D-Bus)
therefore fail inside it with `Operation not permitted` and go to the lead, an install on to you. So does
Python's multiprocessing Manager, and on Linux with Python 3.14+ the default process
pool (forkserver; the fork start method works). On macOS `ps` (setuid) cannot start
inside it (`Operation not permitted`), so lookups of other processes by command line
fail there. The temp folders are shared with your other sessions, and on Linux signals are
not limited (`pkill` can stop your other processes). Where rk cannot apply a sandbox
(Windows, Linux older than 6.7 or without Landlock, inside another sandbox), or `-C`
names no task worktree, it refuses and the line goes to the lead.

You can switch this off on any system, with one key in `pm/config.json` of your main
checkout (add it to the keys that are there; a new file looks like this):

```json
{"sandbox": "off"}
```

rk then adds nothing of its own to a teammate's commands: your agent tool sees the real
command, and its own prompts, rules or sandbox decide. `rk run` starts nothing. This
helps on Windows, where `rk run` only refuses, and in Codex, whose own sandbox allows no
second one inside it. What you give up:

- A teammate can write outside its own worktree wherever your agent tool allows it.
- rk itself no longer stops a teammate's `git push`, `git rebase` or package install, nor
  its `git commit` where you commit yourself. Your agent tool's permission check does,
  or nothing does where the tool runs such commands without asking: opencode by
  default, the others where you have allowed it. The teammate's brief still forbids them.
- A teammate's permission prompts may appear in its own window, where you can miss them.

The other rules stay: deletes, git commands that lose work, hand edits of the ledger
and briefs. A teammate's file tools are refused `pm/config.json` and the `.git` file
that leads to it, so the switch is yours. Any other value, or no key, leaves the sandbox on.

## The viewer

The viewer listens on 127.0.0.1 only and has no login. While it runs, anyone
logged in to the same machine can read the ledger, add, edit and remove notes,
and add or withdraw suggestions, which agents read and the lead may turn into
entries. On a shared machine, run it only while you use it. It never writes the ledger, and
it accepts writes only from its own page, so another website cannot send one.
