"""The plain-shell proof of 0.3.2 W9 (D-412, D-418): the kit works from a shell with
no agent tool. scripts/release_check.sh runs the parts on the export of the tip.

  python3 -I plainshell.py scenario   gate part 1: a whole stage under RK_HARNESS=none
  python3 -I plainshell.py scan       gate part 2: no Claude Code name in what a
                                      plain-shell session reads
  python3 -I plainshell.py size       gate part 3: the core AGENTS.md fits its size
                                      limit as written for every setup

Exit 0 when the part passes, 1 with one line per failure or hit. `scan_text` is the
one denylist scan: the gate and the `rk task-brief` test (arch4 R10) import it.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

# started as a file, not as the installed command: Python then does not know the
# package this file is in. It is made known here, sys.path stays as it was
if not __package__:
    _kit: ModuleType = ModuleType("research_kit")
    _kit.__path__ = [str(Path(__file__).resolve().parents[1] / "src" / "research_kit")]
    sys.modules.setdefault("research_kit", _kit)

PKG: Path = Path(__file__).resolve().parents[1] / "src" / "research_kit"
RK: Path = PKG / "scripts" / "rk.py"
# Spec W9 denylist, matched as tokens (N4) so paths and the stamp line pass: a skill
# name only as `research-kit(-lit)?:<letter>`, a slash command only where no path
# character comes before it (`pm/logs/team/`, `notes/team/` pass). The named group
# `tok` is the hit.
DENY: tuple[re.Pattern[str], ...] = tuple(re.compile(p) for p in (
    r"\b(?P<tok>AskUserQuestion|SendMessage|ListAgents|TaskStop|TaskCreate"
    r"|TeamCreate|subagent_type)\b",
    r"(?P<tok>mcp__|superpowers:|CLAUDE_PLUGIN_ROOT)",
    r"\b(?P<tok>SessionStart)\b",
    r"(?P<tok>research-kit(?:-lit)?:[a-z])",
    r"(?:^|[^A-Za-z0-9_./<>-])(?P<tok>/(?:team|rk-[a-z-]+))\b",
))
# G5: a Vibe text also names no Codex or opencode mechanism (`scan_text(text, "vibe")`)
VIBE_DENY: re.Pattern[str] = re.compile(
    r"\b(?P<tok>followup_task|spawn_agent|apply_patch|wait_agent|sessionID|opencode)\b"
)
# the two-word tool names, matched on the whole text so a name the hard wrap splits
# ("the Agent" / "tool") still hits; "Bash tool" by D-437. No bare /rk: it would hit
# the `<!-- /rk:... -->` markers of the template.
TOOL_NAME: re.Pattern[str] = re.compile(
    r"\b(?P<w>Agent|Skill|Bash)[ \t]*\n?[ \t]*\btool\b"
)
# a template stamp line is skipped (N4); the form of project.config.STAMP_RE, whole line
STAMP_LINE: re.Pattern[str] = re.compile(
    r"<!-- (?:research-kit|research-kit-kind \S+): \S+ -->"
)
# what a plain-shell session reads of the template: the core file, the kind files,
# the pm/ skeleton, and the compact block (`rk init` writes it only under Claude
# Code now; scanned all the same). Not scanned: global-claude.md (the global-rules
# block, spec W9).
TEMPLATE_GLOBS: tuple[str, ...] = (
    "AGENTS.md", "kinds/*.md", "pm/**/*.md", "compact-instructions.md",
)
GUARDS: int = 5  # guard lines of `rk caps` (arch4 I1, R3)


def scan_text(text: str, harness: str = "") -> list[str]:
    """The denylist hits of `text`, one `<line>: <token>` per hit, in line order;
    [] = clean. Stamp lines are skipped. A two-word name wrapped across one line
    break counts on the line of its first word, as `<w> tool`. For `harness` "vibe"
    the Codex and opencode names of VIBE_DENY hit too."""
    lines: list[str] = text.split("\n")
    stamp: set[int] = {
        n for n, line in enumerate(lines, 1) if STAMP_LINE.fullmatch(line.strip())
    }
    found: list[tuple[int, int, str]] = [
        (n, m.start("tok"), m.group("tok"))
        for n, line in enumerate(lines, 1) if n not in stamp
        for p in (DENY + (VIBE_DENY,) if harness == "vibe" else DENY)
        for m in p.finditer(line)
    ]
    for m in TOOL_NAME.finditer(text):
        n: int = text.count("\n", 0, m.start()) + 1
        if n not in stamp:
            col: int = m.start() - text.rfind("\n", 0, m.start()) - 1
            found.append((n, col, f"{m.group('w')} tool"))
    return [f"{n}: {tok}" for n, _, tok in sorted(found)]


def env(home: Path) -> dict[str, str]:
    """A plain shell's environment: no agent tool's variables, no session id, HOME
    and the caches in `home`, RK_HARNESS=none, a fixed git identity."""
    windows: tuple[str, ...] = ("SYSTEMROOT", "TEMP", "TMP") if os.name == "nt" else ()
    return {
        **{k: os.environ[k] for k in windows if k in os.environ},
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home), "USERPROFILE": str(home),  # Windows: the home folder
        "XDG_CACHE_HOME": str(home / ".cache"),
        "RK_INDEX_DIR": str(home / "index"), "RK_HARNESS": "none",
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "pat", "GIT_AUTHOR_EMAIL": "pat@example.invalid",
        "GIT_COMMITTER_NAME": "pat", "GIT_COMMITTER_EMAIL": "pat@example.invalid",
    }


def _run(argv: list[str], cwd: Path, e: dict[str, str]) -> tuple[int, str]:
    p: subprocess.CompletedProcess[str] = subprocess.run(
        argv, cwd=cwd, env=e, capture_output=True, text=True, timeout=120,
        check=False,
    )
    return p.returncode, p.stdout + p.stderr


def texts(home: Path) -> list[tuple[str, str]]:
    """(label, text) of every scanned text: the template files and
    `rk guide <topic> --for none`, `--for codex`, `--for opencode` and `--for vibe`
    for every topic `rk guide` lists."""
    out: list[tuple[str, str]] = [
        (f.relative_to(PKG).as_posix(), f.read_text(encoding="utf-8"))
        for g in TEMPLATE_GLOBS for f in sorted((PKG / "template").glob(g))
    ]
    e: dict[str, str] = env(home)
    rk: list[str] = [sys.executable, "-I", str(RK)]
    rc, listing = _run([*rk, "guide"], home, e)
    if rc != 0:
        raise RuntimeError(f"rk guide: exit {rc}: {listing.strip()}")
    topics: list[str] = re.findall(r"(?m)^  ([a-z][a-z0-9-]*) ", listing)
    if not topics:
        raise RuntimeError(f"rk guide lists no topic: {listing.strip()}")
    # G4: Codex, opencode and Vibe texts name no Claude Code mechanism
    for h in ("none", "codex", "opencode", "vibe"):
        for t in topics:
            rc, text = _run([*rk, "guide", t, "--for", h], home, e)
            if rc != 0:
                raise RuntimeError(f"rk guide {t} --for {h}: exit {rc}: {text.strip()}")
            out.append((f"rk guide {t} --for {h}", text))
    return out


def scan(home: Path) -> list[str]:
    """Gate part 2: `<label>:<line>: <token>` for every hit in every text."""
    return [
        f"{label}:{h}" for label, text in texts(home)
        for h in scan_text(text, "vibe" if label.endswith(" --for vibe") else "")
    ]


def scenario(home: Path) -> list[str]:
    """Gate part 1: in a temp repo under RK_HARNESS=none and no session id, `rk caps`
    shows every guard advisory and a stage runs from open to stage-close with a
    sign-off: init, stage, task, start, staged on a branch, land after the merge,
    sign-off decision, checked result, stage-close. One line per failed step; [] =
    pass."""
    repo: Path = home / "repo"
    repo.mkdir()
    e: dict[str, str] = env(home)
    rk: list[str] = [sys.executable, "-I", str(RK)]
    bad: list[str] = []

    def step(argv: list[str], want: str = "") -> str:
        rc, out = _run(argv, repo, e)
        shown: str = " ".join(argv[3:] if argv[:3] == rk else argv)
        if rc != 0:
            bad.append(f"{shown}: exit {rc}: {out.strip()[-300:]}")
        elif want and want not in out:
            bad.append(f"{shown}: no {want!r} in: {out.strip()[-300:]}")
        return out

    step(["git", "init", "-q", "-b", "main"])
    step(["git", "commit", "-q", "--allow-empty", "-m", "base"])
    caps: str = step([*rk, "caps"], "harness: none")
    advisory: list[str] = re.findall(r"(?m)^guard \S+: advisory: ", caps)
    if len(advisory) != GUARDS or "enforced" in caps:
        bad.append(f"rk caps: want {GUARDS} advisory guards and no enforced: {caps}")
    step([*rk, "init", "--kinds", "software", "--mode", "full", "--git", "user"])
    step([*rk, "session-start"], "verbs (none):")
    step([*rk, "add", "decision", "prove rk in a plain shell", "--owner", "user",
          "--desc", "The proof runs one stage from open to close.",
          "--then", "later:the demo stage", "--because", "the user asked for a proof"],
         "logged D-1")
    step([*rk, "add", "stage", "software-demo", "--open", "--desc",
          "A demo stage of the plain-shell proof.", "--why", "rk is to work here.",
          "--why-by", "agent", "--from", "D-1"], "logged S-1")
    step([*rk, "add", "task", "build the thing", "--note",
          "DELIVERABLE: thing.txt NOT IN SCOPE: anything else", "--desc",
          "The one task of the demo stage."], "logged T-1")
    step([*rk, "start", "T-1", "--branch", "t/T-1"], "started T-1")
    step(["git", "checkout", "-q", "-b", "t/T-1"])
    (repo / "thing.txt").write_text("built\n", encoding="utf-8")
    step(["git", "add", "thing.txt"])
    step(["git", "commit", "-q", "-m", "build the thing"])
    step([*rk, "staged", "T-1", "--note", "t/T-1", "--desc",
          "The thing is built on its branch."], "staged T-1")
    step(["git", "checkout", "-q", "main"])
    step(["git", "merge", "-q", "--no-ff", "t/T-1", "-m", "merge t/T-1"])
    step([*rk, "land", "T-1", "--note", "merged into main"], "landed T-1")
    step([*rk, "add", "decision", "sign-off: 01-software-demo", "--owner", "user",
          "--note", "the user signed off", "--desc", "Sign-off of the demo stage.",
          "--then", "nothing:the stage is done", "--because", "the user looked at it",
          "--link", "S-1"], "logged D-2")
    text: Path = home / "result.txt"
    text.write_text("The thing is built and merged (T-1).\n", encoding="utf-8")
    step([*rk, "stage-result", "S-1", "--file", str(text)], "T-1 done")
    text.write_text("supported\n", encoding="utf-8")
    step([*rk, "stage-result", "S-1", "--verdicts", str(text), "--who", "crit1"],
         "1 of 1 sentences supported")
    step([*rk, "stage-close", "S-1", "--sign-off", "D-2"], "closed S-1")
    step([*rk, "list"], "open 0")
    return bad


def size(home: Path) -> list[str]:
    """Gate part 3: one line per setup whose core AGENTS.md is over the limit."""
    from research_kit.scripts import constants, kit

    sizes: dict[str, int] = {
        k: len(text.encode("utf-8")) for k, text in kit.files.core_variants().items()
    }
    return [
        f"template/AGENTS.md for {k} is {n} bytes, over {constants.CORE_MAX}"
        for k, n in sizes.items() if n > constants.CORE_MAX
    ]


PARTS: dict[str, Callable[[Path], list[str]]] = {
    "scan": scan, "scenario": scenario, "size": size,
}


def main(argv: list[str]) -> int:
    """Runs one part of the proof and prints what is wrong; 1 when something is."""
    if len(argv) != 1 or argv[0] not in PARTS:
        print(f"usage: plainshell.py {' | '.join(PARTS)}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="rk-plainshell-") as d:
        try:
            bad: list[str] = PARTS[argv[0]](Path(d))
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as err:
            bad = [str(err)]
    what: str = argv[0] + " (RK_HARNESS=none)" * (argv == ["scenario"])
    for b in bad:
        print(f"plain-shell {argv[0]}: {b}")
    if bad:
        return 1
    print(f"plain-shell {what}: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
