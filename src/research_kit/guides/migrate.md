# Migrate: bring a ledger that an older rk (0.2.x) wrote up to date

An old ledger works as it is; it only lacks what the newer search and overview use. This
guide looks first, shows the user what is missing, then fills in what the records hold,
one part at a time and each only with the user's yes. Nothing is guessed: what nobody
wrote down stays `not recorded then`. `rk` = the installed command (not on PATH: the line
the session start block prints).
<!-- rk:for claude-code -->
Claude Code: `/rk-migrate` runs this guide.
<!-- /rk:for -->

## Before

1. `rk --version` says 0.3.9 or later here and on every computer that uses this project (ask), else the
   user runs `uv tool upgrade research-kit` there and updates the plugin: an older rk may refuse the ledger.
2. Begun on another day? `rk search "bring the ledger up to rk"` then prints a task (else nothing);
   if `git worktree list` shows a branch `rk-migrate` (way A), ask with `--repo <that folder>`.
   `rk show` the task the same way: its note says which parts are done. Go on with the next one.
3. `git ls-files pm/ledger.jsonl` prints the name: way A. It prints nothing: way B.

| | A: `pm/` is in git | B: `pm/` is not in git |
|---|---|---|
| Work happens | on the branch `rk-migrate`, in a small worktree `<wt>` beside the project | in the project, after a backup |
| `rk` calls | from "Set up" on, each one ends in `--repo <wt>` (not `rk sync <wt>` and `rk guide`) | as they stand here |
| It arrives | with one merge, after the user's last look | at once |
| Going back (last section) | until the next ledger line after the merge | any time; entries made since are lost |

## Look (changes nothing; in the project's own folder)

| Run | It tells |
|---|---|
| `rk index status` | how many entries there are |
| `rk doctor --limit 0` | missing files, old rule files, tasks running since weeks (run none of its hints yet) |
| `rk list --limit 0`, `rk list --status planned --limit 0` | what is open; debts and questions planned for later |
| `rk list --type decision --status done --limit 1` | decisions in force (first line) |
| `rk list --type event --all --limit 1` | only `open 0 (running 0)` = the decisions were never sorted |
| `rk inforce --pinned` | what every session sees first; `no match for: decisions in force` = nothing is pinned |
| `rk trail --older` | commits that name a task, and those that name none |
| `rk semantic status` | whether search by meaning is on, and can run here |

The first message to the user holds one table: part, what is missing and how many, what it is
good for, how many agents it takes. Part 3: one per 100 decisions (each uses about 150,000 tokens)
and one for the second look. Part 4: one per 150 entries of its stages, one checker per about five
stages: `rk story --full | grep -e '^S-' -e 'not recorded then'` first lists every stage with what it
lacks below it (why, result), then again with its number of entries.
The message also says which way it is, A or B, and how to go back; for A the size of the worktree:
`git ls-tree -r -l HEAD | awk '/\tpm\/.*(\.md|ledger\.jsonl)$/ {s+=$4} END {print s/1e6, "MB"}'`.

Then ask two things (via {{ASK}}). Which parts to do, several may be picked, as four options: 1 and 2
together (small), 3, 4, 5; recommend the first two, and 4 when there are closed stages. And search
by meaning, unless it is on: `rk guide setup | grep -A 10 "search model:"` prints the question and its checks.
<!-- rk:for claude-code codex opencode vibe -->

**A team?** Only when the picked parts take more than three agents, ask that too (via {{ASK}}): a team
(recommended), or single helpers, one part after the other. In a team several agents read at the
same time, a critic of the strongest tier checks them, and this session stays free of the entries, so
it does not run full halfway. The reading costs about the same tokens either way; the critic and the
briefs come on top. Promise no time. Only on a yes: `rk guide team` and `rk guide brief`. Here seniors
sort (part 3) and draft (part 4), a critic takes the second looks, and parts 2, 3 and 4 may run at
once: every agent only writes files into `<dir>`, this session alone writes the ledger.
<!-- /rk:for -->

## Set up

**A.** `<wt>` = `../<project folder>-rk-migrate`, written as a full path. Uncommitted lines in
`pm/ledger.jsonl` are committed first, or the branch lacks them (the guard refuses agents a commit
of the ledger alone: the user runs it). Under `user commits` the user runs every git line of this
guide that changes something. Never check out the whole project there:

