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
dismiss: after that word); one that logs nothing ignores it.

Ledger store (pm/ledger.jsonl, see ledger.py; every command of this part but caps,
guide, handoff and run takes --repo DIR; every ID argument also takes a label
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
      [--rejected TEXT]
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
      several IDs take only --owner, --stage, --note, --link and --ref)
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

Lookup (recall.py reads a derived index in pm/.index, ignored by git, rebuilt from
pm/ledger.jsonl whenever in doubt; story.py reads the ledger; only pin and
unpin write the ledger, as a `set` line; `rk search` above is unchanged;
each command prints its options with --help):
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
  rk trail [--older] [--stage S] [--json]   (read-only, trail.py: what the trail
      lacks since the commit hook came: commits without a task on the base branch
      and on open t/T-* branches, decisions still to carry out, tasks without a
      decision or debt; --older: what is older too, where an id anywhere in the
      message counts; --stage: only its decisions and tasks)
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
      (the hooks' rules, hook.py; the plugin's launcher calls it for every
      hook event, under Mistral Vibe with the second word vibe: its input and
      answers have their own form; exit 2 for an unknown event or second word)
  rk --version   (prints "rk <version>")
"""

from __future__ import annotations

import argparse
import difflib
import importlib.util
import io
import itertools
import json
import os
import re
import sys
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType

TEMPLATE_DIR: Path = Path(__file__).resolve().parents[1] / "template"
APPENDIX: str = "## Project appendix"
KINDS: tuple[str, ...] = ("paper", "software", "reverse-eng", "experiment", "thesis")
PM_DIRS: tuple[str, ...] = (
    "handoffs/open",
    "handoffs/done",
    "handoffs/compact",
    "scratch",
    "logs",
    "logs/team",  # teammate reports outside an open stage (team skill, reports)
    "reviews",
    "living",
    "kinds",
)
MODES: tuple[str, ...] = ("light", "full")
GIT_POLICIES: dict[str, str] = {
    "user": "user commits",
    "orchestrator": "orchestrator commits",
    "integrator": "integrator commits",  # D-155: each session in its worktree
}
INTEGRATOR: str = "<session name>"  # `Integrator:` placeholder, filled by hand


def set_git(appendix: str, policy: str) -> str:
    """`Git policy:` set to `policy`; for integrator also an `Integrator:` line
    below it when the appendix has none (D-155)."""
    value: str = GIT_POLICIES[policy]
    if policy == "integrator" and get_field(appendix, "Integrator") is None:
        value += f"\nIntegrator: {INTEGRATOR}"
    return set_field(appendix, "Git policy", value)
CORE_STAMP_RE: re.Pattern[str] = re.compile(r"<!-- research-kit: \S+ -->")
LEGACY_STAMP_RE: re.Pattern[str] = re.compile(r"<!-- paper-playbook: \S+ -->")
KINDS_RE: re.Pattern[str] = re.compile(
    r"^<!-- rk:kinds -->[ \t]*$.*?^<!-- /rk:kinds -->[ \t]*$", re.M | re.S
)
KIND_LINE_RE: re.Pattern[str] = re.compile(r"^- Kind `([^`]+)`", re.M)
GI_START: str = "# >>> research-kit"
GI_END: str = "# <<< research-kit"
# local-only mode: block of git's exclude file (design I4) and output lines (I5)
_EXCL_START: str = "# >>> research-kit (local only)"
_EXCL_LINES: list[str] = ["pm/", "AGENTS.md", "CLAUDE.md", "**/_dry/"]  # I4
_NO_GIT: str = "no git repo: exclude block not written"
_REFUSAL: str = (
    "pm/ has files in git; local-only needs them untracked first "
    "(git rm -r --cached pm/ is yours to run)"
)
_INTEGRATOR_REFUSAL: str = (  # D-170
    "--git integrator needs a local-only pm/ (sessions share one ledger that no "
    "branch carries): add --pm local, or use --git user or orchestrator"
)
_INTEGRATOR_APPENDIX_REFUSAL: str = (  # D-170, DB-113 F2: no --git given
    "this AGENTS.md has Git policy: integrator commits, which needs a local-only "
    "pm/ (sessions share one ledger that no branch carries): add --pm local, or "
    "set the policy with --git user or orchestrator"
)
_EXCL_LABEL: str = ".git/info/exclude"
_PM_MODES: tuple[str, ...] = ("local", "tracked")


def _load_sibling(name: str, file: str) -> ModuleType:
    """`file` next to this file: python3 -I drops the script dir from sys.path; one
    module is loaded once (`name` in sys.modules), a failed load is not kept.
    A module with a LOAD list gets this loader in it: recall.py, story.py,
    semantic.py and session.py load their siblings through it (DB-172, DB-199)."""
    if name in sys.modules:
        return sys.modules[name]
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(file)
    )
    if spec is None or spec.loader is None:
        raise ImportError(file)
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look the module up here
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    load: object = getattr(mod, "LOAD", None)
    if isinstance(load, list):
        load[:] = [_load_sibling]
    return mod


def _session() -> ModuleType:
    """session.py (rk session-start, rk pointers), this file's loader in it."""
    return _load_sibling("rk_session", "session.py")


def _semantic() -> ModuleType:
    """semantic.py (rk semantic), this file's loader in it; only `rk semantic`
    loads it here (the hooks never do, D-303)."""
    return _load_sibling("rk_semantic", "semantic.py")


def _trail() -> ModuleType:
    """trail.py (the commit hook, rk trail), this file's loader in it."""
    return _load_sibling("rk_trail", "trail.py")


def _install_hook(repo_dir: Path) -> None:
    for line in _trail().install_hook(repo_dir):
        print(line)


# Not for a hook: it runs on every Bash and Edit, most of them need no ledger, and
# ledger.py is the largest file to load. `main` hands a hook to hook.py before anything
# here uses `ledger`; hook.py loads it through LOAD for the rules that ask it.
if sys.argv[1:2] != ["hook"]:
    ledger: ModuleType = _load_sibling("rk_ledger", "ledger.py")


def _harness() -> str:
    """The detected harness (ledger's one detection, `_detected`)."""
    return ledger._detected()


def _read(path: Path) -> str:
    """UTF-8 on every OS (the Windows default is its code page, e.g. cp1252)."""
    return path.read_text(encoding="utf-8")


def _read_own(path: Path) -> str:
    """A file that is the user's, "" when there is none, so that `_write` gives back
    every byte: its line ends stay as they are, and a byte that is not UTF-8 becomes a
    stand-in character."""
    if not path.exists():
        return ""
    return path.read_bytes().decode("utf-8", "surrogateescape")


def _line_end(text: str) -> str:
    """How the first line of `text` ends: \\r\\n or \\n."""
    return "\r\n" if text.partition("\n")[0].endswith("\r") else "\n"


