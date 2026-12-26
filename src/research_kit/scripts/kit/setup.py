"""rk init, rk add-kind and rk upgrade, and the one way in which they and rk sync write.

A command checks all it can refuse (`check`, `Stop`), makes the AGENTS.md it wants,
lists what differs from it (`plan`), then writes that list (`apply`).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import harness, kit, ledger
from research_kit.scripts.ledger import git, persistence, project
from research_kit.scripts.ledger.persistence import jsonl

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
    "pm/ (sessions share one ledger that no branch carries): run sync with --pm "
    "local, or with --git user or orchestrator"
)
_PLAYBOOK_STAMP_RE: re.Pattern[str] = re.compile(r"<!-- paper-playbook: \S+ -->")
PM_MODES: tuple[str, ...] = ("local", "tracked")


class Stop(Exception):
    """The command ends here, before its first write: the line it prints, and its exit
    code (0 when there is nothing to do)."""

    def __init__(self, text: str, code: int = 1) -> None:
        """`text` is printed as it is."""
        super().__init__(text)
        self.code: int = code


# ---- what is checked before the first write -----------------------------------


def kind_template(kind: str) -> Path:
    """The template of a kind file; it may not exist."""
    return kit.files.TEMPLATE_DIR / "kinds" / f"{kind}.md"


def _pm_dirs(repo_dir: Path, full: bool) -> list[Path]:
    """The folders below pm/ that a repo has, in full mode or not."""
    rels: list[str] = [*PM_DIRS, *(["stages"] * full)]
    return [repo_dir / "pm" / r for r in rels]


def read_config(repo_dir: Path) -> dict[str, object]:
    """pm/config.json through the ledger's reader; refuses a broken one."""
    try:
        return project.config.read_config(repo_dir)
    except ledger.errors.LedgerError as e:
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
    """The repo's AGENTS.md; refuses a repo without one, that of paper-playbook (the
    kit's forerunner), and one in which rk's part has no end."""
    path: Path = repo_dir / "AGENTS.md"
    if not path.exists():
        raise Stop(f"{path} missing; run: init {repo_dir}")
    text: str = read_rules(path)
    if _PLAYBOOK_STAMP_RE.search(text) and not kit.files.CORE_STAMP_RE.search(text):
        raise Stop(
            "this repo is from paper-playbook: run rk sync of rk 0.3.9 once, then "
            "update"
        )
    if not kit.files.appendix_at(text):  # DB-98 (D-202): no adoption of such a file
        raise Stop(
            f"error: {path} has no '{kit.files.APPENDIX}' heading, so rk cannot tell "
            f"the rules it owns from yours. Add a line '{kit.files.APPENDIX}' by hand "
            "above your own project rules, then run this command again. Nothing was "
            "written."
        )
    return text


def _check_files(repo_dir: Path, local: bool) -> None:
    """Refuses when something else is in the place of a folder of the kit, or a file of
    the user's that rk adds a block to cannot be read."""
    for folder in (repo_dir / "pm", *_pm_dirs(repo_dir, True)):
        if os.path.lexists(folder) and not folder.is_dir():
            raise Stop(
                f"error: {folder} is the place of a folder of rk's, but something "
                "else is there: move it away, then run this command again. Nothing "
                "was written."
            )
    files: list[Path] = [
        repo_dir / name for name in (".gitignore", ".gitattributes", "CLAUDE.md")
    ]
    exclude: Path | None = (
        project.git_call.git_exclude_file(repo_dir) if local else None
    )
    if exclude is not None:
        files.append(exclude)
    for path in files:
        try:
            kit.files.read_own(path)
        except OSError as e:
            raise _cannot_read(path, e) from None


def _check_ledger(repo_dir: Path) -> None:
    """Refuses, before the first write, when a new ledger would have to begin where
    something else is."""
    path: Path = repo_dir / ledger.constants.LEDGER_REL
    folder: Path = repo_dir / ledger.constants.DIR_REL
    if path.is_symlink() and not path.exists():  # a disk or cloud folder that is away
        raise Stop(f"{ledger.constants.LEDGER_REL} is a link to a file that is not "
                   "there now: bring that file back, then run this command again. "
                   "Nothing was written.")
    # only files with a week's name: week_files counts every .jsonl of the user's
    if path.exists() or any(folder.glob(ledger.constants.WEEK_GLOB)):
        return
    try:
        taken: bool = os.path.lexists(folder) and (
            folder.is_symlink() or not folder.is_dir() or jsonl.weekly.strangers(folder)
        )
    except OSError as e:
        raise _cannot_read(folder, e) from None
    if taken:
        raise Stop(
            f"{ledger.constants.DIR_REL} is the place of rk's ledger, but something "
            "else is there: move it away, then run this command again. Nothing "
            "was written."
        )


