"""Installing and syncing the kit's files in a repo: rk init, add-kind,
upgrade, sync and global-rules; the templates, the appendix and the stamps.

Every command first checks all it can refuse (`Stop`), then writes: none stops halfway.
A file is the kit's down to the appendix heading, and the user's below it. In a file
that is all the user's (.gitignore, CLAUDE.md) the kit owns one marked `Block`.
"""

from __future__ import annotations

import difflib
import itertools
import json
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import agents, constants, ledger
from research_kit.scripts.ledger import core, git

TEMPLATE_DIR: Path = Path(__file__).resolve().parents[2] / "template"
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
CORE_STAMP_RE: re.Pattern[str] = re.compile(r"<!-- research-kit: \S+ -->")
LEGACY_STAMP_RE: re.Pattern[str] = re.compile(r"<!-- paper-playbook: \S+ -->")
KINDS_RE: re.Pattern[str] = re.compile(
    r"^<!-- rk:kinds -->[ \t]*$.*?^<!-- /rk:kinds -->[ \t]*$", re.M | re.S
)
KIND_LINE_RE: re.Pattern[str] = re.compile(r"^- Kind `([^`]+)`", re.M)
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
_LEGACY_REFUSAL: str = "legacy paper-playbook AGENTS.md; run sync first to migrate"
_PM_MODES: tuple[str, ...] = ("local", "tracked")


class Stop(Exception):
    """The command ends here, before its first write: the line it prints, and its exit
    code (0 when there is nothing to do)."""

    def __init__(self, text: str, code: int = 1) -> None:
        """`text` is printed as it is."""
        super().__init__(text)
        self.code: int = code


# ---- reading and writing files ------------------------------------------------------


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


def _diff(old: str, new: str, name: str) -> str:
    """The unified diff of two texts; a line that says so when only line ends differ."""
    out: str = "\n".join(
        difflib.unified_diff(
            old.splitlines(), new.splitlines(), name, "synced", lineterm="", n=1
        )
    )
    if not out and old != new:  # splitlines drops line ends: DB-96
        return f"{name}: whitespace-only change (line endings or final newline)"
    return out.encode("utf-8", "replace").decode("utf-8")  # `_read_own`: ? prints


# ---- the kit's part and the appendix of a file --------------------------------------


def _appendix_at(text: str) -> re.Match[str] | None:
    """Where the appendix heading stands; None without one."""
    return re.search(rf"^{re.escape(APPENDIX)}", text, re.M)


def split(text: str, name: str) -> tuple[str, str]:
    """Return (generic part, appendix part) split at the appendix heading.

    Kind files (name starting with "kind:") may lack the heading: whole text
    is generic then. Any other text without it ends the program.
    """
    m: re.Match[str] | None = _appendix_at(text)
    if m is None:
        if name.startswith("kind:"):
            return text, ""
        sys.exit(f"error: no '{APPENDIX}' heading in {name}")
    return text[: m.start()], text[m.start() :]


def stamp(text: str) -> str:
    """The version stamp of a kit file, "none" without one."""
    m: re.Match[str] | None = ledger.constants.STAMP_RE.search(text)
    return m.group(1) if m else "none"


def is_legacy(text: str) -> bool:
    """An AGENTS.md of paper-playbook, the kit's forerunner, not yet migrated."""
    return bool(LEGACY_STAMP_RE.search(text)) and not CORE_STAMP_RE.search(text)


def _template_name(name: str) -> str:
    """What `split` calls the template of the repo file `name`."""
    return name if name.startswith("kind:") else "template"


def merge(template: str, repo: str, name: str = "repo AGENTS.md") -> str:
    """The generic part of the template with the appendix of the repo's file."""
    return split(template, _template_name(name))[0] + split(repo, name)[1]


def dropped_lines(
    template: str, repo: str, name: str = "repo AGENTS.md", extra: str = ""
) -> list[str]:
    """Non-blank lines in the repo's generic part that the template lacks.

    `extra` = more text whose lines count as kept (legacy: the paper kind).
    """
    keep: set[str] = set(split(template, _template_name(name))[0].splitlines())
    keep |= set(extra.splitlines())
    r_head: str = split(repo, name)[0]
    return [ln for ln in r_head.splitlines() if ln.strip() and ln not in keep]