def _write(path: Path, text: str) -> None:
    """`text` as UTF-8 on every OS. A file whose lines end in \\r\\n keeps that (`_read`
    does not show it); a new file gets \\n."""
    if "\r\n" not in text and _line_end(_read_own(path)) == "\r\n":
        text = text.replace("\n", "\r\n")
    path.write_bytes(text.encode("utf-8", "surrogateescape"))


def _cannot_start(repo_dir: Path, local: bool) -> bool:
    """True, and one line says why, when a file of the user's that rk adds a block to
    cannot be read. Asked before the first write: no command stops halfway."""
    files: list[Path] = [
        repo_dir / name for name in (".gitignore", ".gitattributes", "CLAUDE.md")
    ]
    exclude: Path | None = ledger.git_exclude_file(repo_dir) if local else None
    if exclude is not None:
        files.append(exclude)
    for path in files:
        try:
            _read_own(path)
        except OSError as e:
            print(f"error: {path} cannot be read ({e.strerror}); nothing was written; "
                  "make it a file you can read, or move it away, and run this again")
            return True
    return False


def _utf8_stdio() -> None:
    """Windows: a pipe (a hook, a status line) gets the code page by default,
    which cannot print most ledger titles, and stdin (the brief check's JSON) is
    decoded with it. UTF-8 both ways there; elsewhere the streams stay as set. And \\n:
    Git's bash keeps the \\r of a \\r\\n in $(rk ...), a path would end in it."""
    if not ledger.WINDOWS:
        return
    for s in (sys.stdin, sys.stdout, sys.stderr):
        if isinstance(s, io.TextIOWrapper):
            s.reconfigure(encoding="utf-8", errors="replace",
                          newline=None if s is sys.stdin else "\n")


# ---- text helpers -----------------------------------------------------------


def split(text: str, name: str) -> tuple[str, str]:
    """Return (generic part, appendix part) split at the appendix heading.

    Kind files (name starting with "kind:") may lack the heading: whole text
    is generic then.
    """
    m: re.Match[str] | None = re.search(rf"^{re.escape(APPENDIX)}", text, re.M)
    if m is None:
        if name.startswith("kind:"):
            return text, ""
        sys.exit(f"error: no '{APPENDIX}' heading in {name}")
    return text[: m.start()], text[m.start() :]


def stamp(text: str) -> str:
    m: re.Match[str] | None = ledger.STAMP_RE.search(text)
    return m.group(1) if m else "none"


def merge(template: str, repo: str, name: str = "repo AGENTS.md") -> str:
    tname: str = name if name.startswith("kind:") else "template"
    return split(template, tname)[0] + split(repo, name)[1]


def dropped_lines(
    template: str, repo: str, name: str = "repo AGENTS.md", extra: str = ""
) -> list[str]:
    """Non-blank lines in the repo's generic part that the template lacks.

    `extra` = more text whose lines count as kept (legacy: the paper kind).
    """
    tname: str = name if name.startswith("kind:") else "template"
    keep: set[str] = set(split(template, tname)[0].splitlines())
    keep |= set(extra.splitlines())
    r_head: str = split(repo, name)[0]
    return [ln for ln in r_head.splitlines() if ln.strip() and ln not in keep]


def _own_lines(
    template: str, repo: str, name: str = "repo AGENTS.md", extra: str = ""
) -> list[str]:
    """`dropped_lines` without the lines rk owns, the stamp and the written-for line:
    a new version or another setup is not a dropped rule."""
    return [
        ln for ln in dropped_lines(template, repo, name, extra)
        if not ledger.STAMP_RE.search(ln) and not ledger.WRITTEN_RE.fullmatch(ln)
    ]


def render_core(template: str, values: dict[str, str]) -> str:
    """The core template for a repo with these `ledger.core_values`: its parts
    (`guide.select_setup`) and the common text; line 2 says which values the text
    was written for."""
    text: str = _load_sibling("rk_guide", "guide.py").select_setup(template, values)
    line1, sep, rest = text.partition("\n")
    return f"{line1}{sep}{ledger.written_for(values)}\n{rest}"


CORE_MAX: int = 24576  # bytes of each variant: Codex reads 32 KiB, the appendix grows


def core_variants() -> dict[str, str]:
    """The shipped core template as written for every setup (`git=.. mode=.. pm=..`):
    what the size limit holds for."""
    raw: str = _read(TEMPLATE_DIR / "AGENTS.md")
    return {
        " ".join(f"{a}={v}" for a, v in zip(ledger.CORE_AXES, combo)):
            render_core(raw, dict(zip(ledger.CORE_AXES, combo)))
        for combo in itertools.product(*ledger.CORE_AXES.values())
    }


def _unknown_notes(app: str, values: dict[str, str]) -> None:
    """One line per appendix value rk does not know: every rule of it is written."""
    for axis, key, what in (
        ("git", "Git policy", "git policy"), ("mode", "Mode", "mode")
    ):
        if values[axis]:
            continue
        have: str | None = get_field(app, key)
        print(
            (f"note: the appendix has no `{key}:` line" if have is None
             else f"note: rk does not know the appendix line `{key}: {have}`")
            + f", so the rules of every {what} are written"
        )


def is_legacy(text: str) -> bool:
    return bool(LEGACY_STAMP_RE.search(text)) and not CORE_STAMP_RE.search(text)


def _field_re(key: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(key)}:[ \t]*(.*?)[ \t]*$", re.M)


def get_field(appendix: str, key: str) -> str | None:
    m: re.Match[str] | None = _field_re(key).search(appendix)
    return m.group(1) if m else None


def set_field(appendix: str, key: str, value: str) -> str:
    """Rewrite the first `Key:` line; append `Key: value` if there is none."""
    line: str = f"{key}: {value}"
    pat: re.Pattern[str] = _field_re(key)
    if pat.search(appendix):
        return pat.sub(lambda _m: line, appendix, count=1)
    sep: str = "" if appendix.endswith("\n") else "\n"
    return f"{appendix}{sep}{line}\n"


# W7 (D-415): one appendix line per team role, `Tier <role>: <cli>, <model>, effort
# <effort>` (arch4 I6). A role without a valid line takes its default, so a repo
# synced from 0.3.1 works as before; `rk sync` keeps the repo's lines and adds none,
# `rk init` writes the defaults (set_tiers).
TIER_DEFAULT_MODEL: dict[str, str] = {
    "junior": "haiku", "senior": "sonnet", "expert": "opus", "architect": "fable",
    "critic": "opus",
}
TIER_CLI: str = "claude"
TIER_CLI_OF: dict[str, str] = {
    "claude-code": "claude", "codex": "codex", "opencode": "opencode", "vibe": "vibe",
}
TIER_EFFORT: str = "high"
# the model class holds what opencode provider ids use: `/` (provider/model), `:`
# (OpenRouter `...:free`, Ollama `qwen3:8b`, Bedrock `...-v1:0`), `@` (Vertex)
TIER_RE: re.Pattern[str] = re.compile(
    r"([a-z0-9-]+)[ \t]*,[ \t]*([A-Za-z0-9._/:@-]+)[ \t]*,[ \t]*effort[ \t]+"
    r"(low|medium|high|xhigh)"
)


