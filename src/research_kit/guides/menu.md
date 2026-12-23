# Menu: pick what the kit does next in this repo

If the user's words already name an action (`init`, `add-kind`, `upgrade`, `sync`,
`migrate`, `close`, `prepare`, `resume`, `doctor`, `viewer`), skip the menu and run it (step 4).

1. Look at the repo first (nothing else yet): does `AGENTS.md` exist with a
   `<!-- research-kit:` stamp (or a legacy `<!-- paper-playbook:` stamp)? Read its
   appendix `Mode:` line and the kinds block.
2. Ask one question, "What do you want to do?" (via {{ASK}}). Put the option that fits
   the repo state first, labelled `(Recommended)`:
   - **Set up / extend repo**: no research-kit `AGENTS.md` -> init; else add a kind,
     or upgrade light -> full.
   - **Sync with templates**: dry run first, then sort DROPPED lines.
   - **Close a stage** (hide it when `Mode: light` and no stage is open): run the
     close checklist on an open stage.
   - **Compaction handoff**: prepare before a compact, or resume after it.

   Say with the question that `doctor` (check the ledger), `viewer` (open the
   ledger viewer) and `migrate` (bring a ledger from rk 0.2.x up to date) can be asked
   for by name.
<!-- rk:for claude-code -->

   In the same AskUserQuestion call, ONLY if neither `~/.claude/commands/rk.md` nor
   `~/.claude/commands/.rk-alias-declined` exists, add a second question "Install a
   /rk shortcut on this machine?" with options "Yes (Recommended)" (writes
   `~/.claude/commands/rk.md` so `/rk` ranks first in the slash menu), "Not now",
   "Never ask again". Yes -> Write `~/.claude/commands/rk.md` with exactly:

   ```
   ---
   description: research-kit menu (shortcut for /research-kit:rk)
   ---

   Invoke the Skill tool with skill `research-kit:rk` and args: $ARGUMENTS
   ```

   Never ask again -> Write an empty `~/.claude/commands/.rk-alias-declined`. Tell the
   user the shortcut works after a restart.
<!-- /rk:for -->
3. Follow-up question only where the choice is ambiguous:
   - Set up / extend in an initialised repo: "Add a kind" or "Upgrade to full" (hide
     upgrade when `Mode: full`); for "Add a kind", ask which (several may be picked,
     only kinds not yet active).
   - Compaction: "Prepare" or "Resume".
   - Close a stage: the stage this session claims (`running <sid8>` in
     `rk list --type stage`; the session start block names it); none claimed, or the
     user names another: ask which.
4. Run it, with the rest of the user's words (a folder, a kind, a stage, options):

   | Action | Follow |
   |---|---|
   | `init`, `add-kind`, `upgrade` | `rk guide setup`, the part of that name |
   | `sync` | `rk guide sync` |
   | `migrate` | `rk guide migrate` |
   | `close` | `rk guide close` |
   | `prepare`, `resume` | `rk guide compaction`, the part of that name |
   | `viewer` | `rk guide viewer` |
   | `doctor` | `rk doctor`: read-only; show its last line and every HARD finding, change nothing before the user says so |
