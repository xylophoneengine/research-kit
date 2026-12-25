"""rk sync and rk global-rules: the kit's files brought up to its templates.

Both first check all they can refuse (`Stop`), then write: none stops halfway. rk sync
also moves a repo of the old paper-playbook over.
"""

from __future__ import annotations

import re
from pathlib import Path

from research_kit.scripts import kit
from research_kit.scripts.ledger import core, git

# ---- the migration of a paper-playbook repo -----------------------------------------

LEGACY_README: str = "paper/README.md"
NEW_README: str = "pm/README.md"
# bare or ./paper/README.md; not ../paper/README.md (outside the repo root)
LEGACY_README_RE: re.Pattern[str] = re.compile(
    r"(?<![\w/.-])((?:\./)?)paper/README\.md(?!\w)"
)


def repoint_paper_readme(text: str) -> str:
    """`text` with the legacy README path replaced; nothing else touched."""
    return LEGACY_README_RE.sub(lambda m: m.group(1) + NEW_README, text)


def migrate_text(
    repo_agents: str,
    core_template: str,
    legacy_stages: str | None = "paper/stages/",
    legacy_waste: str | None = None,
) -> str:
    """Legacy paper-playbook AGENTS.md -> research-kit core + old appendix. A field the
    appendix has is set in its place; the others follow at the end, below one blank
    line."""
    app: str = kit.files.split(repo_agents, "repo AGENTS.md")[1]
    added: list[str] = []
    for key, value in (
        ("Mode", "full"),
        ("Git policy", kit.files.GIT_POLICIES["user"]),
        ("Legacy stages", legacy_stages),
        ("Legacy waste", legacy_waste),
    ):
        if value and kit.files.get_field(app, key) is None:
            added.append(f"{key}: {value}")
        elif value:
            app = kit.files.set_field(app, key, value)
    if kit.files.KINDS_RE.search(app):
        app = kit.files.set_kinds(app, ["paper"])
    else:
        added.append(kit.files.kinds_block(["paper"]))
    if added:
        app = "\n".join([app.rstrip("\n"), "", *added, ""])
    return kit.files.split(core_template, "template")[0] + app


# ---- rk sync ------------------------------------------------------------------------


