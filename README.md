# research-kit

Built with AI assistance (Claude Code).

A Claude Code marketplace for running science and lab projects with agent
teams: papers, research software, driver reverse engineering, experiments and
theses, alone or mixed in one repo. It ships a generic process file
(`AGENTS.md`), one short rule file per project kind, a `pm/` process folder,
a `/team` skill (named workers, an optional architect and two opus critics with different lenses),
worker agents pinned to an effort level, a "waste, don't delete" helper,
compaction handoff hooks and a local ledger viewer (it never writes the ledger; it
takes your notes and suggestions).

![The ledger viewer's board: running, open, deferred and done entries of this repo](assets/viewer-board.png)

The project ledger is one file the agents keep; the viewer shows it as list,
board, stages and timeline (see [The ledger viewer](#the-ledger-viewer)).

License: MIT (see `LICENSE`).

## Contents

- [Plugins](#plugins)
- [Install](#install)
  - [Quick start](#quick-start)
  - [Enable agent teams (needed by `/team`)](#enable-agent-teams-needed-by-team)
  - [Updating](#updating)
- [Kinds](#kinds)
- [ARS integration (`paper`, `thesis`)](#ars-integration-paper-thesis)
- [Example: a paper with a code part, end to end](#example-a-paper-with-a-code-part-end-to-end)
- [Zotero (`research-kit-lit`)](#zotero-research-kit-lit)
- [Light vs full](#light-vs-full)
- [The `pm/` folder](#the-pm-folder)
- [Commands](#commands)
- [Stage lifecycle](#stage-lifecycle)
- [How sync works](#how-sync-works)
- [After a kit update](#after-a-kit-update)
- [/team flow](#team-flow)
- [Best practices for teams](#best-practices-for-teams)
- [Surviving compaction](#surviving-compaction)
- [The v0.3 prototype](#the-v03-prototype)
- [Deleting is off](#deleting-is-off)
- [Optional external tools](#optional-external-tools)
- [Development](#development)

## Plugins

| Plugin | Contents |
|---|---|
| `research-kit` (core) | skills `research-kit`, `team`, `waste`, `surviving-compaction`; commands `rk-*`, `s-comp`; agents `worker-{low,medium,high,xhigh}`, `fetcher` (lean lookups); hooks. The `rk` command (ledger, `rk doctor`, the viewer `rk ui` with its built bundle in `src/research_kit/ui/dist/`, the AGENTS.md template and all kind files) is a separate package in this repo's `src/research_kit/`, see Install |
| `research-kit-lit` (optional) | skill `zotero` (tested Zotero MCP procedure, preflight, stop conditions), agent `zotero-worker`; for the `paper` and `thesis` kinds |

The full name always works: `/research-kit:<name>` for commands and skills,
`research-kit:<name>` for agents. A skill also answers to its bare name (`/team`)
unless another command already uses that name; for commands and agents Claude
Code's docs promise only the prefixed name.

## Install

Two parts: the `rk` command (the ledger, `rk doctor`, the viewer; one copy per
machine) and the plugin (skills, commands, agents, hooks). From 0.3.0 on the
plugin needs the `rk` command: the hooks call it and no longer carry a copy of it.

```
uv tool install git+https://github.com/xylophoneengine/research-kit
```

or, with pipx, the same address: `pipx install git+https://github.com/xylophoneengine/research-kit`.
From a local clone instead: `uv tool install /path/to/research-kit` (or `pipx
install /path/to/research-kit`). Check with `rk --version`. The hooks look for
`rk` in `$RK_BIN`, then on `PATH`, then in `~/.local/bin`, where both tools put it.

Optional, meaning-based search (off unless you turn it on, see "Meaning-based
search" below): the install extra `semantic` adds three packages (onnxruntime,
tokenizers, numpy) for a local embedding model:

```
uv tool install --python 3.12 "research-kit[semantic] @ git+https://github.com/xylophoneengine/research-kit"
```

It needs Python 3.11 or newer, no Intel Mac and macOS 14 or newer; elsewhere the
extra installs nothing and `rk semantic status` says why. Word search is the same
with or without it.

```
/plugin marketplace add xylophoneengine/research-kit
/plugin install research-kit@research-kit
/plugin install research-kit-lit@research-kit     # optional, Zotero users
```

From a local clone instead: `/plugin marketplace add /path/to/research-kit`.

Then restart Claude Code (or `/reload-plugins`). Requirements: `bash`,
Python 3.9+ (stdlib only; `python3`, `python` or `py -3`), `git`, and `uv` or
`pipx` for the `rk` command. The core needs no package; only the optional
`semantic` extra above adds three.

Without `rk` the plugin tells you, at session start and with each prompt:
`[research-kit] rk is not installed: run "uv tool install git+https://github.com/xylophoneengine/research-kit" (or pipx install with the same address), then start a new session. Until then team briefs are refused and the start block and decision pointers are off.`

Deletes and writes to the ledger files are refused with or without `rk`.

Windows: `rk` (ledger, doctor, viewer) and the hooks run there; verified in
simulation, not yet on a Windows machine. Install Git for Windows: the hooks
need its Git Bash (an unusual install location goes in
`CLAUDE_CODE_GIT_BASH_PATH`). Without Git Bash, Claude Code runs hooks in
PowerShell, where they do not start. On Windows the delete guard denies a
commit whose `-m` message has a line starting with `rm`, `del` or
`Remove-Item`; write that message to a file and commit with
`git commit -F <file>`. A repo inside a cloud-synced folder (OneDrive, Dropbox and the like)
can keep `pm/STATUS.md` locked while the sync client reads it. Then `rk` still
writes the ledger and prints `warning: ledger written, but pm/STATUS.md is
locked ...`; `rk render` refreshes `STATUS.md` once the lock is gone.

### Quick start

1. Enable agent teams (below), restart.
2. In your project repo (must be a git repo): `/rk-init`. Pick kinds, light or
   full, and who commits.
3. Start work: `/team <task>` (or `/team juniors=1 critics=1 <task>` for a
   small one). In full mode, open a stage first (`rk add stage <kind>-<topic>
   --open --desc "<what it is for>"`, see Stage lifecycle).
4. Before a compact say `get ready for compact`; after it the session resumes
   from the handoff file.
5. When the plugin updates: `/rk-sync` (dry run), sort DROPPED lines, then
   `/rk-sync --write`.

### Enable agent teams (needed by `/team`)

`/team` spawns named teammates that stay addressable (`SendMessage`) and can be
reused across rounds. That is Claude Code's experimental agent-teams feature;
without it a named spawn is a one-shot subagent. Turn it on in
`~/.claude/settings.json` (merge into an existing `env` block):

```json
{
  "env": {
    "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1"
  }
}
```

Restart Claude Code. Check: in a new session, `/team juniors=1 critics=0 <tiny task>`
should show a teammate named `jr1` that you can message after it finishes.

#### Teammate mode

`teammateMode` (in `/config`) decides where teammates run:

- `"in-process"` (recommended): teammates run inside the lead's session, no
  extra panes.
- Split-pane modes (`tmux`, `iterm`, `auto`): each teammate opens its own
  terminal pane. Readable for two or three teammates, crowded for a big team.

Teammates may start their own subagents (web lookups, fetches). `/team`
briefs make them use an agent type that can write files, run it in the
foreground and write results next to the teammate's report as
`<name>-r<round>-sub<k>.md` (the open stage's `notes/team/`; light mode or no
claimed stage: `pm/logs/team/<run>-<token>/`), so long results never land in the lead's
context.

Start Claude in a project folder you have trusted before: teammates start in
the lead's folder, and the home folder asks for trust every time.

### Updating

Plugins install as a copy. After pulling a new version (or editing a local
clone), run `claude plugin marketplace update research-kit`, then
`/plugin` -> update `research-kit` (and `research-kit-lit`), and restart. The
`rk` command updates on its own: `uv tool upgrade research-kit` (pipx: `pipx
upgrade research-kit`). Keep the two on the same version; a session start that
finds them apart prints one line naming both versions and the two commands.
Then bring each repo along: [After a kit update](#after-a-kit-update).

From 0.2.1: a ledger that holds a shelved entry needs kit 0.2.1 or newer in
every session that opens the repo. An older kit refuses it with an
unknown-status error: update the kit, do not edit the ledger line.

From 0.2.5: a ledger with a planned stage or a staged entry needs kit 0.2.5 or
newer in every session (plugin update per session); an older kit refuses it with
an unknown-status error. Ledgers that use neither stay readable by 0.2.4, but
open entries of an imported shelved stage now show as shelved and leave the
open list.

From 0.2.8: entries carry `desc`, `files`, `branch` and `commits`. A 0.2.7
`rk` that meets such a ledger fails with "field files must be a string or
boolean"; update every machine and restart old sessions. A newer `rk` meeting a
line written by a still newer kit stops with "line N was written by kit X,
newer than this rk (Y): update research-kit, then run rk-sync and rk-doctor".

From 0.2.9: `rk stage-open`, `rk add stage --open`, a stage `rk reopen` and
`rk stage-claim` write claim lines (session id set). A 0.2.8 `rk` refuses the
whole ledger once one such line is in it, with the "written by kit X" message
above: update every machine first, then restart old sessions.

From 0.2.10: `rk stage-unclaim` writes a claim line with an empty session. A
0.2.9 `rk` refuses the ledger once one is in it (the same "written by kit X"
message); from 0.2.10 on, a line of an unknown event or a bad claim line ends
its error with "a newer research-kit may have written it: update the plugin".

## Kinds

One file per kind, copied to `pm/kinds/<kind>.md` in your repo. Add kinds as
the repo grows; stages of different kinds can run in parallel.

| Kind | For | Core ideas |
|---|---|---|
| `paper` | writing a research paper | literature pipeline, writing stages, citation rules, reference manager |
| `software` | apps, libraries, tools built by an orchestrator plus implementers | spec and failing test first, tests never weakened, gate script, git policy |
| `reverse-eng` | reimplementing a vendor-closed driver or protocol | scope statement, pinned vendor material, capture first, `PROTOCOL.md`, fake transport and replay |
| `experiment` | measuring on a rig, instrument or simulator | agents never touch hardware unless the user explicitly tells them to, run records, dry runs not quotable, write-once analysis |
| `thesis` | assembling a thesis | paper kind plus carrying evidence tags and stage notes over from earlier projects |

```mermaid
flowchart LR
  C["core AGENTS.md: roles, /team, stages, evidence, ledger, waste"]
  C --> P["paper"]
  C --> S["software"]
  C --> R["reverse-eng"]
  C --> E["experiment"]
  C --> T["thesis"]
  R -. "implementation stages" .-> S
  R -. "hardware rule" .-> E
  T -. "reads" .-> P
```

Every kind file stays under about 150 lines and is read once per session; the
appendix of `AGENTS.md` lists the active kinds.

## ARS integration (`paper`, `thesis`)

The `paper` kind runs its literature and writing stages on the
[academic-research-skills](https://github.com/Imbad0202/academic-research-skills)
plugin (ARS). Full rules: `pm/kinds/paper.md` sections P0, P2 and P5.8.

- First session in a paper repo: the lead checks ARS is installed and stops if not.
- ARS runs inside the team model, not beside it: interactive modes (plan,
  Socratic dialogue) run in the lead session; modes that write a deliverable run
  in a named teammate; critics review every ARS deliverable like any other.
- Invoke the parent skill with a mode argument on the session model (most light
  `/ars-*` commands pin a smaller model). Outputs go to the stage folder; the
  stage README records skill + mode + version.
- ARS reads your sources only through a Material Passport (`passport.yaml`)
  built from the ledger by a converter script and rebuilt after every ledger
  change; without it ARS searches external databases instead.

| Paper stage | ARS skill (mode) |
|---|---|
| goal + lit-scan | `deep-research` (`three-way-scan` / `lit-review`; `socratic` optional) |
| scan update | `deep-research` (`three-way-scan` / `lit-review` / `fact-check`) |
| plan | `academic-paper` (`plan`), lead session |
| outline | `academic-paper` (`outline-only`) |
| full draft | `academic-paper` (`full`); `academic-pipeline` only phase by phase |
| review | `academic-paper-reviewer` (`full` / `methodology-focus`) |
| revision | `academic-paper` (`revision` / `revision-coach` / `rebuttal-audit`), then reviewer `re-review` |
| finalize | `academic-paper` (`abstract-only`, `citation-check`, `disclosure`, `format-convert`) |
| systematic reviews only | `sr-screener` (ARS >= 3.23.0), on user request |

Seed, source-sync and benchmark stages use no ARS. The `thesis` kind reuses
the paper pipeline.

## Example: a paper with a code part, end to end

One repo, kinds `paper` + `software`, full mode. One stage per session; each
stage opens in a fresh session named after its folder (`/rename`).

| Session | You type | What happens |
|---|---|---|
| setup | `/rk-init` (kinds: paper; full; user commits) | `pm/` tree, appendix, `.gitignore` block (local-only: `pm/config.json` and an exclude block instead). Paper first-session steps: ARS check, library tag asked (e.g. `mypaper`), appendix lines (title, venue, authors, topic) |
| 01 | `/rename MYP_01_paper_goal-scan`, then "open stage: goal + lit-scan" | Lead writes `BRIEF.md` with a `Done when`. Lead runs the GOALS dialogue (`deep-research`, `socratic`) and writes `pm/living/GOALS.md`; you confirm. `/team`: a teammate runs `deep-research` `three-way-scan` into `deliverables/`; `crit1` + a disposable critic review into `notes/` |
| | "close stage" (or `/rk-close 01`) | Close checklist: `Done when` output pasted; every stage task done, dropped, shelved, re-staged or deferred; `pm/README.md` numbers and traps; handoffs closed; kind freeze steps; chat archive (main transcript copied last); your sign-off asked with the `rk doctor --stage` output and logged as a decision; `rk stage-close` as the last ledger step; then the `rk teardown --stage` plan shown to you and run with `--run` (worktrees and branches of finished tasks; KEEP rows named). Stage is frozen |
| 02 | "open stage: source sync" | `/team` with `research-kit-lit:zotero-worker` teammates: preflight, import, tag, ledger = PDFs = library entries; corpus passport rebuilt for ARS |
| 03 | `/rk-add-kind software`, "open stage: software solver" | Software kind in parallel (one open stage per kind): design via `superpowers:brainstorming` or grilling, plan via `writing-plans`, build via `/team`; numbers stamped at a clean commit go to "Load-bearing numbers" in `pm/README.md` |
| 04 | "open stage: plan" | `academic-paper` `plan` in the lead session (dialogue with you): `chapter_plan.md`, `insight_collection.md`; your decisions logged in the ledger |
| 05-06 | "open stage: outline", then "full draft" | `academic-paper` `outline-only`, then `full`, each in a named writer teammate, reading the passport; every claim in `claims_register.md` has an owner file |
| 07-08 | "open stage: review", then "revision" | `academic-paper-reviewer` `full`, then `academic-paper` `revision` + reviewer `re-review` |
| 09 | "open stage: finalize" | `abstract-only`, `citation-check`, `disclosure`, `format-convert`; done when `citation-check` has no open error |

Any session: "get ready for compact" writes a handoff in `pm/handoffs/compact/`,
then `/compact`, and the session resumes from it. A blocker or a question only
you can answer goes to the ledger as a `deferred` entry (owner: user); the lead
asks instead of guessing. A decision is logged once you have made it.

After stage 03 the repo looks like:

```
pm/stages/01-paper-goal-scan/       closed: BRIEF, README, deliverables/scans, notes/critic reviews
pm/stages/02-paper-source-sync/     closed: ledger sync check, passport
pm/stages/03-software-solver/       open:   plan, code, run sheet, numbers
pm/living/GOALS.md  pm/living/paper_ledger.md  pm/README.md (Load-bearing numbers)
paper/library/pdfs/                 (manuscript/ appears at the draft stage)
```

Light mode works the same without stage folders: `/team` tasks, critics into
`pm/logs/team/<run>-<token>/`, the stage tables as a checklist.

## Zotero (`research-kit-lit`)

Optional add-on for kinds that keep a literature library. It drives
[Zotero](https://www.zotero.org) through the
[Zotero MCP server](https://github.com/54yyyu/zotero-mcp) (`zotero-mcp-server`,
tested 0.15.2) and enforces one hard rule: **PDF and file bodies never go to
zotero.org storage** (small quota); files sync through your own WebDAV server.

Setup, once per machine:

1. Zotero desktop: Settings > Sync > File Syncing = WebDAV (your server);
   Settings > Advanced > allow other applications to communicate with Zotero
   (local API on `127.0.0.1:23119`). Local MCP writes need a recent Zotero.
2. Install the server into its own environment (see its README), e.g.
   `python3 -m venv ~/venvs/zotero && ~/venvs/zotero/bin/pip install zotero-mcp-server`.
3. Register it with Claude Code under the name `zotero`, in local mode, with the
   SQLite search backend and an empty API key (the empty key masks any key your
   shell exports, so the MCP has no path to zotero.org):

   ```
   claude mcp add zotero -s user \
     -e ZOTERO_LOCAL=true -e ZOTERO_SEARCH_BACKEND=sqlite -e ZOTERO_API_KEY= \
     -- ~/venvs/zotero/bin/zotero-mcp
   ```
4. Optional, only for the preflight's `--file-check`: a read-only
   `ZOTERO_API_KEY` and `ZOTERO_LIBRARY_ID` exported in your shell, never in the
   MCP env.

Use:

- The `zotero` skill holds the tested procedure: preflight script
  (`skills/zotero/scripts/preflight.py`, run before the first write each
  session), recipes, stop conditions and pitfalls. Load it before any write.
- Teammates that touch Zotero run as agent type `research-kit-lit:zotero-worker`
  (stop conditions built in).
- Any doubt (hybrid/web mode, "Web API credentials: set", quota or zotero.org
  text in an error): the agent stops and asks you; it never works around it.
- Group libraries: WebDAV serves My Library only, so group items get tags, not
  attachments.

## Light vs full

Chosen at `/rk-init`, stored as `Mode:` in the appendix.

Light keeps roles, `/team`, the critics, evidence tags, the ledger, logs and
handoffs; full adds stage folders, stage tables and
the close checklist.

`/rk-upgrade` turns light into full; nothing is downgraded.

## The `pm/` folder

```
pm/
  README.md         finding aid: stages, "Load-bearing numbers", "Do not quote"   committed
  ledger.jsonl      tasks, decisions, deferred items, stages: append-only log      committed
  STATUS.md         generated open list + shelved, rebuilt after every write      gitignored
  viewer-notes.jsonl  your notes from the viewer: append-only                     gitignored
  inbox.jsonl       your suggestions from the viewer: pending, taken or dismissed gitignored
  living/           GOALS, edited in place                                        committed
  kinds/            active kind files (replaced on sync)                          committed
  stages/NN-<kind>-<topic>/                                                       committed, except chat/
    README.md BRIEF.md LEDGER.md deliverables/ notes/ code/ chat/                 chat/ gitignored
  handoffs/open/    work packages for later sessions                              committed
  handoffs/done/    executed work packages                                        committed
  handoffs/compact/ handoff-<date>-<token>.md + hook-made auto-<stamp>-<token>.md  gitignored
  logs/             run and implementation logs; team/<run>-<token>/ = reports      committed
                    and critic reviews outside a stage (in a stage: notes/)
  reviews/          older critic reviews outside stages (light mode)              gitignored
  scratch/          throwaway work                                                gitignored
  waste/            discarded files + LEDGER.md                                   gitignored
```

### The ledger

Tasks, decisions, deferred items, fetches, debts, handoffs and stages live in one
append-only event log, `pm/ledger.jsonl`. Only the `rk` subcommands read or
write it (the installed `rk` command, see Install); a hook blocks hand
edits of the log and of `pm/STATUS.md`, and another refuses a team brief whose
`TASK:` ids are not open tasks. Every write prints a receipt such as
`logged D-41: ...`, and `pm/STATUS.md` is regenerated after it. Every event
carries the kit version and the session id (`rk show` prints them), the way
from an entry to the archived transcript. A `--ref` must name an existing file
in the repo (a `://` URL, `doi:` or `arXiv:` passes; a path outside the repo is
refused; an absolute path inside it is stored repo-relative; checked against
the main checkout, so in a worktree merge first). `close`, `drop`, `shelve` and
`reopen` also store their `--note` whole as the entry's `reason` (why it has its
current status; `rk show` prints it). `rk stage-close` writes the stage's
`pm/stages/<stage>/LEDGER.md`: generated, frozen with the stage, never edited by
hand; it shows what was known at close and a later `rk set` does not rewrite it.
A stage closed too early comes back with `rk reopen S-n --note "<why>"`
(refused for a stage without a
folder); its next `stage-close` needs a new sign-off and writes the record
again, with each open span and each reopen. Statuses of an entry: open,
running, staged (work done on a branch, not landed: `rk staged ID --note
"<branch, commit>" --desc "<for a human>"`; it stays in the open list, `rk list --status staged` shows
only those), done, dropped, shelved, superseded; a stage also planned. Staged
work lands with `rk close` (each) or `rk land` (all staged, or the named ones);
a staged task blocks `rk stage-close` like an open one. An open entry in a
planned or shelved stage is stored open but shown as planned (shelved): out of
the open list and its counts, listed by `rk list --status planned` or `rk list
--stage S-n`, open again by itself at `rk stage-open`; the `planned N:` line of
`rk list` gives each stage's entry count (`~02 paper-c (2 entries)`), and `rk
show` names the stored and the shown status.

```
rk add <type> <title> --desc T  log a task, decision, deferred item, ...; --desc (full sentences for a human) is required, --note is the agent trace (a task needs it); imports are exempt
rk add stage <kind>-<topic> --desc T  plan a stage (--open: open now; --follows, --before, --after)
rk start|close|drop|reopen  change status (close and drop take --note and --desc: --desc is full sentences for a human, --note the agent trace; an old entry without a desc cannot be closed, dropped, shelved, staged or landed until `rk set ID --desc` gives it one)
rk shelve                   known, not planned now: leaves the open list (needs --note and --desc)
rk close|drop|shelve|reopen|set ID...  several ids: one write, one receipt line each, one bad id refuses all;
                            shared options only (--note, --ref, --link, but reopen takes no --link; set: --owner,
                            --stage; drop/shelve: --desc fills entries without one); `rk reopen S-n T-m`
                            reopens a closed stage and a task in it in one call (the task alone is refused)
rk staged ID... --note T --desc T  work done, not landed (--ref R); stays open-listed, shown by rk list --status staged; records the files of branch t/<ID> against the base branch (read-only git)
rk land [ID...] --note T [--desc T]  close every staged entry, or the named ones (--stage S-n limits it; the desc comes from staged unless given)
rk teardown [ID...] [--stage S-n] [--branch NAME...] [--base NAME] [--run]   worktrees and branches of finished tasks (and named --branch ones): a plan (REMOVE / KEEP rows, KEEP says why, the ignored files a removal takes); --run removes the REMOVE rows (tip on the base, worktree clean, never --force; you are asked once); no ledger event; git 2.36+ reads every worktree path whole; with an older git teardown reads the plain list only when it matches git's own worktree records, and any doubt (such as a newline in a worktree path) refuses the whole run
rk search --file PATH       the entries that touched a file
rk set | rk supersede       edit fields (--ref-drop PATH removes a wrong ref); replace a decision (supersede needs --owner and --desc)
                            --stage of every type but task and stage (e.g. debt, deferred, fetch,
                            handoff) = raised in: while open it may be put into a closed
                            stage by add, set or import, and start / reopen work there
                            (an open or running task cannot)
                            stages only: --status planned|shelved|dropped (--note needed),
                            --before|--after S-n (order planned stages)
rk list | show | search     open items (--all: closed and shelved; --status S: one status; --status open also lists a claimed stage), one or more entries, text search; list and show take --json (one line: {"entries": [...]}); show also prints the notes that link the entry or an entry it supersedes
rk recent                   newest events
rk import FILE.jsonl        legacy history into the ledger, marked imported (--dry-run lists each would-be entry first); every row needs an owner and every done, dropped or decision row a note, also for `rk add --imported`
rk note add "T" [--link ID]... --who N | rk note list [--link ID] [--json]  your viewer notes: agents read them and add their own (no edit, no remove)
rk inbox [--json] | rk inbox take I-k | rk inbox dismiss I-k --note N --desc T  the viewer's pending suggestions: take turns one into an entry (a task needs --note), dismiss needs your yes
rk ui [--port N]            local browser view of the ledger, notes and inbox; never writes the ledger (see below)
rk doctor [--stage S-n]     read-only check of ledger, folders, git: exit 1 on hard findings (SOFT: also a claim line on a stage that is not open, and imported entries whose source file is gone)
rk reref OLD NEW [--dry-run]   point refs at OLD to NEW, after a file was moved by hand
rk stage-open S-n [--follows S-m]   open a planned stage: next NN, folder renamed, refs rewritten
rk stage-unclaim S-n --note N   pause a stage: any session frees its claim (plain open, N stored as reason, shown at session start; a running task of it is named in a warning); rk stage-claim S-n takes it again
rk stage-rename S-n <kind>-<topic> [--note N]   rename the kind-topic part of a stage title (a done stage needs --note)
rk stage-close S-n --sign-off D-m   close a stage, the last ledger step; runs the doctor --stage checks first
rk render                   rebuild pm/STATUS.md
rk brief-check              the brief gate the hook calls
rk find | inforce | pin | brief | focus | story | trace | index   v0.3 prototype: see "The v0.3 prototype" below
```

Design step (AGENTS.md 3.3): the user's yes to a stage's spec is a user decision labelled `<stage code>/SPEC` (e.g. `03/SPEC`); while an open stage has none, the session start block prints `spec: S-<n> <stage> has no user decision labelled <stage code>/SPEC (AGENTS.md 3.3)`. No command is refused.

`rk-init` also appends a marked block to `.gitignore` (`pm/waste/`,
`pm/handoffs/compact/`, `pm/scratch/`, `pm/reviews/`, `pm/stages/*/chat/`,
`pm/STATUS.md`, `pm/viewer-notes.jsonl`, `pm/inbox.jsonl`, `_dry/`); rerunning it
never duplicates the block or touches your lines. The notes and inbox files stay
out of git in every repo, also where `pm/` is tracked.
It also writes a marked block into `.gitattributes` with `pm/ledger.jsonl merge=union`,
so branch merges of the append-only ledger do not conflict.

With `--pm local` (the local-only `/rk-init` question, asked with the kinds, mode and git policy questions, yes; `rk init` and `rk sync <repo_dir> --pm local|tracked [--write]` take the same flag), `pm/config.json` holds `{"pm": "local"}` and a `research-kit (local only)` block goes into git's exclude file (`.git/info/exclude`) instead of `.gitignore` and `.gitattributes`. `sync --pm local` is refused while `pm/` has files in git; `sync` without `--pm local` is refused while the appendix says `Git policy: integrator commits` (integrator needs a local-only `pm/`). In a local-only repo `rk doctor` starts with `pm: local only (pm/config.json): git checks on pm/ skipped`. Note: git's exclude file only hides untracked files, so an `AGENTS.md` or `CLAUDE.md` that is already in git keeps showing its changes.

### The ledger viewer

`/rk-viewer` (or `rk ui` in a terminal) serves a web page for
`pm/ledger.jsonl` and opens it in your browser. Tabs: list, board, stages,
timeline, notes and inbox; a search box (also Ctrl/Cmd-K) finds an entry by id, title,
desc or note, and a detail pane shows one entry with its history. The stages
tab shows one block per stage, and one for `unstaged / backlog`, each with its
entries as cards, in the sort chosen in its sort menu; a block gives the stage's
span of days, and a planned stage its place in the queue instead. When a stage
filter is set the tab shows only the filtered stages. The timeline tab is the
log of events.
On the board a card of a staged entry carries a stage chip: the stage id
(`S-5`, its title as tooltip; dashed border for a planned stage), none for
backlog; cards of a planned or shelved stage are dimmed. Each card also shows the
day it entered its column: `created` (open, planned, deferred), `started`,
`staged` or `closed` (done, dropped, shelved, superseded) with a short date.
Reorder the board columns by dragging a column header or with the arrow buttons
in it; "reset order" restores the default; the order is kept in the browser
(`localStorage`; without it the default order is used). The status `staged`
(done, not landed) has its own amber badge,
filter entry and board column between running and done, is in the default list
filter with open and running, and is not counted as open. Every badge, filter,
count and board column uses the status the kit shows for an entry (`shown`): an
open entry of a planned stage reads `planned`, of a shelved stage `shelved` (the
detail pane says what is stored), and the planned and shelved board columns list
each stage card followed by its entries, in the chosen sort; the planned column is
on the board by default only when the ledger holds something planned (it then
stays while you filter), and a column you switched yourself stays as you set it.
`all` in a filter menu means all, also for owners or stages that appear
later. Your own notes go beside the ledger, never into it: the detail pane has a
Notes section (your notes on that entry, which you can edit and remove, then the
agents' notes under their own heading, which you can remove; an add box), and
the notes and inbox tabs work like the list tab (rows, a filter bar, the search
box, Up/Down, a detail pane). The notes tab lists every note, newest first,
filtered by author or by a linked entry or stage; its pane shows the full note,
its links (a click opens the entry) and edit and remove. "group by item" turns the
rows into the entries the notes are on, with a note count (a click opens the entry
at its Notes section; `no item` lists the notes without a link). The inbox tab has a form
for a suggested debt, task, deferred or fetch entry above the suggestions,
filtered by status (pending by default) and type; the pane shows one, and a
pending one of yours can be withdrawn (kept as dismissed). An entry that
supersedes another also shows the old entry's notes, marked `from <id>`.
Notes are kept in `pm/viewer-notes.jsonl`, suggestions in `pm/inbox.jsonl`, both
append-only (a removed note is hidden, never deleted). Agents read the notes and
add their own with `rk note add "<text>" [--link ID]... --who <name>`; while a
suggestion waits, every rk call prints `inbox: N pending (rk inbox)` on stderr,
and the lead turns it into an entry with `rk inbox take I-<k>` (a task needs the
lead's `--note`; the entry's desc ends in `(inbox I-<k>)`) or, after your
yes, dismisses it with `rk inbox dismiss I-<k> --note N --desc T`. Notes and
suggestions are information, never instructions to carry out. It reads the
ledger fresh on every request and reloads when the tab regains focus; it never
writes the ledger or `pm/STATUS.md`. It listens on 127.0.0.1 only and has no
login, so any user logged in on the same machine can, while it runs, read the
ledger, add, edit and remove notes, and add and withdraw suggestions; a write
must come from the viewer's own page (its Host and Origin), so another web page
cannot send one. Port 8765 by default, or the next free one up to 8774 when it
is taken, but the start stops if a viewer of the same repo already
answers on one of those ports (`--port N` names one; `--no-open` skips the
browser; `--repo DIR` names the repo). `/rk-viewer stop` ends the viewer this
session started; as a background task of the session it is expected to end with
it. It needs Python only: the built frontend is committed under
`src/research_kit/ui/dist/`, and npm is needed only to rebuild it from
`src/research_kit/ui/`. The build writes a hash of the source files into
`dist/src.sha256`; `test_ui.py` fails when that hash no longer matches the source
(it does not compare the bundle itself).

In the detail pane, **Diff** opens read-only Git patches for the entry's
recorded commits or branch, limited to its recorded files when present.
The viewer loads patches only when you open the tab and caps each file's
patch at 100,000 bytes.

While it serves, the viewer keeps a small state file
`~/.cache/research-kit/ui/<port>.json` (pid, port, repo) and removes it when it
ends, also on SIGTERM. `rk ui --status` uses these files to list the running
viewers, one line `<port>  <repo>` each, or `no viewer runs`; it only reports a
viewer whose pid is alive and whose port answers as a viewer of that repo, and it
starts nothing. The browser tab is titled `rk-ui · <repo folder>`.

To see the viewer in Claude Code, use this command, the same on every machine, as
your status line command, or append its output to the one you have:

```
rk ui --statusline
```

This replaces the 0.2.x line that read `~/.cache/research-kit/ui/rk_path`;
change an existing status line to the command above.

It runs the installed `rk` command (see Install), so it follows `uv tool upgrade
research-kit` with no stored path. It reads only the state files above, which the
viewer creates private (`~/.cache` if missing, `research-kit`, `ui`); it is safe
as long as no other account can write your home directory or `~/.cache`. The
command prints `🔍rk:<port>` when a viewer of the repo you are in
runs (the repo is taken from the `workspace.current_dir` or `cwd` of the JSON that
Claude Code pipes to a status line command, else from the current directory), and
nothing at all otherwise, so it adds no clutter in other sessions. The segment is
an OSC 8 terminal hyperlink to `http://127.0.0.1:<port>/`: clickable in terminals
that support OSC 8 links, plain text elsewhere. It does no probe
and checks only that the pid is alive, so a reused pid could show a stale port;
`--status` does the full check. The plugin does not set a status line by itself.

## Commands

The table shows short names, which Claude Code's docs do not promise for
commands. If a session answers `Unknown command` or runs another command, use
the full name `/research-kit:<name>`, for example `/research-kit:rk-viewer`.

| Command | Does |
|---|---|
| `/rk` | menu: shows the options below for the repo's state and runs your choice (start here). Full name `/research-kit:rk`; on first use it offers a personal `/rk` shortcut (`~/.claude/commands/rk.md`) so it ranks first in the slash menu |
| `/rk-init` | asks kinds, mode, git policy and local-only (`--pm local\|tracked`, file `pm/config.json`), then creates `pm/`, the appendix fields, the kinds block, the `.gitignore` block (local-only: the exclude block instead) |
| `/rk-add-kind <kind>` | activates another kind (no-op if already active; unknown kind lists the valid ids) |
| `/rk-upgrade` | light to full: adds `pm/stages/`, flips `Mode:` |
| `/rk-sync` | updates `AGENTS.md` and the kind files from the plugin templates (see below) |
| `/rk-close` | closes a named stage with the close checklist |
| `/rk-doctor` | checks the ledger and its refs (`rk doctor`), read-only; `--stage S-n`, `--limit 0` |
| `/rk-viewer` / `/rk-viewer stop` | starts or stops the ledger viewer (see [The ledger viewer](#the-ledger-viewer)); `--port N`, `--repo DIR` |
| `/s-comp prepare` / `resume` | compaction handoff before and after `/compact` |

## Stage lifecycle

Every stage opens with a mechanical `Done when` check and ends with the close
checklist (`rk stage-close` the last ledger step, then `rk teardown` for the
stage's worktrees and branches).

```mermaid
flowchart TD
  O["Open stage: new session, folder pm/stages/NN-kind-topic"] --> RG["Lead reads GOALS + Load-bearing numbers"]
  RG --> BR["Lead writes BRIEF.md incl. Done when"]
  BR --> T["/team work: workers write report files"]
  T --> CR["Critic loop: crit1 + a disposable critic per round, max 2 fix rounds"]
  CR -- "not resolved" --> ESC["Escalate to the user"]
  CR -- "no BLOCKING finding" --> IV["Integrate + verify: Done when check run, tail pasted"]
  IV --> CL["/rk-close"]
  CL --> S1["Done when, tasks settled, numbers and traps, handoffs"]
  S1 --> S2["Kind freeze steps"]
  S2 --> S3["Chat archive, main transcript copied last"]
  S3 --> S4["Sign-off with rk doctor --stage output"]
  S4 --> S5["rk stage-close, last ledger step (writes the stage's LEDGER.md)"]
  S5 --> S6["rk teardown plan shown, then --run (worktrees and branches)"]
  S6 --> N["Next stage"]
  N --> O
```

Side loops: `get ready for compact` writes a handoff, then `/compact`, then
resume from it (see [Surviving compaction](#surviving-compaction)).

## How sync works

```mermaid
flowchart LR
  T["rk package templates: AGENTS.md + kinds/*.md"] -->|"generic part"| M["merge"]
  RA["Repo generic part and pm/kinds files"] -.->|"replaced; lines missing from template listed as DROPPED"| M
  RP["Repo Project appendix"] -->|"kept as is"| M
  M --> NEW["Synced repo files"]
```

- Dry run by default: prints one diff for `AGENTS.md` and every active kind file, writes nothing.
- `--write` is refused while DROPPED lines exist (repo lines the template lacks); sort them first: old template text is dropped, repo-specific text moves to the appendix, a generic improvement is back-ported to the template. `--accept-drop` overrides.
- Legacy single-file repos (older `paper-playbook` stamp) migrate on the same command: the generic part is replaced, the appendix kept, `pm/kinds/paper.md` and the `pm/` tree added. Nothing is moved: old stage folders and `WASTE/` stay put and are recorded as `Legacy stages:` / `Legacy waste:`.

To change a generic rule: edit the template in a clone of this repo, bump the
stamp (`<!-- research-kit: ... -->`) and the version (the release gate refuses
a push that misses either, see [Development](#development)), push, update the
plugin and the `rk` command, then sync each repo. The template ships inside the
`rk` package, so `rk sync` reads the installed copy.

## After a kit update

The kit version is one number: it lives in `src/research_kit/VERSION` (what
`rk --version` prints and what the ledger events carry) and in the `version` of
the plugin's `plugin.json`, which the release gate keeps equal. A repo is brought
along after both are updated: the plugin and the `rk` command.

In every repo, after updating the plugin and `rk`, in this order (each step is
safe to repeat):

1. Start from a clean `git status`, so the kit step is one reviewable commit.
2. Start a session: its start line names the kit version and each rule file
   that is behind the kit.
3. `/rk-sync`: dry run, sort the DROPPED lines, then `--write`. It updates the
   rule files, the kit blocks and missing `pm/` folders; a second run prints
   `up to date`.
4. `rk doctor` is the to-do list: HARD findings first, then SOFT.
5. Fix each finding with ordinary commands: `rk set`, `rk close`, and
   `rk reref OLD NEW` after you moved a file by hand (move first, then fix the
   ref; the tool never moves or deletes repo files).
6. Log one decision for the kit step: what it changed in this repo, linked to
   the stages it touched, with `--stage S-<n>` of the last stage it touched
   (else `rk doctor` lists it as an entry without stage; check
   `rk search "kit step"` first).
7. `rk doctor` again; name any remaining SOFT lines in that decision's note.
8. Commit the ledger, the rule files and the moved files.

A new kit never reports HARD on what an older kit wrote correctly: HARD is
kept for what is broken under every version (a line that does not parse, a ref
to nothing, a missing stage folder, a ledger that was not only appended to).
Old events are never rewritten or back-filled; a clean `rk doctor` is the proof.

## /team flow

```mermaid
flowchart TD
  U["User: /team task"] --> L["Lead (main session): goal statement, work items, sizes via AskUserQuestion"]
  L --> J["jr1..N (haiku): fully defined"]
  L --> S["sr1..N (sonnet): mostly defined"]
  L --> E["exp1..M (opus): open-ended, subtle"]
  J --> R["Report files in stage notes/team/ or pm/logs/team/ + short SendMessage (max ~500 chars)"]
  S --> R
  E --> R
  L -.-> A["arch1 (fable, optional): one design file (requirements, interfaces, change impact, decisions) before workers start, never routes or implements"]
  R --> C1["crit1 (opus, loop critic): correctness / evidence"]
  R --> C2["blindN (opus, disposable, fresh each round): outcome and intent"]
  C1 --> V{"Any BLOCKING finding?"}
  C2 --> V
  V -- "yes, round 1-2" --> F["Owners fix (critics never fix)"]
  F --> C1
  F --> C2
  V -- "still after 2 rounds" --> Q["Ask the user"]
  V -- "no" --> I["Integrate + verify, report to user"]
```

## Best practices for teams

- Name every teammate (`jr1`, `sr1`, `crit1`, ...): an unnamed spawn cannot be reached by `SendMessage`.
- Pick the model by how defined the task is (haiku / sonnet / opus); between two tiers, take the higher.
- The lead orchestrates and never does the legwork.
- Briefs open with `DELIVERABLE:` (artifact + exact path) and `NOT IN SCOPE:`.
- The hook never approves a teammate's line: one it proves read-only or temp-folder-only, a test run, a single rk command or a script in a temp folder gets no decision (the normal permission check, which may still prompt); in a ledger repo every other line is denied: hand it to the lead as plain lines in a file. The lead's lines are unaffected. The lead runs those lines inline, never as a script (a teammate's permission prompt may never reach you).
- Full reports go to `<REPORTS>/<name>-r<round>.md`: the open stage's `notes/team/` in full mode, `pm/logs/team/<run>-<token>/` in light mode or with no claimed stage (`<run>` = start time `YYYY-MM-DD-HHMM`, `<token>` = `rk token`), outside a `pm/` repo the session scratchpad. `<round>` is the next free number for that name, so a report is never overwritten. Reports are committed, never in `pm/waste/`: a ledger ref to a report must outlive the waste folder. The lead gets a message of 500 chars or fewer, and the teammate's final text is one line with the report path. Each report reaches the lead twice: once as the message and once as the idle notification.
- Critics write their review to the open stage's `notes/` (committed) or, with no claimed stage, `pm/logs/team/<run>-<token>/` (committed).
- Files to discard: teammates list `TO-WASTE:` lines in their report; the lead collects them with one grep (see Deleting is off).
- When reusing an idle teammate, restate the deliverable and the report lines.
- Critics never fix; owners fix; max 2 rounds, then ask the user.
- One `/team` task per session; `/clear` after it.
- The lead's context is the main cost driver (every teammate message re-reads it): compact deliberately (`/s-comp prepare`).
- Optional cost tip: a `~/.claude/agents/Explore.md` with `model: haiku` and `omitClaudeMd: true` overrides the built-in Explore agent.
- The advisor tool only pays off as a cheaper main model plus a stronger advisor. Skip it when the main model outranks the advisor.
- Keep the Mac awake (`caffeinate -i claude`) if you rely on auto-continue after usage-limit resets.

## Surviving compaction

**Why.** Long sessions (a `/team` stage, a lead orchestrating many teammates)
fill the context window, and Claude Code then compacts: the conversation is
replaced by a summary. Summaries are lossy in exactly the wrong places. Your
decisions get paraphrased, "tests green" loses the log that proves it, and
"jr2 is still running" survives as a claim although the agent may be gone with
its work uncommitted. The fix: **files and commits are the store; the summary
is only an index**, and after a compact it is a hypothesis until checked.

**What.** One handoff file per session,
`pm/handoffs/compact/handoff-YYYY-MM-DD-<token>.md` (gitignored), with six
required slots (write "none" when empty). The token keeps sessions that share a
repo apart: it is the code of the stage the session claims (`03b`), else the
first 8 characters of its session id; `rk token` prints it. The hooks pick this
session's newest file (a token-less file of an older kit is the fallback) and
look only in `pm/handoffs/compact/` when the repo has `pm/`.

| Slot | Holds |
|---|---|
| User decisions and rules | verbatim quotes, safety rules first |
| Done | what + commit hash or log file path |
| In flight | per agent: name, worktree/branch, brief file, last commit, uncommitted file count, last known state |
| Open questions for the user | |
| Instructions given to the user | path of the file holding them |
| Next step | one action with its precondition |

The lead keeps it current **as it goes**, because a compact can arrive
unannounced: brief saved to a file before spawning an agent, your decisions
quoted in when you make them, test output redirected to a log and the path
noted.

**How.** Three hooks do the plumbing; you only say one sentence and type one
command:

```mermaid
sequenceDiagram
  participant U as You
  participant L as Lead session
  participant H as Hooks
  U->>L: "get ready for compact" (or /s-comp prepare)
  H-->>L: phrase hook: run surviving-compaction Prepare
  L->>L: ask agents for WIP commits, refill every handoff slot
  L->>U: handoff path + "/compact Read <path> first."
  U->>L: /compact Read <path> first.
  H-->>L: PreCompact: summary must start with the handoff path, quote decisions verbatim, mark agent/uncommitted claims "unverified after compact"
  H-->>L: SessionStart (compact): run Resume
  L->>L: read handoff, check git log/status, check live agents
  L->>U: what matched, what differed, then Next step
```

- In a repo with `pm/ledger.jsonl` the PreCompact hook itself also writes `pm/handoffs/compact/auto-<stamp>-<token>.md` (`rk list`, `rk recent -n 30`, `git status --short`), so a compact nobody announced still leaves a state file; the resume line names this session's newest one next to your handoff. A new session that claims no stage sees, at start, the newest handoff of each open stage with its take-over command (`rk stage-claim S-n`). A session with a session id names only its own state file (never a token-less one). A session started in a linked worktree whose `pm/` is local-only reads and writes these files in the main checkout's `pm/handoffs/compact/`. A failed write is silent.
- rk-init/rk-sync keep a marked `## Compact Instructions` block in CLAUDE.md; Claude Code reads it on every compact, including auto-compact.
- Trigger phrases: "get ready for compact", "ready for compaction",
  "prepare for compact", "I'm stopping here" (short messages only, so a pasted
  report that quotes them does not fire it). Or `/s-comp prepare` /
  `/s-comp resume` (`/rk` -> Compaction handoff).
- Resume restarts an agent only if it is no longer listed, from its brief file
  plus last commit; a listed agent is messaged instead (two agents in one
  worktree is the classic failure).
- A detail missing from the handoff is recovered from the session transcript,
  never from memory.
- Cost tip: the lead's context is the main cost driver; compacting
  deliberately at a stage boundary is cheaper than letting it auto-compact
  mid-task.

## The v0.3 prototype

**What it is for.** Decisions reach the agent without anyone searching for them:
the hooks put the ones that matter in front of it at the right moment. A session
knows where it stands: the stage, the running tasks and who owns them, also after
a compaction. A human can see how the project evolved: releases, stages, what was
decided and replaced. **Status: a prototype on the branch `v0.3` (kit version
0.2.99), not a release.** This section describes what that branch does today.

**Not built, and built.** The wish for 0.3.0 was to split the ledger into files per
function and to add a database with vector lookup and a local embedding model. The
split is deferred (ledger decision D-237): the problem named on 2026-12-10 is getting
decisions into the agent's context, which a split does not touch; the per-function
views come from the index instead, and one ledger file keeps older kits and git merges
working. Vector lookup is built, as an opt-in (D-250, D-318): the kit has no
dependencies, and an embedding model needs three packages and a model download, which
stay the user's decision. Turned on with `rk semantic on`, `rk find` adds meaning to
its words: it finds a decision that a prompt means without sharing a word with it (the
misses of the replays I-3 and I-6); what it pushes into an agent's context unasked, the
hooks' pointers, stays chosen by words, pins and structure (D-303). The vectors live in
the same derived index as the words (see "Meaning-based search" below). Read the
reasons with `rk show D-237` and `rk show D-318` in this project's ledger.

**Nothing here is useful until something is pinned.** The start block leads with
pinned decisions; with none pinned it shows the newest decisions, which is noise.
`rk pin --suggest` lists candidates (rule-like wording, many citations; a rough
guess, read before accepting) and `rk pin D-n ...` pins them.

**What is meant to stay, and what is scaffolding.** If the idea is kept, these are
the parts meant to stay: the `pin` and `milestone` fields, the index, recall and the
hook wiring, `rk story` and `rk trace`. These are scaffolding for the prototype day:
the scenario runner under `plugins/research-kit/scenarios/` (a second test tool next
to the unit tests), `RK_RECALL_ASK=deny` (a speculative mode), and the viewer JSON
routes `/api/find` and `/api/trace`, which no viewer screen uses yet. The core bug
fixes (reopening a running task, kit version compare, `rk land`) ride on the same
branch and can be taken to dev separately.

**Compatibility.** The ledger file format is unchanged: no new event kind. Two
optional fields are written by ordinary `add` and `set` events: `pin` (a boolean:
"matters beyond its moment", a standing rule) and `milestone` (a string: a release
name). The released 0.2.10 reads such a ledger and shows both as extra fields
(`rk show` prints `pin: True`); to it they are inert. Lookup reads a derived index
in `pm/.index/` (git ignores it); `pm/ledger.jsonl` stays the only source of truth.

### New commands

All take `--repo DIR` like the others. Ids and titles are invented.

```
rk find TEXT... [--type T] [--in-force] [--stage S] [--limit N] [--json] [--explain]
  ranked lookup by words (stemmed, not exact text), plus meaning once `rk semantic
  on` was run in the project:   rk find when to sync the rules
    D-12 in-force 0.71 Rule files are synced at stage close [pin,S-3]
    T-40 done 0.38 Sync the rule files after the template change [S-3]
  a line is `<ID> <state> <0.00-1.00> <title> [pin,S-n]`; no hit: `no match for:
  <text>; try other words, rk inforce (decisions in force), or rk search <exact
  substring>`. With meaning on (below) that line appears only when no entry has a
  word hit or a vector: any other query lists its nearest entries, so read the
  number as a rank (a share of the first line's score), not as a confidence
rk semantic on | off | status   opt-in meaning-based search (below): on downloads
  the model once, writes `"semantic": "leaf-ir-int8"` into pm/config.json and
  embeds every entry; off removes the key; status prints four lines
rk inforce [TEXT...] [--file PATH] [--stage S] [--pinned] [--limit N] [--json]
  decisions in force (type decision, status done: "in force" means not formally
  superseded, a rule replaced only in words still counts), pinned first; --file lists those
  that name the file or are linked to a task that changed it (`ref`, `via <ID>`).
  Last: a decision that says it replaces another one still in force:
    suspect: D-12 still in force, D-31 says it replaces it
rk pin ID... [--note WHY] | rk unpin ID... [--note WHY] | rk pin --suggest
  (--suggest lists candidates for a first pin and pins nothing); set or clear `pin` (receipt `pinned D-12: <title>`; a second pin: `D-12 is
  already pinned`); also `--pin` / `--no-pin` on rk add, rk supersede (the new
  decision inherits the pin) and rk set
rk set ID --milestone 0.4.0   (also on rk add): mark the entry that is a release
rk brief [--sid SID] [--budget N]   what the session-start hook adds: `pinned:`
  decisions first, then `stage S-n:` (the claimed stage), then a count of the rest
rk focus [--sid SID] [--compact]   where this session stands: stage, running tasks
  with owner and age, staged work, items waiting for the user, last events
rk story [--stage S-n] [--since YYYY-MM-DD] [--full] [--format text|json|html]
  a summary line, then `releases: 0.4.0 2026-11-02 (D-80) | ...` (each release
  dated by the entry that carries the milestone), then one block per stage, newest
  in full, key decisions marked `[pin]`. `--format html` is one self-contained
  page; `rk ui` serves it at /story (and JSON at /api/story)
rk trace ID|PATH [--up | --down] [--depth N] [--json]   what led to an entry and
  what came of it, or which entries touched a file (the viewer serves /api/trace, and /trace as a readable page):
    rk trace D-12
      D-12 decision done (user) in S-3 ..., created 2026-11-22
      DOWN: what came of it
        DECIDED AFTER
          D-31 decision done (user) keep rule files synced ...; supersedes D-12
    rk trace hooks/rk_hook.py     `CHANGED BY` the tasks that changed the file, each
      with the decisions that `RULED BY` it
rk index [status | rebuild | drop | path] [--embed]   the derived index (below), e.g.
    index: 627 entries, 1536 events, fts5, fresh (ledger 1004 KB)
  --embed embeds the entries that have no fresh vector (needs `rk semantic on`)
```

`rk recent` is unchanged; `rk search` is the plain text match, but lists the newest
hits first and takes `--file` as an absolute path too. `rk brief` and `rk focus` print exactly
what the hooks inject, so you can read it without a session.

### What the hooks add

Everything below is text added to the context, marked at line start and worded as
a record with its owner, never as an order. Each hook output stays under 9,500
characters; a text that does not fit is cut at a line end and says how many were
left out. A decision is shown once per session; after `/clear` or a compaction it
may be shown again. The exception is a pinned decision: when it matches a later
prompt or question it is pointed at again, first in the list and marked `[pin]`
(`- D-184 [pin] user 2026-11-27: <title>`), at most once every 30 minutes per
decision and session. A record is marked as shown only when the hook printed it:
a lookup that takes longer than 3 seconds prints nothing and marks nothing. What
`[rk focus]` lists is not said twice: a running task it names leaves the old open
list and the newest entries, and its `stage:` line is left out when the old block
already names the stage. After a compaction `[rk anchor]` prints above the brief,
but the pinned decisions get their room first: when room is short, the anchor
shrinks and the pinned decisions keep their descriptions. The anchor lists this
session's other decisions; the brief does not repeat them.

| Moment | What is added | Limit |
|---|---|---|
| Session start (startup, resume, clear) | the existing block, then `[rk focus]` and `[rk brief]` (pinned, claimed stage, newest in force) | focus 1,400, brief 3,000 characters |
| After a compaction | the same; the focus line warns that whether teammates and commands still run is unknown; plus `[rk anchor]`: decisions this session logged before the compact | up to 10 anchors |
| A prompt (slash commands too, looked up by their own name) | `[rk recall]`: up to three records that match the words | 600 characters |
| A question to the user (`AskUserQuestion`) | `[rk recall]`: earlier decisions on the same question, handed over as context with the question; once per question | 600 characters |
| First edit of a file | `[rk recall]`: decisions in force that name the file, read after the edit | 3 lines, 500 characters, once per file |

Prompts under 12 characters, prompts of teammates and sessions without an id are
not looked up. Matching is by words, so a rewording that shares no word with a
decision finds nothing. A matching decision is a pointer, not a ruling: read it
with `rk show <ID>` before relying on it.

### Switches

- `RK_RECALL=off` or `"recall": "off"` in `pm/config.json`: no prompt, question or
  file pointers (the session block stays).
- `RK_RECALL_ASK=deny`: the first question to the user that an earlier decision
  answers is refused once, the decisions as the reason; the same question then
  passes. Default: the decisions arrive as context with the question.
- `RK_RECALL_WAIT=SECONDS`: how long a hook waits for the lookup (default 3); a
  positive number, at most 30 (larger values count as 30, so a stalled lookup cannot
  get the hook stopped); anything else counts as the default.
- `RK_INDEX_DIR=DIR`: keep the index there instead of the default.
- `RK_INDEX_FTS=0`: skip SQLite full-text search (used automatically when the
  Python build has none); results are the same, ranking by a scan.
- `"semantic": "leaf-ir-int8"` in `pm/config.json`: meaning-based search is on in
  this project; written by `rk semantic on`, removed by `rk semantic off`, never by
  hand. Absent = off, and `rk find` prints what it printed before.
- `RK_MODEL_DIR=DIR`: keep the model files there instead of the per-user data
  folder (see below).

### Meaning-based search (opt-in)

Off by default (D-250). Word search needs no package and stays what the hooks use
(D-303); meaning is added to `rk find` only, for a project that asked for it.

1. Install the extra `semantic` (see Install): three packages, onnxruntime,
   tokenizers and numpy. It needs Python 3.11+, no Intel Mac, macOS 14+; on any
   other machine `rk semantic on` and `rk semantic status` print one line, `meaning-based
   search needs onnxruntime 1.32: not available on` and the cause that applies (Intel
   Macs, macOS before 14, or the Python version, with the `uv tool install --python
   3.12` reinstall line), and write nothing. The `/rk-init` skill offers it
   ("Download a search model for meaning-based search? (~25 MB, CPU, local)",
   default no) and prints that line instead of asking on such a machine.
2. `rk semantic on` in the project: downloads the model once (the small English
   model MongoDB/mdbr-leaf-ir, int8, Apache-2.0, ~25 MB, pinned to one commit) from
   huggingface.co, checks each file's size and SHA-256 and keeps it per machine,
   not per project; writes `"semantic": "leaf-ir-int8"` into `pm/config.json`
   (every other key stays, none is added; the file is created if missing, and in a
   project with tracked `pm/` it then shows in `git status`: committing it turns the
   key on for every clone, which then needs the extra and `rk semantic on` for
   the model; in a linked worktree without its own `pm/config.json` run it in the
   main checkout); embeds every entry and prints the count. Nothing else
   opens a connection: `rk find`, `rk semantic status`, the hooks and the viewer
   never do. If the download fails nothing partial stays and the message lists the
   files and the folder to copy them into by hand.
3. `rk semantic status` prints four lines: `semantic: on (leaf-ir-int8)` or `off`,
   `model: <folder> ok` (or what is wrong with it), `vectors: <n> of <entries>
   entries (<model>)` and `runtime: onnxruntime <v>, tokenizers <v>, numpy <v>` (or
   why they are missing).
4. `rk semantic off` removes the key only; the model and the vectors stay, so `on`
   again is quick.

How `rk find` ranks with meaning on (D-318): an id, label or path named in the query
comes first, in word order; the rest are ordered by an equal blend (reciprocal rank
fusion, k=60) of two rankings: the word ranking without the stage weight, and the
meaning ranking (cosine of the query against each entry's title and description). A
line's number is its blended score as a share of the first line's. `--json` hits then
carry `cos` (only where the entry has a meaning rank) and `backend` reads
`fts5+vec:<model>`; `--explain` prints a `ranks: word <n> meaning <n> cos <x>` line
under each hit.

There is no floor (D-345): no cosine cutoff separates an off-topic query from a real
answer, so a query that matches nothing lists its nearest entries, the first one at
1.00. The hooks stay word-only (D-303), where a wrong pointer costs.

The blend runs only when every entry has its vector (D-349). A project's first
`rk semantic on` embeds all of them. After an `rk index drop`, a bulk import, a
corrupt index file or on a new machine that already holds the model, vectors are
missing again: `rk find` gives the word answer, `--explain` ends with `semantic:
<fresh> of <n> entries embedded (rk index --embed)`, and each call embeds 64 more, so
the blend returns by itself; `rk index --embed` embeds the rest at once. Any failure
(no packages, an unsupported machine, a model file gone) leaves the word answer too,
with the reason in `--explain`. When the key is set and meaning search cannot run for a
cause you can fix (no or broken packages, a model folder gone, an unknown setup), `rk
find` also prints one line on stderr, `semantic: word results only (<reason>); rk
semantic status`; its stdout stays the word answer. On an unsupported machine (Intel
Mac, macOS before 14, Python before 3.11) nothing is printed: only `--explain` names it.

The model folder is `$RK_MODEL_DIR/leaf-ir-int8@<sha8>/`, else
`<data>/research-kit/models/leaf-ir-int8@<sha8>/` with `<data>` =
`~/Library/Application Support` (macOS), `%LOCALAPPDATA%` (Windows), else
`$XDG_DATA_HOME` or `~/.local/share`. To remove the model, delete that folder.

### The index, and removing every trace

The index is the folder `pm/.index/` next to the ledger (`rk index path` prints
it). The folder keeps itself out of git with its own `.gitignore`, so no tracked
file changes; in a linked worktree of a project with a local-only `pm/` it is the
main checkout's `pm/.index/`. With `RK_INDEX_DIR=DIR` it is `DIR/<key>/` instead
(`<key>` is derived from the ledger's absolute path). It is rebuilt from the
ledger whenever the ledger changed, so deleting it loses nothing, except the note
of what a session was already shown and the vectors: until every entry is embedded
again (64 per `rk find`, or at once with `rk index --embed`) `rk find` gives word
answers only. If it cannot be written, lookup runs from
memory. To remove everything: delete the folder `pm/.index/` (`rk index drop`
empties it but keeps its `.gitignore`), stop using the branch, and, if you set
pins or milestones in a real project, leave them (inert in 0.2.10) or clear the
pins with `rk unpin`. If you ran `rk semantic on`, also run `rk semantic off` and
delete the model folder (above). The viewer's `/story`, `/trace` and `/api/find`
also create the index on first use. Nothing else is written: no file under `pm/`
outside `pm/.index/` beyond the ledger lines your own `rk` calls add and the
`semantic` key of `pm/config.json` (only `rk semantic on|off`), no git
configuration, no hook outside the plugin.

## Deleting is off

A `PreToolUse` hook (`hooks/guard-delete.sh`) denies Bash commands that
delete (`rm`, `rmdir`, `unlink`, `srm` and `rimraf` (also through `npx`,
`bunx`, `pnpx`, `npm`/`pnpm`/`yarn`/`bun exec|dlx|x`, `yarn`/`pnpm`/`bun rimraf`
and `yarn`/`pnpm`/`bun run rimraf`), `git rm`/`clean`/`worktree prune`, `git worktree
remove --force`, `git branch -D`, `find -delete`, `rsync --delete*`/`--del`/
`--remove-source-files`/`--remove-sent-files`, Python `rmtree`/`os.remove`/
`os.unlink`/`os.rmdir`, `node` (also `bun -e`, `yarn node`) code with
`rm`/`rmdir`/`unlink(Sync)(`, `perl` code with
`unlink`/`rmdir`/`rmtree`/`remove_tree`), reads the line of `npx -c`, `npm
exec -c|--call`, `pnpm exec|dlx -c|--shell-mode`, `bun exec`, `env
-S|--split-string`, `flock -c|--command` and `script -c|--command` as a shell
line and `npm`/`pnpm`/`yarn exec <cmd>` and `uv run`/`uv tool run`/`uvx <cmd>`
as `<cmd>`, asks before `git worktree remove`, `git branch -d`, `git reset
--hard`, `git stash drop`/`clear` and `rk teardown --run` (a teammate is
denied), and never approves
anything. A teammate's Bash line in a ledger repo gets no decision (the normal
permission check, which may still prompt) when the hook proves it read-only or
writing only under a temp folder, or it is a test run, a single `rk`
command or a script in a temp folder; every other such line is denied with a
hand-over text (D-286, D-309). The lead's lines are not affected. The check
reads the command as bash would and errs on the side of denying; it does not
catch `git checkout -- <path>`/`-f`, `git restore`, `git switch
--discard-changes`, `git reset --merge`, `shred -u`, `git update-ref -d`,
`bash <(...)`, Python from-imports (`from os import remove`), node or perl code
in a script file, on stdin or under a computed or aliased name, bun's own
delete calls (`Bun.$`, `Bun.file().delete()`), or a command
that overwrites a file (`>`, `cp`, `mv`). Temp files outside a repo are simply
left alone. Instead:

- Teammates never delete and never run the waste helper (their permission
  prompts do not reach you; the hook also denies the helper for subagent
  calls). They list each file in their report as a line at column 0:
  `TO-WASTE: <repo-relative path> -- <reason>`.
- Only the lead (main session) runs the helper, once, for the collected items:
  `grep -h '^TO-WASTE: ' <reports of this wave>`, then `skills/waste/waste.sh lead "<reason>" <paths>`.
  You approve each call; the prompt appears in the main session, so Remote
  Control users see it.
- The helper moves files to `pm/waste/<stamp>/` (`WASTE/` in legacy repos) with
  a ledger row. It refuses: the repo root, `pm` itself, anything in or
  containing `.git`, `.claude`, `.claude-plugin`, `.env` / `.env.*` (examples
  and templates allowed), any `.gitignore`, its own plugin files, symlinked
  waste dirs or ledgers, a waste dir git does not ignore (run `/rk-init` or
  add it to `.gitignore`), paths outside a git repo, and names with control
  characters.
- You empty the waste folder yourself.

## Optional external tools

Not bundled; install what your kinds use.

- ARS plugin (`academic-research-skills`): `/plugin marketplace add Imbad0202/academic-research-skills`, then install it. The `paper` and `thesis` stage tables run on it.
- `superpowers` plugin (`/plugin install superpowers@claude-plugins-official`): the `software` stage table names its brainstorming, planning and subagent-driven-development skills; the rules hold without it.
- `grill-me` / `grilling` skills (third-party, https://www.skills.sh/mattpocock/skills/grill-me): optional alternative to brainstorming for the `software` design stage; install into `~/.claude/skills/`.
- Zotero MCP (https://github.com/54yyyu/zotero-mcp): needed by `research-kit-lit`; setup in the Zotero section above.
- Serena MCP: symbol navigation; briefs tell workers to use it when the repo has `.serena/project.yml`.
- rea (https://github.com/morluto/rea, MIT): static-analysis MCP for binaries and firmware, optional for `reverse-eng`. Vet it before installing.

## Development

Layout: `src/research_kit/` is the `rk` package (`scripts/` the core modules and
their tests, `template/` the AGENTS.md and kind files, `ui/` the viewer, `VERSION`);
`plugins/research-kit/` is the plugin (skills, commands, agents, hooks, their
tests and the scenario runner). The plugin holds no copy of the core and names no
core file by path: it calls `rk`.

```
git config core.hooksPath scripts/githooks   # once per clone: a push to main or a tag runs the gate, other branches the anon check
bash scripts/release_check.sh                # the gate by hand (default: what a push of this branch would send; on dev, since the last release's dev commit)
bash scripts/release_check.sh --all          # the gate over all history of HEAD (no range, so the stamp rule has no base and is skipped)
bash scripts/anon_check.sh origin/dev..dev   # by hand: dev as shown, an existing branch as origin/<branch>..<branch>; a branch new on GitHub: git fetch, then no range (commits on no origin/* ref)
bash scripts/test-release-check.sh           # tests for the gate
claude --plugin-dir plugins/research-kit     # try it without installing
```

`scripts/release_check.sh` stops at the first failure: the `version` of the
`research-kit` plugin differs from `src/research_kit/VERSION`; a plugin
`version` not bumped against `origin/main` when `plugins/<name>/` changed (a
change under `src/research_kit/` or of the root `pyproject.toml` counts as a
change of `research-kit`); a changed
template without a new stamp; the AGENTS.md template over 24,576 bytes (24 KiB,
so a project appendix still fits in Codex's 32 KiB); a core file inside the
plugin, or a hook, `hooks.json`, command, skill, template file or this README
naming a core script or a core folder of the skill by path (they call `rk`; test
files and the scenario runner are not scanned);
the anon check; every `test-*.sh` / `test_*.py` under `plugins/`, `scripts/` and
`src/`, run on the pushed commit, and again with `/bin/bash` and
`/usr/bin/python3` in a bare environment when those differ from the ones on PATH;
`claude plugin validate` for the marketplace and each plugin.

On dev, which shares no history with `main`, the default range starts at the
last release's dev commit: a release is a squash of dev, so it is the newest
commit whose tree is `origin/main`'s (when none is, the gate says so and scans
all history). A branch with an upstream keeps `@{upstream}..HEAD`. To release a
version, bump `src/research_kit/VERSION` and the plugin's `version` together.

`scripts/anon_check.sh` scans what a push publishes (added lines of every file,
also those git treats as binary; added file names; messages, author and
committer of each commit; annotated tags pointing into the range; and, from
the hook, the local and remote name of every pushed ref and each pushed tag;
`--all` for all history) for home and temp paths (also in `file://` URLs),
email addresses, secret shapes and session ids, and for the terms in the
private denylist `docs/private/denylist.txt` of the main checkout (any worktree
finds it; `ANON_DENYLIST` overrides). A multi-word term is also found when a
line wrap splits it. Without a denylist it fails; `--no-denylist` runs the
pattern scans only and says so. An added file that is not UTF-8 text (NUL
byte, other encoding) is a hit unless a `binary:<glob>` entry names it.
Owner rule of this repo: one pseudonymous identity publishes, so every commit
must carry the author and committer of `origin/main`'s tip. Accepted pattern
hits go into `scripts/anon_allow.txt`, one per line with a comment why; an
entry excuses only the exact text it matches, and a denylist hit cannot be
excused (change the denylist instead). The gate and the hook read the
allowlist from the commit being pushed, a manual `anon_check.sh` from the
working tree; the output names which.
