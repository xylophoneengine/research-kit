"""Config, and the stamps of the rule files.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from research_kit.scripts import ledger

# names the git reads of rk take (branch, base): no option, no space (DB-89)
GITNAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*\Z")
TEMPLATE_DIR: Path = ledger.model.SCRIPT.parents[2] / "template"
# stamp on line 1 of AGENTS.md and kind files (rk.py sync reads the same)
STAMP_RE: re.Pattern[str] = re.compile(
    r"<!-- (?:research-kit|research-kit-kind \S+|paper-playbook): (\S+) -->"
)


def _line1_stamp(path: Path) -> str | None:
    try:
        with path.open(encoding="utf-8") as fh:
            first: str = fh.readline()
    except (OSError, UnicodeDecodeError):
        return None
    m: re.Match[str] | None = STAMP_RE.search(first)
    return m.group(1) if m else None


def rule_stamps(repo: Path) -> dict[str, str]:
    """Stamp on line 1 of AGENTS.md and of each pm/kinds/*.md, by repo path."""
    kinds: Path = repo / "pm" / "kinds"
    files: list[Path] = [
        repo / "AGENTS.md", *(sorted(kinds.glob("*.md")) if kinds.is_dir() else [])
    ]
    return {
        p.relative_to(repo).as_posix(): s
        for p in files if (s := _line1_stamp(p)) is not None
    }


def stamps_behind(repo: Path) -> list[tuple[str, str, str]]:
    """(repo file, its stamp, kit template stamp) for each file behind the kit."""
    out: list[tuple[str, str, str]] = []
    for rel, have in rule_stamps(repo).items():
        tpl: Path = TEMPLATE_DIR / (
            "AGENTS.md" if rel == "AGENTS.md" else f"kinds/{Path(rel).name}"
        )
        want: str | None = _line1_stamp(tpl)
        if want is not None and have < want:  # stamps: YYYY-MM-DD + letter
            out.append((rel, have, want))
    return out


def rules_behind(repo: Path) -> list[str]:
    """One line per rule file `rk sync` would mend: behind the kit's stamp, or an
    AGENTS.md whose line 2 names another setup than the repo's (`core_values`)."""
    behind: list[tuple[str, str, str]] = stamps_behind(repo)
    out: list[str] = [f"{rel} {have}, kit {want}" for rel, have, want in behind]
    if any(rel == "AGENTS.md" for rel, _, _ in behind):
        return out
    try:
        with (repo / "AGENTS.md").open(encoding="utf-8") as fh:
            fh.readline()
            line2: str = fh.readline().rstrip("\n")
    except (OSError, UnicodeDecodeError):
        return out
    m: re.Match[str] | None = WRITTEN_RE.fullmatch(line2)
    if m is None:  # written by an older kit (its stamp says so), or by hand
        return out
    have_of: dict[str, str] = dict(zip(CORE_AXES, m.groups()))
    now: dict[str, str] = core_values(repo)
    off: list[str] = [  # a broken pm/config.json (pm "") is a finding of its own
        f"{axis}={now[axis] or '?'} (written for {have_of[axis]})"
        for axis in CORE_AXES
        if (now[axis] or "all") != have_of[axis] and (now[axis] or axis != "pm")
    ]
    return ([f"AGENTS.md does not fit {', '.join(off)}"] if off else []) + out


# the axes of the parts of the core AGENTS.md and their part names (rk.py render_core)
CORE_AXES: dict[str, tuple[str, ...]] = {
    "git": ("user", "orchestrator", "integrator"),
    "mode": ("full", "light"),
    "pm": ("tracked", "local"),
}
# line 2 of a written AGENTS.md: the values it was written for, `all` for one the kit
# did not know
WRITTEN_RE: re.Pattern[str] = re.compile(
    "<!-- rk:written-for " + " ".join(rf"{axis}=(\S+)" for axis in CORE_AXES) + " -->"
)


def written_for(values: dict[str, str]) -> str:
    """Line 2 of an AGENTS.md written for `values` (`core_values`)."""
    pairs: str = " ".join(f"{axis}={values[axis] or 'all'}" for axis in CORE_AXES)
    return f"<!-- rk:written-for {pairs} -->"


# the appendix lines that choose the parts of the core AGENTS.md (the first of each
# key counts, as in rk.py get_field; words after the value are the user's remark)
_POLICY_RE: re.Pattern[str] = re.compile(
    r"^Git policy:[ \t]*(user|orchestrator|integrator) commits\b"
)
_MODE_RE: re.Pattern[str] = re.compile(r"^Mode:[ \t]*(full|light)\b")


def appendix_values(text: str) -> dict[str, str]:
    """The `git` and `mode` part names an AGENTS.md text names below its appendix
    heading; "" for a missing line or a value the kit does not know."""
    out: dict[str, str] = {"git": "", "mode": ""}
    app: str = re.split(r"^## Project appendix", text, maxsplit=1, flags=re.M)[-1]
    if app == text:  # no heading: nothing is the repo's own
        return out
    for axis, key, pat in (
        ("git", "Git policy:", _POLICY_RE), ("mode", "Mode:", _MODE_RE)
    ):
        line: str = next((x for x in app.splitlines() if x.startswith(key)), "")
        m: re.Match[str] | None = pat.match(line)
        out[axis] = m.group(1) if m else ""
    return out


def core_values(repo: Path) -> dict[str, str]:
    """The repo's values on the three axes of the core AGENTS.md: `git` (user,
    orchestrator, integrator), `mode` (full, light), `pm` (local, tracked); "" for
    one that is missing, unknown or unreadable. A linked worktree without its own
    AGENTS.md (pm/ local only) reads the main checkout's, as `read_config` does."""
    path: Path = repo / "AGENTS.md"
    if not path.is_file():
        path = ledger.model._main_checkout(repo) / "AGENTS.md"
    try:
        text: str = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    try:
        pm: str = str(read_config(repo)["pm"])
    except ledger.model.LedgerError:
        pm = ""
    return {**appendix_values(text), "pm": pm}


_CONFIG_REL: str = "pm/config.json"


def read_config(repo: Path) -> dict[str, object]:
    """The object of pm/config.json with `pm` always set ("tracked" without the
    file or key); a linked worktree without the file reads its main checkout's
    (`_main_checkout`). The only reader of the file; no git, no write."""
    try:
        raw: bytes = (repo / _CONFIG_REL).read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        main: Path = ledger.model._main_checkout(repo)
        if main == repo:
            return {"pm": "tracked"}
        try:
            return read_config(main)
        # name the file read: the main checkout's (DB-68)
        except ledger.model.LedgerError as e:
            msg: str = str(e).removeprefix(_CONFIG_REL)
            raise ledger.model.LedgerError(f"{main / _CONFIG_REL}{msg}") from None
    except OSError:  # a folder, no permission: as unreadable JSON
        raw = b""
    try:
        obj: object = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, nested too deep
        obj = None
    if not isinstance(obj, dict):
        raise ledger.model.LedgerError(f"{_CONFIG_REL}: not a JSON object")
    cfg: dict[str, object] = obj
    cfg.setdefault("pm", "tracked")
    if cfg["pm"] not in ("local", "tracked"):
        raise ledger.model.LedgerError(
            f'{_CONFIG_REL}: "pm" must be "local" or "tracked"'
        )
    base: object = cfg.get("base", "main")  # the branch rk staged/land diff against
    if not (isinstance(base, str) and GITNAME_RE.match(base)):
        raise ledger.model.LedgerError(f'{_CONFIG_REL}: "base" must be a branch name')
    return cfg


def sandbox_off(start: Path) -> bool:
    """D-692: pm/config.json of the repo around `start` says "sandbox": "off". Always
    the main checkout's file, never the copy in a linked worktree, which its teammate
    can write. No repo, no main checkout with a ledger, a .git file that names no
    folder, a broken file or any other value: False (rk run sandboxes, the
    teammate-line rule holds)."""
    try:
        repo: Path = ledger.model.find_repo(start)
        git: Path = repo / ".git"
        if git.is_file():
            text: str = git.read_text(encoding="utf-8", errors="replace")
            gitdir: Path = repo / text.partition("gitdir:")[2].strip()
            if gitdir.parent.name == "worktrees" or not gitdir.is_dir():
                return False  # its main checkout has no ledger (_main_checkout)
        return read_config(repo).get("sandbox") == "off"
    except (ledger.model.LedgerError, OSError):
        return False