def tier_line(role: str, cli: str, model: str, effort: str) -> str:
    return f"Tier {role}: {cli}, {model}, effort {effort}"


def tier_of(
    appendix: str, role: str, harness: str = "none"
) -> tuple[tuple[str, str, str], str]:
    """((cli, model, effort) of `role` read from the appendix, a warning): the first
    well-formed `Tier <role>:` line whose cli is the harness's (TIER_CLI_OF; a
    harness not in the map takes the first well-formed line). With no such line
    claude-code and none get the role's default, codex, opencode and vibe get (<cli>,
    '', ''): the tool picks the model (taskbrief.NO_TIER). For vibe the model field
    is the name of an agent file (`config_name`). One warning line at most: a
    malformed line's, else (DB-243) the first skipped well-formed line whose cli no
    harness uses; a known cli of another harness is silent."""
    cli_of: str | None = TIER_CLI_OF.get(harness)
    known: list[str] = sorted(set(TIER_CLI_OF.values()))
    bad: str | None = None
    unknown: tuple[str, str] | None = None  # (line text, its cli)
    for line in _field_re(f"Tier {role}").finditer(appendix):
        m: re.Match[str] | None = TIER_RE.fullmatch(line.group(1))
        if m is None:
            bad = line.group(1) if bad is None else bad
        elif cli_of is None or m.group(1) == cli_of:
            return (m.group(1), m.group(2), m.group(3)), ""
        elif unknown is None and m.group(1) not in known:
            unknown = (line.group(1), m.group(1))
    default: tuple[str, str, str] = (TIER_CLI, TIER_DEFAULT_MODEL[role], TIER_EFFORT)
    used: str = f"the default ({', '.join(default[:2])}, effort {default[2]}) is used"
    no_tier: dict[str, str] = _load_sibling(
        "rk_taskbrief", "taskbrief.py").NO_TIER  # one source of the two texts
    if harness in no_tier:
        default, used = (TIER_CLI_OF[harness], "", ""), no_tier[harness]
    if bad is not None:
        return default, (
            f'warning: appendix line "Tier {role}: {bad}" is not '
            f'"Tier {role}: <cli>, <model>, effort low|medium|high|xhigh"; {used}'
        )
    if unknown is not None:
        return default, (
            f'warning: appendix line "Tier {role}: {unknown[0]}" names the CLI '
            f'"{unknown[1]}", which rk does not know ({", ".join(known)}); {used}'
        )
    return default, ""


def set_tiers(appendix: str) -> str:
    """The default tier line of every role the appendix has none for, below the
    `Git policy:` block (below `Integrator:` when there is one); the end when there
    is no such line. A line that is there stays, as written."""
    new: str = "".join(
        tier_line(r, TIER_CLI, m, TIER_EFFORT) + "\n"
        for r, m in TIER_DEFAULT_MODEL.items()
        if get_field(appendix, f"Tier {r}") is None
    )
    at: re.Match[str] | None = re.search(
        r"^Git policy:.*\n(?:Integrator:.*\n)?", appendix, re.M
    )
    if not new:
        return appendix
    if at is None:
        return appendix + ("" if appendix.endswith("\n") else "\n") + new
    return appendix[: at.end()] + new + appendix[at.end() :]


def repo_tier(repo: Path, role: str, harness: str = "none") -> tuple[str, str, str]:
    """`tier_of` for the AGENTS.md of `repo` (the defaults without a readable one);
    a warning goes to stderr."""
    try:
        app: str = split(_read(repo / "AGENTS.md"), "repo AGENTS.md")[1]
    except (OSError, UnicodeDecodeError, SystemExit):  # no file, or no appendix
        app = ""
    tier, warn = tier_of(app, role, harness)
    if warn:
        print(warn, file=sys.stderr)
    return tier


def kinds_block(kinds: list[str]) -> str:
    """Managed block, one line per kind, in KINDS order."""
    lines: list[str] = ["<!-- rk:kinds -->"]
    for k in sorted(set(kinds), key=lambda k: KINDS.index(k) if k in KINDS else 99):
        lines.append(
            f"- Kind `{k}`: read `pm/kinds/{k}.md` at session start and after "
            "every compact."
        )
    lines.append("<!-- /rk:kinds -->")
    return "\n".join(lines)


def active_kinds(appendix: str) -> list[str]:
    m: re.Match[str] | None = KINDS_RE.search(appendix)
    return KIND_LINE_RE.findall(m.group(0)) if m else []


def set_kinds(appendix: str, kinds: list[str]) -> str:
    block: str = kinds_block(kinds)
    if KINDS_RE.search(appendix):
        return KINDS_RE.sub(lambda _m: block, appendix, count=1)
    sep: str = "" if appendix.endswith("\n") else "\n"
    return f"{appendix}{sep}{block}\n"


def _marked_block(old: str, start: str, lines: list[str]) -> str:
    """`old` with the block start..GI_END added once or refreshed in place, in the line
    ends of `old`."""
    eol: str = _line_end(old)
    block: str = eol.join([start, *lines, GI_END]) + eol
    pat: re.Pattern[str] = re.compile(
        rf"^{re.escape(start)}\r?$.*?^{re.escape(GI_END)}\r?$\n?", re.M | re.S
    )
    if pat.search(old):
        return pat.sub(lambda _m: block, old, count=1)
    if old and not old.endswith("\n"):
        old += eol
    return old + (eol if old else "") + block


def gitignore_text(old: str) -> str:
    """`old` with the research-kit block added once or refreshed in place."""
    lines: list[str] = _read(TEMPLATE_DIR / "gitignore").splitlines()
    return _marked_block(old, GI_START, lines)


def _excl_start(prefix: str) -> str:
    """Start line of this kit folder's block; the prefix tells folders apart (D-78)."""
    return f"{_EXCL_START} {prefix}" if prefix else _EXCL_START


def _exclude_state(repo_dir: Path) -> tuple[Path, str, str] | None:
    """(git's exclude file, its text, text with the local block); None: no git."""
    path: Path | None = ledger.git_exclude_file(repo_dir)
    prefix: str | None = ledger.git_prefix(repo_dir)  # anchors the lines (D-76)
    if path is None or prefix is None:
        return None
    old: str = _read_own(path)
    anchor: str = re.sub(r"([\\*?\[\]])", r"\\\1", prefix)  # glob characters
    lines: list[str] = [f"/{anchor}{ln}" for ln in _EXCL_LINES]
    return path, old, _marked_block(old, _excl_start(prefix), lines)


def _ensure_exclude(repo_dir: Path) -> Path | None:
    """Add or refresh the local block in git's exclude file and return the
    file; None (line printed) when there is no git repo."""
    state: tuple[Path, str, str] | None = _exclude_state(repo_dir)
    if state is None:
        print(_NO_GIT)
        return None
    path, old, new = state
    if new != old:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, new)
    return path


