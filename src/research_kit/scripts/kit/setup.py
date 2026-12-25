"""rk init, rk add-kind and rk upgrade: the kit's files in a repo that lacks them.

Every command first checks all it can refuse (`Stop`), then writes: none stops
halfway.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from research_kit.scripts import harness, kit
from research_kit.scripts.ledger import core, git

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
_REFUSAL: str = (
    "pm/ has files in git; local-only needs them untracked first "
    "(git rm -r --cached pm/ is yours to run)"
)
INTEGRATOR_REFUSAL: str = (  # D-170
    "--git integrator needs a local-only pm/ (sessions share one ledger that no "
    "branch carries): add --pm local, or use --git user or orchestrator"
)
INTEGRATOR_APPENDIX_REFUSAL: str = (  # D-170, DB-113 F2: no --git given
    "this AGENTS.md has Git policy: integrator commits, which needs a local-only "
    "pm/ (sessions share one ledger that no branch carries): add --pm local, or "
    "set the policy with --git user or orchestrator"
)
_LEGACY_REFUSAL: str = "legacy paper-playbook AGENTS.md; run sync first to migrate"
PM_MODES: tuple[str, ...] = ("local", "tracked")


class Stop(Exception):
    """The command ends here, before its first write: the line it prints, and its exit
    code (0 when there is nothing to do)."""

    def __init__(self, text: str, code: int = 1) -> None:
        """`text` is printed as it is."""
        super().__init__(text)
        self.code: int = code


# ---- the files below pm/ ------------------------------------------------------------


def kind_template(kind: str) -> Path:
    """The template of a kind file; it may not exist."""
    return kit.files.TEMPLATE_DIR / "kinds" / f"{kind}.md"


def _pm_dirs(repo_dir: Path, mode: str) -> list[Path]:
    """The folders below pm/ that a repo in this mode has."""
    rels: list[str] = [*PM_DIRS, *(["stages"] if mode == "full" else [])]
    return [repo_dir / "pm" / r for r in rels]


def _pm_skeletons(repo_dir: Path) -> list[tuple[Path, Path]]:
    """(template file, repo target) for every template/pm file."""
    src: Path = kit.files.TEMPLATE_DIR / "pm"
    return [
        (p, repo_dir / "pm" / p.relative_to(src))
        for p in sorted(src.rglob("*"))
        if p.is_file()
    ]


def find_missing(
    repo_dir: Path, mode: str
) -> tuple[list[Path], list[tuple[Path, Path]]]:
    """The folders and the skeleton files that the repo does not have yet."""
    dirs: list[Path] = [d for d in _pm_dirs(repo_dir, mode) if not d.is_dir()]
    files: list[tuple[Path, Path]] = [
        (s, t) for s, t in _pm_skeletons(repo_dir) if not t.exists()
    ]
    return dirs, files


def create_missing(dirs: list[Path], files: list[tuple[Path, Path]]) -> None:
    """Makes what `find_missing` found."""
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
    for src, dst in files:
        dst.parent.mkdir(parents=True, exist_ok=True)
        kit.files.write(dst, kit.files.read(src))


def _create_kind(repo_dir: Path, kind: str) -> tuple[Path, bool]:
    """The kind file of the repo, and whether it was made now: one that is there stays
    as it is."""
    path: Path = repo_dir / "pm" / "kinds" / f"{kind}.md"
    if path.exists():
        return path, False
    path.parent.mkdir(parents=True, exist_ok=True)
    kit.files.write(path, kit.files.read(kind_template(kind)))
    return path, True


def config_text(cfg: dict[str, object], pm: str) -> str:
    """The text of pm/config.json with `pm` set, every other key kept."""
    return json.dumps({**cfg, "pm": pm}, indent=2, ensure_ascii=False) + "\n"


# ---- what the commands share --------------------------------------------------------


def read_config(repo_dir: Path) -> dict[str, object]:
    """pm/config.json through the ledger's reader; refuses a broken one."""
    try:
        return core.config.read_config(repo_dir)
    except core.model.LedgerError as e:
        raise Stop(str(e)) from None


def _cannot_read(path: Path, err: OSError) -> Stop:
    """The refusal of a file of the repo that rk needs and cannot read."""
    return Stop(
        f"error: {path} cannot be read ({err.strerror}); nothing was written; "
        "make it a file you can read, or move it away, and run this again"
    )


def read_rules(path: Path) -> str:
    """The text of a rule file of the repo; refuses one that cannot be read or is not
    UTF-8."""
    try:
        return kit.files.read(path)
    except OSError as e:
        raise _cannot_read(path, e) from None
    except UnicodeDecodeError:
        raise Stop(
            f"error: {path} is not UTF-8 text; nothing was written; save it as UTF-8 "
            "and run this again"
        ) from None


