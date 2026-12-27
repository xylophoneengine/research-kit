# Migrate, parts 3, 4 and 6: sort old decisions, why and result of closed stages, the repairs of old debts

These parts belong to `rk guide migrate`: begin there. It explains way A and B, sets up `<wt>`, `<dir>`
and the task T-<n>, and says how to save after each part. In each part agents read the entries and
write files into `<dir>`. This session alone writes the ledger, after the user's yes.

**Way A, on this page and in every brief: `--repo <wt>` on each `rk` call, or it writes into the
project's own ledger.**

## The agents

- One agent for every 250,000 bytes of text, rounded up. Give each about the same amount.
- Judge by their files, not by their last message: it may not arrive.
- Under about 100 entries do the reading yourself. Only the checks still need a fresh agent
  (via {{SPAWN}}).
- The prompt is the brief of this page, not one of `rk task-brief`, also in a team and whatever the
  line above says. It goes out without a `TASK:` or `DELIVERABLE:` line: in way A the guard would look
  that line up in the project's own ledger and write there.
<!-- rk:for codex -->
- Codex: the task name is `t_<n>_<name>` with the number of the migration's task (`t_300_sort1`).
  Write the brief into a file in `<dir>` and send its path.
<!-- /rk:for -->
<!-- rk:for none -->
- So here you read part by part yourself, and a check goes to a second session that the user starts
  with the brief, or to the user.
<!-- /rk:for -->

**Whole entries.** `rk show` of many ids reaches an agent cut, and nobody can judge half an entry. So
this session writes the entries into files first. `WHOLE <ids> <text>` below stands for this line. It
leaves out the history and empty fields, never a title, a desc, a note or a link:

```
xargs rk show < <ids> | grep -vE '^(label|type|owner|stage|created|updated|imported|history):|^  20[0-9-]+T|^ +(kit|sid|rules)=|^(links|refs|then|because|state): (not recorded then)?$' | fold -s -w 200 > <text>
```

`echo 'read*' > <dir>/.gitignore` keeps these texts out of git.

**The end of every brief**, in place of `<end>`:

```
Change nothing in the ledger. From your first call on: one plain command per call, without `cd`, `&&`, `;`,
`>` or a loop. Read and write files with your file tools. In <dir> open only the files named here.
[way A] Every rk call except `rk guide` ends in `--repo <wt>`.
A command that a hook or a permission refuses: report its exact line and leave it. Never try it in
other words.
What comes out cut: read it again in smaller pieces. Never judge an entry you saw only in part. The
last line of your message says how many entries you saw only in part.
```

## Part 3: arrangements of the day become events

What stays a decision and what becomes an event stands in `rk guide ledger`, "Sorting old decisions".
The numbers stay; events leave the searches and the list of decisions in force.

1. **Sort.** Write the ids, then the entries:
   `rk list --type decision --status done --limit 0 | grep -oE '^D-[0-9]+' > <dir>/ids.txt`,
   `WHOLE <dir>/ids.txt <dir>/read.txt`. Cut that into equal parts, `<m>` = its bytes / agents, rounded up:
   `awk -v m=<m> 'BEGIN {RS=""; ORS="\n\n"} {print > ("<dir>/read-" int(s/m)+1 ".txt"); s += length($0) + 2}' <dir>/read.txt`.
   One fresh agent per part, with this brief:

   ```
   You sort old decisions of <repo> into decisions and events. The rules, also which one wins, stand
   in `rk guide ledger`, "Sorting old decisions": read them first.
   Read <dir>/read-1.txt to its end. It holds every entry whole. Where the rules ask whether a later
   entry gives this one as its reason, `rk show` that later entry.
   Write <dir>/marks-1.txt, one line per id, each id once, nothing else:
     D-7 stays
     D-8 event
     D-9 unclear: <why, in a few words>
   `unclear` is an order to do something that no entry shows as done, the end of a rule that stands in another entry
   (`unclear: ends D-5`), what only the user can know, and an entry you could not see whole.
   <end>
   ```
2. **None forgotten, none twice**: this prints nothing.
   `cut -d' ' -f1 <dir>/ids.txt <dir>/marks-*.txt | sort | uniq -c | grep -v '^ *2 '`
3. **Second look** at every event, and at 20 of the others to see whether events were missed:
   `{ grep -h ' event$' <dir>/marks-*.txt; grep -h ' stays$' <dir>/marks-*.txt | sort -R | head -20; } | cut -d' ' -f1 | sort > <dir>/ids-second.txt`,
   then `WHOLE <dir>/ids-second.txt <dir>/read-second.txt`.
   A fresh agent of the strongest tier gets the same brief with that file, and with `<dir>/second.txt`
   for its marks. Tell it nothing about the first marks, and add one line: "In doubt `stays`. Write
   each of those as `D-7 stays: <why>`."
   An event is what both call one:
   `grep -h ' event$' <dir>/marks-*.txt <dir>/second.txt | sort | uniq -d | cut -d' ' -f1 > <dir>/events.txt`.