def _ensure_ignore(repo_dir: Path, local: bool) -> None:
    """The ignore write of add-kind and upgrade for the repo's mode."""
    if local:
        _ensure_exclude(repo_dir)
    else:
        ensure_gitignore(repo_dir)


def _config(repo_dir: Path) -> dict[str, object] | None:
    """pm/config.json through the ledger's reader; None (line printed) if broken."""
    try:
        return ledger.read_config(repo_dir)
    except ledger.LedgerError as e:
        print(e)
        return None


def _config_text(cfg: dict[str, object], pm: str) -> str:
    """The text of pm/config.json with `pm` set, every other key kept."""
    return json.dumps({**cfg, "pm": pm}, indent=2, ensure_ascii=False) + "\n"


def ensure_gitignore(repo_dir: Path) -> bool:
    """Add or refresh the research-kit block in .gitignore; True if changed."""
    path: Path = repo_dir / ".gitignore"
    old: str = _read_own(path)
    new: str = gitignore_text(old)
    if new == old:
        return False
    _write(path, new)
    return True


CB_START: str = "<!-- research-kit:compact >>> -->"
CB_END: str = "<!-- <<< research-kit:compact -->"


def compact_text(
    old: str,
    tpl: str = "compact-instructions.md",
    start: str = CB_START,
    end: str = CB_END,
) -> str:
    """`old` with the marked template block added once or refreshed, in the line ends
    of `old`."""
    eol: str = _line_end(old)
    body: str = _read(TEMPLATE_DIR / tpl).rstrip("\n")
    block: str = f"{start}\n{body}\n{end}\n".replace("\n", eol)
    pat: re.Pattern[str] = re.compile(
        rf"^{re.escape(start)}\r?$.*?^{re.escape(end)}\r?$\n?", re.M | re.S
    )
    if pat.search(old):
        return pat.sub(lambda _m: block, old, count=1)
    if not old:
        return block
    sep: str = eol if old.endswith("\n") else eol * 2
    return f"{old}{sep}{block}"


def ensure_block(
    path: Path, name: str, tpl: str, start: str, end: str, write: bool
) -> tuple[bool, str]:
    """Add/refresh a marked block in `path`; (changed, unified diff)."""
    old: str = _read_own(path)
    new: str = compact_text(old, tpl, start, end)
    if new == old:
        return False, ""
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, new)
    return True, _diff(old, new, name)


def ensure_compact_block(repo_dir: Path, write: bool) -> tuple[bool, str]:
    """Add/refresh the marked block in CLAUDE.md; (changed, unified diff)."""
    return ensure_block(
        repo_dir / "CLAUDE.md",
        "CLAUDE.md",
        "compact-instructions.md",
        CB_START,
        CB_END,
        write,
    )


LEGACY_README: str = "paper/README.md"
NEW_README: str = "pm/README.md"
# bare or ./paper/README.md; not ../paper/README.md (outside the repo root)
LEGACY_README_RE: re.Pattern[str] = re.compile(
    r"(?<![\w/.-])((?:\./)?)paper/README\.md(?!\w)"
)


def repoint_paper_readme(text: str) -> str:
    """`text` with the legacy README path replaced; nothing else touched."""
    return LEGACY_README_RE.sub(lambda m: m.group(1) + NEW_README, text)


GB_START: str = "<!-- research-kit:global >>> -->"
GB_END: str = "<!-- <<< research-kit:global -->"


def cmd_global_rules(claude_md: Path, write: bool) -> int:
    """Team-roles block in the global CLAUDE.md; dry run unless `write`."""
    changed, diff = ensure_block(
        claude_md, str(claude_md), "global-claude.md", GB_START, GB_END, write
    )
    if not changed:
        print("up to date")
    elif write:
        print(f"wrote {claude_md}")
    else:
        print(f"{diff}\n\ndry run; rerun with --write to apply")
    return 0


def migrate_text(
    repo_agents: str,
    core_template: str,
    legacy_stages: str | None = "paper/stages/",
    legacy_waste: str | None = None,
) -> str:
    """Legacy paper-playbook AGENTS.md -> research-kit core + old appendix."""
    app: str = split(repo_agents, "repo AGENTS.md")[1]
    first: bool = True

    def take(new: str) -> None:
        """Adopt `new`; the first pure append gets one blank line before it."""
        nonlocal app, first
        tail: str = new[len(app) :]
        if first and new != app and new.startswith(app) and (
            app.endswith("\n") or tail.startswith("\n")
        ):
            new = app.rstrip("\n") + "\n\n" + tail.lstrip("\n")
            first = False
        app = new

    take(set_field(app, "Mode", "full"))
    take(set_field(app, "Git policy", GIT_POLICIES["user"]))
    if legacy_stages:
        take(set_field(app, "Legacy stages", legacy_stages))
    if legacy_waste:
        take(set_field(app, "Legacy waste", legacy_waste))
    take(set_kinds(app, ["paper"]))
    return split(core_template, "template")[0] + app


# ---- file helpers -----------------------------------------------------------


def _kind_template(kind: str) -> Path:
    return TEMPLATE_DIR / "kinds" / f"{kind}.md"


def _pm_dirs(repo_dir: Path, mode: str) -> list[Path]:
    rels: list[str] = [*PM_DIRS, *(["stages"] if mode == "full" else [])]
    return [repo_dir / "pm" / r for r in rels]


def _pm_skeletons(repo_dir: Path) -> list[tuple[Path, Path]]:
    """(template file, repo target) for every template/pm file."""
    src: Path = TEMPLATE_DIR / "pm"
    return [
        (p, repo_dir / "pm" / p.relative_to(src))
        for p in sorted(src.rglob("*"))
        if p.is_file()
    ]


def _missing(repo_dir: Path, mode: str) -> tuple[list[Path], list[tuple[Path, Path]]]:
    dirs: list[Path] = [d for d in _pm_dirs(repo_dir, mode) if not d.is_dir()]
    files: list[tuple[Path, Path]] = [
        (s, t) for s, t in _pm_skeletons(repo_dir) if not t.exists()
    ]
    return dirs, files


def _create(dirs: list[Path], files: list[tuple[Path, Path]]) -> None:
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
    for src, dst in files:
        dst.parent.mkdir(parents=True, exist_ok=True)
        _write(dst, _read(src))


def _read_agents(repo_dir: Path) -> str | None:
    path: Path = repo_dir / "AGENTS.md"
    if not path.exists():
        print(f"{path} missing; run: init {repo_dir}")
        return None
    return _read(path)


def _bad_kinds(kinds: list[str]) -> list[str]:
    return [k for k in kinds if k not in KINDS]


# ---- commands ---------------------------------------------------------------


