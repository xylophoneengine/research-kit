"""What this project has set: pm/config.json, and the types of its entries."""

from __future__ import annotations

import difflib
import json
import re
import string
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import project

TEMPLATE_DIR: Path = ledger.errors.SCRIPT.parents[2] / "template"

# the appendix lines that choose the parts of the core AGENTS.md (the first of each
# key counts, as in rk.py get_field; words after the value are the user's remark):
# axis -> (key, the line with a value the kit knows)
APPENDIX: dict[str, tuple[str, re.Pattern[str]]] = {
    "git": (
        "Git policy:",
        re.compile(r"^Git policy:[ \t]*(user|orchestrator|integrator) commits\b"),
    ),
    "mode": ("Mode:", re.compile(r"^Mode:[ \t]*(full|light)\b")),
}


# ---- the stamps of the rule files ---------------------------------------------------
def _line1_stamp(path: Path) -> str | None:
    """The stamp on line 1 of a rule file; None without one, or when the file cannot be
    read."""
    try:
        with path.open(encoding="utf-8") as fh:
            first: str = fh.readline()
    except (OSError, UnicodeDecodeError):
        return None
    m: re.Match[str] | None = ledger.constants.STAMP_RE.search(first)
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
    m: re.Match[str] | None = ledger.constants.WRITTEN_RE.fullmatch(line2)
    if m is None:  # written by an older kit (its stamp says so), or by hand
        return out
    have_of: dict[str, str] = dict(zip(ledger.constants.CORE_AXES, m.groups()))
    now: dict[str, str] = core_values(repo)
    off: list[str] = [  # a broken pm/config.json (pm "") is a finding of its own
        f"{axis}={now[axis] or '?'} (written for {have_of[axis]})"
        for axis in ledger.constants.CORE_AXES
        if (now[axis] or "all") != have_of[axis] and (now[axis] or axis != "pm")
    ]
    return ([f"AGENTS.md does not fit {', '.join(off)}"] if off else []) + out


def written_for(values: dict[str, str]) -> str:
    """Line 2 of an AGENTS.md written for `values` (`core_values`)."""
    pairs: str = " ".join(
        f"{axis}={values[axis] or 'all'}" for axis in ledger.constants.CORE_AXES
    )
    return f"<!-- rk:written-for {pairs} -->"


# ---- the values the rules are written for -------------------------------------------
def appendix_values(text: str) -> dict[str, str]:
    """The `git` and `mode` part names an AGENTS.md text names below its appendix
    heading; "" for a missing line or a value the kit does not know."""
    out: dict[str, str] = dict.fromkeys(APPENDIX, "")
    app: str = re.split(r"^## Project appendix", text, maxsplit=1, flags=re.M)[-1]
    if app == text:  # no heading: nothing is the repo's own
        return out
    for axis, (key, pat) in APPENDIX.items():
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
        path = project.place.main_checkout(repo) / "AGENTS.md"
    try:
        text: str = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    try:
        pm: str = str(read_config(repo)["pm"])
    except ledger.errors.LedgerError:
        pm = ""
    return {**appendix_values(text), "pm": pm}


def rk_commits(repo: Path) -> bool:
    """Whether the agent commits in `repo`, by rk commit; without a line rk knows,
    `user commits` holds (AGENTS.md)."""
    return core_values(repo)["git"] in ("orchestrator", "integrator")


# ---- pm/config.json -----------------------------------------------------------------
def read_config(repo: Path) -> dict[str, object]:
    """The object of pm/config.json with `pm` always set ("tracked" without the
    file or key); a linked worktree without the file reads its main checkout's
    (`main_checkout`). The only reader of the file; no git, no write. Refuses a file
    that is broken or has a value rk does not know."""
    try:
        raw: bytes = (repo / ledger.constants.CONFIG_REL).read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return _main_config(repo)
    except OSError:  # a folder, no permission: as unreadable JSON
        raw = b""
    return _checked_config(raw)


def _main_config(repo: Path) -> dict[str, object]:
    """The config of the main checkout of `repo`, which has no file of its own; the
    default when it is the main checkout itself."""
    main: Path = project.place.main_checkout(repo)
    if main == repo:
        return {"pm": "tracked"}
    try:
        return read_config(main)
    # name the file read: the main checkout's (DB-68)
    except ledger.errors.LedgerError as e:
        msg: str = str(e).removeprefix(ledger.constants.CONFIG_REL)
        raise ledger.errors.LedgerError(
            f"{main / ledger.constants.CONFIG_REL}{msg}"
        ) from None