```
git worktree add --no-checkout -b rk-migrate <wt>
git -C <wt> sparse-checkout set --no-cone /AGENTS.md /CLAUDE.md /.gitattributes /.gitignore /pm/config.json /pm/ledger.jsonl '/pm/**/*.md' /pm/logs/migrate-0.3.9/
git -C <wt> checkout rk-migrate
```

Before the merge only two things reach the project, both inside its `.git`, tell the user: per-worktree
settings are switched on, and part 1 installs the commit hook. **Save** after each part: `git -C <wt> add -A`, then
`git -C <wt> commit -m "ledger migration, part <k>: <counts>" -m "Task: T-<n>"`. Then `git diff
pm/ledger.jsonl` in the project shows no line of yours. One there = a call without `--repo <wt>`:
stop and show it to the user. It is a normal ledger line: committed before the merge, it is kept.
A change (`set`, `close`) is made again with `--repo <wt>`; an added entry is not, it would be there twice.

**B.** No other session writes meanwhile. `<backup>` = `pm/backups/before-0.3.9_<date>`. Never copy all
of `pm/`, and no copy directly into `pm/`: rk takes `pm/ledger*.jsonl` for a second computer's ledger.

```
mkdir -p <backup>
cp pm/ledger.jsonl <backup>/ledger-before.jsonl
cp -R AGENTS.md CLAUDE.md pm/config.json pm/kinds <backup>/
wc -l pm/ledger.jsonl <backup>/ledger-before.jsonl
cksum pm/ledger.jsonl <backup>/ledger-before.jsonl
```

A file that does not exist is left out. Show the user the last two outputs: lines and checksums
are equal. **Save** after each part: `cp pm/ledger.jsonl <backup>/after-part-<k>.jsonl`.

**Both.** `<dir>` = `pm/logs/migrate-0.3.9` (A: in `<wt>`), `mkdir -p <dir>`. Log the choice and the work:

- `rk add event "ledger to rk 0.3.9: the user picked parts <...>"`
- `rk add task "bring the ledger up to rk 0.3.9" --link E-<n> --note "rk guide migrate, parts <...>; search by meaning: <yes or no>; before: <entries>, <last line of doctor>" --desc "<for a human>"`, then `rk start T-<n>`

After each part: `rk set T-<n> --note "part <k> done: <counts>"`, save, tell the user, and ask
whether to go on. They may stop after any part; "Before", step 2 finds the place again.

**Agents** (parts 3 and 4) read, you see only their files. Under about 100 entries do the reading
yourself; only the checks still need a fresh agent (via {{SPAWN}}). In a team too, send the briefs of
this guide without `rk task-brief` and without a `TASK:` or `DELIVERABLE:` line: the task above covers
them, and in way A the guard would look that line up in the project's own ledger and write there.
<!-- rk:for codex -->
Codex: the task name is `t_<n>_<name>` with the number of the task above (`t_300_sort1`); write
the brief into a file in `<dir>` and send its path. The guard looks for that task in the project's
own ledger: in way A log and start it there, before the branch is made, and commit it.
<!-- /rk:for -->
<!-- rk:for none -->
So here you read part by part yourself, and a check goes to a second session that the user
starts with the brief, or to the user.
<!-- /rk:for -->

**Way A, in every part and every brief: `--repo <wt>` on each `rk` call, or it writes into the project's own ledger.**

## Part 1: rule files and commit hook

`rk guide sync`, all of it (A: its folder is `<wt>`). It also installs the git hook that ties new
commits to their task. A stage is open: ask the user whether to do this now or after its close.
Done: `rk sync <folder>` says `up to date`.

## Part 2: missing files and leftovers

**Missing files**: "missing ref" in the list from the look. (Asked about `<wt>`, the doctor calls
every file missing that is not checked out there.) Each path once:

1. `git log -1 --format=%h --diff-filter=D -- <path>` finds the commit that took it away,
   `git show -M --name-status --format= <hash>` where it went (`R100 <old> <new>`; `<new>` gone too:
   the same again). No such line: `git ls-files "*<file name>"` lists files of that name.
2. Sure enough is git's `R` line, or the same content (`git show <hash>^:<path> | cmp - <new>`
   prints nothing). The same name alone is not: ask the user.
