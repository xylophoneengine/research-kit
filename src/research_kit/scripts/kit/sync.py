"""rk sync and rk global-rules: the kit's files brought up to its templates.

Both first check all they can refuse (`Stop`), then write: none stops halfway.
"""

from __future__ import annotations

from pathlib import Path

from research_kit.scripts import kit
from research_kit.scripts.ledger import git, project

# ---- rk sync ------------------------------------------------------------------------


def _new_agents(template: str, agents: str, pm: str, git_policy: str | None) -> str:
    """The template for the repo's setup, with the appendix of `agents`; `git_policy`
    None: its line stays."""
    app: str = kit.files.split(agents, "repo AGENTS.md")[1]
    if git_policy is not None:
        app = kit.files.set_git(app, git_policy)
    values: dict[str, str] = {**project.config.appendix_values(app), "pm": pm}
    kit.files.unknown_notes(app, values)
    return kit.files.merge(kit.files.render_core(template, values), app)


def _dropped(repo_dir: Path, template: str, agents: str) -> list[str]:
    """`file | line` for every line in rk's part of a rule file that the kit does not
    have, in any part of its template, not only those of this setup."""
    drops: list[str] = [
        f"AGENTS.md | {ln}" for ln in kit.files.own_lines(template, agents)
    ]
    for k in kit.files.active_kinds(kit.files.split(agents, "repo AGENTS.md")[1]):
        rel: str = f"pm/kinds/{k}.md"
        ours: Path = kit.setup.kind_template(k)
        if ours.exists() and (repo_dir / rel).exists():
            text: str = kit.setup.read_rules(repo_dir / rel)
            lines: list[str] = kit.files.own_lines(
                kit.files.read(ours), text, f"kind:{k}"
            )
            drops += [f"{rel} | {ln}" for ln in lines]
    return drops


def _say_leftovers(repo_dir: Path, pm: str) -> None:
    """The blocks of the other pm mode, which the user removes by hand."""
    left: list[str] = []
    if pm == "local":
        left = [
            name for name in (".gitignore", ".gitattributes")
            if kit.files.GI_START in kit.files.read_own(repo_dir / name).splitlines()
            and project.git_call.git_tracked(repo_dir, name)
        ]
    elif kit.setup.read_config(repo_dir)["pm"] == "local":  # the switch back
        state: kit.files.Exclude | None = kit.files.exclude_state(repo_dir)
        if state is not None and state.has_block:
            left = [kit.files.EXCL_LABEL]
    for name in left:
        print(f"\nnote: {name} holds a research-kit block; remove it by hand")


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
    template: str = kit.files.read(kit.files.TEMPLATE_DIR / "AGENTS.md")
    try:
        agents: str = kit.setup.read_agents(repo_dir)
        pm = kit.setup.check(repo_dir, agents, pm, git_policy)
        drops: list[str] = _dropped(repo_dir, template, agents)
        new: str = _new_agents(template, agents, pm, git_policy)
        todo: list[kit.setup.Change] = kit.setup.plan(repo_dir, new, pm, True)
    except kit.setup.Stop as e:
        print(e)
        return e.code
    print(f"template stamp: {kit.files.stamp(template)}  repo stamp: "
          f"{kit.files.stamp(agents)}")
    for change in todo:
        print(change.said)
    _say_leftovers(repo_dir, pm)
    hook: git.commit_hook.Hook = git.commit_hook.hook_state(repo_dir)
    said: str = hook.said(
        missing="commit hook: missing (--write installs it)",
        old="commit hook: of an older rk (--write brings the new one)",
    )
    if said and not write:
        print(said)
    if not todo and not hook.renewable():  # a foreign hook is no change
        if write:
            kit.setup.install_hook(repo_dir)
        print("up to date")
        return 0
    if drops:
        print(f"\nDROPPED: {len(drops)} line(s) only in the repo's generic text.\n"
              "Old template text -> fine to drop. Repo-specific -> move to appendix.")
        for line in drops:
            print(f"  {line}")
    if not write:
        print("\ndry run; rerun with --write to apply")
        return 0
    if drops and not accept_drop:
        print("\nrefused: dropped lines present; resolve them or pass --accept-drop")
        return 2
    kit.setup.apply(todo)
    kit.setup.install_hook(repo_dir)
    return 0


# ---- rk global-rules ----------------------------------------------------------------


def cmd_global_rules(claude_md: Path, write: bool) -> int:
    """Team-roles block in the global CLAUDE.md; dry run unless `write`."""
    old: str = kit.files.read_own(claude_md)
    new: str = kit.files.GLOBAL_RULES.text(old)
    if new == old:
        print("up to date")
    elif write:
        kit.files.GLOBAL_RULES.refresh(claude_md)
        print(f"wrote {claude_md}")
    else:
        diff: str = kit.files.diff(old, new, str(claude_md))
        print(f"{diff}\n\ndry run; rerun with --write to apply")
    return 0