def _own_lines(
    template: str, repo: str, name: str = "repo AGENTS.md", extra: str = ""
) -> list[str]:
    """`dropped_lines` without the lines rk owns, the stamp and the written-for line:
    a new version or another setup is not a dropped rule."""
    return [
        ln
        for ln in dropped_lines(template, repo, name, extra)
        if not ledger.constants.STAMP_RE.search(ln)
        and not ledger.constants.WRITTEN_RE.fullmatch(ln)
    ]


# ---- the core AGENTS.md of a setup --------------------------------------------------


def render_core(template: str, values: dict[str, str]) -> str:
    """The core template for a repo with these `core.config.core_values`: its parts
    (`agents.guide.select_setup`) and the common text; line 2 says which values the text
    was written for."""
    text: str = agents.guide.select_setup(template, values)
    line1, sep, rest = text.partition("\n")
    return f"{line1}{sep}{core.config.written_for(values)}\n{rest}"


def core_variants() -> dict[str, str]:
    """The shipped core template as written for every setup (`git=.. mode=.. pm=..`):
    what the size limit holds for."""
    raw: str = _read(TEMPLATE_DIR / "AGENTS.md")
    return {
        " ".join(f"{a}={v}" for a, v in zip(ledger.constants.CORE_AXES, combo)):
            render_core(raw, dict(zip(ledger.constants.CORE_AXES, combo)))
        for combo in itertools.product(*ledger.constants.CORE_AXES.values())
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


# ---- the fields of the appendix -----------------------------------------------------


def _field_re(key: str) -> re.Pattern[str]:
    """Matches a line `Key: value`; group 1 is the value."""
    return re.compile(rf"^{re.escape(key)}:[ \t]*(.*?)[ \t]*$", re.M)


def get_field(appendix: str, key: str) -> str | None:
    """The value of the first `Key:` line, None without one."""
    m: re.Match[str] | None = _field_re(key).search(appendix)
    return m.group(1) if m else None


def _add_lines(appendix: str, lines: str) -> str:
    """`appendix` with `lines` at its end, on a line of their own."""
    sep: str = "" if appendix.endswith("\n") else "\n"
    return f"{appendix}{sep}{lines}\n"


def set_field(appendix: str, key: str, value: str) -> str:
    """Rewrite the first `Key:` line; append `Key: value` if there is none."""
    line: str = f"{key}: {value}"
    pat: re.Pattern[str] = _field_re(key)
    if pat.search(appendix):
        return pat.sub(lambda _m: line, appendix, count=1)
    return _add_lines(appendix, line)


def set_git(appendix: str, policy: str) -> str:
    """`Git policy:` set to `policy`; for integrator also an `Integrator:` line
    below it when the appendix has none (D-155)."""
    value: str = GIT_POLICIES[policy]
    if policy == "integrator" and get_field(appendix, "Integrator") is None:
        value += f"\nIntegrator: {INTEGRATOR}"
    return set_field(appendix, "Git policy", value)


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
    """The kinds the managed block names; none without a block."""
    m: re.Match[str] | None = KINDS_RE.search(appendix)
    return KIND_LINE_RE.findall(m.group(0)) if m else []


def set_kinds(appendix: str, kinds: list[str]) -> str:
    """The managed block written for `kinds`, at the end when there was none."""
    block: str = kinds_block(kinds)
    if KINDS_RE.search(appendix):
        return KINDS_RE.sub(lambda _m: block, appendix, count=1)
    return _add_lines(appendix, block)


# ---- the tiers of the team roles ----------------------------------------------------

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
    """The appendix line of a role, as `tier_of` reads it."""
    return f"Tier {role}: {cli}, {model}, effort {effort}"


def _default_tier(role: str, harness: str) -> tuple[tuple[str, str, str], str]:
    """What a role gets without a line of its own, and the words that say so."""
    if harness in constants.NO_TIER:  # one source of the two texts
        return (TIER_CLI_OF[harness], "", ""), constants.NO_TIER[harness]
    model: str = TIER_DEFAULT_MODEL[role]
    return (TIER_CLI, model, TIER_EFFORT), (
        f"the default ({TIER_CLI}, {model}, effort {TIER_EFFORT}) is used"
    )


def tier_of(
    appendix: str, role: str, harness: str = "none"
) -> tuple[tuple[str, str, str], str]:
    """((cli, model, effort) of `role` read from the appendix, a warning): the first
    well-formed `Tier <role>:` line whose cli is the harness's (TIER_CLI_OF; a
    harness not in the map takes the first well-formed line). With no such line
    claude-code and none get the role's default, codex, opencode and vibe get (<cli>,
    '', ''): the tool picks the model (constants.NO_TIER). For vibe the model field
    is the name of an agent file (`config_name`). One warning line at most: a
    malformed line's, else (DB-243) the first skipped well-formed line whose cli no
    harness uses; a known cli of another harness is silent."""
    cli_of: str | None = TIER_CLI_OF.get(harness)
    known: list[str] = sorted(set(TIER_CLI_OF.values()))
    default, used = _default_tier(role, harness)
    bad: str = ""  # the warnings, each for the first line of its kind
    unknown: str = ""
    for line in _field_re(f"Tier {role}").finditer(appendix):
        m: re.Match[str] | None = TIER_RE.fullmatch(line.group(1))
        if m is None:
            bad = bad or (
                f'warning: appendix line "Tier {role}: {line.group(1)}" is not '
                f'"Tier {role}: <cli>, <model>, effort low|medium|high|xhigh"; {used}'
            )
        elif cli_of is None or m.group(1) == cli_of:
            return (m.group(1), m.group(2), m.group(3)), ""
        elif m.group(1) not in known:
            unknown = unknown or (
                f'warning: appendix line "Tier {role}: {line.group(1)}" names the CLI '
                f'"{m.group(1)}", which rk does not know ({", ".join(known)}); {used}'
            )
    return default, bad or unknown


def set_tiers(appendix: str) -> str:
    """The default tier line of every role the appendix has none for, below the
    `Git policy:` block (below `Integrator:` when there is one); the end when there
    is no such line. A line that is there stays, as written."""
    new: str = "\n".join(
        tier_line(r, TIER_CLI, m, TIER_EFFORT)
        for r, m in TIER_DEFAULT_MODEL.items()
        if get_field(appendix, f"Tier {r}") is None
    )
    if not new:
        return appendix
    at: re.Match[str] | None = re.search(
        r"^Git policy:.*\n(?:Integrator:.*\n)?", appendix, re.M
    )
    if at is None:
        return _add_lines(appendix, new)
    return f"{appendix[: at.end()]}{new}\n{appendix[at.end() :]}"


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


# ---- the marked blocks in the user's own files --------------------------------------

GI_START: str = "# >>> research-kit"
GI_END: str = "# <<< research-kit"
CB_START: str = "<!-- research-kit:compact >>> -->"
CB_END: str = "<!-- <<< research-kit:compact -->"
GB_START: str = "<!-- research-kit:global >>> -->"
GB_END: str = "<!-- <<< research-kit:global -->"


def _marked_block(old: str, start: str, lines: list[str], end: str = GI_END) -> str:
    """`old` with the block start..end added once or refreshed in place, in the line
    ends of `old`."""
    eol: str = _line_end(old)
    block: str = eol.join([start, *lines, end]) + eol
    pat: re.Pattern[str] = re.compile(
        rf"^{re.escape(start)}\r?$.*?^{re.escape(end)}\r?$\n?", re.M | re.S
    )
    if pat.search(old):
        return pat.sub(lambda _m: block, old, count=1)
    if old and not old.endswith("\n"):
        old += eol
    return old + (eol if old else "") + block


class Block(NamedTuple):
    """A block whose lines are a file of the template folder, between two marks."""

    template: str
    start: str
    end: str

    def text(self, old: str) -> str:
        """`old` with this block added once or refreshed in place."""
        body: str = _read(TEMPLATE_DIR / self.template).rstrip("\n")
        return _marked_block(old, self.start, body.split("\n"), self.end)

    def refresh(self, path: Path) -> bool:
        """Writes the block into `path`; True when that changed the file."""
        old: str = _read_own(path)
        new: str = self.text(old)
        if new == old:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, new)
        return True


