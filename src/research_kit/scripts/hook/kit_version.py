"""The kit version a session started with, and the notice when a newer one was
installed since.

A part of the hooks: __init__.py lists all of them.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path

from research_kit.scripts import hook, ledger

# ---- kit version seen at session start (R18, T-262) ---------------------------------

# what a session is told that began under rk 0.3.9 or older and now runs a newer one
OLD_RK: str = (
    "[research-kit] rk was updated while this session ran; it began under rk 0.3.9 or "
    "older. New since 0.3.10: rk migrate moves the ledger into weekly files below "
    "pm/ledger/, without a way back and only when the user says so. Read and write the "
    "ledger only through rk. At your next stop, tell the user to start the session "
    "anew."
)


def _kit_state(sid: str) -> Path | None:
    """<cache>/research-kit/sessions/<sid>.json (`cache_file`): {"version": the
    plugin's version at session start, "told": the version the notice named, '' for
    none, "rk": rk's version then, not in a file of rk 0.3.9 or older}; None for no
    usable id or no home. Outside every repo, JSON (no pickle); one small file per
    session, pruned after 30 days at session start (DB-180, `prune_kit_states`)."""
    return hook.base.cache_file("sessions", "", sid)


def _write_kit_state(path: Path, version: str, told: str, old_rk: bool = False) -> bool:
    """Write the state file (`write_json`). `told`: the version the notice named, ''
    for none (DB-194). `old_rk`: the session began under an rk that wrote no "rk", and
    was not told so yet (`OLD_RK`)."""
    rk: dict[str, str] = {} if old_rk else {"rk": ledger.errors.kit_version()}
    return hook.base.write_json(path, {"version": version, "told": told, **rk})


def _plugin_json(folder: str) -> Path:
    """The plugin.json of a plugin root, which names its version."""
    return Path(folder) / ".claude-plugin" / "plugin.json"


def _kit_now() -> tuple[str, Path]:
    """The kit version installed now and its plugin.json (D-313): what Claude Code has
    installed for this session (`_installed_kit`); no match, an unreadable file or
    another shape: this root's plugin.json (read in place, e.g. --plugin-dir). ('',
    path) when neither names a version."""
    try:
        found: tuple[str, Path] | None = _installed_kit()
    except (OSError, ValueError, RuntimeError):
        found = None
    return found or (hook.base.plugin_version(), _plugin_json(hook.base.plugin_root()))


def _installed_kit() -> tuple[str, Path] | None:
    """The installed kit that this session's project uses. DB-182: one entry per scope;
    the entry whose projectPath is the project or its nearest parent, else one of
    another checkout of its repo (DB-193), else the user's (or one without a scope, an
    older file)."""
    project: Path = Path(
        os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    ).resolve()
    user: tuple[str, Path] | None = None
    kits: dict[Path, tuple[str, Path]] = {}
    for e in _kit_entries():
        kit: tuple[str, Path] = str(e["version"]), _plugin_json(str(e["installPath"]))
        where: object = e.get("projectPath")
        if e.get("scope") in (None, "user"):
            user = user or kit
        elif isinstance(where, str) and where:
            kits.setdefault(Path(where).resolve(), kit)
    for d in (project, *project.parents):
        if d in kits:
            return kits[d]
    main: Path | None = _main_checkout(project)
    return next(
        (k for d, k in kits.items() if main and _main_checkout(d) == main), user
    )


def _main_checkout(d: Path) -> Path | None:
    """The main checkout of the repo that `d` is in, with a ledger or without; None
    outside git."""
    git: Path | None = ledger.project.place.git_folder(d)
    if git is None:
        return None
    return (git.parents[2] if git.parent.name == "worktrees" else git.parent).resolve()


def _kit_entries() -> Iterator[dict[str, object]]:
    """The research-kit@* entries of Claude Code's plugins/installed_plugins.json
    ($CLAUDE_CONFIG_DIR, else ~/.claude) with a version and an installPath next to this
    plugin root (a versioned cache folder, `.../<plugin>/<version>`, keeps its old
    plugin.json after an update)."""
    conf: str = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    data: object = json.loads(
        (Path(conf) / "plugins" / "installed_plugins.json").read_text(encoding="utf-8")
    )
    parent: Path = Path(hook.base.plugin_root()).resolve().parent
    plugins: object = data.get("plugins") if isinstance(data, dict) else None
    for key, entries in (plugins.items() if isinstance(plugins, dict) else ()):
        if not str(key).startswith("research-kit@") or not isinstance(entries, list):
            continue
        for e in entries:
            if not isinstance(e, dict):
                continue
            v, p = e.get("version"), e.get("installPath")
            if (
                isinstance(v, str) and v and isinstance(p, str) and p
                and Path(p).resolve().parent == parent
            ):
                yield e


def note_kit_start(sid: str, compacted: bool) -> None:
    """SessionStart (start, resume, clear, fork, `compacted`): this session now
    runs the kit of plugin.json on disk; a later prompt compares against it. The
    same version as recorded keeps what it was told (DB-183: a compact in a
    versioned-cache folder still runs the old kit, the notice is not given again);
    a compact does not end what a session is to be told of its older rk either.
    A /clear starts a new session id (DB-194): the new conversation has no record
    and is told once, as it never saw the notice. Not under Codex, opencode or Vibe:
    this reads Claude Code's plugin state."""
    if hook.base.harness_name() in hook.constants.STDIN_CWD:
        return
    path: Path | None = _kit_state(sid)
    version: str = hook.base.plugin_version()
    if path is None or not version:
        return
    state: dict[str, object] = hook.base.cached(path)
    told: object = state.get("told") if state.get("version") == version else ""
    old_rk: bool = compacted and bool(state) and "rk" not in state
    if _write_kit_state(path, version, told if isinstance(told, str) else "", old_rk):
        hook.base.prune_kit_states(path.parent)


