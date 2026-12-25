#!/usr/bin/env python3
"""Replay suite for `rk hook` under Codex (W3, spec 9). Run: python3 -I
test_codex_hook.py (PASS/FAIL per test).

Feeds the recorded codex-cli 0.177.4 hook inputs (test_codex_fixtures-0.177.4.jsonl,
paths, ids neutral) and inputs of the same shapes to `python3 -I rk.py hook <event>`
with RK_HARNESS=codex; no Codex runs. Each run gets a clean environment: PATH, HOME and
the cache folders in a temp dir, RK_BIN a wrapper that runs this checkout's rk.py, and
the variables a Codex started from a Claude Code shell inherits (INHERITED)."""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any

HERE: Path = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I drops it
import test_stand_in as stand  # noqa: E402

ROOT: Path = stand.REPO
RK: Path = stand.SCRIPTS / "rk.py"
PLUGIN: Path = stand.PLUGIN
# a short name: test_sessions.py makes paths near the 260 characters of Windows
TMP: Path = Path(tempfile.mkdtemp(prefix="hooks-"))
NOLEDGER: Path = TMP / "noledger"
NOLEDGER.mkdir()
OPAQUE: str = "gAAAAABopaque"  # an encrypted message: a hook cannot read it (S7, S24)
ASK_CMD: str = "git worktree remove x"


def _neutral_id(m: re.Match[str]) -> str:
    """A recorded id made neutral ({id<n>} in the fixture): one fixed UUID per n."""
    return f"01a270a7-0000-7000-8000-{int(m[1]):012d}"


FIXTURES: dict[str, dict[str, Any]] = {
    r["name"]: r for r in map(json.loads, re.sub(
        r"\{id(\d+)\}", _neutral_id,
        (HERE / "test_codex_fixtures-0.177.4.jsonl").read_text(encoding="utf-8"),
    ).splitlines())
}
# what a Codex started from a Claude Code shell inherits (Review Focus 1)
INHERITED: dict[str, str] = {
    "CLAUDE_CODE_SESSION_ID": "claude-parent", "CLAUDE_PID": str(os.getpid()),
    "CLAUDE_PROJECT_DIR": str(NOLEDGER), "CLAUDE_PLUGIN_ROOT": str(PLUGIN),
    "PLUGIN_ROOT": str(PLUGIN),
}


def load(name: str, file: str) -> ModuleType:
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, stand.SCRIPTS / file
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


hook_mod: ModuleType = load("hook_t", "hook/main.py")
delete: ModuleType = importlib.import_module("research_kit.scripts.hook.guard.delete")
files: ModuleType = importlib.import_module("research_kit.scripts.hook.guard.calls")
hook_base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
hook_compact: ModuleType = importlib.import_module("research_kit.scripts.hook.compact")
team: ModuleType = importlib.import_module("research_kit.scripts.hook.guard.team")
hook_const: ModuleType = importlib.import_module("research_kit.scripts.hook.constants")
BASH: str = stand.BASH


def wrapper(name: str, body: str) -> Path:
    """An executable `rk` stand-in in its own temp folder."""
    p: Path = TMP / name / "rk"
    p.parent.mkdir()
    return stand.stand_in(p, "#!/bin/sh\n" + body)


REAL: str = f'exec "{sys.executable}" -I "{RK}" "$@"\n'
RK_BIN: Path = wrapper("real", REAL)
# rk pointers prints a marker (the prompt hook found the ledger); any other verb: rk.py
STUB_BODY: str = '[ "$1" = pointers ] && { echo "STUB pointers"; exit 0; }\n' + REAL
STUB: Path = wrapper("stub", STUB_BODY)


def base_env(**extra: str) -> dict[str, str]:
    return stand.bare_env(**{
        "HOME": str(TMP / "home"),
        "XDG_CACHE_HOME": str(TMP / "c"), "RK_INDEX_DIR": str(TMP / "i"),
        "RK_BIN": str(RK_BIN), **extra,
    })


