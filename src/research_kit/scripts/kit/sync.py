"""Installing and syncing the kit's files in a repo: rk init, add-kind,
upgrade, sync and global-rules; the templates, the appendix and the stamps.
"""

from __future__ import annotations

import difflib
import itertools
import json
import os
import re
import sys
from pathlib import Path

from research_kit.scripts import ledger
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


def _install_hook(repo_dir: Path) -> None:
    for line in git.commits.install_hook(repo_dir):
        print(line)


def _harness() -> str:
    """The detected harness (ledger.core.model's one detection, `_detected`)."""
    return core.model._detected()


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
    exclude: Path | None = git.reading.git_exclude_file(repo_dir) if local else None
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
    m: re.Match[str] | None = ledger.constants.STAMP_RE.search(text)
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
        ln
        for ln in dropped_lines(template, repo, name, extra)
        if not ledger.constants.STAMP_RE.search(ln)
        and not ledger.constants.WRITTEN_RE.fullmatch(ln)
    ]


def render_core(template: str, values: dict[str, str]) -> str:
    """The core template for a repo with these `core.config.core_values`: its parts
    (`agents.guide.select_setup`) and the common text; line 2 says which values the text
    was written for."""
    from research_kit.scripts import agents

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


def set_git(appendix: str, policy: str) -> str:
    """`Git policy:` set to `policy`; for integrator also an `Integrator:` line
    below it when the appendix has none (D-155)."""
    value: str = GIT_POLICIES[policy]
    if policy == "integrator" and get_field(appendix, "Integrator") is None:
        value += f"\nIntegrator: {INTEGRATOR}"
    return set_field(appendix, "Git policy", value)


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
    '', ''): the tool picks the model (constants.NO_TIER). For vibe the model field
    is the name of an agent file (`config_name`). One warning line at most: a
    malformed line's, else (DB-243) the first skipped well-formed line whose cli no
    harness uses; a known cli of another harness is silent."""
    from research_kit.scripts import constants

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
    no_tier: dict[str, str] = constants.NO_TIER  # one source of the two texts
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
    path: Path | None = git.reading.git_exclude_file(repo_dir)
    prefix: str | None = git.reading.git_prefix(repo_dir)  # anchors the lines (D-76)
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
        return core.config.read_config(repo_dir)
    except core.model.LedgerError as e:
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
    if pm == "local" and git.reading.git_tracked(repo_dir, "pm/"):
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
    now: dict[str, str] = core.config.appendix_values(app)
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
        values: dict[str, str] = {
            **core.config.appendix_values(app),
            "pm": str(cfg["pm"]),
        }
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
    app_policy: str = core.config.appendix_values(repo)["git"]
    if not local and git_policy == "integrator":
        print(_INTEGRATOR_REFUSAL)
        return 1
    if not local and git_policy is None and app_policy == "integrator":
        print(_INTEGRATOR_APPENDIX_REFUSAL)
        return 1
    if pm == "local" and git.reading.git_tracked(repo_dir, "pm/"):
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
        **core.config.appendix_values(new), "pm": "local" if local else "tracked"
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
                    and git.reading.git_tracked(repo_dir, name)):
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
            old_excl: Path | None = git.reading.git_exclude_file(repo_dir)
            prefix: str | None = git.reading.git_prefix(repo_dir)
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

    hook, hook_path = git.commits.hook_state(repo_dir)
    if not write and hook == "missing":
        print("commit hook: missing (--write installs it)")
    elif not write and hook == "foreign":  # nothing --write can do: no change
        print(git.commits.foreign_line(hook_path))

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
