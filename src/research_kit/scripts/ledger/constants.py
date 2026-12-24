"""Fixed values of the ledger store that another file uses.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import re
import sys

# ---- the files of a repo -------------------------------------------------------------
LEDGER_REL: str = "pm/ledger.jsonl"
STATUS_REL: str = "pm/STATUS.md"
STAGE_RECORD: str = "LEDGER.md"  # in the stage folder, written by stage-close
CONFIG_REL: str = "pm/config.json"
WASTE_DIRS: tuple[str, ...] = ("pm/waste/", "WASTE/")


# ---- types, statuses and fields ------------------------------------------------------
BUILTIN_TYPES: dict[str, str] = {
    "task": "T",
    "decision": "D",
    "deferred": "DF",
    "fetch": "F",
    "debt": "DB",
    "handoff": "H",
    "stage": "S",
    "event": "E",  # D-641; `known_types`: a project's own declaration wins
}
STATUSES: tuple[str, ...] = (
    "open", "running", "staged", "done", "dropped", "superseded", "planned",
    "shelved",
)
OPEN_STATUSES: tuple[str, ...] = ("open", "running", "staged")  # not done
STAGE_FIELDS: tuple[str, ...] = (  # why a stage was opened, what came of it
    "why", "why_by", "why_from", "result", "result_by", "result_check", "check_by",
    "turns", "unchecked", "signed_off", "corrections",
)


# ---- ids and names -------------------------------------------------------------------
ID_RE: re.Pattern[str] = re.compile(r"^([A-Z]{1,3})-([1-9][0-9]*)$")
ANY_ID_RE: re.Pattern[str] = re.compile(r"\b[A-Z]{1,3}-[1-9][0-9]*\b")
NAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_.-]+\Z")
STAGE_RE: re.Pattern[str] = re.compile(
    r"^[0-9]{2,}[a-z]?-[a-z][a-z0-9]*-[A-Za-z0-9_.-]+$"
)
PLAN_RE: re.Pattern[str] = re.compile(r"^[a-z][a-z0-9]*-[A-Za-z0-9_.-]+$")
PLAN_FORM: str = "<kind>-<topic>, e.g. paper-scan"
# names the git reads of rk take (branch, base): no option, no space (DB-89)
GITNAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]*\Z")
HASH_RE: re.Pattern[str] = re.compile(r"^[0-9a-fA-F]{4,40}\Z")  # $ takes a \n
ON_HEX: int = 8  # of the 16 digits of a line key, what `on` holds of it


# ---- limits --------------------------------------------------------------------------
TITLE_MAX: int = 160
TITLE_CUT: str = (
    f"note: title cut to {TITLE_MAX} chars; full text kept in the note"
)
LINE_MAX: int = 80
RESULT_MAX: int = 5  # sentences of a result
TURNS_MAX: int = 7
GROUP_CAP: int = 20


# ---- Windows -------------------------------------------------------------------------
WINDOWS: bool = sys.platform == "win32"  # tests set it to run the Windows paths
WIN_POLL_S: float = 0.05  # wait between tries: for the lock, a replace on Windows


# ---- half characters -----------------------------------------------------------------
# A half character: what json reads from a cut emoji, and Python from a byte on the
# command line that is not UTF-8. No file and no terminal takes it.
HALF_RE: re.Pattern[str] = re.compile("[\ud800-\udfff]")
HALF_LINE_RE: re.Pattern[bytes] = re.compile(rb"\\u[dD][89a-fA-F]")  # or an emoji


# ---- the rule files ------------------------------------------------------------------
# stamp on line 1 of AGENTS.md and kind files (rk.py sync reads the same)
STAMP_RE: re.Pattern[str] = re.compile(
    r"<!-- (?:research-kit|research-kit-kind \S+|paper-playbook): (\S+) -->"
)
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


# ---- texts of the commands -----------------------------------------------------------
NOT_RECORDED: str = "not recorded then"  # a field an older kit or an import lacks
NOT_CHECKED: str = "done, not checked"  # D-639: finished without --checked
SID_NAMES: str = (  # messages
    "RK_SESSION_ID, OPENCODE_SESSION_ID, CODEX_THREAD_ID or CLAUDE_CODE_SESSION_ID"
)
NOTE_KEYS: str = (  # ready to paste once filled in
    '--note "DELIVERABLE: <artifact at exact path> NOT IN SCOPE: <what to leave '
    'alone> CHECK: <command or none>"'
)
NO_DESC: str = (
    "an entry needs --desc: full sentences for a human reader (what, why, which "
    "files in words); --note stays the agent trace"
)
ONCE: str = "give one ID, and run the command once per ID"  # DB-285: the way out
ONE_ID: dict[str, str] = {
    "--desc": f"--desc describes one entry: {ONCE}",
    "--commit": f"--commit names the work of one entry: {ONCE}",
}
THEN_FORMS: str = (  # D-636: what follows from a decision, one of three
    'the entries that carry it out (T-5,DB-3), "later:<where it goes on>" or '
    '"nothing:<why>"; --then-task "<title>" makes a task'
)


# ---- commands ------------------------------------------------------------------------
COMMANDS: frozenset[str] = frozenset(
    {
        "add", "start", "close", "drop", "shelve", "reopen", "set", "supersede",
        "list", "show", "search", "recent", "render", "stage-close", "brief-check",
        "import", "doctor", "reref", "stage-open", "stage-rename", "staged", "land",
        "stage-claim", "stage-unclaim", "stage-sessions", "token", "teardown",
        "stage-result",
    }
)