3. `rk reref <old> <new> --dry-run`, then without `--dry-run`: it changes every entry that
   names the path; a folder works too. A: first `git -C <wt> sparse-checkout add /<new>`; a large
   file, a folder or a file that is not in git waits, and is done in the project after the merge.
4. Found nowhere: it may lie on another computer or never have been in git. Show the
   user the list. Only what they call gone for good: `rk set <ID> --ref-drop <path>` (the
   history keeps the path). The rest stays a finding. Imported entries whose source is gone and
   folders of planned stages need nothing.

**Leftovers**: open and running tasks, debts, deferred questions, fetches and handoffs, also planned ones. For each,
`rk show` it and `rk find <its words>`: did a later entry settle it? Show one table (entry,
what the record says, proposal) and ask. Then `rk close <ID> --note "<settled by>" --link <ID>
--desc "<for a human>" --checked "<how we know>"`, or `rk drop` / `rk shelve` with `--note` and
`--desc`. No proof and no word of the user: it stays open. Done: every row has an answer.

## Part 3: arrangements of the day become events

`rk guide ledger`, "Sorting old decisions", has the rules. Numbers stay; events leave the
searches and the list of decisions in force.

1. `rk list --type decision --status done --limit 0 | grep -oE '^D-[0-9]+' > <dir>/ids.txt`,
   then `split -l 100 <dir>/ids.txt <dir>/part-`. One fresh agent per part, with this brief:

   ```
   You sort old decisions of <repo> into decisions and events. The rules: `rk guide ledger`,
   "Sorting old decisions". Your ids: <dir>/part-aa. Read every one with `rk show D-1 D-2 ...`,
   about ten ids per call, or the output is cut; `linked:` shows what builds on it.
   Write <dir>/marks-aa.txt, one line per id, each id once, nothing else:
     D-7 stays
     D-8 event
     D-9 unclear: <why, in a few words>
   `stays` also: a pinned one, and whatever a later entry gives as its reason. A close call is
   `stays`. `unclear`: an order that no entry shows as done, or what only the user can know.
   Judge the content, never the owner or a word in the title. Change nothing in the ledger.
   [way A] Every rk call except `rk guide` ends in `--repo <wt>`.
   ```
2. None forgotten: `cut -d' ' -f1 <dir>/marks-*.txt | sort > <dir>/marked.txt`, then
   `sort <dir>/ids.txt | diff - <dir>/marked.txt` prints nothing.
3. A second look: `sort -R <dir>/ids.txt | head -40 > <dir>/sample.txt`; another fresh agent
   gets the same brief with `sample.txt` and `second.txt` as its files, and not a word about
   the first marks. `cut -d' ' -f1,2 <dir>/marks-*.txt | grep -wFf <dir>/sample.txt | sort > <dir>/first.txt`,
   then `cut -d' ' -f1,2 <dir>/second.txt | sort | diff <dir>/first.txt -` shows where the two
   differ. More than three ids: sharpen the brief, sort again. Up to three: they count as `unclear`.
4. Show the user the counts, every `unclear` one, and ten random ones of each kind
   (`grep -h ' event$' <dir>/marks-*.txt | sort -R | head -10`, the same with `stays`), with
   title and content. More than two wrong: sort again. Put their answers into the marks.
   An order not done yet becomes a task first.
5. After their yes: `grep -h ' event$' <dir>/marks-*.txt | cut -d' ' -f1 | xargs rk set --type event`
   (`rk` not on PATH: `rk set <the ids> --type event`). It is one write: if rk refuses some
   (a sign-off, a spec, one that replaced another), nothing was written; mark those `stays`
   and run it again. Done: decisions in force = the number before, less the events.

A wrong one goes back at any time, one per call: `rk set D-<n> --type decision --owner <who decided>
--then "nothing:<why>" --because "<their words>" --desc "<for a human>"`. It then carries these
new texts; its old `not recorded then` does not come back.

## Part 4: why and result of closed stages

Closed stages only (an open one: after its close). One agent for about 150 entries, with this brief:

