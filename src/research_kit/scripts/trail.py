"""The trail: every commit names its task in a line `Task: T-n` (D-635, D-645).

HOOK is git's commit-msg hook that adds the line, from an id in the first line of the
message or from the task branch t/T-n. It runs after the editor, needs sh and git only,
never rk, and never stops a commit. rk keeps the text in the repo's common git folder
(one per clone, all worktrees use it); the hook file git runs only calls it, so a newer
kit renews the text and never a file of the user.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import ModuleType

MARK: str = "# research-kit: adds the Task: line (rk trail)"
# a line that names the task, anywhere in the message; the same for grep -E and re (with
# re.M), so that whoever reads commits finds what the hook left alone
TASK_LINE: str = r"^Task: *(none|T-[1-9][0-9]*(, *T-[1-9][0-9]*)*) *$"
# scripts/githooks/commit-msg of the kit's own repo is this text (test_trail.py)
HOOK: str = f"#!/bin/sh\n{MARK}\n" + r"""# No way out of it stops a commit.
# What was typed stays byte for byte.
LC_ALL=C; export LC_ALL  # a message in any encoding: sed, grep and awk read bytes
msg="$1"
# all: without the diff of `git commit -v`; text: also without git's comment lines
d=--------------------
cut="^.* $d-* >8 $d-*\$"
all=$(sed "/$cut/,\$d" "$msg" | git stripspace) || exit 0
text=$(printf '%s\n' "$all" | git stripspace --strip-comments) || exit 0
# After this hook git gives up a message that is empty or still the template, also with
# Signed-off-by: lines: no line then. The file of `git commit -t` is not known here.
t=$(git config --type=path commit.template) && [ -f "$t" ] &&
  t=$(git stripspace --strip-comments < "$t") || t=
printf '%s\n' "${text#"$t"}" |
  grep -qvE '^(Signed-off-by: .*|[[:space:]]*)$' || exit 0
# a typed line stays
printf '%s\n' "$text" |
  grep -qE '""" + TASK_LINE + r"""' && exit 0
# git keeps `#` lines when no editor ran (GIT_EDITOR is `:`) or commit.cleanup says so
case "$GIT_EDITOR:$(git config commit.cleanup)" in
  ::* | *:scissors | *:whitespace | *:verbatim) text=$all ;;
esac
# the words of the first line: T-5 and T-5-fix, not T-5x and X-T-5
ids=$(printf '%s\n' "$text" | sed -n 1p | grep -oE '[A-Za-z0-9-]+' |
  sed -n 's/^\(T-[1-9][0-9]*\)\(-.*\)*$/\1/p' | sort -u)
if [ -z "$ids" ]; then
  b=$(git symbolic-ref --short -q HEAD) || exit 0
  # t/T-5 and t/T-5-fix, not t/T-5x
  ids=$(printf '%s\n' "$b" | sed -n 's,^t/\(T-[1-9][0-9]*\)\([^A-Za-z0-9].*\)*$,\1,p')
  [ -n "$ids" ] || exit 0
