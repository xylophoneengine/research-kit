"""The guards of a tool call: shell line, patch, spawn, ledger files, briefs.

A part of the hooks: __init__.py lists all of them.

Each guard gets the hook call and its input, prints its answer (call.deny, add_context)
or nothing, and gives back the exit code, 0.
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

from research_kit.scripts import constants, hook
from research_kit.scripts.hook import guard
from research_kit.scripts.ledger import core

FILE_TOOLS: frozenset[str] = frozenset({  # opencode: edit, write
    "Edit", "Write", "MultiEdit", "edit", "write",
})
# characters of the longest line the user is asked about: of 54 recorded asks, 31 were
# one line of at most 277, the other 23 bundles of 518 to 20,040 (DB-341)
ASK_MAX: int = 500
WASTE_SH: str = r"(^|[^A-Za-z0-9_.-])waste\.sh([^A-Za-z0-9_.-]|$)"
AUTOMATION_DENY: str = (
    "An automation runs a prompt, script or shell command later, outside any check rk "
    "can make now, so rk refuses automation_create in a ledger repo. The user "
    "creates automations by hand."
)
# a shell line that runs apply_patch (codex-rs also takes applypatch and its arg0 flag
# --codex-run-as-apply-patch), e.g. a heredoc
APPLY_PATCH_RE: re.Pattern[str] = re.compile(r"\bapply[_-]?patch\b")
# a cd target bash would change before using it: a variable, a command, ~, an option
# (cd -, cd -P), a glob or brace, or no target (an operator follows: cd goes home)
_UNREAD_CD: re.Pattern[str] = re.compile(r"^[-~]|[$`*?\[{}();<>|&]|^$")
# over a whole shell line with quotes and backslashes off: a cd or pushd word, and GNU
# env's folder change (-C in a short option cluster, a --c prefix of --chdir; -S, a
# --s prefix, can carry either) in a word after an env word. `_ENV_CHDIR` is searched
# once, in the tail after the first env word: it holds every later env word's tail
# (one search per env word, as an `env\s.*` pattern does, is quadratic)
_CD_WORD: re.Pattern[str] = re.compile(r"(?<![\w.-])(cd|pushd)(?![\w.-])")
_ENV_WORD: re.Pattern[str] = re.compile(r"(?<![\w.-])env\s")
_ENV_CHDIR: re.Pattern[str] = re.compile(r"(?<=\s)(-[^-\s]*[CS]|--[cs])")
# D-451, D-456: a Codex spawn names its task (Codex allows only [a-z0-9_] in a name);
# the hook reads only task_name and target (message is encrypted)
TASK_NAME_RE: re.Pattern[str] = re.compile(r"t_([0-9]+)(_[a-z0-9_]+)?")  # fullmatch
SPAWN_FORM: str = (
    "Codex spawns name their task: task_name t_<n> or t_<n>_<name> ([a-z0-9_] only, "
    "e.g. t_357_jr1) for an open task T-<n>; write the brief first with rk "
    "task-brief T-<n> --to <name>."
)
# Claude Code (seen in the 2.1.332 binary) refuses a Write inside a subagent when the
# file's basename matches this JS regex /^(REPORT|SUMMARY|FINDINGS|ANALYSIS).*\.md$/i.
REFUSED_REPORT_NAME: re.Pattern[str] = re.compile(
    r"(REPORT|SUMMARY|FINDINGS|ANALYSIS).*\.md", re.IGNORECASE
)


# ---- a shell line -------------------------------------------------------------------


def guard_delete(call: hook.base.Call, data: dict[str, object] | None) -> int:
    """The guard of a shell call: refuses a delete, a write to a file only rk writes, a
    commit of the ledger alone and a teammate's line that is not proven; asks about lost
    work and a line it cannot read."""
    cmd: str = "" if data is None else hook.base.command(data)
    if data is None or not cmd:
        return 0
    # Codex may run apply_patch through the shell (a heredoc): its patch headers get
    # the patch guard's checks first, then the shell rules below
    if (
        hook.base.is_codex()
        and APPLY_PATCH_RE.search(cmd)
        and _patch_deny(call, data, True)
    ):
        return 0
    powershell: bool = hook.base.field(data, "tool_name") == "PowerShell"
    agent: bool = call.teammate(data)
    cwd: str = hook.base.shell_cwd(data)
    got: guard.delete.Verdict = guard.delete.verdict(call, cmd, powershell, True, cwd)
    # as the ledger guard, in its repos only
    if got.kind == "ledger" and hook.base.ledger_root(hook.base.project(data)) is None:
        got = guard.delete.verdict(call, cmd, powershell, False, cwd)
    if got.kind not in ("", "hint"):
        return _refuse(call, got, agent, cmd)
    # Subagents never run the waste helper: the lead does, so its prompt reaches the
    # user. (Naming it in a plain line whose every command only reads, judged on the
    # words bash hands over, is not running it: waste_read_only, DB-159. That reading
    # uses bash quoting, so not for PowerShell.)
    if guard.shell.hit(WASTE_SH, cmd) and (
        powershell or not guard.harmless.waste_read_only(cmd)
    ):
        if agent:
            return call.deny(
                f"{hook.constants.TO_WASTE} Never rephrase the delete to get around "
                "this."
            )
        # opencode's default rules never ask, so the lead's run gets rk's ask (the
        # user's yes); ponytail: under --auto it runs unasked (named ceiling, D-485)
        if hook.base.is_opencode():
            if _long(cmd):
                return call.deny(_too_long("It names the waste helper", cmd))
            return call.deny(_waste_ask(cmd), "ask")
    if agent:
        return 0 if powershell else _team_line(call, data, cmd, cwd)
    # D-645: said to the lead alone, who commits; Vibe shows no context before a call
    return hook.base.add_context(got.why) if got.kind == "hint" else 0


def _refuse(
    call: hook.base.Call, got: guard.delete.Verdict, agent: bool, cmd: str
) -> int:
    """Prints the refusal or the ask for a verdict on `cmd`; an `agent` is never asked:
    its prompt may never reach the user. Nor is the user about more than they can
    read."""
    if got.kind == "deny":
        return guard.delete.deny(call)
    if got.kind == "ledger":
        return call.deny(hook.base.guarded_reason(got.why))
    if got.kind == "commit":
        return call.deny(got.why)
    if got.kind == "unread" and agent:
        return call.deny(
            f"{got.why}. A teammate/subagent gets no prompt, so it is denied. Rewrite "
            "it so the guard can read it, or hand it to the lead as a plain line."
        )
    if agent:  # reset / stash lose work, no file: no TO-WASTE
        way: str = "Hand the command to the lead as a plain line."
        return call.deny(
            f"{got.why} A teammate/subagent gets no prompt: denied. "
            f"{hook.constants.TO_WASTE if got.waste else way}"
        )
    if _long(cmd):
        return call.deny(_too_long(got.why, cmd))
    if got.kind == "unread":  # an unread line may delete: it can lose work (D-485)
        # opencode and Vibe deny it (no "approve it" clause there); Codex keeps it
        tail: str = "; approve it only if it deletes nothing"
        if hook.base.is_opencode() or hook.base.is_vibe():
            tail = ""
        return call.deny(f"{got.why}{tail}.", "ask", True)
    return call.deny(got.why, "ask", got.loses)


def _long(cmd: str) -> bool:
    """Whether `cmd` is more than the user can judge at a glance."""
    line: str = cmd.strip()
    return "\n" in line or len(line) > ASK_MAX


def _too_long(why: str, cmd: str) -> str:
    """The refusal in place of an ask about a `_long` `cmd` (DB-341: such an ask waited
    47 minutes, and most were about words in a text). It names the plain way for each
    part of a bundle."""
    line: str = cmd.strip()
    lines: int = line.count("\n") + 1
    return (
        f"{why.rstrip('.')}. Nothing ran: rk does not ask the user about a call this "
        f"long ({lines} lines, {len(line)} characters). Send its parts as calls of "
        "their own. Write or change a file with your file tools, not in the shell; so "
        "too a commit message (then git commit -F <file>) and a script that only "
        "measures. Run each command, and each rk change, as one line. A command that "
        f"needs the user's yes must fit in {ASK_MAX} characters: name fewer paths at a "
        "time. Never put these steps together in a script."
    )


def _team_line(
    call: hook.base.Call, data: dict[str, object], cmd: str, cwd: str
) -> int:
    """The other rules had no opinion on a teammate's line; in a ledger repo it is
    refused unless it is proven (D-286). A proven line gets no decision either: the
    hooks never allow (D-309)."""
    repo: str | None = hook.base.ledger_root(hook.base.project(data))
    part: str = guard.team.why(cmd, repo, cwd) if repo is not None else ""
    if part and repo is not None and not _sandbox_off(repo):
        return call.deny(guard.team.refusal(part))
    return 0


def _sandbox_off(repo: str) -> bool:
    """D-692: the user switched rk's sandbox off (core.config.sandbox_off): a teammate's
    line goes to the agent tool's own permission check."""
    return core.config.sandbox_off(Path(repo))


