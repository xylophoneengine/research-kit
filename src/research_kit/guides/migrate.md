# Migrate: bring a ledger that an older rk (0.2.x) wrote up to date

An old ledger works. It only lacks what the newer search and status page use. This guide shows the user
what is missing, then fills in what the records hold, one part at a time and each only with the user's yes.
Nothing is guessed: what nobody wrote down stays `not recorded then`. `rk` = the installed command
(not on PATH: the line the session start block prints).
<!-- rk:for claude-code -->
Claude Code: `/rk-migrate` runs this guide.
<!-- /rk:for -->

| Part | What it does |
|---|---|
| 1 | new rule files and the commit hook |
| 2 | missing files, and open entries that are settled already |
| 3 | arrangements of the day become events and leave the searches (`rk guide migrate-agents`) |
| 4 | stages get a why, closed ones a checked result (same guide) |
| 5 | what every session sees first; search by meaning |
| 6 | old repaired debts get the task that repaired them (same guide); `rk trail --older` lists them |

**Short way**, for a ledger on 0.3.9 already (`rk search "bring the ledger up to rk"` prints a done task, or
it began there): only part 6 is new. It needs an rk whose `rk set --help` names `--fixes`. `rk trail --older`
shows no "repaired debts without a task": nothing to do. Else, after the user's yes: "Before", "Set up",
part 6, "After". Task title: "bring the ledger up to rk, part 6". From 0.2.x: all parts.

## Before

1. `rk --version` says 0.3.9 or later here and on every computer that uses this project (ask), else
   the user runs `uv tool upgrade research-kit` there and updates the plugin. An older rk may refuse
   the ledger afterwards.
2. Begun on another day? `rk search "bring the ledger up to rk"` then prints a task that is not done.
   If `git worktree list` shows a branch `rk-migrate` (way A), ask with `--repo <that folder>`.
   `rk show` the task the same way: its note says which parts are done. Go on with the next one.
3. `git ls-files pm/ledger.jsonl` prints the name: way A. Nothing: way B.

| | A: `pm/` is in git | B: `pm/` is not in git |
|---|---|---|
| Work happens | on the branch `rk-migrate`, in a small worktree `<wt>` beside the project; one merge at the end | in the project, after a backup |
| `rk` calls | from "Set up" on, each one ends in `--repo <wt>` (not `rk sync <wt>` and `rk guide`) | as they stand here |
| Going back (last section) | until the next ledger line after the merge | any time; entries made since are lost |

## Look (changes nothing; in the project's own folder)

| Run | It tells |
|---|---|
| `rk index status` | the number of entries |
| `rk doctor --limit 0` | missing files, old rule files, tasks running since weeks (run none of its hints yet) |
| `rk list --limit 0`, `rk list --status planned --limit 0` | what is open, and planned for later |
| `rk list --type decision --status done --limit 1` | decisions in force (first line) |
| `rk list --type event --all --limit 1` | only `open 0 (running 0)` = the decisions were never sorted |
| `rk inforce --pinned` | what every session sees first; `no match for: decisions in force` = nothing is pinned |
| `rk semantic status` | whether search by meaning is on and can run |

`rk story --full | grep -e '^S-' -e 'not recorded then'` lists every stage with what it lacks (why,
result), then all again with their number of entries.

Do not count a "missing ref" that `git ls-files <path>` prints: it is only not checked out here.

The first message to the user: one table (part, what is missing and how many, what it is good for), way
A or B, how to go back, and for A the size of the worktree:
`git ls-tree -r -l HEAD | awk '/\tpm\/.*(\.md|ledger\.jsonl)$/ {s+=$4} END {print s/1e6, "MB"}'`.

Then ask (via {{ASK}}):

- Which parts to do, several at once, as four options: 1 with 2; 3; 4; 5 with 6. Recommend 1 with 2, and 4 when a stage lacks its why.
- Search by meaning, unless it is on: `rk guide setup | grep -A 10 "search model:"` prints the question
  and its checks.
<!-- rk:for claude-code codex opencode vibe -->

**A team?** Only when the picked parts take more than three agents. Count: one agent for every
300,000 bytes, rounded up. Add one for the second look of part 3, two for part 6, and for part 4 as
many again for its check.

- Part 3: `rk list --type decision --status done --limit 0 | grep -oE '^D-[0-9]+' | xargs rk show | wc -c`
- Part 4, for each stage: `rk list --stage S-<n> --all --limit 0 | grep -oE '^[A-Z]+-[0-9]+' | xargs rk show | wc -c`

More than three: ask that too: a team (recommended), or single helpers, one part after the other. In a
team several agents read at once, and this session keeps its room. Only on a yes: `rk guide team` and
`rk guide brief`. Here seniors sort (part 3), draft (part 4) and look up (part 6), and a critic of the
strongest tier takes the second looks. Parts 2, 3 and 4 may run at once, part 6 after
part 2, which closes debts: the agents only write files into `<dir>`, this session alone writes the ledger.
<!-- /rk:for -->