def hook(
    event: str, stdin: dict[str, Any], harness: str = "codex", **extra: str
) -> str:
    """stdout of `rk hook <event>` run in stdin["cwd"]; asserts exit 0."""
    p: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(RK), "hook", event], cwd=str(stdin["cwd"]),
        input=json.dumps(stdin), env=base_env(RK_HARNESS=harness, **{
            **INHERITED, **extra,
        }), capture_output=True, text=True, timeout=120, check=False,
    )
    assert p.returncode == 0, (event, p.returncode, p.stderr)
    return p.stdout


def run_rk(
    args: list[str], cwd: Path, **extra: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(RK), *args], cwd=cwd, env=base_env(**extra),
        capture_output=True, text=True, timeout=120, check=False,
    )


def event(
    n: int, id_: str, typ: str, title: str, status: str = "open", stage: str = "",
) -> str:
    row: dict[str, Any] = {
        "ts": f"2026-01-05T09:{n:02d}:00+00:00", "who": "lead", "ev": "add",
        "id": id_, "f": {
            "type": typ, "title": title, "status": status, "owner": "lead",
            "stage": stage, "note": "", "desc": f"{title}, for a human",
            "links": [], "refs": [],
        },
    }
    return json.dumps(row)


_REPOS: list[Path] = []


