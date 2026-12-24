"""The kit's files in a repo, read and written: the part of the kit and the user's
appendix, the fields of the appendix, the marked blocks in the user's own files.

A file is the kit's down to the appendix heading, and the user's below it. In a file
that is all the user's (.gitignore, CLAUDE.md) the kit owns one marked `Block`.
"""

from __future__ import annotations

import difflib
import itertools
import re
import sys
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import agents, ledger
from research_kit.scripts.ledger import core, git

TEMPLATE_DIR: Path = Path(__file__).resolve().parents[2] / "template"
APPENDIX: str = "## Project appendix"
KINDS: tuple[str, ...] = ("paper", "software", "reverse-eng", "experiment", "thesis")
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