def cmd_init(
    repo_dir: Path, kinds: list[str], mode: str, git_policy: str, pm: str | None = None
) -> int:
    """`pm` None: pm/config.json decides (tracked without a file)."""
    target: Path = repo_dir / "AGENTS.md"
    bad: list[str] = _bad_kinds(kinds)
    if bad:
        print(f"unknown kind(s): {', '.join(bad)}; valid: {', '.join(KINDS)}")
        return 1
    if mode not in MODES or git_policy not in GIT_POLICIES:
        print(f"mode must be one of {MODES}, git one of {tuple(GIT_POLICIES)}")
        return 1
    if pm is not None and pm not in _PM_MODES:
        print(f"pm must be one of {_PM_MODES}")
        return 1
    if not repo_dir.is_dir():
        print(f"{repo_dir} is not a directory")
        return 1
    if target.exists():
        print(f"{target} exists; use: sync {repo_dir}")
        return 1
    missing: list[str] = [k for k in kinds if not _kind_template(k).exists()]
    if missing:
        print(f"template missing for kind(s): {', '.join(missing)}")
        return 1
    cfg: dict[str, object] | None = _config(repo_dir)
    if cfg is None:
        return 1
    local: bool = (pm or cfg["pm"]) == "local"  # the flag wins over the file
    if git_policy == "integrator" and not local:
        print(_INTEGRATOR_REFUSAL)
        return 1
    if pm == "local" and ledger.git_tracked(repo_dir, "pm/"):
        print(_REFUSAL)
        return 1
    if _cannot_start(repo_dir, local):
        return 1
    template: str = _read(TEMPLATE_DIR / "AGENTS.md")
    head, app = split(template, "template")
    app = set_field(app, "Mode", mode)
    app = set_git(app, git_policy)
    app = set_tiers(app)  # W7: the template file carries no tier text
    app = set_kinds(app, kinds)
    values: dict[str, str] = {
        "git": git_policy, "mode": mode, "pm": "local" if local else "tracked"
    }
    _write(target, render_core(head, values) + app)
    dirs, files = _missing(repo_dir, mode)
    _create(dirs, files)
    for k in kinds:
        kpath: Path = repo_dir / "pm" / "kinds" / f"{k}.md"
        if not kpath.exists():
            _write(kpath, _read(_kind_template(k)))
    if pm is not None and pm != cfg["pm"]:
        _write(repo_dir / "pm" / "config.json", _config_text(cfg, pm))
    ignored: str = ".gitignore, .gitattributes"
    if local:
        ignored = "pm/config.json" + (
            f", {_EXCL_LABEL}" if _ensure_exclude(repo_dir) else ""
        )
    else:
        ensure_gitignore(repo_dir)
        ensure_block(
            repo_dir / ".gitattributes", ".gitattributes", "gitattributes",
            GI_START, GI_END, True,
        )  # fmt: skip
    claude_code: bool = _harness() == "claude-code"  # CLAUDE.md is Claude Code's
    if claude_code:
        ensure_compact_block(repo_dir, True)
    compact: str = ", CLAUDE.md Compact Instructions block" if claude_code else ""
    print(f"created {target} (template {stamp(template)}), mode {mode}, "
          f"git policy '{GIT_POLICIES[git_policy]}', kinds {', '.join(kinds)}")
    print(f"created pm/ ({len(dirs)} dirs, {len(files)} skeleton files), "
          f"{ignored}{compact}")
    _install_hook(repo_dir)
    at: Path = repo_dir.resolve()
    if not any(os.path.lexists(d / ".git") for d in (at, *at.parents)):  # runs no git
        print(
            "no git repo: pm/ is not tracked, no worktrees, no tracing of the files a "
            "task changed; git init adds them"
        )
    return 0


def cmd_add_kind(repo_dir: Path, kind: str) -> int:
    if kind not in KINDS:
        print(f"unknown kind '{kind}'; valid: {', '.join(KINDS)}")
        return 1
    text: str | None = _read_agents(repo_dir)
    if text is None:
        return 1
    if is_legacy(text):
        print("legacy paper-playbook AGENTS.md; run sync first to migrate")
        return 1
    cfg: dict[str, object] | None = _config(repo_dir)
    if cfg is None:
        return 1
    head, app = split(text, "repo AGENTS.md")
    kinds: list[str] = active_kinds(app)
    if kind in kinds:
        print(f"kind '{kind}' already active; nothing to do")
        return 0
    if not _kind_template(kind).exists():
        print(f"template missing for kind '{kind}'")
        return 1
    if _cannot_start(repo_dir, cfg["pm"] == "local"):
        return 1
    _write(repo_dir / "AGENTS.md", head + set_kinds(app, [*kinds, kind]))
    kpath: Path = repo_dir / "pm" / "kinds" / f"{kind}.md"
    if kpath.exists():
        print(f"{kpath} exists; kept (run sync to compare with the template)")
    else:
        kpath.parent.mkdir(parents=True, exist_ok=True)
        _write(kpath, _read(_kind_template(kind)))
        print(f"created {kpath}")
    _ensure_ignore(repo_dir, cfg["pm"] == "local")
    print(f"kind '{kind}' added to AGENTS.md appendix")
    return 0


def cmd_upgrade(repo_dir: Path) -> int:
    text: str | None = _read_agents(repo_dir)
    if text is None:
        return 1
    if is_legacy(text):
        print("legacy paper-playbook AGENTS.md; run sync first to migrate")
        return 1
    cfg: dict[str, object] | None = _config(repo_dir)
    if cfg is None:
        return 1
    head, app = split(text, "repo AGENTS.md")
    now: dict[str, str] = ledger.appendix_values(app)
    if now["mode"] == "full":
        print("already full; nothing to do")
        return 0
    if now["git"] == "integrator" and cfg["pm"] != "local":  # as init and sync do
        print(f"{_INTEGRATOR_APPENDIX_REFUSAL} (both are flags of: sync {repo_dir})")
        return 1
    if _cannot_start(repo_dir, cfg["pm"] == "local"):
        return 1
    app = set_field(app, "Mode", "full")
    template: str = _read(TEMPLATE_DIR / "AGENTS.md")
    # the kit's own text of this version, unedited: it can be written anew
    ours: bool = stamp(text) == stamp(template) and not _own_lines(template, text)
    if ours:
        values: dict[str, str] = {**ledger.appendix_values(app), "pm": str(cfg["pm"])}
        head = split(render_core(template, values), "template")[0]
        _unknown_notes(app, values)
    _write(repo_dir / "AGENTS.md", head + app)
    (repo_dir / "pm" / "stages").mkdir(parents=True, exist_ok=True)
    _ensure_ignore(repo_dir, cfg["pm"] == "local")
    print("upgraded to full: Mode: full, pm/stages/ created")
    _install_hook(repo_dir)
    if not ours:
        print("the rules above the appendix are edited or of another kit version: run "
              f"sync {repo_dir} to get the full mode rules")
    return 0


def _diff(old: str, new: str, name: str) -> str:
    out: str = "\n".join(
        difflib.unified_diff(
            old.splitlines(), new.splitlines(), name, "synced", lineterm="", n=1
        )
    )
    if not out and old != new:  # splitlines drops line ends: DB-96
        return f"{name}: whitespace-only change (line endings or final newline)"
    return out.encode("utf-8", "replace").decode("utf-8")  # `_read_own`: ? prints


