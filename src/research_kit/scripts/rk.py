#!/usr/bin/env python3
"""Install and sync research-kit files in a user repo.

AGENTS.md = template generic part (everything above "## Project appendix")
+ the repo's own appendix (that heading and everything below it).
Kind files pm/kinds/<kind>.md are generic as a whole.

Usage:
  rk init <repo_dir> --kinds paper,software --mode full
      --git user|orchestrator|integrator [--pm local|tracked]
      (AGENTS.md gets only the rules for this git policy, mode and pm setting)
  rk add-kind <repo_dir> <kind>
  rk upgrade <repo_dir>  (light -> full, with the full mode rules; an edited or
      older AGENTS.md keeps its rules until rk sync)
  rk sync <repo_dir> [--write] [--accept-drop] [--pm local|tracked]
      [--git user|orchestrator|integrator]  (sets the appendix Git policy line;
      integrator also adds an `Integrator: <session name>` line when missing;
      init and sync refuse integrator unless pm/ is local, D-170);
      writes the rules for the repo's present git policy, mode and pm setting
      (--pm local: pm/ stays out of git: pm/config.json {"pm": "local"} and a
      block in git's exclude file instead of .gitignore/.gitattributes)
  (init, upgrade and sync --write also install git's commit-msg hook that adds the
      line `Task: T-n` to a commit, once per clone; a hook of your own stays, rk
      then prints the line to add to it)

Every command takes --who NAME after its name (note add, inbox take and inbox
dismiss: after that word); one that logs nothing ignores it, but rk browser goes by it.

Ledger store (pm/ledger.jsonl; every command of this part but browser,
caps, guide, handoff and run takes --repo DIR; every ID argument also takes a label
(form <stage code>/<item>, e.g. 03b/W4, the / is required) or a stage code such as
03b; receipts print the real ID; an add receipt ends with "(stage S-n)" or
"(no stage)". Every event records the kit version and, when set, the session id;
a stage's add and close also record the stamps of AGENTS.md and pm/kinds/*.md.
--ref PATH must exist relative to the repo root; an absolute path inside the repo
is stored repo-relative; a path outside the repo (absolute or ../) and an empty
ref are refused; a URL (://), doi:... and arXiv:... (any case) pass unchecked;
imported entries are exempt):
  rk add <type> <title> [--owner NAME] [--label L] [--stage S]
      [--note TEXT] --desc TEXT [--link ID]... [--ref PATH]...
      [--status STATUS]
      [--then WHAT]... [--then-task TITLE]... [--because TEXT]
      [--rejected TEXT] [--fixes DB-n[,DB-n]]...
      [--imported --source FILE:LINE [--legacy-id OLD] [--date YYYY-MM-DD]]
      (--desc is required for every type and is for a human reader: full
      sentences, what was done, why, which files in words; --note is the agent
      trace; imports exempt from --desc, but --imported needs --owner on every
      row and --note on a done, dropped or decision row, as rk import does)
      (a decision needs --then or --then-task, and --because, imports exempt;
      WHAT is what follows: ids or labels T-5,DB-3 (task, debt, deferred,
      stage), "later:<where it goes on>" or "nothing:<why>"; --then-task logs
      that task in the same write; --because is what triggered it, in the
      user's words where there are any; --rejected the options turned down)
      (--fixes, on a task: the debts it repairs; a debt is staged and closed in
      the same write as its tasks, once all that name it are as far, and goes
      back to open with them)
      (title: one line; over 160 characters it is cut at the last word that
      fits and the full text heads the note (add, supersede, set --title; a
      stage or an import is refused); --link takes A,B too, alias --links;
      --label L is unique; a stage's
      title is its folder name, changed only by stage-rename; add task without
      --note is refused, imports exempt unless done or dropped (above); add
      stage "kind-topic" plans a stage:
      status planned, folder pm/stages/P-<n>-kind-topic/ with its subfolders,
      recorded as ref; [--open] opens it at once and needs --why, --why-by and
      --from as stage-open does, [--follows S-m] gives it a
      suffix letter, [--before S-n | --after S-n] place it among the planned
      stages)
      (add event: something happened or was said, and that is all: a title is
      enough, status done; [--commit HASH]... stores the files of commits that
      need no task; [--next TEXT] the next step, when the title says what we
      were on; rk find leaves events out)
  rk start ID [ID ...] [--owner NAME] [--branch NAME] [--desc TEXT]
      (several IDs: no --branch or --desc, any refusal refuses all;
      refused for an entry of a planned or shelved stage; lifecycle: start ->
      staged -> land, or close when the branch has landed or there is none;
      one worker = one task branch t/<ID> = one worktree, not under `user
      commits`; --branch names another)
  rk close ID [ID ...] --note TEXT --desc TEXT [--ref PATH]...
      [--link ID]... [--commit HASH]...
      [--checked TEXT]   (how we know it worked: a test, a run, or the user
      looked at it; without it the entry shows as "done, not checked"; also on
      staged and land: land and close keep what staged stored)
  rk drop ID [ID ...] --note TEXT --desc TEXT [--ref PATH]...
      [--link ID]...
  rk shelve ID [ID ...] --note TEXT --desc TEXT [--ref PATH]...
      [--link ID]...
      (known, not planned now; out of it: reopen or drop)
      (close, drop, shelve, staged and land are refused for an entry that has
      no desc at all (an old or imported one), given now or earlier; `rk set ID
      --desc T` gives it one; --commit stores the files of that commit, for
      a fix made without a task branch; git is only read; several IDs: one
      write, one receipt line each, any refusal refuses all; close then takes
      no --desc or --commit, drop and shelve store --desc only where none is)
  rk reopen ID [ID ...] --note TEXT [--ref PATH]... [--desc TEXT]
      (takes no --link; `reopen S-n T-m` reopens a closed stage and a task in
      it in one call, either order; the task alone is refused)
  rk staged ID [ID ...] --note TEXT --desc TEXT [--ref PATH]...
      [--branch NAME] [--base NAME] [--commit HASH]...
      [--checked TEXT]
      (work done, not landed: open or running -> staged; the note says where it
      sits; not for stages and decisions, not in a planned or shelved stage;
      stores the files, branch and commits of <base>...<branch> (branch: t/<ID>
      or the recorded one; base: pm/config.json "base", else main), none when
      there is no git or no branch; --desc fills a missing desc only;
      out of it: land or close (done), start (more work), reopen)
  rk land --note TEXT [--ref PATH]... [--stage S] [ID ...]
      [--desc TEXT] [--branch NAME] [--base NAME] [--commit HASH]...
      [--checked TEXT]
      (staged -> done: the named ones, or one stage's (--stage); bare, the
      staged entries of the calling session's stage, else of the single open
      stage, else it refuses and lists them; a
      named entry that is not staged refuses the whole call; the desc comes
      from staged; files are read again when the branch still differs from
      the base, else the recorded ones stay)
  rk teardown [ID ...] [--stage S] [--branch NAME...] [--base NAME] [--run]
      (the worktrees and branches of finished tasks (done, dropped,
      superseded; none named: all) and of named --branch branches: a plan,
      one REMOVE or KEEP row each (KEEP says why) and the line to run; with
      --run every row is judged again, `git worktree remove` and `git branch
      -D` run for REMOVE rows only (tip on the base, worktree clean, no
      waste in it), a receipt per row, exit 1 when a step failed; never
      --force, the main checkout, your cwd's worktree, the base branch or a
      remote ref; writes no ledger event)
  rk set ID [ID ...] [--title T] [--owner N] [--label L]
      [--stage S] [--note T | --note-replace T] [--desc T] [--link ID]...
      [--ref PATH]... [--ref-drop PATH]... [--status planned|shelved|dropped]
      [--before S-n | --after S-n] [--commit HASH]... [--commit-drop HASH]...
      (--commit stores that commit's files on one entry of any status, a done
      one too, e.g. merged work closed without them; --commit-drop takes a
      commit and its files out, e.g. the old one after a rebase; --ref-drop
      removes a ref; the history keeps both; [--type event|decision] makes
      decisions events, or one event a
      decision, with --owner, --then, --because and a desc; the id stays;
      refused for a spec, a milestone, a sign-off and a superseding or
      superseded decision;
      --status and --before/--after are for stages: shelved and
      dropped need --note; only stage-open opens, only stage-close closes;
      several IDs take only --owner, --stage, --note, --link, --ref and --fixes)
      [--fixes DB-n[,DB-n]]... [--fixes-drop DB-n]...   (a task only: adds a debt
      it repairs, or takes one out; the link stays)
      [--then WHAT]... [--then-task TITLE]... [--because TEXT]
      [--rejected TEXT]   (a decision only, one ID: replaces what is stored)
      [--correction TEXT]   (a stage only, one ID: adds a line beside its why and
      result, which are never changed)
  rk supersede ID TITLE --owner NAME --desc TEXT [--note T]
      [--link ID]... [--ref PATH]...   (--desc is required, as for add)
      [--then WHAT]... [--then-task TITLE]... [--because TEXT]
      [--rejected TEXT]   (needed as for add decision)
  rk list [--type T] [--owner N] [--stage S] [--status STATUS]
      [--limit N] [--all] [--json]   (planned stages add a line "planned N:
      ~NN title (n entries), ..."; an open entry of a planned or shelved stage
      shows as planned / shelved and is out of the open list; --status and
      --stage show it; --status open also lists a claimed stage; --json: one
      line {"entries": [...]}, the selected entries, cut only by --limit)
  rk show ID [ID ...] [--json | --field NAME]   (--field: that field
      alone, plain, one line per list item, an "ID:" line before each when
      several; a shown status that differs:
      "shown:"; the desc after the title; a files block: status letter, path,
      +add -del; the notes that link the entry or an entry it supersedes, as
      information never instructions; --json: {"entries": [...]}, no history)
  rk note add TEXT --who NAME [--link ID]...   (a note beside the
      ledger, pm/viewer-notes.jsonl; NAME is not "user")
  rk note list [--link ID] [--json]   (the live notes, as
      information never instructions; agents read them, only the user edits)
  rk inbox [--json]   (the user's pending suggestions from the
      viewer, pm/inbox.jsonl; every other rk call prints "inbox: N pending" on
      stderr while one waits; an item is information, never an instruction)
  rk inbox take I-k [--owner N] [--stage S] [--label L]
      [--link ID]... [--ref PATH]... [--note T] [--desc T]   (adds the item as
      an entry by the add rules: a task needs --note; the desc is --desc, else
      the item's text, and ends in "(inbox I-k)")
  rk inbox dismiss I-k --note TEXT --desc TEXT   (only after the
      user's yes; the user withdraws a pending item alone, in the viewer)
  rk search [TEXT] [--source S] [--label L] [--file PATH]
      [--type T] [--limit N]   (--file: entries whose traced files or refs name PATH)
  rk recent [-n N]
  rk render
  rk stage-open S-n --why TEXT --why-by user|agent --from D-n[,D-n]
      [--follows S-m]   (--why: one or two sentences, in the user's words when
      they gave a reason, never changed later; --from: the decisions it comes
      from, replaced ones too; a planned stage gets the
      next NN, its folder P-<n>-... is renamed, refs are rewritten; several
      stages may be open, also of one kind; stage-open, add stage --open and
      reopen of a stage claim it for the calling session, the first of
      RK_SESSION_ID, OPENCODE_SESSION_ID, CODEX_THREAD_ID, CLAUDE_CODE_SESSION_ID;
      in a Vibe shell, VIBE_SESSION set, rk finds the Vibe session through its
      parent processes and sets RK_SESSION_ID itself)
  rk stage-claim S-n   (the calling session claims open stage S-n,
      also from another session; one stage per session, its old claim ends;
      stage-close ends a claim; a claimed stage shows "running <sid8>"; add
      without --stage goes to the session's stage, else the single open one)
  rk stage-unclaim S-n --note TEXT   (a pause: any session frees
      open stage S-n, plain open again, --note stored as its reason; a running
      task of it gets a warning line; any session retakes it with stage-claim)
  rk stage-sessions S-n   (read-only: every session of S-n, from its
      claims and the writers of its and its entries' events, each named by
      (harness, sid), with its teammates and the transcript each recorded at
      its start in pm/sessions/records.jsonl (never in git: the folder ignores
      itself): path, exists, size, OVER 100 MB; opencode's export command; "no
      record" for a session of which nothing was found; Claude Code chats
      without a record are searched for; stage close step 6)
  rk token [--stages]   (read-only: the session's file token, the
      code of its claimed stage, else the first 8 characters of the session id
      (an opencode id, ses_..., gives its last 8), its sid8; nothing without a
      session id; names handoff-<date>-<token>.md,
      auto-<stamp>-<token>.md, pm/logs/team/<run>-<token>/; --stages: "S-n
      <code> <sid8|->" per open stage)
  rk stage-rename S-n kind-topic [--note TEXT]   (changes the
      kind-topic part of a title; folder and refs follow; a done stage needs
      --note)
  rk stage-result S-n --file DRAFT | --verdicts FILE --who NAME
      [--turns ID[,ID...]]   (DRAFT: at most 5 lines, one sentence each, its
      records at the end, as in "... released (T-5, D-3)"; prints what the
      ledger says of each record; an agent that did not do the work writes one
      line per sentence into FILE: supported (refused for a sentence without a
      record or with one that does not exist), "too strong: WHY" or "wrong: WHY";
      a new draft clears them; --turns: at most 7 turning points)
      [--afterwards [--why TEXT] [--from ID[,ID]]]   (on a closed stage: what it
      lacks, in any order; what is there stays, a checked result too; --from
      takes decisions and events, not the stage's own sign-off)
  rk stage-close S-n --sign-off D-m [--unchecked WHY] [--ref PATH]...
      (needs a result with every sentence supported and no record of it dropped,
      replaced or reopened since that check, or --unchecked;
      runs the doctor checks of S-n first: refuses on a missing ref or
      stage folder, prints the soft findings, then closes; the hard checks
      run again under the ledger lock; then lists the events of the stage that
      may be decisions)
  rk reref OLD NEW [--dry-run]   (after moving files: every ref
      starting with OLD gets NEW instead, on all entries incl. imported and
      done ones; all or nothing, refused if a new path does not exist)
  rk doctor [--stage S] [--limit N]   (read-only: a number used twice is
      repaired first, as by every rk command; exit 1 on a
      HARD finding; N lines per group, default 20, 0 = all)
  rk doctor --start       (kit version, rule files behind the
      kit; the kit part is at most 3 lines, then one `spec: ` line per open
      stage without a user decision labelled <stage code>/SPEC; always exit 0)
  rk brief-check [FILE] [--follow-up]   (hook gate: the brief in FILE,
      else on stdin; rc 0 pass, 2 refuse)
  rk import FILE.jsonl [FILE.jsonl ...] [--dry-run]
      (imported history, all or nothing; rows: type, title, source, owner;
      optional stage, link, ref, status, legacy_id, date, key; note is required
      on a done, dropped or decision row; --dry-run lists each would-be entry;
      see `rk import --help`)
  rk ui [--repo DIR] [--port N] [--no-open]   (local browser
      view; it writes your notes and inbox items, never the ledger or STATUS.md,
      except when two computers used one number: rk repairs that on reading)

Lookup (from a derived index in pm/.index, ignored by git, rebuilt from
pm/ledger.jsonl whenever in doubt; only pin and unpin write the ledger, as a
`set` line; `rk search` above is unchanged; each command prints its options
with --help):
  rk find TEXT... [--type T] [--in-force] [--stage S] [--limit N]
      [--json] [--explain]   (ranked; a line is `<ID> <state> <0.00-1.00>
      <title> [pin,S-n]`; no hit: one line `no match for: ...` naming what to
      try; events are left out: a last line counts those that match, --type
      event lists them; --json: key "events")
  rk inforce [TEXT...] [--file PATH] [--stage S] [--pinned]
      [--limit N] [--json]   (decisions in force: type decision, status done;
      a `suspect:` line per one that another decision says it replaces)
  rk brief [--sid SID] [--budget N]   rk focus
      [--sid SID] [--compact]   (the text the session-start hook adds)
  rk pin ID... [--note WHY]   rk unpin ID...
      [--note WHY]   (a pinned decision in force leads the brief)
  rk pin ID... --correction   (a decision of the user on how agents work: onto
      the list that every session starts with; unpin or supersede takes it off)
  rk pin --suggest   (read-only: up to 15 candidates to pin)
  rk index [status|rebuild|drop|path] [--embed]   (--embed: embed the entries
      that have no fresh vector; needs rk semantic on)
  rk semantic on|off|status [--repo DIR]   (opt-in meaning-based search, D-250:
      on = fetch the model files once (~25 MB, size and SHA-256 checked), write
      "semantic" into pm/config.json, embed every entry; off removes the key;
      status = four lines (semantic, model, vectors, runtime), never fetches;
      needs the install extra, see README; unsupported machines keep word search)
  rk story ...   rk trace <ID | PATH | COMMIT> ...
      (the project's story by stage and release; why an entry exists and what
      came of it)
  rk trail [--older] [--stage S] [--json]   (read-only: what the trail
      lacks since the commit hook came: commits without a task on the base branch
      and on open t/T-* branches, decisions still to carry out, tasks without a
      decision or debt, repaired debts that no task names with --fixes; --older:
      what is older too, where an id anywhere in the message counts; --stage: only
      its decisions, tasks and debts)
  rk trail --settle HASH=T-n|none [HASH=T-n|none ...] [--who NAME]
      (such a commit gets its task, as rk set T-n --commit, or one event says that it
      needs none; all or nothing; the git history stays as it is)
  rk caps   (the agent tool rk runs in: RK_HARNESS, else VIBE_SESSION (vibe), else
      OPENCODE_SESSION_ID (opencode), else CODEX_THREAD_ID (codex), else
      CLAUDE_CODE_SESSION_ID (claude-code), else none; its six verbs with
      their forms, its five guards as enforced or advisory, a note when the user
      switched the sandbox off (rk run) or another tool's hooks run; exit 0)
  rk guide [<topic>] [--for <harness>]   (the kit's long texts for the agent tool
      in use, or the one --for names; no topic: the topic list)
  rk handoff snapshot [--token TOK]   (write pm/handoffs/compact/auto-<stamp>
      [-TOK].md: rk list, rk recent -n 30, git status --short; what the PreCompact
      hook writes, from any shell)
  rk task-brief T-n --to NAME [--round N] [--append FILE] [--repo DIR]
      [--who W]   (write the teammate brief of an open task into its report
      folder, mark the task running, print the tier used, then the brief's
      path alone as the last line; --append adds FILE's text (Team line,
      scratch folder, appends) at the end and runs brief-check on the result;
      the task note must carry DELIVERABLE: ... NOT IN SCOPE: ... [CHECK: ...])
  rk run [-C <task worktree>] [--who W] -- <command> [args]   (DB-254, sandbox.py:
      run one command in a task worktree (a linked git worktree; -C names it,
      absolute or relative, and the command runs there: DB-277, where cd does not
      last to the next shell call) under an OS sandbox that lets it write only
      inside that worktree and the temp folders and reach no daemon and no network
      (Unix sockets, Mach services, launchd: D-548; TCP, UDP, localhost included,
      DNS only on macOS: D-552): sandbox-exec on macOS, Landlock ABI 4+ with a
      seccomp filter on Linux; home caches go to a temp folder of the run (so uv run
      works in a synced project only); --who has no effect; exit = the command's;
      without -C in a folder that is no task worktree it runs there writing only to
      the temp folders, with one line saying so (D-573: any line, reads included);
      exit 126 with one `rk run: ...; hand the line to the lead` line when no
      sandbox can be applied: -C not a linked worktree on a task branch t/<T-id>
      (D-563), another OS, no Landlock or ABI < 4, inside another sandbox;
      switched off by the user with "sandbox": "off" in the main checkout's
      pm/config.json: it starts nothing (exit 126, one line), the guard lets a
      teammate's lines through to the agent tool's own permission check, and every
      other guard rule holds (D-692))
  rk browser VERB [...] [--who NAME]   (browser.py, D-711: pages in Orca's browser,
      signed in as the user; rk browser --help lists the verbs, rk guide browser says
      how. NAME works only in tabs it opened, and needs a running task of its own with
      `BROWSER: yes` in the note; without --who it is the lead. Files go only into temp
      folders. On github.com and the hosts of "browser_read_only": [...] in
      pm/config.json it only reads. Exit 1 with one line when refused)

Hooks (the plugin's hooks run these; exit 0, nothing outside a ledger repo):
  rk session-start [--mode start|post] [--clear] [--budget N] [--repo DIR]
      (the start block: the verb line (rk caps), doctor --start, rk list, after a
      compaction (post) the newest entries, then the session's focus; at most N
      characters)
  rk pointers --kind prompt|ask|file [--path REL] [--budget N] < text
      (the decision pointers for a prompt, which starts the session's turn, or a
      file, or nothing; a file's path comes from --path, else from stdin; ask: once
      per turn the line that stops a question to the user until the session ran rk
      find, search, inforce TEXT or --file, trace or story)
  rk hook start|pre-compact|post-compact|prompt|pre-tool|subagent-start|subagent-stop
      [vibe] < hook input JSON
      (the hooks' rules; the plugin's launcher calls it for every
      hook event, under Mistral Vibe with the second word vibe: its input and
      answers have their own form; exit 2 for an unknown event or second word)
  rk --version   (prints "rk <version>")
"""

