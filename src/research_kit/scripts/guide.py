"""rk guide <topic>: the kit's long texts, for the agent tool in use (W5, D-413).

A topic is a file src/research_kit/guides/<topic>.md (arch4 I2). A harness part is the
lines between `<!-- rk:for <harness>[ <harness>...] -->` and `<!-- /rk:for -->`, each
marker alone on a line at column 0, no nesting; text outside a part prints for every
harness, a marker line never prints. `{{ASK}}` ... `{{WAIT}}` become the harness's verb
form (its capability file, caps.py), `{{PATH:<name>}}` the absolute path of a script
the package ships (hook.shipped, the path the delete refusal names too). The topic
`harness` has no file: it is the verb table of the capability files.
"""

from __future__ import annotations

import argparse
import re
import shlex
import sys
from collections.abc import Callable, Collection
from pathlib import Path
from types import ModuleType
from typing import cast

GUIDES: Path = Path(__file__).resolve().parents[1] / "guides"
LIMIT: int = 20_000  # bytes per topic and harness (m9: Claude Code cuts at 30,000)
GENERATED: str = "harness"  # built from the capability files, no guide file
TOPIC_RE: re.Pattern[str] = re.compile(r"[a-z][a-z0-9-]*")
SLOT_RE: re.Pattern[str] = re.compile(
    r"\{\{(ASK|SPAWN|MESSAGE|ROSTER|DONE|WAIT|PATH:[A-Za-z0-9._-]+)\}\}"
)

# rk.py's loader of a file next to it (`_load_sibling`), put here when rk.py loads
# this file (DB-172: one copy of the load-by-path code)
LOAD: list[Callable[[str, str], ModuleType]] = []


def _sibling(name: str, file: str) -> ModuleType:
    if not LOAD:
        raise ImportError(f"guide.py needs rk.py's loader for {file}")
    return LOAD[0](name, file)


def _caps() -> ModuleType:
    return _sibling("rk_caps", "caps.py")


def topics() -> list[str]:
    """Every topic: the guide files' stems and the generated `harness`, sorted."""
    files: set[str] = {
        p.stem for p in GUIDES.glob("*.md") if TOPIC_RE.fullmatch(p.stem)
    }
    return sorted(files | {GENERATED})


def _slot(name: str, verbs: dict[str, dict[str, str]]) -> str:
    if not name.startswith("PATH:"):
        return verbs[name]["form"]
    path: str = _sibling("rk_hook", "hook.py").shipped(name[5:])
    if not Path(path).is_file():
        raise ValueError(f"{{{{{name}}}}}: the package ships no {name[5:]}")
    return shlex.quote(path)  # quoted as the delete refusal quotes it


def select(
    text: str, tag: str, known: Collection[str], keep: Callable[[list[str]], bool]
) -> str:
    """`text` without its marker lines and without the parts `keep` refuses. A part
    is the lines between `<!-- rk:<tag> <name>[ <name>...] -->` and
    `<!-- /rk:<tag> -->`; `keep` gets its names. ValueError for a name not in
    `known`, a nested, unclosed or stray part, or a marker not alone on its line."""
    opens: re.Pattern[str] = re.compile(
        rf"<!-- rk:{tag} ([a-z0-9-]+(?: [a-z0-9-]+)*) -->"
    )
    mark: re.Pattern[str] = re.compile(rf"<!-- /?rk:{tag}\b")
    out: list[str] = []
    kept: bool | None = None  # of the open part; None: outside one
    for n, line in enumerate(text.splitlines(keepends=True), 1):
        bare: str = line.rstrip("\r\n")
        m: re.Match[str] | None = opens.fullmatch(bare)
        if m:
            if kept is not None:
                raise ValueError(f"line {n}: a part opens inside a part")
            names: list[str] = m.group(1).split()
            bad: list[str] = [x for x in names if x not in known]
            if bad:
                raise ValueError(f"line {n}: rk:{tag}: unknown {', '.join(bad)}")
            kept = keep(names)
        elif bare == f"<!-- /rk:{tag} -->":
            if kept is None:
                raise ValueError(f"line {n}: a part closes that never opened")
            kept = None
        elif mark.search(line):
            raise ValueError(f"line {n}: a marker that is not alone on its line")
        elif kept is not False:
            out.append(line)
    if kept is not None:
        raise ValueError("a part is not closed")
    return "".join(out)