GITIGNORE: Block = Block("gitignore", GI_START, GI_END)
GITATTRIBUTES: Block = Block("gitattributes", GI_START, GI_END)
COMPACT: Block = Block("compact-instructions.md", CB_START, CB_END)
GLOBAL_RULES: Block = Block("global-claude.md", GB_START, GB_END)


def gitignore_text(old: str) -> str:
    """`old` with the research-kit block added once or refreshed in place."""
    return GITIGNORE.text(old)


def ensure_gitignore(repo_dir: Path) -> bool:
    """Add or refresh the research-kit block in .gitignore; True if changed."""
    return GITIGNORE.refresh(repo_dir / ".gitignore")


# ---- local-only pm/: the block in git's exclude file --------------------------------

_EXCL_START: str = "# >>> research-kit (local only)"  # design I4; output lines: I5
_EXCL_LINES: list[str] = ["pm/", "AGENTS.md", "CLAUDE.md", "**/_dry/"]
_EXCL_LABEL: str = ".git/info/exclude"
_NO_GIT: str = "no git repo: exclude block not written"


class _Exclude(NamedTuple):
    """git's exclude file for one kit folder."""

    path: Path
    old: str  # its text
    new: str  # its text with the local block
    has_block: bool  # of this kit folder


def _exclude_state(repo_dir: Path) -> _Exclude | None:
    """The exclude file as it is and as it should be; None: no git."""
    path: Path | None = git.reading.git_exclude_file(repo_dir)
    prefix: str | None = git.reading.git_prefix(repo_dir)  # anchors the lines (D-76)
    if path is None or prefix is None:
        return None
    old: str = _read_own(path)
    anchor: str = re.sub(r"([\\*?\[\]])", r"\\\1", prefix)  # glob characters
    lines: list[str] = [f"/{anchor}{ln}" for ln in _EXCL_LINES]
    # the prefix tells the blocks of several kit folders apart (D-78)
    start: str = f"{_EXCL_START} {prefix}" if prefix else _EXCL_START
    return _Exclude(
        path, old, _marked_block(old, start, lines), start in old.splitlines()
    )