## Set up

**A.** `<wt>` = `../<project folder>-rk-migrate`, as a full path.

Uncommitted lines in `pm/ledger.jsonl`, and an uncommitted `pm/config.json`, `AGENTS.md`, `CLAUDE.md` or
`pm/kinds`, are committed first. Else the branch lacks them, or git refuses the merge. The user runs this
commit: the guard refuses it to agents. Under `user commits` the user runs every git line of this guide
that changes something.

Never check out the whole project there:

```
git worktree add --no-checkout -b rk-migrate <wt>
git -C <wt> sparse-checkout set --no-cone /AGENTS.md /CLAUDE.md /.gitattributes /.gitignore /pm/config.json /pm/ledger.jsonl '/pm/**/*.md' /pm/logs/migrate-0.3.9/
git -C <wt> checkout rk-migrate
```

Tell the user: before the merge only two things reach the project, both in its `.git`: per-worktree
settings, and the commit hook of part 1.

**Save** after each part, and at the end:

1. Write its counts into `<dir>/part-<k>.txt` (at the end `<dir>/end.txt`; `<dir>`: see "Both"): the
   guard refuses a commit of the ledger alone.
2. `git -C <wt> add -A` (git ignores that file: `add -f` it), then
   `git -C <wt> commit -m "ledger migration, part <k>: <counts>" -m "Task: T-<n>"`.
3. `git diff pm/ledger.jsonl` in the project shows no line of yours. One there = a call without
   `--repo <wt>`: stop and show it to the user. Committed before the merge, it is kept. A change (`set`,
   `close`) is made again with `--repo <wt>`. An added entry is not, or it is there twice.

**B.** No other session writes meanwhile. `<backup>` = `pm/backups/before-0.3.9_<date>`. Never copy all of
`pm/`, and no copy directly into `pm/`: rk takes `pm/ledger*.jsonl` for a second computer's ledger.

```
mkdir -p <backup>
cp pm/ledger.jsonl <backup>/ledger-before.jsonl
cp -R AGENTS.md CLAUDE.md pm/config.json pm/kinds <backup>/
wc -l pm/ledger.jsonl <backup>/ledger-before.jsonl
cksum pm/ledger.jsonl <backup>/ledger-before.jsonl
```

A file that does not exist is left out. Show the user the last two outputs: lines and checksums are equal.
**Save** after each part: `cp pm/ledger.jsonl <backup>/after-part-<k>.jsonl`.

**Both.** `<dir>` = `pm/logs/migrate-0.3.9` (A: in `<wt>`), `mkdir -p <dir>`. Log the choice and the work:

- `rk add event "ledger to rk 0.3.9: the user picked parts <...>"`
- `rk add task "bring the ledger up to rk 0.3.9" --link E-<n> --note "rk guide migrate, parts <...>; search by meaning: <yes or no>; before: <entries>, <last line of doctor>" --desc "<for a human>"`, then `rk start T-<n>`
<!-- rk:for codex -->

Codex, way A with part 3, 4 or 6: the guard looks for an agent's task in the project's own ledger. So log
and start it there before the branch is made, and commit it with a file `pm/logs/migrate-0.3.9/start.txt`.
<!-- /rk:for -->

After each part: `rk set T-<n> --note "part <k> done: <counts>"`, save, tell the user, and ask whether to
go on. They may stop after any part (then "Before", step 2).

**Way A, in every part: `--repo <wt>` on each `rk` call, or it writes into the project's own ledger.**

## Part 1: rule files and commit hook

`rk guide sync`, all of it (A: its folder is `<wt>`). It also installs the commit hook. In A it writes
`pm/config.json` in `<wt>`, which arrives with the merge. A stage is open: ask the user whether to do this
now or after its close.

**DROPPED lines** are old template text or rules that somebody wrote into these files. Did anybody?

1. `git ls-files AGENTS.md pm/kinds` names `AGENTS.md` and every file of `pm/kinds`. Else, so always in way
   B, git cannot tell: sort by hand.
2. `git log -1 --format=%h -G'^<!-- research-kit: ' -- AGENTS.md` is the commit of the last sync. Nothing:
   sort by hand.
3. `git diff <hash> -- AGENTS.md pm/kinds` shows nothing above `## Project appendix`: nobody did since. Ask
   the user about rules written before that commit. None: every DROPPED line is old template text. Else
   sort by hand.

By hand = step 2 of `rk guide sync`, line by line, before `--accept-drop`: a rule of this project, also one
from `pm/kinds`, moves in its own words below `## Project appendix` in `AGENTS.md`. In doubt ask the user.