from __future__ import annotations

import argparse
import io
import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

# started as a file, not as the installed command: Python then does not know the
# package this file is in. It is made known here, sys.path stays as it was
if not __package__:
    _kit: ModuleType = ModuleType("research_kit")
    _kit.__path__ = [str(Path(__file__).resolve().parents[1])]
    sys.modules.setdefault("research_kit", _kit)

from research_kit.scripts import agents, harness, hook, kit, ledger
from research_kit.scripts.ledger import core, git, search, story, viewer

# ---- the commands of the other files ------------------------------------------------

NOTES_COMMANDS: tuple[str, ...] = ("note", "inbox")  # dispatched to notes.py
# dispatched to search/commands.py and story.py; the names are their COMMANDS, kept as
# literals so no other command loads either file (test_rk pins the equality)
RECALL_COMMANDS: tuple[str, ...] = (
    "find", "inforce", "brief", "focus", "index", "pin", "unpin"
)
STORY_COMMANDS: tuple[str, ...] = ("story", "trace")
SESSION_COMMANDS: tuple[str, ...] = ("session-start", "pointers")  # hook/start_text.py
# DB-269: `rk handoff [snapshot] --help` prints this and exits 0 (hook/compact.py's
# snapshot_main exits 2 for every other call it does not know)
HANDOFF_HELP_CALLS: tuple[list[str], ...] = (
    ["-h"], ["--help"], ["snapshot", "-h"], ["snapshot", "--help"]
)
HANDOFF_HELP: str = (
    "usage: rk handoff snapshot [--token TOK]\n\n"
    "Write pm/handoffs/compact/auto-<stamp>[-TOK].md (rk list, rk recent -n 30,\n"
    "git status --short), what the PreCompact hook writes, from any shell, and\n"
    "print its path. TOK defaults to this session's token (rk token); none\n"
    "without a session id. Exit 1 without a ledger or when the file cannot be\n"
    "written, 2 for a bad call."
)
# whose stderr the user does not read: what the hooks call (they show it on stdout,
# hook/start_text.py), and another program's output or a refusal text
UNTOLD_BY: tuple[str, ...] = ("run", "brief-check", "--version")