def check(
    repo_dir: Path, agents: str, pm: str | None = None, git_policy: str | None = None
) -> str:
    """Refuses all that no command may write to, before the first write; the pm mode.
    `pm` and `git_policy` are the options, which win over pm/config.json and the
    appendix of `agents`."""
    if pm is not None and pm not in PM_MODES:
        raise Stop(f"pm must be one of {PM_MODES}")
    if git_policy is not None and git_policy not in kit.files.GIT_POLICIES:
        raise Stop(f"git must be one of {tuple(kit.files.GIT_POLICIES)}")
    mode: str = pm or str(read_config(repo_dir)["pm"])
    if mode != "local" and git_policy == "integrator":
        raise Stop(INTEGRATOR_REFUSAL)
    # DB-113 F2: the appendix's own policy counts too
    own: str = project.config.appendix_values(agents)["git"]
    if mode != "local" and git_policy is None and own == "integrator":
        raise Stop(INTEGRATOR_APPENDIX_REFUSAL)
    if pm == "local" and project.git_call.git_tracked(repo_dir, "pm/"):
        raise Stop(_REFUSAL)
    _check_files(repo_dir, mode == "local")
    _check_ledger(repo_dir)
    return mode


def _check_kinds(kinds: list[str]) -> None:
    """Refuses no kind, one rk does not know, and one without a template."""
    if not kinds:
        raise Stop(
            "no kind given; name one or more with --kinds, valid: "
            f"{', '.join(kit.files.KINDS)}"
        )
    bad: list[str] = [k for k in kinds if k not in kit.files.KINDS]
    if bad:
        raise Stop(
            f"unknown kind(s): {', '.join(bad)}; valid: {', '.join(kit.files.KINDS)}"
        )
    missing: list[str] = [k for k in kinds if not kind_template(k).exists()]
    if missing:
        raise Stop(f"template missing for kind(s): {', '.join(missing)}")


def in_claude_code() -> bool:
    """Whether rk runs in Claude Code (harness.py's one detection). CLAUDE.md is its
    file: for no other tool one is made."""
    return harness.detect_loadable() == "claude-code"


def install_hook(repo_dir: Path) -> None:
    """Installs git's commit hook and prints what it says."""
    for line in git.commit_hook.install_hook(repo_dir):
        print(line)


# ---- the plan: what a command changes ------------------------------------------------


class Change(NamedTuple):
    """One folder or file to write: what `rk sync` says of it, and what makes it."""

    said: str
    make: Callable[[], object]


def _put(path: Path, text: str, name: str) -> None:
    """Writes one file of the plan and says so."""
    path.parent.mkdir(parents=True, exist_ok=True)
    kit.files.write(path, text)
    print(f"wrote {name}")


def _put_change(path: Path, name: str, old: str, new: str) -> list[Change]:
    """The change of one file; none when it is as it should be."""
    if path.exists() and new == old:
        return []
    said: str = (
        f"\n{kit.files.diff(old, new, name)}" if path.exists()
        else f" new file ({len(new.splitlines())} lines)"
    )
    return [Change(f"\n== {name} =={said}", partial(_put, path, new, name))]


def _plan_ledger(repo_dir: Path) -> list[Change]:
    """A new ledger where there is no pm/ledger.jsonl and no weekly file. Beside weekly
    files without it nothing is written and the way out is printed."""
    if (repo_dir / ledger.constants.LEDGER_REL).exists():
        return []
    if jsonl.weekly.week_files(repo_dir):
        print(jsonl.weekly.ONLY_FOLDER)
        return []
    return [Change(
        "create the ledger: pm/ledger.jsonl and this week's file in pm/ledger/",
        partial(_begin_ledger, repo_dir),
    )]