4. **Compare the parts**: `grep -c ' event$' <dir>/marks-*.txt`. Is one far from the others, for no
   reason in its content? Or did the second look call several of its `stays` an event? Then sort that
   part again, and never all of them. Its events that `second.txt` does not judge yet get a second look
   too. Add those marks to `second.txt` and run the last line of step 3 again, else `events.txt` lacks them.
5. **The user** gets two files:
   - every event as one line:
     `xargs rk show --field title < <dir>/events.txt | paste - - > <dir>/events-titles.txt`;
   - every `unclear` and ten random `stays`, whole:
     `{ grep -h ' unclear' <dir>/marks-*.txt <dir>/second.txt; grep -h ' stays$' <dir>/marks-*.txt | sort -R | head -10; } | cut -d' ' -f1 | sort -u > <dir>/ids-ask.txt`,
     then `WHOLE <dir>/ids-ask.txt <dir>/read-ask.txt`.

   Put their answers into `events.txt`. More than two of the ten wrong: sort the parts they come from
   again. An order that is not carried out yet becomes a task first.
6. **Write**, after their yes: `xargs rk set --type event < <dir>/events.txt`. It is one write: if rk
   refuses some (a sign-off, a spec, one that replaced another, one that others rest on, one still
   `to do`), nothing was written.
   Take those out and run it again.

Done: decisions in force = the number before, less the events.

A wrong one goes back at any time, one per call. It then carries these new texts:
`rk set D-<n> --type decision --owner <who decided> --then "nothing:<why>" --because "<their words>" --desc "<for a human>"`.

## Part 4: why and result of stages

An open stage gets only its why now: ask the user why it was opened, then
`rk stage-result S-<n> --afterwards --why "<their words>" --from D-<a>` (no `--from` when no decision
is recorded; neither can be changed later).

The rest is for closed stages; the user may pick some. For each:
`rk list --stage S-<n> --all --limit 0 | grep -oE '^[A-Z]+-[0-9]+' > <dir>/ids-S-<n>.txt`, then
`WHOLE <dir>/ids-S-<n>.txt <dir>/read-S-<n>.txt`.

Share the stages out by the bytes of these files. A stage above 250,000 bytes gets a writer of its own.
The writers' brief:

```
Write down afterwards why these closed stages of <repo> were opened and what they brought: S-<n>, ...
For each read `rk story --stage S-<n>`, <dir>/read-S-<n>.txt (its entries, whole), and README.md and
BRIEF.md in its folder. Then write two files.

<dir>/S-<n>-result.txt: one to five lines, one sentence each, at its end the entries that prove it.
  What holds now. What failed: a failed run, a blocked fetch, a wrong value, decided work never done.
  What was left out.
<dir>/S-<n>-why.txt:
  line 1: why it was opened, in the user's words if a record has them, with its entries;
  line 2: the decisions it came from: made before it opened, and they ask for it or for its work (not its
  sign-off, and none made inside it: that is a turn);
  then up to seven lines `<ID>: <how the stage changed its course there>`.
  What no record says: `not recorded then`.

The first line of both is for somebody who has not opened the project for a year: a plain sentence, no
short form unexplained.
  Good: `The water temperatures of all buoys can now be corrected for the slow drift of their sensors
  (T-1, D-4).`
  Not: `Drift model v2 done for B1 to B5 (T-1, D-4).`
Claim no more than the entries say. An imported entry carries the day of the import: take no dates
from it.
<end>
```

1. **Check.** Other fresh agents, shared out the same way, get the brief in `rk guide close`, "The
   result and its check", with these changes. Never tell them why you think a sentence holds.
   - They read `<dir>/S-<n>-result.txt` in place of `rk show S-<n> --field result`. They may also read
     the stage's own note: `rk show S-<n> --field note`.
   - The verdicts go into `<dir>/S-<n>-verdicts.txt`.
   - `<dir>/S-<n>-notes.txt` gets a verdict on each line of the why file, and the failures that no
     sentence mentions, with their entries. Say which stages that covers, and what a failure is, as in
     the writers' brief. A decision that was replaced later is no error in a why: it is history.
   - The end of every brief, as above.
2. **Correct.** This session corrects the drafts. A sentence that is not `supported` claims less or goes,
   and a failure from the notes file goes in. Another fresh agent then checks the new draft.
   What fails twice is taken out, also when it had passed before, and the user is told, with the verdict.
   If only a part of the sentence is wrong, take out that part, and the rest is checked once more. When a
   whole sentence goes, take its line out of the verdicts file too, because that file has one line per
   sentence, in the same order.