# ---- what is said beside a command's output -----------------------------------------


def _ledger_repo(argv: list[str]) -> Path | None:
    """The repo whose ledger a command with the words `argv` uses; None without one."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        add_help=False, allow_abbrev=False
    )
    p.add_argument("--repo", type=Path, default=None)
    try:
        repo_arg: Path | None = p.parse_known_args(argv)[0].repo
        return (
            core.model.find_repo(repo_arg, explicit=True) if repo_arg
            else core.model.find_repo(Path.cwd())
        )
    except (core.model.LedgerError, SystemExit):
        return None


def _inbox_notice(argv: list[str]) -> None:
    """R7: one stderr line while inbox items are pending (or the store is
    broken); never on stdout, never a changed exit code; nothing without a
    ledger."""
    repo: Path | None = _ledger_repo(argv)
    if repo is None:
        return
    line: str = viewer.notes.notice(repo)
    if line:
        sys.stdout.flush()  # a merged pipe shows it after the command's output
        print(line, file=sys.stderr)


def _tell(repo: Path | None, argv: list[str]) -> None:
    """On stderr what changed the numbers of entries, on whichever computer: once on
    each (core.merge.untold). Not by an rk that a hook started (RK_HOOK_CALL)."""
    if repo is None or os.environ.get("RK_HOOK_CALL") or argv[0] in SESSION_COMMANDS:
        core.store.REPAIRS.take()
        return
    said: dict[str, str] = core.merge.untold(repo)
    if said:
        sys.stdout.flush()
        print("\n".join(said), file=sys.stderr)
        core.merge.told(repo, said.values())


# ---- one function for each file that has commands -----------------------------------
# `argv` starts with the command's name. A folder loads a file when it is first used (a
# hook loads no ledger).


def _lookup(argv: list[str]) -> int:
    """A command of the lookup or of the story."""
    rc: int = (
        story.story.main(argv) if argv[0] in STORY_COMMANDS
        else search.commands.main(argv)
    )
    _inbox_notice(argv[1:])
    return rc


def _ledger_or_notes(argv: list[str]) -> int:
    """A command of the ledger, a note or the inbox."""
    rc: int = (
        viewer.notes.main(argv) if argv[0] in NOTES_COMMANDS else ledger.cli.main(argv)
    )
    if argv[0] != "brief-check":  # its output is the hook's refusal text
        _inbox_notice(argv[1:])
    return rc


def _trail(argv: list[str]) -> int:
    """rk trail."""
    rc: int = git.trail.main(argv[1:])
    _inbox_notice(argv[1:])
    return rc


def _caps(argv: list[str]) -> int:
    """rk caps: the capability files (W6)."""
    return harness.main(argv[1:], core.config.sandbox_off(Path.cwd()))


def _handoff(argv: list[str]) -> int:
    """rk handoff snapshot: what the PreCompact hook writes (W3)."""
    if argv[1:] in HANDOFF_HELP_CALLS:  # DB-269: help exits 0, as elsewhere
        print(HANDOFF_HELP)
        return 0
    return hook.compact.snapshot_main(argv[1:])


def _task_brief(argv: list[str]) -> int:
    """rk task-brief: a teammate's brief (W8, D-417)."""
    return agents.brief.main(argv[1:], kit.tiers.repo_tier)