def _ensure_exclude(repo_dir: Path) -> bool:
    """Add or refresh the local block in git's exclude file; False (line printed)
    when there is no git repo."""
    state: _Exclude | None = _exclude_state(repo_dir)
    if state is None:
        print(_NO_GIT)
        return False
    if state.new != state.old:
        state.path.parent.mkdir(parents=True, exist_ok=True)
        _write(state.path, state.new)
    return True


def _ensure_ignore(repo_dir: Path, local: bool) -> None:
    """The ignore write of add-kind and upgrade for the repo's mode."""
    if local:
        _ensure_exclude(repo_dir)
    else:
        ensure_gitignore(repo_dir)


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
    app: str = split(repo_agents, "repo AGENTS.md")[1]
    added: list[str] = []
    for key, value in (
        ("Mode", "full"),
        ("Git policy", GIT_POLICIES["user"]),
        ("Legacy stages", legacy_stages),
        ("Legacy waste", legacy_waste),
    ):
        if value and get_field(app, key) is None:
            added.append(f"{key}: {value}")
        elif value:
            app = set_field(app, key, value)
    if KINDS_RE.search(app):
        app = set_kinds(app, ["paper"])
    else:
        added.append(kinds_block(["paper"]))
    if added:
        app = "\n".join([app.rstrip("\n"), "", *added, ""])
    return split(core_template, "template")[0] + app


# ---- the files below pm/ ------------------------------------------------------------


def _kind_template(kind: str) -> Path:
    """The template of a kind file; it may not exist."""
    return TEMPLATE_DIR / "kinds" / f"{kind}.md"


def _pm_dirs(repo_dir: Path, mode: str) -> list[Path]:
    """The folders below pm/ that a repo in this mode has."""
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
    """The folders and the skeleton files that the repo does not have yet."""
    dirs: list[Path] = [d for d in _pm_dirs(repo_dir, mode) if not d.is_dir()]
    files: list[tuple[Path, Path]] = [
        (s, t) for s, t in _pm_skeletons(repo_dir) if not t.exists()
    ]
    return dirs, files


def _create(dirs: list[Path], files: list[tuple[Path, Path]]) -> None:
    """Makes what `_missing` found."""
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
    for src, dst in files:
        dst.parent.mkdir(parents=True, exist_ok=True)
        _write(dst, _read(src))


def _create_kind(repo_dir: Path, kind: str) -> tuple[Path, bool]:
    """The kind file of the repo, and whether it was made now: one that is there stays
    as it is."""
    path: Path = repo_dir / "pm" / "kinds" / f"{kind}.md"
    if path.exists():
        return path, False
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, _read(_kind_template(kind)))
    return path, True


def _config_text(cfg: dict[str, object], pm: str) -> str:
    """The text of pm/config.json with `pm` set, every other key kept."""
    return json.dumps({**cfg, "pm": pm}, indent=2, ensure_ascii=False) + "\n"


