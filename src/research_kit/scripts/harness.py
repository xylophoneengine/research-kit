"""rk caps and the verb line: which agent tool rk runs in (W6, D-412).

One capability file per tool, src/research_kit/adapters/<harness>.json (I1): the six
verbs (ASK, SPAWN, MESSAGE, ROSTER, DONE, WAIT) with a short name and a form, and the
five guards with the hook event that enforces each, or null for advisory. Detection is
the agent axis only: RK_HARNESS, else VIBE_SESSION (vibe), else OPENCODE_SESSION_ID
(opencode), else CODEX_THREAD_ID (codex), else CLAUDE_CODE_SESSION_ID (claude-code),
else none. The hook module never reads these files (arch4 R5): `guards.*.event` says
what the hook does, test_caps.py compares it with the hook's EVENTS.

Ceiling of the order (S31): a Vibe or opencode shell carries every variable it
inherited, so vibe goes first, then opencode. A Codex or Claude Code session started
from an opencode shell then detects as opencode in CLI texts and stamps its own rk
writes with the inherited OPENCODE_SESSION_ID; one started from a Vibe shell detects as
vibe and takes the Vibe session's id (rk.py main). The hooks set RK_HARNESS and hand
their own session id in RK_SESSION_ID, so hook-run rk and every guard are right.
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from research_kit.scripts import constants

ADAPTERS: Path = Path(__file__).resolve().parents[1] / "adapters"
GUARDS: tuple[str, ...] = (
    "delete", "ledger", "brief", "teammate-line", "report-name"
)
GUARD_EVENTS: tuple[str, ...] = ("pre-tool",)  # the hook events a guard may name
NAME_RE: re.Pattern[str] = re.compile(r"[a-z0-9-]+")
SHORT_RE: re.Pattern[str] = re.compile(r"[A-Za-z0-9._:/-]{1,24}")
FORM_MAX: int = 160
RULE_MAX: int = 200
LINE_MAX: int = 200  # bytes of the verb line (I3)
# harness and the variable that proves it, in detection order: a Vibe or opencode shell
# can inherit CODEX_THREAD_ID and CLAUDE_CODE_SESSION_ID (S31), a Codex shell the
# latter, so vibe goes first (it also carries opencode's), then opencode, then codex;
# each name is in <harness>.json. Ceiling: see the module docstring (a session started
# from a Vibe or opencode shell detects as that tool here).
DETECT: tuple[tuple[str, str], ...] = (
    ("vibe", "VIBE_SESSION"),
    ("opencode", "OPENCODE_SESSION_ID"),
    ("codex", "CODEX_THREAD_ID"),
    ("claude-code", "CLAUDE_CODE_SESSION_ID"),
)


# ---- which tool this is -------------------------------------------------------------


def known() -> list[str]:
    """The harnesses with a capability file: the stems of adapters/*.json, sorted."""
    return sorted(p.stem for p in ADAPTERS.glob("*.json") if NAME_RE.fullmatch(p.stem))


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    """`env`, else the environment of this process."""
    return os.environ if env is None else env


def detect_env(env: Mapping[str, str] | None = None) -> str:
    """The first DETECT harness whose variable is non-empty, else none; RK_HARNESS is
    ignored (the tool the process runs in, not the one the user named)."""
    e: Mapping[str, str] = _env(env)
    for harness, var in DETECT:
        if e.get(var):
            return harness
    return constants.FALLBACK


def detect(env: Mapping[str, str] | None = None) -> str:
    """RK_HARNESS non-empty and known: that harness; non-empty and unknown: none; else
    `detect_env` (R2)."""
    e: Mapping[str, str] = _env(env)
    named: str = e.get("RK_HARNESS", "")
    if named:
        return named if named in known() else constants.FALLBACK
    return detect_env(e)


# ---- its capability file ------------------------------------------------------------


def check(data: object, stem: str) -> list[str]:
    """What is wrong with a capability file's content (R1): exactly the keys of I1,
    the limits of each text; [] when it is right."""
    if not isinstance(data, dict):
        return ["not a JSON object"]
    bad: list[str] = []
    if sorted(data) != ["detect", "guards", "harness", "verbs"]:
        return [f"keys {sorted(data)}, want detect, guards, harness, verbs"]
    if data["harness"] != stem or not NAME_RE.fullmatch(stem):
        bad.append(f"harness {data['harness']!r} is not the file stem {stem!r}")
    det: object = data["detect"]
    if not (isinstance(det, dict) and list(det) == ["env"]
            and (det["env"] is None or isinstance(det["env"], str))):
        bad.append("detect is not {'env': <name> or null}")
    return [*bad, *_check_verbs(data["verbs"]), *_check_guards(data["guards"])]


def _is_line(text: object, most: int) -> bool:
    """Whether `text` is one line of 1 to `most` characters."""
    return isinstance(text, str) and 0 < len(text) <= most and "\n" not in text


def _check_verbs(verbs: object) -> list[str]:
    """What is wrong with the six verbs."""
    if not isinstance(verbs, dict) or sorted(verbs) != sorted(constants.VERBS):
        return [f"verbs are not exactly {', '.join(constants.VERBS)}"]
    return [
        f"verb {v}: want short ({SHORT_RE.pattern}) and a one-line form of at most "
        f"{FORM_MAX} characters"
        for v, ent in verbs.items()
        if not (isinstance(ent, dict) and sorted(ent) == ["form", "short"]
                and isinstance(ent["short"], str) and SHORT_RE.fullmatch(ent["short"])
                and _is_line(ent["form"], FORM_MAX))
    ]


def _check_guards(guards: object) -> list[str]:
    """What is wrong with the five guards."""
    if not isinstance(guards, dict) or sorted(guards) != sorted(GUARDS):
        return [f"guards are not exactly {', '.join(GUARDS)}"]
    return [
        f"guard {g}: want event ({'/'.join(GUARD_EVENTS)} or null) and a one-line rule "
        f"of at most {RULE_MAX} characters"
        for g, ent in guards.items()
        if not (isinstance(ent, dict) and sorted(ent) == ["event", "rule"]
                and (ent["event"] is None or ent["event"] in GUARD_EVENTS)
                and _is_line(ent["rule"], RULE_MAX))
    ]


def load(harness: str) -> dict[str, object]:
    """The capability file of a known `harness`; ValueError for an unknown name, a
    file that is not JSON or one `check` refuses."""
    if harness not in known():
        raise ValueError(f"unknown harness {harness!r}; known: {', '.join(known())}")
    try:
        data: object = json.loads(
            (ADAPTERS / f"{harness}.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as e:
        raise ValueError(f"adapters/{harness}.json: {e}") from e
    bad: list[str] = check(data, harness)
    if bad:
        raise ValueError(f"adapters/{harness}.json: {'; '.join(bad)}")
    assert isinstance(data, dict)
    return data


# ---- the tool, as its callers need it -----------------------------------------------


def detect_loadable() -> str:
    """The detected harness (`detect`); '' when `load` refuses its capability file
    (ValueError). Callers read '' as unknown: the advisory teardown tail, the plain
    `rk sync` hint, the hand-fix hint without a tool's name, no CLAUDE.md made by rk
    init or rk sync."""
    tool: str = detect()
    try:
        load(tool)
    except ValueError:
        return ""
    return tool


def event_harness() -> str:
    """The harness a new event is written under (D-535): `detect`; '' when it detects
    none. The capability file is not looked at."""
    tool: str = detect()
    return "" if tool == constants.FALLBACK else tool


# ---- what is printed ----------------------------------------------------------------


def verb_line(harness: str) -> str:
    """The session-start verb line (I3), at most LINE_MAX bytes; '' when the file
    cannot be loaded (a start block never fails for it)."""
    try:
        verbs: dict[str, dict[str, str]] = cast(
            "dict[str, dict[str, str]]", load(harness)["verbs"]
        )
    except ValueError:
        return ""
    row: str = " ".join(f"{v}={verbs[v]['short']}" for v in constants.VERBS)
    line: str = f"verbs ({harness}): {row}; forms: rk caps"
    return line if len(line.encode("utf-8")) <= LINE_MAX else ""


def render(harness: str, note: str = "") -> str:
    """What `rk caps` prints (I1): harness, six verb lines, five guard lines (enforced
    or advisory here, then the guard's rule)."""
    cap: dict[str, object] = load(harness)
    verbs: dict[str, dict[str, str]] = cast("dict[str, dict[str, str]]", cap["verbs"])
    guards: dict[str, dict[str, str | None]] = cast(
        "dict[str, dict[str, str | None]]", cap["guards"]
    )
    out: list[str] = [f"harness: {harness}{note}"]
    out += [f"verb {v}: {verbs[v]['form']}" for v in constants.VERBS]
    for g in GUARDS:
        ev: str | None = guards[g]["event"]
        state: str = f"enforced ({ev})" if ev else "advisory"
        out.append(f"guard {g}: {state}: {guards[g]['rule']}")
    return "\n".join(out) + "\n"


def main(argv: list[str], off: bool = False) -> int:
    """`rk caps`: exit 0 always; with an argument it says what it takes. `off`: the
    user switched rk's sandbox off here (rk.py asks project.config.sandbox_off,
    D-692)."""
    if argv:
        print("usage: rk caps  (RK_HARNESS names the tool; else it is detected)")
        return 0
    named: str = os.environ.get("RK_HARNESS", "")
    note: str = ""
    if named and named not in known():
        note = (f" (RK_HARNESS={named} is not a known harness; known: "
                f"{', '.join(known())})")
    shown: str = detect()
    try:
        sys.stdout.write(render(shown, note))
    except ValueError as e:  # a broken file: still exit 0, one line says why
        print(f"harness: {constants.FALLBACK} (no capability file: {e})")
        return 0
    if off:
        print('note: guard teammate-line is switched off here ("sandbox": "off" in '
              "pm/config.json) and rk run starts nothing: the agent tool's own "
              "permission check decides on a teammate's lines; the other guards hold")
    live: str = detect_env()  # DB-237: its hooks run whatever RK_HARNESS names
    if named in known() and live not in (constants.FALLBACK, named):
        print(f"note: the {live} hooks still enforce their guards; "
              f"this list shows {named}")
    return 0