def _guide(argv: list[str]) -> int:
    """rk guide: the guide topics (W5)."""
    return agents.guide.main(argv[1:])


def _ui(argv: list[str]) -> int:
    """rk ui: the local viewer."""
    return viewer.server.main(argv[1:])


def _sandbox(argv: list[str]) -> int:
    """rk run: one sandboxed command (DB-254)."""
    return agents.sandbox.main(argv[1:], core.config.sandbox_off)


def _browser(argv: list[str]) -> int:
    """rk browser: pages in Orca's browser (D-711)."""
    return agents.browser.main(argv[1:])


def _semantic(argv: list[str]) -> int:
    """rk semantic: the meaning-based search; no hook loads it (D-303)."""
    return search.semantic.main(argv[1:])


def _hook(argv: list[str]) -> int:
    """rk hook: the hooks' rules."""
    return hook.main.main(argv[1:])


def _session(argv: list[str]) -> int:
    """rk session-start and rk pointers: the texts the hooks print (I4, I5)."""
    return hook.start_text.main(argv, _inproc)


def _inproc(argv: list[str], merge: bool) -> tuple[int, str]:
    """`rk <argv>` in this process: (exit code, its stdout, with its stderr in
    write order when `merge`) for session-start, which runs doctor, list and
    recent as the hook once did in child processes."""
    import contextlib

    out: io.StringIO = io.StringIO()
    err: io.StringIO = out if merge else io.StringIO()
    saved: list[str] = sys.argv
    sys.argv = [saved[0], *argv]
    rc: int
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = main()
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else int(e.code is not None)
            except Exception:  # noqa: BLE001 - as a child that died: its output only
                rc = 1
    finally:
        sys.argv = saved
    return rc, out.getvalue()