def read_agents(repo_dir: Path) -> str:
    """The repo's AGENTS.md; refuses a repo without one."""
    path: Path = repo_dir / "AGENTS.md"
    if not path.exists():
        raise Stop(f"{path} missing; run: init {repo_dir}")
    return read_rules(path)


def check_files(repo_dir: Path, local: bool) -> None:
    """Refuses when a file of the user's that rk adds a block to cannot be read."""
    files: list[Path] = [
        repo_dir / name for name in (".gitignore", ".gitattributes", "CLAUDE.md")
    ]
    exclude: Path | None = git.reading.git_exclude_file(repo_dir) if local else None
    if exclude is not None:
        files.append(exclude)
    for path in files:
        try:
            kit.files.read_own(path)
        except OSError as e:
            raise _cannot_read(path, e) from None


def check_untracked(repo_dir: Path, pm: str | None) -> None:
    """Refuses a switch to local while git still has files of pm/."""
    if pm == "local" and git.reading.git_tracked(repo_dir, "pm/"):
        raise Stop(_REFUSAL)


def in_claude_code() -> bool:
    """Whether rk runs in Claude Code (harness.py's one detection). CLAUDE.md is its
    file: for no other tool one is made."""
    return harness.detect_loadable() == "claude-code"


def install_hook(repo_dir: Path) -> None:
    """Installs git's commit hook and prints what it says."""
    for line in git.commit_hook.install_hook(repo_dir):
        print(line)


# ---- rk init ------------------------------------------------------------------------


def _check_init(
    repo_dir: Path, kinds: list[str], mode: str, git_policy: str, pm: str | None
) -> None:
    """Refuses a value rk does not know, and a folder it cannot set up."""
    bad: list[str] = [k for k in kinds if k not in kit.files.KINDS]
    if bad:
        raise Stop(
            f"unknown kind(s): {', '.join(bad)}; valid: {', '.join(kit.files.KINDS)}"
        )
    if mode not in MODES or git_policy not in kit.files.GIT_POLICIES:
        raise Stop(
            f"mode must be one of {MODES}, git one of {tuple(kit.files.GIT_POLICIES)}"
        )
    if pm is not None and pm not in PM_MODES:
        raise Stop(f"pm must be one of {PM_MODES}")
    if not repo_dir.is_dir():
        raise Stop(f"{repo_dir} is not a directory")
    target: Path = repo_dir / "AGENTS.md"
    if target.exists():
        raise Stop(f"{target} exists; use: sync {repo_dir}")
    missing: list[str] = [k for k in kinds if not kind_template(k).exists()]
    if missing:
        raise Stop(f"template missing for kind(s): {', '.join(missing)}")


def _new_agents(kinds: list[str], values: dict[str, str]) -> str:
    """The AGENTS.md of a new repo with these `core.config.core_values`."""
    head, app = kit.files.split(
        kit.files.read(kit.files.TEMPLATE_DIR / "AGENTS.md"), "template"
    )
    app = kit.files.set_field(app, "Mode", values["mode"])
    app = kit.files.set_git(app, values["git"])
    app = kit.tiers.set_tiers(app)  # W7: the template file carries no tier text
    return kit.files.render_core(head, values) + kit.files.set_kinds(app, kinds)


def _init_ignore(repo_dir: Path, local: bool) -> str:
    """Writes the blocks that go with the pm mode; the files, as the receipt names
    them."""
    if local:
        excluded: bool = kit.files.ensure_exclude(repo_dir)
        return "pm/config.json" + (f", {kit.files.EXCL_LABEL}" if excluded else "")
    kit.files.ensure_gitignore(repo_dir)
    kit.files.GITATTRIBUTES.refresh(repo_dir / ".gitattributes")
    return ".gitignore, .gitattributes"


def cmd_init(
    repo_dir: Path, kinds: list[str], mode: str, git_policy: str, pm: str | None = None
) -> int:
    """rk init: sets the kit up in a repo that has no AGENTS.md. `pm` None:
    pm/config.json decides (tracked without a file)."""
    try:
        _check_init(repo_dir, kinds, mode, git_policy, pm)
        cfg: dict[str, object] = read_config(repo_dir)
        local: bool = (pm or cfg["pm"]) == "local"  # the flag wins over the file
        if git_policy == "integrator" and not local:
            raise Stop(INTEGRATOR_REFUSAL)
        check_untracked(repo_dir, pm)
        check_files(repo_dir, local)
    except Stop as e:
        print(e)
        return e.code
    target: Path = repo_dir / "AGENTS.md"
    values: dict[str, str] = {
        "git": git_policy, "mode": mode, "pm": "local" if local else "tracked"
    }
    text: str = _new_agents(kinds, values)
    kit.files.write(target, text)
    dirs, files = find_missing(repo_dir, mode)
    create_missing(dirs, files)
    for k in kinds:
        _create_kind(repo_dir, k)
    if pm is not None and pm != cfg["pm"]:
        kit.files.write(repo_dir / "pm" / "config.json", config_text(cfg, pm))
    written: str = _init_ignore(repo_dir, local)
    if in_claude_code():
        kit.files.COMPACT.refresh(repo_dir / "CLAUDE.md")
        written += ", CLAUDE.md Compact Instructions block"
    print(f"created {target} (template {kit.files.stamp(text)}), mode {mode}, "
          f"git policy '{kit.files.GIT_POLICIES[git_policy]}', kinds "
          f"{', '.join(kinds)}")
    print(f"created pm/ ({len(dirs)} dirs, {len(files)} skeleton files), {written}")
    install_hook(repo_dir)
    at: Path = repo_dir.resolve()
    if not any(os.path.lexists(d / ".git") for d in (at, *at.parents)):  # runs no git
        print(
            "no git repo: pm/ is not tracked, no worktrees, no tracing of the files a "
            "task changed; git init adds them"
        )
    return 0