3. **The user** reads all texts at once and says yes, or what to change (changed = checked again).
4. **Write**, per stage. `<writer>` is the agent, or `lead` where this session changed the text;
   `<checker>` is the agent of the last check.
   - `rk stage-result S-<n> --afterwards --why "<line 1>" --from D-<a>,D-<b> --turns <ID>,<ID> --who <writer>`.
     Leave out what was `not recorded then`: these three can never be changed later.
     `--turns` stores the ids only; the texts beside them serve the check and the user.
   - `rk stage-result S-<n> --afterwards --file <dir>/S-<n>-result.txt --who <writer>`
   - `rk stage-result S-<n> --afterwards --verdicts <dir>/S-<n>-verdicts.txt --who <checker>`

Done: `rk story --stage S-<n>` shows the result as `checked`.

## Part 6: old repaired debts get the task that repaired them

Needs an rk whose `rk set --help` names `--fixes`; other computers only read it. The user's yes to this
part is enough: a second agent checks the list, not the user.

1. **Read out** every done debt that no task names:
   `rk trail --older --json | grep -oE '"id": "DB-[0-9]+"' | grep -oE 'DB-[0-9]+' > <dir>/ids-debts.txt`,
   then `WHOLE <dir>/ids-debts.txt <dir>/read-debts.txt`. More than one agent: cut it as in part 3, step 1,
   but into `read-debts-<k>.txt`. Each writes `repairs-<k>.tsv` or `again-<k>.tsv`; `cat` joins them.
2. **Look up.** One agent gets this brief. A fresh one of the strongest tier gets the same, with
   `again.tsv`, and hears nothing of the first list:

   ```
   Which task made the change that repaired each of these old debts of <repo>? A wrong task is worse than
   none: never go by a date or by what fits. Read <dir>/read-debts.txt to its end, whole entries.
   Read more with `rk show`, `git log`, `git show`. Look in this order until words say it:
   1. the debt's reason and checked, then its note: "fixed by T-4";
   2. commits that name it, but not a whole release: `git log --all --oneline -E --grep 'DB-7([^0-9]|$)'`;
   3. tasks that link to it or name it in their title;
   4. a commit that it names, if that commit is the repair and no landing or merge;
   5. only a batch is named: the design in the stage's folder, from debt to requirement to task.
   What misleads: a task that the debt links to mostly found it. A review, a look-up, a landing, a
   follow-up, an example or a parent task without a commit is no repair. A reason copied to several debts
   may name the task of another one. "T5" may be a step of a plan. Code taken away and a test written count
   as a repair; where the debt asks for a review or a live check, the task that did it repaired it.
   Write <dir>/repairs.tsv: one line per debt, each once, five fields, a tab (here <tab>) between them:
     DB-7<tab>T-4,T-9<tab>sure<tab>commit 1a2b3c4<tab>DB-7: columns by name
   All tasks that made the repair, lowest number first, - for none; sure, likely or none; where it stands
   (an entry's field, a commit, a file); the words there, 160 characters at most.
   sure: a record or commit names the task for this repair, not only its title or its batch. likely: one
   step is your own conclusion. none: say what is missing.
   <end>
   ```
3. **Check**: this prints nothing, and the same with `again.tsv`:
   `cut -f1 <dir>/ids-debts.txt <dir>/repairs.tsv | sort | uniq -c | grep -v '^ *2 '`.
   Look up five quotes of each list yourself. One is not there: that list is made again.
4. **What both call sure**, with the same tasks, is written:
   `awk -F'\t' '$3 == "sure" && $2 != "-" {print $1 "\t" $2}' <dir>/repairs.tsv <dir>/again.tsv | sort | uniq -d > <dir>/both.tsv`.
   Read each debt with its tasks, as both agents may have trusted the same wrong words:
   `tr ',\t' '\n\n' < <dir>/both.tsv | sort -u | xargs rk show --field title | paste - - > <dir>/titles.txt`,
   `awk -F'\t' 'NR == FNR {name[$1] = $2; next} {print $1, name[$1 ":"]; n = split($2, t, ","); for (i = 1; i <= n; i++) print "  " t[i], name[t[i] ":"]}' <dir>/titles.txt <dir>/both.tsv`.
   A line leaves `both.tsv` when a task does not fit the debt, is not done (`--field status` shows it), or
   is a landing, a review or a look-up that the debt did not ask for. Then one line per task:
   `awk -F'\t' '{n = split($2, t, ","); for (i = 1; i <= n; i++) {s = d[t[i]]; d[t[i]] = s (s ? "," : "") $1}} END {for (x in d) print x, "--fixes", d[x]}' <dir>/both.tsv > <dir>/fixes.txt`,
   then `xargs -L 1 rk set < <dir>/fixes.txt`. The ledger has one new line for each line of `fixes.txt` now,
   and none changes more than `fixes` and `links`.
5. **All others stay as they are.** Tell the user how many debts got a task and how many not, which are
   likely, differ or left in step 4, and the way back: `rk set T-<n> --fixes-drop DB-<n>`.

Done: `rk trail --older` lists only these. A staged debt is not among them: whoever lands its repair runs
`rk set T-<n> --fixes DB-<n>` while both are staged.

Then save, and go on in `rk guide migrate`.