def cmd_sync(
    repo_dir: Path,
    write: bool,
    accept_drop: bool,
    pm: str | None = None,
    git_policy: str | None = None,
) -> int:
    """Dry-run by default; one combined report and one write decision.

    `pm` None: the mode is read from pm/config.json. `git_policy` None: the
    appendix `Git policy:` line stays."""
    if pm is not None and pm not in _PM_MODES:
        print(f"pm must be one of {_PM_MODES}")
        return 1
    if git_policy is not None and git_policy not in GIT_POLICIES:
        print(f"git must be one of {tuple(GIT_POLICIES)}")
        return 1
    cfg: dict[str, object] | None = _config(repo_dir)
    if cfg is None:
        return 1
    repo: str | None = _read_agents(repo_dir)
    if repo is None:
        return 1
    local: bool = (pm or cfg["pm"]) == "local"
    # DB-113 F2: the appendix's own policy counts too
    app_policy: str = ledger.appendix_values(repo)["git"]
    if not local and git_policy == "integrator":
        print(_INTEGRATOR_REFUSAL)
        return 1
    if not local and git_policy is None and app_policy == "integrator":
        print(_INTEGRATOR_APPENDIX_REFUSAL)
        return 1
    if pm == "local" and ledger.git_tracked(repo_dir, "pm/"):
        print(_REFUSAL)
        return 1
    if _cannot_start(repo_dir, local):
        return 1
    template: str = _read(TEMPLATE_DIR / "AGENTS.md")
    writes: dict[Path, str] = {}
    drops: list[tuple[str, str]] = []
    legacy: bool = is_legacy(repo)
    if not legacy and not re.search(rf"^{re.escape(APPENDIX)}", repo, re.M):
        print(  # DB-98 (D-202): no adoption of an unstamped file
            f"error: {repo_dir / 'AGENTS.md'} has no '{APPENDIX}' heading (and no "
            "paper-playbook stamp), so rk cannot tell the rules it owns from "
            f"yours. Add a line '{APPENDIX}' by hand above your own project "
            "rules, then run sync again. Nothing was written."
        )
        return 1
    print(f"template stamp: {stamp(template)}  repo stamp: {stamp(repo)}")

    if legacy:
        stages: str | None = next(
            (f"{d}/" for d in ("paper/stages", "stages") if (repo_dir / d).is_dir()),
            None,
        )
        waste: str | None = "WASTE/" if (repo_dir / "WASTE").is_dir() else None
        new: str = migrate_text(repo, template, stages, waste)
        paper: Path = _kind_template("paper")
        extra: str = _read(paper) if paper.exists() else ""
        agent_drops: list[str] = _own_lines(template, repo, extra=extra)
        print(f"legacy paper-playbook repo: migrating (Legacy stages: {stages}, "
              f"Legacy waste: {waste}); nothing is moved")
    else:
        new = merge(template, repo)
        agent_drops = _own_lines(template, repo)  # against every part of the template
    if git_policy is not None:
        new_head, new_app = split(new, "repo AGENTS.md")
        new = new_head + set_git(new_app, git_policy)
    values: dict[str, str] = {
        **ledger.appendix_values(new), "pm": "local" if local else "tracked"
    }
    new = merge(render_core(template, values), new)
    _unknown_notes(split(new, "repo AGENTS.md")[1], values)
    drops += [("AGENTS.md", ln) for ln in agent_drops]
    if new != repo:
        writes[repo_dir / "AGENTS.md"] = new
        print(f"\n== AGENTS.md ==\n{_diff(repo, new, 'AGENTS.md')}")

    app: str = split(new, "repo AGENTS.md")[1]
    for k in active_kinds(app):
        rel: str = f"pm/kinds/{k}.md"
        tpath: Path = _kind_template(k)
        if not tpath.exists():
            print(f"\n== {rel} == no template for kind '{k}'; skipped")
            continue
        ktpl: str = _read(tpath)
        kpath: Path = repo_dir / rel
        if not kpath.exists():
            writes[kpath] = ktpl
            print(f"\n== {rel} == new file ({len(ktpl.splitlines())} lines)")
            continue
        krepo: str = _read(kpath)
        knew: str = merge(ktpl, krepo, f"kind:{k}")
        drops += [(rel, ln) for ln in _own_lines(ktpl, krepo, f"kind:{k}")]
        if knew != krepo:
            writes[kpath] = knew
            print(f"\n== {rel} == stamps {stamp(krepo)} -> {stamp(ktpl)}")
            print(_diff(krepo, knew, rel))

    excl: Path | None = None  # git's exclude file, when it gets the local block
    cfg_path: Path = repo_dir / "pm" / "config.json"
    if pm is not None and pm != cfg["pm"]:
        writes[cfg_path] = _config_text(cfg, pm)
        print(f'\n== pm/config.json == "pm": {cfg["pm"]} -> {pm}')

    if local:
        state: tuple[Path, str, str] | None = _exclude_state(repo_dir)
        if state is None:
            print(f"\n{_NO_GIT}")
        else:
            excl_file, excl_old, excl_new = state
            if excl_new != excl_old:
                excl = excl_file
                writes[excl] = excl_new
                print(f"\n== {_EXCL_LABEL} == research-kit block added/refreshed")
        for name in (".gitignore", ".gitattributes"):  # only to find a 0.2.5 block
            f: Path = repo_dir / name
            if (GI_START in _read_own(f).splitlines()
                    and ledger.git_tracked(repo_dir, name)):
                print(f"\nnote: {name} holds a research-kit block; remove it by hand")
    else:
        gi: Path = repo_dir / ".gitignore"
        gi_old: str = _read_own(gi)
        gi_new: str = gitignore_text(gi_old)
        if gi_new != gi_old:
            writes[gi] = gi_new
            print("\n== .gitignore == research-kit block added/refreshed")

        ga: Path = repo_dir / ".gitattributes"
        ga_old: str = _read_own(ga)
        ga_new: str = compact_text(ga_old, "gitattributes", GI_START, GI_END)
        if ga_new != ga_old:
            writes[ga] = ga_new
            print(f"\n== .gitattributes == research-kit block (ledger merge=union)\n"
                  f"{_diff(ga_old, ga_new, '.gitattributes')}")
        if pm == "tracked" and cfg["pm"] == "local":  # the switch back
            old_excl: Path | None = ledger.git_exclude_file(repo_dir)
            prefix: str | None = ledger.git_prefix(repo_dir)
            if (old_excl is not None and prefix is not None
                    and _excl_start(prefix) in _read_own(old_excl).splitlines()):
                print(f"\nnote: {_EXCL_LABEL} holds a research-kit block; "
                      "remove it by hand")

    claude: Path = repo_dir / "CLAUDE.md"
    # CLAUDE.md is Claude Code's: only it gets one made. An existing one is repointed
    # under any harness, since the migration below is written once (T6 m1)
    claude_code: bool = _harness() == "claude-code"
    ptr_old: str = _read_own(claude)
    ptr_new: str = repoint_paper_readme(ptr_old) if legacy else ptr_old
    if ptr_new != ptr_old:
        print(f"\n== CLAUDE.md == pointer {LEGACY_README} -> {NEW_README}\n"
              f"{_diff(ptr_old, ptr_new, 'CLAUDE.md')}")

    compact_changed: bool = False
    compact_diff: str = ""
    if claude_code:
        compact_changed, compact_diff = ensure_compact_block(repo_dir, False)
    if compact_changed:
        print(f"\n== CLAUDE.md == Compact Instructions block\n{compact_diff}")

    dirs, files = _missing(repo_dir, values["mode"] or "light")
    for d in dirs:
        print(f"create dir {d.relative_to(repo_dir).as_posix()}/")
    for _src, dst in files:
        print(f"create {dst.relative_to(repo_dir).as_posix()}")

    hook, hook_path = _trail().hook_state(repo_dir)
    if not write and hook == "missing":
        print("commit hook: missing (--write installs it)")
    elif not write and hook == "foreign":  # nothing --write can do: no change
        print(_trail().foreign_line(hook_path))

    ptr_changed: bool = ptr_new != ptr_old
    if not (writes or dirs or files or compact_changed or ptr_changed
            or hook == "missing"):
        if write:
            _install_hook(repo_dir)
        print("up to date")
        return 0
    if drops:
        print(f"\nDROPPED: {len(drops)} line(s) only in the repo's generic text.")
        print("Old template text -> fine to drop. Repo-specific -> move to appendix.")
        for rel, ln in drops:
            print(f"  {rel} | {ln}")
    if not write:
        print("\ndry run; rerun with --write to apply")
        return 0
    if drops and not accept_drop:
        print("\nrefused: dropped lines present; resolve them or pass --accept-drop")
        return 2
    _create(dirs, files)
    if ptr_changed:
        _write(claude, ptr_new)  # every other line stays identical
        print("wrote CLAUDE.md (pointer)")
    if compact_changed:
        ensure_compact_block(repo_dir, True)
        print("wrote CLAUDE.md")
    for path, content in writes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, content)
        print("wrote", _EXCL_LABEL if path == excl
              else path.relative_to(repo_dir).as_posix())
    _install_hook(repo_dir)
    return 0