def _begin_ledger(repo_dir: Path) -> None:
    """Begins the weekly files; prints where, or why not."""
    try:
        print(persistence.begin.begin(repo_dir))
    except ledger.errors.LedgerError as e:
        print(e)


def _plan_kinds(repo_dir: Path, kinds: list[str], renew: bool) -> list[Change]:
    """The file of each kind that has none; with `renew` also the kit's part of those
    that are there."""
    todo: list[Change] = []
    for k in kinds:
        name: str = f"pm/kinds/{k}.md"
        path: Path = repo_dir / name
        if not kind_template(k).exists():
            print(f"{name}: no template for kind '{k}'; skipped")
            continue
        template: str = kit.files.read(kind_template(k))
        if not path.exists():
            todo += _put_change(path, name, "", template)
        elif renew:
            old: str = read_rules(path)
            new: str = kit.files.merge(template, old, f"kind:{k}")
            todo += _put_change(path, name, old, new)
    return todo


def _plan_blocks(repo_dir: Path, pm: str) -> list[Change]:
    """The kit's blocks in the user's own files."""
    todo: list[Change] = []
    blocks: dict[str, kit.files.Block] = {}
    if pm == "local":
        state: kit.files.Exclude | None = kit.files.exclude_state(repo_dir)
        if state is None:
            print(kit.files.NO_GIT)
        else:
            todo += _put_change(
                state.path, kit.files.EXCL_LABEL, state.old, state.new
            )
    else:
        blocks[".gitignore"] = kit.files.GITIGNORE
        blocks[".gitattributes"] = kit.files.GITATTRIBUTES
    if in_claude_code():
        blocks["CLAUDE.md"] = kit.files.COMPACT
    for name, block in blocks.items():
        own: str = kit.files.read_own(repo_dir / name)
        todo += _put_change(repo_dir / name, name, own, block.text(own))
    return todo


def plan(
    repo_dir: Path, agents: str, pm: str, renew_kinds: bool = False
) -> list[Change]:
    """All that differs from a repo with this AGENTS.md and pm mode, in the order in
    which it is written. Nothing is written here. AGENTS.md comes last: a command that
    was broken off finds the old one and can be run again."""
    app: str = kit.files.split(agents, "repo AGENTS.md")[1]
    full: bool = project.config.appendix_values(agents)["mode"] == "full"
    todo: list[Change] = [
        Change(f"create dir {d.relative_to(repo_dir).as_posix()}/",
               partial(d.mkdir, parents=True, exist_ok=True))
        for d in _pm_dirs(repo_dir, full) if not d.is_dir()
    ]
    pm_files: Path = kit.files.TEMPLATE_DIR / "pm"
    for src in sorted(p for p in pm_files.rglob("*") if p.is_file()):
        name: str = f"pm/{src.relative_to(pm_files).as_posix()}"
        if not (repo_dir / name).exists():
            todo += _put_change(repo_dir / name, name, "", kit.files.read(src))
    todo += _plan_kinds(repo_dir, kit.files.active_kinds(app), renew_kinds)
    cfg: dict[str, object] = read_config(repo_dir)
    if pm != cfg["pm"]:
        config: Path = repo_dir / ledger.constants.CONFIG_REL
        old: str = kit.files.read(config) if config.exists() else ""
        new: str = json.dumps({**cfg, "pm": pm}, indent=2, ensure_ascii=False) + "\n"
        todo += _put_change(config, ledger.constants.CONFIG_REL, old, new)
    todo += _plan_blocks(repo_dir, pm) + _plan_ledger(repo_dir)
    path: Path = repo_dir / "AGENTS.md"
    now: str = kit.files.read(path) if path.exists() else ""
    return todo + _put_change(path, "AGENTS.md", now, agents)


def apply(todo: list[Change]) -> None:
    """Writes what `plan` lists."""
    for change in todo:
        change.make()


# ---- rk init ------------------------------------------------------------------------