# ---- rk add-kind --------------------------------------------------------------------


def _check_add_kind(repo_dir: Path, kind: str) -> tuple[str, bool]:
    """(the AGENTS.md with the kind added, whether pm/ is local-only); refuses an
    unknown kind and one that is active already."""
    if kind not in kit.files.KINDS:
        raise Stop(f"unknown kind '{kind}'; valid: {', '.join(kit.files.KINDS)}")
    text: str = read_agents(repo_dir)
    if kit.files.is_legacy(text):
        raise Stop(_LEGACY_REFUSAL)
    local: bool = read_config(repo_dir)["pm"] == "local"
    head, app = kit.files.split(text, "repo AGENTS.md")
    kinds: list[str] = kit.files.active_kinds(app)
    if kind in kinds:
        raise Stop(f"kind '{kind}' already active; nothing to do", 0)
    if not kind_template(kind).exists():
        raise Stop(f"template missing for kind '{kind}'")
    check_files(repo_dir, local)
    return head + kit.files.set_kinds(app, [*kinds, kind]), local


def cmd_add_kind(repo_dir: Path, kind: str) -> int:
    """rk add-kind: one more kind in the appendix, and its file."""
    try:
        text, local = _check_add_kind(repo_dir, kind)
    except Stop as e:
        print(e)
        return e.code
    kit.files.write(repo_dir / "AGENTS.md", text)
    path, made = _create_kind(repo_dir, kind)
    if made:
        print(f"created {path}")
    else:
        print(f"{path} exists; kept (run sync to compare with the template)")
    kit.files.ensure_ignore(repo_dir, local)
    print(f"kind '{kind}' added to AGENTS.md appendix")
    return 0


# ---- rk upgrade ---------------------------------------------------------------------


def _check_upgrade(repo_dir: Path) -> tuple[str, str]:
    """(the AGENTS.md, the pm mode) of a repo that can be upgraded; refuses one that is
    in full mode already."""
    text: str = read_agents(repo_dir)
    if kit.files.is_legacy(text):
        raise Stop(_LEGACY_REFUSAL)
    pm: str = str(read_config(repo_dir)["pm"])
    now: dict[str, str] = core.config.appendix_values(
        kit.files.split(text, "repo AGENTS.md")[1]
    )
    if now["mode"] == "full":
        raise Stop("already full; nothing to do", 0)
    if now["git"] == "integrator" and pm != "local":  # as init and sync do
        raise Stop(
            f"{INTEGRATOR_APPENDIX_REFUSAL} (both are flags of: sync {repo_dir})"
        )
    check_files(repo_dir, pm == "local")
    return text, pm


def cmd_upgrade(repo_dir: Path) -> int:
    """rk upgrade: from light to full mode. The rules above the appendix are written
    anew only when they are the kit's own text of this version, unedited."""
    try:
        text, pm = _check_upgrade(repo_dir)
    except Stop as e:
        print(e)
        return e.code
    head, app = kit.files.split(text, "repo AGENTS.md")
    app = kit.files.set_field(app, "Mode", "full")
    template: str = kit.files.read(kit.files.TEMPLATE_DIR / "AGENTS.md")
    ours: bool = kit.files.stamp(text) == kit.files.stamp(
        template
    ) and not kit.files.own_lines(template, text)
    if ours:
        values: dict[str, str] = {**core.config.appendix_values(app), "pm": pm}
        head = kit.files.split(kit.files.render_core(template, values), "template")[0]
        kit.files.unknown_notes(app, values)
    kit.files.write(repo_dir / "AGENTS.md", head + app)
    (repo_dir / "pm" / "stages").mkdir(parents=True, exist_ok=True)
    kit.files.ensure_ignore(repo_dir, pm == "local")
    print("upgraded to full: Mode: full, pm/stages/ created")
    install_hook(repo_dir)
    if not ours:
        print("the rules above the appendix are edited or of another kit version: run "
              f"sync {repo_dir} to get the full mode rules")
    return 0