# ---- what the commands share --------------------------------------------------------


def _config(repo_dir: Path) -> dict[str, object]:
    """pm/config.json through the ledger's reader; refuses a broken one."""
    try:
        return core.config.read_config(repo_dir)
    except core.model.LedgerError as e:
        raise Stop(str(e)) from None


def _read_agents(repo_dir: Path) -> str:
    """The repo's AGENTS.md; refuses a repo without one."""
    path: Path = repo_dir / "AGENTS.md"
    if not path.exists():
        raise Stop(f"{path} missing; run: init {repo_dir}")
    return _read(path)


def _check_files(repo_dir: Path, local: bool) -> None:
    """Refuses when a file of the user's that rk adds a block to cannot be read."""
    files: list[Path] = [
        repo_dir / name for name in (".gitignore", ".gitattributes", "CLAUDE.md")
    ]
    exclude: Path | None = git.reading.git_exclude_file(repo_dir) if local else None
    if exclude is not None:
        files.append(exclude)
    for path in files:
        try:
            _read_own(path)
        except OSError as e:
            raise Stop(
                f"error: {path} cannot be read ({e.strerror}); nothing was written; "
                "make it a file you can read, or move it away, and run this again"
            ) from None


def _check_untracked(repo_dir: Path, pm: str | None) -> None:
    """Refuses a switch to local while git still has files of pm/."""
    if pm == "local" and git.reading.git_tracked(repo_dir, "pm/"):
        raise Stop(_REFUSAL)


def _claude_code() -> bool:
    """Whether rk runs in Claude Code (the ledger's one detection). CLAUDE.md is its
    file: for no other tool one is made."""
    return core.model._detected() == "claude-code"


def _install_hook(repo_dir: Path) -> None:
    """Installs git's commit hook and prints what it says."""
    for line in git.commits.install_hook(repo_dir):
        print(line)


# ---- rk init ------------------------------------------------------------------------


def _check_init(
    repo_dir: Path, kinds: list[str], mode: str, git_policy: str, pm: str | None
) -> None:
    """Refuses a value rk does not know, and a folder it cannot set up."""
    bad: list[str] = [k for k in kinds if k not in KINDS]
    if bad:
        raise Stop(f"unknown kind(s): {', '.join(bad)}; valid: {', '.join(KINDS)}")
    if mode not in MODES or git_policy not in GIT_POLICIES:
        raise Stop(f"mode must be one of {MODES}, git one of {tuple(GIT_POLICIES)}")
    if pm is not None and pm not in _PM_MODES:
        raise Stop(f"pm must be one of {_PM_MODES}")
    if not repo_dir.is_dir():
        raise Stop(f"{repo_dir} is not a directory")
    target: Path = repo_dir / "AGENTS.md"
    if target.exists():
        raise Stop(f"{target} exists; use: sync {repo_dir}")
    missing: list[str] = [k for k in kinds if not _kind_template(k).exists()]
    if missing:
        raise Stop(f"template missing for kind(s): {', '.join(missing)}")


def _new_agents(kinds: list[str], values: dict[str, str]) -> str:
    """The AGENTS.md of a new repo with these `core.config.core_values`."""
    head, app = split(_read(TEMPLATE_DIR / "AGENTS.md"), "template")
    app = set_field(app, "Mode", values["mode"])
    app = set_git(app, values["git"])
    app = set_tiers(app)  # W7: the template file carries no tier text
    return render_core(head, values) + set_kinds(app, kinds)


def _init_ignore(repo_dir: Path, local: bool) -> str:
    """Writes the blocks that go with the pm mode; the files, as the receipt names
    them."""
    if local:
        excluded: bool = _ensure_exclude(repo_dir)
        return "pm/config.json" + (f", {_EXCL_LABEL}" if excluded else "")
    ensure_gitignore(repo_dir)
    GITATTRIBUTES.refresh(repo_dir / ".gitattributes")
    return ".gitignore, .gitattributes"