def _new_agents(kinds: list[str], values: dict[str, str]) -> str:
    """The AGENTS.md of a new repo with these `project.config.core_values`."""
    head, app = kit.files.split(
        kit.files.read(kit.files.TEMPLATE_DIR / "AGENTS.md"), "template"
    )
    app = kit.files.set_field(app, "Mode", values["mode"])
    app = kit.files.set_git(app, values["git"])
    app = kit.tiers.set_tiers(app)  # W7: the template file carries no tier text
    return kit.files.render_core(head, values) + kit.files.set_kinds(app, kinds)


def cmd_init(
    repo_dir: Path, kinds: list[str], mode: str, git_policy: str, pm: str | None = None
) -> int:
    """rk init: sets the kit up in a repo that has no AGENTS.md. `pm` None:
    pm/config.json decides (tracked without a file)."""
    target: Path = repo_dir / "AGENTS.md"
    try:
        _check_kinds(kinds)
        if mode not in MODES:
            raise Stop(f"mode must be one of {MODES}")
        if not repo_dir.is_dir():
            raise Stop(f"{repo_dir} is not a directory")
        if target.exists():
            raise Stop(f"{target} exists; use: sync {repo_dir}")
        pm = check(repo_dir, "", pm, git_policy)
        text: str = _new_agents(kinds, {"git": git_policy, "mode": mode, "pm": pm})
        todo: list[Change] = plan(repo_dir, text, pm)
    except Stop as e:
        print(e)
        return e.code
    apply(todo)
    print(f"created {target} (template {kit.files.stamp(text)}), mode {mode}, "
          f"git policy '{kit.files.GIT_POLICIES[git_policy]}', kinds "
          f"{', '.join(kinds)}")
    install_hook(repo_dir)
    at: Path = repo_dir.resolve()
    if not any(os.path.lexists(d / ".git") for d in (at, *at.parents)):  # runs no git
        print(
            "no git repo: pm/ is not tracked, no worktrees, no tracing of the files a "
            "task changed; git init adds them"
        )
    return 0


# ---- rk add-kind --------------------------------------------------------------------


def cmd_add_kind(repo_dir: Path, kind: str) -> int:
    """rk add-kind: one more kind in the appendix, and its file."""
    path: Path = repo_dir / "pm" / "kinds" / f"{kind}.md"
    try:
        _check_kinds([kind])
        text: str = read_agents(repo_dir)
        head, app = kit.files.split(text, "repo AGENTS.md")
        kinds: list[str] = kit.files.active_kinds(app)
        if kind in kinds:
            raise Stop(f"kind '{kind}' already active; nothing to do", 0)
        pm: str = check(repo_dir, text)
        kept: bool = path.exists()
        text = head + kit.files.set_kinds(app, [*kinds, kind])
        todo: list[Change] = plan(repo_dir, text, pm)
    except Stop as e:
        print(e)
        return e.code
    apply(todo)
    if kept:
        print(f"{path} exists; kept (run sync to compare with the template)")
    print(f"kind '{kind}' added to AGENTS.md appendix")
    return 0


# ---- rk upgrade ---------------------------------------------------------------------


def cmd_upgrade(repo_dir: Path) -> int:
    """rk upgrade: from light to full mode. The rules above the appendix are written
    anew only when they are the kit's own text of this version, unedited."""
    try:
        text: str = read_agents(repo_dir)
        if project.config.appendix_values(text)["mode"] == "full":
            raise Stop("already full; nothing to do", 0)
        pm: str = check(repo_dir, text)
        head, app = kit.files.split(text, "repo AGENTS.md")
        app = kit.files.set_field(app, "Mode", "full")
        template: str = kit.files.read(kit.files.TEMPLATE_DIR / "AGENTS.md")
        ours: bool = kit.files.stamp(text) == kit.files.stamp(
            template
        ) and not kit.files.own_lines(template, text)
        if ours:
            values: dict[str, str] = {**project.config.appendix_values(app), "pm": pm}
            core: str = kit.files.render_core(template, values)
            head = kit.files.split(core, "template")[0]
            kit.files.unknown_notes(app, values)
        todo: list[Change] = plan(repo_dir, head + app, pm)
    except Stop as e:
        print(e)
        return e.code
    apply(todo)
    print("upgraded to full: Mode: full, pm/stages/ created")
    install_hook(repo_dir)
    if not ours:
        print("the rules above the appendix are edited or of another kit version: run "
              f"sync {repo_dir} to get the full mode rules")
    return 0