fi
# The line goes below the last line of the text, after a blank line. It joins a last
# paragraph of trailers (git's own rule for one), so that git still reads those. A line
# like https://... is one to git: beside others it does no harm, alone it is text.
# First input: the text; second: the file.
printf '%s\n' "$text" | awk -v ids="$(echo $ids)" -v cut="$cut" '
  { s = $0; sub(/[ \t\r]+$/, "", s) }
  NR == FNR {
    if (s == "") { par = 1; good = bad = own = 0 }
    else if (s ~ /^(Signed-off-by: |\(cherry picked from commit )/) { good++; own = 1 }
    else if (s ~ /^[A-Za-z0-9-]+:/) good += (s ~ /^[^:]*:[ \t]/)
    else if (!good || s !~ /^[ \t]/) bad++
    last = s
    next
  }
  $0 ~ cut { diff = 1 }
  !diff && s == last { at = FNR }
  { line[FNR] = $0 }
  END {
    if (!at) exit 1
    for (i = 1; i <= FNR; i++) {
      print line[i]
      if (i != at) continue
      if (!(par && good && (!bad || own && good * 3 >= bad))) print ""
      n = split(ids, id, " ")
      for (k = 1; k <= n; k++) print "Task: " id[k]
    }
  }' - "$msg" > "$msg.rk" && mv -f "$msg.rk" "$msg" || rm -f "$msg.rk"
exit 0
"""
COPY: str = "research-kit/commit-msg"  # HOOK's place in the common git folder
# the line that runs it; a tracked or global hook also reaches clones without the copy,
# and there it must not stop a commit
CALL: str = f'sh "$(git rev-parse --git-common-dir)/{COPY}" "$1" 2>/dev/null || :'
SHIM: str = f"#!/bin/sh\n{MARK}\n{CALL}\n"  # the hook file, where the user has none
CONFIG: str = "pm/config.json"

# rk.py's loader of a file next to it (`_load_sibling`), put here when rk.py loads
# this file (DB-172: one copy of the load-by-path code)
LOAD: list[Callable[[str, str], ModuleType]] = []


def _sibling(name: str, file: str) -> ModuleType:
    if not LOAD:
        raise ImportError(f"trail.py needs rk.py's loader for {file}")
    return LOAD[0](name, file)


def _text(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return None


def _rev_parse(at: Path, *args: str) -> list[str]:
    r: subprocess.CompletedProcess[bytes] | None = _sibling(
        "rk_ledger", "ledger.py"
    )._git(at, ["rev-parse", *args])
    return os.fsdecode(r.stdout).splitlines() if r and r.returncode == 0 else []


def _places(repo: Path) -> tuple[Path, Path, bool] | None:
    """(the commit-msg file git runs, rk's copy of HOOK, whether git's own hooks
    folder is in use); None without a git repo. No `.git` above: runs no git."""
    at: Path = repo.resolve()
    if not any(os.path.lexists(d / ".git") for d in (at, *at.parents)):
        return None
    top: list[str] = _rev_parse(at, "--show-toplevel")
    out: list[str] = _rev_parse(  # from the top: a relative core.hooksPath starts there
        Path(top[0]), "--git-common-dir", "--git-path", "hooks/commit-msg"
    ) if top else []
    if len(out) != 2:
        return None
    common, hook = (Path(os.path.normpath(Path(top[0]) / x)) for x in out)
    own: bool = hook.parent.resolve() == (common / "hooks").resolve()
    return hook, common / COPY, own


def hook_state(repo: Path) -> tuple[str, Path | None]:
    """(state, the hook file git runs): "ok"; "missing": rk can install or renew it;
    "foreign": only the user can (another hook, or core.hooksPath is set); "no-git"."""
    found: tuple[Path, Path, bool] | None = _places(repo)
    if found is None:
        return "no-git", None
    hook, copy, own = found
    text: str | None = _text(hook)
    if text is None:
        free: bool = own and not os.path.lexists(hook)
        return ("missing" if free else "foreign"), hook
    runs: bool = os.access(hook, os.X_OK)  # git skips a file that is not executable
    calls: bool = any(
        COPY in x and not x.lstrip().startswith("#") for x in text.splitlines()
    )
    if text == SHIM or (calls and runs):
        return ("ok" if runs and _text(copy) == HOOK else "missing"), hook
    if runs and MARK in text and COPY not in text:  # HOOK itself, tracked in the repo
        return "ok", hook
    return "foreign", hook


def foreign_line(hook: Path | None) -> str:
    return f"commit hook: {hook} needs this line (and to be executable): {CALL}"


def install_hook(repo: Path) -> list[str]:
    """Write HOOK, call it from git's hooks folder when no hook is there, and note the
    day the trail starts; the lines to print, [] when nothing changed. Another hook
    is never touched: its line says what the user adds."""
    found: tuple[Path, Path, bool] | None = _places(repo)
    if found is None:
        return []
    hook, copy, own = found
    write: Callable[[Path, str], None] = _sibling("rk_ledger", "ledger.py").write_utf8
    before: str = hook_state(repo)[0]
    try:
        if _text(copy) != HOOK:
            copy.parent.mkdir(exist_ok=True)
            write(copy, HOOK)
        if own and not os.path.lexists(hook):
            hook.parent.mkdir(exist_ok=True)
            write(hook, SHIM)
        if _text(hook) == SHIM and not os.access(hook, os.X_OK):
            hook.chmod(0o755)
        lines: list[str] = _start(repo)
    except OSError as e:
        return [f"commit hook: not installed: {e}"]
    after: str = hook_state(repo)[0]
    if after == "foreign":
        return [foreign_line(hook), *lines]
    if before != after:
        lines.insert(0, f"commit hook: installed, {hook} adds the Task: line")
    return lines


def _start(repo: Path) -> list[str]:
    """`trail_since` in the pm/config.json that read_config reads for `repo`, set once:
    rk trail judges no older commit."""
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    cfg: dict[str, object] = ledger.read_config(repo)
    if "trail_since" in cfg:
        return []
    now: str = datetime.now().astimezone().isoformat(timespec="seconds")
    at: Path = repo if (repo / CONFIG).exists() else ledger._main_checkout(repo)
    (at / CONFIG).parent.mkdir(exist_ok=True)
    text: str = json.dumps({**cfg, "trail_since": now}, indent=2, ensure_ascii=False)
    ledger.write_utf8(at / CONFIG, text + "\n")
    return [f"trail: starts now ({CONFIG}, trail_since {now})"]


def doctor_lines(repo: Path) -> list[str]:
    """What rk doctor says of the hook, [] when all is well or without git."""
    state, hook = hook_state(repo)
    if state == "missing":
        return ["commit hook missing: rk sync --write"]
    return [foreign_line(hook)] if state == "foreign" else []
