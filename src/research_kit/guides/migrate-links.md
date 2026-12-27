# Migrate, part 7: what came before old decisions

This part belongs to `rk guide migrate`, so begin there. It explains way A and way B, sets up `<wt>`, `<dir>`
and the task T-<n>, and says how to save after each part.

`rk trail --older` lists the decisions with nothing before them, because their trace starts at nothing.
This part looks for the entry that led to each of them and links it.

- It needs an rk whose `rk set --help` names `--link-drop`.
- It is only about decisions. Tasks without a link stay as they are.
- **Without a proof there is no link**, because a wrong origin is worse than none.
- A decision whose text says that it came from the user in a talk rightly stays without a link.
- A wrong link is taken back with `rk set D-<n> --link-drop <ID>`.
- The agents only write files into `<dir>`. This session alone writes the ledger, after the user's yes.
- **In way A, on this page and in every brief, each `rk` call ends in `--repo <wt>`.** Without it the call
  writes into the project's own ledger.

## The agents

- Each brief goes to a fresh agent (via {{SPAWN}}).
- Judge the agents by their files, not by their last message, because that message may not arrive.
- The prompt is the brief of this page, not one of `rk task-brief`. This also holds in a team and whatever
  the line above says.
- The prompt has no `TASK:` or `DELIVERABLE:` line. In way A the guard would look that line up in the
  project's own ledger and write there.
<!-- rk:for codex -->
- In Codex the task name is `t_<n>_<name>` with the number of the migration's task, for example
  `t_300_links1`. Write the brief into a file in `<dir>` and send its path.
<!-- /rk:for -->
<!-- rk:for none -->
- There are no agents here, so you look the decisions up yourself. The second look goes to a second session
  that the user starts with the brief, or to the user.
<!-- /rk:for -->

**The end of every brief** stands in place of `<end>`:

```
Change nothing in the ledger. From your first call on: one plain command per call, without `cd`, `&&`, `;`,
`>` or a loop. Read and write files with your file tools. In <dir> open only the files named here.
[way A] Every rk call except `rk guide` ends in `--repo <wt>`.
A command that a hook or a permission refuses: report its exact line and leave it. Never try it in
other words.
What comes out cut: read it again in smaller pieces. Never judge an entry you saw only in part. The
last line of your message says how many entries you saw only in part.
```

## Steps

The decisions go in batches of 25. The first batch runs to the end before the others start, so that the user
sees how much it brings and what it uses. After a stop, the files show where to go on: a batch still needs
the first step whose file is missing or fails its check.

1. **Cut the list into batches.** Do this once, and after part 3 if the user picked that part, because it
   takes decisions off the list. If `<dir>/ids-before-aa` is there already, the list is cut: go on where the
   files end.
   - Write the list: `rk trail --older --json | grep -oE '"nothing_before": .*' | grep -oE '"id": "D-[0-9]+"' | grep -oE 'D-[0-9]+' > <dir>/ids-before.txt`.
   - Shuffle and cut it: `sort -R <dir>/ids-before.txt | split -l 25 - <dir>/ids-before-`. The shuffling
     spreads each batch over the whole list, so that the first one tells something about the rest.
   - The files end in `aa`, `ab` and so on. Below, `<k>` stands for this end.
   - Ask the user to note their usage now (in Claude Code: `/usage`).
   - Do steps 2 to 8 for the batch `aa` alone.
2. **Look up.** Each batch goes to one agent of the middle tier. The agent opens the files that a decision
   names, because the entries alone rarely say where it came from. The brief:

   ```
   Which earlier entry led to each of these old decisions of <repo>? A wrong one is worse than none.
   Take the ids in <dir>/ids-before-<k> one after the other:
   1. Read the decision whole with `rk show`.
   2. Open every file that it names, below <the project's own folder>: its refs, the paths in its note, and the
      chat behind "decided in". Read around the place that the decision names. If a file has moved, look for
      its name.
   3. Look for the entry that came before it: a task, debt, decision, stage or event. Use `rk find <words>`,
      `rk search <text>` and `rk list --stage S-<n> --all --limit 0`. Read each candidate whole with `rk show`.
   Proof is one of these, and the words must stand in an entry or a file:
   - both name the same report, commit or review, and the decision answers it;
   - the user's words in the decision answer the other entry;
   - one names the other's subject, not only its field, and the other came earlier.
   It is no proof that two entries are near in time, belong to the same stage, use similar words or stand in
   the same long file.
   Many entries were imported at one moment. So go by the dates in their text and by `created`.
   Write <dir>/before-<k>.tsv with one line per link, each link once. Every decision has at least one line and at
   most three links. A line has four fields with a tab (here <tab>) between them:
     D-7<tab>T-4<tab>notes/audit-r1.md:12<tab>T-4 audit of the buoy fits
     D-8<tab>-<tab>D-8<tab>the user said so in a talk
   Field 1 is the decision. Field 2 is the earlier entry, or - when you found no proof.
   Field 3 is the ONE place where the proof stands: the id of an entry, or path:line.
   Field 4 is the proof, copied from that place letter by letter, in one piece, at most 25 words.
   Without a link, field 3 is what you read last, and field 4 says in your words what the text tells about
   where the decision came from.
   <end>
   ```