Done: `rk sync <folder>` says `up to date`.

## Part 2: missing files and leftovers

**Missing files**: each "missing ref" from the look that `git ls-files <path>` does not print, once:

1. `git log -1 --format=%h --diff-filter=D -- <path>` finds the commit that took it away,
   `git show -M --name-status --format= <hash>` where it went (`R100 <old> <new>`; `<new>` gone too: the
   same again). No such line: `git ls-files "*<file name>"` lists files of that name.
2. Sure enough is git's `R` line, or the same content (`git show <hash>^:<path> | cmp - <new>` prints
   nothing). The same name alone is not: ask the user.
3. `rk reref <old> <new> --dry-run`, then without `--dry-run`. It changes every entry that names the path;
   a folder works too. A: first `git -C <wt> sparse-checkout add /<new>`. A large file, a folder or a file
   that is not in git waits: in the project, after the merge.
4. Found nowhere: it may be on another computer or never in git (`git check-ignore <path>`
   prints it: kept out on purpose). Show the user the list. Only what they call gone for good:
   `rk set <ID> --ref-drop <path>` (the history keeps the path). The rest stays a finding. Imported
   entries whose source is gone and folders of planned stages need nothing.

**Leftovers**: open and running tasks, debts, deferred questions, fetches and handoffs, also planned ones.

1. Read the titles of all decisions once:
   `rk list --type decision --status done --limit 0 | grep -oE '^D-[0-9]+' | xargs rk show --field title`.
2. `rk show` each leftover. Did a later entry settle it, or a file?
3. Show the user one table (entry, what the record says, proposal) and ask.
4. `rk close <ID> --note "<settled by>" --link <ID> --desc "<for a human>" --checked "<how we know>"`, or
   `rk drop` / `rk shelve` with `--note` and `--desc`. No proof and no word of the user: it stays open.

## Parts 3, 4 and 6

`rk guide migrate-agents` holds them. Then come back here.

## Part 5: what every session should see first

`rk pin --suggest` lists candidates. The user picks about ten at most that still bind: `rk pin D-<n>...`.
One without a desc gets it: `rk set D-<n> --desc "<what and why>"`, shown to the user first.

**Search by meaning**, after a yes and after the sorting: `rk guide setup | grep -A 5 "Search model yes"`
(A: `<repo_dir>` is `<wt>`). Done: `rk semantic status` says `semantic: on` and counts all entries.

**What stays as it is**: old commits (one whose message names a task counts already; for the others never
guess a task from a date or a file), old titles and descs, tasks without a recorded check: no mass
rewriting. Never edit `pm/ledger.jsonl` by hand.

## After

1. `rk index status`: the entries from before plus those you added.
2. The user's look, in A before the merge: three things they would look up, `rk find` each. Then
   `rk story --full`, or `rk ui` in their own terminal.
3. `rk close T-<n> --note "rk <version>; parts done: <...>; left out: <...>" --checked "<entries, the user's look>"`, then save.
4. **A**: `git -C <wt> status --short` prints nothing. Else save first: the merge brings only what is
   committed. Then, after the user's yes, in the project's folder: `git status --short pm/ AGENTS.md CLAUDE.md`
   prints nothing of the ledger, the config and the rule files. New lines: commit them first, as in "Set up".
   `?? pm/config.json`, new meanwhile: the user moves it aside and compares it afterwards. Then
   `git merge --no-ff -m "Merge the ledger migration" -m "Task: T-<n>" rk-migrate`.
   **B**: no commit of `pm/`.
5. `rk doctor`, from here on without `--repo`: no more hard findings than before the start. A, once the
   user is content: `rk teardown --branch rk-migrate`, then as the plan says.
6. Search by meaning, if it is on: `rk semantic on` once more here, and on every other computer after its
   install line.
7. Tell the user: a new session loads the new rules.

## Going back

- **A, before the merge**: the user runs `git worktree remove --force <wt>` and `git branch -D rk-migrate`.
- **A, after the merge**, only while no ledger line was added since. `git diff pm/ledger.jsonl` shows
  nothing but rk's `renumber` lines, if any (`git checkout -- pm/ledger.jsonl` drops them). Then
  `git revert --no-edit -m 1 <merge commit>`. It does not take back the commit hook, git's per-worktree
  setting, the branch, the worktree, and a `pm/config.json` that is not in git.
  After a later line never run it: git takes back the other files but keeps the migration's ledger lines.
  Put single things right with rk instead.
- **B**, by the user in their own terminal (the guard refuses it to agents):
  `cp <backup>/ledger-before.jsonl pm/ledger.jsonl`, and the same for `AGENTS.md`, `CLAUDE.md`,
  `pm/config.json` and the files of `pm/kinds/`. Every entry made since the backup is lost. rk then says
  that lines are gone: that is right here, do not put them back.