def cmd_init(
    repo_dir: Path, kinds: list[str], mode: str, git_policy: str, pm: str | None = None
) -> int:
    """rk init: sets the kit up in a repo that has no AGENTS.md. `pm` None:
    pm/config.json decides (tracked without a file)."""
    try:
        _check_init(repo_dir, kinds, mode, git_policy, pm)
        cfg: dict[str, object] = _config(repo_dir)
        local: bool = (pm or cfg["pm"]) == "local"  # the flag wins over the file
        if git_policy == "integrator" and not local:
            raise Stop(_INTEGRATOR_REFUSAL)
        _check_untracked(repo_dir, pm)
        _check_files(repo_dir, local)
    except Stop as e:
        print(e)
        return e.code
    target: Path = repo_dir / "AGENTS.md"
    values: dict[str, str] = {
        "git": git_policy, "mode": mode, "pm": "local" if local else "tracked"
    }
    text: str = _new_agents(kinds, values)
    _write(target, text)
    dirs, files = _missing(repo_dir, mode)
    _create(dirs, files)
    for k in kinds:
        _create_kind(repo_dir, k)
    if pm is not None and pm != cfg["pm"]:
        _write(repo_dir / "pm" / "config.json", _config_text(cfg, pm))
    written: str = _init_ignore(repo_dir, local)
    if _claude_code():
        COMPACT.refresh(repo_dir / "CLAUDE.md")
        written += ", CLAUDE.md Compact Instructions block"
    print(f"created {target} (template {stamp(text)}), mode {mode}, "
          f"git policy '{GIT_POLICIES[git_policy]}', kinds {', '.join(kinds)}")
    print(f"created pm/ ({len(dirs)} dirs, {len(files)} skeleton files), {written}")
    _install_hook(repo_dir)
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
    if kind not in KINDS:
        raise Stop(f"unknown kind '{kind}'; valid: {', '.join(KINDS)}")
    text: str = _read_agents(repo_dir)
    if is_legacy(text):
        raise Stop(_LEGACY_REFUSAL)
    local: bool = _config(repo_dir)["pm"] == "local"
    head, app = split(text, "repo AGENTS.md")
    kinds: list[str] = active_kinds(app)
    if kind in kinds:
        raise Stop(f"kind '{kind}' already active; nothing to do", 0)
    if not _kind_template(kind).exists():
        raise Stop(f"template missing for kind '{kind}'")
    _check_files(repo_dir, local)
    return head + set_kinds(app, [*kinds, kind]), local


def cmd_add_kind(repo_dir: Path, kind: str) -> int:
    """rk add-kind: one more kind in the appendix, and its file."""
    try:
        text, local = _check_add_kind(repo_dir, kind)
    except Stop as e:
        print(e)
        return e.code
    _write(repo_dir / "AGENTS.md", text)
    path, made = _create_kind(repo_dir, kind)
    if made:
        print(f"created {path}")
    else:
        print(f"{path} exists; kept (run sync to compare with the template)")
    _ensure_ignore(repo_dir, local)
    print(f"kind '{kind}' added to AGENTS.md appendix")
    return 0


# ---- rk upgrade ---------------------------------------------------------------------


def _check_upgrade(repo_dir: Path) -> tuple[str, str]:
    """(the AGENTS.md, the pm mode) of a repo that can be upgraded; refuses one that is
    in full mode already."""
    text: str = _read_agents(repo_dir)
    if is_legacy(text):
        raise Stop(_LEGACY_REFUSAL)
    pm: str = str(_config(repo_dir)["pm"])
    now: dict[str, str] = core.config.appendix_values(split(text, "repo AGENTS.md")[1])
    if now["mode"] == "full":
        raise Stop("already full; nothing to do", 0)
    if now["git"] == "integrator" and pm != "local":  # as init and sync do
        raise Stop(
            f"{_INTEGRATOR_APPENDIX_REFUSAL} (both are flags of: sync {repo_dir})"
        )
    _check_files(repo_dir, pm == "local")
    return text, pm


def cmd_upgrade(repo_dir: Path) -> int:
    """rk upgrade: from light to full mode. The rules above the appendix are written
    anew only when they are the kit's own text of this version, unedited."""
    try:
        text, pm = _check_upgrade(repo_dir)
    except Stop as e:
        print(e)
        return e.code
    head, app = split(text, "repo AGENTS.md")
    app = set_field(app, "Mode", "full")
    template: str = _read(TEMPLATE_DIR / "AGENTS.md")
    ours: bool = stamp(text) == stamp(template) and not _own_lines(template, text)
    if ours:
        values: dict[str, str] = {**core.config.appendix_values(app), "pm": pm}
        head = split(render_core(template, values), "template")[0]
        _unknown_notes(app, values)
    _write(repo_dir / "AGENTS.md", head + app)
    (repo_dir / "pm" / "stages").mkdir(parents=True, exist_ok=True)
    _ensure_ignore(repo_dir, pm == "local")
    print("upgraded to full: Mode: full, pm/stages/ created")
    _install_hook(repo_dir)
    if not ours:
        print("the rules above the appendix are edited or of another kit version: run "
              f"sync {repo_dir} to get the full mode rules")
    return 0


