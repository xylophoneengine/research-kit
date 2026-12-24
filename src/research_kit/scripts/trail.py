"""The trail: every commit names its task in a line `Task: T-n` (D-635, D-645).

HOOK is git's commit-msg hook that adds the line, from an id in the first line of the
message or from the task branch t/T-n. It runs after the editor, needs sh and git only,
never rk, and never stops a commit. rk keeps the text in the repo's common git folder
(one per clone, all worktrees use it); the hook file git runs only calls it, so a newer
kit renews the text and never a file of the user.

`rk trail` reads the lines from git each time (rewritten history is right by itself) and
lists what has none; --settle stores the task of such a commit in the ledger.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import json
import math
import os
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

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
# Cut off only where it stands: macOS's sh looks for it in all of a long text, slowly.
case "$text" in "$t"*) own=${text#"$t"} ;; *) own=$text ;; esac
printf '%s\n' "$own" |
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
# t/T-5 and t/T-5-fix, not t/T-5x
number() { sed -n 's,^t/\(T-[1-9][0-9]*\)\([^A-Za-z0-9].*\)*$,\1,p'; }
if [ -z "$ids" ]; then
  from=$(git symbolic-ref --short -q HEAD) || exit 0
  ids=$(printf '%s\n' "$from" | number)
  [ -n "$ids" ] || exit 0
else  # git's own words for a merge name branches too
  from=$(printf '%s\n' "$text" | sed -n '1s/^Merge //p' | grep -oE "t/T-[^' ]+")
fi
# Two entries had the number of a branch, and one got another since: a line in the
# ledger says so. A branch that got its name before that line was here, or is a copy of
# one from elsewhere, may be of either one: no Task: line, but a word on stdout, which git
# shows. It was here when the commit that the branch started from has it; without a
# ledger in that commit (pm/ is not in git), and for a new name, its time decides.
moves() {
  grep -F "\"ev\": \"renumber\", \"id\": \"$n\"," |
    sed -n 's/^{"ts": "\([^" ]*\)".*"f": {"to": "\(T-[0-9]*\)".*/\1=\2/p'
}
for b in $from; do
  n=$(printf '%s\n' "$b" | number)
  moved=$(cat "$(git rev-parse --git-common-dir)/../pm/ledger.jsonl" 2>/dev/null | moves)
  [ -n "$moved" ] || continue
  named=$(git log -g --date=unix --format='%gd %H %gs' "refs/heads/$b" -- |
    grep -E '^[^ ]+ [^ ]+ [Bb]ranch: (Created from|renamed) ' | sed -n 1p)
  start=
  case $named in
    *" Created from "*"/$b" | "") named=0 ;;
    *)
      case $named in *" Created from "*) start=${named#* }; start=${start%% *} ;; esac
      named=${named#*@\{}; named=${named%%\}*} ;;
  esac
  start=${start:+$start:pm/ledger.jsonl}  # never `:pm/...`: git reads that in the index
  git cat-file -e "$start" 2>/dev/null && here=$(git show "$start" | moves) || start=
  may=
  for x in $moved; do
    if [ -n "$start" ]; then
      case "$(echo $here) " in *"=${x#*=} "*) continue ;; esac
    else
      at=$(git rev-parse --since="${x%=*}")
      [ "$named" -lt "${at#--max-age=}" ] || continue
    fi
    may="$may or ${x#*=}"
  done
  [ -n "$may" ] || continue
  echo "rk: no Task: line, branch $b may be of $n$may (both were $n): git branch -m" \
    "$b t/${may##* } (or t/$n-a) names it, or write a line Task: T-<n>"
  exit 0
done
# The line goes below the last line of the text, after a blank line. It joins a last
# paragraph of trailers (git's own rule for one), so that git still reads those. A line
# like https://... is one to git before 2.56: beside others it does no harm, alone it is
# text. To a newer git it is always text: url is empty then.
url=$(printf 'x\n\nhttps://a\n' | git interpret-trailers --parse)
# First input: the text; second: the file. BINMODE: Windows' awk would drop each \r.
printf '%s\n' "$text" |
  awk -v BINMODE=3 -v ids="$(echo $ids)" -v cut="$cut" -v url="$url" '
  { s = $0; sub(/[ \t\r]+$/, "", s) }
  NR == FNR {
    if (s == "") { par = 1; good = bad = own = 0 }
    else if (s ~ /^(Signed-off-by: |\(cherry picked from commit )/) { good++; own = 1 }
    else if (url == "" && s ~ /^[A-Za-z0-9-]+:\/\//) bad++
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
"""  # noqa: E501 -- the lines of a shell script, written into the repo as they stand
COPY: str = "research-kit/commit-msg"  # HOOK's place in the common git folder
# the line that runs it; a tracked or global hook also reaches clones without the copy,
# and there it must not stop a commit
CALL: str = f'sh "$(git rev-parse --git-common-dir)/{COPY}" "$1" 2>/dev/null || :'
SHIM: str = f"#!/bin/sh\n{MARK}\n{CALL}\n"  # the hook file, where the user has none
CONFIG: str = "pm/config.json"

# the ledger's modules are imported where they are used: hook_delete.py reads TASK_LINE
# here, and most hook calls need no ledger