3. **Check the file.** This line prints nothing when every decision is there and no link stands twice:
   `{ cut -f1 <dir>/before-<k>.tsv | sort -u; cat <dir>/ids-before-<k>; } | sort | uniq -u; cut -f1,2 <dir>/before-<k>.tsv | sort | uniq -d`
   Then look up five of its quotes yourself. If one of them is not at its place, the whole file is made again.
4. **Let another agent judge the links.** It is a fresh one of the strongest tier for each batch. It gets
   only the pairs and not the proof, so that it judges for itself.
   - Write the order of the entries in the ledger: `rk list --all --limit 0 --json | grep -oE '"id": "[A-Z]+-[0-9]+", "type"|"lines": \[[0-9]+' | grep -oE '[A-Z]+-[0-9]+|[0-9]+$' | paste - - > <dir>/order.txt`.
   - Write the pairs: `awk 'NR == FNR {at[$1] = $2; next} $2 in at && at[$2] < at[$1] {print $1 "\t" $2}' <dir>/order.txt <dir>/before-<k>.tsv > <dir>/pairs-<k>.tsv`.
     This leaves out an entry that stands later in the ledger than the decision, for example because it was
     imported later. The trace would show it as something that came of the decision.

   The brief:

   ```
   Each line of <dir>/pairs-<k>.tsv names a decision and another entry of <repo>. Did the other entry lead to the
   decision? Some of the pairs are wrong.
   Read both entries whole with `rk show`, and the files that they name, below <the project's own folder>.
   Many entries were imported at one moment. So go by the dates in their text and by `created`.
   - yes: the other entry came earlier, and the decision answers it, rules on it or carries it on.
   - partly: it has the same subject and came earlier, but another entry or a talk was the cause.
   - no: it came later, or only the field, the time, the stage or the file is the same.
     It is also a no when the other entry is the work that the decision asks for.
   A wrong yes is worse than a wrong no.
   Write <dir>/judged-<k>.tsv with one line per pair and a tab between the fields: the two ids, then yes, partly
   or no, then the words that prove it or what is missing.
   If you come across a better entry for a decision, add its id as a fifth field.
   <end>
   ```

   - Check that every pair was judged. This prints nothing: `cut -f1,2 <dir>/pairs-<k>.tsv <dir>/judged-<k>.tsv | sort | uniq -u`.
   - Write down the better entries that no pair had: `awk -F'\t' 'NR == FNR {at[$1] = $2; next} $5 in at && at[$5] < at[$1] {print $1 "\t" $5}' <dir>/order.txt <dir>/judged-<k>.tsv | sort -u | sort - <dir>/pairs-<k>.tsv <dir>/pairs-<k>.tsv | uniq -u > <dir>/better-<k>.tsv`.
   - If that file has lines, another fresh agent judges them, because nobody confirms their own find. It gets
     the same brief with this file and writes `judged-<k>-better.tsv`. This is done once: what that agent
     calls better is not followed.
5. **Collect the links.** Only a yes of step 4 becomes a link. A `partly` and a `no` stay without one.
   `awk -F'\t' '$3 == "yes" {print $1 "\t" $2}' <dir>/judged-*.tsv | sort -u > <dir>/links.tsv`
6. **Show the user** how many decisions get a link, how many stay without one, and ten of the links with both
   entries whole and the proof beside them. Show the `partly` ones only when the user asks for them.
   - Count the decisions that get a link: `cut -f1 <dir>/links.tsv | sort -u | wc -l`.
   - Count the answers of the judges: `cut -f3 <dir>/judged-*.tsv | sort | uniq -c`.
   - Pick ten links: `sort -R <dir>/links.tsv | head -10 | tr '\t' '\n' | sort -u > <dir>/ids-ask-before.txt`.
   - Keep the text of the next line out of git: `echo 'read*' > <dir>/.gitignore`.
   - Write their entries whole, without the history and empty fields: `xargs rk show < <dir>/ids-ask-before.txt | grep -vE '^(label|type|owner|stage|created|updated|imported|history):|^  20[0-9-]+T|^ +(kit|sid|rules)=|^(links|refs|then|because|state): (not recorded then)?$' | fold -s -w 200 > <dir>/read-ask-before.txt`.
   - When the user refuses a link, change its `yes` to `no` in the `judged` file and do step 5 again. If it
     were only taken out of `links.tsv`, the next batch would bring it back.
   - When more than one of the ten is wrong, a fresh agent judges every `yes` again.
7. **Write the links** after the user's yes. This makes one call per decision:
   `awk -F'\t' '{d[$1] = d[$1] (d[$1] ? "," : "") $2} END {for (x in d) print x, "--link", d[x]}' <dir>/links.tsv | xargs -L 1 rk set`
   Links of an earlier batch are among them, and rk says `unchanged` for those.
8. **Let the user decide about the rest**, after the first batch.
   - Tell the user how many of the 25 got a clear yes, how many stay without a link, and how many batches are
     left.
   - Ask them to compare their usage with what they noted in step 1.
   - They decide whether the other batches run now, later or not at all.
   - The other batches go through steps 2 to 7. Many of them can run at once, so tell the user first how many
     agents that makes: two per batch, and one more where better entries are judged.

When all batches are done, `rk trail --older` lists only the decisions without a proof. They stay as they are.

Then save, and go on in `rk guide migrate`.