NOTES_COMMANDS: tuple[str, ...] = ("note", "inbox")  # dispatched to notes.py
# dispatched to recall.py and story.py; the names are their COMMANDS, kept as
# literals so no other command loads either file (test_rk pins the equality)
RECALL_COMMANDS: tuple[str, ...] = (
    "find", "inforce", "brief", "focus", "index", "pin", "unpin"
)
STORY_COMMANDS: tuple[str, ...] = ("story", "trace")
SESSION_COMMANDS: tuple[str, ...] = ("session-start", "pointers")  # session.py
# DB-269: `rk handoff [snapshot] --help` prints this and exits 0 (hook.py's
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


def _lookup(argv: list[str]) -> int:
    """`rk <recall or story command> ...`: the sibling module's main(argv); one
    clear line when the kit does not hold the file or the file not the command."""
    file: str = "story.py" if argv[0] in STORY_COMMANDS else "recall.py"
    if not Path(__file__).with_name(file).is_file():
        print(f"error: rk {argv[0]} needs {file}, which this kit does not have yet")
        return 1
    mod: ModuleType = _load_sibling(f"rk_{file[:-3]}", file)
    if argv[0] not in mod.COMMANDS:
        print(f"error: rk {argv[0]}: {file} of this kit does not have it yet")
        return 1
    rc: int = mod.main(argv)
    _inbox_notice(_load_sibling("rk_notes", "notes.py"), argv[1:])
    return rc


