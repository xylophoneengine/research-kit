"""The tiers of the team roles: the model of each, as the appendix of AGENTS.md
names them.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from research_kit.scripts import constants, kit

# ---- the tiers of the team roles ----------------------------------------------------

# W7 (D-415): one appendix line per team role, `Tier <role>: <cli>, <model>, effort
# <effort>` (arch4 I6). A role without a valid line takes its default, so a repo
# synced from 0.3.1 needs no lines; `rk sync` keeps the repo's lines and adds none,
# `rk init` writes the defaults (set_tiers).
TIER_DEFAULTS: dict[str, tuple[str, str]] = {  # role: (model, effort), D-724
    "junior": ("sonnet", "medium"),
    "senior": ("opus", "medium"),
    "expert": ("opus", "high"),
    "architect": ("opus", "xhigh"),
    "critic": ("opus", "xhigh"),
}
TIER_CLI: str = "claude"
TIER_CLI_OF: dict[str, str] = {
    "claude-code": "claude", "codex": "codex", "opencode": "opencode", "vibe": "vibe",
}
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
    model, effort = TIER_DEFAULTS[role]
    return (TIER_CLI, model, effort), (
        f"the default ({TIER_CLI}, {model}, effort {effort}) is used"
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
    for line in kit.files.field_re(f"Tier {role}").finditer(appendix):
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
        tier_line(r, TIER_CLI, *default)
        for r, default in TIER_DEFAULTS.items()
        if kit.files.get_field(appendix, f"Tier {r}") is None
    )
    if not new:
        return appendix
    at: re.Match[str] | None = re.search(
        r"^Git policy:.*\n(?:Integrator:.*\n)?", appendix, re.M
    )
    if at is None:
        return kit.files.add_lines(appendix, new)
    return f"{appendix[: at.end()]}{new}\n{appendix[at.end() :]}"


def repo_tier(repo: Path, role: str, harness: str = "none") -> tuple[str, str, str]:
    """`tier_of` for the AGENTS.md of `repo` (the defaults without a readable one);
    a warning goes to stderr."""
    try:
        app: str = kit.files.split(
            kit.files.read(repo / "AGENTS.md"), "repo AGENTS.md"
        )[1]
    except (OSError, UnicodeDecodeError, SystemExit):  # no file, or no appendix
        app = ""
    tier, warn = tier_of(app, role, harness)
    if warn:
        print(warn, file=sys.stderr)
    return tier