def select_setup(text: str, values: dict[str, str]) -> str:
    """`text` with the `rk:when` parts of a repo with these `ledger.core_values`: a
    part stays when, on each axis it names, the repo's value is among the names; a
    value rk does not know ("") keeps every part of its axis."""
    axes: dict[str, tuple[str, ...]] = _sibling("rk_ledger", "ledger.py").CORE_AXES

    def keep(names: list[str]) -> bool:
        return all(
            not values[axis] or values[axis] in names
            for axis, known in axes.items() if set(names) & set(known)
        )

    return select(text, "when", [v for known in axes.values() for v in known], keep)


def render(text: str, harness: str) -> str:
    """`text` for `harness`: its parts and the common text (`select`), the
    placeholders filled. ValueError for an unknown harness (argument or marker), a
    broken part or an unknown placeholder."""
    caps: ModuleType = _caps()
    verbs: dict[str, dict[str, str]] = cast(
        "dict[str, dict[str, str]]", caps.load(harness)["verbs"]
    )
    body: str = SLOT_RE.sub(
        lambda s: _slot(s.group(1), verbs),
        select(text, "for", caps.known(), lambda names: harness in names),
    )
    if "{{" in body:
        at: int = body.index("{{")
        raise ValueError(f"unknown placeholder {body[at:at + 30]!r}")
    return body


def harness_table(harness: str) -> str:
    """The generated topic: one row per verb, one column per known harness. Under any
    harness but Claude Code only its own column: a plain shell or Codex names no
    other tool (G1, G4)."""
    caps: ModuleType = _caps()
    names: list[str] = caps.known() if harness == "claude-code" else [harness]
    verbs: list[dict[str, dict[str, str]]] = [
        cast("dict[str, dict[str, str]]", caps.load(h)["verbs"]) for h in names
    ]
    rows: list[str] = [
        "# Verbs per agent tool (from rk's capability files)",
        "",
        "The six verbs of AGENTS.md and their form in each tool. `rk caps` names the "
        "tool rk detects here and which guards it enforces.",
        "",
        "| Verb | " + " | ".join(names) + " |",
        "|---|" + "---|" * len(names),
    ]
    for v in caps.VERBS:
        cells: list[str] = [
            f"`{x[v]['short']}`: " + x[v]["form"].replace("|", "\\|") for x in verbs
        ]
        rows.append(f"| {v} | " + " | ".join(cells) + " |")
    return "\n".join(rows) + "\n"


def text_of(topic: str, harness: str) -> str:
    """What `rk guide <topic> --for <harness>` prints."""
    if topic == GENERATED:
        return harness_table(harness)
    return render((GUIDES / f"{topic}.md").read_text(encoding="utf-8"), harness)


def _listing() -> str:
    lines: list[str] = ["usage: rk guide <topic> [--for <harness>]", "topics:"]
    for t in topics():
        path: Path = GUIDES / f"{t}.md"
        head: str = (
            path.read_text(encoding="utf-8").split("\n", 1)[0].lstrip("# ")
            if path.is_file() else "Verbs per agent tool (from rk's capability files)"
        )
        lines.append(f"  {t:<12} {head}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    """`rk guide`: the topic list (exit 0); `rk guide <topic> [--for <harness>]`: the
    topic for that harness, else the detected one. Unknown topic: the list on
    stdout, exit 2; unknown --for: argparse names the known ones on stderr, exit 2;
    a broken capability file or a missing shipped script: one stderr line, exit 1."""
    caps: ModuleType = _caps()
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk guide", description="Print a guide topic for the agent tool in use."
    )
    p.add_argument("topic", nargs="?")
    p.add_argument("--for", dest="harness", choices=caps.known())
    a: argparse.Namespace = p.parse_args(argv)
    if a.topic is None:
        print(_listing())
        return 0
    if a.topic not in topics():
        print(f"rk guide: unknown topic {a.topic!r}")
        print(_listing())
        return 2
    try:
        text: str = text_of(a.topic, a.harness or caps.detect())
    except ValueError as e:  # a broken capability file, a script the package lost
        print(f"rk guide: {e}", file=sys.stderr)
        return 1
    sys.stdout.write(text)
    return 0