def _checked_config(raw: bytes) -> dict[str, object]:
    """The config in the text `raw` of the file, as `read_config` gives it."""
    try:
        obj: object = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, nested too deep
        obj = None
    if not isinstance(obj, dict):
        raise ledger.errors.LedgerError(
            f"{ledger.constants.CONFIG_REL}: not a JSON object"
        )
    cfg: dict[str, object] = obj
    cfg.setdefault("pm", "tracked")
    if cfg["pm"] not in ("local", "tracked"):
        raise ledger.errors.LedgerError(
            f'{ledger.constants.CONFIG_REL}: "pm" must be "local" or "tracked"'
        )
    base: object = cfg.get("base", "main")  # the branch rk staged/land diff against
    if not (isinstance(base, str) and ledger.constants.GITNAME_RE.match(base)):
        raise ledger.errors.LedgerError(
            f'{ledger.constants.CONFIG_REL}: "base" must be a branch name'
        )
    return cfg


def sandbox_off(start: Path) -> bool:
    """D-692: pm/config.json of the repo around `start` says "sandbox": "off". Always
    the main checkout's file, never the copy in a linked worktree, which its teammate
    can write. No repo, no main checkout with a ledger, a .git file that names no
    folder, a broken file or any other value: False (rk run sandboxes, the
    teammate-line rule holds)."""
    try:
        repo: Path = project.place.find_repo(start)
        top: Path | None = project.place.checkout(repo)
        if top is not None and not (top / ".git").is_dir():
            git: Path | None = project.place.git_folder(top)
            if git is None or git.parent.name == "worktrees" or not git.is_dir():
                return False  # a worktree's copy: find_repo gave no main checkout
        return read_config(repo).get("sandbox") == "off"
    except (ledger.errors.LedgerError, OSError):
        return False

TYPE_DECL_RE: re.Pattern[str] = re.compile(
    r"^<!-- rk:type ([a-z][a-z0-9-]*) ([A-Z]{1,3}) -->$"
)


# ---- the types of entries -----------------------------------------------------------
def _declared(repo: Path) -> list[tuple[str, str]]:
    """(FILE:LINE, line) of each `<!-- rk:type ...` line in pm/kinds/."""
    kinds: Path = repo / "pm" / "kinds"
    found: list[tuple[str, str]] = []
    for path in sorted(kinds.glob("*.md")) if kinds.is_dir() else []:
        rel: str = path.relative_to(repo).as_posix()
        try:
            text: str = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise ledger.errors.LedgerError(
                f"{rel}: not UTF-8 text; save it as UTF-8"
            ) from None
        found += [
            (f"{rel}:{n}", line)
            for n, line in enumerate(text.splitlines(), 1)
            if line.startswith("<!-- rk:type")
        ]
    return found


def own_event(repo: Path) -> str:
    """Where the project declares a type `event` itself ("FILE:LINE declares ..."),
    "" when it does not. That is an ordinary type of its own, and rk's event (D-641)
    does not exist there. A file in pm/kinds/ that cannot be read: nothing counts as
    declared (whoever needs the types gets the error from `known_types`)."""
    try:
        lines: list[tuple[str, str]] = _declared(repo)
    except (OSError, ledger.errors.LedgerError):  # LedgerError: not UTF-8
        return ""
    for where, line in lines:
        if line.startswith("<!-- rk:type event "):
            return f"{where} declares {line.rstrip()}"
    return ""


def known_types(repo: Path) -> dict[str, str]:
    """Builtin types plus `<!-- rk:type <name> <PREFIX> -->` lines in pm/kinds/. A
    project may use the name `event` and the prefix E for itself, as before rk had
    them: rk's event then gives way, or takes the prefix EV."""
    types: dict[str, str] = {
        k: v for k, v in ledger.constants.BUILTIN_TYPES.items() if k != "event"
    }
    for where, line in _declared(repo):
        m: re.Match[str] | None = TYPE_DECL_RE.match(line.rstrip())
        if m is None:
            raise ledger.errors.LedgerError(
                f"{where}: malformed type declaration {line.strip()!r}; "
                "want <!-- rk:type <name> <PREFIX> -->"
            )
        name, prefix = m.group(1), m.group(2)
        if name in types or prefix in types.values():
            raise ledger.errors.LedgerError(
                f"{where}: type '{name}' or prefix '{prefix}' already in use"
            )
        types[name] = prefix
    if "event" not in types:
        free: list[str] = [ledger.constants.BUILTIN_TYPES["event"], "EV"]
        free += [f"EV{c}" for c in string.ascii_uppercase]
        types["event"] = next(p for p in free if p not in types.values())
    return types


def check_type(name: str, types: dict[str, str]) -> str:
    """`name` when it is one of `types`; else refuses it and names the closest one."""
    if name in types:
        return name
    close: list[str] = difflib.get_close_matches(name, list(types), n=1)
    hint: str = f"; did you mean '{close[0]}'?" if close else ""
    raise ledger.errors.LedgerError(
        f"unknown type '{name}'; known: {', '.join(types)}{hint}"
    )