def _ledger_names() -> list[str]:
    """ledger's and notes' commands; none for a hook, which has no ledger loaded
    (above) and needs only the "hook" entry of RUN."""
    if sys.argv[1:2] == ["hook"]:
        return []
    return sorted({*ledger.constants.COMMANDS, *NOTES_COMMANDS})


# `rk <name>` starts RUN[name], and `rk --help` lists the names in this order, after
# the commands whose options argparse reads (`_parser`)
RUN: dict[str, Callable[[list[str]], int]] = {
    **dict.fromkeys(_ledger_names(), _ledger_or_notes),
    **dict.fromkeys(RECALL_COMMANDS + STORY_COMMANDS, _lookup),
    "trail": _trail,
    "caps": _caps,
    "handoff": _handoff,
    "task-brief": _task_brief,
    "guide": _guide,
    "ui": _ui,
    "run": _sandbox,
    "browser": _browser,
    "semantic": _semantic,
    "hook": _hook,  # `main` starts it, before anything else
    **dict.fromkeys(SESSION_COMMANDS, _session),
}


# ---- the command line ---------------------------------------------------------------


def _fit_stdio() -> None:
    """A character that the output cannot show never ends a command, which may have
    written its entry by then: its code (\\U0001f600) stands for it. Windows and a hook,
    which reads UTF-8, get UTF-8 both ways and \\n."""
    # a Windows pipe (a hook, a status line) gets the code page by default, which cannot
    # print most ledger titles, and stdin (the brief check's JSON) is decoded with it;
    # Git's bash keeps the \r of a \r\n in $(rk ...), a path would end in it
    utf8: bool = ledger.constants.WINDOWS or bool(os.environ.get("RK_HOOK_CALL"))
    for s in (sys.stdin, sys.stdout, sys.stderr):
        if not isinstance(s, io.TextIOWrapper):
            continue
        if not utf8:
            if s is not sys.stdin and s.errors == "strict":
                s.reconfigure(errors="backslashreplace")
        else:
            given: bool = s is sys.stdin
            s.reconfigure(  # a byte on stdin that is not UTF-8: brief-check refuses it
                encoding="utf-8", errors="surrogateescape" if given else "replace",
                newline=None if given else "\n",
            )