def _older(a: str, b: str) -> bool:
    """Version `a` is older than `b`, by their numbers in order (0.2.10+hotfix2 is
    0.2.10.2)."""
    # ponytail: no semver pre-release order (0.3.0-rc1 counts as newer than 0.3.0)
    try:
        return [int(x) for x in re.findall(r"\d+", a)] < [
            int(x) for x in re.findall(r"\d+", b)
        ]
    except ValueError:  # a number too long for int() (Python 3.11+)
        return False


def kit_notice(sid: str) -> str:
    """R18: once per session and installed version (DB-194: told about 0.5.1, a later
    0.5.2 is named too), a line when the kit installed now (`_kit_now`, D-313)
    names another version than the session saw at its start; '' otherwise. A session
    with no record yet takes its own plugin root's version as its start. One that began
    under an older rk is told that first, once (`OLD_RK`). Quiet
    when nothing can be read or the state cannot be written (no notice rather than
    one per prompt), and when the installed kit is older than the start (DB-182).
    Not under Codex, opencode or Vibe: this reads Claude Code's plugin state."""
    # m15: no plugin root, no kit
    if (
        hook.base.harness_name() in hook.constants.STDIN_CWD
        or not hook.base.plugin_root()
    ):
        return ""
    path: Path | None = _kit_state(sid)
    now, src = _kit_now()
    if path is None or not now:
        return ""
    state: dict[str, object] = hook.base.cached(path)
    old: object = state.get("version")
    told: object = state.get("told")
    if not isinstance(old, str) or not old:
        old = hook.base.plugin_version() or now
        if old == now:
            _write_kit_state(path, now, "")
            return ""
    elif "rk" not in state:
        return OLD_RK if _write_kit_state(path, old, now) else ""
    # told about this version or a newer one: quiet; a later one is named (DB-194)
    elif old == now or (isinstance(told, str) and told and not _older(told, now)):
        return ""
    if _older(now, old) or not _write_kit_state(path, old, now):
        return ""
    return _new_kit_line(
        f"The kit on disk is now {now}; this session started with {old}", src
    )


def _new_kit_line(what: str, src: Path) -> str:
    """The notice for `what`. A kit read from another folder than this root (`src`, a
    versioned cache) loads only on a restart: the line says restart, not compact
    (DB-183)."""
    here: Path = _plugin_json(hook.base.plugin_root())
    how: str = (
        "compact or restart the session"
        if os.path.realpath(src) == os.path.realpath(here)
        else "restart the session"
    )
    return (
        f"[research-kit] {what}. At your next stop, tell the user to {how} so the new "
        "kit's hooks, skills and rules apply."
    )