def _ledger_repo(argv: list[str]) -> Path | None:
    """The repo whose ledger a command with the words `argv` uses; None without one."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        add_help=False, allow_abbrev=False
    )
    p.add_argument("--repo", type=Path, default=None)
    try:
        repo_arg: Path | None = p.parse_known_args(argv)[0].repo
        return (
            ledger.find_repo(repo_arg, explicit=True) if repo_arg
            else ledger.find_repo(Path.cwd())
        )
    except (ledger.LedgerError, SystemExit):
        return None


def _inbox_notice(notes: ModuleType, argv: list[str]) -> None:
    """R7: one stderr line while inbox items are pending (or the store is
    broken); never on stdout, never a changed exit code; nothing without a
    ledger."""
    repo: Path | None = _ledger_repo(argv)
    if repo is None:
        return
    line: str = notes.notice(repo)
    if line:
        sys.stdout.flush()  # a merged pipe shows it after the command's output
        print(line, file=sys.stderr)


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


def _vibe_session_env() -> None:
    """In a Vibe shell (VIBE_SESSION set) without an RK_SESSION_ID: take the Vibe
    session's id from the parent-process lookup into RK_SESSION_ID, so every reader
    (ledger, hook.py's snapshot verb) works unchanged. Found nothing: drop the ids
    another tool left in the environment, so none of them is taken for this session
    (0.3.5 W3; the plan's T1 replaces the second copy of the lookup in hook.py)."""
    if not os.environ.get("VIBE_SESSION"):
        return
    if os.environ.get("RK_SESSION_ID", "").strip():
        return
    sid: str = ledger.vibe_session()
    if sid:
        os.environ["RK_SESSION_ID"] = sid
        return
    for var in ("OPENCODE_SESSION_ID", "CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID"):
        os.environ.pop(var, None)


def _drop_who(argv: list[str]) -> list[str]:
    """`argv` without `--who NAME` for a command that does not read it (DB-287:
    teammates add it to every rk command). The ledger and recall commands, trail,
    task-brief and the note and inbox writes parse it themselves. Kept, so an error
    as before: a --who before the command, one without a name, and all after `--`
    (`rk run`'s command)."""
    if not argv or argv[0].startswith("-"):
        return argv
    if argv[0] != "hook" and argv[0] in (  # for a hook ledger.py is not loaded
        *ledger.COMMANDS, *RECALL_COMMANDS, "task-brief", "trail"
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


# whose stderr the user does not read: what the hooks call (they show it on stdout,
# session.py), and another program's output or a refusal text
UNTOLD_BY: tuple[str, ...] = ("run", "brief-check", "--version")


def _tell(repo: Path | None, argv: list[str]) -> None:
    """On stderr what changed the numbers of entries, on whichever computer: once on
    each (ledger.untold). Not by an rk that a hook started (RK_HOOK_CALL)."""
    if repo is None or os.environ.get("RK_HOOK_CALL") or argv[0] in SESSION_COMMANDS:
        ledger.MENDED.clear()
        return
    said: dict[str, str] = ledger.untold(repo)
    if said:
        sys.stdout.flush()
        print("\n".join(said), file=sys.stderr)
        ledger.told(repo, said.values())


def main() -> int:
    """One rk command. A second ledger file that a cloud service left is joined first
    (D-646, ledger.join_copies). A number that two computers used for different
    entries is repaired on the way (D-642, ledger.mended). A hook does none of this: it
    has its own session id in its input and goes to hook.py at once."""
    argv: list[str] = sys.argv[1:]
    if argv[:1] == ["hook"]:
        return _load_sibling("rk_hook", "hook.py").main(_drop_who(argv)[1:])
    outer: bool = not ledger.REPAIR  # not a command that runs within another
    repo: Path | None = None
    if outer and argv and argv[0] not in UNTOLD_BY:
        repo = _ledger_repo(argv)
    ledger.REPAIR = True  # pyrefly: ignore[missing-attribute] -- loaded by path
    try:
        return _main(repo)
    finally:
        if outer:
            ledger.REPAIR = False  # pyrefly: ignore[missing-attribute] -- loaded by path
            _tell(repo, argv)


def _main(joins: Path | None) -> int:
    """The command in sys.argv; first the second ledger files of `joins` are joined."""
    _utf8_stdio()
    sys.argv = [*sys.argv[:1], *_drop_who(sys.argv[1:])]
    if sys.argv[1:] == ["--version"]:  # I1, R7: the hook compares it with plugin.json
        print(f"rk {ledger.kit_version()}")
        return 0
    _vibe_session_env()
    if joins is not None:
        ledger.MENDED.extend(ledger.join_copies(joins))
    if len(sys.argv) > 1 and sys.argv[1] in SESSION_COMMANDS:  # I4, I5: the hooks'
        return _session().main(sys.argv[1:], _inproc)
    if len(sys.argv) > 1 and sys.argv[1] == "caps":  # W6: the capability files
        return _load_sibling("rk_caps", "caps.py").main(
            sys.argv[2:], ledger.sandbox_off(Path.cwd())
        )
    if len(sys.argv) > 1 and sys.argv[1] == "task-brief":  # W8 (D-417)
        return _load_sibling("rk_taskbrief", "taskbrief.py").main(
            sys.argv[2:], repo_tier
        )
    if len(sys.argv) > 1 and sys.argv[1] == "handoff":  # W3: the PreCompact body
        if sys.argv[2:] in HANDOFF_HELP_CALLS:  # DB-269: help exits 0, as elsewhere
            print(HANDOFF_HELP)
            return 0
        return _load_sibling("rk_hook", "hook.py").snapshot_main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "guide":  # W5: the guide topics
        return _load_sibling("rk_guide", "guide.py").main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "ui":
        return _load_sibling("rk_ui", "ui.py").main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == "run":  # DB-254: one sandboxed command
        return _load_sibling("rk_sandbox", "sandbox.py").main(
            sys.argv[2:], ledger.sandbox_off
        )
    if len(sys.argv) > 1 and sys.argv[1] == "semantic":
        return _semantic().main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] in (*RECALL_COMMANDS, *STORY_COMMANDS):
        return _lookup(sys.argv[1:])
    rc: int
    if len(sys.argv) > 1 and sys.argv[1] == "trail":
        rc = _trail().main(sys.argv[2:])
        _inbox_notice(_load_sibling("rk_notes", "notes.py"), sys.argv[2:])
        return rc
    if len(sys.argv) > 1 and sys.argv[1] in (*ledger.COMMANDS, *NOTES_COMMANDS):
        notes: ModuleType = _load_sibling("rk_notes", "notes.py")
        rc = (
            notes.main(sys.argv[1:]) if sys.argv[1] in NOTES_COMMANDS
            else ledger.main(sys.argv[1:])
        )
        if sys.argv[1] != "brief-check":  # its output is the hook's refusal text
            _inbox_notice(notes, sys.argv[2:])
        return rc
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    pi: argparse.ArgumentParser = sub.add_parser("init")
    pi.add_argument("repo_dir", nargs="?", type=Path, default=Path.cwd())
    pi.add_argument("--kinds", required=True, help="comma list: " + ",".join(KINDS))
    pi.add_argument("--mode", required=True, choices=MODES)
    pi.add_argument("--git", default="user", choices=tuple(GIT_POLICIES))
    pi.add_argument("--pm", choices=_PM_MODES)
    pa: argparse.ArgumentParser = sub.add_parser("add-kind")
    pa.add_argument("repo_dir", type=Path)
    pa.add_argument("kind")
    pu: argparse.ArgumentParser = sub.add_parser("upgrade")
    pu.add_argument("repo_dir", nargs="?", type=Path, default=Path.cwd())
    ps: argparse.ArgumentParser = sub.add_parser("sync")
    ps.add_argument("repo_dir", nargs="?", type=Path, default=Path.cwd())
    ps.add_argument("--write", action="store_true")
    ps.add_argument("--accept-drop", action="store_true")
    ps.add_argument("--pm", choices=_PM_MODES)
    ps.add_argument("--git", default=None, choices=tuple(GIT_POLICIES))
    pg: argparse.ArgumentParser = sub.add_parser("global-rules")
    pg.add_argument("--claude-md", type=Path, default=Path("~/.claude/CLAUDE.md"))
    pg.add_argument("--write", action="store_true")
    for name in sorted({*ledger.COMMANDS, *NOTES_COMMANDS}):  # main() dispatches
        sub.add_parser(name, add_help=False)
    for name in (*RECALL_COMMANDS, *STORY_COMMANDS):  # main() dispatches
        sub.add_parser(name, add_help=False)
    sub.add_parser("trail", add_help=False)  # dispatched in main() to trail.py
    sub.add_parser("caps", add_help=False)  # dispatched in main() to caps.py
    sub.add_parser("handoff", add_help=False)  # dispatched in main() to hook.py
    sub.add_parser("task-brief", add_help=False)  # dispatched to taskbrief.py
    sub.add_parser("guide", add_help=False)  # dispatched in main() to guide.py
    sub.add_parser("ui", add_help=False)  # dispatched in main() to ui.py
    sub.add_parser("run", add_help=False)  # dispatched in main() to sandbox.py
    sub.add_parser("semantic", add_help=False)  # dispatched in main() to semantic.py
    sub.add_parser("hook", add_help=False)  # dispatched in main() to hook.py
    for name in SESSION_COMMANDS:  # main() dispatches them to session.py
        sub.add_parser(name, add_help=False)
    a: argparse.Namespace = p.parse_args()
    if a.cmd == "init":
        kinds: list[str] = [k.strip() for k in a.kinds.split(",") if k.strip()]
        return cmd_init(a.repo_dir, kinds, a.mode, a.git, a.pm)
    if a.cmd == "add-kind":
        return cmd_add_kind(a.repo_dir, a.kind)
    if a.cmd == "upgrade":
        return cmd_upgrade(a.repo_dir)
    if a.cmd == "global-rules":
        return cmd_global_rules(a.claude_md.expanduser(), a.write)
    return cmd_sync(a.repo_dir, a.write, a.accept_drop, a.pm, a.git)


if __name__ == "__main__":
    sys.exit(main())