```
Write down afterwards why these closed stages of <repo> were opened and what they brought:
S-<n>, ... For each read `rk story --stage S-<n>`, `rk list --stage S-<n> --all --limit 0`, what
matters with `rk show` (about ten ids per call), and README.md and BRIEF.md in its folder. Write:
<dir>/S-<n>-result.txt: one to five lines, one sentence each, at its end the entries that prove
  it: `Buoy 3 has a linear drift model (T-1, D-4).` What holds now, what failed, what was left out.
<dir>/S-<n>-why.txt: line 1 why it was opened, in the user's words if a record has them, with its
  entries; line 2 the decisions it came from (not its sign-off); then up to seven lines
  `<ID>: <how the stage changed its course there>`. What no record says: `not recorded then`.
Claim no more than the entries say. An imported entry carries the day of the import, so take no
dates from it. Change nothing in the ledger.
[way A] Every rk call except `rk guide` ends in `--repo <wt>`.
```

1. **Check**: another fresh agent per about five stages gets the brief in `rk guide close`,
   "The result and its check", but reads `<dir>/S-<n>-result.txt` in place of
   `rk show S-<n> --field result`, writes `<dir>/S-<n>-verdicts.txt`, and judges the why file in
   its report. It never hears why you think a sentence holds.
2. Not `supported`: claim less or leave it out, then a new check. After two rounds, out.
3. The user reads all texts at once and says yes, or what to change (changed = checked again).
4. Per stage, with the names of the two agents:
   - `rk stage-result S-<n> --afterwards --why "<line 1>" --from D-<a>,D-<b> --turns <ID>,<ID> --who <writer>`;
     leave out what was `not recorded then`: these three can never be changed later
   - `rk stage-result S-<n> --afterwards --file <dir>/S-<n>-result.txt --who <writer>`
   - `rk stage-result S-<n> --afterwards --verdicts <dir>/S-<n>-verdicts.txt --who <checker>`;
     done: `rk story --stage S-<n>` shows the result as `checked`

## Part 5: what every session should see first

`rk pin --suggest` lists candidates. The user picks about ten at most that still bind: `rk pin D-<n>...`.
One without a desc gets it: `rk set D-<n> --desc "<what and why>"`, shown to the user first.

**Search by meaning**, after a yes and after the sorting: `rk guide setup | grep -A 5 "Search model yes"`
(A: `<repo_dir>` is `<wt>`). Done: `rk semantic status` says `semantic: on` and counts all entries.
After a no, `rk semantic on` can follow any day.

**What stays as it is**: old commits (one whose message names a task counts already; for the others
never guess a task from a date or a file), old titles and descs, tasks without a recorded check: no
mass rewriting. Never edit `pm/ledger.jsonl` by hand.

## After

1. `rk index status`: the entries from before plus those you added (the event, the task, new tasks).
2. The user's look, in A before the merge: three things they would look up, `rk find` each; then
   `rk story`, or `rk ui` in their own terminal. Does it tell the project as they know it?
3. `rk close T-<n> --note "rk <version>; parts done: <...>; left out: <...>" --checked "<entries, the user's look>"`, then save.
4. **A**, after the user's yes, in the project's folder: `git status --short pm/` prints nothing of the
   ledger or the config (new lines: commit them first, as in "Set up"), then
   `git merge --no-ff -m "Merge the ledger migration" -m "Task: T-<n>" rk-migrate`. A number given on
   both sides: the next rk call gives the later entry a new one and says so. **B**: no commit of `pm/`.
5. `rk doctor`, from here on without `--repo`: no more hard findings than before the start. A, once the
   user is content: `rk teardown --branch rk-migrate`, then as the plan says.
6. Tell the user: a new session loads the new rules. Search by meaning needs its install line and
   `rk semantic on` on every other computer; until then that one searches by words.

## Going back

- **A, before the merge**: the user runs `git worktree remove --force <wt>` and `git branch -D rk-migrate`.
- **A, after the merge**, only while no ledger line was added since: `git diff pm/ledger.jsonl` shows
  nothing but rk's `renumber` lines, if any (`git checkout -- pm/ledger.jsonl` drops them). Then
  `git revert -m 1 <merge commit>`. After a later line never run it: git takes back the other files
  but keeps the migration's ledger lines. Put single things right with rk instead.
- **B**, by the user in their own terminal (the guard refuses it to agents):
  `cp <backup>/ledger-before.jsonl pm/ledger.jsonl`, and the same for `AGENTS.md`, `CLAUDE.md`,
  `pm/config.json` and the files of `pm/kinds/`. Every entry made since the backup is lost. rk then
  says that lines are gone: that is right here, do not put them back.