def ledger_repo() -> Path:
    """A temp git repo whose pm/ledger.jsonl holds stage S-1 and task T-1 (open)."""
    r: Path = TMP / f"repo{len(_REPOS)}"
    _REPOS.append(r)
    (r / "pm" / "stages" / "01-software-demo").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(r)], check=True, capture_output=True)
    rows: list[str] = [
        event(0, "S-1", "stage", "01-software-demo"),
        event(1, "T-1", "task", "build the demo", "open", "S-1"),
    ]
    (r / "pm" / "ledger.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return r


def last_event(r: Path) -> dict[str, Any]:
    lines: list[str] = (r / "pm" / "ledger.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()
    return json.loads(lines[-1])


def compact_dir(r: Path) -> Path:
    return hook_compact._compact_dir(str(r))


def rec(name: str, cwd: Path) -> dict[str, Any]:
    """The recorded input `name` with its placeholders filled in."""
    d: dict[str, Any] = copy.deepcopy(FIXTURES[name]["stdin"])
    d["cwd"] = str(cwd)
    if "transcript_path" in d:
        d["transcript_path"] = str(TMP / "transcript.jsonl")
    return d


def _tool(
    base: str, r: Path, tool: str, tool_input: dict[str, Any], agent_id: str = ""
) -> dict[str, Any]:
    """The recorded input `base` with another tool call; with `agent_id`, a child's."""
    d: dict[str, Any] = rec(base, r)
    d["tool_name"] = tool
    d["tool_input"] = tool_input
    if agent_id:
        d.update(agent_id=agent_id, agent_type="default")
    return d


def spawn(r: Path, name: str, agent_id: str = "") -> dict[str, Any]:
    return _tool("spawn", r, "collaborationspawn_agent",
                 {"task_name": name, "message": OPAQUE}, agent_id)


def followup(r: Path, target: str) -> dict[str, Any]:
    return _tool("spawn", r, "collaborationfollowup_task",
                 {"target": target, "message": OPAQUE})


def send_message(r: Path, target: str) -> dict[str, Any]:
    return _tool("spawn", r, "collaborationsend_message",
                 {"target": target, "message": OPAQUE})


def patch(r: Path, *lines: str) -> dict[str, Any]:
    text: str = "\n".join(["*** Begin Patch", *lines, "*** End Patch"])
    return _tool("patch-add", r, "apply_patch", {"command": text})


def bash(r: Path, cmd: str, agent_id: str = "") -> dict[str, Any]:
    return _tool("bash-echo", r, "Bash", {"command": cmd}, agent_id)


def decision(out: str) -> str:
    """"none" for no output, else the permissionDecision."""
    if not out.strip():
        return "none"
    return str(json.loads(out)["hookSpecificOutput"]["permissionDecision"])


def reason(out: str) -> str:
    return str(json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"])


def kit_copy(at: Path, version: str) -> Path:
    """The plugin's two manifests at `version` under `at` (what the version line and
    the kit notice read of a plugin root)."""
    for d in (".claude-plugin", ".codex-plugin"):
        m: dict[str, Any] = json.loads(
            (PLUGIN / d / "plugin.json").read_text(encoding="utf-8")
        )
        m["version"] = version
        (at / d).mkdir(parents=True)
        (at / d / "plugin.json").write_text(json.dumps(m), encoding="utf-8")
    return at


# ---- tests ---------------------------------------------------------------------


def test_replay_recorded_inputs() -> None:
    r: Path = ledger_repo()
    for name, want in (
        ("bash-echo", ""), ("bash-rm", "deny"), ("patch-add", ""),
        ("patch-delete", "deny"),
        ("spawn", "deny"),  # t_999_jr1: no T-999
        ("spawn-label", "deny"),  # T-999: not the form
        ("wait", ""),
        ("child-bash", ""),  # pwd: read-only
    ):
        out: str = hook("pre-tool", rec(name, r))
        assert (decision(out) == want) if want else out == "", (name, out)


def test_codex_variants() -> None:  # shapes of the recorded inputs, other values
    assert hook_base.CODEX_ASK == (
        "Codex cannot ask: the user runs this line in their own terminal."
    )
    r: Path = ledger_repo()
    assert hook("pre-tool", spawn(r, "t_1_jr1")) == ""
    assert last_event(r)["f"]["status"] == "running"
    assert last_event(r)["sid"] == rec("spawn", r)["session_id"]  # not claude-parent
    assert decision(hook("pre-tool", followup(r, "helper"))) == "deny"
    assert hook("pre-tool", followup(r, "/root/t_1_jr1")) == ""
    for t in ("/root", "root"):
        assert hook("pre-tool", send_message(r, t)) == "", t
    out: str = hook(
        "pre-tool", patch(r, "*** Update File: pm/ledger.jsonl", "@@", "-x", "+y")
    )
    assert reason(out).startswith("pm/ledger.jsonl and pm/STATUS.md are written only")
    out = hook("pre-tool", bash(r, ASK_CMD))
    assert decision(out) == "deny" and reason(out).endswith(hook_base.CODEX_ASK), out
    assert decision(hook("pre-tool", bash(r, ASK_CMD), harness="claude-code")) == "ask"
    out = hook("pre-tool", bash(r, "touch notes.txt", agent_id="a1"))
    assert reason(out) == team.refusal(
        "`touch notes.txt` (a write outside the temp folder)"
    ), out
    # scope: each is denied without its skip (T-999: not the form; t_999: no task)
    assert hook("pre-tool", spawn(NOLEDGER, "T-999")) == ""
    assert hook("pre-tool", spawn(r, "t_999_jr1", agent_id="a1")) == ""
    helper: str = shlex.quote(hook_base.shipped("waste.sh"))
    waste: str = f'bash {helper} lead "old" notes.txt'
    assert hook("pre-tool", bash(r, waste)) == ""
    why: str = reason(hook("pre-tool", rec("bash-rm", r)))
    assert "ask the user first (numbered options), then run it" in why
    assert "with apply_patch instead of a heredoc" in why and "Write tool" not in why
    assert "with the Write tool instead of a heredoc" in reason(  # G3, G4
        hook("pre-tool", rec("bash-rm", r), harness="claude-code")
    )


def test_patch_edge_inputs() -> None:  # Review Focus 3
    r: Path = ledger_repo()
    out_tmp: Path = TMP / "scratch"  # a temp path outside the repo
    (r / "lnk").symlink_to("pm")  # only its realpath names a guarded file
    cases: list[tuple[list[str], str, str]] = [  # (patch lines, decision, rm twin)
        (["*** Add File: a.txt", "+x", "*** Delete File: b.txt"], "deny", "b.txt"),
        ([f"*** Delete File: {r}/b.txt"], "deny", f"{r}/b.txt"),
        # F1: rm of a temp path is denied too (no temp exemption), so is its patch
        ([f"*** Delete File: {out_tmp}/s.txt"], "deny", f"{out_tmp}/s.txt"),
        (["*** Update File: a.txt", "*** Move to: pm/STATUS.md", "@@", "-x", "+y"],
         "deny", ""),
        (["*** Add File: a.md", "+*** Delete File: x"], "none", ""),
        (["*** Add File: dir with space/a.txt", "+x"], "none", ""),
        # codex-rs reads a header line trimmed: padding is still a header
        (["  *** Delete File: b.txt"], "deny", ""),
        (["\t*** Update File: pm/ledger.jsonl", "@@", "-x", "+y"], "deny", ""),
        ([" *** Delete File: b.txt"], "deny", ""),
        (["*** Update File: lnk/ledger.jsonl", "@@", "-x", "+y"], "deny", ""),
    ]
    for lines, want, twin in cases:
        assert decision(hook("pre-tool", patch(r, *lines))) == want, lines
        if twin:  # parity with Claude Code's rm of the same path
            assert decision(hook(
                "pre-tool", bash(r, f"rm {shlex.quote(twin)}"), harness="claude-code"
            )) == want, twin
    # CRLF: the \r stays out of the path (the ledger row fails if it reaches it)
    for head in ("*** Delete File: b.txt", "*** Update File: pm/ledger.jsonl"):
        crlf: dict[str, Any] = patch(r, head, "@@", "-x", "+y")
        text: str = crlf["tool_input"]["command"]
        crlf["tool_input"]["command"] = text.replace("\n", "\r\n")
        assert decision(hook("pre-tool", crlf)) == "deny", head
    # apply_patch run through the shell: the patch checks too, under Codex only
    heredoc: str = "apply_patch <<'EOF'\n*** Begin Patch\n{}\n*** End Patch\nEOF"
    gone: dict[str, Any] = bash(r, heredoc.format("*** Delete File: b.txt"))
    assert decision(hook("pre-tool", gone)) == "deny"
    assert hook("pre-tool", gone, harness="claude-code") == ""  # unchanged there
    assert hook("pre-tool", bash(r, heredoc.format("*** Add File: a.txt\n+x"))) == ""
    ledger: str = heredoc.format("*** Update File: pm/ledger.jsonl\n@@\n-x\n+y")
    assert decision(hook("pre-tool", bash(r, ledger))) == "deny"
    # (a): a cd before the shell-run apply_patch moves the base (literal targets
    # resolved, any other fails closed on the file name); tool_input.workdir too (I1)
    up: str = heredoc.format("*** Update File: ledger.jsonl\n@@\n-x\n+y")
    out: str = hook("pre-tool", bash(r, "cd pm && " + up))
    assert reason(out).startswith("pm/ledger.jsonl and pm/STATUS.md"), out
    assert hook("pre-tool", bash(r, "cd pm && " + up), harness="claude-code") == ""
    record: str = heredoc.format("*** Update File: LEDGER.md\n@@\n-x\n+y")
    status: str = heredoc.format("*** Update File: STATUS.md\n@@\n-x\n+y")
    for cmd, want in (
        ("cd pm; " + up, "deny"),
        ("pushd pm && " + up, "deny"),
        ("cd ./pm/stages/01-software-demo && " + record, "deny"),
        (f"cd {r.as_posix()}/pm && " + status, "deny"),
        ('cd "$HOME/x" && ' + up, "deny"),  # not literal: fails closed
        ("cd src && " + up, "none"),  # src/ledger.jsonl is no guarded file
        ("cd pm && " + heredoc.format("*** Add File: notes.md\n+x"), "none"),
        # a cd anywhere in the line counts: after an earlier patch, after a heredoc
        # that holds a *** line; GNU env -C / --chdir changes the folder too
        (heredoc.format("*** Add File: notes.md\n+x") + "\ncd pm && " + up, "deny"),
        ("true <<'X'\n*** x\nX\ncd pm && " + up, "deny"),
        ("env -C pm " + up, "deny"),
        ("env --chdir=pm " + up, "deny"),
        ("env --chdir pm " + up, "deny"),
        ("env -i " + up, "none"),
    ):
        assert decision(hook("pre-tool", bash(r, cmd))) == want, cmd
    inside: dict[str, Any] = patch(r / "pm", "*** Update File: ledger.jsonl", "@@")
    assert decision(hook("pre-tool", inside)) == "deny"  # the tool form joins cwd
    workdir: dict[str, Any] = bash(r, up)
    workdir["tool_input"]["workdir"] = "pm"
    assert decision(hook("pre-tool", workdir)) == "deny"
    # #12: codex-rs's arg0 flag runs apply_patch too
    body: str = "*** Begin Patch\n*** Delete File: b.txt\n*** End Patch"
    flag: str = f"codex --codex-run-as-apply-patch {shlex.quote(body)}"
    assert decision(hook("pre-tool", bash(r, flag))) == "deny"
    # M1: a list-shaped command (an exec form) is judged, not passed
    for argv in (["rm", "-rf", "x"], ["bash", "-lc", "rm -rf x"]):
        listed: dict[str, Any] = bash(r, "")
        listed["tool_input"]["command"] = argv
        assert decision(hook("pre-tool", listed)) == "deny", argv


def test_shell_write_target_follows_cd_and_workdir() -> None:  # DB-244
    """A relative write target is read in the folder the shell writes it in: after a
    plain cd and in tool_input.workdir, on Codex and Claude Code alike; where a cd
    cannot be read, a file name only rk writes fails closed."""
    r: Path = ledger_repo()
    (r / "docs").mkdir()
    for cmd, want in (
        ("cd pm && echo x >> ledger.jsonl", "deny"),
        ("cd pm; printf x | tee -a STATUS.md", "deny"),
        ("cd pm/stages/01-software-demo && echo x > LEDGER.md", "deny"),
        ('cd "$HOME/x" && echo x >> ledger.jsonl', "deny"),  # not literal
        ("bash -c 'cd pm && echo x >> ledger.jsonl'", "deny"),
        ("cd docs && echo x > STATUS.md", "none"),  # docs/STATUS.md is no ledger file
        ("cd pm && cd .. && echo x >> ledger.jsonl", "none"),
        ("cd pm && echo x > notes.md", "none"),
        # crit1 M1 (D-543): the name rule needs a change of folder on the line
        ("bash -c 'printf x > status.md'", "none"),
        ("mkdir -p out && cd out && echo x > STATUS.md", "none"),
        ("cd ~/notes && echo x >> STATUS.md", "none"),
        ("mkdir -p out && cd out; echo x > STATUS.md", "deny"),
    ):
        for harness in ("codex", "claude-code"):  # Claude Code's project: its env
            got: str = decision(hook("pre-tool", bash(r, cmd), harness=harness,
                                     CLAUDE_PROJECT_DIR=str(r)))
            assert got == want, (harness, cmd, got)
    out: str = hook("pre-tool", bash(r, "cd pm && echo x >> ledger.jsonl"))
    assert reason(out).startswith("pm/ledger.jsonl and pm/STATUS.md"), out
    workdir: dict[str, Any] = bash(r, "echo x > ledger.jsonl")
    workdir["tool_input"]["workdir"] = "pm"
    assert decision(hook("pre-tool", workdir)) == "deny"
    workdir["tool_input"]["workdir"] = "docs"
    assert decision(hook("pre-tool", workdir)) == "none"


def test_guard_looks_each_program_up_once() -> None:
    asked: list[str] = []
    real: Callable[..., str | None] = shutil.which

    def which(cmd: str, *a: object, **k: object) -> str | None:
        asked.append(cmd)
        return real(cmd, *a, **k)

    shutil.which = which
    try:
        line: str = "cat > n.md <<'EOF'\nrm f\nEOF\n" + "date; rk list; " * 50
        assert delete.verdict(
            delete.hook.base.Call(), line, False, True, str(TMP)
        )[:2] == ("", "")
    finally:
        shutil.which = real
    assert sorted(asked) == ["cat", "date", "rk"], asked


def test_spawn_names_outside_the_form_are_denied_with_the_form() -> None:  # RF 4
    r: Path = ledger_repo()
    for name in ("T-1", "t-1-jr1", "t_1_JR1", "t_1_", "jr1", ""):
        out: str = hook("pre-tool", spawn(r, name))
        assert decision(out) == "deny", name
        assert "t_<n>_<name>" in reason(out) and "rk task-brief" in reason(out), name
    assert hook("pre-tool", spawn(r, "t_1")) == ""
    # rk's refusal speaks of TASK: lines: on Codex the form comes first
    why: str = reason(hook("pre-tool", spawn(r, "t_999_jr1")))
    assert why.startswith(files.SPAWN_FORM) and "T-999 unknown" in why, why


def test_start_and_compaction_under_codex() -> None:
    r: Path = ledger_repo()
    start: dict[str, Any] = rec("start", r)
    out: str = hook("start", start)
    assert "verbs (codex): ASK=numbered-options SPAWN=spawn_agent" in out, out
    cdir: Path = compact_dir(r)
    before: set[Path] = set(cdir.glob("auto-*.md")) if cdir.exists() else set()
    assert hook("pre-compact", {**start, "hook_event_name": "PreCompact"}) == ""
    assert len(set(cdir.glob("auto-*.md")) - before) == 1
    nofile: str = hook("post-compact", {**start, "source": "compact"})
    assert "no handoff file" in nofile and "Skill tool" not in nofile, nofile
    # F2: this session's handoff file, so the Resume line prints
    tok: str = run_rk(["token"], r, RK_SESSION_ID=start["session_id"]).stdout.strip()
    assert tok, "rk token printed nothing"
    (cdir / f"handoff-{time.strftime('%Y-%m-%d')}-{tok}.md").write_text(
        "# handoff\n", encoding="utf-8"
    )
    post: str = hook("post-compact", {**start, "source": "compact"})
    assert "rk guide compaction" in post and "Skill tool" not in post, post
    assert "Instructions for this summary" not in post
    assert "This compact was automatic" not in post, post
    time.sleep(1)  # the state file's name counts seconds
    hook("pre-compact", {**start, "hook_event_name": "PreCompact", "trigger": "auto"})
    post = hook("post-compact", {**start, "source": "compact"})
    assert "This compact was automatic" in post, post
    said: str = hook("prompt", {**rec("prompt", r), "prompt": "get ready for compact"})
    assert "rk guide compaction" in said and "Skill tool" not in said, said


def _not_json_start(out: str) -> bool:
    """Codex reads stdout starting with `[` or `{` as JSON: plain text must not."""
    if out.lstrip()[:1] not in ("[", "{"):
        return True
    try:
        json.loads(out)
    except ValueError:
        return False
    return True


def test_codex_text_never_starts_with_a_bracket() -> None:  # T8 live run
    r: Path = ledger_repo()
    start: dict[str, Any] = rec("start", r)
    post_in: dict[str, Any] = {**start, "source": "compact"}
    prompt_in: dict[str, Any] = {
        **rec("prompt", r), "prompt": "get ready for a compact",
    }
    rows: list[tuple[str, str]] = [("post-compact, no handoff file", hook(
        "post-compact", post_in
    ))]
    tok: str = run_rk(["token"], r, RK_SESSION_ID=start["session_id"]).stdout.strip()
    compact_dir(r).mkdir(parents=True, exist_ok=True)
    (compact_dir(r) / f"handoff-{time.strftime('%Y-%m-%d')}-{tok}.md").write_text(
        "# handoff\n", encoding="utf-8"
    )
    rows += [
        ("post-compact, handoff file", hook("post-compact", post_in)),
        ("prompt, compact", hook("prompt", prompt_in)),
    ]
    for name, out in rows:
        assert _not_json_start(out), (name, out)
        assert "[surviving-compaction] " in out, (name, out)
    assert rows[1][1].startswith("# [surviving-compaction] Context was just compacted")
    # control: Claude Code output is unchanged
    cc: str = hook("post-compact", post_in, harness="claude-code")
    assert cc.startswith("[surviving-compaction] Context was just compacted"), cc


def test_inherited_claude_env_changes_nothing() -> None:  # Review Focus 1
    r: Path = ledger_repo()
    for extra in ({}, {"CLAUDE_CODE_SESSION_ID": "", "CLAUDE_PROJECT_DIR": "",
                       "CLAUDE_PID": "", "CLAUDE_PLUGIN_ROOT": ""}):
        assert decision(hook("pre-tool", rec("bash-rm", r), **extra)) == "deny"
        out: str = hook("pre-tool", bash(r, "echo x > pm/ledger.jsonl"), **extra)
        assert reason(out).startswith("pm/ledger.jsonl and pm/STATUS.md"), extra
        assert decision(hook("pre-tool", patch(
            r, "*** Update File: pm/ledger.jsonl", "@@", "-x", "+y"
        ), **extra)) == "deny", extra
        assert decision(hook("pre-tool", spawn(r, "t_999_jr1"), **extra)) == "deny"


def test_project_is_the_codex_cwd_for_prompt_and_snapshot() -> None:  # F5
    r: Path = ledger_repo()
    # the inherited CLAUDE_PROJECT_DIR has no ledger: pointers run only from stdin cwd
    assert "STUB pointers" in hook("prompt", rec("prompt", r), RK_BIN=str(STUB))
    # rk handoff snapshot from a Codex tool shell (CODEX_THREAD_ID, no RK_HARNESS)
    p: subprocess.CompletedProcess[str] = run_rk(
        ["handoff", "snapshot"], r, CODEX_THREAD_ID="codex-thread",
        CLAUDE_PROJECT_DIR=str(NOLEDGER),
    )
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert Path(p.stdout.strip()).parent.resolve() == compact_dir(r).resolve()
    # control: outside Codex CLAUDE_PROJECT_DIR still names the project
    p = run_rk(["handoff", "snapshot"], r, CLAUDE_PROJECT_DIR=str(NOLEDGER))
    assert p.returncode == 1 and "no ledger here" in p.stderr, (p.stdout, p.stderr)


def test_version_line_and_kit_notice_under_codex() -> None:  # Review Focus 2
    r: Path = ledger_repo()
    kits: Path = TMP / "kits"
    old: Path = kit_copy(kits / "0.0.1", "0.0.1")
    other: Path = kit_copy(kits / "0.0.2", "0.0.2")
    home: Path = TMP / "home-kit"
    env: dict[str, str] = {"HOME": str(home), "XDG_CACHE_HOME": str(TMP / "c-kit")}
    # F6: CLAUDE_PLUGIN_ROOT names another copy; PLUGIN_ROOT wins under Codex
    out: str = hook("start", rec("start", r), PLUGIN_ROOT=str(old),
                    CLAUDE_PLUGIN_ROOT=str(other), **env)
    assert "the plugin is 0.0.1 but rk is" in out and "/plugin" not in out, out
    # no Claude Code kit state (`seen/`, the session record markers, is every tool's)
    assert not (TMP / "c-kit" / "research-kit" / "sessions").exists()
    assert (TMP / "c-kit" / "research-kit" / "seen").is_dir()  # DB-265
    conf: Path = home / ".claude" / "plugins" / "installed_plugins.json"
    conf.parent.mkdir(parents=True)
    conf.write_text(json.dumps({"version": 2, "plugins": {"research-kit@rk": [{
        "scope": "user", "installPath": str(kits / "9.9.9"), "version": "9.9.9",
    }]}}), encoding="utf-8")
    env.update(PLUGIN_ROOT=str(old), CLAUDE_PLUGIN_ROOT=str(old))
    assert "9.9.9" not in hook("prompt", rec("prompt", r), **env)
    # control: the same state under Claude Code names the installed 9.9.9
    out = hook("prompt", rec("prompt", r), harness="claude-code", **env)
    assert "9.9.9" in out, out


def test_send_message_checks_without_starting() -> None:  # DB-242, I5, D-499
    r: Path = ledger_repo()  # T-1 open
    with (r / "pm" / "ledger.jsonl").open("a", encoding="utf-8") as f:
        f.write(event(2, "T-2", "task", "staged work", "staged", "S-1") + "\n")
    before: bytes = (r / "pm" / "ledger.jsonl").read_bytes()
    out: str = hook("pre-tool", send_message(r, "/root/t_2_jr1"))
    assert "permissionDecision" not in out and "note: T-2 was staged" in out, out
    assert (r / "pm" / "ledger.jsonl").read_bytes() == before  # checked, not started
    out = hook("pre-tool", send_message(r, "/root/t_999_jr1"))
    assert decision(out) == "deny" and "T-999 unknown" in reason(out), out
    assert hook("pre-tool", send_message(r, "/root/t_1_jr1")) == ""  # an open task
    ev: dict[str, Any] = last_event(r)
    assert (ev["id"], ev["f"]["status"]) == ("T-1", "running"), ev  # starts as usual
    out = hook("pre-tool", followup(r, "/root/t_2_jr1"))  # starts, and says so
    assert "permissionDecision" not in out and "note: T-2 was staged" in out, out
    ev = last_event(r)
    assert (ev["id"], ev["f"]["status"]) == ("T-2", "running"), ev


def changed_repo() -> Path:
    """A temp git repo with no ledger: a.txt and docs/d.txt changed, b.txt clean, a
    branch topic."""
    r: Path = Path(tempfile.mkdtemp(prefix="changed-", dir=TMP))
    (r / "docs").mkdir()
    for f in ("a.txt", "b.txt", "docs/d.txt"):
        (r / f).write_text("one\n", encoding="utf-8")
    for args in (
        ["init", "-q"], ["add", "."],
        ["-c", "user.name=pat", "-c", "user.email=pat@example.invalid",
         "commit", "-qm", "one"],
        ["branch", "topic"],
    ):
        subprocess.run(["git", "-C", str(r), *args], check=True, capture_output=True)
    for f in ("a.txt", "docs/d.txt"):
        (r / f).write_text("mine\n", encoding="utf-8")
    return r


def test_git_rule_refused_under_codex() -> None:  # DB-260, K3
    r: Path = changed_repo()
    why: str = ("overwrites the uncommitted changes in a.txt for good; keeps the "
                "commits. " + hook_base.CODEX_ASK)
    out: str = hook("pre-tool", bash(r, "git checkout -- a.txt"))
    assert (decision(out), reason(out)) == ("deny", why), out
    for wd in (str(r), "../" + r.name):  # tool_input.workdir is the line's folder
        there: dict[str, Any] = bash(NOLEDGER, "git checkout a.txt")
        assert hook("pre-tool", there) == ""  # no a.txt in stdin cwd
        there["tool_input"]["workdir"] = wd
        out = hook("pre-tool", there)
        assert (decision(out), reason(out)) == ("deny", why), (wd, out)


def test_launcher_without_rk_refuses_a_patch() -> None:  # D-537
    """Codex's launcher call with no rk anywhere: any apply_patch is denied with the
    install line, a plain read passes."""
    r: Path = ledger_repo()
    none: dict[str, str] = {"RK_BIN": "", "HOME": str(TMP / "nohome")}
    for d, want in (
        (patch(r, "*** Add File: a.txt", "+x"), "deny"),
        (bash(r, "git log -3"), "none"),
    ):
        p: subprocess.CompletedProcess[str] = subprocess.run(
            [BASH, str(PLUGIN / "hooks" / "rk-hook.sh"), "pre-tool"], cwd=str(r),
            input=json.dumps(d), env=base_env(RK_HARNESS="codex", **none),
            capture_output=True, text=True, timeout=60, check=False,
        )
        assert p.returncode == 0 and decision(p.stdout) == want, (d, p.stdout)
        if want == "deny":
            # D-555: the install line, then the way to turn the plugin off, then rk's tail
            why: str = reason(p.stdout)
            head, _, tail = hook_const.INSTALL.partition(" Until then")
            assert head in why and why.endswith(" Until then" + tail), p.stdout
            assert 'turn research-kit off: run "codex plugin remove research-kit@research-kit"' in why


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=3, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


def run_suite(suite: Callable[[], int]) -> int:
    """suite()'s exit code. A green run removes TMP, the one folder it made; any other
    keeps it and prints its path (DB-297). The suites that load this one use it too."""
    rc: int = 1
    try:
        rc = suite()
    finally:
        if rc:
            print(f"test folder kept: {TMP}")
        else:
            # Windows does not delete git's read-only object files
            shutil.rmtree(TMP, ignore_errors=stand.WINDOWS)
    return rc


if __name__ == "__main__":
    sys.exit(run_suite(main))