def _waste_ask(cmd: str) -> str:
    """opencode's ask text for the lead's waste.sh run; waste.sh picks the folder
    (pm/waste or WASTE/)."""
    return (
        f"runs the waste helper ({cmd}); approve to move its paths to the repo's "
        "waste folder."
    )


# ---- a patch ------------------------------------------------------------------------


def guard_patch(call: hook.base.Call, data: dict[str, object] | None) -> int:
    """Codex apply_patch: `_patch_deny` over its text; else no output."""
    if data is not None:
        _patch_deny(call, data)
    return 0


def opencode_patch_guard(call: hook.base.Call, data: dict[str, object] | None) -> int:
    """opencode's patch tool. Its input key is not known, so the rule fails closed:
    every string of tool_input that holds a patch header goes to `_patch_deny` as one
    apply_patch text; none: no output."""
    if data is None:
        return 0
    inp: object = data.get("tool_input")
    text: str = "\n".join(
        s for s in hook.base.strings(inp) if hook.constants.PATCH_HEAD_RE.search(s)
    )
    if text:
        _patch_deny(call, {**data, "tool_input": {
            **(inp if isinstance(inp, dict) else {}), "command": text,
        }})
    return 0


def _patch_deny(
    call: hook.base.Call, data: dict[str, object], shell: bool = False
) -> bool:
    """The patch headers of `tool_input.command` (the apply_patch tool, or with
    `shell` a shell line running apply_patch under Codex): in a ledger repo a path
    only rk writes gets the ledger guard's deny (the Edit rule); a Delete File gets
    the verdict `rm <path>` gets, everywhere. True when it printed a deny."""
    cwd: str = hook.base.field(data, "cwd") or os.getcwd()
    heads: list[tuple[str, str]] = hook.constants.PATCH_HEAD_RE.findall(
        hook.base.command(data)
    )
    if hook.base.ledger_root(hook.base.project(data)) is not None:
        bases, unread = _patch_bases(data, cwd, shell)
        team: bool = bool(heads) and call.teammate(data)
        for _, path in heads:
            what: str | None = _patch_guarded(path, bases, unread, team)
            if what:
                call.deny(hook.base.guarded_reason(what))
                return True
    for kind, path in heads:
        rm: str = f"rm -- {shlex.quote(os.path.join(cwd, path))}"
        if (
            kind == "Delete File"
            and guard.delete.verdict(call, rm, False, True).kind == "deny"
        ):
            guard.delete.deny(call)
            return True
    return False