class Sync:
    """One rk sync. `report` prints file by file what differs and notes the new texts;
    only `write` writes them."""

    def __init__(self, repo_dir: Path, pm: str | None, git_policy: str | None) -> None:
        """Reads the repo; refuses (`Stop`) all that sync refuses before it reports."""
        if pm is not None and pm not in kit.setup.PM_MODES:
            raise kit.setup.Stop(f"pm must be one of {kit.setup.PM_MODES}")
        if git_policy is not None and git_policy not in kit.files.GIT_POLICIES:
            raise kit.setup.Stop(f"git must be one of {tuple(kit.files.GIT_POLICIES)}")
        self.repo_dir: Path = repo_dir
        self.pm: str | None = pm
        self.git_policy: str | None = git_policy
        self.cfg: dict[str, object] = kit.setup.read_config(repo_dir)
        self.agents: str = kit.setup.read_agents(repo_dir)  # as it is now
        self.legacy: bool = kit.files.is_legacy(self.agents)
        self.local: bool = (pm or self.cfg["pm"]) == "local"
        self._check()
        self.claude: Path = repo_dir / "CLAUDE.md"
        self.writes: dict[Path, str] = {}
        self.drops: list[tuple[str, str]] = []  # (file, line that would go)
        self.exclude: Path | None = None  # git's exclude file, when it is written
        self.pointer: str | None = None  # CLAUDE.md with the README's new path
        self.compact: bool = False  # CLAUDE.md gets the Compact Instructions block
        self.dirs: list[Path] = []
        self.files: list[tuple[Path, Path]] = []

    def _check(self) -> None:
        """Refuses a setup that does not go together, a file that cannot be read, an
        AGENTS.md in which rk's part has no end, and a kind file that is not UTF-8."""
        if not self.local and self.git_policy == "integrator":
            raise kit.setup.Stop(kit.setup.INTEGRATOR_REFUSAL)
        # DB-113 F2: the appendix's own policy counts too
        own: str = core.config.appendix_values(self.agents)["git"]
        if not self.local and self.git_policy is None and own == "integrator":
            raise kit.setup.Stop(kit.setup.INTEGRATOR_APPENDIX_REFUSAL)
        kit.setup.check_untracked(self.repo_dir, self.pm)
        kit.setup.check_files(self.repo_dir, self.local)
        if not self.legacy and not kit.files.appendix_at(self.agents):
            raise kit.setup.Stop(  # DB-98 (D-202): no adoption of an unstamped file
                f"error: {self.repo_dir / 'AGENTS.md'} has no '{kit.files.APPENDIX}' "
                "heading (and no paper-playbook stamp), so rk cannot tell the rules it "
                f"owns from yours. Add a line '{kit.files.APPENDIX}' by hand above "
                "your own project rules, then run sync again. Nothing was written."
            )
        kinds: list[str] = ["paper"] if self.legacy else kit.files.active_kinds(
            kit.files.split(self.agents, "repo AGENTS.md")[1]
        )
        for k in kinds:  # those that `_kind_files` reads, before the report begins
            path: Path = self.repo_dir / "pm" / "kinds" / f"{k}.md"
            if path.exists() and kit.setup.kind_template(k).exists():
                kit.setup.read_rules(path)

    def report(self) -> bool:
        """Prints what differs from the kit; whether there is something to write."""
        new: str = self._agents_md()
        self._kind_files(
            kit.files.active_kinds(kit.files.split(new, "repo AGENTS.md")[1])
        )
        if self.pm is not None and self.pm != self.cfg["pm"]:
            path: Path = self.repo_dir / "pm" / "config.json"
            self.writes[path] = kit.setup.config_text(self.cfg, self.pm)
            print(f'\n== pm/config.json == "pm": {self.cfg["pm"]} -> {self.pm}')
        if self.local:
            self._exclude_file()
        else:
            self._git_files()
        self._claude_md()
        self._skeleton(core.config.appendix_values(new)["mode"] or "light")
        return bool(
            self.writes or self.dirs or self.files or self.compact
            or self.pointer is not None
        )

    def _agents_md(self) -> str:
        """The new AGENTS.md: the template for the repo's setup, the repo's appendix."""
        template: str = kit.files.read(kit.files.TEMPLATE_DIR / "AGENTS.md")
        print(
            f"template stamp: {kit.files.stamp(template)}  repo stamp: "
            f"{kit.files.stamp(self.agents)}"
        )
        extra: str = ""
        if self.legacy:
            new: str = self._migrated(template)
            # its rules stood in the old core
            paper: Path = kit.setup.kind_template("paper")
            extra = kit.files.read(paper) if paper.exists() else ""
        else:
            new = kit.files.merge(template, self.agents)
        # against every part of the template, not only those of this setup
        self.drops += [
            ("AGENTS.md", ln)
            for ln in kit.files.own_lines(template, self.agents, extra=extra)
        ]
        if self.git_policy is not None:
            head, app = kit.files.split(new, "repo AGENTS.md")
            new = head + kit.files.set_git(app, self.git_policy)
        values: dict[str, str] = {
            **core.config.appendix_values(new),
            "pm": "local" if self.local else "tracked",
        }
        new = kit.files.merge(kit.files.render_core(template, values), new)
        kit.files.unknown_notes(kit.files.split(new, "repo AGENTS.md")[1], values)
        if new != self.agents:
            self.writes[self.repo_dir / "AGENTS.md"] = new
            print(
                f"\n== AGENTS.md ==\n{kit.files.diff(self.agents, new, 'AGENTS.md')}"
            )
        return new

    def _migrated(self, template: str) -> str:
        """The AGENTS.md of a paper-playbook repo as one of research-kit."""
        stages: str | None = next(
            (
                f"{d}/" for d in ("paper/stages", "stages")
                if (self.repo_dir / d).is_dir()
            ),
            None,
        )
        waste: str | None = "WASTE/" if (self.repo_dir / "WASTE").is_dir() else None
        new: str = migrate_text(self.agents, template, stages, waste)
        print(f"legacy paper-playbook repo: migrating (Legacy stages: {stages}, "
              f"Legacy waste: {waste}); nothing is moved")
        return new

    def _kind_files(self, kinds: list[str]) -> None:
        """The file of each active kind: new, or merged as AGENTS.md is."""
        for k in kinds:
            rel: str = f"pm/kinds/{k}.md"
            path: Path = self.repo_dir / rel
            if not kit.setup.kind_template(k).exists():
                print(f"\n== {rel} == no template for kind '{k}'; skipped")
                continue
            template: str = kit.files.read(kit.setup.kind_template(k))
            if not path.exists():
                self.writes[path] = template
                print(f"\n== {rel} == new file ({len(template.splitlines())} lines)")
                continue
            old: str = kit.files.read(path)
            new: str = kit.files.merge(template, old, f"kind:{k}")
            self.drops += [
                (rel, ln) for ln in kit.files.own_lines(template, old, f"kind:{k}")
            ]
            if new != old:
                self.writes[path] = new
                print(
                    f"\n== {rel} == stamps {kit.files.stamp(old)} -> "
                    f"{kit.files.stamp(template)}"
                )
                print(kit.files.diff(old, new, rel))

    def _exclude_file(self) -> None:
        """Local-only pm/: the block in git's exclude file."""
        state: kit.files.Exclude | None = kit.files.exclude_state(self.repo_dir)
        if state is None:
            print(f"\n{kit.files.NO_GIT}")
        elif state.new != state.old:
            self.exclude = state.path
            self.writes[state.path] = state.new
            print(f"\n== {kit.files.EXCL_LABEL} == research-kit block added/refreshed")
        for name in (".gitignore", ".gitattributes"):  # only to find a 0.2.5 block
            if (kit.files.GI_START in kit.files.read_own(
                self.repo_dir / name
            ).splitlines()
                    and git.reading.git_tracked(self.repo_dir, name)):
                print(f"\nnote: {name} holds a research-kit block; remove it by hand")

    def _git_files(self) -> None:
        """Tracked pm/: the blocks in .gitignore and .gitattributes."""
        path: Path = self.repo_dir / ".gitignore"
        old: str = kit.files.read_own(path)
        new: str = kit.files.GITIGNORE.text(old)
        if new != old:
            self.writes[path] = new
            print("\n== .gitignore == research-kit block added/refreshed")
        path = self.repo_dir / ".gitattributes"
        old = kit.files.read_own(path)
        new = kit.files.GITATTRIBUTES.text(old)
        if new != old:
            self.writes[path] = new
            print(f"\n== .gitattributes == research-kit block (ledger merge=union)\n"
                  f"{kit.files.diff(old, new, '.gitattributes')}")
        if self.pm == "tracked" and self.cfg["pm"] == "local":  # the switch back
            state: kit.files.Exclude | None = kit.files.exclude_state(self.repo_dir)
            if state is not None and state.has_block:
                print(f"\nnote: {kit.files.EXCL_LABEL} holds a research-kit block; "
                      "remove it by hand")

    def _claude_md(self) -> None:
        """CLAUDE.md: the README's new path, then the Compact Instructions block. An
        existing file is repointed under any harness, since the migration is written
        once (T6 m1)."""
        old: str = kit.files.read_own(self.claude)
        new: str = repoint_paper_readme(old) if self.legacy else old
        if new != old:
            self.pointer = new
            print(f"\n== CLAUDE.md == pointer {LEGACY_README} -> {NEW_README}\n"
                  f"{kit.files.diff(old, new, 'CLAUDE.md')}")
        new = kit.files.COMPACT.text(old) if kit.setup.in_claude_code() else old
        if new != old:
            self.compact = True
            print("\n== CLAUDE.md == Compact Instructions block\n"
                  f"{kit.files.diff(old, new, 'CLAUDE.md')}")

    def _skeleton(self, mode: str) -> None:
        """The folders and files below pm/ that are missing."""
        self.dirs, self.files = kit.setup.find_missing(self.repo_dir, mode)
        for d in self.dirs:
            print(f"create dir {d.relative_to(self.repo_dir).as_posix()}/")
        for _src, dst in self.files:
            print(f"create {dst.relative_to(self.repo_dir).as_posix()}")

    def say_drops(self) -> None:
        """Every line of the repo's that the new texts do not have."""
        if not self.drops:
            return
        print(f"\nDROPPED: {len(self.drops)} line(s) only in the repo's generic text.")
        print("Old template text -> fine to drop. Repo-specific -> move to appendix.")
        for rel, ln in self.drops:
            print(f"  {rel} | {ln}")

    def write(self) -> None:
        """Writes all that `report` noted, one line per file."""
        kit.setup.create_missing(self.dirs, self.files)
        if self.pointer is not None:
            # every other line stays identical
            kit.files.write(self.claude, self.pointer)
            print("wrote CLAUDE.md (pointer)")
        if self.compact:
            kit.files.COMPACT.refresh(self.claude)
            print("wrote CLAUDE.md")
        for path, content in self.writes.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            kit.files.write(path, content)
            print("wrote", kit.files.EXCL_LABEL if path == self.exclude
                  else path.relative_to(self.repo_dir).as_posix())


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
    try:
        sync: Sync = Sync(repo_dir, pm, git_policy)
    except kit.setup.Stop as e:
        print(e)
        return e.code
    changed: bool = sync.report()
    hook, hook_path = git.commit_hook.hook_state(repo_dir)
    if not write and hook == "missing":
        print("commit hook: missing (--write installs it)")
    elif not write and hook == "old":
        print("commit hook: of an older rk (--write brings the new one)")
    elif not write and hook == "foreign":  # nothing --write can do: no change
        print(git.commit_hook.foreign_line(hook_path))
    if not changed and hook not in ("missing", "old"):
        if write:
            kit.setup.install_hook(repo_dir)
        print("up to date")
        return 0
    sync.say_drops()
    if not write:
        print("\ndry run; rerun with --write to apply")
        return 0
    if sync.drops and not accept_drop:
        print("\nrefused: dropped lines present; resolve them or pass --accept-drop")
        return 2
    sync.write()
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