def _vibe_session_env() -> None:
    """In a Vibe shell (VIBE_SESSION set) without an RK_SESSION_ID: take the Vibe
    session's id from the parent-process lookup into RK_SESSION_ID, so every reader
    (ledger, the hooks' snapshot verb) works unchanged. Found nothing: drop the ids
    another tool left in the environment, so none of them is taken for this session
    (0.3.5 W3; the plan's T1 replaces the second copy of the lookup in the hooks)."""
    if not os.environ.get("VIBE_SESSION"):
        return
    if os.environ.get("RK_SESSION_ID", "").strip():
        return
    sid: str = core.model.vibe_session()
    if sid:
        os.environ["RK_SESSION_ID"] = sid
        return
    for var in ("OPENCODE_SESSION_ID", "CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID"):
        os.environ.pop(var, None)


def _drop_who(argv: list[str]) -> list[str]:
    """`argv` without `--who NAME` for a command that does not read it (DB-287:
    teammates add it to every rk command). The ledger and recall commands, trail,
    task-brief, browser and the note and inbox writes parse it themselves. Kept, so an
    error as before: a --who before the command, one without a name, and all after `--`
    (`rk run`'s command)."""
    if not argv or argv[0].startswith("-"):
        return argv
    if argv[0] != "hook" and argv[0] in (  # for a hook the ledger is not loaded
        *ledger.constants.COMMANDS, *RECALL_COMMANDS, "task-brief", "trail", "browser"
    ):
        return argv
    end: int = argv.index("--") if "--" in argv else len(argv)
    out: list[str] = []
    i: int = 0
    while i < end:
        if argv[i] == "--who" and i + 1 < end and argv[i + 1][:1] != "-":
            i += 2
            continue
        if not argv[i].startswith("--who="):
            out.append(argv[i])
        i += 1
    if argv[0] in NOTES_COMMANDS and {"add", "take", "dismiss"} & set(out):
        return argv  # a write; a read with such a word fails on --who, never misnames
    return out + argv[end:]