def _patch_guarded(
    path: str, bases: list[str], unread: bool, team: bool
) -> str | None:
    """guarded_file of the `path` in a patch header, read from every folder that
    `_patch_bases` names; when it cannot read one (`unread`), a relative path whose file
    name is one only rk writes counts as that file (fails closed)."""
    for base in bases:
        what: str | None = guard.effects.guarded_at(os.path.join(base, path), team)
        if what:
            return what
    if unread and not guard.shell.is_absolute(path):
        return guard.effects.guarded_name(path, team)
    return None


def _patch_bases(
    data: dict[str, object], cwd: str, shell: bool
) -> tuple[list[str], bool]:
    """(the folders a relative patch header may be read from, True when one cannot be
    read). They are stdin cwd, cwd/tool_input.workdir when it is a string, and
    for a shell line each literal cd or pushd target in the text before the patch,
    joined to each of those two and to the cd before it. A target `_UNREAD_CD`
    matches, or a text that does not split (shlex), cannot be read (fails closed); so
    can a cd the walk did not read (more `_CD_WORD` hits in the whole line than cd
    words read: one after a patch text, inside quotes) and an env -C (`_ENV_CHDIR`).
    ponytail: a directory change the words do not show (c$'d', $CD, a function) is
    not seen; the ledger rules then read the path from stdin cwd only."""
    wd: str = hook.base.field(data, "tool_input", "workdir")
    starts: list[str] = [cwd] + (
        [os.path.join(cwd, hook.base.drive(wd))] if wd else []
    )
    if not shell:
        return starts, False
    cmd: str = hook.base.command(data)
    text: str = re.split(r"^[^\S\n]*\*\*\* ", cmd, maxsplit=1, flags=re.M)[0]
    lex: shlex.shlex = shlex.shlex(text, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""  # bash reads x#; cd pm as a word, then the cd: so does this
    try:
        words: list[str] = list(lex)
    except ValueError:
        return starts, True
    targets: list[str] = [
        "".join(words[i + 1:i + 2]) for i, w in enumerate(words) if w in ("cd", "pushd")
    ]
    bases: list[str] = list(starts)
    here: str = starts[-1]
    for to in targets:
        if not _UNREAD_CD.search(to):
            here = os.path.join(here, to)
            bases += [os.path.join(s, to) for s in starts] + [here]
    plain: str = re.sub(r"[\"'\\]", "", cmd)
    env: re.Match[str] | None = _ENV_WORD.search(plain)
    unread: bool = (
        any(_UNREAD_CD.search(to) for to in targets)
        or len(_CD_WORD.findall(plain)) > len(targets)
        or (env is not None and bool(_ENV_CHDIR.search(plain[env.end() - 1:])))
    )
    return bases, unread


# ---- opencode's Code Mode -----------------------------------------------------------


def opencode_codemode_guard(
    call: hook.base.Call, data: dict[str, object] | None
) -> int:
    """Code Mode's own tools: opencode_worktree_remove gets the ask of `git
    worktree remove` (a deny, as every Code Mode ask: Call.no_prompt) in any repo;
    automation_create in a ledger repo is denied; any other tool: no output."""
    if data is None:
        return 0
    tool: str = hook.base.field(data, "tool_name")
    if tool == "opencode_worktree_remove":
        where: list[str] = hook.base.strings(data.get("tool_input"))
        return call.deny(
            guard.effects.worktree_ask(where[0] if where else "?") + ".", "ask"
        )
    # ponytail: denied in a ledger repo only; outside one an automation's later
    # prompt or command passes unchecked (a deny everywhere if that ever matters)
    if (
        hook.constants.AUTOMATION_RE.fullmatch(tool)
        and hook.base.ledger_root(hook.base.project(data)) is not None
    ):
        return call.deny(AUTOMATION_DENY)
    return 0


# ---- the files only rk writes, a question, a brief ----------------------------------


def ledger_guard(call: hook.base.Call, data: dict[str, object] | None) -> int:
    """The guard of a file tool, a question and a message to a teammate, in a ledger
    repo: refuses an edit of a file only rk writes, a question before a search, and a
    brief that does not pass."""
    if data is None:
        return 0
    tool: str = hook.base.field(data, "tool_name")
    # row 1b: stdin cwd, stdin session
    root: str = (
        hook.base.project(data)
        if hook.base.harness_name() in hook.constants.STDIN_CWD
        else os.environ.get("CLAUDE_PROJECT_DIR") or hook.base.field(data, "cwd")
    )
    found: str | None = hook.base.ledger_root(root) if tool and root else None
    if found is None:
        return 0
    if tool in FILE_TOOLS:
        return _file_guard(call, data, found)
    if tool in ("AskUserQuestion", "question"):
        return _question_stop(call, data, found)
    if tool in ("Agent", "SendMessage", "subagent"):
        return _message_guard(call, data, found, tool)
    return 0


def _file_guard(call: hook.base.Call, data: dict[str, object], root: str) -> int:
    """An edit of a file only rk writes is refused, for a teammate also of the user's
    settings; any other file gets recall's pointers."""
    path: str = hook.base.file_path(data)
    # a symlink to a guarded file or a linked folder
    what: str | None = guard.effects.guarded_at(path, root=root) if path else None
    if what is None and path:
        own: str | None = guard.effects.guarded_at(path, True, root)
        what = own if own and call.teammate(data) else None
    if what:
        return call.deny(hook.base.guarded_reason(what))
    # Vibe cannot show them, and the lookup would mark them as shown
    return 0 if hook.base.is_vibe() else _file_pointers(call, data, root)


def _file_pointers(call: hook.base.Call, data: dict[str, object], root: str) -> int:
    """PreToolUse Edit / Write / MultiEdit (opencode: edit, write) of a file in the
    repo that no deny branch took: recall's pointers as additionalContext (3.7 d);
    lead sessions only."""
    sid: str = hook.base.hook_sid(data)
    if not sid or hook.session.recall_off(root) or call.teammate(data):
        return 0
    rel: str = _repo_rel(
        root, hook.base.field(data, "cwd") or root, hook.base.file_path(data)
    )
    # the path stays relative to this checkout's root
    text: str = (
        hook.session.pointers(call, root, sid, "file", 500, rel) if rel else ""
    )
    return hook.base.add_context(text) if text else 0


def _repo_rel(root: str, base: str, path: str) -> str:
    """`path` (absolute, or relative to `base`) relative to `root` with / separators;
    '' when it lies outside `root`."""
    try:
        rel: str = os.path.relpath(
            os.path.realpath(os.path.join(base, path)), os.path.realpath(root)
        )
    except ValueError:  # Windows: another drive
        return ""
    if rel in (os.curdir, os.pardir) or rel.startswith(os.pardir + os.sep):
        return ""
    return "" if os.path.isabs(rel) else rel.replace(os.sep, "/")


def _question_stop(call: hook.base.Call, data: dict[str, object], root: str) -> int:
    """PreToolUse AskUserQuestion (D-640): refused once per turn while the session ran
    no ledger search since the user wrote (search.hook_texts.may_ask); asked again, it
    passes. Whatever cannot be known lets it pass."""
    sid: str = hook.base.hook_sid(data)
    if (
        not sid
        or not _counts_for(sid)
        or hook.session.recall_off(root)
        or call.teammate(data)
    ):
        return 0
    why: str = hook.session.pointers(call, root, sid, "ask", 600, "")
    return call.deny(why) if why else 0


def _counts_for(sid: str) -> bool:
    """A search of the agent counts for `sid`: rk in its shell takes the first variable
    of SID_CHAIN, the tool sets its own there, and none read before that one names
    another session (inherited from the shell the tool was started from). Vibe sets
    none: `_vibe_main` looks."""
    own: str = (
        "OPENCODE_SESSION_ID" if hook.base.is_opencode() else "CLAUDE_CODE_SESSION_ID"
    )
    return all(
        os.environ.get(var, "").strip() in ("", sid)
        for var in constants.SID_CHAIN[:constants.SID_CHAIN.index(own)]
    )


def _message_guard(
    call: hook.base.Call, data: dict[str, object], root: str, tool: str
) -> int:
    """A brief or message to a teammate: refused when it names a report file that Claude
    Code will not let it write, or when it is a brief (DELIVERABLE:) that rk
    brief-check does not pass."""
    text: str = hook.base.field(
        data, "tool_input", "message" if tool == "SendMessage" else "prompt"
    )
    vibe: bool = hook.base.is_vibe()
    # opencode's subagent, and Vibe: the report-name rule is advisory (no refused
    # names there)
    bases: list[str] = [hook.base.field(data, "cwd") or root, root]
    if tool != "subagent" and not vibe and (bad := _refused_report_name(text, bases)):
        return call.deny(
            f"{bad}: Claude Code refuses a subagent's Write of a file named REPORT*, "
            "SUMMARY*, FINDINGS* or ANALYSIS*.md (any case, any folder), so the "
            "agent's work would be lost. Rename the deliverable, e.g. "
            "<name>-r<round>.md or notes.md, or do not name the file at all (a "
            "brief that names one only to forbid it is refused too). Do not tell "
            "the agent to work around it via Bash."
        )
    # a cheap look first, brief-check applies the rule; only the lead hands out work
    # (DB-218)
    if "DELIVERABLE:" not in text or call.teammate(data):
        return 0
    # the env's session id wins, as before; else the one on its event (under STDIN_CWD
    # the event's: an inherited CLAUDE_CODE_SESSION_ID is another session's)
    sid: str = (
        hook.base.hook_sid(data)
        if hook.base.harness_name() in hook.constants.STDIN_CWD
        else os.environ.get("CLAUDE_CODE_SESSION_ID")
        or hook.base.field(data, "session_id")
    )
    # a subagent call with a sessionID is a follow-up (DB-242, D-499), and so is
    # every message to a worker (DB-365)
    follow: bool = tool == "SendMessage" or (
        tool == "subagent" and hook.base.field(data, "tool_input", "sessionID") != ""
    )
    return _brief_check(call, root, text, sid, follow_up=follow)


def _refused_report_name(text: str, bases: list[str]) -> str | None:
    """The first path token in `text` (split on whitespace, quotes, backticks) whose
    basename Claude Code refuses a subagent to Write and that exists under none of
    `bases` (an existing file is something to read); else None. Globs (*) and URLs
    are skipped: a rule quoting REPORT*.md names no file. Markdown emphasis around a
    token (**x**, _x_) is taken off first."""
    for tok in re.split(r"[\s'\"`]+", text):
        tok = tok.lstrip("([{<").rstrip(")]}>,.;:!?")
        while len(tok) > 1 and tok[0] == tok[-1] and tok[0] in "*_":
            tok = tok[1:-1].lstrip("([{<").rstrip(")]}>,.;:!?")
        if "*" in tok or "://" in tok:
            continue
        if not REFUSED_REPORT_NAME.fullmatch(re.split(r"[/\\]", tok)[-1]):
            continue
        path: str = os.path.expanduser(tok)
        if not any(os.path.exists(os.path.join(b, path)) for b in bases):
            return tok
    return None


# ---- a brief, checked by rk ---------------------------------------------------------


def codex_team_guard(call: hook.base.Call, data: dict[str, object] | None) -> int:
    """Codex spawn_agent (task_name), followup_task and send_message (target) from the
    lead in a ledger repo: deny unless the name is t_<n>[_<name>] and rk brief-check
    passes T-<n> (open: it is set running; send_message is a follow-up, DB-242, D-499:
    a staged or running task is not moved); a target root or /root passes, a
    canonical /root/... is judged by its last segment. A child's call (agent_id) and
    any call outside a ledger repo get no output, as the Claude Code brief guard."""
    if data is None:
        return 0
    root: str | None = hook.base.ledger_root(hook.base.project(data))
    if root is None or hook.base.field(data, "agent_id"):
        return 0
    tool: str = hook.base.field(data, "tool_name")
    key: str = hook.constants.CODEX_TEAM_TOOLS[tool]
    name: str = hook.base.field(data, "tool_input", key)
    if key == "target":
        if name in ("root", "/root"):
            return 0
        if name.startswith("/root/"):
            name = name.rsplit("/", 1)[-1]
    m: re.Match[str] | None = TASK_NAME_RE.fullmatch(name)
    if m is None:
        return call.deny(SPAWN_FORM)
    return _brief_check(
        call,
        root,
        f"DELIVERABLE: codex {tool}\nTASK: T-{int(m.group(1))}\n",
        hook.base.hook_sid(data),
        SPAWN_FORM,
        follow_up=tool == "collaborationsend_message",
    )


def _brief_check(
    call: hook.base.Call, root: str, text: str, sid: str, lead: str = "",
    follow_up: bool = False,
) -> int:
    """`rk brief-check` of the brief `text` in `root` as session `sid` (the brief
    guards of Claude Code, Codex and opencode): no output when it passes, but for
    rk's `note: ` lines, added as context; else a deny,
    starting with `lead` when given (Codex: rk's text speaks of TASK: lines it never
    sees): rk refused, rk is missing (the brief cannot be checked) or rk did not
    answer (fails closed, as with rk missing: D-284). With `follow_up`
    (`--follow-up`, D-499) a staged or running task is checked, not moved."""
    if not hook.base.rk_bin():
        why: str = (
            f"A team brief is checked by rk brief-check. {hook.constants.INSTALL}"
        )
    else:
        rc, out = call.rk(
            ["brief-check", "--who", "hook"] + (["--follow-up"] if follow_up else []),
            root, sid=sid, stdin=text.rstrip("\n") + "\n",
        )
        if call.hung:  # rk is installed, only slow: no install line (DB-174)
            why = (
                f"A team brief is checked by rk brief-check; {call.late()}, so "
                "the brief is refused; send it again once rk answers. "
                f"{hook.base.slow_rk()}"
            )
        elif rc == 0:  # T-601: rk's notes reach the lead, the brief passes
            notes: str = "\n".join(
                x for x in out.splitlines() if x.startswith("note: ")
            )
            return hook.base.add_context(notes) if notes else 0
        else:
            why = (
                out.rstrip("\n")
                or f"ledger brief check failed (rk brief-check exit {rc})"
            )[:1000]
    return call.deny(f"{lead} {why}" if lead else why)