# ---- rk sync ------------------------------------------------------------------------


class Sync:
    """One rk sync. `report` prints file by file what differs and notes the new texts;
    only `write` writes them."""

    def __init__(self, repo_dir: Path, pm: str | None, git_policy: str | None) -> None:
        """Reads the repo; refuses (`Stop`) all that sync refuses before it reports."""
        if pm is not None and pm not in _PM_MODES:
            raise Stop(f"pm must be one of {_PM_MODES}")
        if git_policy is not None and git_policy not in GIT_POLICIES:
            raise Stop(f"git must be one of {tuple(GIT_POLICIES)}")
        self.repo_dir: Path = repo_dir
        self.pm: str | None = pm
        self.git_policy: str | None = git_policy
        self.cfg: dict[str, object] = _config(repo_dir)
        self.agents: str = _read_agents(repo_dir)  # as it is now
        self.legacy: bool = is_legacy(self.agents)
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
        """Refuses a setup that does not go together, a file that cannot be read, and an
        AGENTS.md in which rk's part has no end."""
        if not self.local and self.git_policy == "integrator":
            raise Stop(_INTEGRATOR_REFUSAL)
        # DB-113 F2: the appendix's own policy counts too
        own: str = core.config.appendix_values(self.agents)["git"]
        if not self.local and self.git_policy is None and own == "integrator":
            raise Stop(_INTEGRATOR_APPENDIX_REFUSAL)
        _check_untracked(self.repo_dir, self.pm)
        _check_files(self.repo_dir, self.local)
        if not self.legacy and not _appendix_at(self.agents):
            raise Stop(  # DB-98 (D-202): no adoption of an unstamped file
                f"error: {self.repo_dir / 'AGENTS.md'} has no '{APPENDIX}' heading "
                "(and no paper-playbook stamp), so rk cannot tell the rules it owns "
                f"from yours. Add a line '{APPENDIX}' by hand above your own project "
                "rules, then run sync again. Nothing was written."
            )

    def report(self) -> bool:
        """Prints what differs from the kit; whether there is something to write."""
        new: str = self._agents_md()
        self._kind_files(active_kinds(split(new, "repo AGENTS.md")[1]))
        if self.pm is not None and self.pm != self.cfg["pm"]:
            path: Path = self.repo_dir / "pm" / "config.json"
            self.writes[path] = _config_text(self.cfg, self.pm)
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
        template: str = _read(TEMPLATE_DIR / "AGENTS.md")
        print(f"template stamp: {stamp(template)}  repo stamp: {stamp(self.agents)}")
        extra: str = ""
        if self.legacy:
            new: str = self._migrated(template)
            paper: Path = _kind_template("paper")  # its rules stood in the old core
            extra = _read(paper) if paper.exists() else ""
        else:
            new = merge(template, self.agents)
        # against every part of the template, not only those of this setup
        self.drops += [
            ("AGENTS.md", ln) for ln in _own_lines(template, self.agents, extra=extra)
        ]
        if self.git_policy is not None:
            head, app = split(new, "repo AGENTS.md")
            new = head + set_git(app, self.git_policy)
        values: dict[str, str] = {
            **core.config.appendix_values(new),
            "pm": "local" if self.local else "tracked",
        }
        new = merge(render_core(template, values), new)
        _unknown_notes(split(new, "repo AGENTS.md")[1], values)
        if new != self.agents:
            self.writes[self.repo_dir / "AGENTS.md"] = new
            print(f"\n== AGENTS.md ==\n{_diff(self.agents, new, 'AGENTS.md')}")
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
            if not _kind_template(k).exists():
                print(f"\n== {rel} == no template for kind '{k}'; skipped")
                continue
            template: str = _read(_kind_template(k))
            if not path.exists():
                self.writes[path] = template
                print(f"\n== {rel} == new file ({len(template.splitlines())} lines)")
                continue
            old: str = _read(path)
            new: str = merge(template, old, f"kind:{k}")
            self.drops += [(rel, ln) for ln in _own_lines(template, old, f"kind:{k}")]
            if new != old:
                self.writes[path] = new
                print(f"\n== {rel} == stamps {stamp(old)} -> {stamp(template)}")
                print(_diff(old, new, rel))

    def _exclude_file(self) -> None:
        """Local-only pm/: the block in git's exclude file."""
        state: _Exclude | None = _exclude_state(self.repo_dir)
        if state is None:
            print(f"\n{_NO_GIT}")
        elif state.new != state.old:
            self.exclude = state.path
            self.writes[state.path] = state.new
            print(f"\n== {_EXCL_LABEL} == research-kit block added/refreshed")
        for name in (".gitignore", ".gitattributes"):  # only to find a 0.2.5 block
            if (GI_START in _read_own(self.repo_dir / name).splitlines()
                    and git.reading.git_tracked(self.repo_dir, name)):
                print(f"\nnote: {name} holds a research-kit block; remove it by hand")

    def _git_files(self) -> None:
        """Tracked pm/: the blocks in .gitignore and .gitattributes."""
        path: Path = self.repo_dir / ".gitignore"
        old: str = _read_own(path)
        new: str = GITIGNORE.text(old)
        if new != old:
            self.writes[path] = new
            print("\n== .gitignore == research-kit block added/refreshed")
        path = self.repo_dir / ".gitattributes"
        old = _read_own(path)
        new = GITATTRIBUTES.text(old)
        if new != old:
            self.writes[path] = new
            print(f"\n== .gitattributes == research-kit block (ledger merge=union)\n"
                  f"{_diff(old, new, '.gitattributes')}")
        if self.pm == "tracked" and self.cfg["pm"] == "local":  # the switch back
            state: _Exclude | None = _exclude_state(self.repo_dir)
            if state is not None and state.has_block:
                print(f"\nnote: {_EXCL_LABEL} holds a research-kit block; "
                      "remove it by hand")

    def _claude_md(self) -> None:
        """CLAUDE.md: the README's new path, then the Compact Instructions block. An
        existing file is repointed under any harness, since the migration is written
        once (T6 m1)."""
        old: str = _read_own(self.claude)
        new: str = repoint_paper_readme(old) if self.legacy else old
        if new != old:
            self.pointer = new
            print(f"\n== CLAUDE.md == pointer {LEGACY_README} -> {NEW_README}\n"
                  f"{_diff(old, new, 'CLAUDE.md')}")
        new = COMPACT.text(old) if _claude_code() else old
        if new != old:
            self.compact = True
            print("\n== CLAUDE.md == Compact Instructions block\n"
                  f"{_diff(old, new, 'CLAUDE.md')}")

    def _skeleton(self, mode: str) -> None:
        """The folders and files below pm/ that are missing."""
        self.dirs, self.files = _missing(self.repo_dir, mode)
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
        _create(self.dirs, self.files)
        if self.pointer is not None:
            _write(self.claude, self.pointer)  # every other line stays identical
            print("wrote CLAUDE.md (pointer)")
        if self.compact:
            COMPACT.refresh(self.claude)
            print("wrote CLAUDE.md")
        for path, content in self.writes.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            _write(path, content)
            print("wrote", _EXCL_LABEL if path == self.exclude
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
    except Stop as e:
        print(e)
        return e.code
    changed: bool = sync.report()
    hook, hook_path = git.commits.hook_state(repo_dir)
    if not write and hook == "missing":
        print("commit hook: missing (--write installs it)")
    elif not write and hook == "foreign":  # nothing --write can do: no change
        print(git.commits.foreign_line(hook_path))
    if not changed and hook != "missing":
        if write:
            _install_hook(repo_dir)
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
    _install_hook(repo_dir)
    return 0


# ---- rk global-rules ----------------------------------------------------------------


def cmd_global_rules(claude_md: Path, write: bool) -> int:
    """Team-roles block in the global CLAUDE.md; dry run unless `write`."""
    old: str = _read_own(claude_md)
    new: str = GLOBAL_RULES.text(old)
    if new == old:
        print("up to date")
    elif write:
        GLOBAL_RULES.refresh(claude_md)
        print(f"wrote {claude_md}")
    else:
        diff: str = _diff(old, new, str(claude_md))
        print(f"{diff}\n\ndry run; rerun with --write to apply")
    return 0