def _text(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8", "replace")
    except OSError:
        return None


def _rev_parse(at: Path, *args: str) -> list[str]:
    from research_kit.scripts import ledger_git as git

    r: subprocess.CompletedProcess[bytes] | None = git._git(
        at, ["rev-parse", *args]
    )
    return os.fsdecode(r.stdout).splitlines() if r and r.returncode == 0 else []


def _husky(hook: Path) -> bool:
    """husky 9 is installed beside `hook`: git runs husky's own file in `_`, and that
    one runs `hook` with `sh -e`, executable or not."""
    return (hook.parent / "_" / "h").is_file()


def _places(repo: Path) -> tuple[Path, Path, bool] | None:
    """(the user's commit-msg file: the one git runs, or the one husky runs; rk's copy
    of HOOK; whether git's own hooks folder is in use); None without a git repo. No
    `.git` above: runs no git."""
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
    if hook.parent.name == "_" and _husky(hook.parent.parent / hook.name):
        hook = hook.parent.parent / hook.name  # husky writes the files in `_` anew
    own: bool = hook.parent.resolve() == (common / "hooks").resolve()
    return hook, common / COPY, own


def hook_state(repo: Path) -> tuple[str, Path | None]:
    """(state, the user's hook file as in `_places`): "ok"; "missing": rk can install or
    renew it; "foreign": only the user can (another hook, or core.hooksPath is set);
    "no-git"."""
    found: tuple[Path, Path, bool] | None = _places(repo)
    if found is None:
        return "no-git", None
    hook, copy, own = found
    text: str | None = _text(hook)
    if text is None:
        free: bool = own and not os.path.lexists(hook)
        return ("missing" if free else "foreign"), hook
    # git skips a file that is not executable; husky does not
    runs: bool = _husky(hook) or os.access(hook, os.X_OK)
    calls: bool = any(
        COPY in x and not x.lstrip().startswith("#") for x in text.splitlines()
    )
    if text == SHIM or (calls and runs):
        return ("ok" if runs and _text(copy) == HOOK else "missing"), hook
    if runs and MARK in text and COPY not in text:  # HOOK itself, tracked in the repo
        return "ok", hook
    return "foreign", hook


def foreign_line(hook: Path | None) -> str:
    mode: str = "" if hook and _husky(hook) else " (and to be executable)"
    return f"commit hook: {hook} needs this line{mode}: {CALL}"


def install_hook(repo: Path) -> list[str]:
    """Write HOOK, call it from git's hooks folder when no hook is there, and note the
    day the trail starts; the lines to print, [] when nothing changed. Another hook
    is never touched: its line says what the user adds."""
    found: tuple[Path, Path, bool] | None = _places(repo)
    if found is None:
        return []
    hook, copy, own = found
    from research_kit.scripts import ledger_model as model

    write: Callable[[Path, str], None] = model.write_utf8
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
    """`trail_since` in pm/config.json, set once: rk trail judges no older commit. A
    linked worktree without the file: its own when pm/ is in git (it arrives with the
    merge, T-566), the main checkout's when pm/ is local only."""
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_rules as rules

    cfg: dict[str, object] = rules.read_config(repo)
    if "trail_since" in cfg:
        return []
    now: str = datetime.now().astimezone().isoformat(timespec="seconds")
    own: bool = cfg["pm"] == "tracked" or (repo / CONFIG).exists()
    at: Path = repo if own else model._main_checkout(repo)
    (at / CONFIG).parent.mkdir(exist_ok=True)
    text: str = json.dumps({**cfg, "trail_since": now}, indent=2, ensure_ascii=False)
    model.write_utf8(at / CONFIG, text + "\n")
    return [f"trail: starts now ({CONFIG}, trail_since {now})"]


def doctor_lines(repo: Path) -> list[str]:
    """What rk doctor says of the hook, [] when all is well or without git."""
    state, hook = hook_state(repo)
    if state == "missing":
        return ["commit hook missing: rk sync --write"]
    return [foreign_line(hook)] if state == "foreign" else []


# ---- reading commits --------------------------------------------------------

ANY_TASK: re.Pattern[str] = re.compile(  # an id in the text of an older commit
    r"(?<![A-Za-z0-9-])T-[1-9][0-9]*(?![A-Za-z0-9])"
)


@dataclasses.dataclass
class Commit:
    hash: str
    short: str
    date: str  # ISO, when it was written (a rebase keeps it)
    subject: str
    tasks: list[str]  # [] for "none" and for a gap, but a number of two entries: both
    source: str  # "line", "ledger", "none", "text" (an older commit only), "gap"
    why: str  # for a gap: "no task named", "T-999 is not in the ledger" or "T-12 is
    # one of the two: T-12 or T-15"


class _Raw(NamedTuple):
    hash: str
    short: str
    at: int  # when it was written, in seconds
    redone: bool  # git wrote it anew later: a rebase, --amend, a cherry-pick
    date: str
    parents: str
    subject: str
    body: str  # the whole message


def _when(text: str) -> datetime | None:
    """An ISO time, or a day (its local midnight); None for anything else, also for one
    that this computer's calendar cannot hold (the year 1 in another zone)."""
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def _since(repo: Path) -> datetime | None:
    """`trail_since` of pm/config.json; None: the trail has not started here."""
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_rules as rules

    said: object = rules.read_config(repo).get("trail_since")
    if not said:
        return None
    at: datetime | None = _when(str(said))
    if at is None:
        raise model.LedgerError(
            f'{CONFIG}: "trail_since" must be a time like 2026-12-22T14:00:00+01:00'
        )
    return at


def _base(repo: Path) -> str:
    from research_kit.scripts import ledger_rules as rules

    return str(rules.read_config(repo).get("base", "main"))


def _log(
    repo: Path, *args: str, here: bool = False, why: list[str] | None = None
) -> list[_Raw] | None:
    """The commits `git log <args>` names, newest first; None when git cannot say,
    with the first line of what it said added to `why`. Settings of the user that
    change the output are switched off. `here`: in a project in a subfolder of its git
    repo only those that touch it; at the top git gets no path, which would leave out
    merges and empty commits."""
    from research_kit.scripts import ledger_git as git

    sub: bool = here and bool(git.git_prefix(repo))
    r: subprocess.CompletedProcess[bytes] | None = git._git(repo, [
        "log", "-z", "--no-show-signature", "--encoding=UTF-8",
        "--format=%H%n%h%n%at %ct%n%aI%n%P%n%s%n%B", *args,
        *(["--full-history", "--", "."] if sub else ["--"]),
    ])  # fmt: skip
    if r is None or r.returncode != 0:
        if why is not None:
            said: list[str] = (
                r.stderr.decode("utf-8", "replace").strip().splitlines() if r else [])
            why.append(said[0] if said else "it did not run, or took too long")
        return None
    out: list[_Raw] = []
    for text in r.stdout.decode("utf-8", "replace").replace("\r", "").split("\0"):
        if text:
            full, short, times, *rest = text.split("\n", 6)
            at, then = map(int, times.split())
            out.append(_Raw(full, short, at, at != then, *rest))
    return out


def _line_ids(message: str) -> list[str] | None:
    """The ids of all Task: lines, each once; [] when they only say none; None
    without such a line."""
    lines: list[str] = [m[1] for m in re.finditer(TASK_LINE, message, re.M)]
    found: list[str] = re.findall(r"T-[0-9]+", " ".join(lines))
    return list(dict.fromkeys(found)) if lines else None


def _events(repo: Path, state: dict[str, Any]) -> dict[str, bool]:
    """rk's events -> whether they stand (a dropped one was logged by mistake); none
    in a project with its own type `event`, which is a type like any other."""
    from research_kit.scripts import ledger_model as model

    return {} if model.own_event(repo) else {
        e.id: e.status != "dropped" for e in state.values() if e.type == "event"
    }


def _holders(repo: Path, state: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    """(hash, id) of every commit the ledger holds, by its first 4 digits; the id is
    "" at an event: no task needed."""
    events: dict[str, bool] = _events(repo, state)
    out: dict[str, list[tuple[str, str]]] = {}
    for e in state.values():
        for h in e.commits if events.get(e.id, True) else []:
            out.setdefault(h[:4], []).append((h, "" if e.id in events else e.id))
    return out


def _kept(held: dict[str, list[tuple[str, str]]], full: str) -> list[str]:
    return [i for h, i in held.get(full[:4], []) if full.startswith(h)]


@functools.cache
def _numbers_at(
    repo: Path, full: str, numbers: tuple[str, ...]
) -> tuple[dict[str, str], set[tuple[str, str]]]:
    """ledger_numbers.numbers_in of the ledger that commit `full` holds; nothing without
    one or when it does not parse."""
    from research_kit.scripts import ledger_git as git
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_numbers

    r: subprocess.CompletedProcess[bytes] | None = git._git(
        repo, ["show", f"{full}:./{model.LEDGER_REL}"]
    )
    try:
        return ledger_numbers.numbers_in(
            r.stdout if r and r.returncode == 0 else b"", numbers
        )
    except model.LedgerError:
        return {}, set()


def _said_of(
    repo: Path, full: str, number: str, state: dict[str, Any], both: list[str]
) -> tuple[list[str], set[str]]:
    """What the ledger in commit `full` says of `number`: (the entries that have it
    there, those that had it and moved on), each by the number it has today. `both`:
    the entries that have or had it."""
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_numbers

    numbers: tuple[str, ...] = tuple(sorted(
        {*both, *(n for i in both for n in model.numbers_before(state[i]))}
    ))
    at, moved = _numbers_at(repo, full, numbers)
    now: dict[str, str] = ledger_numbers.numbers_in(
        (repo / model.LEDGER_REL).read_bytes(), numbers
    )[0]
    return (
        [now.get(x, "") for x, n in at.items() if n == number],
        {now.get(x, "") for x, n in moved if n == number},
    )


def _means(
    repo: Path, r: _Raw, number: str, state: dict[str, Any], both: list[str]
) -> str | None:
    """Which of the entries `both`, that have or had `number`, it means in commit `r`:
    the ledger in `r` itself says it, as its author had it (D-658). "" when it does
    not: two have it there, one that had moved on before `r` was written has it there
    still (another computer, not pulled yet), or git wrote `r` anew since, maybe with
    lines its author did not have. None: it has no such number."""
    there, moved = _said_of(repo, r.hash, number, state, both)
    if len(there) != 1 or r.redone:
        return "" if there else None
    return there[0] if moved.issuperset(_gone(state, number, both, r.at)) else ""


def _gone(
    state: dict[str, Any], number: str, both: list[str], at: float
) -> list[str]:
    """Those of `both` that had `number` and had another one at the time `at`."""
    from research_kit.scripts import ledger_model as model

    before: Callable[..., list[str]] = model.numbers_before
    return [
        i for i in both
        if number in before(state[i]) and number not in before(state[i], at)
    ]


def _meant(
    repo: Path, r: _Raw, ids: list[str], state: dict[str, Any],
    held: dict[str, list[tuple[str, str]]],
) -> dict[str, list[str]]:
    """The entries each of `ids`, named in `r`, means. The one place where an id in a
    commit becomes an entry. Two for a number that two computers had used (T-501) when
    `r` does not say which (`_means`), until an entry holds `r`: one of the two, or one
    that `r` does not name (`settle`)."""
    from research_kit.scripts import ledger_git as git
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_numbers

    kept: list[str] = _kept(held, r.hash)
    settled: bool = any(i not in ids for i in kept)
    out: dict[str, list[str]] = {}
    for i in ids:
        both: list[str] = ledger_numbers.holders_of(state, i)
        if len(both) > 1:
            if settled or not set(both).isdisjoint(kept):
                both = [x for x in both if x in kept]
            else:
                one: str | None = _means(repo, r, i, state, both)
                if one is None and both[1:] == _gone(state, i, both, r.at) and (
                    not git.git_tracked(repo, model.LEDGER_REL)
                ):  # pm/ is not in git: after the repair it means who has it now
                    one = both[0]
                both = [one] if one else both
        out[i] = both
    return out


def _named(repo: Path, branch: str) -> tuple[int, str]:
    """(when `branch` got its name in this clone, in seconds, the commit it started
    from); 0 when git does not know or it is a copy of one from elsewhere, no commit
    when it was renamed (HOOK reads the same)."""
    from research_kit.scripts import ledger_git as git

    r: subprocess.CompletedProcess[bytes] | None = git._git(repo, [
        "log", "-g", "--no-show-signature", "--date=unix", "--format=%gd %H %gs",
        f"refs/heads/{branch}", "--",
    ])
    for x in r.stdout.decode("utf-8", "replace").splitlines() if r else []:
        m: re.Match[str] | None = re.match(
            r"\S+@\{(\d+)\} (\S+) [Bb]ranch: (Created from|renamed) (.*)", x
        )
        if m and m[3] == "renamed":
            return int(m[1]), ""
        if m:
            return (0, "") if m[4].endswith(f"/{branch}") else (int(m[1]), m[2])
    return 0, ""


def _moved_first(
    repo: Path, state: dict[str, Any], number: str, both: list[str], branch: str
) -> bool:
    """Whether the others of `both` had left `number` when `branch` got its name, as
    far as this computer knew: the commit it started from says so (crit38 1: by the
    time alone, one made before the pull that brought the repair counts as new). By the
    time when that commit has no ledger (pm/ is not in git) and for a new name."""
    from research_kit.scripts import ledger_git as git
    from research_kit.scripts import ledger_model as model

    at, start = _named(repo, branch)
    if start and git._git_ok(
        repo, ["rev-parse", "--verify", "--quiet", f"{start}:./{model.LEDGER_REL}"]
    ):
        return _said_of(repo, start, number, state, both)[1] == set(both[1:])
    return both[1:] == _gone(state, number, both, at)


def branch_of(repo: Path, state: dict[str, Any], branch: str) -> list[str]:
    """The entries that a task branch t/T-n... may be of. One, when only one had that
    number, when the others had moved before it got its name, or when its commits say
    so: by their Task: lines; one without, when it was written before the others moved
    (later its ledger says nothing about an older name), by its ledger (`_means`)."""
    from research_kit.scripts import ledger_numbers

    m: re.Match[str] | None = re.match(r"t/(T-[1-9][0-9]*)(?![A-Za-z0-9])", branch)
    both: list[str] = ledger_numbers.holders_of(state, m[1]) if m else []
    if m is None or len(both) < 2:
        return both
    number: str = m[1]
    if _moved_first(repo, state, number, both, branch):
        return both[:1]
    held: dict[str, list[tuple[str, str]]] = _holders(repo, state)
    found: set[str | None] = set()
    for r in _log(repo, f"{_base(repo)}..refs/heads/{branch}") or []:
        ids: list[str] | None = _line_ids(r.body)
        if ids:
            meant: dict[str, list[str]] = _meant(repo, r, ids, state, held)
            found.update(i for x in meant.values() for i in x if i in both)
        elif _gone(state, number, both, r.at):
            found.add(None)
        else:
            found.add(_means(repo, r, number, state, both))
    return [i for i in both if found == {i}] or both


def _judge(
    repo: Path, r: _Raw, state: dict[str, Any],
    held: dict[str, list[tuple[str, str]]], old: bool,
) -> Commit:
    """`r` with its tasks and where they come from. `old`: written before the trail
    started, so an id anywhere in the message counts."""
    line: list[str] | None = _line_ids(r.body)
    ids: list[str] = line or []
    kept: list[str] = _kept(held, r.hash)
    if old and line is None and not kept:
        ids = list(dict.fromkeys(ANY_TASK.findall(r.body)))
    meant: dict[str, list[str]] = _meant(repo, r, ids, state, held)
    known: list[str] = [x[0] for x in meant.values() if len(x) == 1]
    unsure: dict[str, list[str]] = {i: x for i, x in meant.items() if len(x) > 1}
    tasks: list[str] = list(dict.fromkeys(
        [*known, *(i for x in unsure.values() for i in x), *filter(None, kept)]
    ))
    source: str = "gap"
    why: str = ""
    if unsure:
        why = "; ".join(
            f"{i} is one of the {'two' if len(x) == 2 else len(x)}: {' or '.join(x)}"
            for i, x in unsure.items()
        )
    elif tasks:
        source = "ledger" if not known else "text" if line is None else "line"
    elif kept or line == []:
        source = "none"
    else:
        why = "no task named"
        if ids:
            be: str = "is" if len(ids) == 1 else "are"
            why = f"{', '.join(ids)} {be} not in the ledger"
    return Commit(r.hash, r.short, r.date, r.subject, tasks, source, why)


def _judged(
    repo: Path, state: dict[str, Any], older: bool
) -> tuple[list[Commit], str]:
    """The commits on the base branch and on open task branches since the trail
    started (`older`: all), newest first; and why there are none to judge, or ''."""
    from research_kit.scripts import ledger_git as git

    skip: str = git._git_skip(repo)
    if skip:
        return [], f"no commits to judge, {skip.partition(';')[0]}"
    since: datetime | None = _since(repo)
    if since is None and not older:
        return [], (
            "not started here: rk sync --write installs the commit hook (rk trail "
            "--older: the commits there are)"
        )
    base: str = _base(repo)
    # --since goes by the day of the last rewrite, never earlier than the first one
    why: list[str] = []
    raws: list[_Raw] | None = _log(
        repo, base, "--branches=t/T-*",
        *([] if older or since is None else [f"--since={since.isoformat()}"]),
        here=True, why=why,
    )
    if raws is None:
        there: subprocess.CompletedProcess[bytes] | None = git._git(
            repo, ["rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"])
        if there is not None and there.returncode == 1:  # git's answer: no such name
            return [], f'git has no branch {base} here ({CONFIG}, "base")'
        return [], f"no commits to judge, git failed: {why[0]}"
    held: dict[str, list[tuple[str, str]]] = _holders(repo, state)
    start: float = math.inf if since is None else since.timestamp()
    mine: list[_Raw] = [r for r in raws if older or r.at >= start]

    def judge() -> list[Commit]:
        """A merge without a task is no gap: the commits it brings in are judged."""
        both: list[tuple[_Raw, Commit]] = [
            (r, _judge(repo, r, state, held, r.at < start)) for r in mine
        ]
        return [
            c for r, c in both if c.source != "gap" or c.tasks or " " not in r.parents
        ]

    found: list[Commit] = judge()
    lost: list[str] = [c.hash for c in found if c.source == "gap"]
    if not lost:
        return found, ""
    for full, eid in _rewritten(repo, state, [r.hash for r in raws], lost):
        held.setdefault(full[:4], []).append((full, eid))
    return judge(), ""


def _rewritten(
    repo: Path, state: dict[str, Any], there: list[str], lost: list[str]
) -> list[tuple[str, str]]:
    """(hash, id) for each of the gaps `lost` that is a commit the ledger holds, after
    a rebase: it has the change stored with one (`changes`) that is not among the
    commits `there`. If two gaps have it, neither is taken."""
    events: dict[str, bool] = _events(repo, state)
    rows: list[tuple[str, str, str]] = [  # an entry of kit 0.3.8 stored none
        (h, change, "" if e.id in events else e.id)
        for e in state.values() if events.get(e.id, True)
        for h, change in _settled(e)
    ]
    sizes: set[int] = {len(h) for h, _, _ in rows}
    have: set[str] = {full[:n] for full in there for n in sizes}
    by: dict[str, list[str]] = {}
    for h, change, eid in rows:
        if h not in have:
            by.setdefault(change, []).append(eid)
    now: dict[str, str] = _patch_ids(repo, *lost) if by else {}
    found: list[str] = list(now.values())
    return [
        (full, eid) for full, change in now.items()
        if change in by and found.count(change) == 1 for eid in by[change]
    ]


def commits(repo: Path, state: dict[str, Any], older: bool = False) -> list[Commit]:
    return _judged(repo, state, older)[0]


def places(repo: Path) -> dict[str, tuple[_Raw, set[str]]] | None:
    """Every commit that a branch, a tag or another ref holds, by its hash, and which of
    these it is on: "" the base branch, "T-5" the branch of that task (t/T-5...). A
    commit in none of them is not in here, though git may keep it for a while. None
    when git cannot say."""
    raws: list[_Raw] | None = _log(repo, "--topo-order", "--all")
    if raws is None:
        return None
    on: dict[str, set[str]] = {}
    for tip in _rev_parse(repo, "--verify", "--quiet", _base(repo)):
        on.setdefault(tip, set()).add("")
    own: tuple[str, ...] = ("--branches=t/T-*",)
    names: list[str] = _rev_parse(repo, "--symbolic-full-name", *own)
    for name, tip in zip(names, _rev_parse(repo, *own)):
        m: re.Match[str] | None = re.match(r"refs/heads/t/(T-[1-9][0-9]*)", name)
        if m:
            on.setdefault(tip, set()).add(m[1])
    for r in raws:  # a commit comes before its parents: what holds it holds them
        for parent in r.parents.split():
            on.setdefault(parent, set()).update(on.get(r.hash, ()))
    return {r.hash: (r, on.get(r.hash, set())) for r in raws}


def commits_of(
    repo: Path, eid: str, branches: bool = True, merges: bool = True,
    left: list[str] | None = None,
) -> list[str]:
    """Short hashes, oldest first, of the commits whose Task: line names `eid`, since
    the trail started: on the base branch and (`branches`) on its own open ones,
    t/<eid>.... A merge commit only when no other commit names it, and not without
    `merges` (the entry has commits already): the rest is what it brought in, and git
    does not say whether that came from the base. A config that does not parse: none
    (rk close works without it). Not one that may mean another entry (`_meant`): `left`
    gets a line that says so."""
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_store as store

    try:
        since: datetime | None = _since(repo)
        base: str = _base(repo)
    except model.LedgerError:
        return []
    if since is None:
        return []
    state: dict[str, Any] = store.load(repo)
    held: dict[str, list[tuple[str, str]]] = _holders(repo, state)
    ids: list[str] = [eid, *(model.numbers_before(state[eid]) if eid in state else [])]

    def meant(r: _Raw) -> list[list[str]]:
        found: list[list[str]] = list(
            _meant(repo, r, _line_ids(r.body) or [], state, held).values()
        )
        return [x for x in found if eid in x]

    raws: list[_Raw] = [
        r for r in _log(
            repo, "--reverse", f"--since={since.isoformat()}", "--fixed-strings",
            *(f"--grep={i}" for i in ids), base,
            *(f"--branches=t/{i}*" for i in (ids if branches else [])), here=True,
        ) or [] if meant(r)
    ]  # fmt: skip
    own: list[_Raw] = [r for r in raws if " " not in r.parents] or (
        raws if merges else []
    )
    unsure: list[_Raw] = [r for r in own if [eid] not in meant(r)]
    if unsure and left is not None:
        left.append(
            f"{eid}: {_count(len(unsure), 'commit')} not recorded "
            f"({', '.join(r.short for r in unsure)}): "
            f"{_judge(repo, unsure[0], state, held, False).why}; rk trail --settle "
            f"{unsure[0].short}={eid} settles one"
        )
    return [r.short for r in own if r not in unsure]


def changes(repo: Path, shorts: list[str], old: str = "") -> dict[str, object]:
    """The field `changes` of an entry that gets the commits `shorts` by their hash:
    "<short>:<fingerprint of the change>" of each, after those in `old`. After a rebase
    only this tells which commits they were, also on a computer that never had them.
    {} when none of them has a change (an empty commit)."""
    from research_kit.scripts import ledger_model as model

    ids: dict[str, str] = _patch_ids(repo, *shorts)
    new: list[str] = [
        f"{s}:{i}" for s in shorts for full, i in ids.items() if full.startswith(s)
    ]
    kept: list[str] = old.split(", ") if old else []
    return {"changes": ", ".join(model._union(kept, new))} if new else {}


def _same(a: str, b: str) -> bool:
    """Two short forms of one hash: git shows more digits as a repo grows."""
    return a.startswith(b) or b.startswith(a)


def _settled(e: Any) -> list[tuple[str, str]]:
    """(hash as `e.commits` has it, fingerprint) of the commits in `e`'s `changes`."""
    pairs: list[tuple[str, str, str]] = [
        x.partition(":") for x in str(e.extra.get("changes", "")).split(", ") if x
    ]
    return [(c, change) for h, _, change in pairs for c in e.commits if _same(c, h)]


def given(repo: Path, e: Any, there: list[str], base: str | None = None) -> list[str]:
    """The commits that `e` got by their hash (`changes`), without those whose change is
    among the commits `there`, since a rebased branch holds them under another hash;
    one on the base branch (`base`, else the config's) is no such older form, it is
    where the work landed."""
    old: dict[str, str] = {
        c: change for c, change in _settled(e) if not any(_same(c, h) for h in there)
    }
    now: set[str] = set(_patch_ids(repo, *there).values()) if old and there else set()
    return [
        c for c, change in old.items()
        if change not in now or _on_base(repo, c, base or _base(repo))
    ]


def _on_base(repo: Path, h: str, base: str) -> bool:
    return _log(repo, "-1", h, f"^{base}") == []  # nothing the base lacks


def _patch_ids(repo: Path, *hashes: str) -> dict[str, str]:
    """Commit -> the fingerprint of its change: the first 16 digits of `git patch-id
    --stable`. It is compared with one from another computer, so the options fix what
    settings of the user change in a diff (none exists for core.quotePath and
    diff.suppressBlankEmpty: they must be the same on both)."""
    from research_kit.scripts import ledger_git as git

    diff: subprocess.CompletedProcess[bytes] | None = git._git(repo, [
        "log", "-p", "--format=commit %H", "--no-show-signature", "--no-color",
        "--no-ext-diff", "--no-textconv", "--no-renames", "--no-relative",
        "--full-index", "--src-prefix=a/", "--dst-prefix=b/", "-U3",
        "--inter-hunk-context=0", "--diff-algorithm=myers", "--indent-heuristic",
        "--no-walk", *hashes, "--",
    ])  # fmt: skip
    if diff is None or diff.returncode != 0 or not diff.stdout:
        return {}
    r: subprocess.CompletedProcess[bytes] | None = git._git(
        repo, ["patch-id", "--stable"], diff.stdout
    )
    rows: list[list[str]] = [
        x.split() for x in (r.stdout.decode() if r is not None else "").splitlines()
    ]
    return {row[1]: row[0][:16] for row in rows if len(row) == 2}


def of_commit(repo: Path, h: str) -> Commit | None:
    """Commit `h` (a hash or its start), on whatever branch, with its tasks; None
    when git does not know it."""
    from research_kit.scripts import ledger_store as store

    raws: list[_Raw] = _log(repo, "--no-walk", h) or []
    if not raws:
        return None
    state: dict[str, Any] = store.load(repo)
    since: datetime | None = _since(repo)
    old: bool = since is None or raws[0].at < since.timestamp()
    c: Commit = _judge(repo, raws[0], state, _holders(repo, state), old)
    if c.source != "gap":
        return c
    # settled, then rebased: only the list of all commits tells (_rewritten)
    return next((x for x in commits(repo, state, True) if x.hash == c.hash), c)


# ---- rk trail ---------------------------------------------------------------

SHOWN: int = 20  # lines per block of the text; --json has them all


def _left(state: dict[str, Any], e: Any) -> str:
    """What decision `e` still waits for: its unfinished entries, or `later: ...`."""
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_status

    now: list[tuple[str, str]] = [
        (i, ledger_status.shown_status(state, state[i]) if i in state else "open")
        for i in model.then_ids(e)
    ]
    return ", ".join(
        f"{i} {s}" for i, s in now if s in (*model.OPEN_STATUSES, "planned")
    ) or str(e.extra["then"])


def gaps(
    repo: Path, state: dict[str, Any], older: bool = False, stage: str = ""
) -> dict[str, Any]:
    """What the trail lacks: `gaps` (commits without a task), `to_do` (decisions in
    force that are not carried out), `no_reason` (tasks without a decision, debt or
    event of their own or of a task they link, since the trail started unless
    `older`), and the counts. `stage`: only its decisions and tasks; a commit without
    a task has no stage."""
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_status

    found, why = _judged(repo, state, older)
    since: datetime | None = _since(repo)
    mine: list[Any] = [e for e in state.values() if not stage or e.stage == stage]
    decided: list[tuple[Any, str]] = [
        (e, ledger_status.decision_state(state, e)) for e in mine
        if e.type == "decision" and e.status == "done"
    ]
    reasons: set[str] = {  # a task that links one of them has its reason
        *(e.id for e in state.values()
          if e.type in ("decision", "debt") and e.status != "dropped"),
        *(i for i, stands in _events(repo, state).items() if stands),
    }  # fmt: skip
    named: set[str] = set()  # tasks that one of them names
    for r in reasons:  # a decision by `then` only: its links say no "it follows"
        e: Any = state[r]
        named.update(model.then_ids(e) if e.type == "decision" else e.links)
    tasks: dict[str, Any] = {e.id: e for e in state.values() if e.type == "task"}
    reasons |= named & tasks.keys()
    grown: int = 0
    while len(reasons) > grown:  # a review or a repair has that of the work it links
        grown = len(reasons)
        reasons |= {i for i, t in tasks.items() if not reasons.isdisjoint(t.links)}

    def asked(e: Any) -> bool:
        """`e` is a task that should have a reason."""
        if e.type != "task" or e.status == "dropped" or model._imported(e):
            return False
        at: datetime | None = _when(e.created)
        return older or (since is not None and at is not None and at >= since)

    how: list[str] = [c.source for c in found]
    states: list[str] = [s for _, s in decided]
    return {
        "since": since.isoformat() if since else "",
        "base": _base(repo),
        "older": older,
        "why": why,  # no commits were judged, and why
        "counts": {
            "commits": len(found),
            "task": len(found) - how.count("none") - how.count("gap"),
            "text": how.count("text"),  # part of `task`
            "none": how.count("none"),
            "gap": how.count("gap"),
        },
        "gaps": [dataclasses.asdict(c) for c in found if c.source == "gap"],
        "to_do": [
            {"id": e.id, "title": e.title, "left": _left(state, e)}
            for e, s in decided if s == "to do"
        ],
        "no_reason": [
            {"id": e.id, "title": e.title} for e in reversed(mine)  # newest first
            if asked(e) and e.id not in reasons
        ],
        "nothing": states.count("nothing to do"),
        "decisions": len(states) - states.count(ledger_status.NOT_RECORDED),
    }


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _block(head: str, lines: list[str]) -> list[str]:
    more: int = len(lines) - SHOWN
    return [
        head, *(f"  {x}" for x in lines[:SHOWN]),
        *([f"  {more} more: --json lists them all"] if more > 0 else []),
    ] if lines else []  # fmt: skip


def render(d: dict[str, Any]) -> str:
    """`gaps` as text: the counts, then a block for each list that is not empty."""
    from research_kit.scripts import ledger_status

    clip: Callable[[str], str] = ledger_status._clip
    n: dict[str, int] = d["counts"]
    text: str = f" ({n['text']} only named in the text)" if n["text"] else ""
    head: str = (
        f"trail on {d['base']}, older commits too" if d["older"]
        else f"trail since {d['since'][:10]} on {d['base']}"
    )
    out: list[str] = [
        f"trail: {d['why']}" if d["why"] else
        f"{head}: {_count(n['commits'], 'commit')}, {n['task']} with a task{text}, "
        f"{n['none']} {'needs' if n['none'] == 1 else 'need'} none, "
        f"{_count(n['gap'], 'gap')}",
        *_block(
            "commits without a task (settle: rk trail --settle <hash>=T-<n>|none)",
            [f"{c['short']} {c['date'][:10]} {clip(c['subject'])}: {c['why']}"
             for c in d["gaps"]],
        ),
        *_block(
            "decisions still to carry out",
            [f"{e['id']} {e['left']}: {clip(e['title'])}" for e in d["to_do"]],
        ),
        *_block(
            "tasks without a decision or debt",
            [f"{e['id']} {clip(e['title'])}" for e in d["no_reason"]],
        ),
    ]  # fmt: skip
    if d["decisions"]:
        of: str = _count(d["decisions"], "decision")
        out.append(f'"nothing to do": {d["nothing"]} of {of}')
    return "\n".join(out) + "\n"


def _gap(
    repo: Path, state: dict[str, Any], held: dict[str, list[tuple[str, str]]], h: str
) -> str:
    """The short hash of commit `h`; refused unless it is a gap."""
    from research_kit.scripts import ledger_git as git
    from research_kit.scripts import ledger_model as model

    if not git.HASH_RE.match(h):
        raise model.LedgerError("want a commit hash (4 to 40 hex digits)")
    raws: list[_Raw] = _log(repo, "--no-walk", h) or []
    if not raws:
        raise model.LedgerError(git._no_commit(repo, h))
    c: Commit = _judge(repo, raws[0], state, held, False)
    if c.source != "gap":
        raise model.LedgerError(
            f"settled already ({', '.join(c.tasks) or 'none'}); one more task: "
            f"rk set T-<n> --commit {c.short}"
        )
    return c.short


def settle(repo: Path, who: str, pairs: list[tuple[str, str]]) -> list[str]:
    """Store the task of commits that name none, as `rk set T-5 --commit` does:
    (hash, "T-5"), or (hash, "none") for one that needs no task. One write, any
    refusal refuses all; the receipts."""
    from research_kit.scripts import ledger
    from research_kit.scripts import ledger_entries as entries
    from research_kit.scripts import ledger_git as git
    from research_kit.scripts import ledger_inputs as inputs
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_store as store

    own: str = model.own_event(repo)
    said: list[str] = []

    def build(state: dict[str, Any]) -> list[dict[str, object]]:
        held: dict[str, list[tuple[str, str]]] = _holders(repo, state)
        by: dict[str, list[str]] = {}
        seen: set[str] = set()
        errs: list[str] = []
        for h, to in pairs:
            try:
                short: str = _gap(repo, state, held, h)
                eid: str = to if to == "none" else model.resolve(state, to)
                if eid == "none" and own:
                    raise model.LedgerError(
                        f"{own}, so rk has no event here to hold it; name a task"
                    )
                if eid != "none" and state[eid].type == "stage":
                    raise model.LedgerError("a stage records no commits")
                if short in seen:
                    raise model.LedgerError("this commit is given twice")
            except model.LedgerError as e:
                errs.append(f"--settle {h}={to}: {e}")
                continue
            seen.add(short)
            by.setdefault(eid, []).append(short)
            if eid != "none":
                said.append(f"settled {short}: {eid} {state[eid].title}")
        if errs:
            raise inputs._refuse(errs)
        free: list[str] = by.pop("none", [])
        out: list[dict[str, object]] = [
            model.make_event(who, "set", i, git.trace_fields(
                repo, state, state[i], argparse.Namespace(cmd="set", commit=shorts)
            )) for i, shorts in by.items()
        ]  # fmt: skip
        if free:  # rk add event --commit, in the same write
            title: str = f"no task needed: {_count(len(free), 'commit')}"
            a: argparse.Namespace = ledger._parser().parse_args(["add", "event", title])
            new, f = entries._add_step(a, model.known_types(repo), own)(state)
            f["files"], f["commits"] = git._trace_commits(repo, free)
            f.update(changes(repo, free))
            out.append(model.make_event(who, "add", new, f))
            said.append(f"settled {', '.join(free)}: none ({new} {title})")
        return out

    store.append(repo, build)
    return said


def _pair(value: str) -> tuple[str, str]:
    h, _, to = value.partition("=")
    if not h or not to:
        from research_kit.scripts import ledger_model as model

        raise model.LedgerError(f"--settle {value}: want HASH=T-5 or HASH=none")
    return h, to


def main(argv: list[str]) -> int:
    """`rk trail ...`"""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk trail",
        description="What the trail lacks: commits without a task, decisions still to "
        "carry out, tasks without a decision or debt.",
    )
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    p.add_argument("--older", action="store_true",
                   help="also what is older than the commit hook; there an id "
                   "anywhere in the message counts")
    p.add_argument("--stage", metavar="S-n", help="only its decisions and tasks")
    p.add_argument("--json", action="store_true", help="all of it as one JSON line")
    p.add_argument("--settle", nargs="+", metavar="HASH=T-n|none",
                   help="store the task of these commits, or that they need none")
    p.add_argument("--who", default="lead", help="who settles")
    a: argparse.Namespace = p.parse_args(argv)
    if a.settle and (a.older or a.stage or a.json):
        p.error("--settle goes without --older, --stage and --json")
    from research_kit.scripts import ledger_inputs as inputs
    from research_kit.scripts import ledger_model as model
    from research_kit.scripts import ledger_store as store

    try:
        repo: Path = inputs._repo(a)
        if a.settle:
            who: str = model._name(a.who, "--who")
            print("\n".join(settle(repo, who, [_pair(x) for x in a.settle])))
            return 0
        state: dict[str, Any] = store.load(repo)
        stage: str = model.resolve(state, a.stage, stage=True) if a.stage else ""
        data: dict[str, Any] = gaps(repo, state, a.older, stage)
    except model.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(data) + "\n" if a.json else render(data))
    return 0