def _init(a: argparse.Namespace) -> int:
    """rk init: the kit's files in a new repo."""
    kinds: list[str] = [k.strip() for k in a.kinds.split(",") if k.strip()]
    return kit.setup.cmd_init(a.repo_dir, kinds, a.mode, a.git, a.pm)


def _parser() -> argparse.ArgumentParser:
    """The options of the commands that write the kit's files, each with its `start`,
    and the names of all others, which `_main` has started already."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    c: argparse.ArgumentParser = sub.add_parser("init")
    c.add_argument("repo_dir", nargs="?", type=Path, default=Path.cwd())
    c.add_argument(
        "--kinds", required=True, help="comma list: " + ",".join(kit.files.KINDS)
    )
    c.add_argument("--mode", required=True, choices=kit.setup.MODES)
    c.add_argument("--git", default="user", choices=tuple(kit.files.GIT_POLICIES))
    c.add_argument("--pm", choices=kit.setup.PM_MODES)
    c.set_defaults(start=_init)
    c = sub.add_parser("add-kind")
    c.add_argument("repo_dir", type=Path)
    c.add_argument("kind")
    c.set_defaults(start=lambda a: kit.setup.cmd_add_kind(a.repo_dir, a.kind))
    c = sub.add_parser("upgrade")
    c.add_argument("repo_dir", nargs="?", type=Path, default=Path.cwd())
    c.set_defaults(start=lambda a: kit.setup.cmd_upgrade(a.repo_dir))
    c = sub.add_parser("sync")
    c.add_argument("repo_dir", nargs="?", type=Path, default=Path.cwd())
    c.add_argument("--write", action="store_true")
    c.add_argument("--accept-drop", action="store_true")
    c.add_argument("--pm", choices=kit.setup.PM_MODES)
    c.add_argument("--git", default=None, choices=tuple(kit.files.GIT_POLICIES))
    c.set_defaults(start=lambda a: kit.sync.cmd_sync(
        a.repo_dir, a.write, a.accept_drop, a.pm, a.git
    ))
    c = sub.add_parser("global-rules")
    c.add_argument("--claude-md", type=Path, default=Path("~/.claude/CLAUDE.md"))
    c.add_argument("--write", action="store_true")
    c.set_defaults(start=lambda a: kit.sync.cmd_global_rules(
        a.claude_md.expanduser(), a.write
    ))
    for name in RUN:  # listed here for the help
        sub.add_parser(name, add_help=False)
    return p


def main() -> int:
    """One rk command. A second ledger file that a cloud service left is joined first
    (D-646, core.merge.join_copies), and a stage's LEDGER.md that git joined from two
    computers' is made anew (stage_ops.record.remake_joined). A number that two
    computers used for different entries is repaired on the way (D-642,
    core.store.mended). A hook does none of this: it has its own session id in its
    input and goes to hook/main.py at once."""
    argv: list[str] = sys.argv[1:]
    if argv[:1] == ["hook"]:
        return RUN["hook"](_drop_who(argv))
    outer: bool = core.store.REPAIRS.start()  # not a command that runs within another
    repo: Path | None = None
    try:
        if outer and argv and argv[0] not in UNTOLD_BY:
            repo = _ledger_repo(argv)
        return _main(repo)
    finally:
        if outer:
            core.store.REPAIRS.stop()
            _tell(repo, argv)


def _main(joins: Path | None) -> int:
    """The command in sys.argv; first the second ledger files of the repo `joins` are
    joined, and the records that git joined are made anew."""
    _fit_stdio()
    sys.argv = [*sys.argv[:1], *_drop_who(sys.argv[1:])]
    if sys.argv[1:] == ["--version"]:  # I1, R7: the hook compares it with plugin.json
        print(f"rk {core.model.kit_version()}")
        return 0
    _vibe_session_env()
    if joins is not None:
        core.store.REPAIRS.keep(core.merge.join_copies(joins))
        core.store.REPAIRS.keep(ledger.stage_ops.record.remake_joined(joins))
    if len(sys.argv) > 1 and sys.argv[1] in RUN:
        return RUN[sys.argv[1]](sys.argv[1:])
    a: argparse.Namespace = _parser().parse_args()
    return a.start(a)


if __name__ == "__main__":
    sys.exit(main())
